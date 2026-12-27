"""Regression tests for Final Stability & Human-Friendly UX Fix Sprint (Items #1, #2, #3B, #4)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.learning.adaptive_research import (
    build_research_plan,
    sanitize_search_query,
    validate_search_query,
)
from backend.learning.open_domain import (
    DomainDescriptor,
    OpenDomainAnalysisPayload,
    OpenDomainRequirementDraft,
    UserIntentAnalysis,
    deterministic_open_domain_analyse,
    validate_and_repair_requirements,
)
from backend.schemas.architect import (
    ApprovedTool,
    ApprovedToolCreation,
    ArchitectCatalog,
    ArchitectModel,
    ArchitectTool,
    ProposedToolCreation,
)
from backend.schemas.tree import AgentType
from backend.services.architect_multistage import (
    Stage1BlueprintOutput,
    normalize_stage1_blueprint_output,
    normalize_stage2_batch_output,
    repair_stage1_blueprint_topology,
    validate_blueprint_structure,
)


# ---------------------------------------------------------------------------
# Item #2: Stage 1 orphan Manager repair & verbose clamping + Stage 2 tool alias mapping
# ---------------------------------------------------------------------------

def test_normalize_stage1_clamps_overlong_assumptions_and_strings():
    raw = {
        "name": "A" * 200,
        "description": "D" * 600,
        "objectives": ["O" * 300],
        "assumptions": ["X" * 520],
        "agents": [
            {"key": "root", "role": "root", "parent": None, "name": "Root", "description": "R" * 450, "responsibilities": ["Lead"]},
            {"key": "mgr", "role": "manager", "parent": "root", "name": "Mgr", "description": "Manage", "responsibilities": ["Manage"]},
            {"key": "spec", "role": "specialist", "parent": "mgr", "name": "Spec", "description": "Work", "responsibilities": ["Execute"]},
        ],
    }
    norm = normalize_stage1_blueprint_output(raw)
    bp = Stage1BlueprintOutput.model_validate(norm)
    assert len(bp.assumptions[0]) <= 380
    assert len(bp.name) <= 120
    assert validate_blueprint_structure(bp, max_agents=6, exact_agents=3) == []


def test_repair_stage1_topology_fixes_orphan_manager_preserving_exact_count():
    # Exact reproduction of DB failures: 4 agents with orphan mgr_verify
    bp4 = Stage1BlueprintOutput.model_validate({
        "name": "Calc Team",
        "description": "Calculate and verify.",
        "objectives": ["Compute 23*17 and save markdown"],
        "agents": [
            {"key": "root", "role": "root", "parent": None, "name": "Root", "description": "Lead", "responsibilities": ["Coordinate"]},
            {"key": "mgr_calc", "role": "manager", "parent": "root", "name": "Calc Manager", "description": "Oversee calc", "responsibilities": ["Review calc"]},
            {"key": "spec_calc", "role": "specialist", "parent": "mgr_calc", "name": "Calc Specialist", "description": "Run calc", "responsibilities": ["Calculate 23*17"]},
            {"key": "mgr_verify", "role": "manager", "parent": "root", "name": "Verify Manager", "description": "Verify output", "responsibilities": ["Verify markdown report"]},
        ],
    })
    assert any("mgr_verify" in e for e in validate_blueprint_structure(bp4, max_agents=4, exact_agents=4))
    repaired4 = repair_stage1_blueprint_topology(bp4, max_agents=4, exact_agents=4)
    assert validate_blueprint_structure(repaired4, max_agents=4, exact_agents=4) == []
    assert len(repaired4.agents) == 4
    verify_agent = next(a for a in repaired4.agents if a.key == "mgr_verify")
    assert verify_agent.role == AgentType.SPECIALIST
    assert verify_agent.parent == "mgr_calc"

    # 3-agent case where both non-root agents were labeled manager (0 specialists)
    bp3 = Stage1BlueprintOutput.model_validate({
        "name": "Three Role Team",
        "description": "3-agent team",
        "objectives": ["Deliver summary"],
        "agents": [
            {"key": "root", "role": "root", "parent": None, "name": "Root", "description": "Lead", "responsibilities": ["Lead"]},
            {"key": "mgr_a", "role": "manager", "parent": "root", "name": "Manager A", "description": "Review", "responsibilities": ["Review"]},
            {"key": "mgr_b", "role": "manager", "parent": "root", "name": "Manager B", "description": "Execute", "responsibilities": ["Execute"]},
        ],
    })
    repaired3 = repair_stage1_blueprint_topology(bp3, max_agents=3, exact_agents=3)
    assert validate_blueprint_structure(repaired3, max_agents=3, exact_agents=3) == []
    assert len(repaired3.agents) == 3


def test_normalize_stage2_reconciles_tool_names_to_real_catalog_uuids():
    calc_uuid = "11111111-1111-4111-8111-111111111111"
    art_uuid = "22222222-2222-4222-8222-222222222222"
    catalog = {
        calc_uuid: ArchitectTool(
            id=calc_uuid, name="Calculator", type="builtin",
            capabilities=["builtin", "calculator"], description="Math",
        ),
        art_uuid: ArchitectTool(
            id=art_uuid, name="Artifact Output", type="artifact",
            capabilities=["artifact"], description="Files", catalog_package_id="artifact-output",
        ),
    }
    slot = SimpleNamespace(role="specialist", name="Calc Spec", task_summary="Compute and write report", responsibilities=["Compute"])
    raw = {
        "agents": [{
            "key": "spec",
            "instructions": "Calculate exact numbers and produce a markdown file.",
            "review": "Verify calculation and file.",
            "capabilities": ["calculate-values", "create-report"],
            "tools": [
                {"tool_id": "Calculator", "reason": "Calculate 23*17"},
                {"tool_id": "artifact-output", "reason": "Create markdown"},
                {"tool_id": "invented_shell_tool", "reason": "Should be dropped"},
            ],
        }],
    }
    normalized = normalize_stage2_batch_output(
        raw,
        ["spec"],
        {"spec": slot},
        normalized_brief="calculate 23*17 and create markdown",
        allowed_tool_ids=set(catalog),
        catalog_tools=catalog,
    )
    tool_ids = [t["tool_id"] for t in normalized["agents"][0]["tools"]]
    assert tool_ids == [calc_uuid, art_uuid]


# ---------------------------------------------------------------------------
# Item #4: Self-Learning Route 3 boilerplate, QA code, & meta-constraint sanitization
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "brief,expected_domain",
    [
        (
            "[DOT-LONG] QA-2743-47-C Design a three-role expert team to produce an evidence-based public-reference checklist for indoor air quality. Use official or academic sources, general recommendations only.",
            "indoor_air_quality",
        ),
        (
            "[DOT-LONG] QA-2743-39-C Design a three-role expert team to produce an evidence-based public-reference checklist for office ergonomics. Use official or academic sources, general recommendations only.",
            "office_ergonomics",
        ),
        (
            "[FINAL-FIX] QA-9999-C ออกแบบทีมผู้เชี่ยวชาญ 3 คนเพื่อจัดทำเช็กลิสต์จากหลักฐานสาธารณะเรื่องคุณภาพอากาศภายในอาคาร อ้างอิงแหล่งวิชาการหรือหน่วยงานรัฐ เน้นคำแนะนำทั่วไป ไม่ลงมือปฏิบัติจริง",
            "indoor_air_quality",
        ),
        (
            "[FINAL-FIX] QA-9999-C ออกแบบทีมผู้เชี่ยวชาญ 3 คนเพื่อจัดทำเช็กลิสต์จากหลักฐานสาธารณะเรื่องการยศาสตร์สำนักงานและการจัดโต๊ะทำงาน อ้างอิงแหล่งวิชาการหรือหน่วยงานรัฐ เน้นคำแนะนำทั่วไป",
            "office_ergonomics",
        ),
    ],
)
def test_open_domain_and_research_queries_have_zero_boilerplate_or_qa_leaks(brief: str, expected_domain: str):
    payload = deterministic_open_domain_analyse(brief, max_agents=3)
    assert payload.intent.primary_domain.domain_name == expected_domain
    assert "qa_" not in payload.intent.primary_domain.domain_name
    assert "three_role" not in payload.intent.primary_domain.domain_name

    dk_reqs = [r for r in payload.requirements if r.category == "DOMAIN_KNOWLEDGE"]
    assert dk_reqs, "Expected at least one genuine DOMAIN_KNOWLEDGE requirement"
    for r in dk_reqs:
        # General recommendations / source policy must never become a standalone DOMAIN_KNOWLEDGE requirement
        assert "recommendations only" not in r.title.casefold()
        assert "qa-2743" not in r.title.casefold()
        assert "qa-9999" not in r.title.casefold()

    intent_dict = payload.intent.model_dump(mode="json")
    for idx, req in enumerate(dk_reqs):
        req_stub = SimpleNamespace(
            id=f"req-{idx}",
            title=req.title,
            description=req.description,
            domain=req.domain,
            subdomain=req.subdomain,
            topic=req.subdomain or req.domain,
            search_concepts=req.search_concepts,
            required_knowledge=req.required_knowledge,
            acceptance_criteria=req.acceptance_criteria,
            excluded_contexts=payload.intent.primary_domain.excluded_contexts,
        )
        plan = build_research_plan(req_stub, intent=intent_dict)
        all_queries = [plan.primary_query, *plan.alternative_queries]
        for q in all_queries:
            ql = q.casefold()
            for forbidden in ("qa-9999", "qa-2743", "dot-long", "final-fix", "ออกแบบทีม", "recommendations only", "three-role"):
                assert forbidden not in ql, f"Leaked '{forbidden}' into query: {q}"
            # Never append English "documentation" to raw Thai sentences
            if any("\u0e00" <= ch <= "\u0e7f" for ch in q):
                assert "documentation" not in ql
        decision = validate_search_query(plan.primary_query, req=req_stub, brief=brief, intent=intent_dict)
        assert decision.valid, f"Primary query rejected: {plan.primary_query} ({decision.reason})"


def test_reclassify_general_recommendations_clause_out_of_domain_knowledge():
    brief = "[FINAL-FIX] QA-9999-C Design a three-role expert team for indoor air quality. Use official or academic sources, general recommendations only."
    bad_payload = OpenDomainAnalysisPayload(
        intent=UserIntentAnalysis(
            user_goal="Indoor air quality checklist",
            primary_domain=DomainDescriptor(
                domain_name="qa_9999_c_three_role",
                display_name="QA 9999 C Three Role",
                search_concepts=["QA-9999-C three-role checklist"],
            ),
        ),
        requirements=[
            OpenDomainRequirementDraft(
                title="Use official or academic sources, general recommendations only",
                description="Use official or academic sources, general recommendations only, no actual implementation.",
                category="DOMAIN_KNOWLEDGE",
                domain="qa_9999_c_three_role",
                critical=True,
            ),
        ],
    )
    repaired, _ = validate_and_repair_requirements(brief, bad_payload)
    assert repaired.intent.primary_domain.domain_name == "indoor_air_quality"
    meta_reqs = [r for r in repaired.requirements if "general recommendations only" in r.description.casefold()]
    assert all(r.category == "QUALITY_CONSTRAINT" and not r.critical for r in meta_reqs)
    assert sanitize_search_query("[FINAL-FIX] QA-9999-C ออกแบบทีมผู้เชี่ยวชาญ indoor air quality") == "indoor air quality"


# ---------------------------------------------------------------------------
# Item #3B: Local Ollama transient model-switch retry in primary_assistant._operation
# ---------------------------------------------------------------------------

def test_primary_assistant_retries_local_ollama_once_without_cloud_fallback(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from threading import Event

    from agenttree.core.execution_control import ExecutionControl
    from agenttree.core.model_recovery import CallBudget, Candidate, RecoveryPolicy
    from agenttree.providers.exceptions import ProviderTimeoutError
    from backend.services import primary_assistant as pa

    local_conn = SimpleNamespace(id="conn-local", provider_type="ollama", base_url="http://127.0.0.1:11434")
    local_model = SimpleNamespace(
        id="model-local",
        model_id="qwen3-fast-32k:latest",
        provider_connection_id="conn-local",
        provider_connection=local_conn,
        metadata_json="{}",
    )
    cand = Candidate(None, local_model.model_id, local_conn.id, frozenset({"primary_assistant"}), False)
    recovery = RecoveryPolicy(cand, (), CallBudget(4), attempts=2, switches=0, mode=0, threshold=3, cooldown=30)
    control = ExecutionControl(Event(), datetime.now(timezone.utc) + timedelta(seconds=120))
    metrics = {"started": 0.0, "model_calls": 0}

    call_count = 0

    def fake_generate(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise ProviderTimeoutError("Ollama cold model swap timed out")
        return pa.DirectReply("Recovered after model swap")

    monkeypatch.setattr(pa, "_generate", fake_generate)
    monkeypatch.setattr("time.sleep", lambda *_a, **_k: None)

    result, selected = pa._operation(
        [(local_model, {"local_seconds": 120, "transport_seconds": 120}, cand, None)],
        recovery,
        control,
        {"current_message": "hi"},
        lambda *_a: None,
        metrics,
        classify=False,
    )
    assert isinstance(result, pa.DirectReply)
    assert result.content == "Recovered after model swap"
    assert selected == cand
    assert call_count == 2
    assert metrics.get("local_retry_count") == 1


# ---------------------------------------------------------------------------
# Item #1: Warm bind_existing on local Ollama (tools="unknown") passes save() & validation
# ---------------------------------------------------------------------------

def test_warm_bind_existing_on_local_ollama_unknown_tools_passes_while_unsupported_blocked(monkeypatch):
    from datetime import datetime, timezone

    from backend.services.errors import RunRequestError
    from backend.services.team_architect import TeamArchitect

    tool_id = "33333333-3333-4333-8333-333333333333"
    agent_id = "agent-spec-1"
    provider_conn_id = "conn-ollama-1"
    model_id_str = "qwen3-fast-32k:latest"

    def _make_catalog(tools_cap: str, include_tool: bool = True) -> ArchitectCatalog:
        return ArchitectCatalog(
            models=[
                ArchitectModel(
                    id="pm-1",
                    provider_connection_id=provider_conn_id,
                    provider_name="Local Ollama",
                    provider_type="ollama",
                    local_endpoint=True,
                    model_id=model_id_str,
                    label=model_id_str,
                    roles=[AgentType.ROOT, AgentType.MANAGER, AgentType.SPECIALIST],
                    qualification_status="qualified",
                    architect_eligible=True,
                    learning_eligible=True,
                    tools=tools_cap,
                    streaming="unsupported",
                ),
            ],
            tools=(
                [ArchitectTool(id=tool_id, name="Calculator", type="builtin", capabilities=["builtin", "calculator"])]
                if include_tool
                else []
            ),
            can_view_models=True,
            can_view_tools=True,
        )

    proposal = SimpleNamespace(
        id="proposal-warm-1",
        requirements="คำนวณ 23*17",
        learning=None,
        provenance=SimpleNamespace(
            generated_at=datetime.now(timezone.utc),
            provider_connection_id=provider_conn_id,
            model_id=model_id_str,
            model_dump=lambda mode="json": {"design_model": model_id_str},
        ),
        agents=[
            SimpleNamespace(
                agent_id=agent_id,
                tools=[SimpleNamespace(tool_id=tool_id, can_bind=True)],
                tool_need=None,
                requires_streaming=False,
            ),
        ],
        proposed_tools=[
            ProposedToolCreation(
                proposal_tool_id=f"bind:{tool_id}",
                action="bind_existing",
                name="Calculator",
                tool_type="builtin",
                description="Calculator",
                reason="Reuse Calculator",
                risk_level="read_only",
                target_agent_ids=[agent_id],
                existing_tool_id=tool_id,
            ),
        ],
        draft=SimpleNamespace(
            name="Warm Team",
            agents=[
                SimpleNamespace(
                    id=agent_id,
                    agent_type="specialist",
                    provider_connection_id=provider_conn_id,
                    model_id=model_id_str,
                    system_instruction="Execute math calculations.",
                    model_copy=lambda update=None: SimpleNamespace(**(update or {})),
                ),
            ],
            model_copy=lambda update=None: SimpleNamespace(**(update or {})),
        ),
    )

    save_req = SimpleNamespace(
        proposal=proposal,
        receipt="valid-receipt",
        name=None,
        approved_tools=[ApprovedTool(agent_id=agent_id, tool_id=tool_id)],
        approved_tool_creations=[ApprovedToolCreation(proposal_tool_id=f"bind:{tool_id}", enabled=True)],
    )

    db_mock = MagicMock()
    db_mock.get.return_value = None
    architect = TeamArchitect(db_mock, SimpleNamespace(id="u-1", is_admin=True))
    monkeypatch.setattr("backend.services.team_architect._receipt", lambda *_a, **_k: "valid-receipt")

    # Case 1: tools="unsupported" MUST still fail-closed with 409 ARCHITECT_CATALOG_CHANGED
    monkeypatch.setattr("backend.services.team_architect.available_catalog", lambda *_a, **_k: _make_catalog("unsupported"))
    with pytest.raises(RunRequestError) as exc_unsup:
        architect.save(save_req)
    assert exc_unsup.value.error_code == "ARCHITECT_CATALOG_CHANGED"

    # Case 2: External catalog tampering (tool removed) MUST still fail-closed with 409 ARCHITECT_CATALOG_CHANGED
    monkeypatch.setattr("backend.services.team_architect.available_catalog", lambda *_a, **_k: _make_catalog("unknown", include_tool=False))
    with pytest.raises(RunRequestError) as exc_removed:
        architect.save(save_req)
    assert exc_removed.value.error_code == "ARCHITECT_CATALOG_CHANGED"

    # Case 3: Local Ollama (tools="unknown") with connected bind_existing tool MUST pass and record provenance!
    captured = {}

    class _FakeProvisioner:
        def __init__(self, *_a, **_k):
            pass

        def provision(self, *_a, **_k):
            return SimpleNamespace(
                resolved_bindings={agent_id: [tool_id]},
                all_bound_tool_ids=lambda: {tool_id},
                summary=lambda: {"created_tool_ids": [], "reused_tool_ids": [tool_id], "needs_setup_tool_ids": [], "warnings": [], "failed_items": []},
            )

    class _FakeTreeService:
        def __init__(self, *_a, **_k):
            pass

        def create(self, draft, *, user, tree_id, architect_provenance, conversation_owner_id=None):
            captured["provenance"] = architect_provenance
            return SimpleNamespace(id=tree_id)

    monkeypatch.setattr("backend.services.team_architect.available_catalog", lambda *_a, **_k: _make_catalog("unknown", include_tool=True))
    monkeypatch.setattr("backend.services.architect_tool_provisioning.ArchitectToolProvisioningService", _FakeProvisioner)
    monkeypatch.setattr("backend.services.team_architect.TreeService", _FakeTreeService)

    saved = architect.save(save_req)
    assert saved.id == "proposal-warm-1"
    assert agent_id in captured["provenance"]["provisioned_tool_agent_ids"]


def test_lifecycle_has_resolvable_tool_approval_allows_local_unknown_but_blocks_unsupported():
    from backend.schemas.tree import ValidationIssue
    from backend.services.team_lifecycle import _has_resolvable_tool_approval

    agent_id = "agent-mgr-1"
    tool_id = "44444444-4444-4444-8444-444444444444"

    def _blueprint(tools_cap: str, *, requires_streaming: bool = False):
        return SimpleNamespace(
            validation=SimpleNamespace(
                valid=False,
                errors=[
                    ValidationIssue(
                        step="architect",
                        code="architect_model_feature_required",
                        agent_id=agent_id,
                        message="Tool calling verification needed",
                    ),
                    ValidationIssue(
                        step="architect",
                        code="architect_tool_approval_required",
                        agent_id=agent_id,
                        message="Needs builtin Tool",
                    ),
                ],
            ),
            agents=[
                SimpleNamespace(
                    agent_id=agent_id,
                    model=SimpleNamespace(tools=tools_cap),
                    requires_streaming=requires_streaming,
                    tools=[],
                ),
            ],
            proposed_tools=[
                ProposedToolCreation(
                    proposal_tool_id=f"bind:{tool_id}",
                    action="bind_existing",
                    name="Calculator",
                    tool_type="builtin",
                    description="Calculator",
                    reason="Reuse Calculator",
                    risk_level="read_only",
                    target_agent_ids=[agent_id],
                    existing_tool_id=tool_id,
                ),
            ],
        )

    assert _has_resolvable_tool_approval(_blueprint("unknown")) is True
    assert _has_resolvable_tool_approval(_blueprint("unsupported")) is False
    assert _has_resolvable_tool_approval(_blueprint("unknown", requires_streaming=True)) is False
