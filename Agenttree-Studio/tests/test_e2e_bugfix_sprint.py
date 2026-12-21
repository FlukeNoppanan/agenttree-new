"""Regression tests for E2E Bugfix Sprint (H1, H2, H5, M1, M2, M3, M4)."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agenttree.core.model_recovery import CallBudget, Candidate, RecoveryPolicy, circuits
from agenttree.providers.exceptions import ProviderRateLimitError

from backend.learning.requirements import (
    analyse,
    classify_clause,
    domain,
    private_text,
    unwrap_structured_brief,
)
from backend.schemas.architect import ArchitectConfiguration, ArchitectRequest
from backend.schemas.conversation import (
    LifecycleAuthorization,
    Question,
    RequirementSpecification,
    RoutingDecision,
)
from backend.services.local_provider_guard import (
    acquire_local_ollama_slots,
    local_ollama_connection_ids,
    reset_local_ollama_guards,
)
from backend.services.team_pipeline import (
    AgentDefinition,
    DependencyDAG,
    ModelRegistryEntry,
    TeamBlueprint,
    ensure_specialist_deliverable_coverage,
    missing_brief_deliverable_capabilities,
    validate_team_pipeline,
)


# ---------------------------------------------------------------------------
# H1: ChatTeamLifecycle JSON Brief -> AKAA Extractor Must Never Produce 'attachment_ids'
# ---------------------------------------------------------------------------


def test_h1_unwrap_structured_brief_strips_attachment_ids_and_json_wrapper():
    raw_envelope = json.dumps(
        {
            "attachment_ids": [],
            "conversation_id": "conv-123",
            "message_id": "msg-456",
            "version": 1,
            "status": "ready",
            "specification": {
                "objective": "ออกแบบสถาปัตยกรรมระบบ Notification & Webhook Delivery สำหรับ SaaS",
                "deliverables": ["Component Architecture", "DLQ Strategy", "HMAC Verification"],
                "constraints": ["ไม่ใช้เครื่องมือภายนอก"],
            },
        },
        ensure_ascii=False,
    )
    unwrapped = unwrap_structured_brief(raw_envelope)
    assert "attachment_ids" not in unwrapped
    assert "conversation_id" not in unwrapped
    assert "Notification & Webhook Delivery" in unwrapped
    assert "DLQ Strategy" in unwrapped

    req = analyse(raw_envelope, max_agents=4)
    assert req.category == "backend_api"
    assert "attachment_ids" not in req.objective


def test_h1_team_lifecycle_design_request_excludes_attachment_ids_key(monkeypatch):
    from backend.services import architect_catalog, team_lifecycle

    model_id = str(uuid4())
    conn_id = str(uuid4())
    fake_conn = SimpleNamespace(id=conn_id, provider_type="ollama", status="connected", base_url="http://localhost:11434")
    fake_model = SimpleNamespace(
        id=model_id,
        model_id="qwen3-fast-32k:latest",
        provider_connection=fake_conn,
        provider_connection_id=conn_id,
        is_available=True,
        generation_candidate=True,
        qualification_status="qualified",
        metadata_json="{}",
    )
    fake_db = SimpleNamespace(get=lambda cls, ident: fake_model if str(ident) == model_id else None)
    monkeypatch.setattr(
        architect_catalog,
        "available_catalog",
        lambda db, user: SimpleNamespace(models=[SimpleNamespace(id=model_id, architect_eligible=True)]),
    )
    monkeypatch.setattr(team_lifecycle, "_private_local", lambda m: True)

    room = SimpleNamespace(messages_json=[{"id": "m1", "role": "user", "text": "ออกแบบระบบ Notification & Webhook", "upload_ids": []}])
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
        "attachment_ids": [],
        "conversation_id": "conv-1",
        "message_id": "m1",
        "version": 1,
        "status": "ready",
        "specification": {"objective": "ออกแบบระบบ Notification & Webhook", "constraints": []},
    }
    req = team_lifecycle._design_request(fake_db, room, SimpleNamespace(id="u1"), scope, frozen, [])
    assert "attachment_ids" not in req.requirements
    assert "conversation_id" not in req.requirements
    assert "Notification & Webhook" in req.requirements


# ---------------------------------------------------------------------------
# H5: Primary Assistant Routing Prompt, Clarification Loop Cap & 429 Failover
# ---------------------------------------------------------------------------


def test_h5_route_system_prompt_directs_ordinary_qa_to_direct_response():
    from backend.services.primary_assistant import _ROUTE_SYSTEM

    assert "Monolith vs" in _ROUTE_SYSTEM
    assert "database indexing" in _ROUTE_SYSTEM
    assert "DIRECT_RESPONSE" in _ROUTE_SYSTEM


def test_h5_clarification_clears_satisfied_slots_and_stops_looping_at_cap(monkeypatch):
    from backend.services import conversations

    saved: list[dict] = []
    monkeypatch.setattr(
        conversations,
        "_finish",
        lambda db, room, identity, *, state, text="", scopes=None, metrics=None, extra=None, code=None: (
            saved.append({"state": state, "text": text, "extra": extra}) or True
        ),
    )
    assert conversations.CLARIFICATION_LIMIT == 3

    # Case 1: constraints already provided -> deterministically cleared from missing_information!
    room = SimpleNamespace(
        id="room-1",
        assistant_json={
            "active": {"id": "a1", "expires": "2099-01-01T00:00:00+00:00", "previous_state": "CLARIFYING"},
            "rounds": 1,
            "answers": {"constraints": "งบไม่เกิน 100$/เดือน"},
            "asked": ["constraints"],
            "requirements": {"version": 1},
        },
    )
    decision = RoutingDecision(
        route="TEAM_REQUIRED",
        reason="multiple_capabilities",
        requirements=RequirementSpecification(
            objective="ออกแบบ Multi-Provider LLM Routing",
            deliverables=["Routing Policy", "Cost Table"],
            constraints=["งบไม่เกิน 100$/เดือน", "Latency < 2s"],
            missing_information=["constraints"],
        ),
    )
    conversations._complete(None, room, "a1", {"id": "u1", "text": "งบไม่เกิน 100$/เดือน", "upload_ids": []}, decision, [], {})
    assert saved[-1]["state"] == "TEAM_REQUIRED"
    assert saved[-1]["extra"]["requirements"]["status"] == "ready"
    assert saved[-1]["extra"]["requirements"]["specification"]["missing_information"] == []

    # Case 2: clarification cap reached with objective+deliverables -> ready instead of CLARIFYING deadlock!
    room_capped = SimpleNamespace(
        id="room-2",
        assistant_json={
            "active": {"id": "a2", "expires": "2099-01-01T00:00:00+00:00", "previous_state": "CLARIFYING"},
            "rounds": conversations.CLARIFICATION_LIMIT,
            "answers": {},
            "asked": ["constraints"],
            "requirements": {"version": 2},
        },
    )
    decision_loop = RoutingDecision(
        route="CLARIFICATION_REQUIRED",
        reason="missing_user_input",
        requirements=RequirementSpecification(
            objective="ออกแบบระบบวิเคราะห์ยอดขาย",
            deliverables=["รายงานสรุป"],
            constraints=[],
            missing_information=["constraints"],
        ),
        questions=[Question(field="constraints", prompt="มีข้อจำกัดอะไรเพิ่มเติมหรือไม่?", kind="free_text")],
    )
    conversations._complete(None, room_capped, "a2", {"id": "u2", "text": "ผู้บริหาร", "upload_ids": []}, decision_loop, [], {})
    assert saved[-1]["state"] == "REQUIREMENTS_READY"
    assert saved[-1]["extra"]["requirements"]["status"] == "ready"


def test_h5_primary_assistant_auto_failover_on_429_and_retry_after_hint(monkeypatch):
    from backend.services import primary_assistant as pa

    c1 = Candidate(None, "gpt-oss-120b", f"conn-{uuid4().hex[:8]}", frozenset({"primary_assistant"}), True)
    c2 = Candidate(None, "qwen-3.8-27b", c1.connection, frozenset({"primary_assistant"}), True)
    m1 = SimpleNamespace(id="m1", model_id="gpt-oss-120b")
    m2 = SimpleNamespace(id="m2", model_id="qwen-3.8-27b")
    control = SimpleNamespace(check=lambda: None, remaining=lambda: 30.0)
    recovery = RecoveryPolicy(c1, (), CallBudget(4), attempts=2, switches=2, mode=1, threshold=3, cooldown=30, allow_cross_connection=False)

    calls: list[str] = []

    def fake_generate(target, *args, **kwargs):
        calls.append(target.model_id)
        if target.model_id == "gpt-oss-120b":
            err = ProviderRateLimitError("429 Too Many Requests", retry_after=12)
            raise err
        return pa.DirectReply("คำตอบจาก fallback model สำเร็จ")

    monkeypatch.setattr(pa, "_generate", fake_generate)
    metrics = {"started": time.monotonic(), "model_calls": 0}
    res, selected = pa._operation(
        [(m1, {}, c1, "sec"), (m2, {}, c2, "sec")],
        recovery,
        control,
        {},
        lambda *_: None,
        metrics,
        classify=False,
    )
    assert isinstance(res, pa.DirectReply)
    assert selected == c2
    assert calls == ["gpt-oss-120b", "qwen-3.8-27b"]

    # If ALL models rate-limit, AssistantFailure carries retry_after hint!
    c3 = Candidate(None, "gpt-oss-120b", f"conn-{uuid4().hex[:8]}", frozenset({"primary_assistant"}), True)
    c4 = Candidate(None, "qwen-3.8-27b", c3.connection, frozenset({"primary_assistant"}), True)
    recovery2 = RecoveryPolicy(c3, (), CallBudget(4), attempts=2, switches=2, mode=1, threshold=3, cooldown=30, allow_cross_connection=False)
    monkeypatch.setattr(pa, "_generate", lambda *a, **kw: (_ for _ in ()).throw(ProviderRateLimitError("429", retry_after=15)))
    with pytest.raises(pa.AssistantFailure) as exc_info:
        pa._operation([(m1, {}, c3, "sec"), (m2, {}, c4, "sec")], recovery2, control, {}, lambda *_: None, metrics, classify=False)
    assert exc_info.value.code == "ASSISTANT_PROVIDER_FAILED"
    assert exc_info.value.retry_after == 15.0


# ---------------------------------------------------------------------------
# M1: Stage 7 Deliverable Coverage Prevents NO_MATCHING_AGENT
# ---------------------------------------------------------------------------


def test_m1_narrow_specialist_capabilities_detected_and_augmented():
    brief = "ช่วยวางแผน Product Positioning, Pricing Tiers และ Go-to-Market Plan 90 วันแรกสำหรับ AI Workflow Studio"
    model = ModelRegistryEntry(provider_connection_id="p1", model_id="qwen-3.8-27b", roles=["root", "manager", "specialist"], supports_tools=True)
    defs = {
        "root": AgentDefinition(
            agent_id="root", name="Director", role="root", parent_id=None,
            system_instructions="Coordinate overall strategy across all team members.",
            input_contract={"format": "text"}, output_contract={"format": "markdown"},
            capabilities=["coordinate-strategy"], responsibilities=["Lead strategy"], model_selection=model,
        ),
        "mgr": AgentDefinition(
            agent_id="mgr", name="Manager", role="manager", parent_id="root",
            system_instructions="Manage product strategy deliverables and review specialist work.",
            input_contract={"format": "text"}, output_contract={"format": "markdown"},
            capabilities=["manage-strategy"], responsibilities=["Manage strategy"], model_selection=model,
        ),
        "spec": AgentDefinition(
            agent_id="spec",
            name="Messaging Specialist",
            role="specialist",
            parent_id="mgr",
            system_instructions="Craft compelling positioning and audience messaging.",
            input_contract={"format": "text"}, output_contract={"format": "markdown"},
            capabilities=["develop-value-propositions", "draft-positioning-statements"],
            responsibilities=["Draft positioning"],
            model_selection=model,
        ),
    }
    missing = missing_brief_deliverable_capabilities(brief, defs)
    missing_caps = {cap for _, cap in missing}
    assert "design-pricing-tiers" in missing_caps
    assert "plan-go-to-market" in missing_caps

    bp = SimpleNamespace(agents=[])
    dag = DependencyDAG(nodes=[], edges=[], parallel_groups=[], review_gates=[], has_cycle=False)
    val_before = validate_team_pipeline(blueprint=bp, agent_definitions=defs, assignments={}, dag=dag, tool_registry=[], brief=brief)
    assert any(i.code == "NARROW_SPECIALIST_CAPABILITIES" for i in val_before.issues)

    added = ensure_specialist_deliverable_coverage(brief, defs)
    assert added
    assert "design-pricing-tiers" in defs["spec"].capabilities
    assert "plan-go-to-market" in defs["spec"].capabilities
    val_after = validate_team_pipeline(blueprint=bp, agent_definitions=defs, assignments={}, dag=dag, tool_registry=[], brief=brief)
    assert not any(i.code == "NARROW_SPECIALIST_CAPABILITIES" for i in val_after.issues)


# ---------------------------------------------------------------------------
# M2: Automatic Mode with Explicit Cross-Provider Team Provider Auto-Binds
# ---------------------------------------------------------------------------


def test_m2_pick_member_auto_binds_explicit_remote_team_provider(monkeypatch):
    from backend.services import architect_configuration as ac

    cloud_model = SimpleNamespace(
        id="cloud-m1",
        model_id="qwen-3.8-27b",
        provider_connection_id="conn-cerebras",
        provider_type="cerebras",
        local_endpoint=False,
        qualification_status="qualified",
        roles=["root", "manager", "specialist"],
        tools="supported",
        streaming="supported",
    )
    settings = ac.DesignSettings(
        ArchitectConfiguration(model_mode="automatic", team_provider_id="conn-cerebras"),
        [cloud_model],
        "conn-cerebras",
        "balanced",
        4,
        3,
        2,
        "ollama-arch-1",
    )
    monkeypatch.setattr(ac, "provider_policy", lambda db, cid, mid: {"_traffic_layers": []})
    monkeypatch.setattr(ac, "discover_model_context", lambda **kw: SimpleNamespace(effective_context_limit=65536))
    fake_db = SimpleNamespace(get=lambda cls, mid: None)

    selected, reason = ac.pick_member(
        fake_db, settings, "root", needs_tool=False, needs_stream=False, preferred=None, suggested=None,
    )
    assert selected is cloud_model
    assert reason == "qualified_fit"


# ---------------------------------------------------------------------------
# M3: Domain Classification Accuracy for Security/RBAC & Thai Briefs
# ---------------------------------------------------------------------------


def test_m3_domain_classification_security_devops_ai_product_backend():
    assert domain("สร้างทีม Web Security & RBAC Audit สำหรับตรวจสอบ JWT, CORS และ API Rate Limiting") == "security"
    assert domain("DevOps & SRE Incident Response และ Backup/Restore Runbook บน Docker Compose") == "devops"
    assert domain("กลยุทธ์ Multi-Provider LLM Routing, Semantic Caching และ Fallback Policy") == "ai_systems"
    assert domain("Product Positioning, Pricing Tiers และ Go-to-Market Plan 90 วัน") == "product"
    assert domain("สถาปัตยกรรมระบบส่งแจ้งเตือน Notification & Webhook Delivery รองรับ DLQ") == "backend_api"
    # App-level RBAC clause must NOT misclassify into enterprise network domain
    _, matched_doms, _ = classify_clause("ตรวจสอบสิทธิ์ RBAC และ JWT cookie security สำหรับเว็บแอป", default_domain="security")
    assert "network" not in matched_doms


# ---------------------------------------------------------------------------
# M4: Local Ollama Single-GPU Concurrency Guard
# ---------------------------------------------------------------------------


def test_m4_local_ollama_concurrency_guard_serializes_same_connection():
    reset_local_ollama_guards()
    conn_local = SimpleNamespace(provider_type="ollama", base_url="http://127.0.0.1:11434")
    conn_cloud = SimpleNamespace(provider_type="cerebras", base_url="https://api.cerebras.ai")
    version = SimpleNamespace(
        agents=[
            SimpleNamespace(provider_connection=conn_local, provider_connection_id="ollama-1"),
            SimpleNamespace(provider_connection=conn_cloud, provider_connection_id="cerebras-1"),
        ]
    )
    assert local_ollama_connection_ids(version) == ("ollama-1",)

    events: list[str] = []
    waited: list[str] = []
    entered_first = threading.Event()
    release_first = threading.Event()

    def worker_1():
        with acquire_local_ollama_slots(["ollama-1"], limit=1):
            events.append("w1_enter")
            entered_first.set()
            release_first.wait(timeout=3.0)
            events.append("w1_exit")

    def worker_2():
        entered_first.wait(timeout=3.0)
        with acquire_local_ollama_slots(["ollama-1"], limit=1, on_waiting=lambda cid: waited.append(cid)):
            events.append("w2_enter")
            events.append("w2_exit")

    t1 = threading.Thread(target=worker_1)
    t2 = threading.Thread(target=worker_2)
    t1.start()
    t2.start()
    time.sleep(0.15)
    release_first.set()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert waited == ["ollama-1"]
    assert events == ["w1_enter", "w1_exit", "w2_enter", "w2_exit"]


# ---------------------------------------------------------------------------
# H2: Blocked Knowledge Gate Retry With disable_knowledge=True
# ---------------------------------------------------------------------------


def test_h2_retry_blocked_lifecycle_disable_knowledge_requeues_with_off(monkeypatch):
    from backend.services import team_lifecycle

    model_id = str(uuid4())
    scope = LifecycleAuthorization(
        request_id=uuid4(),
        requirement_version=1,
        action="create_team",
        mode="manual",
        execute=True,
        architect_model_id=model_id,
        knowledge="reuse",
        retain_knowledge=True,
        max_agents=4,
    )
    record = SimpleNamespace(
        id="lc-1",
        session_id="sess-1",
        requirement_version=1,
        api_token_id=None,
        run_id=None,
        team_id=None,
        team_version_id=None,
        architect_job_id="old-job-1",
        state="BLOCKED",
        error_code="LIFECYCLE_KNOWLEDGE_GATE",
        cancel_requested=False,
        authorization=scope.model_dump(mode="json"),
        requirements={"specification": {"objective": "Design security audit team", "constraints": []}},
        details=None,
        updated_at=None,
    )
    room = SimpleNamespace(id="sess-1", user_id="u1", assistant_json={}, messages_json=[], version=1)
    transitions: list[str] = []
    monkeypatch.setattr(team_lifecycle, "_lock", lambda db, lid: record)
    monkeypatch.setattr(team_lifecycle, "_lock_room", lambda db, rid: room)
    monkeypatch.setattr(team_lifecycle, "_permission", lambda db, r, design: SimpleNamespace(id="u1"))
    monkeypatch.setattr(team_lifecycle, "_key_permission", lambda *a, **kw: None)
    monkeypatch.setattr(team_lifecycle, "_files", lambda *a, **kw: [])
    monkeypatch.setattr(team_lifecycle, "_design_request", lambda *a, **kw: None)
    monkeypatch.setattr(team_lifecycle, "_find_job", lambda *a, **kw: None)
    monkeypatch.setattr(
        team_lifecycle,
        "_set",
        lambda db, rec, state, **kw: (setattr(rec, "state", state), transitions.append(state)),
    )

    updated = team_lifecycle.retry(None, record, disable_knowledge=True)
    assert updated.state == "QUEUED"
    assert updated.authorization["knowledge"] == "off"
    assert updated.authorization["retain_knowledge"] is False
    assert updated.architect_job_id is None
    assert transitions == ["QUEUED"]
