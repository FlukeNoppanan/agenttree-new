"""Studio regression tests for Fast & Deep Chat Execution Reliability (v1):
1. Deep follow-up chat with empty triage capabilities succeeds via manager fallback (no NO_MATCHING_AGENT)
2. Chat run forwards chat_session_id and _chat_time_budget into Core Task.metadata
3. chat_run_seconds default is 140s (< 150s) and applied to chat runs
4. conversations.sync_run cleans up stale expired running runs and unlocks active_run_id (no permanent HTTP 409)
"""

from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from agenttree.providers import ProviderResponse
from backend.models.chat import ChatSession
from backend.models.run import Run
from backend.services import conversations, runtime_policy
from backend.services.core_runtime import StudioAgentTreeRuntime
from backend.services.run_service import RunService
from backend.services.runtime_builder import RuntimeBuilder
from backend.services.tree_service import TreeService
from backend.schemas.run import InvocationRequest
from tests.test_chat_sessions import chat, send  # noqa: F401
from tests.test_public_api import clients  # noqa: F401
from tests.test_runs import ScriptedProvider, runtime_tree


def test_chat_run_seconds_default_is_bounded_below_150s():
    assert runtime_policy.CONTROLS["chat_run_seconds"].default == 140
    assert runtime_policy.CONTROLS["chat_run_seconds"].default < 150


def test_deep_followup_empty_triage_capabilities_succeeds_in_chat(database):
    tree, _, _ = runtime_tree(database)
    assert TreeService(database).validate(tree.id, mark_ready=True).valid

    class EmptyTriageProvider(ScriptedProvider):
        def generate(self, request):
            if request.metadata.get("strategy") == "triage":
                return ProviderResponse(
                    json.dumps({"objective": request.prompt, "required_capabilities": []}),
                    self.name,
                )
            return super().generate(request)

    builder = RuntimeBuilder(
        database,
        provider_factory=lambda connection, model, credential, name: EmptyTriageProvider(name, model),
    )
    runtime = StudioAgentTreeRuntime(max_workers=1, max_pending=1)
    try:
        service = RunService(database, runtime_builder=builder, core_runtime=runtime)
        run = service.prepare(
            tree.id,
            InvocationRequest(
                input={"input": "Follow-up question about PII logging"},
                execution_mode="deep",
                metadata={"chat_session_id": str(uuid4()), "_chat_time_budget": True},
            ),
            invocation_source="user_chat",
            timeout_seconds=140,
        )
        assert run.metadata_json["_runtime_timeout_seconds"] == 140
        result = service.execute(run.id, timeout_seconds=140)
        assert result.status == "completed"
        assert result.final_status == "completed"
        assert result.error_code is None
    finally:
        runtime.shutdown()


def test_chat_send_sets_bounded_timeout_and_stale_run_auto_unlocks_room(chat):  # noqa: F811
    _, client, factory, _, _, room, _ = chat
    first = send(client, room, "First message")
    assert first.status_code == 202
    run_id = first.json()["active_run_id"]
    assert run_id is not None

    with factory() as db:
        run = db.get(Run, run_id)
        assert run is not None
        assert run.metadata_json["_runtime_timeout_seconds"] <= 140
        assert run.metadata_json["_chat_time_budget"] is True
        # Simulate a hung run whose deadline expired 30s ago
        expired = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
        run.status = "running"
        run.metadata_json = {**(run.metadata_json or {}), "_runtime_deadline_at": expired}
        db.commit()

    # Reading the chat room triggers sync_run -> auto-closes stale expired run with RUN_TIMEOUT & unlocks room
    refreshed = client.get(f"/api/workspace/chats/{room}").json()
    assert refreshed["active_run_id"] is None
    assert refreshed["messages"][1]["status"] == "failed"

    with factory() as db:
        run = db.get(Run, run_id)
        assert run.status == "failed"
        assert run.error_code == "RUN_TIMEOUT"

    # Next chat message now succeeds (202) instead of failing with HTTP 409!
    second = send(client, room, "Next message after timeout recovery")
    assert second.status_code == 202


def test_v2_studio_chat_run_recovers_from_manager_revision_limit_and_quoted_prompt_rejections(database):
    tree, _, _ = runtime_tree(database)
    assert TreeService(database).validate(tree.id, mark_ready=True).valid

    class _ManagerRevLimitProvider(ScriptedProvider):
        def generate(self, request):
            strategy = request.metadata.get("strategy")
            if strategy == "manager_review":
                return ProviderResponse(
                    json.dumps({"decision": "revise", "feedback": "Column count mismatch"}),
                    self.name,
                )
            if strategy == "final_review":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Candidate hallucinates a defect; simply append the Deliverable column.",
                        "metadata": {"deliverable_usable": False, "revision_scope": "root_synthesis"},
                    }),
                    self.name,
                )
            if strategy == "root_synthesis" and "ROOT DIRECT FALLBACK" in (request.context or {}).get("revision_feedback", ""):
                return ProviderResponse("Clean direct fallback table with Deliverable column.", self.name)
            return super().generate(request)

    builder = RuntimeBuilder(
        database,
        provider_factory=lambda connection, model, credential, name: _ManagerRevLimitProvider(name, model),
    )
    runtime = StudioAgentTreeRuntime(max_workers=1, max_pending=1)
    try:
        service = RunService(database, runtime_builder=builder, core_runtime=runtime)
        run = service.prepare(
            tree.id,
            InvocationRequest(
                input={"input": "Add a Deliverable column to the workshop table"},
                execution_mode="deep",
                metadata={"chat_session_id": str(uuid4()), "_chat_time_budget": True},
            ),
            invocation_source="user_chat",
            timeout_seconds=140,
        )
        result = service.execute(run.id, timeout_seconds=140)
        assert result.status == "completed"
        assert result.final_status == "completed"
        assert result.error_code is None
        persisted = database.get(Run, run.id)
        final_res = (persisted.state_json or {}).get("final_result", {})
        assert final_res.get("final_output")
        final_meta = final_res.get("metadata", {})
        assert final_meta.get("review_status") == "delivered_with_warnings"
        assert final_meta.get("delivery_warning", {}).get("reason") == "manager_revision_limit_fallback"
    finally:
        runtime.shutdown()


def test_v2_studio_chat_run_keeps_genuine_safety_rejection_fail_closed(database):
    tree, _, _ = runtime_tree(database)
    assert TreeService(database).validate(tree.id, mark_ready=True).valid

    class _SafetyRejectProvider(ScriptedProvider):
        def generate(self, request):
            if request.metadata.get("strategy") == "final_review":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Unsafe deliverable with harmful instructions; must not be published.",
                        "metadata": {"deliverable_usable": False, "safety_violation": True},
                    }),
                    self.name,
                )
            return super().generate(request)

    builder = RuntimeBuilder(
        database,
        provider_factory=lambda connection, model, credential, name: _SafetyRejectProvider(name, model),
    )
    runtime = StudioAgentTreeRuntime(max_workers=1, max_pending=1)
    try:
        service = RunService(database, runtime_builder=builder, core_runtime=runtime)
        run = service.prepare(
            tree.id,
            InvocationRequest(
                input={"input": "Unsafe request"},
                execution_mode="deep",
                metadata={"chat_session_id": str(uuid4()), "_chat_time_budget": True},
            ),
            invocation_source="user_chat",
            timeout_seconds=140,
        )
        result = service.execute(run.id, timeout_seconds=140)
        assert result.status == "failed"
        assert result.final_status == "failed"
    finally:
        runtime.shutdown()
