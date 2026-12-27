"""Durable Chat-to-Architect-to-Run coordination over the existing services."""

from datetime import timedelta
import json
import logging
from threading import Event, Thread
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from backend.models.auth import User
from backend.models.chat import ChatSession, ChatUpload, ConversationLifecycle
from backend.models.provider import ProviderModel
from backend.models.run import Run
from backend.models.runtime_policy import ArchitectJob
from backend.models.tool import ToolConnection
from backend.models.tree import Tree
from backend.schemas.architect import (
    ApprovedTool,
    ApprovedToolCreation,
    ArchitectConfiguration,
    ArchitectRequest,
    SignedProposal,
)
from backend.schemas.conversation import LifecycleAuthorization
from backend.schemas.run import InvocationRequest
from backend.services import architect_jobs, conversations
from backend.services import conversation_access
from backend.services.auth_service import AuthService
from backend.services.errors import RunRequestError, ServiceError
from backend.services.primary_assistant import _private_local
from backend.services.runtime_policy import provider_policy
from backend.services.team_architect import TeamArchitect
from backend.services.tree_service import TreeService

ACTIVE = {"QUEUED", "DESIGNING", "SAVING", "VALIDATING", "BINDING", "STARTING", "EXECUTING"}
TERMINAL = {"COMPLETED", "FAILED", "BLOCKED", "CANCELLED"}
WAITING = {"AWAITING_APPROVAL", "TEAM_READY"}
RUN_TERMINAL = {"completed", "failed", "cancelled"}
logger = logging.getLogger(__name__)


def problem(code, message, status=409):
    raise RunRequestError(code, message, status_code=status)


def latest(db, room):
    return db.scalar(select(ConversationLifecycle).where(ConversationLifecycle.session_id == room.id)
                     .order_by(ConversationLifecycle.requirement_version.desc()).limit(1))


def is_busy(db, room):
    record = latest(db, room)
    return record and record.state in ACTIVE | {"AWAITING_APPROVAL"}


def _lock(db, lifecycle_id):
    # A real write acquires a row lock on PostgreSQL and a writer lock on SQLite.
    # Keep lock ordering the same for request handlers and the background worker.
    db.execute(update(ConversationLifecycle).where(ConversationLifecycle.id == lifecycle_id)
               .values(updated_at=ConversationLifecycle.updated_at))
    return db.get(ConversationLifecycle, lifecycle_id, populate_existing=True)


def _lock_room(db, room_id):
    db.execute(update(ChatSession).where(ChatSession.id == room_id).values(version=ChatSession.version))
    return db.get(ChatSession, room_id, populate_existing=True)


def _scope(record):
    return LifecycleAuthorization.model_validate(record.authorization)


def _tree(db, identity):
    if not identity:
        return None
    return db.scalar(select(Tree).where(Tree.id == identity).with_for_update().execution_options(populate_existing=True))


def _permission(db, room, *, design):
    user = db.get(User, room.user_id, populate_existing=True)
    if not user or not user.is_active:
        problem("LIFECYCLE_ACCESS_REVOKED", "Conversation authorization is no longer available.", 403)
    if design and not all(AuthService.has_permission(user, item)
                          for item in ("manage_trees_agents", "manage_providers_models")):
        problem("LIFECYCLE_DESIGN_PERMISSION", "Team design requires Team and Model permissions.", 403)
    return user


def _files(db, room, frozen):
    if (room.assistant_json or {}).get("local_only"):
        problem("LIFECYCLE_PRIVATE_FILES", "Private attachment context stays in Primary Assistant.")
    ids = frozen["attachment_ids"]
    files = db.scalars(select(ChatUpload).where(ChatUpload.session_id == room.id, ChatUpload.id.in_(ids))).all()
    if {upload.id for upload in files} != set(ids):
        problem("LIFECYCLE_FILES_UNAVAILABLE", "A required attachment is no longer available.")
    if any(not message.get("share") for message in room.messages_json
           if set(message.get("upload_ids", [])) & set(ids)):
        problem("LIFECYCLE_PRIVATE_FILES", "One or more files lack transfer consent.")
    return files


def _model_access(db, scope, model, files):
    connection = model.provider_connection if model else None
    if (not connection or connection.status != "connected" or not model.is_available
            or not model.generation_candidate or model.qualification_status not in {"qualified", "limited"}):
        problem("LIFECYCLE_MODEL_UNAVAILABLE", "A required Model is no longer qualified and connected.")
    if not _private_local(model):
        if not scope.allow_external_models or (files and not scope.allow_external_files):
            problem("LIFECYCLE_MODEL_CONSENT", "External Model and attachment transfer require separate consent.", 403)
        limits = provider_policy(db, connection.id, model.id)
        # Billing prices are not part of this catalogue. Before a potentially
        # billable call, require an administrator-configured token quota.
        if not any(limits.get(key) for key in ("provider_tpm", "provider_tph", "provider_tpd")):
            problem("LIFECYCLE_BILLING_LIMIT", "Configure a Provider token quota before authorizing billable Models.")
    return connection


def _design_request(db, room, user, scope, frozen, files):
    from backend.learning.contracts import LearningOptions
    from backend.learning.store import policy as learning_policy
    from backend.services.architect_catalog import available_catalog
    from backend.services.architect_configuration import explicit_team_size

    model = db.get(ProviderModel, str(scope.architect_model_id)) if scope.architect_model_id else None
    catalog = available_catalog(db, user)
    if not model or not any(entry.id == model.id and entry.architect_eligible for entry in catalog.models):
        problem("LIFECYCLE_ARCHITECT_MODEL", "Select a currently qualified Architect Model.")
    has_files = files or any(message.get("upload_ids") for message in room.messages_json)
    connection = _model_access(db, scope, model, has_files)
    if scope.retain_knowledge and has_files:
        problem("LIFECYCLE_RETENTION_FILES", "Knowledge retention is available for briefs without attached documents.")
    learning = None
    if scope.knowledge != "off":
        policy = learning_policy(db)
        if not policy.memory_enabled:
            problem("LIFECYCLE_LEARNING_DISABLED", "The administrator has disabled Self-Learning.")
        if scope.knowledge == "research" and (not policy.research_enabled or (has_files and not scope.allow_external_files)):
            problem("LIFECYCLE_RESEARCH_PERMISSION", "External research or attachment-derived searches are outside the authorized scope.", 403)
        if scope.retain_knowledge and not policy.knowledge_retention:
            problem("LIFECYCLE_RETENTION_PERMISSION", "Knowledge retention is disabled by policy.", 403)
        learning = LearningOptions(knowledge_mode="akaa", external_research=scope.knowledge == "research",
                                   retain=scope.retain_knowledge)
    brief = {
        key: val for key, val in frozen.items()
        if key not in {"input_documents", "attachment_ids", "conversation_id", "message_id", "version", "status", "reason"}
        and (key != "user_answers" or bool(val))
    }
    # The assistant's normalized requirement can omit an explicit team size.
    # Recover that constraint from the original authorized user message.
    source = next((message.get("text", "") for message in room.messages_json
                   if message.get("role") == "user" and message.get("id") == frozen.get("message_id")), "")
    exact_size = explicit_team_size(source)
    if exact_size is not None:
        if not 3 <= exact_size <= scope.max_agents:
            problem("LIFECYCLE_TEAM_LIMIT", "The requested team size exceeds the authorized team size or hierarchy limits.")
        brief["original_team_size_requirement"] = f"Create exactly {exact_size} agents."
        spec = brief.get("specification")
        if isinstance(spec, dict):
            constraints = list(spec.get("constraints") or [])
            exact_note = f"Create exactly {exact_size} agents."
            if exact_note not in constraints:
                constraints.append(exact_note)
            brief["specification"] = {**spec, "constraints": constraints}
    return ArchitectRequest(
        requirements=json.dumps(brief, ensure_ascii=False, sort_keys=True),
        architect_model_id=model.id, max_agents=scope.max_agents, learning=learning,
        configuration=ArchitectConfiguration(team_provider_id=connection.id, count_mode="manual"),
    )


def _explicit_tool_ids(record) -> set[str]:
    if not record or not isinstance(record.details, dict):
        return set()
    raw = record.details.get("_explicitly_approved_tool_ids")
    if not isinstance(raw, list):
        return set()
    return {str(item) for item in raw if isinstance(item, str) and item}


def _allowed_tool(db, user, scope, tool_id, files, *, explicit_approved_ids: set[str] | None = None):
    from backend.tools.builtin import BUILTIN_SPECS

    tool = db.scalar(select(ToolConnection).where(ToolConnection.id == tool_id).with_for_update())
    config = tool.config_json or {} if tool else {}
    if not (
        AuthService.has_permission(user, "manage_tools_mcp")
        and tool and tool.enabled and tool.status == "connected"
    ):
        return False

    # Explicit User Approval Gate: tools explicitly approved during AWAITING_APPROVAL
    # (including newly provisioned builtin, artifact, managed MCP, streamable_http MCP,
    # and HTTP API tools of any method) are authorized for binding and execution.
    if explicit_approved_ids and str(tool_id) in explicit_approved_ids:
        if tool.tool_type == "mcp":
            has_selected = any(
                isinstance(item, dict) and item.get("selected") is True
                for item in (tool.discovered_tools_json or [])
            )
            if not has_selected:
                return False
            if tool.transport_type == "streamable_http" and files and not scope.allow_external_files:
                return False
            return True
        if tool.tool_type == "http_api":
            return not files or scope.allow_external_files
        if tool.tool_type == "artifact":
            return True
        if tool.tool_type == "builtin":
            return str(config.get("builtin_kind") or "").strip() in BUILTIN_SPECS
        return False

    # Pre-design LifecycleAuthorization scope (backward-compatible default):
    # read-only HTTP tools or deterministic pure built-in reference tools.
    if str(tool_id) not in {str(item) for item in scope.approved_tool_ids}:
        return False
    if tool.tool_type == "builtin":
        return str(config.get("builtin_kind") or "").strip() in BUILTIN_SPECS
    return (
        tool.tool_type == "http_api"
        and str(config.get("method", "")).upper() in {"GET", "HEAD"}
        and (not files or scope.allow_external_files)
    )


def _version_scope(db, user, scope, tree, version, files, *, explicit_approved_ids: set[str] | None = None):
    if not tree or not version or not AuthService(db).can_use_tree(user, tree.id):
        problem("LIFECYCLE_RUN_PERMISSION", "You no longer have permission to execute this Team.", 403)
    for agent in version.agents:
        model = db.scalar(select(ProviderModel).where(
            ProviderModel.provider_connection_id == agent.provider_connection_id,
            ProviderModel.model_id == agent.model_id,
        ))
        _model_access(db, scope, model, files)
    if any(not _allowed_tool(db, user, scope, assignment.tool_connection_id, files,
                             explicit_approved_ids=explicit_approved_ids)
           for assignment in version.tool_assignments):
        problem("LIFECYCLE_TOOL_SCOPE", "A Team tool is outside the authorized read-only scope.")
    if any(destination.enabled and destination.destination_type not in {"store_in_studio", "api_response"}
           for destination in tree.destinations):
        problem("LIFECYCLE_DESTINATION_SCOPE", "A Team destination is outside the authorized chat delivery scope.")


def _key_permission(db, room, record, *, execute=False, approve=False):
    if not record.api_token_id:
        return
    permissions = conversation_access.lifecycle_scopes(
        _scope(record), execute=execute or record.execute_authorized, approve=approve or bool(record.approved_proposal_id),
    )
    if record.requirements.get("attachment_ids") or any(message.get("upload_ids") for message in room.messages_json):
        permissions.add("attachment:access")
    if not conversation_access.granted(db, room.user_id, record.api_token_id, permissions):
        problem("LIFECYCLE_ACCESS_REVOKED", "The originating API key can no longer perform this operation.", 403)


def authorize(db, room, scope, *, api_token_id=None):
    room = _lock_room(db, room.id)
    prior = db.scalar(select(ConversationLifecycle).where(ConversationLifecycle.session_id == room.id,
                    ConversationLifecycle.requirement_version == scope.requirement_version))
    payload = scope.model_dump(mode="json")
    if prior:
        if prior.authorization != payload or (api_token_id and prior.api_token_id != api_token_id):
            problem("LIFECYCLE_ALREADY_AUTHORIZED", "This requirement version already has a lifecycle.")
        return prior
    if db.scalar(select(ConversationLifecycle.id).where(ConversationLifecycle.session_id == room.id,
                 ConversationLifecycle.submission_id == str(scope.request_id))):
        problem("LIFECYCLE_REQUEST_REUSED", "This authorization identity already belongs to another version.")
    data = room.assistant_json or {}
    frozen = data.get("requirements") or {}
    if (data.get("active") or room.active_run_id or is_busy(db, room)
            or data.get("state") not in {"REQUIREMENTS_READY", "TEAM_REQUIRED"}
            or frozen.get("status") != "ready" or frozen.get("version") != scope.requirement_version):
        problem("LIFECYCLE_STALE_REQUIREMENTS", "Wait for a current ready requirement version.")
    user = _permission(db, room, design=scope.action == "create_team")
    files = _files(db, room, frozen)
    team = db.get(Tree, room.tree_id) if room.tree_id else None
    if scope.execute and not AuthService.has_permission(user, "use_trees"):
        problem("LIFECYCLE_RUN_PERMISSION", "Team execution requires permission to use Teams.", 403)
    if scope.action == "create_team":
        _design_request(db, room, user, scope, frozen, files)
    else:
        if not team or team.status != "ready" or not team.current_version or team.current_version.status != "ready":
            problem("LIFECYCLE_BOUND_TEAM_UNAVAILABLE", "Choose a ready Team before reusing it.")
        _version_scope(db, user, scope, team, team.current_version, files)
    record = ConversationLifecycle(
        session_id=room.id, requirement_version=scope.requirement_version, submission_id=str(scope.request_id),
        api_token_id=api_token_id,
        requirements=frozen, authorization=payload, state="QUEUED" if scope.action == "create_team" else "BINDING",
        team_id=team.id if scope.action == "use_bound_team" else None,
        team_version_id=team.current_version_id if scope.action == "use_bound_team" else None,
        execute_authorized=scope.execute and (scope.mode == "automatic" or scope.action == "use_bound_team"),
    )
    _key_permission(db, room, record)
    if api_token_id:
        conversation_access.admit(db, room.user_id, api_token_id)
    db.add(record)
    room.version += 1
    db.commit()
    return record


def _has_resolvable_tool_approval(blueprint) -> bool:
    covered_agents = {
        aid for item in (blueprint.proposed_tools or []) for aid in item.target_agent_ids
    } | {
        agent.agent_id for agent in blueprint.agents if any(t.can_bind for t in agent.tools)
    }
    agents_by_id = {agent.agent_id: agent for agent in blueprint.agents}

    def _is_resolvable_local_tool_feature_error(err) -> bool:
        if err.code != "architect_model_feature_required" or not err.agent_id:
            return False
        agent = agents_by_id.get(err.agent_id)
        if agent is None or agent.model is None or agent.requires_streaming:
            return False
        # Strictly fail-closed for models that explicitly disallow tools ("unsupported");
        # only allow user-approved tool binding on models with tools="unknown" (e.g. local Ollama).
        return agent.model.tools != "unsupported" and err.agent_id in covered_agents

    non_tool_errors = [
        err for err in blueprint.validation.errors
        if err.code != "architect_tool_approval_required" and not _is_resolvable_local_tool_feature_error(err)
    ]
    if non_tool_errors:
        return False
    tool_error_agents = {
        err.agent_id for err in blueprint.validation.errors
        if (err.code == "architect_tool_approval_required" or _is_resolvable_local_tool_feature_error(err))
        and err.agent_id
    }
    if not tool_error_agents:
        return False
    return tool_error_agents <= covered_agents


def _requires_explicit_tool_approval(blueprint) -> bool:
    if _has_resolvable_tool_approval(blueprint):
        return True
    return any(item.action != "bind_existing" for item in (blueprint.proposed_tools or []))


def _proposal(job, scope):
    signed = SignedProposal.model_validate(architect_jobs.final_proposal(job))
    blueprint = signed.proposal
    if scope.knowledge != "off" and (blueprint.knowledge_sufficiency not in {"READY", "NOT_REQUIRED"}
                                    or blueprint.learning_gate_override):
        problem("LIFECYCLE_KNOWLEDGE_GATE", "The knowledge gate has not passed.")
    validation_ok = blueprint.validation.valid or _has_resolvable_tool_approval(blueprint)
    if not blueprint.backend_confirmed or not validation_ok or blueprint.draft_status != "validated":
        problem("LIFECYCLE_BLUEPRINT_INVALID", "The Blueprint has unresolved validation issues.")
    if len(blueprint.draft.agents) > scope.max_agents:
        problem("LIFECYCLE_TEAM_LIMIT", "The Blueprint exceeds the authorized team size.")
    return signed


def _proposal_tools(db, user, scope, signed, files, *, explicit_approved_ids: set[str] | None = None):
    approved: list[ApprovedTool] = []
    seen: set[tuple[str, str]] = set()
    for agent in signed.proposal.agents:
        for item in agent.tools:
            pair = (agent.agent_id, item.tool_id)
            if pair in seen:
                continue
            if item.can_bind and _allowed_tool(
                db, user, scope, item.tool_id, files,
                explicit_approved_ids=explicit_approved_ids,
            ):
                seen.add(pair)
                approved.append(ApprovedTool(agent_id=agent.agent_id, tool_id=item.tool_id))
    if explicit_approved_ids:
        for proposed in signed.proposal.proposed_tools or []:
            if proposed.action == "bind_existing" and proposed.existing_tool_id in explicit_approved_ids:
                if _allowed_tool(
                    db, user, scope, proposed.existing_tool_id, files,
                    explicit_approved_ids=explicit_approved_ids,
                ):
                    for agent_id in proposed.target_agent_ids:
                        pair = (agent_id, proposed.existing_tool_id)
                        if pair not in seen:
                            seen.add(pair)
                            approved.append(ApprovedTool(agent_id=agent_id, tool_id=proposed.existing_tool_id))
    return approved


def _find_job(db, record, room):
    if record.architect_job_id:
        linked = db.get(ArchitectJob, record.architect_job_id)
        if linked and linked.owner == room.user_id:
            return linked
    return db.scalar(select(ArchitectJob).where(ArchitectJob.owner == room.user_id,
                     ArchitectJob.submission == record.id))


def _set(db, record, state, *, error=None, details=None, commit=True):
    from backend.services.conversation_events import lifecycle_event

    if record.state != state:
        lifecycle_event(db, record, state, error)
    preserved = (
        {k: v for k, v in record.details.items() if k.startswith("_")}
        if isinstance(record.details, dict)
        else {}
    )
    if details is None:
        merged_details = preserved or None
    elif isinstance(details, dict):
        merged_details = {**preserved, **details}
    else:
        merged_details = details
    record.state = state
    record.error_code = error
    record.details = merged_details
    record.updated_at = conversations.now()
    if commit:
        db.commit()


def _bind(db, room, record, team):
    if not team or team.current_version_id != record.team_version_id or team.status != "ready":
        problem("LIFECYCLE_TEAM_CHANGED", "The approved Team Version changed before binding.")
    if room.active_run_id or (room.assistant_json or {}).get("active"):
        problem("LIFECYCLE_CHAT_BUSY", "The conversation already has active work.")
    # Team access and consent again when attaching the approved version.
    user = _permission(db, room, design=False)
    _version_scope(db, user, _scope(record), team, team.current_version,
                   any(message.get("upload_ids") for message in room.messages_json),
                   explicit_approved_ids=_explicit_tool_ids(record))
    room.tree_id = team.id
    state = dict(room.assistant_json or conversations.NEW)
    state.update(bound_version_id=team.current_version_id, state="TEAM_BOUND", questions=[])
    room.assistant_json = state
    room.version += 1
    room.updated_at = conversations.now()
    _set(db, record, "STARTING" if record.execute_authorized else "TEAM_READY")


def _start(db, room, record, team, user, scope, files):
    from backend.services.conversation_context import execution_prompt
    from backend.services.run_service import RunService
    from backend.services.team_context import insufficient_context

    if (not team or room.tree_id != team.id or team.current_version_id != record.team_version_id
            or team.status != "ready"):
        problem("LIFECYCLE_TEAM_CHANGED", "The approved Team Version changed before execution.")
    if (room.assistant_json or {}).get("active") or (room.active_run_id and room.active_run_id != record.run_id):
        problem("LIFECYCLE_CHAT_BUSY", "The conversation already has active work.")
    _version_scope(db, user, scope, team, team.current_version,
                   files or any(message.get("upload_ids") for message in room.messages_json),
                   explicit_approved_ids=_explicit_tool_ids(record))
    agents = team.current_version.agents
    managers = {agent.id for agent in agents if agent.agent_type == "manager"}
    hierarchy = any(agent.agent_type == "specialist" and agent.parent_agent_id in managers for agent in agents)
    independent_review = (record.requirements.get("reason") == "independent_verification"
                          or bool(record.requirements["specification"].get("verification")))
    if independent_review and not hierarchy:
        problem("LIFECYCLE_HIERARCHY_REQUIRED",
                "The approved requirements need independent review by a Team with a Manager and Specialist.")
    prompt = execution_prompt(room, record.requirements, files)
    for agent in agents:
        model_id = db.scalar(select(ProviderModel.id).where(
            ProviderModel.provider_connection_id == agent.provider_connection_id,
            ProviderModel.model_id == agent.model_id,
        ))
        tool_schemas = [assignment.tool_connection.discovered_tools_json or {"name": assignment.tool_connection.name}
                        for assignment in agent.tool_assignments if assignment.tool_connection]
        if insufficient_context(db, agent.provider_connection, agent.model_id, model_id, prompt, agent.agent_type,
                                instructions=agent.system_instruction or agent.description, tools=tool_schemas,
                                incoming=len(agent.children), observe_local=True):
            problem("LIFECYCLE_MODEL_CONTEXT", "A selected Team Model cannot fit the required work and response budget. Choose a larger-context Model or Team.")
    run = RunService(db).prepare(team.id, InvocationRequest(
        input={"input": prompt}, execution_mode=scope.execution_mode,
        metadata={"chat_session_id": room.id, "_chat_context_envelope": True, "_conversation_lifecycle_id": record.id},
    ), invocation_source="user_chat", submitted_by_user_id=user.id, submitted_by_token_id=record.api_token_id,
        timeout_seconds=scope.max_run_seconds,
        commit=False, expected_version_id=record.team_version_id, require_team_execution=hierarchy)
    room.messages_json = [*room.messages_json, {
        "id": f"{run.id}:reply", "role": "assistant", "status": "running", "text": "", "run_id": run.id,
        "requirement_version": record.requirement_version,
    }]
    room.active_run_id = record.run_id = run.id
    room.version += 1
    room.updated_at = conversations.now()
    _set(db, record, "EXECUTING")


def _dispatch(db, run):
    from backend.services.async_runs import RuntimeCapacityError, get_async_run_coordinator

    factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    try:
        get_async_run_coordinator().submit(factory, run.id, timeout_seconds=run.metadata_json["_runtime_timeout_seconds"])
    except RuntimeCapacityError:
        # The same pending Run is retried when a slot is free.
        pass


def _finish_run(db, room, record, run):
    conversations.sync_run(db, room)
    status = run.status.upper()
    code = record.error_code or run.error_code
    _set(db, record, status, error=code)


def _cancel_work(db, room, record, job):
    from backend.services.run_service import RunService

    run = db.get(Run, record.run_id) if record.run_id else None
    if run is not None:
        if run.status not in RUN_TERMINAL:
            RunService(db).cancel_run(run.id)
            db.refresh(run)
        if run.status in RUN_TERMINAL:
            _finish_run(db, room, record, run)
        return
    if job and job.state not in architect_jobs.TERMINAL:
        architect_jobs.cancel(db, job)
    _set(db, record, "CANCELLED", error=record.error_code)


def _run_policy(db, room, record, run):
    scope = _scope(record)
    _key_permission(db, room, record, execute=True)
    user = _permission(db, room, design=scope.action == "create_team")
    files = _files(db, room, record.requirements)
    if not record.execute_authorized or record.run_id != run.id or room.tree_id != run.tree_id:
        problem("LIFECYCLE_STALE_RUN", "Run authorization does not match the conversation.", 403)
    _version_scope(db, user, scope, run.tree, run.tree_version,
                   files or any(message.get("upload_ids") for message in room.messages_json),
                   explicit_approved_ids=_explicit_tool_ids(record))


def check_run(db, run):
    """Recheck queued Run authorization immediately before Core dispatch."""
    identity = (run.metadata_json or {}).get("_conversation_lifecycle_id")
    if identity and run.invocation_source == "user_chat":
        record = db.get(ConversationLifecycle, identity, populate_existing=True)
        room = db.get(ChatSession, record.session_id, populate_existing=True) if record else None
        if not record or not room or record.cancel_requested or room.user_id != run.submitted_by_user_id:
            problem("LIFECYCLE_ACCESS_REVOKED", "Run authorization is no longer available.", 403)
        _run_policy(db, room, record, run)


def check_architect(db, job, payload):
    submission_id = str(job.submission or "").split(":", 1)[0]
    record = db.get(ConversationLifecycle, submission_id)
    if not record:
        return
    room = db.get(ChatSession, record.session_id)
    if not room or room.user_id != job.owner or record.cancel_requested or record.state not in ACTIVE:
        problem("LIFECYCLE_ACCESS_REVOKED", "Architect authorization is no longer available.", 403)
    _key_permission(db, room, record)
    user = _permission(db, room, design=True)
    scope = _scope(record)
    current = _design_request(db, room, user, scope, record.requirements, _files(db, room, record.requirements))
    if current.model_dump() != payload.model_dump():
        # Earlier jobs used automatic count mode. Keep their authorization and
        # checkpoints usable, and enforce the frozen ceiling at proposal acceptance.
        previous = current.model_copy(update={"configuration": current.configuration.model_copy(
            update={"count_mode": "automatic"})})
        if previous.model_dump() != payload.model_dump():
            problem("LIFECYCLE_SCOPE_CHANGED", "The Architect request no longer matches the frozen authorization.", 403)


def _advance_run(db, room, record):
    run = db.get(Run, record.run_id)
    if not run:
        problem("LIFECYCLE_RUN_MISSING", "The linked Run is unavailable.")
    if run.status in RUN_TERMINAL:
        _finish_run(db, room, record, run)
        return
    try:
        _run_policy(db, room, record, run)
    except RunRequestError as error:
        record.cancel_requested = True
        record.error_code = error.error_code
        db.commit()
        _cancel_work(db, room, record, None)
        return
    if run.status == "pending":
        db.commit()
        _dispatch(db, run)


def _advance(db, record, room):
    scope = _scope(record)
    job = _find_job(db, record, room) if scope.action == "create_team" else None
    if record.cancel_requested:
        _cancel_work(db, room, record, job)
        return
    if record.state == "EXECUTING":
        _advance_run(db, room, record)
        return
    _key_permission(db, room, record)
    user = _permission(db, room, design=scope.action == "create_team")
    files = _files(db, room, record.requirements)
    if record.state in {"QUEUED", "DESIGNING", "SAVING", "VALIDATING"}:
        payload = _design_request(db, room, user, scope, record.requirements, files)
    if record.state == "QUEUED":
        if job and job.state in architect_jobs.TERMINAL and scope.knowledge == "off":
            submission_key = f"{record.id}:knowledge_off:{uuid4().hex[:8]}"
            job_id = architect_jobs.submit(db, user, payload, submission_key)["id"]
        else:
            job_id = job.id if job else architect_jobs.submit(db, user, payload, record.id)["id"]
        record.architect_job_id = job_id
        _set(db, record, "DESIGNING")
    elif record.state == "DESIGNING":
        if job is None:
            problem("LIFECYCLE_JOB_MISSING", "The linked Architect job is unavailable.")
        if job.state == "completed":
            signed = _proposal(job, scope)
            record.team_id = str(signed.proposal.id)
            must_approve = scope.mode != "automatic" or _requires_explicit_tool_approval(signed.proposal)
            _set(db, record, "AWAITING_APPROVAL" if must_approve else "SAVING")
        elif job.state in architect_jobs.TERMINAL:
            status = architect_jobs.status(job)
            next_state = "BLOCKED" if job.state == "blocked" else "CANCELLED" if job.state == "cancelled" else "FAILED"
            code = (status["failure"] or {}).get("error_code") or (
                "LIFECYCLE_KNOWLEDGE_GATE" if job.state == "blocked" else f"ARCHITECT_{job.state.upper()}"
            )
            failure_details = None
            if next_state == "FAILED":
                failure_details = architect_jobs.build_architect_failure_payload(
                    code,
                    (status.get("failure") or {}).get("message") or status.get("error"),
                    stage=status.get("failed_stage") or (status.get("failure") or {}).get("stage"),
                    provider=status.get("provider"),
                    model=status.get("model"),
                    base_failure=status.get("failure") if isinstance(status.get("failure"), dict) else None,
                )
            _set(db, record, next_state, error=code, details=failure_details)
    elif record.state == "SAVING":
        signed = _proposal(job, scope)
        if (scope.mode == "manual" or _requires_explicit_tool_approval(signed.proposal)) and record.approved_proposal_id != str(signed.proposal.id):
            problem("LIFECYCLE_APPROVAL_STALE", "Approve the current Blueprint before saving.")
        approval_tools = (record.details or {}).get("_approval_tools") if isinstance(record.details, dict) else None
        raw_creations = (approval_tools or {}).get("creations") if isinstance(approval_tools, dict) else None
        raw_bindings = (approval_tools or {}).get("bindings") if isinstance(approval_tools, dict) else None
        creations = [ApprovedToolCreation.model_validate(item) for item in (raw_creations or [])]
        explicit_binding_ids = {str(item) for item in (raw_bindings or []) if isinstance(item, str) and item}
        approved = _proposal_tools(
            db, user, scope, signed, files,
            explicit_approved_ids=explicit_binding_ids or None,
        )
        architect = TeamArchitect(db, user)
        tree = architect.save_conversation_proposal(
            job,
            approved,
            approved_tool_creations=creations,
        )
        prov = getattr(architect, "last_provisioning_result", None)
        explicit_all = sorted(explicit_binding_ids | (prov.all_bound_tool_ids() if prov else set()))
        if explicit_all or prov is not None:
            details_map = dict(record.details) if isinstance(record.details, dict) else {}
            if explicit_all:
                details_map["_explicitly_approved_tool_ids"] = explicit_all
            if prov is not None:
                details_map["_provisioning_summary"] = prov.summary()
            record.details = details_map
        version = _tree(db, tree.id).current_version
        provenance = version.architect_provenance_json or {}
        if (version.version_number != 1 or provenance.get("proposal_id") != str(signed.proposal.id)
                or int(provenance.get("draft_revision", 0))):
            problem("LIFECYCLE_TEAM_CHANGED", "The saved draft was edited before it could be attached.")
        record.team_id = tree.id
        record.team_version_id = tree.current_version_id
        _set(db, record, "VALIDATING")
    elif record.state == "VALIDATING":
        model = _tree(db, record.team_id)
        if not model or int((model.current_version.architect_provenance_json or {}).get("draft_revision", 0)):
            problem("LIFECYCLE_TEAM_CHANGED", "The saved Blueprint was edited before approval.")
        tree = TreeService(db).get(record.team_id)
        if tree.current_version_id != record.team_version_id:
            problem("LIFECYCLE_TEAM_CHANGED", "The saved draft was edited before approval.")
        if tree.status != "ready" or tree.version.status != "ready":
            approved = TreeService(db).validate(tree.id, mark_ready=True, user=user, require_architect=True,
                expected_version_id=record.team_version_id, expected_updated_at=tree.updated_at)
            if not approved.valid:
                _set(db, record, "BLOCKED", error="LIFECYCLE_TEAM_VALIDATION",
                     details={"issues": [item.code for item in approved.errors]})
                return
        _set(db, record, "BINDING")
    elif record.state == "BINDING":
        _bind(db, room, record, _tree(db, record.team_id))
    elif record.state == "STARTING":
        _start(db, room, record, _tree(db, record.team_id), user, scope, files)


def approve(
    db,
    record,
    proposal_id,
    execute,
    *,
    approved_tool_creations=None,
    approved_tool_bindings=None,
):
    record = _lock(db, record.id)
    room = _lock_room(db, record.session_id)
    user = _permission(db, room, design=True)
    _key_permission(db, room, record, execute=execute, approve=True)
    creations = list(approved_tool_creations or [])
    bindings = [str(item) for item in (approved_tool_bindings or []) if item]
    if (
        record.approved_proposal_id == proposal_id
        and record.execute_authorized == execute
        and not creations
        and not bindings
        and not record.cancel_requested
    ):
        return record
    if record.state != "AWAITING_APPROVAL" or record.team_id != proposal_id or record.cancel_requested:
        problem("LIFECYCLE_APPROVAL_STALE", "Reload and approve the current Blueprint.")
    if execute and not AuthService.has_permission(user, "use_trees"):
        problem("LIFECYCLE_RUN_PERMISSION", "Team execution requires permission to use Teams.", 403)
    if (creations or bindings) and not AuthService.has_permission(user, "manage_tools_mcp"):
        problem("LIFECYCLE_TOOL_PERMISSION", "Approving Tool provisioning or bindings requires manage_tools_mcp permission.", 403)
    if record.api_token_id:
        conversation_access.admit(db, room.user_id, record.api_token_id)
    if creations or bindings:
        details_map = dict(record.details) if isinstance(record.details, dict) else {}
        details_map["_approval_tools"] = {
            "creations": [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
                for item in creations
            ],
            "bindings": bindings,
        }
        record.details = details_map
    record.approved_proposal_id = proposal_id
    record.execute_authorized = execute
    _set(db, record, "SAVING")
    return record


def start_execution(db, record):
    record = _lock(db, record.id)
    room = _lock_room(db, record.session_id)
    user = _permission(db, room, design=False)
    _key_permission(db, room, record, execute=True)
    if record.run_id or record.state == "STARTING":
        return record
    if record.state != "TEAM_READY" or record.cancel_requested or room.tree_id != record.team_id:
        problem("LIFECYCLE_TEAM_NOT_READY", "The approved Team is not currently bound to this chat.")
    if ((room.assistant_json or {}).get("requirements") or {}).get("version") != record.requirement_version:
        problem("LIFECYCLE_STALE_REQUIREMENTS", "Authorize execution for the latest requirements.")
    if not AuthService(db).can_use_tree(user, room.tree_id):
        problem("LIFECYCLE_RUN_PERMISSION", "Team execution permission was withdrawn.", 403)
    if record.api_token_id:
        conversation_access.admit(db, room.user_id, record.api_token_id)
    record.execute_authorized = True
    _set(db, record, "STARTING")
    return record


def cancel(db, record):
    record = _lock(db, record.id)
    if record.state not in TERMINAL:
        record.cancel_requested = True
        record.updated_at = conversations.now()
    db.commit()
    return record


def retry(db, record, *, continue_research=False, disable_knowledge=False, request_id=None):
    record = _lock(db, record.id)
    room = _lock_room(db, record.session_id)
    scope = _scope(record)
    user = _permission(db, room, design=scope.action == "create_team")
    _key_permission(db, room, record, execute=bool(record.run_id))
    if record.error_code in {"LIFECYCLE_TEAM_CHANGED", "LIFECYCLE_BLUEPRINT_INVALID"}:
        problem("LIFECYCLE_RETRY_UNAVAILABLE", "Authorize a new Requirement Version to redesign the Team.")
    data = room.assistant_json or {}
    receipts = data.get("team_run_retries", {})
    receipt = {
        "lifecycle_id": record.id,
        "continue_research": continue_research,
        **({"disable_knowledge": True} if disable_knowledge else {}),
    }
    if request_id and request_id in receipts:
        previous = receipts[request_id]
        if previous != receipt and (previous != record.id or continue_research or disable_knowledge):
            problem("LIFECYCLE_REQUEST_REUSED", "This retry identity already belongs to a different request.")
        return record
    if record.state in ACTIVE:
        if request_id and record.api_token_id:
            problem("LIFECYCLE_BUSY", "A different operation is already active for this lifecycle.")
        return record
    if record.api_token_id:
        conversation_access.admit(db, room.user_id, record.api_token_id)
    if record.run_id:
        if not request_id or record.state not in {"FAILED", "CANCELLED"}:
            problem("LIFECYCLE_RETRY_UNAVAILABLE", "Only a failed or cancelled Run can be retried explicitly.")
        if room.active_run_id or (data.get("requirements") or {}).get("version") != record.requirement_version:
            problem("LIFECYCLE_STALE_REQUIREMENTS", "Authorize execution for the latest requirements.")
        tree = _tree(db, record.team_id)
        if not tree or room.tree_id != tree.id or tree.current_version_id != record.team_version_id:
            problem("LIFECYCLE_TEAM_CHANGED", "The authorized Team Version is no longer current.")
        _version_scope(db, user, scope, tree, tree.current_version,
                       _files(db, room, record.requirements) or any(m.get("upload_ids") for m in room.messages_json),
                       explicit_approved_ids=_explicit_tool_ids(record))
        room.assistant_json = {**data, "team_run_retries": {**receipts, request_id: receipt}}
        room.version += 1
        record.run_id = None
        record.cancel_requested = False
        record.execute_authorized = True
        _set(db, record, "STARTING")
        return record
    if record.state not in {"FAILED", "BLOCKED"} or record.cancel_requested:
        problem("LIFECYCLE_RETRY_UNAVAILABLE", "This stage cannot be retried.")
    if request_id:
        room.assistant_json = {**data, "team_run_retries": {**receipts, request_id: receipt}}
        room.version += 1
    files = _files(db, room, record.requirements)
    if record.team_version_id:
        # A failed validation or binding may be retried only against the
        # immutable version originally authorized for this request.
        _set(db, record, "VALIDATING" if scope.action == "create_team" else "BINDING")
        return record
    if disable_knowledge and record.state == "BLOCKED" and scope.action == "create_team":
        updated_scope = scope.model_copy(update={"knowledge": "off", "retain_knowledge": False})
        _design_request(db, room, user, updated_scope, record.requirements, files)
        old_job = _find_job(db, record, room)
        if old_job and old_job.state not in architect_jobs.TERMINAL:
            architect_jobs.cancel(db, old_job)
        record.authorization = updated_scope.model_dump(mode="json")
        record.architect_job_id = None
        _set(db, record, "QUEUED")
        return record
    _design_request(db, room, user, scope, record.requirements, files)
    job = _find_job(db, record, room)
    if job and job.state in architect_jobs.RESUMABLE:
        if job.state == "blocked" and not continue_research:
            problem("LIFECYCLE_KNOWLEDGE_GATE", "Continue authorized research from the saved checkpoint.")
        record.architect_job_id = job.id
        _set(db, record, "DESIGNING", commit=False)
        # Commit the receipt and lifecycle transition with the job resume.
        architect_jobs.resume_job(db, user, job, continue_research=continue_research)
        return record
    _set(db, record, "DESIGNING" if job else "QUEUED")
    return record


def switch_team(db, room, user, version, team_id):
    room = _lock_room(db, room.id)
    if not AuthService.has_permission(user, "use_trees"):
        problem("LIFECYCLE_RUN_PERMISSION", "Team selection requires permission to use Teams.", 403)
    if (room.version != version or room.active_run_id or (room.assistant_json or {}).get("active")
            or is_busy(db, room)):
        problem("LIFECYCLE_CHAT_CHANGED", "Stop active work and reload the chat before changing Teams.")
    tree = db.get(Tree, team_id) if team_id else None
    if team_id and (not tree or not AuthService(db).can_use_tree(user, team_id) or tree.status != "ready"
                    or not tree.current_version or tree.current_version.status != "ready"):
        problem("LIFECYCLE_BOUND_TEAM_UNAVAILABLE", "Choose an accessible ready Team.", 404)
    state = dict(room.assistant_json or conversations.NEW)
    # Explicit switching must not turn earlier private file history into
    # transferable context or activate credentials from a legacy Team chat.
    if any(m.get("upload_ids") and not m.get("share") for m in room.messages_json):
        state["local_only"] = True
    state.update(bound_version_id=tree.current_version_id if tree else None,
                 state="TEAM_BOUND" if tree else "DIRECT_CHAT")
    room.assistant_json = state
    room.tree_id = team_id
    room.version += 1
    room.updated_at = conversations.now()
    db.commit()


def snapshot(db, record):
    if record is None:
        return None
    room = db.get(ChatSession, record.session_id)
    job = _find_job(db, record, room)
    status = architect_jobs.status(job) if job else {}
    phase = record.state
    current = status.get("current_stage")
    if phase == "DESIGNING" and job and (
            "research" in str(job.state) or current in {"research", "external_research"}
            or any("researching" in str(item.get("state")) for item in job.history[-3:])):
        phase = "RESEARCHING"
    run = db.get(Run, record.run_id) if record.run_id else None
    if phase == "EXECUTING" and run:
        from backend.models.run import TraceEvent

        activity = db.scalars(select(TraceEvent).where(TraceEvent.run_id == run.id)
                              .order_by(TraceEvent.sequence.desc()).limit(8)).all()
        if any("review" in getattr(event, "event_type", "") for event in activity):
            phase = "REVIEWING"
    preview = None
    team_version = None
    team_validated = False
    provisioning_summary = (
        record.details.get("_provisioning_summary")
        if isinstance(record.details, dict)
        else None
    )
    proposal_dict = (job.result or {}).get("proposal", {}) if job and job.result else {}
    proposal_proposed_tools = list(proposal_dict.get("proposed_tools") or [])
    proposal_missing_caps: list[dict] = []
    raw_res_assignments = proposal_dict.get("resource_assignments")
    if isinstance(raw_res_assignments, dict):
        for entry in raw_res_assignments.values():
            if isinstance(entry, dict) and isinstance(entry.get("missing_capabilities"), list):
                proposal_missing_caps.extend(
                    item for item in entry["missing_capabilities"] if isinstance(item, dict)
                )

    if record.team_id and record.team_version_id:
        from backend.models.tree import TreeVersion

        frozen_version = db.get(TreeVersion, record.team_version_id)
        if frozen_version and frozen_version.tree_id == record.team_id:
            team_version = frozen_version.version_number
            team_validated = frozen_version.status in {"ready", "published"}
            tools_by_agent: dict[str, list[dict]] = {}
            for binding in frozen_version.tool_assignments:
                conn = binding.tool_connection
                identity = binding.tool_identity_json or {}
                tools_by_agent.setdefault(binding.agent_config_id, []).append({
                    "tool_id": binding.tool_connection_id or identity.get("id"),
                    "name": conn.name if conn else identity.get("name"),
                    "tool_type": conn.tool_type if conn else identity.get("resource_type"),
                })
            preview = {
                "id": None,
                "name": frozen_version.tree.name,
                "agents": [
                    {
                        "id": agent.id,
                        "name": agent.name,
                        "role": agent.agent_type,
                        "model": agent.model_id,
                        "tools": tools_by_agent.get(agent.id, []),
                    }
                    for agent in frozen_version.agents
                ],
                "proposed_tools": proposal_proposed_tools,
                "missing_capabilities": proposal_missing_caps,
                "provisioning_summary": provisioning_summary,
            }
    if not preview and job and job.result and record.team_id:
        proposal = proposal_dict
        draft = proposal.get("draft") or {}
        agent_meta = {a.get("agent_id"): a for a in proposal.get("agents", []) if isinstance(a, dict)}
        preview = {
            "id": proposal.get("id"),
            "name": draft.get("name"),
            "agents": [
                {
                    "id": a.get("id"),
                    "name": a.get("name"),
                    "role": a.get("agent_type"),
                    "model": (agent_meta.get(a.get("id"), {}).get("model") or {}).get("label"),
                    "tools": list(agent_meta.get(a.get("id"), {}).get("tools") or []),
                }
                for a in draft.get("agents", [])
            ],
            "proposed_tools": proposal_proposed_tools,
            "missing_capabilities": proposal_missing_caps,
            "provisioning_summary": provisioning_summary,
        }
    knowledge_status = status.get("sufficiency_detail_status")
    if _scope(record).knowledge == "off":
        knowledge_status = "DISABLED"
    elif knowledge_status in (None, "DISABLED"):
        knowledge_status = "PENDING" if record.state not in TERMINAL else "UNAVAILABLE"
    if isinstance(record.details, dict):
        public_details = {k: v for k, v in record.details.items() if not k.startswith("_")} or None
    else:
        public_details = record.details
    details = public_details
    if record.state == "FAILED" and not details and (record.error_code or "").startswith("ARCHITECT_"):
        details = architect_jobs.build_architect_failure_payload(
            record.error_code,
            (status.get("failure") or {}).get("message") or status.get("error"),
            stage=status.get("failed_stage"),
            provider=status.get("provider"),
            model=status.get("model"),
            base_failure=status.get("failure") if isinstance(status.get("failure"), dict) else None,
        )
    return {
        "id": record.id, "requirement_version": record.requirement_version, "state": record.state, "phase": phase,
        "architect_job_id": record.architect_job_id, "architect_stage": current, "team_id": record.team_id,
        "team_version_id": record.team_version_id, "run_id": record.run_id,
        "team_version_number": team_version, "team_validated": team_validated,
        "objective": record.requirements["specification"].get("objective"),
        "knowledge_status": knowledge_status,
        "gate_reason": status.get("gate_block_reason"),
        "missing_requirements": status.get("missing_requirements") or [],
        "preview": preview, "error_code": record.error_code, "details": details,
        "can_retry": ((record.state in {"FAILED", "CANCELLED"} and bool(record.run_id))
                      or (record.state in {"FAILED", "BLOCKED"} and not record.run_id
                          and not record.cancel_requested and record.error_code not in {"LIFECYCLE_TEAM_CHANGED", "LIFECYCLE_BLUEPRINT_INVALID", "LIFECYCLE_MODEL_CONTEXT"})),
        "can_continue_research": bool(status.get("can_continue_research")),
        "cancel_requested": record.cancel_requested,
    }


def tick(factory, *, limit=16):
    with factory() as db:
        now = conversations.now()
        eligible = or_(ConversationLifecycle.state.in_(ACTIVE), ConversationLifecycle.cancel_requested.is_(True)
                       & ConversationLifecycle.state.in_(WAITING))
        free = or_(ConversationLifecycle.lease_until.is_(None), ConversationLifecycle.lease_until <= now)
        identities = list(db.scalars(select(ConversationLifecycle.id).where(eligible, free)
                 .order_by(ConversationLifecycle.updated_at, ConversationLifecycle.id).limit(limit)))
    for identity in identities:
        token = str(uuid4())
        with factory() as db:
            claimed = db.execute(update(ConversationLifecycle).where(
                ConversationLifecycle.id == identity, eligible, free,
            ).values(lease_token=token, lease_until=now + timedelta(seconds=30)))
            db.commit()
            if not claimed.rowcount:
                continue
            try:
                record = _lock(db, identity)
                if not record or record.lease_token != token:
                    continue
                room = _lock_room(db, record.session_id)
                if room and (record.state in ACTIVE or (record.cancel_requested and record.state in WAITING)):
                    _advance(db, record, room)
            except (RunRequestError, HTTPException, ServiceError) as error:
                db.rollback()
                record = _lock(db, identity)
                if record and record.lease_token == token:
                    code = getattr(error, "error_code", None) or "LIFECYCLE_ACTION_BLOCKED"
                    if code == "ARCHITECT_BUSY":
                        record.updated_at = conversations.now()
                    else:
                        room = db.get(ChatSession, record.session_id)
                        job = _find_job(db, record, room) if room else None
                        if job and job.state not in architect_jobs.TERMINAL:
                            architect_jobs.cancel(db, job)
                        _set(db, record, "BLOCKED" if code == "LIFECYCLE_KNOWLEDGE_GATE" else "FAILED", error=code)
            except OperationalError:
                db.rollback()
                logger.warning("Conversation lifecycle database busy; retrying durable state")
            except Exception:
                db.rollback()
                logger.error("Conversation lifecycle transition failed (%s)", identity)
                record = _lock(db, identity)
                if record and record.lease_token == token:
                    _set(db, record, "FAILED", error="LIFECYCLE_INTERNAL")
            finally:
                db.execute(update(ConversationLifecycle).where(
                    ConversationLifecycle.id == identity, ConversationLifecycle.lease_token == token,
                ).values(lease_token=None, lease_until=None, updated_at=conversations.now()))
                db.commit()


def start_worker(factory):
    stop = Event()

    def run():
        scan = 1
        while not stop.is_set():
            try:
                if scan % 30 == 0:
                    with factory() as db:
                        architect_jobs.recover(db)
                tick(factory)
                scan += 1
            except OperationalError:
                logger.warning("Conversation lifecycle scan temporarily unavailable")
            except Exception:
                logger.error("Conversation lifecycle scan failed")
            stop.wait(.7)

    worker = Thread(target=run, name="studio-conversation-lifecycle", daemon=True)
    worker.start()
    return stop, worker
