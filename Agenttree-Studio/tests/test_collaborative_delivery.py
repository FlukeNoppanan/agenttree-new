"""Exercise actual Core selection through each normal Studio result route."""
import json
from uuid import uuid4

import pytest
from agenttree.providers import ProviderResponse

from backend.services.core_runtime import StudioAgentTreeRuntime
from backend.services.run_service import RunService
from backend.services.tree_service import TreeService
from tests.test_public_api import clients, make_member  # noqa: F401
from tests.test_runs import ScriptedProvider, runtime_tree


ANSWER = "สรุปหลักฐานที่ตรวจได้ และขั้นตอนดำเนินการถัดไป"


class ReviewLimitProvider(ScriptedProvider):
    def generate(self, request):
        strategy = request.metadata.get("strategy")
        if strategy == "final_review":
            return ProviderResponse(json.dumps({
                "decision": "revise", "feedback": "Independent verification remains incomplete.",
                "metadata": {"revision_scope": "root_synthesis", "partial_delivery_allowed": True},
            }), self.name)
        if strategy == "specialist" or request.context.get("specialist"):
            return ProviderResponse(ANSWER, self.name)
        if strategy == "root_synthesis":
            return ProviderResponse(ANSWER, self.name)
        return super().generate(request)


@pytest.fixture
def configured_runtime(monkeypatch, tmp_path):
    runtime = StudioAgentTreeRuntime(store_path=tmp_path / "core.sqlite")
    monkeypatch.setattr("backend.services.run_service.get_studio_runtime", lambda: runtime)
    monkeypatch.setattr("backend.services.runtime_builder.create_generation_provider",
        lambda connection, model, credential, provider_name: ReviewLimitProvider(provider_name, model))
    yield
    runtime.shutdown()


def test_exhausted_improvement_delivers_through_chat_playground_and_public_v2(clients, monkeypatch, configured_runtime):
    studio, external, factory = clients

    class InlineCoordinator:
        def submit(self, factory, run_id, *, timeout_seconds=None):
            with factory() as database:
                RunService(database).execute(run_id, timeout_seconds=timeout_seconds)

    coordinator = InlineCoordinator()
    for endpoint in ("chats", "studio_runs", "public_v2"):
        monkeypatch.setattr(f"backend.api.{endpoint}.get_async_run_coordinator", lambda: coordinator)
    with factory() as database:
        tree, _, _ = runtime_tree(database)
        assert TreeService(database).validate(tree.id, mark_ready=True).valid
        tree_id = tree.id

    room = studio.post("/api/workspace/chats", json={"tree_id": tree_id}).json()
    turn = studio.post(f"/api/workspace/chats/{room['id']}/messages", json={
        "text": "Summarize the evidence", "execution_mode": "deep", "request_id": str(uuid4()),
    })
    assert turn.status_code == 202, turn.text
    chat = studio.get(f"/api/workspace/chats/{room['id']}").json()
    with factory() as database:
        from backend.models.run import Run
        run = database.get(Run, chat["messages"][-1]["run_id"])
        assert run.status == "completed" and run.final_status == "completed", (run.status, run.error_code, run.error_message,
                                            [(item.event_type, item.payload_json.get("metadata")) for item in run.trace_events[-5:]])
    assert chat["messages"][-1]["text"] == ANSWER
    assert chat["messages"][-1]["status"] == "completed"
    assert chat["messages"][-1]["review_status"] == "delivered_with_warnings"
    assert chat["messages"][-1]["delivery_warning"]["reason"] == "promoted_from_partial"
    events = studio.get(f"/api/workspace/studio/runs/{run.id}/events?limit=500").json()["events"]
    routing = next(event["payload"]["metadata"] for event in events if event["type"] == "root.planning.completed")
    assert (routing["requested_mode"], routing["selected_path"], routing["decision_source"]) == ("deep", "delegate", "deep_policy")
    assert any(event["type"] == "orchestration.specialist_execution_started" for event in events)
    assert not any(event["type"] == "root.direct_response" for event in events)
    assert any(event["type"] == "output.final.available" for event in events)

    inputs = {"input": "Summarize the evidence", "execution_mode": "deep", "tree_id": tree_id}
    started = studio.post("/api/studio/runs", json=inputs)
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]
    result = studio.get(f"/api/studio/runs/{run_id}/result").json()
    assert (result["status"], result["final_status"], result["final_output"], result["partial_output"]) == ("failed", "partial", None, ANSWER)
    trace = studio.get(f"/api/runs/{run_id}/trace").json()
    kinds = {event["event_type"] for event in trace}
    assert {"candidate.final.selected", "orchestration.final_revision_limit_reached"} <= kinds

    member, _, headers = make_member(studio, external, [tree_id])
    started = external.post("/api/v2/runs", headers=headers, json=inputs)
    assert started.status_code == 202, started.text
    endpoint = f"/api/v2/runs/{started.json()['run_id']}"
    result = external.get(f"{endpoint}/result", headers=headers).json()
    assert (result["status"], result["final_status"], result["final_output"], result["partial_output"]) == ("failed", "partial", None, ANSWER)
    assert studio.put(f"/api/users/{member['id']}", json={"allowed_tree_ids": []}).status_code == 200
    assert external.get(f"{endpoint}/result", headers=headers).status_code == 404
