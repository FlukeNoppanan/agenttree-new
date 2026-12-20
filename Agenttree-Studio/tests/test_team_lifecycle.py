"""Conversation lifecycle acceptance through the actual Studio service boundaries."""

from copy import deepcopy
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from agenttree.providers import ProviderResponse
from sqlalchemy import func, select

from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.chat import ChatSession, ConversationLifecycle
from backend.models.run import Run, TraceEvent
from backend.models.runtime_policy import ArchitectJob
from backend.models.tree import Tree, TreeVersion
from backend.services import architect_jobs, team_architect, team_lifecycle
from backend.services.errors import RunRequestError
from tests.test_primary_assistant import (
    API, DIRECT, QUESTION, READY, assistant, get, message, open_room, wait_for,  # noqa: F401
)
from tests.test_public_api import clients  # noqa: F401
from tests.test_runs import ScriptedProvider
from tests.test_team_architect import ScriptedArchitect, design, seed
from tests.test_user_workspace import member


@pytest.fixture
def lifecycle(assistant, monkeypatch, tmp_path):
    admin, client, factory, calls, scripts, assistant_models = assistant
    monkeypatch.setenv("AGENTTREE_STUDIO_RUNTIME_STORE", str(tmp_path / "core.sqlite"))
    with factory() as db:
        models = seed(db)
    blueprint = design("Study Review", [("network", "log-analysis")])
    blueprint["agents"][0]["capabilities"] = ["coordination"]
    generator = ScriptedArchitect([deepcopy(blueprint) for _ in range(12)])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)

    runtime = []
    class StudioProvider(ScriptedProvider):
        def generate(self, request):
            result = super().generate(request)
            if request.metadata.get("strategy") == "root_synthesis":
                return ProviderResponse(content="Reviewed study schedule and checklist.", provider=self.name,
                                        model=self.config.model)
            return result

    def make_runtime(connection, model, credential, provider_name):
        provider = StudioProvider(provider_name, model)
        runtime.append(provider)
        return provider

    monkeypatch.setattr("backend.services.runtime_builder.create_generation_provider", make_runtime)
    scripts["a-primary"] = {"assistant_route": READY}
    return admin, client, factory, scripts, assistant_models, models, generator, runtime


def ready_room(client, models):
    room = open_room(client, assistant_model_id=models["a-primary"])
    assert message(client, room, "Independently verify the schedule.").status_code == 202
    saved = wait_for(client, room, {"TEAM_REQUIRED", "FAILED"})
    assert saved["conversation"]["state"] == "TEAM_REQUIRED", saved
    return room


def authorize(client, room, models, **overrides):
    payload = {"request_id": str(uuid4()), "requirement_version": 1, "architect_model_id": models.architect,
               "mode": "automatic", "execute": True, "max_agents": 3, "execution_mode": "deep", **overrides}
    response = client.post(f"{API}/{room}/lifecycle", json=payload)
    assert response.status_code == 202, response.text
    return response.json(), payload


def step(factory, client, room, initial, statuses):
    deadline = monotonic() + 15
    endpoint = f"{API}/{room}/lifecycle/{initial['id']}"
    while monotonic() < deadline:
        team_lifecycle.tick(factory)
        response = client.get(endpoint)
        assert response.status_code == 200, response.text
        state = response.json()
        if state["state"] in statuses:
            return state
        sleep(.04)
    raise AssertionError(state)


def test_automatic_same_chat_end_to_end_and_followup(lifecycle):
    """T01–T11, T13, T20 through Studio, existing Architect and Core runtime fixtures."""
    admin, _, factory, scripts, models, architect, generator, runtime = lifecycle
    room = open_room(admin, assistant_model_id=models["a-primary"])
    scripts["a-primary"] = {"assistant_route": QUESTION}
    assert message(admin, room, "I need a team to compare and verify study schedules.").status_code == 202
    first = wait_for(admin, room, {"CLARIFYING", "FAILED"})
    assert first["conversation"]["questions"]
    scripts["a-primary"] = {"assistant_route": READY}
    answer = {"request_id": str(uuid4()), "requirement_version": 1,
              "answers": [{"field": "constraints", "choices": ["2 hours"]}]}
    assert admin.post(f"{API}/{room}/clarifications", json=answer).status_code == 202
    assert wait_for(admin, room, {"TEAM_REQUIRED", "FAILED"})["conversation"]["state"] == "TEAM_REQUIRED"
    initial, payload = authorize(admin, room, architect, requirement_version=2)
    duplicate = admin.post(f"{API}/{room}/lifecycle", json=payload)
    assert duplicate.json()["id"] == initial["id"]
    finished = step(factory, admin, room, initial, {"COMPLETED", "BLOCKED", "FAILED"})
    assert finished["state"] == "COMPLETED", str(finished)
    assert finished["knowledge_status"] == "DISABLED"
    assert generator.requests
    saved = get(admin, room)
    assert saved["id"] == room and saved["tree_id"] == finished["team_id"]
    assert sum(m.get("run_id") == finished["run_id"] for m in saved["messages"]) == 1
    assert saved["messages"][-1]["status"] == "completed"
    assert "study schedule" in saved["messages"][-1]["text"].casefold()
    assert any(request.metadata.get("strategy") == "final_review" for p in runtime for request in p.requests)
    assert admin.get(f"/api/trees/{finished['team_id']}").status_code == 200
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ChatSession)) == 1
        assert db.scalar(select(func.count()).select_from(ArchitectJob)) == 1
        assert db.scalar(select(func.count()).select_from(Tree)) == 1
        assert db.scalar(select(func.count()).select_from(Run)) == 1
        job = db.scalar(select(ArchitectJob))
        scope = team_lifecycle._scope(db.get(ConversationLifecycle, initial["id"]))
        request = job.policy["_request_payload"]
        assert request["max_agents"] == scope.max_agents == 3
        assert request["configuration"]["count_mode"] == "manual"
        assert len(team_lifecycle._proposal(job, scope).proposal.draft.agents) == 3
        with pytest.raises(RunRequestError) as error:
            team_lifecycle._proposal(job, scope.model_copy(update={"max_agents": 2}))
        assert error.value.error_code == "LIFECYCLE_TEAM_LIMIT"
        run = db.get(Run, finished["run_id"])
        assert run.tree_version_id == finished["team_version_id"]
    scripts["a-primary"] = {"assistant_route": DIRECT, "assistant_reply": "The checklist describes the review."}
    assert message(admin, room, "What is the checklist for?").status_code == 202
    followup = wait_for(admin, room, {"DIRECT_CHAT", "FAILED"})
    assert followup["messages"][-1]["text"] == "The checklist describes the review."
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Run)) == 1
    scripts["a-primary"] = {"assistant_route": READY}
    assert message(admin, room, "Ask the team to update the schedule.").status_code == 202
    assert wait_for(admin, room, {"TEAM_REQUIRED", "FAILED"})["conversation"]["state"] == "TEAM_REQUIRED"
    next_lifecycle, _ = authorize(admin, room, architect, requirement_version=3,
                                  action="use_bound_team", architect_model_id=None)
    next_finished = step(factory, admin, room, next_lifecycle, {"COMPLETED", "BLOCKED", "FAILED"})
    assert next_finished["state"] == "COMPLETED", next_finished
    assert next_finished["team_id"] == finished["team_id"]
    assert next_finished["run_id"] != finished["run_id"]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ArchitectJob)) == 1
        assert db.scalar(select(func.count()).select_from(Tree)) == 1
        assert db.scalar(select(func.count()).select_from(Run)) == 2


def test_fast_authorized_team_overrides_direct_root_plan_and_runs_reviews(lifecycle, monkeypatch):
    admin, _, factory, _, models, architect, _, runtime = lifecycle
    original = ScriptedProvider.generate

    def propose_direct(provider, request):
        if request.metadata.get("strategy") == "root_planning":
            provider.requests.append(request)
            return ProviderResponse(content='{"delegate":false,"direct_output":"Unreviewed direct draft"}',
                                    provider=provider.name, model=provider.config.model)
        return original(provider, request)

    monkeypatch.setattr(ScriptedProvider, "generate", propose_direct)
    room = ready_room(admin, models)
    initial, _ = authorize(admin, room, architect, execution_mode="fast")
    finished = step(factory, admin, room, initial, {"COMPLETED", "FAILED", "BLOCKED"})
    assert finished["state"] == "COMPLETED", finished
    strategies = {request.metadata.get("strategy") for provider in runtime for request in provider.requests}
    assert {"manager_review", "final_review"} <= strategies
    with factory() as db:
        kinds = set(db.scalars(select(TraceEvent.event_type).where(TraceEvent.run_id == finished["run_id"])))
        assert "root.direct_response" not in kinds
        assert "orchestration.final_review_passed" in kinds


def test_observed_context_limit_stops_dispatch_before_run_exists(lifecycle, monkeypatch):
    admin, _, factory, _, models, architect, _, runtime = lifecycle
    monkeypatch.setattr("backend.services.team_context.ollama_context_limits",
                        lambda origin, model: {"configured_context": 1024})
    room = ready_room(admin, models)
    initial, _ = authorize(admin, room, architect)
    result = step(factory, admin, room, initial, {"COMPLETED", "FAILED", "BLOCKED"})
    assert result["error_code"] == "LIFECYCLE_MODEL_CONTEXT", result
    assert result["run_id"] is None and not runtime
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Run)) == 0


def test_manual_approval_and_restart_recovers_saved_tree_and_bound_chat(lifecycle):
    """T12–T14: manual consent, durable IDs, and recovery between persisted stages."""
    admin, _, factory, _, models, architect, _, _ = lifecycle
    room = ready_room(admin, models)
    initial, _ = authorize(admin, room, architect, mode="manual")
    pending = step(factory, admin, room, initial, {"AWAITING_APPROVAL", "FAILED", "BLOCKED"})
    assert pending["state"] == "AWAITING_APPROVAL", str(pending)
    assert pending["preview"]["agents"]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tree)) == 0
    endpoint = f"{API}/{room}/lifecycle/{initial['id']}"
    assert admin.post(f"{endpoint}/approve", json={"proposal_id": str(uuid4())}).status_code == 409
    approved = {"proposal_id": pending["preview"]["id"], "execute": False}
    assert admin.post(f"{endpoint}/approve", json=approved).status_code == 202
    assert admin.post(f"{endpoint}/approve", json=approved).status_code == 202
    # Crash after the existing save service commits and before the lifecycle
    # stores the version. The proposal ID is the Tree primary key on retry.
    with factory() as db:
        record = db.get(ConversationLifecycle, initial["id"])
        job = db.get(ArchitectJob, record.architect_job_id)
        owner = db.get(User, job.owner)
        tree_id = team_architect.TeamArchitect(db, owner).save_conversation_proposal(job, []).id
        assert record.team_version_id is None
    bound = step(factory, admin, room, initial, {"TEAM_READY", "FAILED", "BLOCKED"})
    assert bound["state"] == "TEAM_READY" and bound["team_id"] == tree_id, bound
    assert get(admin, room)["active_run_id"] is None
    assert admin.post(f"{endpoint}/execute").status_code == 202
    assert admin.post(f"{endpoint}/execute").status_code == 202
    assert step(factory, admin, room, initial, {"COMPLETED", "FAILED"})["state"] == "COMPLETED"
    current = get(admin, room)
    switched = admin.put(f"{API}/{room}/bound-team", json={
        "tree_id": None, "conversation_version": current["conversation_version"],
    })
    assert switched.status_code == 200, switched.text
    assert switched.json()["id"] == room and switched.json()["tree_id"] is None
    assert switched.json()["messages"] == current["messages"]


def test_revocation_and_other_tenant_cannot_inspect_private_team(lifecycle):
    """T16, T18: recheck approval and user/tenant isolation even if grants say all."""
    admin, client, factory, _, models, architect, _, _ = lifecycle
    user = member(admin, client, "lifecycle_owner", [], ["use_trees","manage_trees_agents","manage_providers_models"])
    room = ready_room(client, models)
    initial, _ = authorize(client, room, architect, mode="manual")
    pending = step(factory, client, room, initial, {"AWAITING_APPROVAL", "FAILED", "BLOCKED"})
    assert pending["state"] == "AWAITING_APPROVAL", str(pending)
    path = f"{API}/{room}/lifecycle/{initial['id']}"
    assert admin.get(path).status_code == 404
    assert admin.put(f"/api/users/{user['id']}", json={"permissions":["use_trees"]}).status_code == 200
    assert client.post(f"{path}/approve", json={"proposal_id": pending["preview"]["id"]}).status_code == 403
    assert admin.put(f"/api/users/{user['id']}", json={"permissions":["use_trees","manage_trees_agents","manage_providers_models"]}).status_code == 200
    assert client.post(f"{path}/approve", json={"proposal_id":pending["preview"]["id"],"execute":True}).status_code == 202
    completed = step(factory, client, room, initial, {"COMPLETED","FAILED","BLOCKED"})
    assert completed["state"] == "COMPLETED", completed
    assert admin.get(f"/api/trees/{completed['team_id']}").status_code == 403
    assert admin.get(f"/api/runs/{completed['run_id']}").status_code == 403
    assert admin.get(f"{API}/{room}").status_code == 404


def test_private_file_consent_keeps_lifecycle_blocked(lifecycle):
    """T17: locally read files cannot cause an indirect Architect transfer."""
    admin, _, factory, _, models, architect, _, _ = lifecycle
    room = open_room(admin, assistant_model_id=models["a-primary"])
    upload = admin.post(f"{API}/{room}/uploads", params={"filename":"study.txt"}, content=b"Private study schedule",
                        headers={"Content-Type":"application/octet-stream"})
    assert upload.status_code == 201, upload.text
    assert message(admin, room, "Use the attachment to design a team.", upload_ids=[upload.json()["id"]]).status_code == 202
    assert wait_for(admin, room, {"TEAM_REQUIRED","FAILED"})["conversation"]["local_only"] is True
    result = admin.post(f"{API}/{room}/lifecycle", json={
        "request_id":str(uuid4()), "requirement_version":1, "architect_model_id":architect.architect,
        "mode":"automatic", "allow_external_models":True, "allow_external_files":True,
    })
    assert result.status_code == 409, result.text
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ArchitectJob)) == 0


def test_blocked_knowledge_and_cancelled_lifecycle_never_create_team(lifecycle, monkeypatch):
    """T05, T15, T19: gate failure remains blocked; cancellation disarms the request."""
    admin, _, factory, _, models, architect, _, _ = lifecycle
    seen = []
    def blocked(self, payload, *args, **kwargs):
        seen.append(payload.learning)
        raise RunRequestError("LEARNING_GATE_BLOCKED", "Fixture requires additional evidence", status_code=409)
    monkeypatch.setattr(team_architect.TeamArchitect, "generate_multistage", blocked)
    room = ready_room(admin, models)
    blocked_job, _ = authorize(admin, room, architect, knowledge="reuse")
    halted = step(factory, admin, room, blocked_job, {"BLOCKED","FAILED"})
    assert halted["state"] == "BLOCKED", halted
    assert seen[0].knowledge_mode == "akaa" and seen[0].retain is False
    room = ready_room(admin, models)
    queued, _ = authorize(admin, room, architect)
    assert admin.post(f"{API}/{room}/lifecycle/{queued['id']}/cancel").status_code == 202
    assert step(factory, admin, room, queued, {"CANCELLED"})["state"] == "CANCELLED"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tree)) == 0
        assert db.scalar(select(func.count()).select_from(Run)) == 0


def test_schema_checked_single_call_records_fixture_metrics(assistant, monkeypatch):
    _, client, _, _, scripts, models = assistant
    monkeypatch.setenv("AGENTTREE_ASSISTANT_SINGLE_CALL","1")
    scripts["a-primary"] = {"assistant_route": {**DIRECT, "direct_answer":"Bangkok is the capital of Thailand."}}
    room = open_room(client, assistant_model_id=models["a-primary"])
    assert message(client, room, "เมืองหลวงของไทยคืออะไร").status_code == 202
    response = wait_for(client, room, {"DIRECT_CHAT","FAILED"})
    answer = response["messages"][-1]
    assert answer["text"] == "Bangkok is the capital of Thailand."
    assert answer["inference"]["single_call"] and answer["inference"]["model_calls"] == 1
    assert answer["inference"]["elapsed_seconds"] >= 0


@pytest.mark.parametrize("stop_by", ["cancel", "revoke"])
def test_running_team_cancels_through_core_and_retries_without_duplicate_reply(lifecycle, monkeypatch, stop_by):
    from agenttree.core.execution_control import check_execution

    admin, client, factory, _, models, architect, _, _ = lifecycle
    user = member(admin, client, "runtime_scope_owner", [],
                  ["manage_trees_agents","manage_providers_models","use_trees"])
    room = ready_room(client, models)
    started = Event()
    released = Event()

    class Waiting(ScriptedProvider):
        def generate(self, request):
            if request.metadata.get("strategy") == "root_planning":
                started.set()
                released.wait(8)
                check_execution()
            return super().generate(request)

    monkeypatch.setattr("backend.services.runtime_builder.create_generation_provider",
                        lambda conn, model, credential, provider_name: Waiting(provider_name, model))
    initial, _ = authorize(client, room, architect)
    running = step(factory, client, room, initial, {"EXECUTING","FAILED","BLOCKED"})
    assert running["state"] == "EXECUTING", str(running)
    endpoint = f"{API}/{room}/lifecycle/{initial['id']}"
    try:
        for _ in range(20):
            team_lifecycle.tick(factory)
            if started.wait(.1):
                break
        assert started.is_set()
        if stop_by == "cancel":
            assert client.post(f"{endpoint}/cancel").status_code == 202
        else:
            assert admin.put(f"/api/users/{user['id']}", json={"permissions":["manage_trees_agents","manage_providers_models"]}).status_code == 200
        team_lifecycle.tick(factory)
    finally:
        released.set()
    stopped = step(factory, client, room, initial, {"CANCELLED","FAILED","COMPLETED"})
    assert stopped["state"] == "CANCELLED", str(stopped)
    if stop_by == "revoke":
        assert stopped["error_code"] == "LIFECYCLE_RUN_PERMISSION"
        assert admin.put(f"/api/users/{user['id']}", json={
            "permissions":["manage_trees_agents","manage_providers_models","use_trees"],
        }).status_code == 200
    key = str(uuid4())
    assert client.post(f"{endpoint}/retry", params={"request_id":key}).status_code == 202
    assert client.post(f"{endpoint}/retry", params={"request_id":key}).status_code == 202
    assert step(factory, client, room, initial, {"COMPLETED","FAILED","CANCELLED"})["state"] == "COMPLETED"
    restored = get(client, room)
    replies = [m for m in restored["messages"] if m.get("run_id")]
    assert [m["status"] for m in replies] == ["cancelled", "completed"]
    assert len({m["id"] for m in replies}) == 2
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Run)) == 2
        assert db.scalar(select(func.count()).select_from(ArchitectJob)) == 1


def test_interrupted_architect_retries_existing_job(lifecycle, monkeypatch):
    admin, _, factory, _, models, architect, _, _ = lifecycle
    original = team_architect.TeamArchitect.generate_multistage
    observed = []
    def interrupted(self, request, cancelled, **options):
        observed.append(options["job_id"])
        if len(observed) == 1:
            raise RunRequestError("ARCHITECT_TIMEOUT", "Provider fixture interrupted before Blueprint", status_code=504)
        return original(self, request, cancelled, **options)

    monkeypatch.setattr(team_architect.TeamArchitect, "generate_multistage", interrupted)
    room = ready_room(admin, models)
    initial, _ = authorize(admin, room, architect, execute=False)
    failed = step(factory, admin, room, initial, {"FAILED","BLOCKED"})
    with factory() as db:
        job = db.get(ArchitectJob, failed["architect_job_id"])
        job.state = "interrupted"
        db.commit()
    endpoint = f"{API}/{room}/lifecycle/{initial['id']}"
    assert admin.post(f"{endpoint}/retry").status_code == 202
    ready = step(factory, admin, room, initial, {"TEAM_READY","FAILED","BLOCKED"})
    assert ready["state"] == "TEAM_READY", str(ready)
    assert observed == [failed["architect_job_id"], failed["architect_job_id"]]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ArchitectJob)) == 1
        assert db.scalar(select(func.count()).select_from(Tree)) == 1


def test_continue_research_reuses_blocked_job_and_frozen_scope(lifecycle, monkeypatch):
    from backend.models.runtime_policy import RuntimePolicy

    admin, _, factory, _, models, architect, _, _ = lifecycle
    with factory() as db:
        db.add(RuntimePolicy(scope="studio:experience-memory", values={"research_enabled":True}))
        db.commit()

    observed = []
    def gated(self, payload, cancelled, **options):
        observed.append((options["job_id"], payload, options["pipeline_checkpoint"]))
        options["progress"].checkpoint({
            "current_stage":"knowledge_sufficiency", "knowledge_sufficiency":"BLOCKED",
            "evidence":{"decision":"insufficient", "akaa":{"termination":"research_budget",
                          "research_budget":{"mode":"standard"}}},
        })
        raise RunRequestError("LEARNING_GATE_BLOCKED", "Still missing verified evidence.", status_code=409)

    monkeypatch.setattr(team_architect.TeamArchitect, "generate_multistage", gated)
    room = ready_room(admin, models)
    initial, _ = authorize(admin, room, architect, knowledge="research")
    first = step(factory, admin, room, initial, {"BLOCKED","FAILED"})
    assert first["state"] == "BLOCKED", str(first)
    endpoint = f"{API}/{room}/lifecycle/{initial['id']}"
    assert admin.post(f"{endpoint}/retry").status_code == 409
    continued = admin.post(f"{endpoint}/retry?continue_research=true")
    assert continued.status_code == 202, continued.text
    second = step(factory, admin, room, initial, {"BLOCKED","FAILED"})
    assert second["state"] == "BLOCKED", str(second)
    assert len(observed) == 2 and observed[1][0] == observed[0][0]
    assert observed[1][1].model_dump() == observed[0][1].model_dump()
    assert observed[1][1].learning_gate_override is None
    assert observed[1][2] is not None
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tree)) == 0


def test_private_lifecycle_run_on_shared_team_is_owner_scoped(assistant):
    admin, _, factory, _, _, _ = assistant
    with factory() as db:
        owner = db.scalar(select(User).where(User.username=="assistant_reader"))
        team = Tree(name="Existing shared Team",status="draft")
        db.add(team);db.flush()
        version = TreeVersion(tree_id=team.id, version_number=1)
        db.add(version);db.flush()
        team.current_version_id=version.id
        private_run = Run(tree_id=team.id,tree_version_id=version.id,status="completed",started_at=utc_now(),
                          invocation_source="user_chat",submitted_by_user_id=owner.id,
                          metadata_json={"_conversation_lifecycle_id":str(uuid4())},
                          input_json={"input":"private conversation"})
        db.add(private_run);db.commit()
        tree_id, run_id = team.id, private_run.id
    assert admin.get(f"/api/trees/{tree_id}").status_code == 200
    assert admin.get(f"/api/runs/{run_id}").status_code == 403
    assert admin.get(f"/api/studio/runs/{run_id}").status_code == 404
    assert all(item["id"] != run_id for item in admin.get(f"/api/trees/{tree_id}/runs").json())
    assert all(item["id"] != run_id for item in admin.get("/api/runs?page=1").json()["items"])
    assert admin.get(f"/api/trees/{tree_id}/live").json()["executions"] == []


def test_lifecycle_keeps_explicit_team_count_from_authorized_user_message(lifecycle):
    from backend.schemas.conversation import LifecycleAuthorization
    from backend.services.architect_configuration import explicit_team_size

    admin, _, factory, _, models, architect, _, _ = lifecycle
    room_id = open_room(admin, assistant_model_id=models['a-primary'])
    assert message(admin, room_id, 'Create a team of exactly three agents to independently verify the schedule.').status_code == 202
    assert wait_for(admin, room_id, {'TEAM_REQUIRED', 'FAILED'})['conversation']['state'] == 'TEAM_REQUIRED'
    with factory() as db:
        room = db.get(ChatSession, room_id)
        scope = LifecycleAuthorization(request_id=uuid4(), requirement_version=1, architect_model_id=architect.architect, max_agents=4)
        frozen = room.assistant_json['requirements']
        request = team_lifecycle._design_request(db, room, db.get(User, room.user_id), scope, frozen, [])
        assert explicit_team_size(request.requirements) == 3
        assert request.max_agents == 4
