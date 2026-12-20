"""Regression checks at Studio's runtime, transport, and migration boundaries."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from threading import Event, Thread
from types import SimpleNamespace

from agenttree.core.execution_runtime import ExecutionCapacityError
from agenttree.providers import ProviderRequest
from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.base import Base
from backend.models.provider import ProviderConnection
from backend.models.run import Run, TraceEvent
from backend.models.tool import ToolConnection
from backend.providers.factory import create_provider_adapter
from backend.providers.generation import create_generation_provider
from backend.schemas.run import InvocationRequest
from backend.schemas.tree import TreeDraftPayload
from backend.services import async_runs
from backend.services.model_discovery_service import ModelDiscoveryService
from backend.services.run_service import RunService
from backend.services.runtime_builder import RuntimeBuilder
from backend.services.tree_service import TreeService
from tests.test_public_api import clients, make_member  # noqa: F401
from tests.test_runs import runtime_tree, scripted_builder


def test_openai_tool_binding_agrees_between_ready_and_runtime(database):
    tree, connection, ids = runtime_tree(database)
    tool = ToolConnection(name="Artifact", tool_type="artifact", status="connected", enabled=True, config_json={})
    database.add(tool)
    database.flush()
    service = TreeService(database)
    service.save_draft(tree.id, TreeDraftPayload(name=tree.name, agents=tree.version.model_dump()["agents"],
        tool_assignments=[{"agent_config_id": ids[2], "tool_connection_id": tool.id}]))
    assert service.validate(tree.id, mark_ready=True).valid
    bundle = RuntimeBuilder(database).build(tree.id)
    try:
        assert bundle.runtime.providers[0].capabilities.tool_calling is True
        assert bundle.runtime.tool_bindings[ids[2]]
    finally:
        bundle.close()
    model = connection.models[0]
    model.metadata_json = json.dumps({**json.loads(model.metadata_json), "capabilities": {"tools": False}})
    database.commit()
    assert "provider_tool_incompatible" in {error.code for error in service.validate(tree.id).errors}
    assert "PROVIDER_TOOL_INCOMPATIBLE" in {
        error.code for error in RuntimeBuilder(database).validate(tree.id).errors
    }


@pytest.mark.parametrize("provider_type", ["groq", "openrouter", "cerebras"])
def test_custom_endpoint_used_for_discovery_qualification_and_generation(database, monkeypatch, provider_type):
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            paths.append(self.path)
            self.respond({"data": [{"id": "fixture", "object": "model"}]})

        def do_POST(self):
            paths.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.respond({"model": "fixture", "choices": [{"message": {"content": "OK"}}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/proxy/v1"
            connection = ProviderConnection(id=f"fixture-{provider_type}", name=provider_type,
                                            provider_type=provider_type, base_url=url)
            mock_credential = "synthetic-key"
            discovery = create_provider_adapter(provider_type, url)
            assert discovery.discover_models(mock_credential)[0].model_id == "fixture"
            service = ModelDiscoveryService(database)
            monkeypatch.setattr(service, "_credential", lambda _: mock_credential)
            service._verify_generation(connection, "fixture")
            decision_provider = service._decision_provider(connection, "fixture")
            assert decision_provider.generate(ProviderRequest(prompt="Fixture")).content == "OK"
            assert create_generation_provider(connection, "fixture", mock_credential).generate(
                ProviderRequest(prompt="Fixture")).content == "OK"
            assert paths == ["/proxy/v1/models", *["/proxy/v1/chat/completions"] * 3]
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_recovery_backlog_defers_and_dispatches_when_capacity_frees(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'recovery.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    started, release, done = Event(), Event(), Event()
    calls = []
    with factory() as db:
        tree, _, _ = runtime_tree(db)
        now = datetime.now(timezone.utc)
        for index, status in enumerate(("running", "pending", "pending", "running")):
            db.add(Run(id=f"phase1-{index}", tree_id=tree.id, tree_version_id=tree.version.id,
                       status=status, input_json={}, metadata_json={}, started_at=now,
                       created_at=now + timedelta(seconds=index)))
        db.commit()

    class Coordinator(async_runs.AsyncRunCoordinator):
        @staticmethod
        def _execute(factory, run_id, timeout_seconds, recover=False):
            calls.append((run_id, recover))
            if run_id == "phase1-0":
                started.set()
                assert release.wait(5)
            with factory() as session:
                run = session.get(Run, run_id)
                if run.status != "cancelled":
                    run.status = "completed"
                    session.commit()
            if run_id == "phase1-2":
                done.set()

    monkeypatch.setattr("backend.services.run_service.get_studio_runtime", lambda: SimpleNamespace(
        has_record=lambda run_id: run_id == "phase1-0"))
    coordinator = Coordinator(workers=1, pending=0)
    try:
        with factory() as db:
            assert async_runs.reconcile_interrupted_runs(db, factory=factory, coordinator=coordinator) == 4
        assert started.wait(3)
        with factory() as db:
            assert db.get(Run, "phase1-1").status == "pending"
            legacy = RunService(db).get("phase1-3")
            assert legacy.status == "failed" and legacy.error_code == "RECOVERY_UNAVAILABLE"
            db.get(Run, "phase1-2").status = "cancelled"
            db.commit()
        assert calls == [("phase1-0", True)]
        release.set()
        assert done.wait(5)
        with factory() as db:
            assert db.get(Run, "phase1-1").status == "completed"
            assert db.get(Run, "phase1-2").status == "cancelled"
        assert calls == [("phase1-0", True), ("phase1-1", False), ("phase1-2", False)]
    finally:
        release.set()
        coordinator.shutdown()
        engine.dispose()


@pytest.mark.parametrize("source", ["studio_live", "user_chat", "public_api_v2"])
def test_pending_recovery_reuses_original_deadline(database, source):
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    attempted = []

    def submit(*args, timeout):
        attempted.append(timeout)
        raise ExecutionCapacityError("fixture queue full")

    service = RunService(database, builder, core_runtime=SimpleNamespace(submit=submit))
    request = InvocationRequest(input={"input": "fixture run"}, metadata={"_runtime_timeout_seconds": 4000})
    run = service.prepare(tree.id, request, invocation_source=source, timeout_seconds=60)
    metadata = dict(run.metadata_json)
    assert metadata["_runtime_timeout_seconds"] == 60
    metadata["_runtime_deadline_at"] = (datetime.now(timezone.utc) + timedelta(seconds=20)).isoformat()
    run.metadata_json = metadata
    database.commit()
    service.execute(run.id)  # Startup recovery has no transient timeout argument.
    assert len(attempted) == 1 and 0 < attempted[0] <= 20

    expired = service.prepare(tree.id, request, invocation_source=source, timeout_seconds=60)
    expired.metadata_json = {**expired.metadata_json,
        "_runtime_deadline_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}
    database.commit()
    result = service.execute(expired.id)
    assert result.status == "failed" and result.error_code == "RUN_TIMEOUT"
    assert len(attempted) == 1
    assert database.query(TraceEvent).filter_by(run_id=expired.id, event_type="execution.failed").count() == 1


@pytest.mark.parametrize("failure", ["capacity", "exception", "cancelled"])
def test_unregistered_mcp_clients_closed_on_each_early_exit(database, monkeypatch, failure):
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    original_build = builder.build
    closed, released = [], []

    def submit(*args, **kwargs):
        if failure == "cancelled":
            pytest.fail("Pre-admission cancellation must not call submit")
        if failure == "capacity":
            raise ExecutionCapacityError("fixture queue full")
        raise RuntimeError("fixture admission failure")

    service = RunService(database, builder, core_runtime=SimpleNamespace(
        submit=submit, release=released.append))

    def build(*args):
        bundle = original_build(*args)
        if failure == "cancelled":
            row.status = "cancelled"
            database.commit()
        return replace(bundle, mcp_clients=(SimpleNamespace(close=lambda: closed.append(row.id)),))

    monkeypatch.setattr(builder, "build", build)
    for _ in range(2):
        row = service.prepare(tree.id, InvocationRequest(input={"input": "cleanup fixture"}))
        assert service.execute(row.id).status == ("cancelled" if failure == "cancelled" else "failed")
    assert len(closed) == len(set(closed)) == 2
    assert released == []


def test_event_cursor_backfill_and_explicit_migration_target(tmp_path, monkeypatch):
    target = tmp_path / "explicit.db"
    untouched = tmp_path / "env-target.db"
    monkeypatch.setenv("AGENTTREE_STUDIO_DATABASE_URL", f"sqlite:///{untouched}")
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{target}")
    command.upgrade(config, "0016_chat_uploads")
    engine = create_engine(f"sqlite:///{target}")
    with sessionmaker(bind=engine)() as db:
        tree, _, _ = runtime_tree(db)
        now = datetime.now(timezone.utc)
        run = Run(tree_id=tree.id, tree_version_id=tree.version.id, status="completed",
                  input_json={}, metadata_json={}, started_at=now)
        db.add(run)
        db.flush()
        for sequence, cursor, kind in [
            (1, 4, "execution.started"), (2, None, "subtask.dependency.completed"),
            (3, None, "subtask.dependency.blocked"), (4, 9, "execution.completed"),
        ]:
            db.add(TraceEvent(run_id=run.id, sequence=sequence, core_sequence=cursor,
                              event_type=kind, payload_json={}, created_at=now))
        db.commit()
    engine.dispose()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    assert not untouched.exists()
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT sequence,core_sequence FROM trace_events ORDER BY sequence").fetchall() == [
            (1, 4), (2, 10), (3, 11), (4, 9),
        ]


def test_cookie_links_keep_ownership_and_sse_resumes_from_header(clients, monkeypatch):
    admin, external, factory = clients
    monkeypatch.setattr("backend.api.studio_runs.get_async_run_coordinator", lambda: SimpleNamespace(
        submit=lambda *args, **kwargs: None))
    with factory() as db:
        tree, _, _ = runtime_tree(db)
        assert TreeService(db).validate(tree.id, mark_ready=True).valid
        tree_id = tree.id
    response = admin.post("/api/workspace/studio/runs", json={"tree_id": tree_id, "input": "Fixture"})
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["links"]["self"] == f"/api/workspace/studio/runs/{accepted['run_id']}"
    assert admin.get(accepted["links"]["self"]).json()["links"] == accepted["links"]
    _, _, bearer = make_member(admin, external, [tree_id])
    assert external.get(accepted["links"]["self"], headers=bearer).status_code == 401
    bearer_state = external.get(f"/api/v2/runs/{accepted['run_id']}", headers=bearer)
    assert bearer_state.status_code == 200 and bearer_state.json()["links"]["self"].startswith("/api/v2/")
    admin.post(accepted["links"]["cancel"])
    with factory() as db:
        run = db.get(Run, accepted["run_id"])
        now = datetime.now(timezone.utc)
        for sequence in (2, 3):
            db.add(TraceEvent(run_id=run.id, sequence=sequence, core_sequence=sequence,
                              event_type="subtask.dependency.completed", payload_json={}, created_at=now))
        db.commit()
    tail = admin.get(accepted["links"]["stream"], headers={"Last-Event-ID": "2"})
    assert tail.status_code == 200
    assert "id: 3\n" in tail.text and "id: 2\n" not in tail.text
    page = admin.get(accepted["links"]["events"], params={"after": 2}).json()
    assert [item["sequence"] for item in page["events"]] == [3]
