"""Durable Primary Assistant turns in private Studio chat sessions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
from random import uniform
import re
from threading import BoundedSemaphore, Event, Lock
from time import sleep
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from backend.models.auth import User
from backend.models.chat import ChatSession, ChatUpload
from backend.models.run import Run
from backend.schemas.conversation import RequirementSpecification
from backend.services.chat_uploads import MAX_UPLOAD_BYTES, checked_path, upload_read
from backend.services.runtime_policy import resolve

CLARIFICATION_LIMIT = 3
TURN_LIMIT_SECONDS = 300
NEW = {"state": "NEW", "model_id": None}
_workers = ThreadPoolExecutor(max_workers=12, thread_name_prefix="primary-assistant")
_slots = BoundedSemaphore(32)
_lock = Lock()
_local = {}
_logger = logging.getLogger(__name__)
_THAI_WEEKDAY = r"วัน(?:จันทร์|อังคาร|พุธ|พฤหัสบดี|ศุกร์|เสาร์|อาทิตย์)"
_REQUIRED_THAI_DAY = re.compile(r"(?<!ไม่)ต้องจัด[^.!?\n]{0,60}?(" + _THAI_WEEKDAY + r")")
_EXCLUDED_THAI_DAY = re.compile(r"(?:ต้องเว้น|ห้ามจัด[^.!?\n]{0,60}?)\s*(" + _THAI_WEEKDAY + r")")
_HAS_THAI = re.compile(r"[\u0E00-\u0E7F]")


def now():
    return datetime.now(timezone.utc)


def require_primary(room):
    if room.assistant_json is None:
        raise HTTPException(404, "Primary Assistant conversation is not available")
    return room.assistant_json


def sync_run(database, item):
    if not item.active_run_id:
        return
    run = database.get(Run, item.active_run_id)
    if run is not None and run.status in {"pending", "running"}:
        # Stale-deadline guard: if a chat run's hard deadline expired by > 15s without
        # transitioning to terminal (e.g. hung provider call), cleanly time it out so
        # the chat room is never permanently stuck on HTTP 409.
        deadline_raw = (run.metadata_json or {}).get("_runtime_deadline_at")
        if isinstance(deadline_raw, str):
            try:
                deadline = datetime.fromisoformat(deadline_raw)
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=timezone.utc)
                now_utc = datetime.now(timezone.utc)
                if now_utc > deadline + timedelta(seconds=15):
                    from backend.services.run_service import RunService
                    try:
                        RunService(database).cancel_run(run.id)
                    except Exception:
                        pass
                    database.refresh(run)
                    if run.status in {"pending", "running", "cancellation_requested", "cancelled"}:
                        run.status = "failed"
                        run.final_status = "failed"
                        run.error_code = "RUN_TIMEOUT"
                        run.error_message = "Chat turn exceeded the run deadline and was closed cleanly so you can continue chatting."
                        run.finished_at = now_utc
                        database.commit()
            except ValueError:
                pass
    if run is None or run.status in {"completed", "failed", "cancelled"}:
        from backend.services.conversation_events import add, project_run

        if item.assistant_json is not None:
            run_id = item.active_run_id
            database.execute(update(ChatSession).where(ChatSession.id == item.id).values(version=ChatSession.version))
            database.refresh(item)
            if item.active_run_id != run_id:
                return
            project_run(database, item, run_id)
        status = run.status if run else "failed"
        result = run.output_json or {} if run else {}
        is_partial = run and status == "failed" and run.final_status == "partial" and result.get("partial_output")
        output = result.get("value") if status == "completed" else result.get("partial_output") if is_partial else ""
        text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False) if output is not None else ""
        item.messages_json = [{**message, "text": text, "status": status}
                              if message["role"] == "assistant" and message.get("run_id") == item.active_run_id else message
                              for message in item.messages_json]
        item.active_run_id = None
        if item.assistant_json is not None:
            item.assistant_json = {**item.assistant_json, "state": status.upper()}
            add(database, item.id, "final_answer.available" if status == "completed" else
                "partial_answer.available" if is_partial else "execution." + status,
                {"run_id": run_id, "state": status, "error_code": run.error_code if run else None})
        item.updated_at = datetime.now(timezone.utc)
        item.version += 1
        database.flush()


def public_state(room):
    data = room.assistant_json
    if data is None:
        if room.active_run_id:
            return {"state": "EXECUTING"}
        final = next((m["status"] for m in reversed(room.messages_json) if m["role"] == "assistant"), None)
        return {"state": final.upper() if final in ("completed", "failed", "cancelled") else "TEAM_BOUND"}
    active = data.get("active")
    return {
        "state": "EXECUTING" if room.active_run_id else data["state"], "model_id": data.get("model_id"),
        "active_turn": {key: active.get(key) for key in ("id", "phase", "model_id", "preview", "sequence")} if active else None,
        "questions": data.get("questions", []), "requirements": data.get("requirements"),
        "rounds_remaining": max(0, CLARIFICATION_LIMIT - data.get("rounds", 0)),
        "local_only": data.get("local_only", False),
        "bound_version_id": data.get("bound_version_id"),
    }


def _save(db, room, state, *, messages=None, touch=True, title=None):
    values = {"assistant_json": state, "version": room.version + 1}
    if messages is not None:
        values["messages_json"] = messages
    if touch:
        values["updated_at"] = now()
    if title is not None:
        values["title"] = title
    try:
        saved = db.execute(update(ChatSession).where(
            ChatSession.id == room.id, ChatSession.user_id == room.user_id, ChatSession.version == room.version,
        ).values(**values), execution_options={"synchronize_session": False})
        if saved.rowcount != 1:
            db.rollback()
            return False
        from backend.services.conversation_events import assistant_event

        assistant_event(db, room, state)
        db.commit()
    except OperationalError:
        db.rollback()
        return False
    db.refresh(room)
    return True


def set_model(db, room, identity):
    state = require_primary(room)
    if state.get("active"):
        raise HTTPException(409, "Stop the current reply before changing its model")
    if not _save(db, room, {**state, "model_id": identity}):
        raise HTTPException(409, "Conversation changed; reload and try again")


def _uploads(db, room, ids):
    if len(ids) != len(set(ids)):
        raise HTTPException(422, "An attachment may only be selected once")
    uploads = {u.id: u for u in db.scalars(select(ChatUpload).where(
        ChatUpload.session_id == room.id, ChatUpload.id.in_(ids),
    ))}
    if len(uploads) != len(ids):
        raise HTTPException(404, "Attachment is not available in this chat")
    ordered = [uploads[i] for i in ids]
    if sum(u.size_bytes for u in ordered) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Attachments together must not exceed 50 MB per message")
    if any(checked_path(u) is None for u in ordered):
        raise HTTPException(409, "Attachment body is missing or damaged; upload it again")
    return ordered


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _prior(room, identity, digest):
    previous = next((m for m in room.messages_json if m.get("request_id") == identity), None)
    if previous and previous.get("request_digest") != digest:
        raise HTTPException(409, "This request identity was already used for another message")
    return previous is not None


def send(db, room, identity, text, upload_ids, *, share=False, retry_of=None, api_scope=None):
    request = {"text": text.strip(), "upload_ids": upload_ids, "share": share, "retry_of": retry_of}
    if not request["text"]:
        raise HTTPException(422, "Message must not be empty")
    submit(db, room, identity, request, api_scope=api_scope)


def clarify(db, room, identity, version, submitted, *, thai=False, api_scope=None):
    state = require_primary(room)
    original = {"requirement_version": version, "answers": submitted, "language": "th" if thai else "en"}
    digest = _digest({**original, "api_scope": api_scope} if api_scope else original)
    if _prior(room, identity, digest):
        wake(db, room)
        return
    package = state.get("requirements") or {}
    if package.get("version") != version or state["state"] != "CLARIFYING":
        raise HTTPException(409, "The questions changed; reload and try again")
    questions = {q["field"]: q for q in state.get("questions", [])}
    answers = {}
    lines = []
    for answer in submitted:
        field = answer["field"]
        q = questions.get(field)
        value, choices, delegate = answer["value"], answer["choices"], answer["delegate"]
        if not q or field in answers or sum(bool(v) for v in (value, choices, delegate)) != 1:
            raise HTTPException(422, "Submit one answer for each current question")
        if delegate and not q["optional"]:
            raise HTTPException(422, "This question requires a user answer")
        if (len(choices) != len(set(choices)) or any(choice not in q["options"] for choice in choices)
                or (q["kind"] == "single_choice" and len(choices) > 1)):
            raise HTTPException(422, "Answer choices must match the question")
        answers[field] = {"value": value or choices or None, "delegate": delegate}
        rendered = value or ", ".join(choices) or ("ให้ AI ตัดสินใจ" if thai else "Let the assistant decide")
        lines.append(f"{q['prompt']}\n{rendered}")
    submit(db, room, identity, {"text": "\n\n".join(lines), "upload_ids": [], "share": False, "retry_of": None},
           digest=digest, answers=answers, api_scope=api_scope)


def submit(db, room, identity, request, *, digest=None, answers=None, api_scope=None):
    digest = digest or _digest({**request, "api_scope": api_scope} if api_scope else request)
    for attempt in range(16):
        state = require_primary(room)
        if _prior(room, identity, digest):
            wake(db, room)
            return
        expire(db, room)
        state = require_primary(room)
        if state.get("active"):
            raise HTTPException(409, "Wait for the current reply before sending another message")
        if len(request["text"].encode()) > 24576:
            raise HTTPException(422, "The message is too long for Primary Assistant. Use an attachment or divide it into shorter messages.")

        source = None
        if request["retry_of"]:
            target = next((m for m in room.messages_json if m.get("id") == request["retry_of"]
                           and m["role"] == "assistant" and m["status"] in ("failed", "cancelled")), None)
            source = next((m for m in room.messages_json if target and m.get("id") == target.get("in_reply_to")), None)
            tail = next((m for m in reversed(room.messages_json) if m["role"] == "user"), None)
            if (not source or source != tail or source["text"] != request["text"]
                    or source["upload_ids"] != request["upload_ids"] or source.get("share") != request["share"]
                    or room.messages_json[-1].get("id") != request["retry_of"]):
                raise HTTPException(409, "Retry must match the latest failed or cancelled reply")
        _uploads(db, room, request["upload_ids"])
        if api_scope:
            from backend.core.public_api import PublicAPIError
            from backend.services.conversation_access import admit

            try:
                admit(db, room.user_id, api_scope["token_id"])
            except OperationalError:
                db.rollback()
                refreshed = db.get(ChatSession, room.id, populate_existing=True)
                if refreshed is None:
                    raise HTTPException(404, "Chat is not available") from None
                room = refreshed
                if attempt < 15:
                    sleep(min(0.02 * (attempt + 1), 0.15) + uniform(0.0, 0.02))
                    continue
                raise
            except PublicAPIError as error:
                if error.status_code == 429 and error.code == "operation_limit":
                    latest = db.get(ChatSession, room.id, populate_existing=True)
                    if latest is not None and _prior(latest, identity, digest):
                        db.refresh(room)
                        wake(db, room)
                        return
                raise
        messages = list(room.messages_json)
        if source is None:
            source = {"id": identity, "role": "user", "text": request["text"], "status": "completed",
                      "upload_ids": request["upload_ids"], "share": request["share"], "run_id": None}
            messages.append(source)
        reply = {"id": str(uuid4()), "role": "assistant", "text": "", "status": "running", "run_id": None,
                 "request_id": identity, "request_digest": digest, "in_reply_to": source["id"]}
        messages.append(reply)
        configured = resolve(db)[0]
        turn_limit = configured.get("assistant_turn_seconds", TURN_LIMIT_SECONDS)
        model = state.get("model_id")
        active = {"id": reply["id"], "phase": "queued", "preview": "", "model_id": model, "sequence": 0,
                  "previous_state": state["state"],
                  "expires": (now() + timedelta(seconds=min(configured["run_seconds"], turn_limit))).isoformat()}
        if api_scope:
            active["api_scope"] = api_scope
        new_state = {**state, "state": "EXECUTING", "active": active,
                     "local_only": state.get("local_only", False) or bool(request["upload_ids"] and not request["share"]),
                     "answers": {**state.get("answers", {}), **(answers or {})}}
        title = request["text"].splitlines()[0][:100] if not room.messages_json else None
        try:
            saved = db.execute(update(ChatSession).where(
                ChatSession.id == room.id, ChatSession.user_id == room.user_id, ChatSession.version == room.version,
            ).values(
                assistant_json=new_state, messages_json=messages, version=room.version + 1,
                updated_at=now(), **({"title": title} if title is not None else {}),
            ), execution_options={"synchronize_session": False})
            if saved.rowcount != 1:
                db.rollback()
                latest = db.get(ChatSession, room.id, populate_existing=True)
                if latest is not None and _prior(latest, identity, digest):
                    db.refresh(room)
                    wake(db, room)
                    return
                raise HTTPException(409, "Conversation changed; reload and try again")
            from backend.services.conversation_events import assistant_event

            assistant_event(db, room, new_state)
            db.commit()
            db.refresh(room)
            wake(db, room)
            return
        except OperationalError:
            db.rollback()
            refreshed = db.get(ChatSession, room.id, populate_existing=True)
            if refreshed is None:
                raise HTTPException(404, "Chat is not available") from None
            room = refreshed
            if _prior(room, identity, digest):
                wake(db, room)
                return
            if attempt < 15:
                sleep(min(0.02 * (attempt + 1), 0.15) + uniform(0.0, 0.02))
                continue
            raise


def _finish(db, room, identity, *, state, text="", code=None, extra=None, scopes=None, metrics=None):
    data = room.assistant_json
    if not data or (data.get("active") or {}).get("id") != identity:
        return False
    result_status = state.lower() if state in ("FAILED", "CANCELLED") else "completed"
    messages = [{**message, "text": text, "status": result_status, "failure_code": code,
                 "assistant_route_state": state,
                 "input_coverage": scopes or [], "model_id": data["active"].get("model_id"),
                 **({"inference": metrics} if metrics else {})}
                if message["id"] == identity else message for message in room.messages_json]
    updated = {**data, **(extra or {}), "state": state, "active": None}
    return _save(db, room, updated, messages=messages)


def expire(db, room):
    data = room.assistant_json or {}
    active = data.get("active")
    if active and now() >= datetime.fromisoformat(active["expires"]):
        if _finish(db, room, active["id"], state="FAILED", code="ASSISTANT_DEADLINE"):
            _signal(room.id, active["id"])
        else:
            db.refresh(room)


def cancel(db, room, identity):
    active = require_primary(room).get("active")
    if not active or active["id"] != identity:
        # An earlier cancellation may have committed before the client saw it.
        return
    # A concurrent preview may have advanced the CAS version. Retry only the
    # original turn, never a new request that starts after it finished.
    for _ in range(8):
        if _finish(db, room, active["id"], state="CANCELLED"):
            _signal(room.id, active["id"])
            return
        db.refresh(room)
        if ((room.assistant_json or {}).get("active") or {}).get("id") != active["id"]:
            return
    raise HTTPException(409, "Conversation changed; try stopping the reply again")


def _signal(room_id, turn_id):
    with _lock:
        event = _local.get((room_id, turn_id))
        if event:
            event.set()


def wake(db, room):
    active = (room.assistant_json or {}).get("active")
    if not active or active["phase"] != "queued":
        return
    key = (room.id, active["id"])
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    with _lock:
        if key in _local or not _slots.acquire(blocking=False):
            return
        event = Event()
        _local[key] = event
        try:
            _workers.submit(_run, factory, room.id, room.user_id, active["id"], event)
        except RuntimeError:
            _local.pop(key, None)
            _slots.release()


def _turn_update(factory, room_id, owner, identity, action):
    for attempt in range(12):
        try:
            with factory() as db:
                room = db.get(ChatSession, room_id)
                if not room or room.user_id != owner or ((room.assistant_json or {}).get("active") or {}).get("id") != identity:
                    return False
                if action(db, room):
                    return True
        except OperationalError:
            pass
        if attempt < 11:
            sleep(min(0.05 * (attempt + 1), 0.25) + uniform(0.0, 0.02))
    return False


def _run(factory, room_id, user_id, identity, cancelled):
    from backend.services.primary_assistant import AssistantFailure, answer_turn

    def claim(db, room):
        state = room.assistant_json
        if state["active"]["phase"] != "queued":
            return False
        active = state["active"]
        if now() >= datetime.fromisoformat(active["expires"]):
            _finish(db, room, identity, state="FAILED", code="ASSISTANT_DEADLINE")
            return False
        return _save(db, room, {**state, "active": {**active, "phase": "running",
                                                   "sequence": active["sequence"] + 1}}, touch=False)

    def progress(preview, model_id):
        def record(db, room):
            state = room.assistant_json
            active = state["active"]
            if (preview, model_id) == (active["preview"], active["model_id"]):
                return True
            return _save(db, room, {**state, "active": {**active, "preview": preview,
                                                       "sequence": active["sequence"] + 1,
                                                       "model_id": model_id}}, touch=False)
        if not _turn_update(factory, room_id, user_id, identity, record):
            cancelled.set()

    try:
        if not _turn_update(factory, room_id, user_id, identity, claim):
            return
        with factory() as db:
            room = db.get(ChatSession, room_id)
            reply = next(m for m in room.messages_json if m["id"] == identity)
            source = next(m for m in room.messages_json if m["id"] == reply["in_reply_to"])
            if ((room.assistant_json or {}).get("active") or {}).get("id") != identity:
                return
            user = db.get(User, user_id)
            api_scope = room.assistant_json["active"].get("api_scope")
            if api_scope:
                from backend.services.conversation_access import granted

                def check_api_access():
                    with factory() as check_db:
                        if not granted(check_db, user_id, api_scope["token_id"], api_scope["permissions"]):
                            raise AssistantFailure("ASSISTANT_ACCESS_LOST")

                result, scopes, metrics = answer_turn(db, room, user, source, cancelled, progress,
                                                      access_check=check_api_access)
                check_api_access()
            else:
                result, scopes, metrics = answer_turn(db, room, user, source, cancelled, progress)
        saved = _turn_update(factory, room_id, user_id, identity, lambda db, item: _complete(
            db, item, identity, source, result, scopes, metrics,
        ))
        if not saved:
            _turn_update(factory, room_id, user_id, identity, lambda db, item: _finish(
                db, item, identity, state="FAILED", code="ASSISTANT_WRITE_CONFLICT",
            ))
    except AssistantFailure as error:
        retry_note = ""
        if getattr(error, "retry_after", None):
            secs = max(1, int(round(error.retry_after)))
            retry_note = f"Provider rate limit or cooldown active; retry after ~{secs}s."
        _turn_update(factory, room_id, user_id, identity, lambda db, item: _finish(
            db, item, identity, state="FAILED", text=retry_note, code=error.code,
        ))
    except Exception:
        # Provider and DB errors may echo private input or connection material.
        _logger.error("Unexpected Primary Assistant failure (%s)", identity)
        _turn_update(factory, room_id, user_id, identity, lambda db, item: _finish(
            db, item, identity, state="FAILED", code="ASSISTANT_INTERNAL",
        ))
    finally:
        with _lock:
            _local.pop((room_id, identity), None)
            _slots.release()


def _complete(db, room, identity, source, result, scopes, metrics):
    from backend.services.primary_assistant import DirectReply
    from backend.schemas.conversation import Question

    data = room.assistant_json
    if now() >= datetime.fromisoformat(data["active"]["expires"]):
        return _finish(db, room, identity, state="FAILED", code="ASSISTANT_DEADLINE")
    if isinstance(result, DirectReply):
        return _finish(db, room, identity, state="DIRECT_CHAT", text=result.content, scopes=scopes, metrics=metrics,
                       extra={"questions": []})
    spec = result.requirements
    new_requirements = result.new_requirements and data["active"].get("previous_state") in (
        "DIRECT_CHAT", "REQUIREMENTS_READY", "TEAM_REQUIRED", "TEAM_BOUND", "COMPLETED",
    )
    answered = {} if new_requirements else data.get("answers", {})
    asked = [] if new_requirements else data.get("asked", [])
    missing = set(spec.missing_information)
    missing.update(key for key in ("objective", "deliverables") if not getattr(spec, key))
    if spec.constraints is None:
        missing.add("constraints")
    # Deterministically clear slots the user has already answered or populated in spec.
    for satisfied in list(missing):
        if satisfied in answered and str(answered[satisfied]).strip():
            missing.discard(satisfied)
        elif satisfied == "constraints" and isinstance(spec.constraints, list) and len(spec.constraints) > 0:
            missing.discard(satisfied)
        elif satisfied == "objective" and spec.objective:
            missing.discard(satisfied)
        elif satisfied == "deliverables" and spec.deliverables:
            missing.discard(satisfied)
    from backend.services.architect_configuration import explicit_team_size
    from backend.services.errors import RunRequestError

    conflicts = list(spec.conflicts)
    constraints = list(spec.constraints) if spec.constraints is not None else None
    try:
        exact_size = explicit_team_size(source["text"])
    except RunRequestError:
        exact_size = None
        if not conflicts:
            conflicts.append(
                "ข้อกำหนดจำนวน Agent ขัดกันเอง"
                if _HAS_THAI.search(source["text"])
                else "Conflicting exact team-size constraints"
            )
    if exact_size is not None and constraints is not None:
        exact_note = f"Create exactly {exact_size} agents."
        already_captured = False
        for item in constraints:
            if not isinstance(item, str):
                continue
            if item == exact_note:
                already_captured = True
                break
            try:
                if explicit_team_size(item) == exact_size:
                    already_captured = True
                    break
            except RunRequestError:
                continue
        if not already_captured:
            constraints.append(exact_note)
    inferred_thai_conflict = False
    if not conflicts:
        excluded_days = set(_EXCLUDED_THAI_DAY.findall(source["text"]))
        repeated_days = [day for day in dict.fromkeys(_REQUIRED_THAI_DAY.findall(source["text"])) if day in excluded_days]
        if repeated_days:
            conflicts = [f"ต้องจัดกิจกรรมใน{day} กับต้องเว้น{day}" for day in repeated_days]
            inferred_thai_conflict = True
    if not conflicts and result.reason == "conflicting_constraints":
        if constraints and len(constraints) >= 2:
            conflicts = [item for item in constraints[:6] if isinstance(item, str) and item.strip()]
        else:
            conflicts = [
                f"เงื่อนไขในคำขอขัดแย้งกัน: {source['text'][:240]}"
                if _HAS_THAI.search(source["text"])
                else f"Conflicting constraints in request: {source['text'][:240]}"
            ]
    if result.route == "CLARIFICATION_REQUIRED" and not missing and not conflicts:
        missing.update(q.field for q in result.questions if not q.optional and q.field not in answered)
        if not missing:
            missing.add("constraints")
    # A document can contribute context while still being incomplete. Treat an
    # unreadable required input as outstanding when the classifier identifies it.
    questions = [q for q in result.questions if (q.field in missing or q.optional)
                 and q.field not in asked and q.field not in answered]
    rounds = 0 if new_requirements else data.get("rounds", 0)
    # Prevent infinite CLARIFYING deadlock once the clarification cap is reached and
    # core requirements (objective + deliverables) are present without hard conflicts.
    if not conflicts and rounds >= CLARIFICATION_LIMIT and spec.objective and spec.deliverables:
        missing.clear()
    ready = not missing and not conflicts
    thai = inferred_thai_conflict or bool(_HAS_THAI.search(source["text"])) or bool(spec.language and (
        spec.language.casefold() in {"th", "th-th"} or "thai" in spec.language.casefold() or "ไทย" in spec.language
    ))
    conflict_text = " \u2022 ".join(conflicts)
    prompts = {
        "objective": ("What is the main objective?", "เป้าหมายหลักคืออะไร"),
        "deliverables": ("What should the completed work contain?", "ผลลัพธ์ที่ต้องส่งมอบควรมีอะไรบ้าง"),
        "constraints": ("What constraints should we follow? Say 'none' if there are none.",
                        "มีข้อจำกัดอะไรที่ต้องปฏิบัติตามหรือไม่ หากไม่มีให้ตอบว่าไม่มี"),
    }
    if ready or rounds >= CLARIFICATION_LIMIT:
        questions = []
    elif conflicts:
        # A broad field such as constraints can cover an unrelated gap. Ask from
        # the actual conflict and key repeats by its text across consecutive turns.
        prefix = "ข้อกำหนดต่อไปนี้ขัดกัน ต้องการให้ยึดข้อใด? " if thai else "Which of these conflicting requirements should apply? "
        if new_requirements or conflict_text.casefold() != data.get("asked_conflict"):
            questions = [Question(field="constraints", prompt=prefix + conflict_text[:500 - len(prefix)])]
        else:
            questions = []
    elif not questions:
        # Supply deterministic required-field prompts when a model omitted them.
        questions = [Question(field=key, prompt=prompts[key][thai]) for key in sorted(missing)
                     if key in prompts and key not in asked and key not in answered]
    elif thai:
        # Enforce Thai clarification questions whenever the user's message is in Thai.
        localized: list[Question] = []
        for q in questions:
            if not _HAS_THAI.search(q.prompt) and q.field in prompts:
                localized.append(Question(field=q.field, prompt=prompts[q.field][True]))
            else:
                localized.append(q)
        questions = localized
    previous = data.get("requirements") or {}
    upload_ids = [entry["id"] for entry in scopes]
    if new_requirements:
        upload_ids = [identity for identity in source["upload_ids"] if identity in upload_ids]
    spec_dump = {
        **spec.model_dump(),
        "constraints": constraints,
        "language": spec.language or ("ไทย" if thai else None),
        "missing_information": sorted(missing),
        "conflicts": conflicts,
    }
    package = {
        "conversation_id": room.id, "message_id": source["id"], "version": previous.get("version", 0) + 1,
        "attachment_ids": upload_ids,
        "input_documents": [scope for scope in scopes if scope["id"] in upload_ids],
        "user_answers": answered,
        "specification": spec_dump, "status": "ready" if ready else "needs_input", "reason": result.reason,
    }
    state = ("TEAM_REQUIRED" if result.route == "TEAM_REQUIRED" else "REQUIREMENTS_READY") if ready else "CLARIFYING"
    text = "\n\n".join(q.prompt for q in questions)
    if not text:
        text = spec.objective or ""
    return _finish(db, room, identity, state=state, text=text, scopes=scopes, metrics=metrics, extra={
        "requirements": package,
        "requirement_history": [*data.get("requirement_history", []) , package], "questions": [q.model_dump() for q in questions],
        "asked": list(dict.fromkeys(asked + [q.field for q in questions])),
        "asked_conflict": conflict_text.casefold() if conflicts else None,
        "answers": answered,
        "rounds": rounds + bool(questions),
    })


def handoff_request(db, room, version, model_id, knowledge="off"):
    from backend.learning.contracts import LearningOptions
    from backend.schemas.architect import ArchitectRequest

    state = require_primary(room)
    package = state.get("requirements") or {}
    if state.get("active") or state["state"] not in ("TEAM_REQUIRED", "REQUIREMENTS_READY") or package.get("version") != version:
        raise HTTPException(409, "A current ready specification is required")
    if state.get("local_only"):
        raise HTTPException(409, "This specification contains private attachment context and cannot be sent to Architect")
    spec = RequirementSpecification.model_validate(package["specification"])
    # Architect receives setting-independent references and the validated
    # specification. Neither blob contents nor the conversation transcript are loaded.
    ids = package["attachment_ids"]
    scoped = set(db.scalars(select(ChatUpload.id).where(ChatUpload.session_id == room.id, ChatUpload.id.in_(ids))))
    if scoped != set(ids):
        raise HTTPException(409, "One or more requirement attachments are unavailable")
    # No filenames, excerpts, or history are passed to downstream jobs. The
    # authorized spec may still summarize facts and explicit user choices.
    from backend.services.architect_configuration import explicit_team_size

    brief = {key: value for key, value in package.items() if key != "input_documents"}
    spec_dict = spec.model_dump()
    source_text = next(
        (m.get("text", "") for m in room.messages_json if m.get("role") == "user" and m.get("id") == package.get("message_id")),
        "",
    )
    exact_size = explicit_team_size(source_text) if source_text else None
    request_kwargs: dict = {}
    if exact_size is not None and 3 <= exact_size <= 8:
        brief["original_team_size_requirement"] = f"Create exactly {exact_size} agents."
        constraints = list(spec_dict.get("constraints") or [])
        if brief["original_team_size_requirement"] not in constraints:
            constraints.append(brief["original_team_size_requirement"])
        spec_dict["constraints"] = constraints
        request_kwargs["max_agents"] = exact_size
    brief["specification"] = spec_dict
    learning = (LearningOptions(knowledge_mode="akaa", external_research=knowledge == "research", retain=False)
                if knowledge != "off" else None)
    return ArchitectRequest(requirements=json.dumps(brief, ensure_ascii=False),
                            architect_model_id=model_id, learning=learning, **request_kwargs)
