"""Phase 6.3.1 — Comprehensive Acceptance Tests (All 17 Required Scenarios).

Covers:
  1. Short brief multi-stage generation
  2. Long brief (>10k chars) multi-stage generation
  3. Brief exceeding context window (semantic chunking + consolidation + zero overflow dispatch)
  4. Local model with constrained context window (4K/8K discovery, batch_size=1)
  5. Large context model (1M cloud discovery, distinct per-model budget)
  6. Output truncated mid-JSON (salvage complete objects, discard partial, targeted continuation)
  7. Output missing required fields (validation + targeted repair)
  8. Mid-pipeline stage failure (upstream checkpoints preserved)
  9. Resume from checkpoint (reuses completed Stage 1 & completed agents)
 10. Retry specific failed stage (preserves upstream stages)
 11. Provider failover (verifies context & capabilities, recalculates budget, continues same stage)
 12. Tool assignment from real registry (zero fake tools, MissingCapability for gaps)
 13. Skill assignment from real registry
 14. Dependency cycle detection (blocks assembly, attributes stage)
 15. Parallel execution waves in Dependency DAG
 16. Team assembly & backend_confirmed proposal gate
 17. End-to-end Interactive Job API (create, dedup, status, stages, stage detail, resume, retry, proposal, SSE, save draft)
"""

from __future__ import annotations

import json
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from agenttree.providers import ProviderResponse
from agenttree.providers.exceptions import ProviderRateLimitError, ProviderTimeoutError
from sqlalchemy import select

from backend.models.auth import User
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import ArchitectJob
from backend.models.tool import ToolConnection
from backend.schemas.architect import ArchitectRequest
from backend.services import architect_jobs, team_architect
from backend.services.architect_multistage import (
    CANONICAL_STAGE_IDS,
    Stage1BlueprintOutput,
    Stage2AgentContract,
    calculate_stage_budget,
    choose_agent_batch_size,
    chunk_and_consolidate_brief,
    detect_truncation,
    discover_model_context,
    extract_complete_agent_objects,
    select_failover_candidate,
)
from backend.services.errors import RunRequestError
from backend.services.team_pipeline import (
    AgentDefinition,
    BlueprintAgentSlot,
    ModelRegistryEntry,
    SkillRegistryEntry,
    TaskNode,
    TeamBlueprint,
    ToolRegistryEntry,
    assemble_team_definition,
    assign_capabilities_skills_tools,
    build_dependency_dag,
    validate_team_pipeline,
)
from backend.learning.evidence_integrity import KnowledgePackage, SufficiencyGateStatus
from qualification_fixture import QUALIFIED_METADATA
from tests.test_public_api import clients  # noqa: F401
from tests.test_team_architect import ScriptedArchitect, seed


def _sample_blueprint(name: str = "Enterprise Platform Team", extra_spec: bool = False) -> dict:
    agents = [
        {
            "key": "root",
            "role": "root",
            "parent": None,
            "name": "Program Director",
            "description": "Coordinate team deliverables and final sign-off",
            "responsibilities": ["Coordinate architecture and final review"],
            "task_summary": "Synthesize final architecture package",
        },
        {
            "key": "mgr",
            "role": "manager",
            "parent": "root",
            "name": "Engineering Manager",
            "description": "Review specialist work for completeness",
            "responsibilities": ["Decompose tasks and validate specialist outputs"],
            "task_summary": "Review engineering deliverables",
        },
        {
            "key": "spec_a",
            "role": "specialist",
            "parent": "mgr",
            "name": "Capacity Sizing Specialist",
            "description": "Calculate capacity, PoE budget, and throughput",
            "responsibilities": ["Calculate power budgets and bandwidth formulas"],
            "task_summary": "Compute sizing and capacity budgets",
        },
    ]
    if extra_spec:
        agents.append({
            "key": "spec_b",
            "role": "specialist",
            "parent": "mgr",
            "name": "Security & Knowledge Specialist",
            "description": "Review security isolation and query knowledge graph entities",
            "responsibilities": ["Audit VLAN isolation and verify topology documentation"],
            "task_summary": "Audit security and topology documentation",
        })
    return {
        "name": name,
        "description": "Multi-stage generated engineering team",
        "objectives": ["Deliver a validated enterprise architecture plan"],
        "assumptions": ["Deployment targets on-premise infrastructure"],
        "clarifications": ["Confirm maintenance window schedule"],
        "agents": agents,
        "execution": {"max_manager_revisions": 1, "max_final_revisions": 1, "constraints": ["Zero SPOF"]},
    }


def _agent_contract(key: str, *, cap: str = "architecture-review") -> dict:
    return {
        "key": key,
        "instructions": f"Execute assigned scope for {key} with clear evidence and structured output.",
        "review": f"Verify {key} output satisfies all stated constraints.",
        "capabilities": [cap],
        "input_contract": {"task": "string"},
        "output_contract": {"deliverable": "string"},
        "model_requirement": "Qualified for assigned role",
        "model_ref": None,
        "tool_need": None,
        "streaming_excerpt": None,
        "tools": [],
    }


def _seed_dual_models(db):
    """Seed a constrained local Ollama model (8K) + a large-context cloud Gemini model (1M)."""
    ids = seed(db)
    local_conn = db.get(ProviderConnection, ids.connection)
    local_model = db.get(ProviderModel, ids.architect)
    local_model.metadata_json = json.dumps({
        "details": {"context_length": 8192},
        "agenttree_qualification": {
            "version": 1,
            "generation": "passed",
            "checks": {"structured_output": {"status": "passed"}},
        },
    })
    cloud_conn = ProviderConnection(name="Cloud Backup", provider_type="gemini", status="connected")
    db.add(cloud_conn)
    db.flush()
    cloud_model = ProviderModel(
        provider_connection_id=cloud_conn.id,
        model_id="models/gemini-3-flash-preview",
        qualification_status="qualified",
        metadata_json=json.dumps({
            "inputTokenLimit": 1048576,
            "outputTokenLimit": 65536,
            "agenttree_qualification": {
                "version": 1,
                "generation": "passed",
                "checks": {
                    "structured_output": {"status": "passed"},
                    "tool_calling": {"status": "passed"},
                },
            },
        }),
    )
    db.add(cloud_model)
    db.commit()
    return ids, cloud_conn.id, cloud_model.id


def _wait_job(client, job_id: str, timeout: float = 10.0) -> dict:
    end = monotonic() + timeout
    last = {}
    while monotonic() < end:
        resp = client.get(f"/api/architect/jobs/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["state"] in architect_jobs.TERMINAL:
            return last
        sleep(0.03)
    return last


# ---------------------------------------------------------------------------
# Tests 1–5: Short Brief, Long Brief, Overflow Chunking, Local vs Cloud Context
# ---------------------------------------------------------------------------

def test_01_short_brief_multistage_pipeline(database, monkeypatch):
    ids = seed(database)
    user = User(username="u1", username_key="u1", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    bp = _sample_blueprint("Short Brief Team")
    provider = ScriptedArchitect([
        bp,
        {"agents": [_agent_contract("root", cap="coordination")]},
        {"agents": [_agent_contract("mgr", cap="review")]},
        {"agents": [_agent_contract("spec_a", cap="sizing")]},
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    req = ArchitectRequest(
        requirements="Design a 3-agent team to review API specifications.",
        architect_model_id=ids.architect,
    )
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert signed.proposal.validation.valid is True
    assert len(signed.proposal.draft.agents) == 3
    assert len(provider.requests) == 4  # Stage 1 + 3 per-agent Stage 2 calls (NOT single-shot!)
    assert signed.proposal.pipeline_trace is not None
    assert [s["stage_id"] for s in signed.proposal.pipeline_trace] == list(CANONICAL_STAGE_IDS)
    assert signed.proposal.pipeline_trace[-1]["status"] == "completed"


def test_02_long_brief_preserved_and_processed(database, monkeypatch):
    ids = seed(database)
    user = User(username="u2", username_key="u2", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    sections = [
        f"## Section {i}: Enterprise Network Requirement {i}\n"
        f"The architecture must maintain zero single point of failure across building {i}, "
        f"enforce VLAN isolation for guest and IoT subnets, and document failover metrics for 1,200 staff.\n"
        for i in range(1, 55)
    ]
    long_brief = "\n".join(sections)
    assert len(long_brief) > 10000  # Exceeds legacy 6,000-char hard cap!

    bp = _sample_blueprint("Long Brief Architecture Team")
    provider = ScriptedArchitect([
        bp,
        {"agents": [_agent_contract("root", cap="coordination")]},
        {"agents": [_agent_contract("mgr", cap="network-review")]},
        {"agents": [_agent_contract("spec_a", cap="capacity-sizing")]},
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    req = ArchitectRequest(requirements=long_brief, architect_model_id=ids.architect)
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert len(signed.proposal.requirements) == len(long_brief.strip())


def test_03_brief_exceeding_context_window_chunks_and_consolidates():
    repeated = (
        "## Requirement 1: Zero SPOF\nAll core switches must support redundant failover.\n\n"
        "## Requirement 2: VLAN Isolation\nGuest and IoT VLANs must never route directly to corporate subnets.\n\n"
    )
    huge_brief = "\n".join(
        f"## Section {i}: Operational Control {i}\n"
        f"Security constraint {i}: must encrypt east-west traffic and enforce audit logging on tier {i}.\n"
        + repeated
        for i in range(1, 45)
    )
    cons = chunk_and_consolidate_brief(huge_brief, available_input_budget=1800)
    assert cons.was_chunked is True
    assert cons.chunk_count >= 3
    assert cons.deduplicated_count > 0
    assert cons.consolidated_tokens <= 1800
    assert cons.preservation_verified is True
    assert all(ch.chunk_id.startswith("chunk-") and ch.source_reference.startswith("brief:chars[") for ch in cons.chunks)
    assert len(cons.extracted_constraints) > 0


def test_04_and_05_distinct_per_model_context_discovery_local_vs_cloud(database):
    ids, _, cloud_model_id = _seed_dual_models(database)
    local_m = database.get(ProviderModel, ids.architect)
    cloud_m = database.get(ProviderModel, cloud_model_id)

    local_prof = discover_model_context(
        model_id=local_m.model_id,
        provider_type="ollama",
        metadata_json=local_m.metadata_json,
        policy={"architect_output_ceiling": 4096},
    )
    cloud_prof = discover_model_context(
        model_id=cloud_m.model_id,
        provider_type="gemini",
        metadata_json=cloud_m.metadata_json,
        policy={"architect_output_ceiling": 16384},
    )
    # Never a single global context limit across models
    assert local_prof.max_context_window == 8192
    assert local_prof.effective_context_limit == 8192
    assert local_prof.discovery_source == "ollama_model_details"
    assert cloud_prof.max_context_window == 1048576
    assert cloud_prof.effective_context_limit == 1048576
    assert cloud_prof.discovery_source == "provider_metadata"

    local_budget = calculate_stage_budget(local_prof, stage_id="team_blueprint", system_prompt="Design a team.")
    cloud_budget = calculate_stage_budget(cloud_prof, stage_id="team_blueprint", system_prompt="Design a team.")
    assert cloud_budget.available_input_budget > local_budget.available_input_budget * 50
    assert choose_agent_batch_size(local_prof, 6) == 1
    assert choose_agent_batch_size(cloud_prof, 6) == 2


# ---------------------------------------------------------------------------
# Tests 6 & 7: Truncation Recovery & Missing Required Fields
# ---------------------------------------------------------------------------

def test_06_output_truncated_mid_json_salvages_complete_and_recovers(database, monkeypatch):
    ids, _, cloud_model_id = _seed_dual_models(database)
    # Give cloud model a fake credential in SecretService-free ollama-style or patch reveal
    monkeypatch.setattr("backend.services.architect_multistage_runner.SecretService.reveal", lambda self, sid: "test-key")
    # Make cloud connection usable without secret_id by switching provider_type to ollama-like OR patching cred check:
    cloud_conn = database.get(ProviderConnection, database.get(ProviderModel, cloud_model_id).provider_connection_id)
    cloud_conn.secret_id = "dummy-secret"
    database.commit()

    user = User(username="u6", username_key="u6", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    # Unit check on detect_truncation & extract_complete_agent_objects
    complete_root = json.dumps(_agent_contract("root", cap="coordination"))
    truncated_batch = '{"agents": [' + complete_root + ', {"key": "mgr", "instructions": "Cut off mid sentence'
    analysis = detect_truncation(truncated_batch, finish_reason="length", required_fields=("agents",))
    assert analysis.is_truncated is True
    assert analysis.missing_closing is True
    assert analysis.unterminated_string is True

    salvaged, missing = extract_complete_agent_objects(truncated_batch, ["root", "mgr"])
    assert list(salvaged.keys()) == ["root"]
    assert missing == ["mgr"]  # Partial "mgr" strictly discarded!

    # End-to-end recovery inside multi-stage runner (cloud model batches 2 agents -> truncated -> continues ONLY mgr!)
    bp = _sample_blueprint("Truncation Recovery Team", extra_spec=True)  # 4 agents
    provider = ScriptedArchitect([
        bp,
        # Batch 1 requests [root, mgr] -> root complete, mgr truncated mid-JSON!
        ProviderResponse(content=truncated_batch, provider="gemini", model="models/gemini-3-flash-preview", finish_reason="length"),
        # Targeted recovery requests ONLY [mgr] (NOT root!)
        {"agents": [_agent_contract("mgr", cap="review")]},
        # Remaining agents one by one after batch size shrunk to 1
        {"agents": [_agent_contract("spec_a", cap="sizing")]},
        {"agents": [_agent_contract("spec_b", cap="security")]},
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    req = ArchitectRequest(requirements="Design a resilient 4-agent engineering team.", architect_model_id=cloud_model_id)
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert len(signed.proposal.draft.agents) == 4
    # Verify recovery request targeted ONLY "mgr" and did NOT re-request already salvaged "root"
    recovery_prompt = json.loads(provider.requests[2].prompt)
    target_keys = [a["key"] for a in recovery_prompt["input"]["agents_to_define"]]
    assert target_keys == ["mgr"]
    assert "targeted_continuation" in recovery_prompt["validation_feedback"]


def test_07_output_missing_required_fields_triggers_targeted_repair(database, monkeypatch):
    ids = seed(database)
    user = User(username="u7", username_key="u7", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    bad_bp = _sample_blueprint("Missing Objectives Team")
    bad_bp.pop("objectives")  # Missing required field!
    good_bp = _sample_blueprint("Repaired Blueprint Team")

    bad_agent = _agent_contract("root", cap="coordination")
    bad_agent.pop("review")  # Missing required field in Stage 2!

    provider = ScriptedArchitect([
        bad_bp,
        good_bp,
        {"agents": [bad_agent]},
        {"agents": [_agent_contract("root", cap="coordination")]},
        {"agents": [_agent_contract("mgr", cap="review")]},
        {"agents": [_agent_contract("spec_a", cap="sizing")]},
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    req = ArchitectRequest(requirements="Build a team with strict field validation.", architect_model_id=ids.architect)
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert signed.proposal.draft.name == "Repaired Blueprint Team"
    s1_trace = next(s for s in signed.proposal.pipeline_trace if s["stage_id"] == "team_blueprint")
    s2_trace = next(s for s in signed.proposal.pipeline_trace if s["stage_id"] == "agent_definition")
    assert s1_trace["retry_count"] >= 1
    assert s2_trace["retry_count"] >= 1


# ---------------------------------------------------------------------------
# Tests 8, 9, 10: Mid-Pipeline Failure, Resume from Checkpoint, Retry Stage
# ---------------------------------------------------------------------------

def test_08_09_10_failure_checkpoint_resume_and_targeted_stage_retry(clients, monkeypatch):
    admin, _, factory = clients
    with factory() as db:
        ids = seed(db)

    bp = _sample_blueprint("Checkpointed Team")
    stage1_calls = {"count": 0}
    agent_calls: list[str] = []

    def fail_on_spec_a(request):
        prompt = json.loads(request.prompt)["input"]
        if "agents_to_define" not in prompt:
            stage1_calls["count"] += 1
            return bp
        key = prompt["agents_to_define"][0]["key"]
        agent_calls.append(key)
        if key == "spec_a":
            raise ProviderTimeoutError("Simulated local timeout on spec_a")
        return {"agents": [_agent_contract(key, cap="delivery")]}

    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: ScriptedArchitect([fail_on_spec_a] * 10, native=True))

    # Case 8: Submit job -> Stage 1 completes, Stage 2 completes root & mgr, fails on spec_a
    sub_key = str(uuid4())
    resp = admin.post(
        f"/api/architect/jobs?submission={sub_key}",
        json={"requirements": "Create a checkpointed architecture team for verification.", "architect_model_id": ids.architect},
    )
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    failed = _wait_job(admin, job_id)
    assert failed["state"] in ("failed", "timed_out")
    assert failed["can_resume"] is True
    assert failed["failed_stage"] == "agent_definition"
    assert stage1_calls["count"] == 1
    assert "root" in agent_calls and "mgr" in agent_calls and "spec_a" in agent_calls

    # Verify Stage 1 checkpoint is 'completed' while Stage 2 is 'failed'
    stages_resp = admin.get(f"/api/architect/jobs/{job_id}/stages").json()
    by_stage = {s["stage_id"]: s for s in stages_resp["stages"]}
    assert by_stage["team_blueprint"]["status"] == "completed"
    assert by_stage["agent_definition"]["status"] == "failed"

    # Case 9: Resume job -> Stage 1 MUST NOT run again, root & mgr MUST NOT run again, ONLY spec_a runs!
    resumed_calls: list[str] = []

    def succeed_remaining(request):
        prompt = json.loads(request.prompt)["input"]
        if "agents_to_define" not in prompt:
            stage1_calls["count"] += 1
            return bp
        key = prompt["agents_to_define"][0]["key"]
        resumed_calls.append(key)
        return {"agents": [_agent_contract(key, cap="sizing")]}

    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: ScriptedArchitect([succeed_remaining] * 10, native=True))
    res = admin.post(f"/api/architect/jobs/{job_id}/resume", json={})
    assert res.status_code == 202
    done = _wait_job(admin, job_id)
    assert done["state"] == "completed"
    assert done["backend_confirmed"] is True
    assert stage1_calls["count"] == 1  # Stage 1 was NOT re-executed!
    assert resumed_calls == ["spec_a"]  # ONLY the missing agent ran!

    # Case 10: Retry specific failed stage (`dependency_mapping`) on a failed job preserves Stage 1 & Stage 2!
    with factory() as db:
        row = db.get(ArchitectJob, job_id)
        row.state = "failed"
        row.result = None
        db.commit()

    retry_llm_calls = {"count": 0}

    def should_not_be_called(request):
        retry_llm_calls["count"] += 1
        return bp

    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: ScriptedArchitect([should_not_be_called], native=True))
    retry_resp = admin.post(f"/api/architect/jobs/{job_id}/stages/dependency_mapping/retry", json={})
    assert retry_resp.status_code == 202
    retried = _wait_job(admin, job_id)
    assert retried["state"] == "completed"
    assert retried["backend_confirmed"] is True
    assert retry_llm_calls["count"] == 0  # Neither Stage 1 nor Stage 2 re-called LLM!


# ---------------------------------------------------------------------------
# Test 11: Provider Failover
# ---------------------------------------------------------------------------

def test_11_provider_failover_recalculates_budget_and_continues_same_stage(database, monkeypatch):
    ids, _, cloud_model_id = _seed_dual_models(database)
    cloud_conn = database.get(ProviderConnection, database.get(ProviderModel, cloud_model_id).provider_connection_id)
    cloud_conn.secret_id = "dummy-secret"
    database.commit()
    monkeypatch.setattr("backend.services.architect_multistage_runner.SecretService.reveal", lambda self, sid: "test-key")

    user = User(username="u11", username_key="u11", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    # Pure unit test: candidate with insufficient context is NEVER chosen
    bad_decision = select_failover_candidate(
        error_category="context_overflow",
        current_model_id="m1",
        tried_model_ids={"m1"},
        candidates=[{
            "id": "m2", "model_id": "tiny-4k", "provider_connection_id": "c2",
            "provider_type": "ollama", "architect_eligible": True,
            "effective_context_limit": 4096, "supports_tools": False, "supports_structured_output": True,
        }],
        required_context_tokens=16000,
    )
    assert bad_decision.should_failover is False

    # End-to-end failover: local model succeeds Stage 1, hits RateLimit in Stage 2 -> fails over to Gemini 1M!
    bp = _sample_blueprint("Failover Resilient Team")
    primary_calls = {"count": 0}
    backup_calls = {"count": 0}

    def provider_factory(connection, model_id, credential):
        if model_id == "architect-text":
            def primary_fn(req):
                primary_calls["count"] += 1
                prompt = json.loads(req.prompt)["input"]
                if "agents_to_define" not in prompt:
                    return bp
                raise ProviderRateLimitError("429 rate limit on primary")
            return ScriptedArchitect([primary_fn] * 4, native=True)
        else:
            def backup_fn(req):
                backup_calls["count"] += 1
                prompt = json.loads(req.prompt)["input"]
                keys = [a["key"] for a in prompt["agents_to_define"]]
                return {"agents": [_agent_contract(k, cap="resilience") for k in keys]}
            return ScriptedArchitect([backup_fn] * 6, native=True)

    monkeypatch.setattr(team_architect, "create_generation_provider", provider_factory)

    req = ArchitectRequest(requirements="Design a resilient team with automatic provider failover.", architect_model_id=ids.architect)
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert primary_calls["count"] == 2  # Stage 1 + failed Stage 2 call
    assert backup_calls["count"] >= 1   # Backup Gemini completed Stage 2!
    assert signed.proposal.provenance.model_id == "models/gemini-3-flash-preview"


# ---------------------------------------------------------------------------
# Tests 12, 13, 14, 15, 16: Tools, Skills, Cycle Detection, Parallel Waves, Assembly
# ---------------------------------------------------------------------------

def test_12_13_14_15_16_tools_skills_dag_cycles_parallel_and_assembly():
    model_ok = ModelRegistryEntry(provider_connection_id="c1", model_id="qwen3-fast-32k", roles=["root", "manager", "specialist"], supports_tools=True)
    tools = [
        ToolRegistryEntry(id="builtin:calculator", name="calculator", tool_type="builtin", description="Math", capabilities=["calculator"]),
        ToolRegistryEntry(id="mcp:kg", name="Knowledge Graph MCP", tool_type="mcp", description="Graph", capabilities=["knowledge_graph", "read_graph"]),
    ]
    skills = [
        SkillRegistryEntry(id="s:net", name="Network Architecture Review", domain="network", tags=["network", "vlan", "security"], instructions="Verify VLAN isolation."),
        SkillRegistryEntry(id="s:cap", name="Capacity Sizing", domain="engineering", tags=["capacity", "sizing", "poe"], instructions="Compute PoE budgets."),
    ]
    bp = TeamBlueprint(
        team_objective="Enterprise campus network architecture",
        agent_count=4,
        agents=[
            BlueprintAgentSlot(agent_id="root", role="root", name="Director", responsibilities=["Coordinate network plan"], task_summary="Lead"),
            BlueprintAgentSlot(agent_id="mgr", role="manager", parent_id="root", name="Manager", responsibilities=["Review network VLAN security"], task_summary="Review"),
            BlueprintAgentSlot(agent_id="spec_calc", role="specialist", parent_id="mgr", name="Sizing Specialist", responsibilities=["Calculate PoE wattage formulas"], task_summary="Calculate PoE"),
            BlueprintAgentSlot(agent_id="spec_missing", role="specialist", parent_id="mgr", name="PDF Exporter", responsibilities=["Generate PDF report via external pdf service"], task_summary="Export PDF"),
        ],
    )
    agent_defs = {
        "root": AgentDefinition(agent_id="root", role="root", name="Director", system_instructions="Coordinate enterprise architecture delivery.", responsibilities=["Coordinate network plan"], input_contract={}, output_contract={}, capabilities=["coordination"], model_selection=model_ok),
        "mgr": AgentDefinition(agent_id="mgr", role="manager", parent_id="root", name="Manager", system_instructions="Review network VLAN security design.", responsibilities=["Review network VLAN security"], input_contract={}, output_contract={}, capabilities=["network-review"], model_selection=model_ok),
        "spec_calc": AgentDefinition(agent_id="spec_calc", role="specialist", parent_id="mgr", name="Sizing Specialist", system_instructions="Calculate PoE wattage formulas and capacity sizing.", responsibilities=["Calculate PoE wattage formulas"], input_contract={}, output_contract={}, capabilities=["capacity-sizing"], model_selection=model_ok),
        "spec_missing": AgentDefinition(agent_id="spec_missing", role="specialist", parent_id="mgr", name="PDF Exporter", system_instructions="Call external pdf export tool to render PDF.", responsibilities=["Export PDF report"], input_contract={}, output_contract={}, capabilities=["pdf-export"], model_selection=model_ok),
    }

    # Case 12 & 13: Real tool assignment, skill assignment, zero fake tools
    assignments, missing = assign_capabilities_skills_tools(agent_definitions=agent_defs, tool_registry=tools, skill_registry=skills)
    assert assignments["root"].tools_required is False and assignments["root"].tools_assigned == []
    assert [t["name"] for t in assignments["spec_calc"].tools_assigned] == ["calculator"]
    assert any(s["name"] == "Capacity Sizing" for s in assignments["spec_calc"].skills_assigned)
    assert any(s["name"] == "Network Architecture Review" for s in assignments["mgr"].skills_assigned)
    assert assignments["spec_missing"].tools_assigned == []  # NO fake PDF tool invented!
    assert any(m.agent_id == "spec_missing" for m in missing)

    # Case 14: Dependency cycle detection blocks assembly
    cyclic_dag = build_dependency_dag([
        TaskNode(task_id="ta", owner_agent_id="spec_calc", description="A", depends_on=["tb"]),
        TaskNode(task_id="tb", owner_agent_id="spec_missing", description="B", depends_on=["ta"]),
    ])
    assert cyclic_dag.has_cycle is True
    assert set(cyclic_dag.cycle_nodes) == {"ta", "tb"}
    cyclic_val = validate_team_pipeline(blueprint=bp, agent_definitions=agent_defs, assignments=assignments, dag=cyclic_dag, tool_registry=tools)
    assert cyclic_val.valid is False
    assert "stage_4_dependencies" in cyclic_val.stages_to_repair

    # Case 15 & 16: Parallel waves + clean Team Assembly with backend_confirmed=True
    kp = KnowledgePackage(original_brief="Network", sufficiency_status=SufficiencyGateStatus.READY, coverage=100.0, confidence=1.0)
    assembled = assemble_team_definition(
        knowledge_package=kp,
        blueprint=bp,
        agent_definitions=agent_defs,
        tool_registry=tools,
        skill_registry=skills,
        task_nodes=[
            TaskNode(task_id="t1", owner_agent_id="spec_calc", reviewer_agent_id="mgr", description="Sizing", depends_on=[]),
            TaskNode(task_id="t2", owner_agent_id="spec_missing", reviewer_agent_id="mgr", description="Export", depends_on=[]),
            TaskNode(task_id="t3", owner_agent_id="mgr", reviewer_agent_id="root", description="Review", depends_on=["t1", "t2"]),
            TaskNode(task_id="t4", owner_agent_id="root", description="Approve", depends_on=["t3"]),
        ],
    )
    assert assembled.dependency_dag.parallel_groups == [["t1", "t2"], ["t3"], ["t4"]]
    assert assembled.backend_confirmed is True
    assert len(assembled.execution_trace) == 9


# ---------------------------------------------------------------------------
# Test 17: End-to-End Interactive Job API + Idempotency + SSE + Save Draft
# ---------------------------------------------------------------------------

def test_17_end_to_end_interactive_job_api_and_duplicate_submission_guard(clients, monkeypatch):
    admin, _, factory = clients
    with factory() as db:
        ids = seed(db)

    bp = _sample_blueprint("Interactive E2E Team")
    provider = ScriptedArchitect([
        bp,
        {"agents": [_agent_contract("root", cap="coordination")]},
        {"agents": [_agent_contract("mgr", cap="review")]},
        {"agents": [_agent_contract("spec_a", cap="sizing")]},
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    submission_id = str(uuid4())
    payload = {
        "requirements": "Design an interactive multi-stage team with real-time execution trace.",
        "architect_model_id": ids.architect,
    }
    r1 = admin.post(f"/api/architect/jobs?submission={submission_id}", json=payload)
    assert r1.status_code == 202
    job_id = r1.json()["id"]

    # Duplicate submission with same key & payload returns same job (no duplicate created)
    r_dup = admin.post(f"/api/architect/jobs?submission={submission_id}", json=payload)
    assert r_dup.status_code == 202
    assert r_dup.json()["id"] == job_id

    # Conflicting payload with same submission key rejected with 409
    r_conflict = admin.post(
        f"/api/architect/jobs?submission={submission_id}",
        json={**payload, "requirements": "A completely different brief reusing the same submission key."},
    )
    assert r_conflict.status_code == 409

    # Wait for background multi-stage job completion
    done = _wait_job(admin, job_id)
    assert done["state"] == "completed"
    assert done["backend_confirmed"] is True

    # GET /stages & GET /stages/{stage_id}
    stages_res = admin.get(f"/api/architect/jobs/{job_id}/stages")
    assert stages_res.status_code == 200
    stages_data = stages_res.json()
    assert [s["stage_id"] for s in stages_data["stages"]] == list(CANONICAL_STAGE_IDS)
    assert stages_data["backend_confirmed"] is True

    detail_res = admin.get(f"/api/architect/jobs/{job_id}/stages/team_blueprint")
    assert detail_res.status_code == 200
    assert detail_res.json()["stage"]["status"] == "completed"

    # GET /proposal returns backend-confirmed SignedProposal
    prop_res = admin.get(f"/api/architect/jobs/{job_id}/proposal")
    assert prop_res.status_code == 200
    signed = prop_res.json()
    assert signed["proposal"]["backend_confirmed"] is True
    assert len(signed["proposal"]["pipeline_trace"]) == 9

    # GET /events SSE stream returns progress + done events
    sse_res = admin.get(f"/api/architect/jobs/{job_id}/events")
    assert sse_res.status_code == 200
    assert "event: done" in sse_res.text

    # Save signed multi-stage proposal into a real Tree Draft!
    save_res = admin.post(
        "/api/architect/drafts",
        json={**signed, "name": "Interactive E2E Saved Team", "approved_tools": []},
    )
    assert save_res.status_code == 201
    assert save_res.json()["name"] == "Interactive E2E Saved Team"


def test_exact_blueprint_size_and_structured_repair_preserve_valid_slots():
    from backend.services.architect_configuration import explicit_team_size
    from backend.services.architect_multistage import blueprint_repair_feedback, validate_blueprint_structure
    from backend.services.architect_multistage_runner import _build_stage1_schema

    assert explicit_team_size('Create a team of exactly three roles, one Root, one Manager and one Specialist.') == 3
    assert explicit_team_size('Create a team of 5 members.') == 5
    assert explicit_team_size('At most four agents with exactly one Root.') is None
    assert explicit_team_size('จำนวน Agent 3 ตัว เท่านั้น') == 3
    schema = _build_stage1_schema(3, 3)
    assert schema['properties']['agents']['minItems'] == schema['properties']['agents']['maxItems'] == 3
    raw = _sample_blueprint(extra_spec=True)
    raw['agents'][-1].update(role='manager', parent='root')
    broken = Stage1BlueprintOutput.model_validate(raw)
    errors = validate_blueprint_structure(broken, 4, exact_agents=3)
    assert any('exactly 3' in message for message in errors)
    assert any('must manage at least one Specialist' in message for message in errors)
    repair = json.loads(blueprint_repair_feedback(broken, errors, 4, 3))
    assert repair['validation_errors'] == errors
    assert repair['previous_agents'][1]['key'] == 'mgr'
    assert repair['previous_agents'][1]['responsibilities'] == raw['agents'][1]['responsibilities']
    assert not validate_blueprint_structure(Stage1BlueprintOutput.model_validate(_sample_blueprint()), 3, exact_agents=3)
