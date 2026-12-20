"""Capabilities attached to a personal API key, including deferred work."""

import os

from sqlalchemy import func, select, update

from backend.core.public_api import PublicAPIError
from backend.models.auth import ApiToken, User
from backend.models.chat import ChatSession, ConversationLifecycle

_ACTIVE = ("QUEUED", "DESIGNING", "SAVING", "VALIDATING", "BINDING", "STARTING", "EXECUTING")
MAX_ACTIVE_PER_KEY = max(1, int(os.getenv("AGENTTREE_V3_MAX_ACTIVE_PER_KEY", "12")))
MAX_ACTIVE_PER_OWNER = max(MAX_ACTIVE_PER_KEY, int(os.getenv("AGENTTREE_V3_MAX_ACTIVE_PER_OWNER", "24")))


def admit(database, owner_id, token_id):
    """Serialize admissions per owner across their keys and backend processes."""
    database.execute(update(User).where(User.id == owner_id).values(updated_at=User.updated_at))
    turn_token = ChatSession.assistant_json["active"]["api_scope"]["token_id"].as_string()
    turns = select(func.count()).select_from(ChatSession).where(ChatSession.user_id == owner_id)
    jobs = select(func.count()).select_from(ConversationLifecycle).join(ChatSession).where(
        ChatSession.user_id == owner_id, ConversationLifecycle.state.in_(_ACTIVE),
    )
    owned = database.scalar(turns.where(turn_token.is_not(None))) + database.scalar(
        jobs.where(ConversationLifecycle.api_token_id.is_not(None)))
    by_key = database.scalar(turns.where(turn_token == token_id)) + database.scalar(
        jobs.where(ConversationLifecycle.api_token_id == token_id))
    if owned >= MAX_ACTIVE_PER_OWNER or by_key >= MAX_ACTIVE_PER_KEY:
        raise PublicAPIError(429, "operation_limit", "Wait for existing conversation work before submitting another operation.")


def granted(database, owner_id, token_id, required):
    token = database.get(ApiToken, token_id, populate_existing=True) if token_id else None
    owner = database.get(User, owner_id, populate_existing=True) if owner_id else None
    return bool(owner and owner.is_active and not owner.must_change_password and token
                and token.user_id == owner_id and token.revoked_at is None
                and set(required).issubset(token.conversation_scopes or ()))


def lifecycle_scopes(scope, *, execute=False, approve=False):
    scopes = {"conversation:write", "model:use"}
    if scope.action == "create_team":
        scopes.add("team:create")
        if scope.mode == "automatic" or approve:
            scopes.add("team:approve")
    if scope.execute or execute or scope.action == "use_bound_team":
        scopes.add("team:execute")
    if scope.knowledge == "research":
        scopes.add("knowledge:research")
    if scope.retain_knowledge:
        scopes.add("knowledge:retain")
    if scope.allow_external_models:
        scopes.add("external:model")
    if scope.allow_external_files:
        scopes.update(("external:attachment", "attachment:access"))
    return scopes
