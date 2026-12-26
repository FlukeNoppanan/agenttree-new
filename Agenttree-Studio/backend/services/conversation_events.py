"""Shared durable conversation milestones and allowlisted runtime projections."""


from sqlalchemy import and_, or_, select, update

from backend.models.chat import ChatSession, ConversationEvent, ConversationLifecycle
from backend.models.run import Run, TraceEvent
from backend.models.runtime_policy import ArchitectJob

_ASSISTANT = {
    "DIRECT_CHAT": "assistant.response",
    "CLARIFYING": "clarification.required",
    "REQUIREMENTS_READY": "requirements.ready",
    "TEAM_REQUIRED": "authorization.required",
    "FAILED": "operation.failed",
    "CANCELLED": "operation.cancelled",
}
_LIFECYCLE = {
    "QUEUED": "lifecycle.queued", "DESIGNING": "team.designing",
    "AWAITING_APPROVAL": "blueprint.approval_required", "VALIDATING": "team.created",
    "BINDING": "team.validated", "TEAM_READY": "team.bound", "EXECUTING": "execution.started",
    "BLOCKED": "lifecycle.blocked", "FAILED": "lifecycle.failed", "CANCELLED": "lifecycle.cancelled",
}
_RUN = {
    "orchestration.final_review_started": "final_review.started",
    "orchestration.final_review_passed": "final_review.passed",
    "orchestration.final_review_failed": "final_review.failed",
    "orchestration.final_revision_started": "revision.started",
    "orchestration.final_revision_completed": "revision.completed",
    "orchestration.revision_started": "revision.started",
    "orchestration.revision_execution_completed": "revision.completed",
    "orchestration.manager_review_started": "manager_review.started",
    "orchestration.manager_review_completed": "manager_review.completed",
    "dependency.ready": "dependency.ready",
    "dependency.blocked": "dependency.blocked",
    "provider.waiting_for_provider": "waiting_for_provider",
}


def add(db, room_id, kind, data, *, source=None, source_sequence=None):
    db.add(ConversationEvent(session_id=room_id, kind=kind, data=data, source=source, source_sequence=source_sequence))


def assistant_event(db, room, state):
    old = room.assistant_json or {}
    current = state.get("active")
    previous = old.get("active")
    if current and not previous:
        add(db, room.id, "assistant.queued", {"operation_id": current["id"], "phase": "queued"})
    elif current and previous and current["phase"] != previous["phase"]:
        add(db, room.id, "assistant.started", {"operation_id": current["id"], "phase": current["phase"]})
    elif current and previous and current.get("preview") and current["preview"] != previous.get("preview"):
        add(db, room.id, "assistant.preview", {"operation_id": current["id"], "preview": current["preview"][:4096]})
    elif previous and not current and state["state"] in _ASSISTANT:
        spec = state.get("requirements") or {}
        payload = {"operation_id": previous["id"], "state": state["state"]}
        if spec.get("version") is not None and state["state"] in {"CLARIFYING", "TEAM_REQUIRED", "REQUIREMENTS_READY"}:
            payload["requirement_version"] = spec["version"]
        add(db, room.id, _ASSISTANT[state["state"]], payload)


def lifecycle_event(db, record, state, error):
    kind = _LIFECYCLE.get(state)
    if not kind:
        return
    db.execute(update(ChatSession).where(ChatSession.id == record.session_id).values(version=ChatSession.version))
    if state in {"BINDING", "BLOCKED", "FAILED"}:
        room = db.get(ChatSession, record.session_id)
        if room is not None:
            project_research(db, room, record)
    if state == "BLOCKED" and error in {"LIFECYCLE_KNOWLEDGE_GATE", "LEARNING_GATE_BLOCKED"}:
        kind = "knowledge.blocked"
    add(db, record.session_id, kind, {
        "lifecycle_id": record.id, "state": state, "run_id": record.run_id,
        "team_id": record.team_id if record.team_version_id else None, "error_code": error,
    })


def _trace_kind(event_type):
    if event_type in _RUN:
        return _RUN[event_type]
    if event_type.startswith(("tool.", "tool_loop.")):
        return "tool.activity"
    if event_type.startswith(("agent.", "subtask.", "specialist.", "manager.")):
        return "agent.activity"
    if event_type.startswith("dependency."):
        return "dependency.activity"
    return None


def project_run(db, room, run_id):
    run = db.get(Run, run_id)
    if not run or run.submitted_by_user_id != room.user_id:
        return
    projection = and_(ConversationEvent.session_id == room.id, ConversationEvent.source == run_id,
                      ConversationEvent.source_sequence == TraceEvent.sequence)
    published = select(ConversationEvent.sequence).where(projection).exists()
    prefixes = ("agent.", "subtask.", "specialist.", "manager.", "dependency.", "tool.", "tool_loop.")
    pending = list(db.scalars(select(TraceEvent).where(
        TraceEvent.run_id == run_id, ~published,
        or_(TraceEvent.event_type.in_(tuple(_RUN)), *(TraceEvent.event_type.startswith(prefix) for prefix in prefixes)),
    ).order_by(TraceEvent.created_at, TraceEvent.sequence)))
    if not pending:
        return
    started = "orchestration.final_review_started"

    def round_for(trace):
        number = (trace.payload_json.get("metadata") or {}).get("review_number")
        return number if type(number) is int else None

    already_started = {round_for(trace) for trace in db.scalars(select(TraceEvent).where(
        TraceEvent.run_id == run_id, TraceEvent.event_type == started, published,
    ))}
    pending_starts = {round_for(trace): trace for trace in pending if trace.event_type == started}
    placed = set()

    def publish(trace):
        data = {"run_id": run_id}
        if trace.event_type in _RUN:
            data["phase"] = trace.event_type
        if trace.event_type == "provider.waiting_for_provider":
            meta = (trace.payload_json.get("metadata") or {}) if isinstance(trace.payload_json, dict) else {}
            for field in ("wait_seconds", "retry_after", "next_eligible_at", "model", "provider", "reason", "message"):
                if meta.get(field) is not None:
                    data[field] = meta[field]
            if "message" not in data and isinstance(trace.payload_json, dict) and trace.payload_json.get("message"):
                data["message"] = trace.payload_json["message"]
        add(db, room.id, _trace_kind(trace.event_type), data,
            source=run_id, source_sequence=trace.sequence)
        placed.add(trace.sequence)

    for trace in pending:
        if trace.sequence in placed:
            continue
        if trace.event_type == started:
            already_started.add(round_for(trace))
        elif trace.event_type in {"orchestration.final_review_passed", "orchestration.final_review_failed"}:
            ordinal = round_for(trace)
            if ordinal not in already_started:
                precursor = pending_starts.get(ordinal)
                if precursor is None:
                    # Trace ingestion can deliver the result before its start.
                    # Leave it unprojected while the Run can still supply it.
                    if run.status not in {"completed", "failed", "cancelled"}:
                        continue
                else:
                    publish(precursor)
                    already_started.add(ordinal)
        publish(trace)


def research_event(db, job_id, phase):
    if phase not in {"learning.research.started", "learning.evidence.evaluated"}:
        return
    job = db.get(ArchitectJob, job_id)
    lifecycle = db.get(ConversationLifecycle, job.submission) if job else None
    room = db.get(ChatSession, lifecycle.session_id) if lifecycle else None
    if room is None or room.user_id != job.owner:
        return
    db.execute(update(ChatSession).where(ChatSession.id == room.id).values(version=ChatSession.version))
    _research_milestone(db, room, job.id, lifecycle.id, phase)


def _research_milestone(db, room, job_id, lifecycle_id, phase):
    key = f"learning:{job_id}:{phase}"
    if not db.scalar(select(ConversationEvent.sequence).where(
        ConversationEvent.session_id == room.id, ConversationEvent.source == key,
    )):
        add(db, room.id, phase.removeprefix("learning."), {"lifecycle_id": lifecycle_id}, source=key, source_sequence=0)
        db.flush()


def project_research(db, room, lifecycle):
    job = db.get(ArchitectJob, lifecycle.architect_job_id) if lifecycle.architect_job_id else None
    if not job or job.owner != room.user_id:
        return
    checkpoint = job.learning_checkpoint or {}
    akaa = (checkpoint.get("evidence") or {}).get("akaa") or checkpoint.get("akaa") or {}
    for event in akaa.get("learning_events", []):
        phase = event.get("type") or event.get("event_type")
        if phase not in {"learning.research.started", "learning.evidence.evaluated"}:
            continue
        _research_milestone(db, room, job.id, lifecycle.id, phase)


def replay(db, room, after, limit):
    # Serialize projections with writers of milestones for this conversation.
    db.execute(update(ChatSession).where(ChatSession.id == room.id).values(version=ChatSession.version))
    db.expire(room)
    from backend.services.conversations import expire, sync_run, wake

    if room.active_run_id:
        project_run(db, room, room.active_run_id)
        db.flush()
        sync_run(db, room)
    for record in db.scalars(select(ConversationLifecycle).where(ConversationLifecycle.session_id == room.id)):
        project_research(db, room, record)
    db.commit()
    expire(db, room)
    wake(db, room)
    return db.scalars(select(ConversationEvent).where(
        ConversationEvent.session_id == room.id, ConversationEvent.sequence > after,
    ).order_by(ConversationEvent.sequence).limit(limit)).all()
