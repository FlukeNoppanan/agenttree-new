"""Allowlisted catalogue and feature evidence for Architect drafts."""

import json
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.core.sanitization import sanitize_value
from backend.models.auth import User
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.tool import ToolConnection
from backend.providers.generation import provider_supports_tool_calling
from backend.providers.http import url_targets_loopback
from backend.schemas.architect import ArchitectCatalog, ArchitectModel, ArchitectTool
from backend.schemas.tree import AgentType, ValidationIssue
from backend.services.auth_service import AuthService
from backend.services.model_capabilities import RESERVED_TEST_MODELS, model_disallows_tools, supports_agent_role

_STREAMING_ADAPTERS = frozenset({"gemini", "groq", "openrouter", "cerebras", "openai_compatible", "custom_openai"})
ARCHITECT_EVIDENCE_KEY = "architect_qualification"


def model_summary(model: ProviderModel) -> ArchitectModel:
    connection = model.provider_connection
    try:
        metadata = json.loads(model.metadata_json or "{}")
    except (ValueError, TypeError):
        metadata = {}
    metadata = metadata if isinstance(metadata, dict) else {}
    evidence = metadata.get("agenttree_qualification")
    evidence = evidence if isinstance(evidence, dict) else {}
    checks = evidence.get("checks")
    checks = checks if isinstance(checks, dict) else {}
    structured = checks.get("structured_output")
    architect = metadata.get(ARCHITECT_EVIDENCE_KEY)
    architect_status = architect.get("status") if isinstance(architect, dict) and architect.get("version") == 1 else None
    roles = [role for role in AgentType if supports_agent_role(model, role.value)]
    capabilities = metadata.get("capabilities")
    capabilities = capabilities if isinstance(capabilities, dict) else {}
    tools = "unknown"
    if not provider_supports_tool_calling(connection.provider_type) or model_disallows_tools(model):
        tools = "unsupported"
    elif evidence.get("tool_calling") == "passed" or any(
        capabilities.get(key) is True for key in ("function_calling", "tool_calling", "tools")
    ):
        tools = "supported"
    streaming = "unknown"
    if connection.provider_type not in _STREAMING_ADAPTERS or capabilities.get("streaming") is False:
        streaming = "unsupported"
    elif capabilities.get("streaming") is True or evidence.get("streaming") == "passed":
        streaming = "supported"
    learning_eligible = bool(evidence.get("version") == 1 and evidence.get("generation") == "passed"
                             and isinstance(structured, dict) and structured.get("status") == "passed")
    return ArchitectModel(
        id=model.id, provider_connection_id=connection.id,
        provider_name=sanitize_value(connection.name), provider_type=connection.provider_type,
        local_endpoint=is_local_ollama(connection) if connection.provider_type == "ollama" else None,
        model_id=model.model_id, label=sanitize_value(model.display_name or model.model_id),
        roles=roles, qualification_status=model.qualification_status,
        architect_eligible=bool(roles and learning_eligible), learning_eligible=learning_eligible,
        architect_observations={key: value for key, value in ((architect or {}).get("observed") or {}).items()
                               if key in {"first_pass", "repaired", "invalid"} and type(value) is int and value >= 0}
                              if isinstance(architect, dict) and isinstance(architect.get("observed"), dict) else {},
        architect_status=architect_status if architect_status in ("verified", "failed") else "unverified",
        tools=tools, streaming=streaming,
    )


def is_local_ollama(connection: ProviderConnection) -> bool:
    if not connection.base_url:
        return True
    try:
        return url_targets_loopback(connection.base_url) or urlsplit(connection.base_url).hostname == "host.docker.internal"
    except ValueError:
        return False


def tool_summary(tool: ToolConnection) -> ArchitectTool | None:
    capabilities = [tool.tool_type]
    if tool.tool_type == "mcp":
        selected = [item.get("name") for item in tool.discovered_tools_json or []
                    if isinstance(item, dict) and item.get("selected") is True and isinstance(item.get("name"), str)]
        if not selected:
            return None
        capabilities.extend(sanitize_value(name[:100]) for name in selected[:8])
    elif tool.tool_type == "builtin":
        builtin_kind = (tool.config_json or {}).get("builtin_kind")
        if isinstance(builtin_kind, str) and builtin_kind.strip():
            capabilities.append(sanitize_value(builtin_kind.strip()[:100]))
    return ArchitectTool(id=tool.id, name=sanitize_value(tool.name), type=tool.tool_type,
                         capabilities=capabilities)


def available_catalog(database: Session, user: User) -> ArchitectCatalog:
    can_view_models = AuthService.has_permission(user, "manage_providers_models")
    can_view_tools = AuthService.has_permission(user, "manage_tools_mcp")
    models, tools = [], []
    if can_view_models:
        rows = database.scalars(select(ProviderModel).join(ProviderModel.provider_connection).options(
            joinedload(ProviderModel.provider_connection),
        ).where(ProviderConnection.status == "connected", ProviderModel.is_available.is_(True),
                ProviderModel.model_id.not_in(RESERVED_TEST_MODELS),
                ProviderModel.generation_candidate.is_(True),
                ProviderModel.qualification_status.in_(("qualified", "limited")),
        ).order_by(ProviderConnection.name, ProviderModel.model_id, ProviderConnection.id))
        from backend.models.runtime_policy import RuntimePolicy
        from backend.services.runtime_policy import resolve
        policies = {row.scope: row for row in database.scalars(select(RuntimePolicy))}
        for row in rows:
            entry = model_summary(row)
            if entry.roles or entry.learning_eligible:
                policy = resolve(database, row.provider_connection_id, row.id, rows=policies)[0]
                models.append(entry.model_copy(update={"default_team":policy["default_team"],"team_limit":policy["team_limit"]}))
    if can_view_tools:
        rows = database.scalars(select(ToolConnection).where(
            ToolConnection.enabled.is_(True), ToolConnection.status == "connected",
        ).order_by(ToolConnection.name, ToolConnection.id))
        tools = [summary for row in rows if (summary := tool_summary(row)) is not None]
    return ArchitectCatalog(models=models, tools=tools, can_view_models=can_view_models, can_view_tools=can_view_tools)


def matches_model(model: ArchitectModel, role: AgentType | str, *, tools: bool, streaming: bool) -> bool:
    return (role in model.roles and (not tools or model.tools == "supported")
            and (not streaming or model.streaming == "supported"))


def choose_model(models: list[ArchitectModel], role: AgentType | str, *, tools: bool = False,
                 streaming: bool = False, preferred: str | None = None, suggested: str | None = None,
                 design_model: str | None = None, low_cost: bool = False) -> ArchitectModel | None:
    role_models = [model for model in models if role in model.roles]
    compatible = [model for model in role_models if matches_model(model, role, tools=tools, streaming=streaming)]
    candidates = compatible or role_models
    by_id = {model.id: model for model in candidates}
    return (by_id.get(preferred) or by_id.get(design_model) or by_id.get(suggested)
            or min(candidates, key=lambda model: len(model.roles) if low_cost else 0, default=None))


def activation_issues(database: Session, version, user: User | None) -> list[ValidationIssue]:
    """Additional approval rules for a stored Architect Draft or its successor version."""
    provenance = version.architect_provenance_json
    if provenance is None:
        return []
    issues = []
    if user is None or not AuthService.has_permission(user, "manage_providers_models"):
        return [ValidationIssue(step="architect", code="architect_provider_permission",
                                message="Approval requires permission to manage provider and model bindings.")]
    if version.tool_assignments and not AuthService.has_permission(user, "manage_tools_mcp"):
        issues.append(ValidationIssue(step="architect", code="architect_tool_permission",
                                      message="Approval of tool assignments requires tool management permission."))
    requirements = provenance.get("agent_requirements", {})
    catalogue = available_catalog(database, user)
    by_binding = {(model.provider_connection_id, model.model_id): model for model in catalogue.models}
    tool_types = {tool.id: tool.type for tool in catalogue.tools}
    assignments = {}
    for assignment in version.tool_assignments:
        if kind := tool_types.get(assignment.tool_connection_id):
            assignments.setdefault(assignment.agent_config_id, set()).add(kind)
    root = next((agent for agent in version.agents if agent.agent_type == "root"), None)
    streaming_enabled = root is not None and bool((root.settings_json or {}).get("provider_streaming", True))
    for agent in version.agents:
        flags = requirements.get(agent.id, {})
        assigned_types = assignments.get(agent.id, set())
        tools = bool(assigned_types) or flags.get("tools", False)
        streaming = flags.get("streaming", False)
        model = by_binding.get((agent.provider_connection_id, agent.model_id))
        if model is None or agent.agent_type not in model.roles:
            issues.append(ValidationIssue(step="architect", code="architect_model_incompatible", agent_id=agent.id,
                message=f"{agent.name} needs an authorized model qualified for its {agent.agent_type} role."))
        elif not matches_model(model, agent.agent_type, tools=tools, streaming=streaming):
            missing = "Tool calling" if tools and model.tools != "supported" else "streaming"
            issues.append(ValidationIssue(step="architect", code="architect_model_feature_required", agent_id=agent.id,
                message=f"{agent.name}'s model lacks verified {missing}. Choose a compatible model or revise the operation."))
        required_kind = (flags.get("tool_need") or {}).get("kind")
        if flags.get("tools") and (not assigned_types or required_kind and required_kind not in assigned_types):
            description = {
                "http_api": "HTTP API tool", "mcp": "MCP tool",
                "artifact": "Artifact tool", "builtin": "built-in tool",
            }.get(required_kind, "tool")
            issues.append(ValidationIssue(step="architect", code="architect_tool_approval_required", agent_id=agent.id,
                message=f"{agent.name} requires an explicitly selected {description}. Assign an authorized tool in Visual Builder or revise the operation."))
        if streaming and not streaming_enabled:
            issues.append(ValidationIssue(step="architect", code="architect_streaming_disabled", agent_id=agent.id,
                message="Enable provider streaming on the Root to meet the saved team requirements."))
    return issues
