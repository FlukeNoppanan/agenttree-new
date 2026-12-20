"""Core-backed runtime construction, execution, persistence, and safety."""

from qualification_fixture import QUALIFIED_METADATA

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from agenttree import ManagerAgent, RootAgent, SpecialistAgent
from agenttree.providers import (BaseProvider, ProviderAuthenticationError,
                                 ProviderConfig, ProviderRequest, ProviderResponse)
from sqlalchemy import func, select

from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.run import Run, TraceEvent
from backend.models.destination import ResultDelivery
from backend.models.tree import AgentConfig, Tree
from backend.schemas.destination import DestinationWrite
from backend.schemas.run import InvocationRequest, TestRunRequest as RunRequest
from backend.schemas.secret import SecretCreate
from backend.schemas.tree import TreeDraftPayload
from backend.services.errors import RunRequestError
from backend.services.destination_service import DestinationService, ResultDeliveryService
from backend.services.run_service import RunService
from backend.services.runtime_builder import RuntimeBuilder
from backend.services.secret_service import SecretService
from backend.services.tree_service import TreeService
from backend.api.runs import (
    get_run as api_get_run,
    get_run_trace as api_get_run_trace,
    list_runs as api_list_runs,
    list_tree_runs as api_list_tree_runs,
    test_run as api_test_run,
)
from backend.api.runtime import invoke_tree as api_invoke_tree


class ScriptedProvider(BaseProvider):
    def __init__(self, name: str, model: str, *, fail: Exception | None = None) -> None:
        super().__init__(ProviderConfig(provider_name=name, model=model))
        self.requests: list[ProviderRequest] = []
        self.fail = fail

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        strategy = request.metadata.get("strategy")
        payload = {
            "root_planning": {"delegate": True},
            "triage": {"objective": "Inspect network logs", "required_capabilities": ["network"]},
            "decomposition": {"subtasks": [{"objective": "Inspect the logs", "required_capabilities": ["log-analysis"]}]},
            "manager_review": {"decision": "pass", "feedback": "accepted"},
            "manager_synthesis": {"kind": "handoff", "content": "Reviewed log findings", "missing_requirements": []},
            "final_review": {"decision": "pass", "feedback": "complete"},
        }.get(strategy)
        content = json.dumps(payload) if payload is not None else "Network analysis complete"
        return ProviderResponse(content=content, provider=self.name, model=self.config.model)


def runtime_tree(database, *, output_type: str = "text",
                 secret_value: str = "SUPER_SECRET_PHASE8A_PROVIDER_VALUE"):
    secret = SecretService(database).create(SecretCreate(
        name=f"Runtime key {uuid4()}", secret_type="api_key",
        value=secret_value,
    ))
    provider = ProviderConnection(
        name="Runtime Provider",
        provider_type="openai",
        secret_id=secret.id,
        status="connected",
    )
    database.add(provider)
    database.flush()
    database.add(ProviderModel(
        provider_connection_id=provider.id,
        model_id="runtime-model",
        is_available=True,
        qualification_status="qualified", metadata_json=QUALIFIED_METADATA,
    ))
    database.commit()
    root_id, manager_id, specialist_id = (str(uuid4()) for _ in range(3))
    payload = TreeDraftPayload.model_validate({
        "name": "Runtime Tree",
        "description": "Execute real Core orchestration.",
        "agents": [
            {
                "id": root_id, "agent_type": "root", "name": "Root",
                "description": "Coordinate", "system_instruction": "Be decisive.",
                "capabilities": ["triage"], "provider_connection_id": provider.id,
                "model_id": "runtime-model",
            },
            {
                "id": manager_id, "agent_type": "manager", "name": "Network Manager",
                "parent_agent_id": root_id, "system_instruction": "Review network work.",
                "capabilities": ["network"], "provider_connection_id": provider.id,
                "model_id": "runtime-model",
            },
            {
                "id": specialist_id, "agent_type": "specialist", "name": "Log Analyst",
                "parent_agent_id": manager_id, "system_instruction": "Analyze logs carefully.",
                "capabilities": ["log-analysis"], "provider_connection_id": provider.id,
                "model_id": "runtime-model",
            },
        ],
        "trigger": {
            "trigger_type": "manual_form",
            "config": {"fields": [
                {"id": "objective", "name": "Objective", "type": "textarea", "required": True},
                {"id": "priority", "name": "Priority", "type": "select", "required": False, "options": ["low", "high"]},
                {"id": "attachment", "name": "Attachment", "type": "file", "required": False},
            ]},
        },
        "output": {
            "output_type": output_type,
            "delivery_type": "show_in_web",
            "config": {},
        },
    })
    tree = TreeService(database).create(payload)
    return tree, provider, (root_id, manager_id, specialist_id)


def scripted_builder(database, *, fail: Exception | None = None):
    created: list[ScriptedProvider] = []
    credentials: list[str | None] = []

    def factory(connection, model, credential, runtime_name):
        credentials.append(credential)
        provider = ScriptedProvider(runtime_name, model, fail=fail)
        created.append(provider)
        return provider

    return RuntimeBuilder(database, provider_factory=factory), created, credentials


def test_runtime_builder_builds_root_managers_specialists_and_capabilities(database) -> None:
    tree, _, ids = runtime_tree(database)
    builder, providers, credentials = scripted_builder(database)

    bundle = builder.build(tree.id)

    assert isinstance(bundle.runtime.root_agent, RootAgent)
    assert bundle.runtime.root_agent.id == ids[0]
    assert len(bundle.runtime.managers) == 1
    assert isinstance(bundle.runtime.managers[0], ManagerAgent)
    assert bundle.runtime.managers[0].capabilities == ("network",)
    assert bundle.runtime.managers[0].specialists == bundle.runtime.specialists
    assert isinstance(bundle.runtime.specialists[0], SpecialistAgent)
    assert bundle.runtime.specialists[0].capabilities == ("log-analysis",)
    assert bundle.runtime.provider_bindings[ids[2]] == providers[0].name
    assert credentials == ["SUPER_SECRET_PHASE8A_PROVIDER_VALUE"]
    assert bundle.sensitive_values == ("SUPER_SECRET_PHASE8A_PROVIDER_VALUE",)


def test_valid_test_run_executes_core_and_persists_output_state_and_real_trace(database) -> None:
    tree, _, _ = runtime_tree(database)
    builder, provider_instances, _ = scripted_builder(database)

    result = RunService(database, builder).test_run(
        tree.id,
        RunRequest(input={"objective": "Inspect network logs", "priority": "high"}),
    )

    assert result.status.value == "completed"
    assert result.output["value"] == "Network analysis complete"
    assert result.output["core_status"] == "completed"
    assert result.state["current_phase"] == "completed"
    assert result.duration_ms is not None
    assert result.trace
    assert result.trace[0].event_type == "execution.queued"
    assert result.trace[-1].event_type == "execution.completed"
    assert any(item.event_type == "root.synthesis.completed" for item in result.trace)
    core_sequences = [item.core_sequence for item in result.trace if item.core_sequence is not None]
    assert core_sequences == list(range(1, len(core_sequences) + 1))
    assert any(item.agent_name == "Log Analyst" for item in result.trace)
    strategies = [request.metadata.get("strategy") for request in provider_instances[0].requests]
    assert strategies == ["root_planning", "triage", "decomposition", None,
                          "manager_review", "manager_synthesis", "root_synthesis", "final_review"]
    final_review = provider_instances[0].requests[-1]
    assert final_review.context["manager_review_result"]["metadata"]["final_candidate"] == result.output["value"]
    assert database.scalar(select(func.count()).select_from(TraceEvent)) == len(result.trace)


def test_structured_output_preserves_core_final_content(database) -> None:
    tree, _, _ = runtime_tree(database, output_type="structured_json")
    builder, _, _ = scripted_builder(database)

    result = RunService(database, builder).test_run(
        tree.id, RunRequest(input={"objective": "Inspect network logs"}),
    )

    assert result.output["value"] == "Network analysis complete"
    assert result.output["orchestration"]["managers"][0]["subtasks"][0]["specialists"][0]["output"] == "Network analysis complete"


def test_execution_failure_transitions_to_failed_and_sanitizes_auth_error(database) -> None:
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(
        database,
        fail=ProviderAuthenticationError("Provider authentication failed"),
    )

    result = RunService(database, builder).test_run(
        tree.id, RunRequest(input={"objective": "Inspect network logs"}),
    )

    assert result.status.value == "failed"
    assert result.error_code == "PROVIDER_AUTH_ERROR"
    assert result.error_message == "Provider authentication failed"
    serialized = json.dumps(result.model_dump(mode="json"))
    assert "SUPER_SECRET_PHASE8A_PROVIDER_VALUE" not in serialized
    assert "Authorization" not in serialized
    live = RunService(database).live(tree.id)
    assert "SUPER_SECRET_PHASE8A_PROVIDER_VALUE" not in json.dumps(live.model_dump(mode="json"))
    stored = database.get(Run, result.id)
    assert stored.status == "failed"
    assert stored.finished_at is not None


def test_runtime_build_failure_is_persisted_with_safe_structured_error(database) -> None:
    tree, _, _ = runtime_tree(database)

    def broken_factory(connection, model, credential, runtime_name):
        raise RuntimeError(f"could not configure {credential}")

    result = RunService(
        database,
        RuntimeBuilder(database, provider_factory=broken_factory),
    ).test_run(tree.id, RunRequest(input={"objective": "Inspect network logs"}))

    assert result.status.value == "failed"
    assert result.error_code == "RUNTIME_BUILD_ERROR"
    assert result.error_message == "Provider runtime could not be created"
    assert "SUPER_SECRET_PHASE8A_PROVIDER_VALUE" not in json.dumps(result.model_dump(mode="json"))


def test_run_listing_detail_trace_and_filters(database) -> None:
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    service = RunService(database, builder)
    completed = service.test_run(
        tree.id, RunRequest(input={"objective": "Inspect network logs"}),
    )

    assert [item.id for item in service.list()] == [completed.id]
    assert [item.id for item in service.list(status="completed")] == [completed.id]
    assert service.list(status="failed") == []
    assert [item.id for item in service.list(tree_id=tree.id)] == [completed.id]
    assert service.get(completed.id).input["objective"] == "Inspect network logs"
    assert service.trace(completed.id)[-1].event_type == "execution.completed"


def test_live_snapshot_separates_runtime_from_multiple_executions(database) -> None:
    tree, _, _ = runtime_tree(database)
    other_tree, _, _ = runtime_tree(database)
    now = datetime.now(timezone.utc)
    runs = [
        Run(tree_id=tree.id, tree_version_id=tree.version.id, status=status,
            input_json={"objective": f"task {index}"}, metadata_json={},
            invocation_source="api", started_at=now)
        for index, status in enumerate(("running", "running", "pending", "completed", "failed"))
    ]
    foreign = Run(tree_id=other_tree.id, tree_version_id=other_tree.version.id,
                  status="completed", input_json={}, metadata_json={},
                  invocation_source="api", started_at=now)
    database.add_all([*runs, foreign])
    database.flush()
    database.add_all([
        TraceEvent(run_id=runs[3].id, sequence=2, event_type="orchestration.final_result_created",
                   payload_json={"metadata": {"password": "[REDACTED]"}}, created_at=now),
        TraceEvent(run_id=runs[3].id, sequence=1, event_type="orchestration.started",
                   payload_json={}, created_at=now),
    ])
    database.commit()

    snapshot = RunService(database).live(tree.id)
    assert snapshot.runtime_status == "unavailable"
    assert (snapshot.active_count, snapshot.queued_count, snapshot.completed_count, snapshot.failed_count) == (2, 1, 1, 1)
    assert len(snapshot.executions) == 5
    assert {item.run.id for item in snapshot.executions} == {run.id for run in runs}
    assert [event.sequence for event in snapshot.recent_activity] == [2, 1]
    assert foreign.id not in json.dumps(snapshot.model_dump(mode="json"))
    assert "secret-plaintext" not in json.dumps(snapshot.model_dump(mode="json"))


def test_invalid_tree_is_rejected_but_generic_json_input_is_accepted(database) -> None:
    tree, provider, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    service = RunService(database, builder)
    provider.status = "error"
    database.commit()

    with pytest.raises(RunRequestError) as provider_error:
        service.test_run(tree.id, RunRequest(input={"objective": "work"}))
    assert provider_error.value.error_code == "PROVIDER_UNAVAILABLE"
    assert database.scalar(select(func.count()).select_from(Run)) == 0

    provider.status = "connected"
    database.commit()
    empty = service.test_run(tree.id, RunRequest(input={}))
    arbitrary = service.test_run(tree.id, RunRequest(input={
        "case_id": "CASE-1", "attachment": {"name": "report.txt"},
    }))
    assert empty.status.value == "completed"
    assert arbitrary.input["case_id"] == "CASE-1"
    assert database.scalar(select(func.count()).select_from(Run)) == 2


def test_missing_provider_and_model_have_specific_runtime_validation_codes(database) -> None:
    tree, provider, ids = runtime_tree(database)
    root = database.get(AgentConfig, ids[0])
    root.provider_connection_id = None
    database.commit()
    result = RuntimeBuilder(database).validate(tree.id)
    assert any(item.code == "PROVIDER_NOT_FOUND" for item in result.errors)

    root.provider_connection_id = provider.id
    root.model_id = "missing-model"
    database.commit()
    result = RuntimeBuilder(database).validate(tree.id)
    assert any(item.code == "MODEL_NOT_AVAILABLE" for item in result.errors)


def test_run_api_functions_create_list_detail_and_trace(database, monkeypatch) -> None:
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    monkeypatch.setattr(
        "backend.api.runs.RunService",
        lambda session: RunService(session, builder),
    )

    from starlette.requests import Request
    from backend.models.auth import User
    owner = User(username="fixture-run-owner", username_key="fixture-run-owner", password_hash="unused", is_admin=True)
    database.add(owner)
    database.commit()
    request = Request({"type": "http", "state": {"user_id": owner.id}})
    created = api_test_run(tree.id, RunRequest(input={"objective": "Inspect network logs"}), request, database)
    assert database.get(Run, created.id).submitted_by_user_id == owner.id

    assert [item.id for item in api_list_runs(request, None, None, database)] == [created.id]
    assert [item.id for item in api_list_tree_runs(tree.id, None, database)] == [created.id]
    assert api_get_run(created.id, database).id == created.id
    assert api_get_run_trace(created.id, database)[0].event_type == "execution.queued"


def test_tree_without_legacy_input_or_output_executes_generic_json(database) -> None:
    tree, _, _ = runtime_tree(database)
    stored = database.get(Tree, tree.id)
    stored.current_version.trigger = None
    stored.current_version.output = None
    database.commit()
    builder, _, _ = scripted_builder(database)

    result = RunService(database, builder).invoke(
        tree.id,
        InvocationRequest(input={"case_id": "CASE-001", "data": {"severity": "high"}}),
    )

    assert result.status.value == "completed"
    assert result.input["case_id"] == "CASE-001"
    assert result.output["type"] == "structured_json"


def test_repeated_invocations_and_multiple_trees_are_isolated(database) -> None:
    tree_a, _, _ = runtime_tree(database)
    tree_b, _, _ = runtime_tree(database)
    builder, created_providers, _ = scripted_builder(database)
    service = RunService(database, builder)

    first = service.invoke(tree_a.id, InvocationRequest(input={"case": "A-1"}))
    second = service.invoke(tree_a.id, InvocationRequest(input={"case": "A-2"}))
    other = service.invoke(tree_b.id, InvocationRequest(input={"case": "B-1"}))

    assert len({first.id, second.id, other.id}) == 3
    assert first.tree_id == second.tree_id == tree_a.id
    assert other.tree_id == tree_b.id
    assert first.tree_version_id != other.tree_version_id
    assert first.input != second.input
    assert len(created_providers) == 3


class RecordingDestinationAdapter:
    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.calls: list[tuple[dict, str | None]] = []

    def deliver(self, destination, payload, credential) -> None:
        self.calls.append((payload, credential))
        if self.failure:
            raise self.failure


def test_destinations_deliver_independently_and_persist_outcomes(database) -> None:
    tree, _, _ = runtime_tree(database)
    webhook_secret = SecretService(database).create(SecretCreate(
        name="Webhook token", secret_type="bearer", value="destination-super-secret",
    ))
    DestinationService(database).create(tree.id, DestinationWrite.model_validate({
        "name": "Operations Webhook", "destination_type": "webhook",
        "configuration": {"url": "https://example.test/results", "timeout_seconds": 10},
        "secret_id": webhook_secret.id,
    }))
    adapter = RecordingDestinationAdapter()
    delivery = ResultDeliveryService(database, webhook_adapter=adapter)
    builder, _, _ = scripted_builder(database)

    result = RunService(database, builder, delivery_service=delivery).invoke(
        tree.id,
        InvocationRequest(input={"case_id": "INC-1"}, metadata={"source": "portal"}),
    )

    assert result.status.value == "completed"
    assert {item.destination_type.value for item in result.delivery_results} == {
        "store_in_studio", "api_response", "webhook",
    }
    assert all(item.status.value == "success" for item in result.delivery_results)
    assert adapter.calls[0][0]["run_id"] == result.id
    assert adapter.calls[0][1] == "destination-super-secret"
    assert database.scalar(select(func.count()).select_from(ResultDelivery)) == 3


def test_webhook_failure_does_not_corrupt_run_or_leak_credentials(database) -> None:
    tree, _, _ = runtime_tree(database)
    secret = SecretService(database).create(SecretCreate(
        name="Destination key", secret_type="api_key", value="never-leak-me",
    ))
    DestinationService(database).create(tree.id, DestinationWrite.model_validate({
        "name": "Broken Webhook", "destination_type": "webhook",
        "configuration": {"url": "https://example.test/fail"}, "secret_id": secret.id,
    }))
    adapter = RecordingDestinationAdapter(RuntimeError("401 Bearer never-leak-me"))
    builder, _, _ = scripted_builder(database)

    result = RunService(
        database, builder,
        delivery_service=ResultDeliveryService(database, webhook_adapter=adapter),
    ).invoke(tree.id, InvocationRequest(input={"message": "work"}))

    assert result.status.value == "completed"
    webhook = next(item for item in result.delivery_results if item.destination_type.value == "webhook")
    assert webhook.status.value == "failed"
    assert webhook.sanitized_error == "Webhook delivery failed"
    assert "never-leak-me" not in json.dumps(result.model_dump(mode="json"))
    assert all(item.status.value == "success" for item in result.delivery_results if item.destination_type.value != "webhook")


def test_runtime_api_uses_same_execution_pipeline(database, monkeypatch) -> None:
    tree, _, _ = runtime_tree(database)
    builder, _, _ = scripted_builder(database)
    monkeypatch.setattr("backend.api.runtime.RunService", lambda session: RunService(session, builder))

    result = api_invoke_tree(
        tree.id,
        InvocationRequest(input={"message": "Investigate"}, metadata={"caller": "api-test"}),
        database,
    )

    assert result.invocation_source == "api"
    assert result.metadata == {"caller": "api-test", "execution_mode": "fast"}
    assert result.input == {"message": "Investigate"}


def test_filtered_run_pages_count_only_authorized_trees(database):
    from datetime import timedelta
    first, _, _ = runtime_tree(database)
    other, _, _ = runtime_tree(database)
    first_model = database.get(Tree, first.id)
    first_model.name = "Coverage 100%_Tree"
    now = datetime.now(timezone.utc)
    for index in range(6):
        database.add(Run(id=f"allowed-{index}", tree_id=first.id,
            tree_version_id=first.version.id, status="completed" if index % 2 else "failed",
            input_json={"objective":"test"}, metadata_json={}, invocation_source="studio_test",
            started_at=now-timedelta(days=index), created_at=now-timedelta(days=index)))
    database.add(Run(id="forbidden",tree_id=other.id,tree_version_id=other.version.id,
        status="completed",input_json={},metadata_json={},invocation_source="api",started_at=now,created_at=now))
    database.commit()
    service = RunService(database)
    page = service.page(allowed_tree_ids={first.id},page=2,page_size=2)
    assert page.total == 6 and [item.id for item in page.items] == ["allowed-2","allowed-3"]
    assert service.page(allowed_tree_ids=set(),page=1,page_size=2).total == 0
    assert service.page(allowed_tree_ids={first.id},page=1,page_size=2,tree_id=other.id).total == 0
    assert service.page(allowed_tree_ids={first.id},page=1,page_size=10,status="completed").total == 3
    assert service.page(allowed_tree_ids={first.id},page=1,page_size=10,search="100%_").total == 6
    assert service.page(allowed_tree_ids={first.id},page=1,page_size=10,search="allowed-4").total == 1
    assert service.page(allowed_tree_ids={first.id},page=1,page_size=10,after=now-timedelta(days=2),before=now).total == 3
    assert service.page(allowed_tree_ids={first.id},page=4,page_size=2).items == []


def test_sqlite_run_lock_reserves_writer_before_reading_status(database):
    from sqlalchemy import text, update
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    tree, _, _ = runtime_tree(database)
    service = RunService(database)
    run = service.prepare(tree.id, InvocationRequest(input={"objective": "Inspect network logs"}))
    identity = run.id
    service._lock_run(run)
    with Session(database.get_bind()) as competing:
        competing.execute(text("PRAGMA busy_timeout=0"))
        try:
            with pytest.raises(OperationalError, match="database is locked"):
                competing.execute(update(Run).where(Run.id == identity).values(status="cancelled"))
        finally:
            competing.rollback()
            competing.execute(text("PRAGMA busy_timeout=30000"))
            competing.commit()
    database.rollback()
    assert service.get(identity).status == "pending"


def test_cancellation_does_not_claim_already_finished_core_run(database):
    from types import SimpleNamespace
    from agenttree.core.execution_store import ExecutionState

    tree, _, _ = runtime_tree(database)
    runtime = SimpleNamespace(cancel=lambda _identity: SimpleNamespace(state=ExecutionState.COMPLETED))
    service = RunService(database, core_runtime=runtime)
    run = service.prepare(tree.id, InvocationRequest(input={"objective": "Inspect network logs"}))
    run.status = "running"
    database.commit()

    state = service.cancel_run(run.id)
    assert state.status == "running" and run.cancellation_requested_at is None


def test_hierarchical_deep_recovers_from_deterministic_format_revision_without_execution_error(database):
    """Offline Studio RunService E2E for hierarchical_deep: verbose round-0 candidate -> clean revision -> completed."""
    from agenttree.providers import BaseProvider, ProviderCapabilities, ProviderConfig, ProviderResponse

    tree, _, _ = runtime_tree(database)

    class _DeepRecoveryProvider(BaseProvider):
        def __init__(self, name: str, model: str) -> None:
            super().__init__(ProviderConfig(provider_name=name, model=model))
            self.root_synth_calls = 0

        @property
        def capabilities(self):
            return ProviderCapabilities(structured_output=True)

        def generate(self, request):
            strategy = request.metadata.get("strategy")
            if strategy == "root_planning":
                content = json.dumps({"delegate": True, "decision_reason": "independent_verification"})
            elif strategy == "triage":
                content = json.dumps({"objective": "Calculate 17 + 26", "required_capabilities": ["network"]})
            elif strategy == "decomposition":
                content = json.dumps({"subtasks": [{"objective": "Verify 17 + 26", "required_capabilities": ["log-analysis"]}]})
            elif strategy == "manager_review":
                content = json.dumps({"decision": "pass", "feedback": "Verified 17 + 26 = 43."})
            elif strategy == "manager_synthesis":
                content = json.dumps({"kind": "deliverable", "content": "Verified sum: 17 + 26 = 43.", "missing_requirements": []})
            elif strategy == "root_synthesis":
                self.root_synth_calls += 1
                if self.root_synth_calls == 1:
                    content = "43\n\nStep-by-step verification: 17 + 26 = 43."
                else:
                    assert "strictly adheres" not in request.context.get("revision_feedback", "")
                    assert "Return ONLY the bare numeric value" in request.context.get("revision_feedback", "")
                    content = "43"
            elif strategy == "final_review":
                content = json.dumps({
                    "decision": "pass",
                    "feedback": "The final candidate '43' strictly adheres to the instruction to answer with only the number.",
                })
            else:
                content = "17 + 26 = 43 (independently verified)."
            return ProviderResponse(content=content, provider=self.name, model=self.config.model)

    builder = RuntimeBuilder(
        database,
        provider_factory=lambda _conn, model, _cred, name: _DeepRecoveryProvider(name, model),
    )
    service = RunService(database, builder)
    run = service.prepare(
        tree.id,
        InvocationRequest(input={"input": "Calculate 17 + 26. Answer with only the number."}, execution_mode="deep"),
        invocation_source="studio_test",
        require_team_execution=True,
    )
    detail = service.execute(run.id)

    assert detail.status.value == "completed", detail.error_message
    assert detail.error_code is None
    assert detail.output["value"] == "43"
    event_types = [e.event_type for e in detail.trace]
    assert "delivery.deterministic_validation_failed" in event_types
    assert "orchestration.final_review_revision_requested" in event_types
    assert "orchestration.final_review_passed" in event_types
