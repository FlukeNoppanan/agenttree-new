"""Public conversational API contracts against Studio and Core fixtures."""

import json
from time import monotonic, sleep
from uuid import uuid4

import pytest
from agenttree.providers.exceptions import ProviderRateLimitError
from sqlalchemy import func, select

from backend.api import public_v3
from backend.models.auth import ApiToken
from backend.models.run import Run
from backend.models.tree import Tree
from backend.services import team_lifecycle
from tests.test_primary_assistant import DIRECT, QUESTION, READY, assistant  # noqa: F401
from tests.test_public_api import clients  # noqa: F401
from tests.test_team_lifecycle import lifecycle  # noqa: F401

API = "/api/public/v3"
SCOPES = ["conversation:read", "conversation:write", "model:use", "event:read", "attachment:access",
          "team:create", "team:approve", "team:execute", "knowledge:research", "knowledge:retain"]


def issue(admin, scopes=SCOPES):
    token = admin.post("/api/auth/tokens", json={"name": "integration fixture", "conversation_scopes": scopes})
    assert token.status_code == 201, token.text
    token = token.json()
    return token["id"], {"Authorization": f"Bearer {token['token']}"}


def create(client, auth, model=None):
    payload = {"request_id": str(uuid4())}
    if model:
        payload["assistant_model_id"] = model
    first = client.post(API + "/conversations", json=payload, headers=auth)
    replay = client.post(API + "/conversations", json=payload, headers=auth)
    assert first.status_code == replay.status_code == 201, first.text
    assert first.json()["id"] == replay.json()["id"]
    return f'{API}/conversations/{first.json()["id"]}'


def post(client, path, auth, payload, expect=202):
    result = client.post(path, headers=auth, json=payload)
    assert result.status_code == expect, result.text
    return result.json()


def turn(client, room, auth, content, **kwargs):
    return post(client, room + "/messages", auth, {"request_id": str(uuid4()), "text": content, **kwargs})


def await_state(client, path, auth, states, tick=None):
    end = monotonic() + 15
    while monotonic() < end:
        if tick:
            tick()
        result = client.get(path, headers=auth)
        assert result.status_code == 200, result.text
        value = result.json()
        if value["state"] in states:
            return value
        sleep(.04)
    raise AssertionError(value)


def test_every_v3_operation_requires_bearer_scope_and_conversation_ownership(clients):
    from backend.models.auth import User
    from backend.services.auth_service import AuthService

    admin, client, factory = clients
    _, authorized = issue(admin)
    _, legacy = issue(admin, [])
    room = create(client, authorized)
    with factory() as db:
        member = User(username="other-fixture", username_key="other-fixture", password_hash="disabled-fixture-login",
                      must_change_password=False)
        db.add(member)
        db.flush()
        other = {"Authorization": "Bearer " + AuthService(db).create_token(member, "separate owner", SCOPES).token}
    marker = str(uuid4())
    operation = "/lifecycle/" + marker
    calls = [
        ("GET", "", {}), ("GET", "/messages", {}), ("GET", "/requirements", {}),
        ("GET", operation, {}), ("GET", "/team", {}), ("GET", "/runs/" + marker, {}),
        ("GET", "/final", {}), ("GET", "/events", {}), ("GET", "/stream", {}),
        ("GET", "/attachments/" + marker, {}),
        ("POST", "/messages", {"json": {"request_id": marker, "text": "fixture"}}),
        ("POST", "/attachments?filename=fixture.txt", {"content": b"fixture"}),
        ("PUT", "/assistant-model", {"json": {"model_id": None}}),
        ("POST", "/clarifications", {"json": {"request_id": marker, "requirement_version": 1,
                                              "answers": [{"field": "constraints", "value": "fixture"}]}}),
        ("POST", "/lifecycle", {"json": {"request_id": marker, "requirement_version": 1,
                                        "architect_model_id": marker}}),
        ("POST", operation + "/approve", {"json": {"proposal_id": marker}}),
        ("POST", operation + "/execute", {}), ("POST", operation + "/cancel", {}),
        ("POST", operation + "/retry", {"json": {"request_id": marker}}),
        ("POST", "/assistant-cancel", {"json": {"turn_id": marker}}),
        ("PUT", "/bound-team", {"json": {"tree_id": None, "conversation_version": 0}}),
        ("PUT", "/archive", {"json": {"archived": True}}), ("DELETE", "", {}),
    ]
    shared = [("GET", API + "/models", {}), ("GET", API + "/conversations", {}),
              ("POST", API + "/conversations", {"json": {"request_id": marker}})]
    assert len(calls) + len(shared) == 26
    for method, path, params in [*shared, *((method, room + path, params) for method, path, params in calls)]:
        assert client.request(method, path, **params).status_code == 401, path
        assert client.request(method, path, headers=legacy, **params).status_code == 403, path
    for method, path, params in calls:
        assert client.request(method, room + path, headers=other, **params).status_code == 404, path
    assert client.get(API + "/conversations", headers=other).json()["items"] == []
    assert client.get(room, headers=authorized).status_code == 200


def test_direct_context_idempotency_and_studio_interop(assistant):
    admin, client, factory, calls, scripts, models = assistant
    _, auth = issue(admin)
    assert any(row["id"] == models["a-primary"] for row in client.get(API + "/models", headers=auth).json()["models"])
    room = create(client, auth, models["a-primary"])
    assert client.put(room + "/assistant-model", headers=auth, json={"model_id": models["b-recovery"]}).json()["model_id"] == models["b-recovery"]
    payload = {"request_id": str(uuid4()), "text": "Remember Friday."}
    first = post(client, room + "/messages", auth, payload)
    assert first["active_turn"]["id"]
    post(client, room + "/messages", auth, payload)
    await_state(client, room, auth, {"DIRECT_CHAT"})
    turn(client, room, auth, "What day did I give you?")
    await_state(client, room, auth, {"DIRECT_CHAT"})
    assert any("Remember Friday." in json.dumps(call[2]) for call in calls if call[1] == "assistant_reply")
    items = client.get(room + "/messages", headers=auth).json()["items"]
    assert len(items) == 4 and all("request_digest" not in item and "inference" not in item for item in items)
    assert client.get(room + "/final", headers=auth).json()["delivery"] == "assistant"
    studio = admin.get("/api/workspace/chats/" + room.rsplit("/", 1)[-1]).json()
    assert studio["messages"][-1]["id"] == items[-1]["id"]
    assert client.put(room + "/archive", json={"archived": True}, headers=auth).status_code == 200
    assert client.get(API + "/conversations", headers=auth).json()["items"] == []
    assert client.get(API + "/conversations", params={"archived": True}, headers=auth).json()["items"][0]["id"] == studio["id"]
    assert client.delete(room, headers=auth).status_code == 204
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tree)) == 0


@pytest.mark.parametrize("mode", ["manual", "automatic"])
def test_clarify_bind_review_execute_and_replay(lifecycle, monkeypatch, mode):
    admin, client, factory, scripts, models, architect, generator, runtime = lifecycle
    monkeypatch.setattr(public_v3, "STREAM_POLLS", 1)
    _, auth = issue(admin)
    room = create(client, auth, models["a-primary"])
    scripts["a-primary"] = {"assistant_route": QUESTION}
    turn(client, room, auth, "Plan and independently verify the schedule.")
    asked = await_state(client, room, auth, {"CLARIFYING"})
    assert asked["questions"][0]["options"] == ["2 hours", "4 hours"]
    assert client.get(room + "/final", headers=auth).status_code == 409
    scripts["a-primary"] = {"assistant_route": READY}
    post(client, room + "/clarifications", auth, {
        "request_id": str(uuid4()), "requirement_version": 1, "answers": [{"field": "constraints", "choices": ["2 hours"]}],
    })
    await_state(client, room, auth, {"TEAM_REQUIRED"})
    scope = {"request_id": str(uuid4()), "requirement_version": 2, "mode": mode,
             "execute": mode == "automatic", "architect_model_id": architect.architect,
             "execution_mode": "deep", "max_agents": 3}
    post(client, room + "/lifecycle", auth, {**scope, "requirement_version": 1}, expect=409)
    job = post(client, room + "/lifecycle", auth, scope)
    assert post(client, room + "/lifecycle", auth, scope)["id"] == job["id"]
    path = room + "/lifecycle/" + job["id"]
    step = lambda: team_lifecycle.tick(factory)
    if mode == "manual":
        approval = await_state(client, path, auth, {"AWAITING_APPROVAL", "FAILED"}, step)
        assert approval["state"] == "AWAITING_APPROVAL"
        post(client, path + "/approve", auth, {"proposal_id": approval["preview"]["id"], "execute": False})
        await_state(client, path, auth, {"TEAM_READY"}, step)
        post(client, path + "/execute", auth, None)
    done = await_state(client, path, auth, {"COMPLETED", "FAILED", "BLOCKED"}, step)
    assert done["state"] == "COMPLETED", done
    assert any(request.metadata.get("strategy") == "final_review" for p in runtime for request in p.requests)
    assert client.get(room + "/team", headers=auth).json()["id"] == done["team_id"]
    assert client.get(room + "/runs/" + done["run_id"], headers=auth).json()["tree_version_id"] == done["team_version_id"]
    final = client.get(room + "/final", headers=auth).json()
    assert "Reviewed study schedule" in final["message"]["text"]

    first = client.get(room + "/events", headers=auth, params={"limit": 4}).json()
    oversized = str(public_v3.MAX_EVENT_CURSOR + 1)
    assert client.get(room + "/events", headers=auth, params={"after": oversized}).status_code == 422
    assert client.get(room + "/stream", headers={**auth, "Last-Event-ID": oversized}).status_code == 422
    later = client.get(room + "/events", headers=auth, params={"after": first["cursor"]}).json()
    assert first["cursor"] < later["items"][0]["id"]
    assert any(item["kind"] == "final_review.passed" for item in later["items"])
    assert any(item["kind"] == "final_answer.available" for item in later["items"])
    replay = client.get(room + "/stream", headers={**auth, "Last-Event-ID": str(first["cursor"])})
    assert replay.status_code == 200 and replay.headers["content-type"].startswith("text/event-stream")
    frames = [json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")]
    assert [item["id"] for item in frames] == [item["id"] for item in later["items"]]
    assert "payload_json" not in replay.text
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Run)) == 1


def test_revocation_before_lifecycle_dispatch(lifecycle):
    admin, client, factory, scripts, models, architect, generator, runtime = lifecycle
    token_id, auth = issue(admin)
    room = create(client, auth, models["a-primary"])
    turn(client, room, auth, "Plan the verified schedule.")
    await_state(client, room, auth, {"TEAM_REQUIRED"})
    job = post(client, room + "/lifecycle", auth, {"request_id": str(uuid4()), "requirement_version": 1,
                "mode": "automatic", "execute": True, "architect_model_id": architect.architect})
    assert admin.delete(f"/api/auth/tokens/{token_id}").status_code == 204
    team_lifecycle.tick(factory)
    assert client.get(room + "/events", headers=auth).status_code == 401
    _, other = issue(admin)
    state = client.get(room + "/lifecycle/" + job["id"], headers=other).json()
    assert state["error_code"] == "LIFECYCLE_ACCESS_REVOKED" and state["run_id"] is None
    assert not generator.requests and not runtime


def test_auth_scope_and_attachment_transfer(assistant):
    admin, client, factory, calls, scripts, models = assistant
    old_id, old = issue(admin, [])
    assert client.post(API + "/conversations", headers=old, json={"request_id": str(uuid4())}).status_code == 403
    assert admin.get(API + "/conversations").status_code == 401
    assert client.get("/api/v1/me", headers=old).status_code == 200
    _, auth = issue(admin)
    room = create(client, auth, models["a-primary"])
    upload = client.post(room + "/attachments", params={"filename": "sample.txt"}, content=b"private synthetic material",
                         headers={**auth, "Content-Type": "application/octet-stream"})
    assert upload.status_code == 201 and upload.json()["extraction_status"] == "ready", upload.text
    file_id = upload.json()["id"]
    assert client.get(room + "/attachments/" + file_id, headers=auth).content == b"private synthetic material"
    assert post(client, room + "/messages", auth, {"text": "read", "request_id": str(uuid4()), "upload_ids": [file_id],
                "share_attachments_with_cloud": True}, expect=403)["error"]["code"] == "insufficient_scope"
    turn(client, room, auth, "Summarize privately.", upload_ids=[file_id])
    await_state(client, room, auth, {"DIRECT_CHAT"})
    assert all(model != "c-external" for model, _, _ in calls)
    with factory() as db:
        from backend.models.auth import User
        from backend.services.auth_service import AuthService
        member = db.scalar(select(User).where(User.username == "assistant_reader"))
        other_token = AuthService(db).create_token(member, "external fixture", SCOPES).token
    other = {"Authorization": "Bearer " + other_token}
    for suffix in ("", "/messages", "/final", "/events", "/attachments/" + file_id):
        assert client.get(room + suffix, headers=other).status_code == 404
    assert client.delete(room, headers=other).status_code == 404


def test_provider_rate_limit_is_not_a_final_answer(assistant):
    admin, client, _, _, scripts, models = assistant
    _, auth = issue(admin)
    room = create(client, auth, models["a-primary"])
    scripts["a-primary"] = {"assistant_route": ProviderRateLimitError("sensitive provider debug fixture")}
    turn(client, room, auth, "Hello")
    await_state(client, room, auth, {"FAILED"})
    assert client.get(room + "/final", headers=auth).status_code == 409
    assert "sensitive provider debug fixture" not in client.get(room + "/messages", headers=auth).text


def test_knowledge_gate_is_blocked_and_research_milestones_are_safe(lifecycle, monkeypatch):
    from backend.models.runtime_policy import RuntimePolicy
    from backend.services import team_architect
    from backend.services.errors import RunRequestError

    admin, client, factory, _, models, architect, _, _ = lifecycle
    with factory() as db:
        db.add(RuntimePolicy(scope="studio:experience-memory", values={"research_enabled": True}))
        db.commit()

    invocations = []

    def blocked(self, payload, *args, **options):
        invocations.append(options["job_id"])
        assert payload.learning.knowledge_mode == "akaa"
        assert payload.learning.external_research and not payload.learning.retain
        options["progress"].detail(0, {"learning_event": "learning.research.started", "query": "private debug"})
        options["progress"].detail(0, {"learning_event": "learning.evidence.evaluated", "notes": "private debug"})
        options["progress"].checkpoint({
            "current_stage": "knowledge_sufficiency", "knowledge_sufficiency": "BLOCKED",
            "evidence": {"decision": "insufficient", "akaa": {"termination": "research_budget",
                         "research_budget": {"mode": "standard"}}},
        })
        raise RunRequestError("LEARNING_GATE_BLOCKED", "Missing verified evidence", status_code=409)

    monkeypatch.setattr(team_architect.TeamArchitect, "generate_multistage", blocked)
    _, auth = issue(admin)
    room = create(client, auth, models["a-primary"])
    turn(client, room, auth, "Plan a verified study schedule.")
    await_state(client, room, auth, {"TEAM_REQUIRED"})
    job = post(client, room + "/lifecycle", auth, {"request_id": str(uuid4()), "requirement_version": 1,
               "mode": "automatic", "execute": True, "architect_model_id": architect.architect, "knowledge": "research"})
    path = room + "/lifecycle/" + job["id"]
    done = await_state(client, path, auth, {"BLOCKED", "FAILED"}, lambda: team_lifecycle.tick(factory))
    assert done["state"] == "BLOCKED", done
    replay = client.get(room + "/events", headers=auth)
    assert {"research.started", "evidence.evaluated", "knowledge.blocked"} <= {
        item["kind"] for item in replay.json()["items"]
    }
    assert "private debug" not in replay.text
    assert client.get(room + "/final", headers=auth).status_code == 409
    retry_request = {"request_id": str(uuid4()), "continue_research": True}
    post(client, path + "/retry", auth, retry_request)
    await_state(client, path, auth, {"BLOCKED"}, lambda: team_lifecycle.tick(factory))
    assert post(client, path + "/retry", auth, retry_request)["state"] == "BLOCKED"
    post(client, path + "/retry", auth, {**retry_request, "continue_research": False}, expect=409)
    assert len(invocations) == 2 and invocations[0] == invocations[1]


def test_admission_cap_and_scoped_key_cannot_call_legacy(assistant):
    from backend.models.chat import ChatSession
    from backend.services import conversation_access, conversations

    admin, client, factory, _, _, models = assistant
    key, auth = issue(admin)
    assert client.get("/api/v1/me", headers=auth).status_code == 403
    room = create(client, auth, models["a-primary"])
    with factory() as db:
        owner = db.get(ApiToken, key).user_id
        db.add_all([
            ChatSession(user_id=owner, assistant_json={**conversations.NEW, "active": {"api_scope": {"token_id": key}}})
            for _ in range(conversation_access.MAX_ACTIVE_PER_KEY)
        ])
        db.commit()
    result = client.post(room + "/messages", json={"request_id": str(uuid4()), "text": "Hello"}, headers=auth)
    assert result.status_code == 429 and result.json()["error"]["code"] == "operation_limit"
    assert "Retry-After" in result.headers
    assert client.get(room + "/messages", headers=auth).json()["items"] == []


def test_final_review_events_wait_for_out_of_order_start(clients):
    from datetime import datetime, timezone

    from backend.models.auth import User
    from backend.models.chat import ChatSession
    from backend.models.run import TraceEvent
    from tests.test_public_api import make_tree

    admin, client, factory = clients
    _, auth = issue(admin)
    room = create(client, auth)
    tree_id, version_id = make_tree(factory, "Event fixture")
    with factory() as db:
        owner = db.scalar(select(User.id))
        run = Run(tree_id=tree_id, tree_version_id=version_id, submitted_by_user_id=owner, status="running",
                  input_json={}, started_at=datetime.now(timezone.utc))
        db.add(run)
        db.flush()
        db.get(ChatSession, room.rsplit("/", 1)[-1]).active_run_id = run.id
        run_id = run.id
        db.add(TraceEvent(run_id=run_id, sequence=1, event_type="orchestration.final_review_passed",
                          payload_json={"metadata": {"review_number": 1}}))
        db.commit()
    assert client.get(room + "/events", headers=auth).json()["items"] == []
    with factory() as db:
        db.add(TraceEvent(run_id=run_id, sequence=2, event_type="orchestration.final_review_started",
                          payload_json={"metadata": {"review_number": 1}}))
        db.commit()
    page = client.get(room + "/events", headers=auth).json()
    assert [row["kind"] for row in page["items"]] == ["final_review.started", "final_review.passed"]
    assert client.get(room + "/events", headers=auth, params={"after": page["cursor"]}).json()["items"] == []


@pytest.mark.parametrize("concurrency", [5, 10])
def test_v3_concurrent_distinct_conversations_5x_and_10x(assistant, concurrency):
    """Offline concurrency regression: 5/5 and 10/10 distinct v3 conversations complete cleanly."""
    from concurrent.futures import ThreadPoolExecutor
    import re
    from threading import Barrier
    from fastapi.testclient import TestClient
    from backend.main import app

    admin, _, _, _, scripts, models = assistant
    _, auth = issue(admin)

    def _route(_payload):
        sleep(0.02)
        return DIRECT

    def _reply(payload):
        sleep(0.03)
        match = re.search(r"Calculate\s+(\d+)\s*\+\s*(\d+)", payload["current_message"])
        assert match, payload["current_message"]
        return str(int(match.group(1)) + int(match.group(2)))

    scripts["a-primary"] = {"assistant_route": _route, "assistant_reply": _reply}
    barrier = Barrier(concurrency)

    def _worker(index: int) -> dict:
        expected = 200 + concurrency * 10 + index
        prompt = f"Calculate {expected - 3} + 3. Answer using only the decimal integer."
        worker_client = TestClient(app)
        try:
            barrier.wait(timeout=10)
            create_res = worker_client.post(
                API + "/conversations",
                json={"request_id": str(uuid4()), "assistant_model_id": models["a-primary"]},
                headers=auth,
            )
            assert create_res.status_code == 201, f"[{index}] create failed: {create_res.status_code} {create_res.text}"
            room_path = f"{API}/conversations/{create_res.json()['id']}"
            msg_payload = {"request_id": str(uuid4()), "text": prompt}
            first_res = worker_client.post(room_path + "/messages", json=msg_payload, headers=auth)
            assert first_res.status_code == 202, f"[{index}] send failed: {first_res.status_code} {first_res.text}"
            dup_res = worker_client.post(room_path + "/messages", json=msg_payload, headers=auth)
            assert dup_res.status_code == 202, f"[{index}] duplicate send failed: {dup_res.status_code} {dup_res.text}"
            done = await_state(worker_client, room_path, auth, {"DIRECT_CHAT", "FAILED"})
            assert done["state"] == "DIRECT_CHAT", f"[{index}] unexpected state: {done}"
            final_res = worker_client.get(room_path + "/final", headers=auth)
            assert final_res.status_code == 200, final_res.text
            msgs = worker_client.get(room_path + "/messages", headers=auth).json()["items"]
            return {
                "index": index,
                "expected": str(expected),
                "answer": final_res.json()["message"]["text"].strip(),
                "users": sum(1 for m in msgs if m["role"] == "user"),
                "assistants": sum(1 for m in msgs if m["role"] == "assistant"),
            }
        finally:
            worker_client.close()

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(_worker, range(concurrency)))

    assert len(results) == concurrency
    for row in results:
        assert row["answer"] == row["expected"], row
        assert row["users"] == 1 and row["assistants"] == 1, row


def test_v3_concurrent_same_conversation_idempotency_and_conflict_isolation(assistant):
    """Offline concurrency regression: 10x burst on the SAME conversation (same request_id vs distinct request_ids)."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from fastapi.testclient import TestClient
    from backend.main import app

    admin, client, _, _, scripts, models = assistant
    _, auth = issue(admin)

    def _slow_route(_payload):
        sleep(0.05)
        return DIRECT

    def _slow_reply(payload):
        sleep(0.05)
        return f"Echo: {payload['current_message']}"

    scripts["a-primary"] = {"assistant_route": _slow_route, "assistant_reply": _slow_reply}

    # Case A: 10 concurrent identical retries (same request_id) on the same conversation -> all 202, 1 turn total
    room_a = create(client, auth, models["a-primary"])
    shared_request_id = str(uuid4())
    barrier_a = Barrier(10)

    def _send_idempotent(_index: int):
        worker_client = TestClient(app)
        try:
            barrier_a.wait(timeout=10)
            res = worker_client.post(
                room_a + "/messages",
                json={"request_id": shared_request_id, "text": "Idempotent concurrent message"},
                headers=auth,
            )
            return res.status_code, (res.json().get("active_turn") or {}).get("id")
        finally:
            worker_client.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes_a = list(pool.map(_send_idempotent, range(10)))

    assert all(code == 202 for code, _ in outcomes_a), outcomes_a
    turn_ids = {tid for _, tid in outcomes_a if tid}
    assert len(turn_ids) == 1, outcomes_a
    done_a = await_state(client, room_a, auth, {"DIRECT_CHAT", "FAILED"})
    assert done_a["state"] == "DIRECT_CHAT", done_a
    msgs_a = client.get(room_a + "/messages", headers=auth).json()["items"]
    assert len(msgs_a) == 2
    assert [m["role"] for m in msgs_a] == ["user", "assistant"]

    # Case B: 10 concurrent DISTINCT messages on the same conversation -> exactly 1 accepted (202), 9 conflict (409)
    room_b = create(client, auth, models["a-primary"])
    barrier_b = Barrier(10)

    def _send_distinct(index: int):
        worker_client = TestClient(app)
        try:
            barrier_b.wait(timeout=10)
            res = worker_client.post(
                room_b + "/messages",
                json={"request_id": str(uuid4()), "text": f"Competing message {index}"},
                headers=auth,
            )
            return res.status_code
        finally:
            worker_client.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes_b = list(pool.map(_send_distinct, range(10)))

    assert codes_b.count(202) == 1, codes_b
    assert codes_b.count(409) == 9, codes_b
    done_b = await_state(client, room_b, auth, {"DIRECT_CHAT", "FAILED"})
    assert done_b["state"] == "DIRECT_CHAT", done_b
    msgs_b = client.get(room_b + "/messages", headers=auth).json()["items"]
    assert len(msgs_b) == 2
    assert [m["role"] for m in msgs_b] == ["user", "assistant"]


def test_sqlite_production_engine_enables_wal_and_busy_timeout(tmp_path):
    from sqlalchemy import text
    from backend.db.session import create_database_engine

    engine = create_database_engine(f"sqlite:///{tmp_path / 'prod_concurrency.db'}")
    try:
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower() == "wal"
            assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 30000
    finally:
        engine.dispose()
