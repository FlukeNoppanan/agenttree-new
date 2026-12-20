"""Physical capacity, uncertain effects, policy, and recovery identity regressions."""

from threading import Event
from time import monotonic, sleep

import pytest

from agenttree import AgentTreeConfig, RootAgent, SpecialistAgent, Task
from agenttree.core import ExecutionRuntime, ExecutionRecoveryBlocked
from agenttree.core.execution_codec import dumps
from agenttree.core.execution_control import ExecutionCancelled
from agenttree.core.execution_runtime import tree_fingerprint
from agenttree.core.execution_store import InMemoryExecutionStore, ExecutionRecord, ExecutionState, OperationState, utc_now
from agenttree.core.external_calls import ExternalCallPool, ExternalCallCapacityError
from agenttree.core.operation_journal import OperationJournal, _active_operation_journal
from agenttree.tools import FunctionTool, ToolBindingRegistry, ToolCall, ToolRegistry
from agenttree.tools.runtime import ToolSession
from tests.test_execution_runtime import build_tree


def wait_for(predicate):
    deadline = monotonic() + 2
    while not predicate():
        assert monotonic() < deadline
        sleep(0.01)


def test_cancel_releases_worker_but_keeps_physical_call_accounted():
    started, release = Event(), Event()
    first = build_tree(slow=(started, release))
    runtime = ExecutionRuntime(max_workers=1, max_pending=0)
    try:
        handle = runtime.submit(first, Task(objective="blocked"))
        assert started.wait(2)
        handle.cancel()
        with pytest.raises(ExecutionCancelled):
            handle.result(timeout=2)
        wait_for(lambda: handle.execution_id not in runtime._controls)
        assert runtime.external_calls.outstanding == 1
        assert runtime.submit(build_tree(), Task(objective="next")).result(timeout=3).success
        assert runtime.external_calls.outstanding == 1
        began = monotonic()
        runtime.shutdown(timeout=0.1)
        assert monotonic() - began < 0.5
    finally:
        release.set()
        runtime.shutdown()


def test_wait_timeouts_do_not_allow_unbounded_physical_calls():
    release = Event()
    pool = ExternalCallPool(2)
    try:
        for _ in range(2):
            with pytest.raises(TimeoutError):
                pool.call(lambda: release.wait(2), timeout=0.01)
        assert pool.outstanding == 2
        with pytest.raises(ExternalCallCapacityError):
            pool.call(lambda: True)
    finally:
        release.set()
    wait_for(lambda: pool.outstanding == 0)
    assert pool.call(lambda: "available") == "available"


def tool_session(agent=None, **config):
    agent = agent or RootAgent(id="agent", name="Root")
    registry, bindings = ToolRegistry(), ToolBindingRegistry()
    return agent, registry, bindings, ToolSession(registry, bindings, (agent,), AgentTreeConfig(**config), "run")


def test_timeout_is_uncertain_and_same_tool_cannot_be_dispatched_again():
    release, effect = Event(), Event()
    def act():
        release.wait(2)
        effect.set()
    agent, registry, bindings, session = tool_session(tool_timeout=0.01)
    tool = FunctionTool(name="write", function=act)
    registry.register(tool); bindings.assign(agent.id, tool.id)
    try:
        result = session.invoke(ToolCall("one", "write", agent.id, "root", {}, "run"))
        assert result.error_type == "ToolTimeout" and result.metadata["outcome_unknown"]
        assert not effect.is_set()
        again = session.invoke(ToolCall("two", "write", agent.id, "root", {}, "run"))
        assert again.error_type == "ToolOutcomeUnknown"
        assert session.metrics["executed"] == 1
    finally:
        release.set()
    assert effect.wait(1)


def test_uncertain_tool_timeout_is_not_committed_as_reusable_failure():
    release = Event()
    agent, registry, bindings, session = tool_session(tool_timeout=0.01)
    tool = FunctionTool(name="write", function=lambda: release.wait(2))
    registry.register(tool); bindings.assign(agent.id, tool.id)
    store = InMemoryExecutionStore()
    now = utc_now()
    store.create(ExecutionRecord("run", ExecutionState.QUEUED, "fingerprint", dumps(Task(id="run", objective="test")), now, now))
    journal = OperationJournal(store, "run")
    token = _active_operation_journal.set(journal)
    try:
        with pytest.raises(ExecutionRecoveryBlocked, match="reconciliation"):
            session.invoke(ToolCall("one", "write", agent.id, "root", {}, "run"))
        operation = store.list_operations("run")[0]
        assert operation.state is OperationState.UNCERTAIN and operation.result_json is None
    finally:
        _active_operation_journal.reset(token)
        release.set()


@pytest.mark.parametrize("enabled,expected", [(False, "ToolDisabled"), (True, "ToolBudgetExceeded")])
def test_specialist_policy_controls_actual_invocations(enabled, expected):
    worker = SpecialistAgent(id="agent", name="Worker", metadata={"tool_policy": {"enabled": enabled, "max_calls": 1}})
    agent, registry, bindings, session = tool_session(worker)
    calls = []
    tool = FunctionTool(name="lookup", function=lambda: calls.append(1) or "ok")
    registry.register(tool); bindings.assign(agent.id, tool.id)
    session.invoke(ToolCall("one", "lookup", agent.id, "specialist", {}, "run"))
    result = session.invoke(ToolCall("two", "lookup", agent.id, "specialist", {}, "run"))
    assert result.error_type == expected
    assert len(calls) == int(enabled)
    assert bool(session.definitions(agent.id)) == enabled


def test_fingerprint_detects_triage_changes_and_is_reconstructable():
    first, second = build_tree(), build_tree()
    assert tree_fingerprint(first) == tree_fingerprint(second)
    second._engine.triage._fallback_capabilities = ("other",)
    assert tree_fingerprint(first) != tree_fingerprint(second)


def test_specialist_round_limit_stops_the_second_requested_tool():
    from agenttree.providers import ProviderRequest
    from agenttree.providers.exceptions import ProviderConfigurationError
    from tests.test_tool_runtime import ScriptProvider, call
    worker = SpecialistAgent(id="agent", name="Worker", metadata={"tool_policy": {"max_rounds": 1}})
    agent, registry, bindings, session = tool_session(worker)
    effects = []
    tool = FunctionTool(name="lookup", function=lambda value: effects.append(value) or value)
    registry.register(tool); bindings.assign(agent.id, tool.id)
    provider = ScriptProvider([("", (call(call_id="one"),)), ("", (call(call_id="two"),))])
    with pytest.raises(ProviderConfigurationError, match="round budget"):
        session.generate(agent.id, provider, ProviderRequest(prompt="test"), "specialist")
    assert effects == [3]


def test_specialist_loop_deadline_bounds_a_blocked_provider():
    from agenttree.providers import ProviderRequest
    from tests.test_execution_runtime import ScriptProvider
    release = Event()
    worker = SpecialistAgent(id="agent", name="Worker", metadata={"tool_policy": {"timeout_seconds": 0.02}})
    agent, _, _, session = tool_session(worker)
    provider = ScriptProvider("policy-timeout", lambda request: release.wait(2) or "late")
    started = monotonic()
    try:
        with pytest.raises(TimeoutError):
            session.generate(agent.id, provider, ProviderRequest(prompt="test"), "specialist")
        assert monotonic() - started < 0.5
    finally:
        release.set()
