"""Regression coverage for real provider and durable telemetry contracts."""

from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest

from agenttree import Task
from agenttree.core import ExecutionRuntime, ProviderRootPlanner, StaticFinalReviewer
from agenttree.core.operation_journal import OperationJournal
from agenttree.core.execution_store import SQLiteExecutionStore
from agenttree.models import ExecutionEvent, ReviewDecision
from agenttree.orchestration.backends import LangGraphOrchestrationBackend
from agenttree.providers import MockProvider, OpenAIProvider, ProviderConfig, ProviderRequest
from agenttree.providers.exceptions import MalformedProviderResponseError
from tests.test_root_runtime import make_tree
from tests.test_routing_dependencies import Reviewer, tree


@pytest.mark.parametrize("graph", [False, True])
def test_dag_trace_preserves_attempts_and_manager_revision(graph):
    class Targeted(StaticFinalReviewer):
        def review(self, *args):
            review = super().review(*args)
            review.metadata["target_subtask_ids"] = ["parent"]
            return review

    final = Targeted(outcomes=((ReviewDecision.REVISE, "Recheck"), (ReviewDecision.PASS, "Accepted")))
    backend = LangGraphOrchestrationBackend() if graph else None
    runtime, executor = tree(reviewer=Reviewer(), final=final, backend=backend)
    result = runtime.run(Task(objective="Work"))
    assert result.success and len(executor.calls) == 5
    assert [(event.metadata["subtask_id"], event.metadata["root_revision"])
            for event in result.trace.events_by_type("subtask.dependency.completed")] == [
        ("parent", 0), ("child", 0), ("parent", 1), ("child", 1),
    ]
    assert len(result.trace.events_by_type("orchestration.revision_started")) == 1
    assert len(result.trace.events_by_type("orchestration.final_revision_completed")) == 1


def test_dependency_outcome_is_durable_before_child_finishes(tmp_path):
    tree_runtime, executor = tree(reviewer=Reviewer())
    child_ready, release_child = Event(), Event()
    original = executor.execute

    def execute(task, subtask, specialist):
        if subtask.id == "child":
            child_ready.set()
            assert release_child.wait(5)
        return original(task, subtask, specialist)

    executor.execute = execute
    store_path = str(tmp_path / "journal.sqlite")
    runtime = ExecutionRuntime(SQLiteExecutionStore(store_path))
    handle = runtime.submit(tree_runtime, Task(objective="Work"))
    try:
        assert child_ready.wait(5)
        live = [record for record in handle.events(limit=500)
                if record.event.event_type == "subtask.dependency.completed"]
        assert [record.event.metadata["subtask_id"] for record in live] == ["parent"]
        replay = OperationJournal(SQLiteExecutionStore(store_path), handle.status().execution_id)
        later = replace(live[0].event, timestamp=ExecutionEvent("fixture", "fixture").timestamp)
        assert replay.publish_dependency_event(later) == live[0].event
        release_child.set()
        assert handle.result(timeout=5).success
        assert [record.event.metadata["subtask_id"] for record in handle.events(after=live[0].sequence)
                if record.event.event_type == "subtask.dependency.completed"] == ["child"]
    finally:
        release_child.set()
        runtime.shutdown()


def test_fast_direct_never_reports_synthesis():
    planner = ProviderRootPlanner(MockProvider(response_content='{"delegate":false,"direct_output":"Hello! How can I help?"}'))
    runtime, _ = make_tree(planner=planner)
    result = runtime.run(Task(objective="Hello"))
    assert result.final_output == "Hello! How can I help?"
    assert result.trace.events_by_type("root.direct_response")
    assert result.trace.events_by_type("execution.completed")
    assert not result.trace.events_by_type("root.synthesis.completed")


def test_openai_responses_tool_round_correlates_native_call_id_and_reasoning():
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        if len(requests) == 1:
            name = kwargs["tools"][0]["name"]
            return SimpleNamespace(output_text="", model="fixture", output=[
                {"type": "reasoning", "id": "rs_fixture", "encrypted_content": "opaque-fixture"},
                {"type": "function_call", "id": "fc_fixture", "call_id": "call_fixture",
                 "name": name, "arguments": '{"amount":2}'},
            ])
        return SimpleNamespace(output_text="done", model="fixture", output=[])

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    provider = OpenAIProvider(ProviderConfig("openai", model="fixture"), client=client)
    request = ProviderRequest(prompt="Count", tools=({"name": "mcp.count", "description": "Count",
        "parameters": {"type": "object", "properties": {"amount": {"type": "integer"}}}},))
    reply = provider.generate(request)
    assert provider.capabilities.tool_calling is True and provider.capabilities.streaming is False
    assert reply.tool_calls[0]["id"] == "call_fixture"
    assert reply.tool_calls[0]["function"]["name"] == "mcp.count"
    assert "opaque-fixture" not in repr(reply)
    turn = {"continuation": reply.tool_continuation,
            "calls": [{"id": "call_fixture", "name": "mcp.count", "arguments": {"amount": 2}}],
            "results": [{"call_id": "call_fixture", "success": True, "output": 2, "error": None}]}
    assert provider.generate(replace(request, tool_history=(turn,))).content == "done"
    assert requests[0]["store"] is False
    assert requests[0]["tools"][0]["name"] == requests[1]["input"][2]["name"]
    assert [item.get("type") for item in requests[1]["input"][1:]] == [
        "reasoning", "function_call", "function_call_output",
    ]
    assert requests[1]["input"][-1]["call_id"] == "call_fixture"
    assert requests[1]["input"][1]["encrypted_content"] == "opaque-fixture"
    with pytest.raises(MalformedProviderResponseError, match="unexpected"):
        provider._client.responses.create = lambda **kwargs: SimpleNamespace(output=[
            {"type": "function_call", "call_id": "call_denied", "name": "count", "arguments": "{}"}])
        provider.generate(ProviderRequest(prompt="No tools"))


def test_openai_sdk_transport_executes_only_the_bound_function():
    import json

    httpx = pytest.importorskip("httpx")
    openai = pytest.importorskip("openai")
    from agenttree.tools import FunctionTool
    from tests.test_tool_runtime import bind, tree as tool_tree

    requests, tool_inputs = [], []

    def transport(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.method == "POST" and request.url.path == "/v1/responses"
        if len(requests) == 1:
            assert body["tools"][0]["name"] == "lookup"
            output = [{"type": "function_call", "id": "fc_fixture", "call_id": "call_fixture",
                       "name": "lookup", "arguments": '{"value":3}', "status": "completed"}]
        else:
            result = body["input"][-1]
            assert result["type"] == "function_call_output" and result["call_id"] == "call_fixture"
            assert json.loads(result["output"])["output"] == 6
            output = [{"type": "message", "id": "msg_fixture", "role": "assistant", "status": "completed",
                       "content": [{"type": "output_text", "text": '{"delegate":false,"direct_output":"Result is 6"}',
                                    "annotations": []}]}]
        return httpx.Response(200, json={"id": "resp_fixture", "object": "response", "status": "completed",
                                          "created_at": 0, "model": "fixture", "output": output})

    def lookup(value: int) -> int:
        tool_inputs.append(value)
        return value * 2

    with httpx.Client(transport=httpx.MockTransport(transport)) as http:
        client = openai.OpenAI(api_key="synthetic", http_client=http,
                               base_url="http://fixture.invalid/v1", max_retries=0)
        provider = OpenAIProvider(ProviderConfig("openai", model="fixture"), client=client)
        target = tool_tree(root_planner=ProviderRootPlanner(provider))
        bind(target, target.root_agent, provider, FunctionTool(name="lookup", function=lookup))
        result = target.run(Task(objective="Look up the result"))
    assert result.final_output == "Result is 6"
    assert tool_inputs == [3] and len(requests) == 2
    assert result.metadata["tool_metrics"]["completed"] == 1
