"""Regression gates joining local Core, persistence, builder and SSE contracts."""

import os
from pathlib import Path
import subprocess
import sys

import pytest
from sqlalchemy import select

from backend.api.public_v2 import _stream
from backend.core import public_api
from backend.core.local_instance import local_instance_lock
from backend.models.tree import AgentConfig
from backend.models.run import TraceEvent
from backend.schemas.run import InvocationRequest
from backend.services.core_runtime import StudioAgentTreeRuntime
from backend.services.errors import ResourceConflictError
from backend.services.run_service import RunService
from backend.services.tree_service import TreeService
from tests.test_runs import runtime_tree, scripted_builder
from tests.test_trees import connected_provider, valid_payload
from tests.test_phase8a_core_runtime import streaming_bundle


def test_ready_stale_snapshot_rejected_without_overwriting_current(database):
    service = TreeService(database)
    payload = valid_payload(connected_provider(database))
    first = service.create(payload)
    service.validate(first.id, mark_ready=True)
    first = service.get(first.id)
    guarded = payload.model_copy(update={"expected_version_id": first.current_version_id,
                                         "expected_updated_at": first.updated_at})
    accepted = service.replace_ready_configuration(first.id, guarded.model_copy(update={"name": "Editor A"}))
    with pytest.raises(ResourceConflictError):
        service.replace_ready_configuration(first.id, guarded.model_copy(update={"description": "Editor B"}))
    assert service.get(first.id).name == "Editor A"
    assert service.get(first.id).current_version_id == accepted.current_version_id


def test_draft_stale_snapshot_rejected_even_when_version_id_is_unchanged(database):
    service = TreeService(database)
    payload = valid_payload(connected_provider(database))
    first = service.create(payload)
    guarded = payload.model_copy(update={"expected_version_id": first.current_version_id,
                                         "expected_updated_at": first.updated_at})
    accepted = service.save_draft(first.id, guarded.model_copy(update={"name": "Editor A"}))
    assert accepted.current_version_id == first.current_version_id
    with pytest.raises(ResourceConflictError):
        service.save_draft(first.id, guarded.model_copy(update={"name": "Editor B"}))
    assert service.get(first.id).name == "Editor A"


def test_builder_maps_specialist_settings_into_executable_core_policy(database):
    tree, _, ids = runtime_tree(database)
    specialist = database.get(AgentConfig, ids[2])
    specialist.settings_json = {"autonomous_tool_use": False, "max_tool_calls": 1,
                                "max_tool_iterations": 1, "tool_loop_timeout_seconds": 1}
    database.commit()
    builder, _, _ = scripted_builder(database)
    worker = builder.build(tree.id).agents_by_id[ids[2]]
    assert worker.metadata["tool_policy"] == {
        "enabled": False, "max_calls": 1, "max_rounds": 1, "timeout_seconds": 1.0}


@pytest.mark.parametrize("path,event", [("cancel", "execution.cancelled"), ("build", "execution.failed")])
def test_pre_core_terminal_paths_have_one_durable_sse_event(database, database_factory, path, event):
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    service = RunService(database, runtime_builder=builder)
    run = service.prepare(tree.id, InvocationRequest(input={}))
    if path == "cancel":
        service.cancel_run(run.id)
        service.cancel_run(run.id)
    else:
        builder.build = lambda *args: (_ for _ in ()).throw(RuntimeError("synthetic build failure"))
        assert service.execute(run.id).status == "failed"
        assert service.execute(run.id).status == "failed"
    events = list(database.scalars(select(TraceEvent).where(TraceEvent.run_id == run.id)))
    assert [item.event_type for item in events].count(event) == 1
    frames = list(_stream(database_factory, run.id, 0, "fixture"))
    assert sum(f"event: run.{event.split('.')[-1]}" in frame for frame in frames) == 1


def test_rate_limiter_bounds_cardinality_without_evicting_active_peers(monkeypatch):
    monkeypatch.setattr(public_api, "_buckets", {})
    monkeypatch.setattr(public_api, "_bucket_expiry", {})
    monkeypatch.setattr(public_api, "_MAX_BUCKETS", 3)
    monkeypatch.setattr(public_api, "_next_sweep", 0)
    now = [0.0]
    monkeypatch.setattr(public_api, "monotonic", lambda: now[0])
    for identity in ("a", "b", "c"):
        assert not public_api.rate_limited("auth", identity, limit=1)
    assert public_api.rate_limited("auth", "new", limit=1)
    assert public_api.rate_limited("auth", "a", limit=1)
    now[0] = 61
    assert not public_api.rate_limited("auth", "new", limit=1)
    assert len(public_api._buckets) == 1


def test_local_instance_lock_prevents_overlapping_startup(tmp_path):
    path = tmp_path / "runtime.lock"
    with local_instance_lock(path):
        with pytest.raises(RuntimeError, match="Another local Studio"):
            with local_instance_lock(path):
                pass
    with local_instance_lock(path):
        pass


def test_studio_durable_store_recovers_a_queued_record_from_new_process(tmp_path):
    path = tmp_path / "runtime.sqlite3"
    script = '''
from threading import Event
from agenttree.models import Task
from agenttree.core.execution_codec import dumps
from agenttree.core.execution_store import SQLiteExecutionStore, ExecutionRecord, ExecutionState, utc_now
from agenttree.core.execution_runtime import tree_fingerprint
from tests.test_phase8a_core_runtime import streaming_bundle
import sys
release = Event(); release.set()
bundle = streaming_bundle(Event(), release)
now = utc_now()
SQLiteExecutionStore(sys.argv[1]).create(ExecutionRecord("restart-run", ExecutionState.QUEUED,
    tree_fingerprint(bundle.runtime), dumps(Task(id="restart-run", objective="recover")), now, now))
'''
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).parent) + os.pathsep + environment.get("PYTHONPATH", "")
    subprocess.run([sys.executable, "-c", script, str(path)], check=True, timeout=10, env=environment,
                   cwd=Path(__file__).resolve().parents[1])
    from threading import Event
    release = Event(); release.set()
    runtime = StudioAgentTreeRuntime(store_path=path)
    try:
        assert runtime.inspect_recoverable() == ("restart-run",)
        handle = runtime.recover("restart-run", streaming_bundle(Event(), release))
        assert handle.result(timeout=5).success
        assert runtime.inspect_recoverable() == ()
    finally:
        runtime.shutdown()


def test_completed_core_result_is_recovered_into_studio_without_provider_replay(database, tmp_path):
    from agenttree.models import Task
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    first = StudioAgentTreeRuntime(store_path=tmp_path / "runtime.sqlite3")
    service = RunService(database, runtime_builder=builder, core_runtime=first)
    run = service.prepare(tree.id, InvocationRequest(input={"input": "network logs"}))
    run.status = "running"
    database.commit()
    # Crash boundary: Core finished durably; Studio has not ingested its result.
    first.submit(run.id, builder.build(tree.id, run.tree_version_id),
                 Task(id=run.id, objective="Inspect network logs")).result(timeout=15)
    first.shutdown()
    second = StudioAgentTreeRuntime(store_path=tmp_path / "runtime.sqlite3")
    rebuilt, providers, _ = scripted_builder(database)
    try:
        recovered = RunService(database, runtime_builder=rebuilt, core_runtime=second).execute(run.id, recover=True)
        assert recovered.status == "completed" and recovered.output is not None
        assert providers and all(not provider.requests for provider in providers)
        terminal = list(database.scalars(select(TraceEvent).where(
            TraceEvent.run_id == run.id, TraceEvent.event_type == "execution.completed")))
        assert len(terminal) == 1
    finally:
        second.shutdown()


def test_startup_does_not_replay_legacy_running_work_without_a_core_journal(database, database_factory, monkeypatch):
    from backend.services import async_runs
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    runtime = StudioAgentTreeRuntime()
    service = RunService(database, runtime_builder=builder, core_runtime=runtime)
    queued = service.prepare(tree.id, InvocationRequest(input={}))
    interrupted = service.prepare(tree.id, InvocationRequest(input={}))
    interrupted.status = "running"
    database.commit()
    dispatched = []
    class Coordinator:
        def submit(self, factory, run_id, **options):
            dispatched.append((run_id, options))
    monkeypatch.setattr(async_runs, "RunService", lambda database: service)
    try:
        async_runs.reconcile_interrupted_runs(database, factory=database_factory, coordinator=Coordinator())
        assert dispatched == [(queued.id, {"recover": False})]
        assert interrupted.status == "failed" and interrupted.error_code == "RECOVERY_UNAVAILABLE"
    finally:
        runtime.shutdown()


def test_http_transport_timeout_has_uncertain_outcome():
    import httpx
    from agenttree import AgentTreeConfig, RootAgent
    from agenttree.tools import ToolBindingRegistry, ToolCall, ToolRegistry
    from agenttree.tools.runtime import ToolSession
    from backend.tools.http_api import HTTPAPITool
    def failed(request):
        raise httpx.ReadTimeout("synthetic accepted request timeout")
    tool = HTTPAPITool(tool_id="write", name="write", description="fixture",
                       configuration={"url": "http://fixture.invalid", "method": "POST"},
                       transport=httpx.MockTransport(failed))
    root = RootAgent(id="root", name="Root")
    registry, bindings = ToolRegistry(), ToolBindingRegistry()
    registry.register(tool); bindings.assign(root.id, tool.id)
    session = ToolSession(registry, bindings, (root,), AgentTreeConfig(), "run")
    result = session.invoke(ToolCall("one", "write", root.id, "root", {}, "run"))
    assert result.error_type == "ToolOutcomeUnknown" and result.metadata["outcome_unknown"]
