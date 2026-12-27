"""Bearer transport for the same chat application services used by Studio."""

import asyncio
import re
from datetime import datetime
from typing import Any
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker
from starlette.background import BackgroundTask

from backend.api import chats
from backend.core.public_api import PublicAPIError, acquire_sse, release_sse
from backend.db.session import get_db
from backend.models.auth import ApiToken
from backend.models.chat import ChatSession
from backend.models.run import Run
from backend.models.tree import Tree
from backend.schemas.conversation import (
    CancelAssistantTurn, ClarificationSubmission, Contract, LifecycleApproval, LifecycleAuthorization,
    ModelSelection, Question, RequirementSpecification, SwitchBoundTeam,
)
from backend.schemas.public_api import PublicError
from backend.services import conversation_access, conversation_events, conversations, primary_assistant, team_lifecycle
from backend.services.architect_catalog import available_catalog
from backend.services.auth_service import AuthService


bearer = HTTPBearer(auto_error=False, description="Explicitly scoped AgentTree personal API key.")
router = APIRouter(
    prefix="/api/public/v3",
    tags=["Public Conversational API v3"],
    dependencies=[Depends(bearer)],
    responses={code: {"model": PublicError} for code in (401, 403, 404, 409, 413, 415, 422, 429, 500)},
)
READ = "conversation:read"
WRITE = "conversation:write"
MODEL = "model:use"
ATTACH = "attachment:access"
EVENT = "event:read"
MAX_EVENT_CURSOR = 2**31 - 1
STREAM_POLLS = 25
NOT_FOUND = (404, "resource_not_found", "The requested conversation resource is unavailable.")


class CreateConversation(Contract):
    request_id: UUID
    assistant_model_id: UUID | None = None


class PublicMessage(chats.MessageCreate):
    allow_external_models: bool = False


class PublicClarification(ClarificationSubmission):
    allow_external_models: bool = False


class ArchiveConversation(Contract):
    archived: bool


class LifecycleRetry(Contract):
    request_id: UUID
    continue_research: bool = False


class Attachment(BaseModel):
    id: UUID
    name: str
    media_type: str
    size_bytes: int
    sha256: str | None = None
    extraction_status: str | None = None
    excerpt_truncated: bool | None = None
    excerpt_characters: int | None = None
    coverage: str | None = None
    provided_characters: int | None = None


class Message(BaseModel):
    id: str
    role: str
    status: str
    text: str
    run_id: UUID | None = None
    in_reply_to: str | None = None
    failure_code: str | None = None
    uploads: list[Attachment] = Field(default_factory=list)
    input_coverage: list[Attachment] = Field(default_factory=list)


class MessagePage(BaseModel):
    items: list[Message]
    next_offset: int | None


class AssistantOperation(BaseModel):
    id: UUID
    phase: str
    sequence: int
    model_id: UUID | None = None
    preview: str = ""


class Requirement(BaseModel):
    version: int
    status: str
    specification: RequirementSpecification
    attachment_ids: list[UUID] = Field(default_factory=list)


class Conversation(BaseModel):
    id: UUID
    title: str
    state: str
    version: int
    archived: bool
    tree_id: UUID | None
    model_id: UUID | None = None
    active_turn: AssistantOperation | None
    active_run_id: UUID | None
    lifecycle_id: UUID | None
    requirements: Requirement | None = None
    questions: list[Question] = Field(default_factory=list)
    pending_uploads: list[Attachment] = Field(default_factory=list)


class ConversationItem(BaseModel):
    id: UUID
    tree_id: UUID | None
    title: str
    updated_at: datetime
    has_active_run: bool
    available: bool


class ConversationPage(BaseModel):
    items: list[ConversationItem]
    next_offset: int | None


class Model(BaseModel):
    id: UUID
    label: str
    local: bool
    streaming: bool | None = None
    architect_eligible: bool = False


class ModelPage(BaseModel):
    models: list[Model]
    default_model_id: UUID | None


class BlueprintAgent(BaseModel):
    id: str | None = None
    name: str
    role: str
    model: str | None = None
    tools: list[dict[str, Any]] = Field(default_factory=list)


class Blueprint(BaseModel):
    id: UUID | None = None
    name: str | None = None
    agents: list[BlueprintAgent]
    proposed_tools: list[dict[str, Any]] = Field(default_factory=list)
    missing_capabilities: list[dict[str, Any]] = Field(default_factory=list)
    provisioning_summary: dict[str, Any] | None = None


class Lifecycle(BaseModel):
    id: UUID
    requirement_version: int
    state: str
    phase: str
    team_id: UUID | None
    team_version_id: UUID | None
    team_version_number: int | None = None
    team_validated: bool = False
    run_id: UUID | None
    knowledge_status: str | None
    preview: Blueprint | None
    error_code: str | None
    can_retry: bool
    can_continue_research: bool
    cancel_requested: bool


class BoundTeam(BaseModel):
    id: UUID
    name: str
    status: str
    version_id: UUID | None


class RunState(BaseModel):
    id: UUID
    status: str
    final_status: str | None
    tree_id: UUID
    tree_version_id: UUID
    error_code: str | None


class FinalAnswer(BaseModel):
    message: Message
    delivery: str
    limitations: str | None = None


class EventData(BaseModel):
    operation_id: UUID | None = None
    lifecycle_id: UUID | None = None
    team_id: UUID | None = None
    run_id: UUID | None = None
    phase: str | None = None
    state: str | None = None
    requirement_version: int | None = None
    error_code: str | None = None
    preview: str | None = None


class PublicEvent(BaseModel):
    version: int = 1
    id: int
    kind: str
    created_at: datetime
    data: EventData


class EventPage(BaseModel):
    items: list[PublicEvent]
    cursor: int


def access(request, db, *permissions):
    user = chats.current_user(request, db)
    identity = getattr(request.state, "api_token_id", None)
    if not conversation_access.granted(db, user.id, identity, permissions):
        raise PublicAPIError(403, "insufficient_scope", "The API key lacks a required conversational permission.")
    return user, db.get(ApiToken, identity)


def room_for(db, user, conversation_id, *, write=False):
    room = chats.owned(db, user, str(conversation_id), require_tree_access=False, lock=write)
    if room.assistant_json is None:
        raise PublicAPIError(*NOT_FOUND)
    return room


def requirement_view(value, token):
    if not value:
        return None
    return Requirement(**{**value, "attachment_ids": value.get("attachment_ids", [])
                          if ATTACH in token.conversation_scopes else []})


def conversation_view(room, db, token, snapshot=None):
    snapshot = snapshot if snapshot is not None else chats.read(room, db)
    state = snapshot["conversation"]
    return Conversation(
        id=room.id, title=room.title, tree_id=room.tree_id, version=room.version,
        archived=room.archived_at is not None, state=state["state"], model_id=state.get("model_id"),
        active_turn=state.get("active_turn"), active_run_id=room.active_run_id,
        lifecycle_id=(snapshot.get("lifecycle") or {}).get("id"),
        requirements=requirement_view(state.get("requirements"), token), questions=state.get("questions", []),
        pending_uploads=snapshot["pending_uploads"] if ATTACH in token.conversation_scopes else [],
    )


def message_view(value, token):
    data = value if ATTACH in token.conversation_scopes else {**value, "uploads": [], "input_coverage": []}
    return Message.model_validate(data)


def detail_snapshot(db, request, room):
    return chats.detail(room.id, request, db)


def turn_scope(request, db, user, token, room, *, external=False, files_out=False, files=False):
    scopes = {READ, WRITE, MODEL}
    has_history_files = any(row.get("upload_ids") for row in room.messages_json)
    if files or files_out or has_history_files:
        scopes.add(ATTACH)
    if external and (files or has_history_files) and not files_out:
        raise PublicAPIError(422, "attachment_transfer_required", "Allow attachment transfer explicitly or use a local Model.")
    if external or files_out:
        scopes.add("external:model")
    if files_out:
        scopes.add("external:attachment")
    if not conversation_access.granted(db, user.id, token.id, scopes):
        raise PublicAPIError(403, "insufficient_scope", "The API key cannot execute the requested assistant turn.")
    request.state.public_turn_scope = {"token_id": token.id, "permissions": sorted(scopes),
                                       "external_models": external or files_out}


def lifecycle_for(db, user, conversation_id, lifecycle_id, *, token=None):
    room = room_for(db, user, conversation_id)
    _, record = chats._owned_lifecycle(db, user, room.id, lifecycle_id)
    if token is not None and record.api_token_id != token.id:
        raise PublicAPIError(403, "lifecycle_key_mismatch", "Use the key that authorized this lifecycle.")
    return room, record


def linked_run(db, room, identity):
    run = db.get(Run, str(identity))
    if not run or run.submitted_by_user_id != room.user_id or not any(
        row.get("run_id") == run.id for row in room.messages_json
    ):
        raise PublicAPIError(*NOT_FOUND)
    return run


@router.get("/models", response_model=ModelPage)
def models(request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, MODEL)
    catalog = {row["id"]: row for row in primary_assistant.model_catalog(db)}
    if "team:create" in token.conversation_scopes:
        for row in available_catalog(db, user).models:
            if row.architect_eligible:
                catalog.setdefault(row.id, {"id": row.id, "label": row.label, "local": bool(row.local_endpoint)})
                catalog[row.id]["architect_eligible"] = True
                if row.streaming != "unknown":
                    catalog[row.id]["streaming"] = row.streaming == "supported"
    return {"models": list(catalog.values()), "default_model_id": user.assistant_model_id}


@router.post("/conversations", response_model=Conversation, status_code=201)
def create(payload: CreateConversation, request: Request, db: Session = Depends(get_db)):
    selected = "assistant_model_id" in payload.model_fields_set
    user, token = access(request, db, READ, WRITE, MODEL) if selected else access(request, db, READ, WRITE)
    model = str(payload.assistant_model_id) if payload.assistant_model_id else None
    if selected:
        chats.validate_assistant_model(db, model)
    room = chats.create_primary_room(
        db, user, model if selected else user.assistant_model_id, request_id=str(payload.request_id),
        fingerprint=model if model else "automatic" if selected else "default",
    )
    return conversation_view(room, db, token)


@router.get("/conversations", response_model=ConversationPage)
def list_conversations(request: Request, archived: bool = False, offset: int = Query(0, ge=0, le=100000),
                       query: str = Query("", max_length=120), db: Session = Depends(get_db)):
    user, _ = access(request, db, READ)
    return chats.list_sessions(db, user, offset, query, archived, primary_only=True)


@router.get("/conversations/{conversation_id}", response_model=Conversation)
def conversation(conversation_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ)
    room = room_for(db, user, conversation_id)
    return conversation_view(room, db, token, detail_snapshot(db, request, room))


@router.get("/conversations/{conversation_id}/messages", response_model=MessagePage)
def messages(conversation_id: UUID, request: Request, offset: int = Query(0, ge=0),
             limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db)):
    user, token = access(request, db, READ)
    room = room_for(db, user, conversation_id)
    rows = detail_snapshot(db, request, room)["messages"]
    return MessagePage(items=[message_view(row, token) for row in rows[offset:offset + limit]],
                       next_offset=offset + limit if len(rows) > offset + limit else None)


@router.post("/conversations/{conversation_id}/messages", response_model=Conversation, status_code=202)
def send(conversation_id: UUID, payload: PublicMessage, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, WRITE, MODEL)
    room = room_for(db, user, conversation_id, write=True)
    turn_scope(request, db, user, token, room, external=payload.allow_external_models,
               files_out=payload.share_attachments_with_cloud, files=bool(payload.upload_ids))
    snapshot = chats.send(room.id, payload, request, db)
    return conversation_view(room, db, token, snapshot)


@router.post("/conversations/{conversation_id}/attachments", response_model=Attachment, status_code=201,
             openapi_extra={"requestBody": {"required": True, "content": {"application/octet-stream": {
                 "schema": {"type": "string", "format": "binary"},
             }}}})
async def upload(conversation_id: UUID, request: Request, filename: str = Query(min_length=1, max_length=180),
                 x_content_sha256: str | None = Header(None, pattern=r"^[a-fA-F0-9]{64}$"), db: Session = Depends(get_db)):
    user, _ = access(request, db, WRITE, ATTACH)
    room = room_for(db, user, conversation_id)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise PublicAPIError(415, "unsupported_media_type", "Use application/octet-stream for the upload body.")
    request.state.public_attachment_digest = x_content_sha256.lower() if x_content_sha256 else None
    return await chats.upload(room.id, request, filename, db)


@router.get("/conversations/{conversation_id}/attachments/{attachment_id}", response_class=Response,
            responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
def download(conversation_id: UUID, attachment_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, READ, ATTACH)
    room = room_for(db, user, conversation_id)
    return chats.download_upload(room.id, attachment_id, request, db)


@router.put("/conversations/{conversation_id}/assistant-model", response_model=Conversation)
def select_model(conversation_id: UUID, payload: ModelSelection, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, WRITE, MODEL)
    room = room_for(db, user, conversation_id, write=True)
    return conversation_view(room, db, token, chats.conversation_model(room.id, payload, request, db))


@router.get("/conversations/{conversation_id}/requirements", response_model=Requirement | None)
def requirements(conversation_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ)
    room = room_for(db, user, conversation_id)
    return requirement_view(conversations.require_primary(room).get("requirements"), token)


@router.post("/conversations/{conversation_id}/clarifications", response_model=Conversation, status_code=202)
def clarify(conversation_id: UUID, payload: PublicClarification, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, WRITE, MODEL)
    room = room_for(db, user, conversation_id, write=True)
    turn_scope(request, db, user, token, room, external=payload.allow_external_models)
    return conversation_view(room, db, token, chats.clarifications(room.id, payload, request, db))


@router.post("/conversations/{conversation_id}/lifecycle", response_model=Lifecycle, status_code=202)
def authorize(conversation_id: UUID, payload: LifecycleAuthorization, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, *sorted(conversation_access.lifecycle_scopes(payload)))
    room = room_for(db, user, conversation_id)
    record = team_lifecycle.authorize(db, room, payload, api_token_id=token.id)
    return team_lifecycle.snapshot(db, record)


@router.get("/conversations/{conversation_id}/lifecycle/{lifecycle_id}", response_model=Lifecycle)
def lifecycle_status(conversation_id: UUID, lifecycle_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, READ)
    _, record = lifecycle_for(db, user, conversation_id, lifecycle_id)
    return team_lifecycle.snapshot(db, record)


@router.post("/conversations/{conversation_id}/lifecycle/{lifecycle_id}/approve", response_model=Lifecycle, status_code=202)
def approve(conversation_id: UUID, lifecycle_id: UUID, payload: LifecycleApproval, request: Request, db: Session = Depends(get_db)):
    scopes = ["team:approve"] + (["team:execute"] if payload.execute else [])
    user, token = access(request, db, READ, WRITE, *scopes)
    _, record = lifecycle_for(db, user, conversation_id, lifecycle_id, token=token)
    return team_lifecycle.snapshot(
        db,
        team_lifecycle.approve(
            db,
            record,
            str(payload.proposal_id),
            payload.execute,
            approved_tool_creations=payload.approved_tool_creations,
            approved_tool_bindings=payload.approved_tool_bindings,
        ),
    )


@router.post("/conversations/{conversation_id}/lifecycle/{lifecycle_id}/execute", response_model=Lifecycle, status_code=202)
def execute(conversation_id: UUID, lifecycle_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, WRITE, "team:execute")
    _, record = lifecycle_for(db, user, conversation_id, lifecycle_id, token=token)
    return team_lifecycle.snapshot(db, team_lifecycle.start_execution(db, record))


@router.post("/conversations/{conversation_id}/lifecycle/{lifecycle_id}/cancel", response_model=Lifecycle, status_code=202)
def cancel_lifecycle(conversation_id: UUID, lifecycle_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, READ, WRITE)
    _, record = lifecycle_for(db, user, conversation_id, lifecycle_id)
    return team_lifecycle.snapshot(db, team_lifecycle.cancel(db, record))


@router.post("/conversations/{conversation_id}/lifecycle/{lifecycle_id}/retry", response_model=Lifecycle, status_code=202)
def retry(conversation_id: UUID, lifecycle_id: UUID, payload: LifecycleRetry, request: Request, db: Session = Depends(get_db)):
    scopes = (READ, WRITE, "knowledge:research") if payload.continue_research else (READ, WRITE)
    user, token = access(request, db, *scopes)
    _, record = lifecycle_for(db, user, conversation_id, lifecycle_id, token=token)
    updated = team_lifecycle.retry(db, record, continue_research=payload.continue_research, request_id=str(payload.request_id))
    return team_lifecycle.snapshot(db, updated)


@router.post("/conversations/{conversation_id}/assistant-cancel", response_model=Conversation)
def cancel_assistant(conversation_id: UUID, payload: CancelAssistantTurn, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, WRITE)
    room = room_for(db, user, conversation_id, write=True)
    return conversation_view(room, db, token, chats.assistant_cancel(room.id, payload, request, db))


@router.put("/conversations/{conversation_id}/bound-team", response_model=Conversation)
def switch(conversation_id: UUID, payload: SwitchBoundTeam, request: Request, db: Session = Depends(get_db)):
    user, token = access(request, db, READ, WRITE, "team:execute")
    room = room_for(db, user, conversation_id)
    return conversation_view(room, db, token, chats.switch_bound_team(room.id, payload, request, db))


@router.get("/conversations/{conversation_id}/team", response_model=BoundTeam)
def team(conversation_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, READ)
    room = room_for(db, user, conversation_id)
    item = db.get(Tree, room.tree_id) if room.tree_id else None
    if item is None or not AuthService(db).can_use_tree(user, item.id):
        raise PublicAPIError(*NOT_FOUND)
    return BoundTeam(id=item.id, name=item.name, status=item.status,
                     version_id=(room.assistant_json or {}).get("bound_version_id"))


@router.get("/conversations/{conversation_id}/runs/{run_id}", response_model=RunState)
def run(conversation_id: UUID, run_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, READ)
    room = room_for(db, user, conversation_id)
    return RunState.model_validate(linked_run(db, room, run_id), from_attributes=True)


@router.get("/conversations/{conversation_id}/final", response_model=FinalAnswer)
def final(conversation_id: UUID, request: Request, run_id: UUID | None = None, db: Session = Depends(get_db)):
    user, token = access(request, db, READ)
    room = room_for(db, user, conversation_id)
    if run_id:
        linked_run(db, room, run_id)
    rows = detail_snapshot(db, request, room)["messages"]
    item = next((row for row in reversed(rows) if row["role"] == "assistant"
                 and (run_id is None or row.get("run_id") == str(run_id))), None)
    if not item or not item.get("text") or (item["status"] != "completed" and not item.get("partial_delivery")):
        raise PublicAPIError(409, "final_answer_unavailable", "The requested answer is not available.")
    partial = item.get("partial_delivery")
    if not item.get("run_id") and item.get("assistant_route_state", room.assistant_json.get("state")) != "DIRECT_CHAT":
        raise PublicAPIError(409, "final_answer_unavailable", "The requested answer is not available.")
    return FinalAnswer(message=message_view(item, token), delivery="partial" if partial else
                       "team_result" if item.get("run_id") else "assistant",
                       limitations=partial.get("limitations") if partial else None)


def event_page(db, room, after, limit):
    if after:
        event = db.get(conversation_events.ConversationEvent, after)
        if event is None or event.session_id != room.id:
            raise PublicAPIError(409, "invalid_cursor", "Use a cursor from this conversation or start at zero.")
    rows = conversation_events.replay(db, room, after, limit)
    items = [PublicEvent(id=row.sequence, kind=row.kind, created_at=row.created_at, data=row.data) for row in rows]
    return EventPage(items=items, cursor=items[-1].id if items else after)


@router.get("/conversations/{conversation_id}/events", response_model=EventPage)
def events(conversation_id: UUID, request: Request, after: int = Query(0, ge=0, le=MAX_EVENT_CURSOR),
           limit: int = Query(50, ge=1, le=100), db: Session = Depends(get_db)):
    user, _ = access(request, db, READ, EVENT)
    return event_page(db, room_for(db, user, conversation_id), after, limit)


@router.get("/conversations/{conversation_id}/stream", response_class=StreamingResponse,
            responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}})
def stream(conversation_id: UUID, request: Request, after: int = Query(0, ge=0, le=MAX_EVENT_CURSOR),
           last_event_id: str | None = Header(None), db: Session = Depends(get_db)):
    user, token = access(request, db, READ, EVENT)
    initiator, token_id = user.id, token.id
    room = room_for(db, user, conversation_id)
    if last_event_id is not None:
        if not re.fullmatch(r"[0-9]{1,10}", last_event_id) or int(last_event_id) > MAX_EVENT_CURSOR:
            raise PublicAPIError(422, "invalid_cursor", "Last-Event-ID must be a numeric conversation cursor.")
        after = int(last_event_id)
    initial = event_page(db, room, after, 50)
    # Release the request transaction for the lifetime of the stream.
    db.rollback()
    factory = sessionmaker(bind=db.get_bind())

    def next_page(cursor):
        with factory() as session:
            if not conversation_access.granted(session, initiator, token_id, (READ, EVENT)):
                return None
            current = session.get(ChatSession, str(conversation_id))
            if not current or current.user_id != initiator:
                return None
            return event_page(session, current, cursor, 50)

    if not acquire_sse(token_id):
        raise PublicAPIError(429, "stream_limit", "Close another conversation stream before reconnecting.")
    released = False

    def release():
        nonlocal released
        if not released:
            released = True
            release_sse(token_id)

    async def feed():
        try:
            page = initial
            # Short connections are deliberate. A reconnect can resume at any
            # emitted ID; no socket holds ownership of the job.
            for step in range(STREAM_POLLS):
                if await request.is_disconnected() or page is None:
                    break
                for event in page.items:
                    yield f"id: {event.id}\nevent: {event.kind}\ndata: {event.model_dump_json(exclude_none=True)}\n\n"
                if step % 10 == 0 and not page.items:
                    yield ": keepalive\n\n"
                if len(page.items) < 50:
                    await asyncio.sleep(.5)
                page = await anyio.to_thread.run_sync(next_page, page.cursor)
        finally:
            release()

    return StreamingResponse(feed(), media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"},
                             background=BackgroundTask(release))


@router.put("/conversations/{conversation_id}/archive", response_model=ArchiveConversation)
def archive(conversation_id: UUID, payload: ArchiveConversation, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, WRITE)
    room_for(db, user, conversation_id)
    return chats.archive(conversation_id, chats.SessionArchive(archived=payload.archived), request, db)


@router.delete("/conversations/{conversation_id}", status_code=204, response_class=Response)
def delete(conversation_id: UUID, request: Request, db: Session = Depends(get_db)):
    user, _ = access(request, db, WRITE)
    room = room_for(db, user, conversation_id)
    chats.delete_sessions(db, user, [room.id])
    return Response(status_code=204)
