"""Phase 6.3.1 Final Stabilization — Learning Gate Integrity, Fault-Injection Truncation Recovery,
7-Category Provider Failover, and Large Brief (6K–100K) + Multi-Agent (3–10) Stress Suite.
"""

from __future__ import annotations

import json
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agenttree.providers import ProviderResponse
from agenttree.providers.exceptions import (
    ProviderError,
    ProviderNetworkError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from agenttree.providers.token_budget import TokenBudgetError

from backend.learning import engine as learning_engine
from backend.learning.contracts import LearningEvidence, LearningRecommendation
from backend.learning.evidence_integrity import (
    EvidenceEvaluationPolicy,
    KnowledgePackage,
    KnowledgeStatus,
    SufficiencyGateStatus,
    evaluate_evidence_5d,
)
from backend.models.auth import User
from backend.models.provider import ProviderConnection, ProviderModel
from backend.schemas.architect import ArchitectRequest
from backend.services import architect_jobs, team_architect
from backend.services.architect_multistage import (
    CANONICAL_STAGE_IDS,
    calculate_stage_budget,
    choose_agent_batch_size,
    chunk_and_consolidate_brief,
    detect_truncation,
    discover_model_context,
    extract_complete_agent_objects,
    select_failover_candidate,
)
from tests.test_public_api import clients  # noqa: F401
from tests.test_phase631_multistage import (
    _agent_contract,
    _sample_blueprint,
    _seed_dual_models,
    _wait_job,
)
from tests.test_team_architect import ScriptedArchitect, seed


def _fake_learning_recommendation(gate: SufficiencyGateStatus) -> LearningRecommendation:
    missing = (
        [{"requirement_id": "req-crit-1", "description": "Zero-SPOF failover specification", "priority": "critical", "reason": "no_verified_evidence"}]
        if gate == SufficiencyGateStatus.BLOCKED
        else [{"requirement_id": "req-opt-1", "description": "Optional branding guideline", "priority": "normal", "reason": "no_verified_evidence"}]
        if gate == SufficiencyGateStatus.READY_WITH_GAPS
        else []
    )
    crit_ids = ["req-crit-1"] if gate == SufficiencyGateStatus.BLOCKED else []
    kp = KnowledgePackage(
        original_brief="Enterprise network brief",
        sufficiency_status=gate,
        coverage=100.0 if gate == SufficiencyGateStatus.READY else 50.0 if gate == SufficiencyGateStatus.READY_WITH_GAPS else 0.0,
        confidence=0.9 if gate == SufficiencyGateStatus.READY else 0.4 if gate == SufficiencyGateStatus.READY_WITH_GAPS else 0.0,
        missing_requirements=missing,
        critical_missing_ids=crit_ids,
        status_counts={
            "retrieved": 2,
            "accepted": 2 if gate == SufficiencyGateStatus.READY else 1 if gate == SufficiencyGateStatus.READY_WITH_GAPS else 0,
            "rejected": 0,
            "pending": 0,
            "missing_evidence": len(missing),
        },
    )
    akaa_payload = {
        "audit_id": str(uuid4()),
        "sufficiency_status": gate.value,
        "coverage": kp.coverage,
        "confidence": kp.confidence,
        "termination": "sufficient" if gate == SufficiencyGateStatus.READY else "budget_exhausted",
        "used_evidence_ids": [],
        "evidence": [],
        "mappings": [],
        "decision": {
            "sufficient": gate == SufficiencyGateStatus.READY,
            "coverage": kp.coverage,
            "confidence": kp.confidence,
            "contradiction_gate": True,
            "requirements": [],
        },
        "specification": {"objective": "Enterprise network brief", "requirements": [], "domains": ["network"]},
        "evidence_summary": {
            "retrieved": 2,
            "eligible": 2 if gate == SufficiencyGateStatus.READY else 0,
            "accepted": 2 if gate == SufficiencyGateStatus.READY else 1 if gate == SufficiencyGateStatus.READY_WITH_GAPS else 0,
            "rejected": 0,
            "pending": 0,
            "expired": 0,
            "insufficient": 0,
            "missing_evidence": len(missing),
            "duplicates_removed": 0,
        },
        "knowledge_package": kp.model_dump(mode="json"),
        "retained_ids": [],
    }
    ev = LearningEvidence(
        schema_version=3,
        analysis="deterministic",
        retrieval="lexical_metadata",
        decision="sufficient" if gate == SufficiencyGateStatus.READY else "insufficient",
        research="not_needed" if gate == SufficiencyGateStatus.READY else "user_disabled",
        matches=[],
        sources=[],
        adaptation=["Advisory learning context"],
        limitations=["Missing critical specs"] if gate == SufficiencyGateStatus.BLOCKED else [],
        elapsed_ms=5,
        akaa=akaa_payload,
    )
    from backend.learning.contracts import Requirements
    return LearningRecommendation(
        requirements=Requirements(objective="Enterprise network brief", language="en", category="network", max_agents=6),
        evidence=ev,
        blueprints=[],
    )


# ---------------------------------------------------------------------------
# PART 1 — LEARNING GATE INTEGRITY TESTS
# ---------------------------------------------------------------------------

def test_p1_1_evidence_5d_requires_source_reference_and_never_auto_accepts_retrieved():
    req = SimpleNamespace(id="req-1", domain="network", topic="vlan", freshness_days=90)
    # Item with empty source_id must NEVER be ACCEPTED
    no_src_item = SimpleNamespace(
        id="knowledge:",
        kind="knowledge",
        domain="network",
        topic="vlan",
        text="VLAN isolation standard for enterprise campus networks.",
        verified_at="2026-12-08T00:00:00+00:00",
        source=[{"url": "https://example.org/spec"}],
        reason=None,
    )
    rec_no_src = evaluate_evidence_5d(
        item=no_src_item,
        requirement=req,
        lexical_overlap=0.9,
        supported_criteria_count=3,
        total_mandatory_criteria=3,
        corroborating_sources=2,
        freshness_days=90,
        policy=EvidenceEvaluationPolicy(),
    )
    assert rec_no_src.status == KnowledgeStatus.REJECTED
    assert "missing_source_reference" in rec_no_src.reasons

    # Provisional (retrieved/unverified) experience stays PENDING_EVALUATION, never ACCEPTED
    prov_item = SimpleNamespace(
        id="experience:case-1:network",
        kind="experience",
        domain="network",
        topic="vlan",
        text="Prior unverified draft network team.",
        verified_at="2026-12-08T00:00:00+00:00",
        source=None,
        reason="provisional_experience",
    )
    rec_prov = evaluate_evidence_5d(
        item=prov_item,
        requirement=req,
        lexical_overlap=0.95,
        supported_criteria_count=3,
        total_mandatory_criteria=3,
        corroborating_sources=2,
        freshness_days=90,
    )
    assert rec_prov.status == KnowledgeStatus.PENDING_EVALUATION
    assert rec_prov.status != KnowledgeStatus.ACCEPTED


def test_p1_2_ready_and_ready_with_gaps_proceed_with_accurate_draft_status(clients, monkeypatch):
    admin, _, factory = clients
    with factory() as db:
        ids = seed(db)

    bp = _sample_blueprint("Gated Network Team")

    for gate, expected_draft_status, expected_stage_status in (
        (SufficiencyGateStatus.READY, "validated", "completed"),
        (SufficiencyGateStatus.READY_WITH_GAPS, "draft_with_gaps", "completed_with_gaps"),
    ):
        monkeypatch.setattr(learning_engine, "prepare", lambda *a, g=gate, **kw: (_fake_learning_recommendation(g), None))
        provider = ScriptedArchitect([
            bp,
            {"agents": [_agent_contract("root", cap="coordination")]},
            {"agents": [_agent_contract("mgr", cap="review")]},
            {"agents": [_agent_contract("spec_a", cap="sizing")]},
        ], native=True)
        monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

        sub = str(uuid4())
        r = admin.post(
            f"/api/architect/jobs?submission={sub}",
            json={
                "requirements": "Design an enterprise campus network architecture team.",
                "architect_model_id": ids.architect,
                "learning": {"external_research": False, "retain": False, "model_id": None, "knowledge_mode": "akaa"},
            },
        )
        assert r.status_code == 202
        done = _wait_job(admin, r.json()["id"])
        assert done["state"] == "completed"
        assert done["draft_status"] == expected_draft_status
        assert done["knowledge_sufficiency"] == gate.value
        ks = next(s for s in done["stages"] if s["stage_id"] == "knowledge_sufficiency")
        assert ks["status"] == expected_stage_status
        prop = admin.get(f"/api/architect/jobs/{r.json()['id']}/proposal").json()["proposal"]
        assert prop["draft_status"] == expected_draft_status
        assert prop["knowledge_sufficiency"] == gate.value


def test_p1_3_blocked_halts_before_blueprint_and_requires_explicit_user_override(clients, monkeypatch):
    admin, _, factory = clients
    with factory() as db:
        ids = seed(db)

    bp = _sample_blueprint("Overridden Draft Team")
    learning_calls = {"count": 0}
    llm_calls = {"count": 0}

    def fake_prepare(*a, **kw):
        learning_calls["count"] += 1
        return _fake_learning_recommendation(SufficiencyGateStatus.BLOCKED), None

    def track_llm(req):
        llm_calls["count"] += 1
        prompt = json.loads(req.prompt)["input"]
        if "agents_to_define" not in prompt:
            return bp
        key = prompt["agents_to_define"][0]["key"]
        return {"agents": [_agent_contract(key, cap="network-design")]}

    monkeypatch.setattr(learning_engine, "prepare", fake_prepare)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: ScriptedArchitect([track_llm] * 8, native=True))

    # 1. Default BLOCKED submission MUST halt before team_blueprint (0 LLM calls!)
    sub = str(uuid4())
    r = admin.post(
        f"/api/architect/jobs?submission={sub}",
        json={
            "requirements": "Design a critical zero-SPOF campus core network architecture.",
            "architect_model_id": ids.architect,
            "learning": {"external_research": False, "retain": False, "model_id": None, "knowledge_mode": "akaa"},
        },
    )
    assert r.status_code == 202
    job_id = r.json()["id"]
    blocked = _wait_job(admin, job_id)
    assert blocked["state"] == "blocked"
    assert blocked["knowledge_sufficiency"] == "BLOCKED"
    assert blocked["can_override_gate"] is True
    assert blocked["backend_confirmed"] is False
    assert blocked["critical_missing_ids"] == ["req-crit-1"]
    assert len(blocked["missing_requirements"]) == 1
    assert llm_calls["count"] == 0  # NEVER called Team Blueprint LLM!
    by_stage = {s["stage_id"]: s for s in blocked["stages"]}
    assert by_stage["knowledge_sufficiency"]["status"] == "blocked"
    assert by_stage["team_blueprint"]["status"] == "pending"
    assert by_stage["team_assembly"]["status"] == "pending"

    # 2. Attempting resume WITHOUT explicit user override MUST be rejected (409)
    no_override = admin.post(f"/api/architect/jobs/{job_id}/resume", json={})
    assert no_override.status_code == 409

    # 3. Proposal endpoint MUST reject blocked job (409)
    assert admin.get(f"/api/architect/jobs/{job_id}/proposal").status_code == 409

    # 4. Explicit User Override -> reuses learning checkpoint, builds Draft With Unresolved Gaps
    overridden = admin.post(
        f"/api/architect/jobs/{job_id}/resume",
        json={"learning_gate_override": {"approved": True, "reason": "Exploratory architecture draft approved by lead"}},
    )
    assert overridden.status_code == 202
    done = _wait_job(admin, job_id)
    assert done["state"] == "completed"
    assert learning_calls["count"] == 1  # Reused learning checkpoint, did NOT re-run AKAA!
    assert llm_calls["count"] == 4       # Stage 1 + 3 agents ran AFTER explicit override
    assert done["draft_status"] == "draft_with_unresolved_gaps"
    assert done["knowledge_sufficiency"] == "BLOCKED"
    assert done["learning_gate_override"]["approved"] is True
    assert "Exploratory architecture draft" in done["learning_gate_override"]["reason"]

    # Knowledge Sufficiency stage MUST NOT claim passed=True
    done_by_stage = {s["stage_id"]: s for s in done["stages"]}
    assert done_by_stage["knowledge_sufficiency"]["validation_result"]["passed"] is False
    assert done_by_stage["knowledge_sufficiency"]["validation_result"]["user_override"] is True

    # Final Proposal MUST be flagged Draft With Unresolved Gaps & NOT certified valid!
    prop = admin.get(f"/api/architect/jobs/{job_id}/proposal").json()["proposal"]
    assert prop["draft_status"] == "draft_with_unresolved_gaps"
    assert prop["knowledge_sufficiency"] == "BLOCKED"
    assert prop["validation"]["valid"] is False
    assert any(e["code"] == "learning_gate_blocked_override" for e in prop["validation"]["errors"])


# ---------------------------------------------------------------------------
# PART 2 — DETERMINISTIC FAULT-INJECTION TRUNCATION RECOVERY TESTS
# ---------------------------------------------------------------------------

def test_p2_fault_injection_stage1_and_stage2_truncation_recovery(database, monkeypatch):
    ids, _, cloud_model_id = _seed_dual_models(database)
    cloud_conn = database.get(ProviderConnection, database.get(ProviderModel, cloud_model_id).provider_connection_id)
    cloud_conn.secret_id = "dummy-secret"
    database.commit()
    monkeypatch.setattr("backend.services.architect_multistage_runner.SecretService.reveal", lambda self, sid: "test-key")

    user = User(username="p2", username_key="p2", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    bp = _sample_blueprint("Fault-Injected Recovery Team", extra_spec=True)  # 4 agents
    # Fault 1: Stage 1 truncated mid-JSON with missing closing bracket + finish_reason="length"
    s1_cut = json.dumps(bp)[:180]
    assert detect_truncation(s1_cut, finish_reason="length").missing_closing is True

    # Fault 2: Stage 2 batch [root, mgr] -> root complete, mgr cut mid-string + finish_reason="length"
    complete_root = json.dumps(_agent_contract("root", cap="coordination"))
    s2_cut = '{"agents": [' + complete_root + ', {"key": "mgr", "instructions": "Review outputs carefully'
    salvaged, missing = extract_complete_agent_objects(s2_cut, ["root", "mgr"])
    assert list(salvaged.keys()) == ["root"] and missing == ["mgr"]

    # Fault 3: spec_a missing required field `review`
    bad_spec_a = _agent_contract("spec_a", cap="sizing")
    bad_spec_a.pop("review")

    provider = ScriptedArchitect([
        ProviderResponse(content=s1_cut, provider="gemini", model="models/gemini-3-flash-preview", finish_reason="length"),
        bp,  # Stage 1 recovered
        ProviderResponse(content=s2_cut, provider="gemini", model="models/gemini-3-flash-preview", finish_reason="length"),
        {"agents": [_agent_contract("mgr", cap="review")]},      # Targeted continuation ONLY for mgr (root NOT re-sent!)
        {"agents": [bad_spec_a]},                                # Missing required field `review`
        {"agents": [_agent_contract("spec_a", cap="sizing")]},   # Repaired spec_a
        {"agents": [_agent_contract("spec_b", cap="security")]}, # Clean spec_b
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    req = ArchitectRequest(requirements="Build a 4-agent team proving deterministic truncation recovery.", architect_model_id=cloud_model_id)
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert len(signed.proposal.draft.agents) == 4
    # Verify Stage 2 targeted continuation requested ONLY ["mgr"] (never regenerated salvaged "root")
    mgr_recovery_prompt = json.loads(provider.requests[3].prompt)
    assert [a["key"] for a in mgr_recovery_prompt["input"]["agents_to_define"]] == ["mgr"]
    # Verify retry history recorded truncation recovery on both Stage 1 and Stage 2
    by_stage = {s["stage_id"]: s for s in signed.proposal.pipeline_trace}
    assert any(r["truncated"] for r in by_stage["team_blueprint"]["retry_history"])
    assert any(r["truncated"] for r in by_stage["agent_definition"]["retry_history"])


# ---------------------------------------------------------------------------
# PART 3 — PROVIDER FAILOVER ACROSS ALL 7 FAILURE CATEGORIES
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "category",
    ["rate_limit", "quota_exhausted", "timeout", "network", "model_unavailable", "context_overflow", "truncation_ceiling"],
)
def test_p3_provider_failover_all_7_categories(database, monkeypatch, category):
    ids, _, cloud_model_id = _seed_dual_models(database)
    cloud_conn = database.get(ProviderConnection, database.get(ProviderModel, cloud_model_id).provider_connection_id)
    cloud_conn.secret_id = "dummy-secret"
    database.commit()
    monkeypatch.setattr("backend.services.architect_multistage_runner.SecretService.reveal", lambda self, sid: "test-key")

    # 1. Pure selection verification: ineligible or insufficient-context model NEVER chosen
    bad_choice = select_failover_candidate(
        error_category=category,
        current_model_id="primary",
        tried_model_ids={"primary"},
        candidates=[
            {"id": "ineligible", "model_id": "bad", "provider_connection_id": "c1", "provider_type": "ollama",
             "architect_eligible": False, "effective_context_limit": 1048576, "supports_tools": True},
            {"id": "too-small", "model_id": "small-4k", "provider_connection_id": "c1", "provider_type": "ollama",
             "architect_eligible": True, "effective_context_limit": 4096, "supports_tools": True},
        ],
        required_context_tokens=16384,
    )
    assert bad_choice.should_failover is False

    # 2. End-to-end Fault Injection: Primary succeeds Stage 1 & root, fails on mgr -> Backup takes over seamlessly!
    user = User(username=f"p3_{category}", username_key=f"p3_{category}", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    bp = _sample_blueprint(f"Failover {category} Team")
    primary_seen_keys: list[str] = []
    backup_seen_keys: list[str] = []
    stage1_calls = {"count": 0}

    def make_error():
        if category == "rate_limit":
            return ProviderRateLimitError("429 rate limit")
        if category == "quota_exhausted":
            err = ProviderRateLimitError("quota exceeded")
            err.traffic_diagnostic = {"category": "quota_exhausted"}
            return err
        if category == "timeout":
            return ProviderTimeoutError("read timed out")
        if category == "network":
            return ProviderNetworkError("connection reset")
        if category == "model_unavailable":
            err = ProviderError("model not found")
            err.traffic_diagnostic = {"category": "model_unavailable"}
            return err
        if category == "context_overflow":
            return TokenBudgetError({"effective_context_limit": 8192, "estimated_input_tokens": 12000})
        return ProviderResponse(content='{"name": "Cut', provider="ollama", model="architect-text", finish_reason="length")

    def factory_fn(connection, model_id, credential):
        if model_id == "architect-text":
            def primary_fn(req):
                prompt = json.loads(req.prompt)["input"]
                if "agents_to_define" not in prompt:
                    stage1_calls["count"] += 1
                    if category == "truncation_ceiling":
                        return make_error()
                    return bp
                key = prompt["agents_to_define"][0]["key"]
                primary_seen_keys.append(key)
                if key == "root":
                    return {"agents": [_agent_contract("root", cap="coordination")]}
                raise make_error()
            return ScriptedArchitect([primary_fn] * 8, native=True)
        else:
            def backup_fn(req):
                prompt = json.loads(req.prompt)["input"]
                if "agents_to_define" not in prompt:
                    stage1_calls["count"] += 1
                    return bp
                keys = [a["key"] for a in prompt["agents_to_define"]]
                backup_seen_keys.extend(keys)
                return {"agents": [_agent_contract(k, cap="failover-verified") for k in keys]}
            return ScriptedArchitect([backup_fn] * 8, native=True)

    monkeypatch.setattr(team_architect, "create_generation_provider", factory_fn)
    req = ArchitectRequest(requirements=f"Design a failover team for {category} testing.", architect_model_id=ids.architect)
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert signed.proposal.validation.valid is True
    assert signed.proposal.provenance.model_id == "models/gemini-3-flash-preview"
    if category != "truncation_ceiling":
        assert stage1_calls["count"] == 1        # Stage 1 NOT re-executed after failover!
        assert "root" not in backup_seen_keys    # Already-checkpointed `root` NOT regenerated!
        assert "mgr" in backup_seen_keys         # Backup continued from failed `mgr`!


# ---------------------------------------------------------------------------
# PART 5 — LARGE BRIEF (6K / 10K / 30K / 60K / 100K) & MULTI-AGENT (3 / 4 / 6 / 10) STRESS TESTS
# ---------------------------------------------------------------------------

def _build_brief_of_size(target_chars: int) -> str:
    header = (
        "# Enterprise Architecture Program Specification\n"
        "Objective: Design a reliable multi-agent engineering team.\n"
        "Constraint: Must maintain zero single point of failure and strict VLAN isolation.\n\n"
    )
    blocks = [header]
    i = 1
    while sum(len(b) for b in blocks) < target_chars:
        blocks.append(
            f"## Requirement {i}: Subsystem Control Area {i}\n"
            f"- Functional requirement {i}: Deliver sizing, topology, and verification checklist for zone {i}.\n"
            f"- Security constraint {i}: Must encrypt east-west traffic and isolate guest/IoT VLANs in zone {i}.\n\n"
        )
        i += 1
    return "".join(blocks)[:target_chars]


@pytest.mark.parametrize("char_size", [6000, 10000, 30000, 60000, 100000])
def test_p5_large_brief_stress_matrix_6k_to_100k(char_size):
    brief = _build_brief_of_size(char_size)
    assert len(brief) == char_size

    # Verify ArchitectRequest accepts up to 100,000 chars
    req = ArchitectRequest(requirements=brief, architect_model_id="m-1")
    assert len(req.requirements) <= 100000

    # Test against constrained 8K local model AND 32K Ollama model
    local_8k = discover_model_context(
        model_id="local-8k", provider_type="ollama",
        metadata_json={"details": {"context_length": 8192}},
        policy={"architect_output_ceiling": 2048},
    )
    budget_8k = calculate_stage_budget(local_8k, stage_id="team_blueprint", system_prompt="Design blueprint.", input_payload=brief)
    t0 = monotonic()
    cons = chunk_and_consolidate_brief(brief, available_input_budget=max(512, budget_8k.available_input_budget))
    elapsed_ms = (monotonic() - t0) * 1000

    assert cons.preservation_verified is True
    assert cons.consolidated_tokens <= max(512, budget_8k.available_input_budget)
    if char_size >= 10000:
        assert cons.was_chunked is True
        assert cons.chunk_count >= 2
    assert elapsed_ms < 5000  # Fast deterministic chunking even at 100K chars


@pytest.mark.parametrize("agent_count", [3, 4, 6, 10])
def test_p5_multi_agent_stress_matrix_3_4_6_10_agents(database, monkeypatch, agent_count):
    ids = seed(database)
    user = User(username=f"p5_{agent_count}", username_key=f"p5_{agent_count}", password_hash="x", is_admin=True)
    database.add(user)
    database.commit()

    # Construct valid hierarchy of exact agent_count (3, 4, 6, 10)
    agents = [{
        "key": "root", "role": "root", "parent": None, "name": "Program Root",
        "description": "Coordinate delivery", "responsibilities": ["Final synthesis"], "task_summary": "Lead program",
    }]
    if agent_count <= 4:
        managers = ["mgr1"]
    elif agent_count == 6:
        managers = ["mgr1", "mgr2"]
    else:
        managers = ["mgr1", "mgr2", "mgr3"]
    for m in managers:
        agents.append({
            "key": m, "role": "manager", "parent": "root", "name": f"Manager {m}",
            "description": f"Manage {m}", "responsibilities": [f"Review {m}"], "task_summary": f"Oversee {m}",
        })
    spec_needed = agent_count - 1 - len(managers)
    for idx in range(spec_needed):
        parent_mgr = managers[idx % len(managers)]
        agents.append({
            "key": f"spec{idx+1}", "role": "specialist", "parent": parent_mgr, "name": f"Specialist {idx+1}",
            "description": f"Deliver track {idx+1}", "responsibilities": [f"Execute track {idx+1}"], "task_summary": f"Track {idx+1}",
        })
    assert len(agents) == agent_count
    bp = {
        "name": f"{agent_count}-Agent Architecture Team",
        "description": f"Team of {agent_count} agents",
        "objectives": ["Deliver full architecture"],
        "assumptions": ["Specs confirmed"],
        "clarifications": [],
        "agents": agents,
        "execution": {"max_manager_revisions": 1, "max_final_revisions": 1, "constraints": []},
    }

    def responder(req):
        prompt = json.loads(req.prompt)["input"]
        if "agents_to_define" not in prompt:
            return bp
        keys = [a["key"] for a in prompt["agents_to_define"]]
        return {"agents": [_agent_contract(k, cap=f"cap-{k}") for k in keys]}

    provider = ScriptedArchitect([responder] * (agent_count + 4), native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: provider)

    req = ArchitectRequest(
        requirements=f"Design a {agent_count}-agent enterprise engineering team with clear parallel tracks.",
        architect_model_id=ids.architect,
        max_agents=agent_count,
    )
    signed = team_architect.TeamArchitect(database, user).generate_multistage(req, Event())
    assert signed.proposal.backend_confirmed is True
    assert signed.proposal.validation.valid is True
    assert len(signed.proposal.draft.agents) == agent_count
    assert len(signed.proposal.pipeline_trace) == 9
    assert len(signed.proposal.dependency_dag["parallel_groups"]) == 3
    assert len(signed.proposal.dependency_dag["parallel_groups"][0]) == spec_needed  # All specialists parallel in Wave 1!
