"""Offline regression tests for the 4 bugs discovered in Live Part 2 AI Team Architect verification + CI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.schemas.architect import AgentType
from backend.schemas.conversation import (
    LifecycleAuthorization,
    Question,
    RequirementSpecification,
    RoutingDecision,
)
from backend.services.architect_configuration import explicit_team_size
from backend.services.architect_multistage import (
    Stage1BlueprintOutput,
    Stage1BlueprintSlot,
    Stage2AgentContract,
    off_domain_capabilities,
    validate_agent_contract,
    validate_blueprint_structure,
)
from backend.services.errors import RunRequestError
from backend.services.team_pipeline import (
    AgentDefinition,
    BlueprintAgentSlot,
    DependencyDAG,
    ModelRegistryEntry,
    TeamBlueprint,
    assign_capabilities_skills_tools,
    brief_forbids_external_tools,
    validate_team_pipeline,
)


STUDIO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Bug #1: Capability Pollution ('network-design') Guard & Prompt Hygiene
# ---------------------------------------------------------------------------


def test_stage2_prompt_contains_no_network_design_example():
    runner_src = (STUDIO_ROOT / "backend/services/architect_multistage_runner.py").read_text(encoding="utf-8")
    assert "'network-design'" not in runner_src
    assert '"network-design"' not in runner_src
    assert "English ASCII lowercase kebab-case" in runner_src
    assert "NEVER use Thai or any non-ASCII characters in capabilities" in runner_src


def test_validate_agent_contract_rejects_thai_non_ascii_capabilities_with_kebab_case_feedback():
    brief = "วางแผนเปิดตัวสินค้าใหม่ แบ่งเป็นแผนกวิจัยตลาดและแผนกการตลาด"
    thai_cap_contract = Stage2AgentContract(
        key="mgr_market",
        instructions="Coordinate marketing plan and promotional content.",
        review="Verify campaign messaging aligns with product launch goals.",
        capabilities=["วางแผนการตลาด", "สร้างเนื้อหาโปรโมต"],
        model_requirement="medium",
    )
    errors = validate_agent_contract(
        thai_cap_contract,
        allowed_tool_ids=set(),
        normalized_brief=brief,
    )
    assert len(errors) == 2
    assert all("non-ASCII" in err and "ASCII lowercase kebab-case" in err for err in errors)
    assert any("วางแผนการตลาด" in err for err in errors)


def test_validate_agent_contract_rejects_off_domain_network_design_for_invoice_brief():
    invoice_brief = (
        "ต้องการสร้างทีม AI สำหรับตรวจยอดใบแจ้งหนี้ คำนวณยอดรวมจริง "
        "และเปรียบเทียบกับยอดที่พิมพ์ในใบแจ้งหนี้ ไม่ต้องใช้เครื่องมือภายนอก"
    )
    polluted_contract = Stage2AgentContract(
        key="mgr",
        instructions="Manage invoice verification and review specialist calculations.",
        review="Verify all invoice line-item sums and discrepancies.",
        capabilities=["network-design"],
        model_requirement="medium",
    )
    errors = validate_agent_contract(
        polluted_contract,
        allowed_tool_ids=set(),
        normalized_brief=invoice_brief,
    )
    assert any("off-domain" in err.lower() and "network-design" in err for err in errors)

    clean_contract = polluted_contract.model_copy(update={"capabilities": ["invoice-verification"]})
    assert validate_agent_contract(clean_contract, allowed_tool_ids=set(), normalized_brief=invoice_brief) == []


def test_validate_agent_contract_allows_network_design_when_brief_is_about_networking():
    network_brief = "ออกแบบระบบเครือข่ายองค์กร พร้อมกำหนด VLAN และ Firewall rules สำหรับสาขาหลัก"
    contract = Stage2AgentContract(
        key="mgr",
        instructions="Coordinate enterprise VLAN and firewall design.",
        review="Check subnet and firewall policy consistency.",
        capabilities=["network-design"],
        model_requirement="medium",
    )
    assert off_domain_capabilities(contract.capabilities, network_brief) == []
    assert validate_agent_contract(contract, allowed_tool_ids=set(), normalized_brief=network_brief) == []


def test_validate_team_pipeline_flags_off_domain_capability_in_stage2():
    model_entry = ModelRegistryEntry(
        provider_connection_id="p1",
        model_id="qwen3-fast-instruct:latest",
        roles=["root", "manager", "specialist"],
        supports_tools=True,
    )
    bp = TeamBlueprint(
        team_objective="Verify invoice arithmetic",
        agent_count=3,
        agents=[
            BlueprintAgentSlot(agent_id="root", role="root", name="Root", parent_id=None, responsibilities=["Coordinate"], task_summary="Coordinate team"),
            BlueprintAgentSlot(agent_id="mgr", role="manager", name="Manager", parent_id="root", responsibilities=["Review"], task_summary="Review invoice math"),
            BlueprintAgentSlot(agent_id="spec", role="specialist", name="Spec", parent_id="mgr", responsibilities=["Calculate"], task_summary="Calculate invoice totals"),
        ],
    )
    defs = {
        "root": AgentDefinition(
            agent_id="root", role="root", name="Root", parent_id=None,
            responsibilities=["Coordinate"], system_instructions="Coordinate invoice verification team end to end.",
            input_contract={"type": "text"}, output_contract={"type": "text"},
            capabilities=["invoice-coordination"], model_selection=model_entry,
        ),
        "mgr": AgentDefinition(
            agent_id="mgr", role="manager", name="Manager", parent_id="root",
            responsibilities=["Review"], system_instructions="Review specialist invoice arithmetic thoroughly.",
            input_contract={"type": "text"}, output_contract={"type": "text"},
            capabilities=["network-design"], model_selection=model_entry,
        ),
        "spec": AgentDefinition(
            agent_id="spec", role="specialist", name="Spec", parent_id="mgr",
            responsibilities=["Calculate"], system_instructions="Calculate invoice subtotals and compare against printed total.",
            input_contract={"type": "text"}, output_contract={"type": "text"},
            capabilities=["invoice-calculation"], model_selection=model_entry,
        ),
    }
    assignments, _ = assign_capabilities_skills_tools(
        agent_definitions=defs, tool_registry=[], skill_registry=[], no_external_tools=True,
    )
    result = validate_team_pipeline(
        blueprint=bp,
        agent_definitions=defs,
        assignments=assignments,
        dag=DependencyDAG(nodes=[], edges=[], parallel_groups=[], has_cycle=False, cycle_nodes=[], review_gates=[]),
        tool_registry=[],
        brief="ตรวจยอดใบแจ้งหนี้และเปรียบเทียบส่วนต่าง",
    )
    assert not result.valid
    assert any(issue.code == "OFF_DOMAIN_CAPABILITY" and issue.agent_id == "mgr" for issue in result.issues)
    assert "stage_2_agents" in result.stages_to_repair


# ---------------------------------------------------------------------------
# Bug #2: Thai Exact-Count Parsing, Handoff Preservation & Stage 3 Enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "brief,expected",
    [
        ("ต้องการสร้างทีมตรวจใบแจ้งหนี้ 1 Root, 1 Manager, 1 Specialist (รวม 3 ตัวพอดี)", 3),
        ("สร้างทีม AI รวม 3 ตัวพอดี ไม่ต้องใช้เครื่องมือภายนอก", 3),
        ("ขอทีม 3 ตัวพอดี สำหรับตรวจเอกสาร", 3),
        ("ขอทีม 4 คนพอดี", 4),
        ("ต้องมี 3 ตัว สำหรับงานนี้", 3),
        ("ออกแบบโครงสร้าง 1 Root, 1 Manager, 1 Specialist สำหรับตรวจยอดใบแจ้งหนี้", 3),
        ("ออกแบบทีม 1 Root, 2 Managers, 2 Specialists", 5),
        ("Create a team of exactly 3 agents.", 3),
    ],
)
def test_explicit_team_size_recognizes_thai_exact_and_role_sum(brief, expected):
    assert explicit_team_size(brief) == expected


@pytest.mark.parametrize(
    "brief",
    [
        "กำหนดให้ทั้งทีมมีจำนวน Agent ไม่เกิน 4 คน",
        "วางแผนเปิดตัวสินค้าใหม่ แบ่งเป็น 2 แผนก (Manager 1 ตัวและ Specialist ในสังกัด) รวมไม่เกิน 6 ตัว",
        "ต้องมีอย่างน้อย 5 แผนกและอย่างน้อย 8 Agents แต่ห้ามมีจำนวน Agents รวมเกิน 3 ตัว",
        "สร้างทีมวิเคราะห์ข้อมูลยอดขาย CSV",
    ],
)
def test_explicit_team_size_ignores_ceilings_and_lower_bounds(brief):
    assert explicit_team_size(brief) is None


def test_explicit_team_size_rejects_conflicting_exact_totals():
    with pytest.raises(RunRequestError) as exc:
        explicit_team_size("ต้องมี 1 Root, 1 Manager, 1 Specialist (รวม 5 ตัวพอดี)")
    assert exc.value.error_code == "ARCHITECT_TEAM_LIMIT"


def test_stage1_blueprint_validation_rejects_4_agents_when_exact_3_required():
    bp_four = Stage1BlueprintOutput(
        name="ทีมตรวจสอบใบแจ้งหนี้",
        description="Invoice checker",
        objectives=["Check invoice totals"],
        agents=[
            Stage1BlueprintSlot(key="root", role=AgentType.ROOT, name="Root", description="Lead team", parent=None, responsibilities=["Lead"]),
            Stage1BlueprintSlot(key="mgr", role=AgentType.MANAGER, name="Mgr", description="Manage team", parent="root", responsibilities=["Manage"]),
            Stage1BlueprintSlot(key="s1", role=AgentType.SPECIALIST, name="S1", description="Calculate subtotals", parent="mgr", responsibilities=["Sum"]),
            Stage1BlueprintSlot(key="s2", role=AgentType.SPECIALIST, name="S2", description="Compare totals", parent="mgr", responsibilities=["Compare"]),
        ],
    )
    errors = validate_blueprint_structure(bp_four, max_agents=3, exact_agents=3)
    assert any("exactly 3 agents" in err for err in errors)

    bp_three = bp_four.model_copy(update={"agents": bp_four.agents[:3]})
    assert validate_blueprint_structure(bp_three, max_agents=3, exact_agents=3) == []


def test_team_lifecycle_design_request_tightens_max_agents_to_exact_size(monkeypatch):
    from backend.services import architect_catalog, team_lifecycle

    model_id = str(uuid4())
    provider_id = str(uuid4())
    msg_id = str(uuid4())
    fake_conn = SimpleNamespace(id=provider_id, status="connected", provider_type="ollama", base_url="http://127.0.0.1:11434")
    fake_model = SimpleNamespace(
        id=model_id,
        provider_connection=fake_conn,
        is_available=True,
        generation_candidate=True,
        qualification_status="qualified",
        model_id="qwen3-fast-instruct:latest",
        metadata_json="{}",
    )
    fake_db = SimpleNamespace(get=lambda cls, ident: fake_model if ident == model_id else None)
    fake_catalog = SimpleNamespace(models=[SimpleNamespace(id=model_id, architect_eligible=True)])
    monkeypatch.setattr(architect_catalog, "available_catalog", lambda db, user: fake_catalog)
    monkeypatch.setattr(team_lifecycle, "_private_local", lambda m: True)

    room = SimpleNamespace(
        messages_json=[
            {
                "id": msg_id,
                "role": "user",
                "text": "ต้องการสร้างทีม AI ตรวจใบแจ้งหนี้ 1 Root, 1 Manager, 1 Specialist (รวม 3 ตัวพอดี)",
                "upload_ids": [],
            }
        ]
    )
    scope = LifecycleAuthorization(
        request_id=uuid4(),
        requirement_version=1,
        action="create_team",
        mode="manual",
        execute=False,
        architect_model_id=model_id,
        knowledge="off",
        max_agents=4,
    )
    frozen = {
        "message_id": msg_id,
        "version": 1,
        "specification": {"objective": "ตรวจใบแจ้งหนี้", "constraints": ["ไม่ต้องใช้เครื่องมือภายนอก"]},
    }
    req = team_lifecycle._design_request(fake_db, room, SimpleNamespace(id="u1"), scope, frozen, [])
    assert req.max_agents == 4  # authorized ceiling preserved; Stage 3 & resolve_design tighten to exact_size
    payload = json.loads(req.requirements)
    assert payload["original_team_size_requirement"] == "Create exactly 3 agents."
    assert "Create exactly 3 agents." in payload["specification"]["constraints"]
    assert explicit_team_size(req.requirements) == 3


# ---------------------------------------------------------------------------
# Bug #3: Thai Clarification Language Preservation & Non-Empty Conflicts
# ---------------------------------------------------------------------------


def test_conversations_complete_enforces_thai_clarification_and_nonempty_conflicts(monkeypatch):
    from backend.services import conversations

    saved_payloads: list[dict] = []

    def fake_finish(db, room, identity, *, state, text="", scopes=None, metrics=None, extra=None, code=None):
        saved_payloads.append({"state": state, "text": text, "extra": extra})
        return True

    monkeypatch.setattr(conversations, "_finish", fake_finish)

    source = {
        "id": "msg-1",
        "role": "user",
        "text": (
            "ต้องการสร้างทีม AI แปลและตรวจทานเอกสารกฎหมาย โดยกำหนดเงื่อนไขว่า "
            "ต้องมีอย่างน้อย 5 แผนกและอย่างน้อย 8 Agents แต่ห้ามมีจำนวน Agents รวมเกิน 3 ตัว "
            "และห้ามมี Manager เลย แต่ต้องมี Manager คอยตรวจทานงานทุกขั้นตอน"
        ),
        "upload_ids": [],
    }
    room = SimpleNamespace(
        id="room-1",
        assistant_json={
            "state": "NEW",
            "active": {
                "id": "reply-1",
                "previous_state": "NEW",
                "expires": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
            },
            "answers": {},
            "asked": [],
            "rounds": 0,
            "requirement_history": [],
        },
    )
    # Simulate the exact live failure: model returned English question, language=None, conflicts=[]
    decision = RoutingDecision(
        route="CLARIFICATION_REQUIRED",
        reason="conflicting_constraints",
        requirements=RequirementSpecification(
            objective="Translate and review legal documents",
            deliverables=["Translated legal documents"],
            constraints=[
                "At least 5 departments and 8 agents",
                "Total agents must not exceed 3",
                "No Manager allowed",
                "Must have a Manager to review all stages",
            ],
            language=None,
            missing_information=["constraints"],
            conflicts=[],
        ),
        questions=[
            Question(
                field="constraints",
                prompt="Which constraint should be prioritized?",
                kind="free_text",
            )
        ],
    )

    ok = conversations._complete(None, room, "reply-1", source, decision, [], {})
    assert ok is True
    assert len(saved_payloads) == 1
    out = saved_payloads[0]
    assert out["state"] == "CLARIFYING"
    spec = out["extra"]["requirements"]["specification"]
    assert len(spec["conflicts"]) >= 2
    assert spec["language"] == "ไทย"
    assert "ข้อกำหนดต่อไปนี้ขัดกัน" in out["text"]
    assert any("\u0e00" <= ch <= "\u0e7f" for ch in out["extra"]["questions"][0]["prompt"])


# ---------------------------------------------------------------------------
# Bug #4: No-External-Tools Constraint Prevents Spurious Capability Gaps
# ---------------------------------------------------------------------------


def test_capability_assignment_skips_external_tool_gaps_when_brief_forbids_external_tools():
    assert brief_forbids_external_tools("ตรวจยอดใบแจ้งหนี้ ไม่ต้องใช้เครื่องมือภายนอก ตอบเป็นภาษาไทย") is True
    assert brief_forbids_external_tools("Verify invoice arithmetic with no external tools.") is True
    assert brief_forbids_external_tools("Analyze CSV sales data using calculator tool.") is False

    model_entry = ModelRegistryEntry(
        provider_connection_id="p1",
        model_id="qwen3-fast-instruct:latest",
        roles=["specialist"],
        supports_tools=True,
    )
    defs = {
        "spec1": AgentDefinition(
            agent_id="spec1",
            role="specialist",
            name="Invoice Calculator",
            parent_id="mgr",
            responsibilities=["ตรวจสอบรายการสินค้า", "คำนวณยอดรวมจริง และ calculate total arithmetic"],
            system_instructions="Calculate invoice subtotals and compare against printed total.",
            input_contract={"type": "text"},
            output_contract={"type": "text"},
            capabilities=["invoice-calculation"],
            model_selection=model_entry,
        )
    }

    # With no_external_tools=True -> NO missing_capabilities gap
    assignments_no_tools, missing_no_tools = assign_capabilities_skills_tools(
        agent_definitions=defs,
        tool_registry=[],
        skill_registry=[],
        no_external_tools=True,
    )
    assert missing_no_tools == []
    assert assignments_no_tools["spec1"].tools_required is False
    assert assignments_no_tools["spec1"].missing_capabilities == []

    # With no_external_tools=False (default) -> preserves existing gap detection
    _, missing_default = assign_capabilities_skills_tools(
        agent_definitions=defs,
        tool_registry=[],
        skill_registry=[],
        no_external_tools=False,
    )
    assert any(m.requested_capability == "calculation" for m in missing_default)


# ---------------------------------------------------------------------------
# Backend CI Workflow Contract
# ---------------------------------------------------------------------------


def test_studio_ci_workflow_installs_core_wheel_with_providers_and_mcp_extras():
    ci_yaml = (STUDIO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert 'agenttree[providers,mcp] @ file://$PWD/.release/core/agenttree-0.2.3rc3-py3-none-any.whl' in ci_yaml
    assert "-c requirements-release-constraints.txt" in ci_yaml
