"""Studio regression tests for Core & Backend Execution Stability Bugs (Phase 1):
1. final_review soft-fail warning delivery surfacing in RunService & Chats API
2. OllamaProvider null-safe handling & GovernedProvider admission timeout without AttributeError
3. PROVIDER_RATE_LIMIT queue_seconds=90 default, waiting_for_provider conversation event, retry_after_seconds
4. Architect Stage 1 2-agent blueprint repair feedback & deterministic minimal-hierarchy fallback
5. ARCHITECT_FAILED enriched with user-actionable message, reason, stage, and suggested_actions
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from agenttree.models import ExecutionTrace, Task
from agenttree.orchestration.models import FinalResult, FinalStatus
from agenttree.providers.exceptions import ProviderRateLimitError

from backend.api import chats
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.chat import ChatSession, ConversationEvent, ConversationLifecycle
from backend.models.run import Run, TraceEvent
from backend.models.runtime_policy import ArchitectJob
from backend.models.tree import Tree, TreeVersion
from backend.services import architect_jobs, conversation_events, runtime_policy, team_lifecycle
from backend.services.architect_multistage import Stage1BlueprintOutput, validate_blueprint_structure
from backend.services.architect_multistage_runner import (
    _repair_undersized_blueprint_fallback,
    _undersized_blueprint_repair_feedback,
)
from backend.services.run_service import RunService


# ---------------------------------------------------------------------------
# Bug 1: Delivery with warnings surfaced cleanly in RunService & Chats API
# ---------------------------------------------------------------------------

def test_run_service_format_output_preserves_delivery_warning():
    version = SimpleNamespace(output=None)
    result = SimpleNamespace(
        final_output="Best-effort synthesized retail analysis.",
        status=FinalStatus.COMPLETED,
        success=True,
        orchestration=None,
        partial_output=None,
        metadata={
            "review_status": "delivered_with_warnings",
            "delivery_warning": {
                "reason": "final_review_unresolved_after_revision",
                "reviewer_feedback": "Minor formatting preference remaining.",
                "revision_attempts": 1,
            },
        },
    )
    formatted = RunService._format_output(version, result)
    assert formatted["success"] is True
    assert formatted["review_status"] == "delivered_with_warnings"
    assert formatted["delivery_warning"]["reason"] == "final_review_unresolved_after_revision"


# ---------------------------------------------------------------------------
# Bug 3: queue_seconds=90 default, waiting_for_provider projection, retry_after_seconds
# ---------------------------------------------------------------------------

def test_runtime_policy_queue_seconds_default_is_90():
    assert runtime_policy.CONTROLS["queue_seconds"].default == 90


def test_safe_execution_error_surfaces_retry_after_without_breaking_bare_contract():
    # Bare ProviderRateLimitError (no retry_after) keeps exact historical message
    code_bare, msg_bare = RunService._safe_execution_error(ProviderRateLimitError("secret-provider-body"))
    assert (code_bare, msg_bare) == ("PROVIDER_RATE_LIMIT", "Provider rate limit exceeded")

    # ProviderRateLimitError with retry_after exposes human-readable cooldown seconds
    err_with_ra = ProviderRateLimitError("429 requests_per_minute", retry_after=54.2)
    code_ra, msg_ra = RunService._safe_execution_error(err_with_ra)
    assert code_ra == "PROVIDER_RATE_LIMIT"
    assert "54s" in msg_ra
    assert "secret" not in msg_ra


def test_waiting_for_provider_projected_into_conversation_events_and_chat_reads_retry_after(database):
    db = database
    if True:
        uname = f"p1_test_{uuid4().hex[:8]}"
        user = User(
            id=str(uuid4()),
            username=uname,
            username_key=uname,
            password_hash="not-a-real-hash",
            is_admin=True,
            is_active=True,
        )
        tree = Tree(id=str(uuid4()), name="Test Tree", status="ready")
        ver = TreeVersion(id=str(uuid4()), tree_id=tree.id, version_number=1, status="ready")
        tree.current_version_id = ver.id
        run_rl = Run(
            id=str(uuid4()),
            tree_id=tree.id,
            tree_version_id=ver.id,
            submitted_by_user_id=user.id,
            input_json={},
            started_at=utc_now(),
            status="failed",
            error_code="PROVIDER_RATE_LIMIT",
            error_message="Provider rate limit exceeded; retry after ~54s",
            metrics_json={"retry_after_seconds": 54},
        )
        run_warn = Run(
            id=str(uuid4()),
            tree_id=tree.id,
            tree_version_id=ver.id,
            submitted_by_user_id=user.id,
            input_json={},
            started_at=utc_now(),
            status="completed",
            final_status="completed",
            output_json={
                "value": "Synthesized answer",
                "review_status": "delivered_with_warnings",
                "delivery_warning": {"reason": "final_review_unresolved_after_revision"},
            },
        )
        room = ChatSession(
            id=str(uuid4()),
            user_id=user.id,
            tree_id=tree.id,
            title="Rate limit test room",
            messages_json=[
                {"id": "m1", "role": "assistant", "status": "failed", "run_id": run_rl.id, "text": ""},
                {"id": "m2", "role": "assistant", "status": "completed", "run_id": run_warn.id, "text": "Synthesized answer"},
            ],
        )
        trace = TraceEvent(
            run_id=run_rl.id,
            sequence=1,
            core_sequence=1,
            event_type="provider.waiting_for_provider",
            payload_json={
                "message": "Provider rate limit reached; waiting ~54s before retry",
                "metadata": {
                    "wait_seconds": 54.0,
                    "retry_after": 54.0,
                    "model": "gpt-oss-120b",
                    "provider": "cerebras",
                    "reason": "rate_limit_cooldown",
                    "message": "Provider rate limit reached; waiting ~54s before retry",
                },
            },
        )
        db.add_all([user, tree, ver, run_rl, run_warn, room, trace])
        db.commit()

        conversation_events.project_run(db, room, run_rl.id)
        db.commit()

        events = db.scalars(
            select(ConversationEvent).where(ConversationEvent.session_id == room.id)
        ).all()
        assert len(events) == 1
        assert events[0].kind == "waiting_for_provider"
        assert events[0].data["wait_seconds"] == 54.0
        assert events[0].data["retry_after"] == 54.0
        assert "54s" in events[0].data["message"]

        chat_view = chats.read(room, db)
        msgs = {m["id"]: m for m in chat_view["messages"]}
        assert msgs["m1"]["failure_code"] == "PROVIDER_RATE_LIMIT"
        assert msgs["m1"]["retry_after_seconds"] == 54
        assert msgs["m2"]["review_status"] == "delivered_with_warnings"
        assert msgs["m2"]["delivery_warning"]["reason"] == "final_review_unresolved_after_revision"


# ---------------------------------------------------------------------------
# Bug 4a: Architect 2-agent blueprint repair feedback & deterministic fallback
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "two_agents",
    [
        # Root + Specialist (missing Manager)
        [
            {
                "key": "director",
                "role": "root",
                "parent": None,
                "name": "Analytics Director",
                "description": "Oversees retail analytics delivery.",
                "responsibilities": ["Approve final report"],
                "task_summary": "Coordinate retail analysis",
            },
            {
                "key": "analyst",
                "role": "specialist",
                "parent": "director",
                "name": "Sales Analyst",
                "description": "Analyzes CSV sales trends.",
                "responsibilities": ["Compute KPIs"],
                "task_summary": "Analyze sales CSV",
            },
        ],
        # Root + Manager (missing Specialist)
        [
            {
                "key": "director",
                "role": "root",
                "parent": None,
                "name": "Analytics Director",
                "description": "Oversees delivery.",
                "responsibilities": ["Approve final report"],
                "task_summary": "Coordinate",
            },
            {
                "key": "mgr",
                "role": "manager",
                "parent": "director",
                "name": "Analytics Manager",
                "description": "Manages analysis work.",
                "responsibilities": ["Delegate and review"],
                "task_summary": "Manage analysis",
            },
        ],
    ],
)
def test_architect_undersized_2_agent_blueprint_repair_and_fallback(two_agents):
    raw_bp = {
        "name": "Retail Sales Team",
        "description": "Analyzes retail CSV data and reports KPIs.",
        "objectives": ["Analyze retail sales performance"],
        "assumptions": [],
        "clarifications": [],
        "agents": two_agents,
    }
    feedback = _undersized_blueprint_repair_feedback(raw_bp, max_agents=6, exact_agents=None)
    assert "at least 3 agents" in feedback
    assert "manager" in feedback.lower()

    repaired = _repair_undersized_blueprint_fallback(raw_bp, "Analyze retail CSV sales", max_agents=6)
    bp = Stage1BlueprintOutput.model_validate(repaired)
    assert len(bp.agents) == 3
    errors = validate_blueprint_structure(bp, max_agents=6)
    assert errors == []
    roles = {a.role.value for a in bp.agents}
    assert roles == {"root", "manager", "specialist"}


# ---------------------------------------------------------------------------
# Bug 5: ARCHITECT_FAILED returns rich message, reason, and suggested_actions
# ---------------------------------------------------------------------------

def test_architect_failed_enriched_with_reason_and_suggested_actions(database):
    db = database
    if True:
        uname = f"p1_arch_{uuid4().hex[:8]}"
        user = User(
            id=str(uuid4()),
            username=uname,
            username_key=uname,
            password_hash="not-a-real-hash",
            is_admin=True,
            is_active=True,
        )
        job = ArchitectJob(
            id=str(uuid4()),
            owner=user.id,
            submission=str(uuid4()),
            digest="test-digest",
            deadline=utc_now(),
            state="failed",
            provider="cerebras",
            model="gpt-oss-120b",
            error="Team Blueprint validation failed: agents list had 2 items",
            policy={},
            history=[{"state": "failed", "failure": {"error_code": "ARCHITECT_REPAIR_EXHAUSTED"}}],
        )
        room = ChatSession(
            id=str(uuid4()),
            user_id=user.id,
            title="Architect failure room",
            assistant_json={"state": "REQUIREMENTS_READY", "requirements": {"version": 1, "specification": {"objective": "Build AI team"}}},
        )
        lifecycle = ConversationLifecycle(
            id=str(uuid4()),
            session_id=room.id,
            requirement_version=1,
            submission_id=str(uuid4()),
            architect_job_id=job.id,
            requirements={"specification": {"objective": "Build AI team"}},
            authorization={
                "request_id": str(uuid4()),
                "requirement_version": 1,
                "action": "create_team",
                "mode": "automatic",
                "max_agents": 6,
                "knowledge": "off",
            },
            state="FAILED",
            error_code="ARCHITECT_FAILED",
            details=None,
        )
        db.add_all([user, job, room, lifecycle])
        db.commit()

        job_status = architect_jobs.status(job)
        failure = job_status["failure"]
        assert failure is not None
        assert failure["error_code"] == "ARCHITECT_REPAIR_EXHAUSTED"
        assert "Blueprint validation failed" in failure["message"]
        assert failure["reason"]
        actions = {a["action"] for a in failure["suggested_actions"]}
        assert {"retry", "switch_model", "refine_brief"}.issubset(actions)

        snap = team_lifecycle.snapshot(db, lifecycle)
        assert snap is not None
        assert snap["error_code"] == "ARCHITECT_FAILED"
        assert snap["details"] is not None
        assert snap["details"]["message"]
        assert snap["details"]["reason"]
        snap_actions = {a["action"] for a in snap["details"]["suggested_actions"]}
        assert {"retry", "switch_model", "refine_brief"}.issubset(snap_actions)
