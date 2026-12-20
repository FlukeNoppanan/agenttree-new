"""Phase 6.3 Core tests for Ollama native tool calling, provider-safe names, anyOf schemas, and trace metadata."""

from __future__ import annotations

from agenttree import AgentTree, AgentTreeConfig, ExecutionMode, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.providers import OllamaProvider, ProviderConfig, ProviderRequest, ProviderResponse
from agenttree.tools import FunctionTool, ToolBindingRegistry, ToolRegistry
from agenttree.tools.mcp import MCPCallResult, MCPTool, MCPToolDefinition, MockMCPClient
from agenttree.tools.models import ToolCall
from agenttree.tools.runtime import ToolSession


class _FakeOllamaChatClient:
    def __init__(self) -> None:
        self.chat_calls: list[dict] = []
        self.generate_calls: list[dict] = []

    def generate(self, **kwargs):
        self.generate_calls.append(kwargs)
        return {"response": "plain generate", "model": kwargs["model"], "done_reason": "stop"}

    def chat(self, **kwargs):
        self.chat_calls.append(kwargs)
        messages = kwargs["messages"]
        if len(self.chat_calls) == 1:
            return {
                "model": kwargs["model"],
                "done_reason": "stop",
                "prompt_eval_count": 42,
                "eval_count": 12,
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "calc_add", "arguments": {"a": 19, "b": 23}}},
                    ],
                },
            }
        tool_msg = next(m for m in messages if m["role"] == "tool")
        return {
            "model": kwargs["model"],
            "done_reason": "stop",
            "prompt_eval_count": 60,
            "eval_count": 15,
            "message": {"role": "assistant", "content": f"Computed answer from tool: {tool_msg['content']}"},
        }


def test_ollama_provider_native_tool_calling_roundtrip():
    client = _FakeOllamaChatClient()
    provider = OllamaProvider(ProviderConfig(provider_name="local-ollama", model="qwen3-test"), client=client)
    assert provider.supports_tools is True
    assert provider.capabilities.tool_calling is True

    specialist = SpecialistAgent(id="spec-1", name="Math Specialist", capabilities=("math",))
    tool = FunctionTool(function=lambda a, b: {"sum": a + b}, name="calc_add", description="Add two numbers")
    registry = ToolRegistry()
    registry.register(tool)
    bindings = ToolBindingRegistry()
    bindings.assign(specialist.id, tool.id)

    session = ToolSession(registry, bindings, (specialist,), AgentTreeConfig(), "exec-ollama-1")
    result = session.generate(specialist.id, provider, ProviderRequest(prompt="What is 19 + 23?"), "specialist")

    assert len(client.chat_calls) == 2
    assert len(client.generate_calls) == 0
    assert client.chat_calls[0]["tools"][0]["function"]["name"] == "calc_add"
    assert '"sum": 42' in result.content
    assert session.metrics["executed"] == 1
    assert session.metrics["completed"] == 1
    completed = [e for e in session.events if e.event_type == "specialist.tool.completed"]
    assert len(completed) == 1
    assert completed[0].metadata["tool_name"] == "calc_add"
    assert completed[0].metadata["output_preview"] == {"sum": 42}


def test_required_named_tool_cannot_be_satisfied_by_model_claim():
    import pytest
    from agenttree.providers.exceptions import ProviderConfigurationError
    from agenttree.providers import MockProvider
    from agenttree.core.result_integrity import deterministic_acceptance_issues
    from agenttree.tools.runtime import _active_tool_session
    specialist = SpecialistAgent(id="spec", name="Specialist")
    tool = FunctionTool(function=lambda a: a, name="verify_value", description="Verify a value")
    registry = ToolRegistry()
    registry.register(tool)
    bindings = ToolBindingRegistry()
    bindings.assign(specialist.id, tool.id)
    session = ToolSession(registry, bindings, (specialist,), AgentTreeConfig(), "exec-required")
    job = Task("The specialist must use the assigned verify_value tool.")
    session.register_task_requirements(job)
    assert session.required_tool_ids == {tool.id}
    class ClaimOnly(MockProvider):
        @property
        def capabilities(self):
            from agenttree.providers.models import ProviderCapabilities
            return ProviderCapabilities(tool_calling=True)
    provider = ClaimOnly(ProviderConfig("claim-only"), response_content="I used verify_value.")
    with pytest.raises(ProviderConfigurationError, match="successful execution evidence"):
        session.generate(specialist.id, provider, ProviderRequest("Verify 2"), "specialist")
    assert len(provider.requests) == 2
    token = _active_tool_session.set(session)
    try:
        assert deterministic_acceptance_issues(job, "I used verify_value.")
        assert session.invoke(ToolCall("valid", tool.name, specialist.id, "specialist", {"a": 2}, session.execution_id)).success
        assert not deterministic_acceptance_issues(job, "Verified value: 2")
    finally:
        _active_tool_session.reset(token)


def test_provider_safe_tool_name_mapping_for_mcp_with_spaces_and_dots():
    specialist = SpecialistAgent(id="spec-mcp", name="Graph Specialist", capabilities=("graph",))
    definition = MCPToolDefinition(
        name="create_entities",
        description="Create graph entities",
        input_schema={
            "type": "object",
            "properties": {
                "entity": {"type": "string"},
                "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
            "required": ["entity"],
            "additionalProperties": False,
        },
    )
    client = MockMCPClient(
        tools=(definition,),
        responses={
            "create_entities": MCPCallResult(
                success=True,
                output={"created": True, "token": "secret-token-value", "code": "ZX-9914"},
            ),
        },
    )
    tool = MCPTool(client=client, definition=definition, name="Knowledge Graph MCP.create_entities")
    registry = ToolRegistry()
    registry.register(tool)
    bindings = ToolBindingRegistry()
    bindings.assign(specialist.id, tool.id)

    session = ToolSession(registry, bindings, (specialist,), AgentTreeConfig(), "exec-mcp-1")
    defs = session.definitions(specialist.id, strategy="specialist")
    assert len(defs) == 1
    wire_name = defs[0]["name"]
    assert wire_name == "Knowledge_Graph_MCP_create_entities"

    # Invoke using the wire name with a nullable anyOf field set to None
    res = session.invoke(ToolCall("c1", wire_name, specialist.id, "specialist",
                                  {"entity": "ServerA", "note": None}, "exec-mcp-1"))
    assert res.success is True
    assert res.output["code"] == "ZX-9914"
    assert res.output["token"] == "[REDACTED]"

    started = [e for e in session.events if e.event_type == "specialist.tool.started"]
    completed = [e for e in session.events if e.event_type == "specialist.tool.completed"]
    assert started[0].metadata["tool_name"] == "Knowledge Graph MCP.create_entities"
    assert started[0].metadata["arguments"] == {"entity": "ServerA", "note": None}
    assert completed[0].metadata["output_preview"]["token"] == "[REDACTED]"
    assert completed[0].metadata["output_preview"]["code"] == "ZX-9914"


def test_specialist_only_tool_denied_to_manager_and_root():
    root = RootAgent(id="root-1", name="Root")
    manager = ManagerAgent(id="mgr-1", name="Manager", capabilities=("lookup",))
    specialist = SpecialistAgent(id="spec-1", name="Specialist", capabilities=("lookup",))
    tool = FunctionTool(function=lambda key: {"record_code": f"VAL-{key}"}, name="Local Lookup Tool")
    registry = ToolRegistry()
    registry.register(tool)
    bindings = ToolBindingRegistry()
    bindings.assign(specialist.id, tool.id)

    session = ToolSession(registry, bindings, (root, manager, specialist), AgentTreeConfig(), "exec-auth-1")
    assert session.definitions(root.id, strategy="root_planning") == ()
    assert session.definitions(manager.id, strategy="decomposition") == ()
    spec_defs = session.definitions(specialist.id, strategy="specialist")
    assert len(spec_defs) == 1
    wire_name = spec_defs[0]["name"]

    denied_mgr = session.invoke(ToolCall("c-mgr", wire_name, manager.id, "manager", {"key": "A"}, "exec-auth-1"))
    denied_root = session.invoke(ToolCall("c-root", wire_name, root.id, "root", {"key": "A"}, "exec-auth-1"))
    allowed_spec = session.invoke(ToolCall("c-spec", wire_name, specialist.id, "specialist", {"key": "A"}, "exec-auth-1"))

    assert not denied_mgr.success and denied_mgr.error_type == "ToolNotAssigned"
    assert not denied_root.success and denied_root.error_type == "ToolNotAssigned"
    assert allowed_spec.success and allowed_spec.output == {"record_code": "VAL-A"}


def test_execution_runtime_publishes_tool_lifecycle_events_to_durable_store(tmp_path):
    import json
    from agenttree.core import (
        ExecutionRuntime,
        ProviderFinalReviewer,
        ProviderManagerReviewer,
        ProviderRootSynthesizer,
        ProviderTaskDecomposer,
        ProviderTaskTriage,
        SQLiteExecutionStore,
    )
    from agenttree.core.manager_output import ProviderManagerSynthesizer
    from agenttree.providers import BaseProvider, ProviderCapabilities

    class _CalculatorFlowProvider(BaseProvider):
        @property
        def capabilities(self):
            return ProviderCapabilities(tool_calling=True, structured_output=True)

        def generate(self, request: ProviderRequest) -> ProviderResponse:
            strategy = request.metadata.get("strategy")
            decisions = {
                "root_planning": {"delegate": True},
                "triage": {"objective": "Compute expression", "required_capabilities": ["math"]},
                "decomposition": {"subtasks": [{"objective": "Compute 31 * 17 + 29", "required_capabilities": ["arithmetic"]}]},
                "manager_review": {"decision": "pass", "feedback": "Verified tool output 556."},
                "final_review": {"decision": "pass", "feedback": "Final answer matches calculator evidence."},
            }
            if strategy in decisions:
                return ProviderResponse(json.dumps(decisions[strategy]), self.name, model=self.config.model)
            if request.tools and not request.tool_history:
                wire_name = request.tools[0]["name"]
                return ProviderResponse(
                    "",
                    self.name,
                    model=self.config.model,
                    tool_calls=(
                        {
                            "id": "call-calc-1",
                            "function": {"name": wire_name, "arguments": json.dumps({"expression": "31 * 17 + 29"})},
                        },
                    ),
                )
            return ProviderResponse("Calculated result via calculator tool: 556", self.name, model=self.config.model)

    provider = _CalculatorFlowProvider(ProviderConfig(provider_name="offline-calc", model="offline-model"))
    root = RootAgent(id="root-calc", name="Root")
    manager = ManagerAgent(id="mgr-calc", name="Manager", capabilities=("math",))
    specialist = SpecialistAgent(id="spec-calc", name="Calculator Specialist", capabilities=("arithmetic",))
    manager.register_specialist(specialist)

    def _calc(expression: str):
        return {"expression": expression, "result": 556 if expression.strip() == "31 * 17 + 29" else 0}

    calc_tool = FunctionTool(
        function=_calc,
        name="Framework audit calculator",
        description="Deterministic calculator",
        metadata={"source": "builtin", "builtin_kind": "calculator"},
    )
    tree = AgentTree(
        root_agent=root,
        triage=ProviderTaskTriage(provider),
        decomposer=ProviderTaskDecomposer(provider),
        manager_reviewer=ProviderManagerReviewer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        config=AgentTreeConfig(),
    )
    tree.register_manager(manager)
    tree.register_provider(provider)
    for agent in (root, manager, specialist):
        tree.bind_provider(agent, provider, model="offline-model")
    tree.register_tool(calc_tool)
    tree.bind_tool(specialist, calc_tool)

    store = SQLiteExecutionStore(tmp_path / "exec.sqlite")
    runtime = ExecutionRuntime(store=store)
    try:
        task = Task(
            id="exec-durable-tool-1",
            objective="The Specialist must use its assigned calculator tool for 31 * 17 + 29.",
            execution_mode=ExecutionMode.DEEP,
        )
        handle = runtime.submit(tree, task)
        result = handle.result(timeout=15)
        assert result.success is True
        assert "556" in str(result.final_output)

        trace_tool_types = [e.event_type for e in result.trace.events if ".tool." in e.event_type]
        assert trace_tool_types == [
            "specialist.tool.requested",
            "specialist.tool.authorized",
            "specialist.tool.started",
            "specialist.tool.completed",
        ]

        durable = handle.events(after=0, limit=500)
        durable_tool_events = [item.event for item in durable if ".tool." in item.event.event_type]
        assert [e.event_type for e in durable_tool_events] == [
            "specialist.tool.requested",
            "specialist.tool.authorized",
            "specialist.tool.started",
            "specialist.tool.completed",
        ]
        completed = durable_tool_events[-1]
        assert completed.metadata["tool_name"] == "Framework audit calculator"
        assert completed.metadata["output_preview"] == {"expression": "31 * 17 + 29", "result": 556}
    finally:
        runtime.shutdown()


def test_unverified_calculator_claim_rejected_deterministically():
    from agenttree.core.result_integrity import deterministic_acceptance_issues
    from agenttree.tools.runtime import _active_tool_session

    specialist = SpecialistAgent(id="spec-claim", name="Specialist")
    calc_tool = FunctionTool(
        function=lambda expression: {"expression": expression, "result": 556},
        name="Arithmetic Engine",
        description="Deterministic calculator",
        metadata={"source": "builtin", "builtin_kind": "calculator"},
    )
    registry = ToolRegistry()
    registry.register(calc_tool)
    bindings = ToolBindingRegistry()
    bindings.assign(specialist.id, calc_tool.id)
    session = ToolSession(registry, bindings, (specialist,), AgentTreeConfig(), "exec-claim-check")
    task = Task("Compute 31 * 17 + 29 and explain.")

    token = _active_tool_session.set(session)
    try:
        # Unverified claim of calculator use must be rejected deterministically.
        issues = deterministic_acceptance_issues(task, "I used the calculator tool and computed 556.")
        assert any("without recorded execution evidence" in item for item in issues)
        # Explicit disclaimer of NOT using the tool must not trigger a false positive.
        assert not deterministic_acceptance_issues(
            task, "I did not use the calculator tool; the analytical sum is 556."
        )
        # Once the tool actually executes, the claim is verified and accepted.
        res = session.invoke(ToolCall("c-1", calc_tool.name, specialist.id, "specialist", {"expression": "31 * 17 + 29"}, "exec-claim-check"))
        assert res.success is True
        assert not deterministic_acceptance_issues(task, "I used the calculator tool and computed 556.")
    finally:
        _active_tool_session.reset(token)
