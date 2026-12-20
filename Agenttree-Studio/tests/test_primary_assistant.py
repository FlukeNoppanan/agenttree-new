"""Primary Assistant acceptance tests through private Studio conversations."""

from datetime import datetime, timedelta, timezone
import json
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from agenttree.core.execution_control import check_execution
from agenttree.providers import BaseProvider, ProviderConfig, ProviderResponse
from agenttree.providers.exceptions import ProviderModelNotFoundError
from agenttree.providers.models import ProviderCapabilities, ProviderStreamChunk
from sqlalchemy import func, select

from backend.models.chat import ChatSession
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.run import Run
from backend.models.runtime_policy import RuntimePolicy
from backend.models.tree import Tree
from backend.providers.generation import govern_generation
from backend.schemas.secret import SecretCreate
from backend.services import architect_jobs, conversations, primary_assistant
from backend.services.secret_service import SecretService
from tests.test_public_api import clients  # noqa: F401
from tests.test_user_workspace import member

API = "/api/workspace/chats"
DIRECT = {"route": "DIRECT_RESPONSE", "reason": "general_conversation"}
READY = {
    "route": "TEAM_REQUIRED", "reason": "independent_verification",
    "requirements": {"objective": "Compare three study plans", "deliverables": ["Comparison and verification"],
                     "constraints": ["Use the chosen time budget"], "language": "English",
                     "verification": ["Cross-check timetable"], "unresolved_assumptions": ["Use a weekly view"]},
}
QUESTION = {
    "route": "CLARIFICATION_REQUIRED", "reason": "missing_user_input",
    "requirements": {"objective": "Compare study plans", "deliverables": ["Comparison"],
                     "missing_information": ["constraints"]},
    "questions": [{"field": "constraints", "prompt": "What time budget applies?",
                   "kind": "single_choice", "options": ["2 hours", "4 hours"]},
                  {"field": "preferences", "prompt": "How should it look?", "optional": True},
                  {"field": "verification", "prompt": "What should we verify?", "optional": True,
                   "kind": "multiple_choice", "options": ["Sources", "Dates"]}],
}


@pytest.fixture
def assistant(clients, monkeypatch, tmp_path):
    admin, client, factory = clients
    member(admin, client, "assistant_reader", [], [])
    monkeypatch.setenv("AGENTTREE_STUDIO_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    calls = []
    scripts = {}
    with factory() as db:
        local = ProviderConnection(name="Stage Local", provider_type="ollama", status="connected",
                                   base_url="http://127.0.0.1:11434")
        secret = SecretService(db).create(SecretCreate(name="stage fixture", value="fixture-test-credential"))
        cloud = ProviderConnection(name="Stage External", provider_type="openai", status="connected",
                                   secret_id=secret.id)
        db.add_all([local, cloud])
        db.flush()
        models = {}
        for connection, name in [(local, "a-primary"), (local, "b-recovery"), (cloud, "c-external")]:
            model = ProviderModel(id=str(uuid4()), provider_connection_id=connection.id, model_id=name,
                                  qualification_status="qualified")
            db.add(model)
            models[name] = model.id
        db.commit()

    class FixtureProvider(BaseProvider):
        @property
        def capabilities(self):
            return ProviderCapabilities(streaming=self.config.model in scripts.get("stream", []))

        def generate(self, request):
            purpose = request.metadata["purpose"]
            payload = json.loads(request.prompt)
            calls.append((self.config.model, purpose, payload))
            output = scripts.get(self.config.model, {}).get(purpose, DIRECT if purpose == "assistant_route" else "A saved final answer.")
            if callable(output):
                output = output(payload)
            if isinstance(output, Exception):
                raise output
            return ProviderResponse(content=json.dumps(output) if isinstance(output, dict) else output,
                                    provider="fixture", model=self.config.model)

        def generate_stream(self, request):
            yield from scripts["chunks"](request)

    def construct(connection, model, secret):
        return govern_generation(FixtureProvider(ProviderConfig(provider_name="fixture", model=model)), connection, secret)

    monkeypatch.setattr(primary_assistant, "create_generation_provider", construct)
    return admin, client, factory, calls, scripts, models


def open_room(client, **options):
    reply = client.post(API, json=options)
    assert reply.status_code == 201, reply.text
    return reply.json()["id"]


def message(client, room, body="Hello", **params):
    payload = {"request_id": str(uuid4()), "text": body, **params}
    return client.post(f"{API}/{room}/messages", json=payload)


def get(client, room):
    reply = client.get(f"{API}/{room}")
    assert reply.status_code == 200, reply.text
    return reply.json()


def wait_for(client, room, states):
    timer = monotonic() + 7
    while monotonic() < timer:
        value = get(client, room)
        if value["conversation"]["state"] in states:
            return value
        sleep(.03)
    raise AssertionError(get(client, room))


def test_teamless_default_and_multi_turn_no_run_or_architect(assistant, monkeypatch):
    """T01–T03 and T10: ordinary questions use memory and do not create a team."""
    _, client, factory, calls, _, models = assistant
    monkeypatch.setattr(architect_jobs, "submit", lambda *args: pytest.fail("ordinary chat called Architect"))
    assert client.get(f"{API}/assistant-models").status_code == 200
    assert client.put(f"{API}/assistant-preference", json={"model_id": models["b-recovery"]}).status_code == 200
    room = open_room(client)
    assert get(client, room)["conversation"]["model_id"] == models["b-recovery"]
    assert message(client, room).status_code == 202
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    assert saved["messages"][-1]["text"] == "A saved final answer."
    assert client.put(f"{API}/{room}/assistant-model", json={"model_id": None}).status_code == 200
    assert message(client, room, "Continue").status_code == 202
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT"
    assert calls[-1][2]["conversation"] == [
        {"role": "user", "content": "Hello"}, {"role": "assistant", "content": "A saved final answer."},
    ]
    assert [call[0] for call in calls] == ["b-recovery", "b-recovery", "a-primary", "a-primary"]
    with factory() as db:
        assert db.get(ChatSession, room).messages_json[-1]["text"] == saved["messages"][-1]["text"]
        assert db.scalar(select(func.count()).select_from(Run)) == 0
        assert db.scalar(select(func.count()).select_from(Tree)) == 0


def test_typed_constraints_and_explicit_handoff(assistant, monkeypatch):
    """T04–T07, T13, T14: clarify user intent, then hand off only on explicit action."""
    admin, client, _, calls, scripts, models = assistant
    captured = []
    monkeypatch.setattr(architect_jobs, "submit", lambda db, user, request, identity:
                        captured.append((user.id, request, identity)) or {"id": identity, "state": "queued"})
    scripts["a-primary"] = {"assistant_route": QUESTION}
    room = open_room(admin)
    assert message(admin, room, "Compare schedules and independently verify the best option.").status_code == 202
    saved = wait_for(admin, room, {"CLARIFYING", "FAILED"})
    assert saved["conversation"]["state"] == "CLARIFYING", saved
    assert saved["conversation"]["requirements"]["status"] == "needs_input"
    assert saved["conversation"]["questions"][0]["options"] == ["2 hours", "4 hours"]
    assert captured == []
    end = f"{API}/{room}/clarifications"
    invalid = {"request_id": str(uuid4()), "requirement_version": 1,
               "answers": [{"field": "constraints", "delegate": True}]}
    assert admin.post(end, json=invalid).status_code == 422
    payload = {"request_id": str(uuid4()), "requirement_version": 1,
               "answers": [{"field": "constraints", "choices": ["2 hours"]},
                           {"field": "preferences", "delegate": True},
                           {"field": "verification", "choices": ["Sources", "Dates"]}]}
    scripts["a-primary"] = {"assistant_route": READY}
    assert admin.post(end, json=payload).status_code == 202
    assert admin.post(end, json=payload).status_code == 202
    saved = wait_for(admin, room, {"TEAM_REQUIRED", "FAILED"})
    assert saved["conversation"]["state"] == "TEAM_REQUIRED", saved
    assert saved["conversation"]["questions"] == []
    assert len(saved["messages"]) == 4
    context = calls[-1][2]
    assert context["answered_fields"]["constraints"]["value"] == ["2 hours"]
    assert context["answered_fields"]["preferences"]["delegate"] is True
    assert context["answered_fields"]["verification"]["value"] == ["Sources", "Dates"]
    pack = admin.get(f"{API}/{room}/requirements").json()["requirements"]
    assert pack["version"] == 2 and pack["message_id"] == payload["request_id"]
    assert pack["status"] == "ready" and "coverage" not in pack
    assert captured == []
    handoff = {"requirement_version": 1, "architect_model_id": models["a-primary"], "request_id": str(uuid4())}
    assert admin.post(f"{API}/{room}/architect-handoff", json=handoff).status_code == 409
    handoff["requirement_version"] = 2
    assert client.post(f"{API}/{room}/architect-handoff", json=handoff).status_code == 403
    assert admin.post(f"{API}/{room}/architect-handoff", json=handoff).status_code == 202
    assert json.loads(captured[0][1].requirements) == {k: v for k, v in pack.items() if k != "input_documents"}
    assert captured[0][1].learning is None
    handoff.update(knowledge="research", request_id=str(uuid4()))
    assert admin.post(f"{API}/{room}/architect-handoff", json=handoff).status_code == 202
    assert captured[-1][1].learning.knowledge_mode == "akaa"
    assert captured[-1][1].learning.external_research is True
    assert captured[-1][1].learning.retain is False


def test_readiness_rejects_incomplete_and_contradictory_team_route(assistant):
    _, client, _, _, scripts, _ = assistant
    scripts["a-primary"] = {"assistant_route": {
        "route": "TEAM_REQUIRED", "reason": "coordinated_work",
        "requirements": {"objective": "Test a study plan", "conflicts": ["The deadline must be earlier and later than Friday"]},
    }}
    room = open_room(client)
    assert message(client, room).status_code == 202
    saved = wait_for(client, room, {"CLARIFYING", "FAILED"})
    assert saved["conversation"]["state"] == "CLARIFYING", saved
    spec = saved["conversation"]["requirements"]["specification"]
    assert set(spec["missing_information"]) == {"constraints", "deliverables"}
    assert spec["conflicts"]
    assert saved["conversation"]["rounds_remaining"] == 2
    assert message(client, room, "Here is some more information").status_code == 202
    saved = wait_for(client, room, {"CLARIFYING", "FAILED"})
    assert saved["conversation"]["questions"] == []


def test_friday_conflict_replaces_unrelated_question_even_on_incorrect_team_route(assistant):
    _, client, _, _, scripts, _ = assistant
    scripts["a-primary"] = {"assistant_route": {
        **QUESTION, "route": "TEAM_REQUIRED", "reason": "coordinated_work",
        "requirements": {"objective": "Draft a study plan", "deliverables": ["Schedule"],
                         "constraints": ["Friday sessions are required", "Never schedule on Friday"],
                         "conflicts": ["Study on Friday versus keep Friday free"], "language": "English"},
    }}
    room = open_room(client)
    assert message(client, room, "Schedule study on Friday. Keep Friday free.").status_code == 202
    saved = wait_for(client, room, {"CLARIFYING", "FAILED"})
    assert saved["conversation"]["state"] == "CLARIFYING"
    questions = saved["conversation"]["questions"]
    assert len(questions) == 1
    assert "Study on Friday versus keep Friday free" in questions[0]["prompt"]
    assert "time budget" not in questions[0]["prompt"]


def test_explicit_thai_day_conflict_remains_blocked_if_the_model_missed_it(assistant):
    _, client, _, _, scripts, _ = assistant
    scripts["a-primary"] = {"assistant_route": READY}
    room = open_room(client)
    assert message(client, room, "ทีมต้องจัดกิจกรรมในวันศุกร์ และต้องเว้นวันศุกร์ทั้งหมด").status_code == 202
    saved = wait_for(client, room, {"CLARIFYING", "TEAM_REQUIRED", "FAILED"})["conversation"]
    assert saved["state"] == "CLARIFYING"
    assert "วันศุกร์" in saved["questions"][0]["prompt"]
    assert saved["requirements"]["specification"]["conflicts"]


def test_clarification_route_never_makes_empty_gap_specification_ready(assistant):
    _, client, _, _, scripts, _ = assistant
    scripts["a-primary"] = {"assistant_route": {**READY, "route": "CLARIFICATION_REQUIRED", "reason": "missing_user_input",
                                               "questions": []}}
    room = open_room(client)
    assert message(client, room, "Use a weekly limit I have not specified.").status_code == 202
    saved = wait_for(client, room, {"CLARIFYING", "REQUIREMENTS_READY", "FAILED"})["conversation"]
    assert saved["state"] == "CLARIFYING"
    assert saved["requirements"]["status"] == "needs_input"
    assert saved["questions"][0]["field"] == "constraints"


def test_long_context_recovers_a_relevant_early_message():
    from types import SimpleNamespace
    from backend.services.conversation_context import history

    messages = [{"id": str(index), "role": "user", "text": f"routine message {index}", "status": "completed"}
                for index in range(310)]
    messages[0]["text"] = "The evergreenfield pin is 5018."
    selected, _ = history(SimpleNamespace(messages_json=messages), "What is the evergreenfield pin?")
    assert selected[0]["content"] == messages[0]["text"]
    assert len(selected) <= 18
    assert sum(len(row["content"]) for row in selected) <= 14_000


def test_private_attachment_coverage_and_tenant_scope(assistant):
    """T08 and T12: extraction limits are authoritative and private data stays local."""
    admin, client, _, calls, scripts, models = assistant
    room = open_room(client, assistant_model_id=models["c-external"])
    endpoint = f"{API}/{room}/uploads"
    upload = client.post(endpoint, params={"filename": "sample.txt"}, content=b"private sample " * 650,
                         headers={"Content-Type": "application/octet-stream"})
    assert upload.status_code == 201, upload.text
    identity = upload.json()["id"]
    assert admin.get(f"{endpoint}/{identity}").status_code == 404
    assert admin.get(f"{API}/{room}").status_code == 404
    foreign = open_room(admin)
    assert message(admin, foreign, upload_ids=[identity]).status_code == 404
    rejected = message(client, room, "Summarize", upload_ids=[identity])
    assert rejected.status_code == 202
    saved = wait_for(client, room, {"FAILED"})
    assert saved["messages"][-1]["failure_code"] == "ASSISTANT_LOCAL_REQUIRED"
    assert not calls
    assert client.put(f"{API}/{room}/assistant-model", json={"model_id": None}).status_code == 200
    assert message(client, room, "Summarize", retry_of_assistant_id=saved["messages"][-1]["id"],
                   upload_ids=[identity]).status_code == 202
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    assert saved["messages"][-1]["input_coverage"][0]["coverage"] == "partial"
    assert len(calls[-1][2]["attachments"][0]["text_excerpt"]) == 4000
    assert all(call[0] == "a-primary" for call in calls)
    assert client.get(f"{API}/{room}/assistant-events", params={"turn_id": str(uuid4())}).status_code == 404
    assert admin.get(f"{API}/{room}/assistant-events", params={"turn_id": saved["messages"][-1]["id"]}).status_code == 404
    assert client.get(f"{API}/{room}/assistant-events", params={"turn_id": saved["messages"][-1]["id"]}).text.startswith("event: assistant.finished")


def test_same_connection_failover_respects_policy(assistant):
    """T09: normal model unavailability permits a same-connection fallback only."""
    _, client, _, calls, scripts, models = assistant
    scripts["a-primary"] = {"assistant_route": ProviderModelNotFoundError("provider-body-must-stay-private")}
    room = open_room(client, assistant_model_id=models["a-primary"])
    assert message(client, room).status_code == 202
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    assert [call[:2] for call in calls] == [
        ("a-primary", "assistant_route"), ("b-recovery", "assistant_route"), ("b-recovery", "assistant_reply"),
    ]


def test_cancel_retry_and_durable_request_identity(assistant):
    """T11: a cancelled provider cannot write into the replacement turn."""
    _, client, _, calls, scripts, _ = assistant
    started = Event()
    release = Event()

    def blocked(_):
        started.set()
        release.wait(5)
        check_execution()
        return "Obsolete output"

    scripts["a-primary"] = {"assistant_reply": blocked}
    room = open_room(client)
    request_id = str(uuid4())
    posted = message(client, room, request_id=request_id)
    assert posted.status_code == 202
    assert started.wait(5)
    duplicate = message(client, room, request_id=request_id)
    assert duplicate.status_code == 202 and len(duplicate.json()["messages"]) == 2
    assert message(client, room, "different", request_id=request_id).status_code == 409
    active = posted.json()["conversation"]["active_turn"]
    stop = client.post(f"{API}/{room}/assistant-cancel", json={"turn_id": active["id"]}).json()
    assert stop["conversation"]["state"] == "CANCELLED"
    assert client.post(f"{API}/{room}/assistant-cancel", json={"turn_id": active["id"]}).json()["conversation"]["state"] == "CANCELLED"
    release.set()
    scripts.clear()
    assert message(client, room, retry_of_assistant_id=stop["messages"][-1]["id"]).status_code == 202
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant", "assistant"]
    assert "Obsolete output" not in str(saved)


def test_restart_resumes_queued_and_expires_unclaimed_answer(assistant, monkeypatch):
    """T10: saved work survives a lost worker and never replays an unknown in-flight call."""
    _, client, factory, calls, _, _ = assistant
    room = open_room(client)
    original = conversations.wake
    monkeypatch.setattr(conversations, "wake", lambda *args: None)
    assert message(client, room).status_code == 202
    assert get(client, room)["conversation"]["active_turn"]["phase"] == "queued"
    monkeypatch.setattr(conversations, "wake", original)
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    monkeypatch.setattr(conversations, "wake", lambda *args: None)
    assert message(client, room, "Another").status_code == 202
    with factory() as db:
        item = db.get(ChatSession, room)
        item.assistant_json = {**item.assistant_json, "active": {**item.assistant_json["active"], "phase": "running",
            "expires": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}}
        db.commit()
    monkeypatch.setattr(conversations, "wake", original)
    saved = get(client, room)
    assert saved["conversation"]["state"] == "FAILED"
    assert saved["messages"][-1]["failure_code"] == "ASSISTANT_DEADLINE"
    assert len(calls) == 2


def test_stream_uses_final_channel_and_saves_answer(assistant):
    _, client, _, _, scripts, _ = assistant
    emitted = Event()
    release = Event()
    prefix = "User-visible final text. " * 30

    def chunks(request):
        yield ProviderStreamChunk(delta_text="<thi")
        yield ProviderStreamChunk(delta_text="nk>private deliberation</think>" + prefix)
        sleep(.27)
        yield ProviderStreamChunk(delta_text="Next line. ")
        emitted.set()
        release.wait(5)
        yield ProviderStreamChunk(response=ProviderResponse(
            "<think>private deliberation</think>" + prefix + "Next line.", "fixture", request.model))

    scripts.update(stream=["a-primary"], chunks=chunks)
    room = open_room(client)
    assert message(client, room).status_code == 202
    assert emitted.wait(5)
    try:
        active = get(client, room)["conversation"]["active_turn"]
        assert active["preview"].startswith("User-visible final text.")
        assert "private deliberation" not in active["preview"]
    finally:
        release.set()
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    assert saved["messages"][-1]["text"].endswith("Next line.")
    assert "private deliberation" not in saved["messages"][-1]["text"]


def test_migration_round_trip_preserves_existing_conversation_and_upload(tmp_path):
    import sqlite3
    from alembic import command
    from alembic.config import Config
    from backend.core.config import PROJECT_ROOT
    from backend.db.session import create_database_engine
    from backend.models.chat import ChatUpload
    from backend.services.auth_service import AuthService

    path = tmp_path / "migration.sqlite"
    url = f"sqlite:///{path}"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    with create_database_engine(url).begin() as connection:
        from sqlalchemy.orm import Session
        with Session(bind=connection) as db:
            AuthService(db).bootstrap("rollback-admin", "stage-administrator-password-2026")
            # Bootstrap implementations may return no value. The staging table
            # initially contains a single user.
            from backend.models.auth import User
            owner = db.scalar(select(User))
            room = ChatSession(user_id=owner.id, messages_json=[{"text": "legacy transcript"}])
            db.add(room)
            db.flush()
            db.add(ChatUpload(session_id=room.id, name="legacy.txt", media_type="text/plain", size_bytes=16,
                              sha256="0" * 64, excerpt="legacy attachment", extraction_status="ready"))
            db.flush()
    command.downgrade(config, "0027_knowledge_history")
    with sqlite3.connect(path) as db:
        assert "assistant_json" not in {r[1] for r in db.execute("PRAGMA table_info(chat_sessions)")}
        assert "assistant_model_id" not in {r[1] for r in db.execute("PRAGMA table_info(users)")}
        assert db.execute("SELECT count(*) FROM chat_uploads").fetchone() == (1,)
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT assistant_json, messages_json FROM chat_sessions").fetchone() == (
            None, '[{"text": "legacy transcript"}]',
        )
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_repair_structured_route_without_repeating_the_user_message(assistant):
    _, client, _, calls, scripts, _ = assistant
    responses = iter([{**DIRECT, "requirements": {"objective": "unneeded spec"}}, DIRECT])
    scripts["a-primary"] = {"assistant_route": lambda _: next(responses)}
    room = open_room(client)
    assert message(client, room, "What is the capital of Thailand?").status_code == 202
    saved = wait_for(client, room, {"DIRECT_CHAT", "FAILED"})
    assert saved["conversation"]["state"] == "DIRECT_CHAT", saved
    assert len(saved["messages"]) == 2
    assert saved["conversation"]["requirements"] is None
    assert [call[1] for call in calls] == ["assistant_route", "assistant_route", "assistant_reply"]


def test_handoff_uses_existing_durable_architect_job(assistant, monkeypatch):
    from backend.models.runtime_policy import ArchitectJob
    from backend.services.errors import RunRequestError
    from backend.services.team_architect import TeamArchitect
    from tests.test_team_architect import seed

    admin, _, factory, _, scripts, models = assistant
    scripts["a-primary"] = {"assistant_route": READY}
    with factory() as db:
        allowed = seed(db).architect
    captured = []

    def architect_entry(self, request, cancelled, **options):
        captured.append((request, options["job_id"]))
        raise RunRequestError("STAGING_PROVIDER_UNAVAILABLE", "The staging provider fixture stopped generation")

    monkeypatch.setattr(TeamArchitect, "generate_multistage", architect_entry)
    room = open_room(admin, assistant_model_id=models["a-primary"])
    assert message(admin, room).status_code == 202
    assert wait_for(admin, room, {"TEAM_REQUIRED", "FAILED"})["conversation"]["state"] == "TEAM_REQUIRED"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ArchitectJob)) == 0
    payload = {"requirement_version": 1, "architect_model_id": allowed, "request_id": str(uuid4()), "knowledge": "reuse"}
    endpoint = f"{API}/{room}/architect-handoff"
    response = admin.post(endpoint, json=payload)
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    endpoint = f"/api/architect/jobs/{job_id}"
    until = monotonic() + 7
    while monotonic() < until:
        status = admin.get(endpoint).json()
        if status["state"] == "failed":
            break
        sleep(.03)
    else:
        raise AssertionError(status)
    request, observed_job_id = captured[0]
    package = json.loads(request.requirements)
    assert observed_job_id == job_id and package["conversation_id"] == room
    assert request.learning.knowledge_mode == "akaa" and request.learning.retain is False
    assert request.learning.external_research is False
    assert admin.post(f"{API}/{room}/architect-handoff", json=payload).json()["id"] == job_id
    assert len(captured) == 1
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tree)) == 0
        assert db.scalar(select(func.count()).select_from(Run)) == 0


@pytest.mark.parametrize('correct_on_retry', [True, False])
def test_primary_assistant_does_not_deliver_failed_deterministic_arithmetic(assistant, correct_on_retry):
    admin, _, _, calls, scripts, models = assistant
    scripts['a-primary'] = {'assistant_reply': lambda payload: '43' if correct_on_retry and payload.get('validation_feedback') else '42'}
    room = open_room(admin, assistant_model_id=models['a-primary'])
    assert message(admin, room, 'Calculate 17 + 26. Answer with only the number.').status_code == 202
    result = wait_for(admin, room, {'DIRECT_CHAT', 'FAILED'})
    reply = result['messages'][-1]
    assert any(purpose == 'assistant_reply' and payload.get('validation_feedback') for _, purpose, payload in calls)
    if correct_on_retry:
        assert reply['status'] == 'completed' and reply['text'] == '43'
    else:
        assert reply['status'] == 'failed' and reply['failure_code'] == 'ASSISTANT_VALIDATION_FAILED'
