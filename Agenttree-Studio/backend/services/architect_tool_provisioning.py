"""Shared, fail-closed Tool provisioning service for Chat Lifecycle & Standalone Architect."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.url_safety import normalize_url_key, validate_outbound_url
from backend.models.auth import User
from backend.models.tool import ToolConnection
from backend.schemas.architect import (
    ApprovedToolCreation,
    ProposedToolCreation,
    TeamProposal,
)
from backend.schemas.template import ToolPackageSetupRequest, ToolPackageStatus
from backend.schemas.tool import MCPTransportType, ToolCreate, ToolType, ToolUpdate
from backend.services.auth_service import AuthService
from backend.services.errors import RunRequestError, ServiceError
from backend.services.tool_catalog_service import ToolCatalogService
from backend.services.tool_service import ToolService
from backend.tools.builtin import BUILTIN_SPECS
from backend.tools.catalog import TOOL_PACKAGES
from backend.tools.factory import ToolAdapterFactory
from backend.tools.managed_packages import PACKAGES as MANAGED_MCP_PACKAGES

logger = logging.getLogger(__name__)

ALLOWED_PROVISION_ACTIONS = frozenset({
    "bind_existing",
    "install_catalog_package",
    "create_builtin",
    "create_artifact",
    "create_http_api",
    "create_streamable_http_mcp",
})
_FORBIDDEN_STDIO_KEYS = frozenset({"command", "args", "cwd", "env"})


@dataclass
class ProvisioningResult:
    resolved_bindings: dict[str, list[str]] = field(default_factory=dict)
    created_tool_ids: list[str] = field(default_factory=list)
    reused_tool_ids: list[str] = field(default_factory=list)
    needs_setup_tool_ids: list[str] = field(default_factory=list)
    failed_items: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add_binding(self, agent_id: str, tool_id: str) -> None:
        bucket = self.resolved_bindings.setdefault(agent_id, [])
        if tool_id not in bucket:
            bucket.append(tool_id)

    def all_bound_tool_ids(self) -> set[str]:
        return {tid for tids in self.resolved_bindings.values() for tid in tids}

    def summary(self) -> dict[str, Any]:
        return {
            "resolved_bindings": {k: list(v) for k, v in self.resolved_bindings.items()},
            "created_tool_ids": list(self.created_tool_ids),
            "reused_tool_ids": list(self.reused_tool_ids),
            "needs_setup_tool_ids": list(self.needs_setup_tool_ids),
            "failed_items": [dict(item) for item in self.failed_items],
            "warnings": list(self.warnings),
        }


def _contains_secret_placeholder(value: Any) -> bool:
    try:
        return "{{secret}}" in json.dumps(value)
    except (TypeError, ValueError):
        return "{{secret}}" in str(value)


def _reject_arbitrary_stdio(config: dict[str, Any], *, action: str) -> None:
    if action == "install_catalog_package":
        return
    if str(config.get("transport_type") or "").strip().lower() == "stdio":
        raise RunRequestError(
            "ARCHITECT_TOOL_UNSAFE",
            "Auto-creation of custom stdio MCP commands is forbidden; use a managed Catalog package.",
            status_code=400,
        )
    forbidden_present = _FORBIDDEN_STDIO_KEYS & set(config.keys())
    if forbidden_present:
        raise RunRequestError(
            "ARCHITECT_TOOL_UNSAFE",
            "Custom stdio command configuration is forbidden in Architect tool provisioning.",
            status_code=400,
        )


def _unique_tool_name(db: Session, base_name: str) -> str:
    existing_names = {
        name.casefold()
        for name in db.scalars(select(ToolConnection.name)).all()
        if isinstance(name, str)
    }
    cleaned = base_name.strip()[:160] or "Auto Tool"
    if cleaned.casefold() not in existing_names:
        return cleaned
    suffix = 2
    while True:
        candidate = f"{cleaned[:145]} ({suffix})"
        if candidate.casefold() not in existing_names:
            return candidate
        suffix += 1


def _has_selected_mcp_tool(conn: ToolConnection) -> bool:
    return any(
        isinstance(item, dict) and item.get("selected") is True
        for item in (conn.discovered_tools_json or [])
    )


class ArchitectToolProvisioningService:
    """Validates, deduplicates, creates/installs, tests, and resolves Tool bindings."""

    def __init__(
        self,
        database: Session,
        user: User,
        *,
        factory: ToolAdapterFactory | None = None,
    ) -> None:
        self._db = database
        self._user = user
        self._factory = factory or ToolAdapterFactory(database)
        self._tools = ToolService(database, self._factory)
        self._catalog = ToolCatalogService(database, self._factory)

    def _require_tool_permission(self) -> None:
        if not AuthService.has_permission(self._user, "manage_tools_mcp"):
            raise RunRequestError(
                "ARCHITECT_TOOL_PERMISSION",
                "Provisioning or binding Tools requires manage_tools_mcp permission.",
                status_code=403,
            )

    def _find_existing(
        self,
        proposed: ProposedToolCreation,
        merged_config: dict[str, Any],
    ) -> ToolConnection | None:
        rows = list(self._db.scalars(
            select(ToolConnection).where(ToolConnection.enabled.is_(True)).order_by(ToolConnection.created_at.asc())
        ).all())
        if proposed.action == "bind_existing" and proposed.existing_tool_id:
            return self._db.get(ToolConnection, proposed.existing_tool_id)
        if proposed.action == "install_catalog_package" and proposed.catalog_package_id:
            pkg_id = proposed.catalog_package_id
            for row in rows:
                cfg = row.config_json or {}
                if cfg.get("catalog_package_id") == pkg_id:
                    return row
                if pkg_id == "artifact-output" and row.tool_type == "artifact":
                    return row
            return None
        if proposed.action == "create_builtin":
            kind = str(merged_config.get("builtin_kind") or "").strip()
            for row in rows:
                cfg = row.config_json or {}
                if row.tool_type == "builtin" and str(cfg.get("builtin_kind") or "").strip() == kind:
                    return row
            return None
        if proposed.action == "create_artifact":
            for row in rows:
                if row.tool_type == "artifact":
                    return row
            return None
        if proposed.action == "create_http_api":
            target_url = merged_config.get("url")
            target_method = str(merged_config.get("method", "GET")).upper()
            if isinstance(target_url, str) and target_url:
                norm_target = normalize_url_key(target_url)
                for row in rows:
                    cfg = row.config_json or {}
                    row_url = cfg.get("url")
                    if (
                        row.tool_type == "http_api"
                        and isinstance(row_url, str)
                        and normalize_url_key(row_url) == norm_target
                        and str(cfg.get("method", "GET")).upper() == target_method
                    ):
                        return row
            return None
        if proposed.action == "create_streamable_http_mcp":
            target_url = merged_config.get("url")
            if isinstance(target_url, str) and target_url:
                norm_target = normalize_url_key(target_url)
                for row in rows:
                    cfg = row.config_json or {}
                    row_url = cfg.get("url")
                    if (
                        row.tool_type == "mcp"
                        and row.transport_type == "streamable_http"
                        and isinstance(row_url, str)
                        and normalize_url_key(row_url) == norm_target
                    ):
                        return row
            return None
        return None

    def _stamp_metadata(
        self,
        tool_id: str,
        proposed: ProposedToolCreation,
        architect_job_id: str | None,
    ) -> None:
        row = self._db.get(ToolConnection, tool_id)
        if row is None:
            return
        cfg = dict(row.config_json or {})
        cfg["auto_created"] = True
        cfg["risk_level"] = proposed.risk_level
        if architect_job_id:
            cfg["created_by_architect_job_id"] = architect_job_id
        if proposed.source_url:
            cfg["source_url"] = proposed.source_url
        row.config_json = cfg
        self._db.commit()

    def _select_all_mcp_tools(self, tool_id: str) -> bool:
        row = self._db.get(ToolConnection, tool_id)
        if row is None or not row.discovered_tools_json:
            return False
        row.discovered_tools_json = [
            {**item, "selected": True}
            for item in row.discovered_tools_json
            if isinstance(item, dict)
        ]
        self._db.commit()
        return _has_selected_mcp_tool(row)

    def _bind_targets(
        self,
        result: ProvisioningResult,
        proposed: ProposedToolCreation,
        tool_id: str,
    ) -> None:
        for agent_id in proposed.target_agent_ids:
            result.add_binding(agent_id, tool_id)

    def provision(
        self,
        proposal: TeamProposal,
        approved_creations: list[ApprovedToolCreation],
        *,
        architect_job_id: str | None = None,
    ) -> ProvisioningResult:
        result = ProvisioningResult()
        if not approved_creations:
            return result

        proposed_by_id = {item.proposal_tool_id: item for item in (proposal.proposed_tools or [])}
        valid_agent_ids = {agent.agent_id for agent in proposal.agents}

        for approval in approved_creations:
            if not approval.enabled:
                continue
            proposed = proposed_by_id.get(approval.proposal_tool_id)
            if proposed is None:
                raise RunRequestError(
                    "ARCHITECT_TOOL_INVALID",
                    f"Approved tool creation '{approval.proposal_tool_id}' is not present in this proposal.",
                    status_code=400,
                )
            if proposed.action not in ALLOWED_PROVISION_ACTIONS:
                raise RunRequestError(
                    "ARCHITECT_TOOL_UNSAFE",
                    f"Unsupported tool provisioning action: {proposed.action}",
                    status_code=400,
                )
            if any(aid not in valid_agent_ids for aid in proposed.target_agent_ids):
                raise RunRequestError(
                    "ARCHITECT_TOOL_INVALID",
                    f"Tool '{proposed.name}' references an agent outside this proposal.",
                    status_code=400,
                )

            # Enforce RBAC manage_tools_mcp for all creation/installation and binding actions
            self._require_tool_permission()

            merged_config = deepcopy(proposed.draft_config or {})
            if isinstance(approval.config_overrides, dict):
                merged_config.update(approval.config_overrides)

            # Fail-closed security re-validation
            _reject_arbitrary_stdio(merged_config, action=proposed.action)
            try:
                ToolService._reject_embedded_secrets(merged_config)
            except ServiceError as error:
                raise RunRequestError("ARCHITECT_TOOL_UNSAFE", str(error), status_code=400) from error

            if proposed.action in {"create_http_api", "create_streamable_http_mcp"}:
                raw_url = merged_config.get("url")
                if raw_url:
                    try:
                        validate_outbound_url(
                            raw_url,
                            require_https=True,
                            require_dns=False,
                            label="Proposed Tool URL",
                        )
                    except ValueError as error:
                        raise RunRequestError("ARCHITECT_TOOL_UNSAFE", str(error), status_code=400) from error

            # 1. Handle bind_existing
            if proposed.action == "bind_existing":
                existing = self._find_existing(proposed, merged_config)
                if existing is None or not existing.enabled or existing.status != "connected":
                    result.failed_items.append({
                        "proposal_tool_id": proposed.proposal_tool_id,
                        "name": proposed.name,
                        "reason": "Existing tool is unavailable or not connected.",
                    })
                    result.warnings.append(f"Tool '{proposed.name}' is not connected and was not bound.")
                    continue
                if existing.tool_type == "mcp" and not _has_selected_mcp_tool(existing):
                    result.failed_items.append({
                        "proposal_tool_id": proposed.proposal_tool_id,
                        "name": proposed.name,
                        "reason": "Existing MCP tool has no selected operations.",
                    })
                    continue
                if existing.id not in result.reused_tool_ids:
                    result.reused_tool_ids.append(existing.id)
                self._bind_targets(result, proposed, existing.id)
                continue

            # 2. Idempotent dedupe against user's existing ToolConnections
            existing = self._find_existing(proposed, merged_config)
            if existing is not None:
                if existing.status == "connected" and (existing.tool_type != "mcp" or _has_selected_mcp_tool(existing)):
                    if existing.id not in result.reused_tool_ids:
                        result.reused_tool_ids.append(existing.id)
                    self._bind_targets(result, proposed, existing.id)
                    continue
                # If existing is not_configured and user now supplies a secret or overrides, finish setup
                if existing.status == "not_configured" and (approval.secret_id or approval.config_overrides):
                    try:
                        updated_cfg = {**(existing.config_json or {}), **merged_config}
                        self._tools.update(
                            existing.id,
                            ToolUpdate(secret_id=approval.secret_id or existing.secret_id, configuration=updated_cfg),
                        )
                        if existing.tool_type == "mcp":
                            self._tools.discover(existing.id)
                            selected_ok = self._select_all_mcp_tools(existing.id)
                            refreshed = self._db.get(ToolConnection, existing.id)
                            if refreshed and refreshed.status == "connected" and selected_ok:
                                if existing.id not in result.reused_tool_ids:
                                    result.reused_tool_ids.append(existing.id)
                                self._bind_targets(result, proposed, existing.id)
                                continue
                        else:
                            tested = self._tools.test(existing.id)
                            if tested.tool.status.value == "connected":
                                if existing.id not in result.reused_tool_ids:
                                    result.reused_tool_ids.append(existing.id)
                                self._bind_targets(result, proposed, existing.id)
                                continue
                    except Exception as error:
                        result.failed_items.append({
                            "proposal_tool_id": proposed.proposal_tool_id,
                            "name": proposed.name,
                            "reason": ToolService._safe_error(error, "Existing tool verification failed"),
                        })
                        result.warnings.append(f"Existing tool '{existing.name}' could not be verified.")
                        continue
                # Existing tool still needs setup
                if existing.id not in result.needs_setup_tool_ids:
                    result.needs_setup_tool_ids.append(existing.id)
                result.warnings.append(f"Tool '{existing.name}' is saved in your catalog and requires setup before binding.")
                continue

            # 3. Provision new tool by action
            if proposed.action == "install_catalog_package":
                self._provision_catalog_package(proposed, approval, merged_config, architect_job_id, result)
            elif proposed.action == "create_builtin":
                self._provision_builtin(proposed, merged_config, architect_job_id, result)
            elif proposed.action == "create_artifact":
                self._provision_artifact(proposed, architect_job_id, result)
            elif proposed.action == "create_http_api":
                self._provision_http_api(proposed, approval, merged_config, architect_job_id, result)
            elif proposed.action == "create_streamable_http_mcp":
                self._provision_streamable_http_mcp(proposed, approval, merged_config, architect_job_id, result)

        return result

    def _provision_catalog_package(
        self,
        proposed: ProposedToolCreation,
        approval: ApprovedToolCreation,
        merged_config: dict[str, Any],
        architect_job_id: str | None,
        result: ProvisioningResult,
    ) -> None:
        pkg_id = proposed.catalog_package_id or ""
        pkg = next((item for item in TOOL_PACKAGES if item["id"] == pkg_id), None)
        if pkg is None or pkg.get("status") not in {ToolPackageStatus.READY, ToolPackageStatus.SETUP_REQUIRED}:
            raise RunRequestError(
                "ARCHITECT_TOOL_UNSAFE",
                f"Catalog package '{pkg_id}' is not eligible for automated installation.",
                status_code=400,
            )

        # Managed pinned MCP packages & artifact-output: one-click install
        if pkg_id in MANAGED_MCP_PACKAGES or pkg_id == "artifact-output":
            try:
                setup = ToolPackageSetupRequest(
                    name=_unique_tool_name(self._db, proposed.name),
                    description=proposed.description or pkg["description"],
                )
                created_resp = self._catalog.create(pkg_id, setup)
                tool_id = created_resp.tool.id
                self._stamp_metadata(tool_id, proposed, architect_job_id)
                result.created_tool_ids.append(tool_id)
                if created_resp.tool.status.value == "connected":
                    self._bind_targets(result, proposed, tool_id)
                else:
                    result.needs_setup_tool_ids.append(tool_id)
            except Exception as error:
                result.failed_items.append({
                    "proposal_tool_id": proposed.proposal_tool_id,
                    "name": proposed.name,
                    "reason": ToolService._safe_error(error, "Catalog package installation failed"),
                })
                result.warnings.append(f"Could not install catalog package '{pkg_id}'.")
            return

        # Setup-required catalog packages (web-api-request, generic-mcp-http, github-account-api)
        url = merged_config.get("url")
        if pkg_id in {"web-api-request", "generic-mcp-http"}:
            if not isinstance(url, str) or not url.strip():
                result.warnings.append(
                    f"Tool '{proposed.name}' ({pkg_id}) requires an endpoint URL; configure it in Tools & MCP."
                )
                result.failed_items.append({
                    "proposal_tool_id": proposed.proposal_tool_id,
                    "name": proposed.name,
                    "reason": "Endpoint URL required before creating tool.",
                })
                return
            try:
                validate_outbound_url(url, require_https=True, require_dns=False, label="Proposed Tool URL")
            except ValueError as error:
                raise RunRequestError("ARCHITECT_TOOL_UNSAFE", str(error), status_code=400) from error

        requires_secret = proposed.requires_secret or pkg_id == "github-account-api" or _contains_secret_placeholder(merged_config)
        if requires_secret and not approval.secret_id:
            # Save tool as not_configured when we have enough valid config (URL present or github-account-api)
            fallback_cfg = dict(merged_config)
            fallback_cfg["catalog_package_id"] = pkg_id
            fallback_cfg["auto_created"] = True
            fallback_cfg["risk_level"] = proposed.risk_level
            if architect_job_id:
                fallback_cfg["created_by_architect_job_id"] = architect_job_id
            if pkg_id == "github-account-api":
                fallback_cfg.setdefault("url", "https://api.github.com/user")
                fallback_cfg.setdefault("method", "GET")
                fallback_cfg.setdefault("headers", {"Authorization": "Bearer {{secret}}", "Accept": "application/vnd.github+json"})
                fallback_cfg.setdefault("input_schema", {"type": "object", "properties": {}})
                fallback_cfg.setdefault("timeout", 30)
                ttype, transport = ToolType.HTTP_API, None
            elif pkg_id == "generic-mcp-http":
                fallback_cfg.setdefault("headers", {"Authorization": "Bearer {{secret}}"})
                fallback_cfg.setdefault("timeout", 30)
                ttype, transport = ToolType.MCP, MCPTransportType.STREAMABLE_HTTP
            else:
                fallback_cfg.setdefault("method", "GET")
                fallback_cfg.setdefault("headers", {"Authorization": "Bearer {{secret}}"})
                fallback_cfg.setdefault("input_schema", {"type": "object", "properties": {}})
                fallback_cfg.setdefault("timeout", 30)
                ttype, transport = ToolType.HTTP_API, None
            created = self._tools.create(ToolCreate(
                name=_unique_tool_name(self._db, proposed.name),
                tool_type=ttype,
                description=proposed.description or pkg["description"],
                enabled=True,
                secret_id=None,
                transport_type=transport,
                configuration=fallback_cfg,
            ))
            result.created_tool_ids.append(created.id)
            result.needs_setup_tool_ids.append(created.id)
            result.warnings.append(
                f"Saved '{created.name}' as not_configured because a Secret is required before testing and binding."
            )
            return

        auth_mode = str(merged_config.get("auth_mode") or ("bearer" if approval.secret_id else "none"))
        try:
            setup = ToolPackageSetupRequest(
                name=_unique_tool_name(self._db, proposed.name),
                description=proposed.description or pkg["description"],
                secret_id=approval.secret_id,
                url=url if pkg_id != "github-account-api" else None,
                method=str(merged_config.get("method", "GET")).upper() if pkg_id == "web-api-request" else "GET",
                auth_mode=auth_mode,  # type: ignore[arg-type]
                request_schema=merged_config.get("input_schema") if pkg_id == "web-api-request" and isinstance(merged_config.get("input_schema"), dict) else {"type": "object", "properties": {}},
                test_arguments=merged_config.get("test_arguments") if pkg_id == "web-api-request" and isinstance(merged_config.get("test_arguments"), dict) else {},
                timeout=int(merged_config.get("timeout", 30)),
            )
            created_resp = self._catalog.create(pkg_id, setup)
            tool_id = created_resp.tool.id
            self._stamp_metadata(tool_id, proposed, architect_job_id)
            result.created_tool_ids.append(tool_id)
            if pkg_id == "generic-mcp-http":
                self._tools.discover(tool_id)
                if self._select_all_mcp_tools(tool_id):
                    self._bind_targets(result, proposed, tool_id)
                else:
                    result.needs_setup_tool_ids.append(tool_id)
            elif created_resp.tool.status.value == "connected":
                self._bind_targets(result, proposed, tool_id)
            else:
                result.needs_setup_tool_ids.append(tool_id)
        except Exception as error:
            result.failed_items.append({
                "proposal_tool_id": proposed.proposal_tool_id,
                "name": proposed.name,
                "reason": ToolService._safe_error(error, "Catalog tool setup failed"),
            })
            result.warnings.append(f"Tool '{proposed.name}' failed connection verification.")

    def _provision_builtin(
        self,
        proposed: ProposedToolCreation,
        merged_config: dict[str, Any],
        architect_job_id: str | None,
        result: ProvisioningResult,
    ) -> None:
        kind = str(merged_config.get("builtin_kind") or "").strip()
        if kind not in BUILTIN_SPECS:
            raise RunRequestError(
                "ARCHITECT_TOOL_INVALID",
                f"Unsupported built-in tool kind: {kind}",
                status_code=400,
            )
        cfg = {
            **merged_config,
            "builtin_kind": kind,
            "auto_created": True,
            "risk_level": "read_only",
            **({"created_by_architect_job_id": architect_job_id} if architect_job_id else {}),
        }
        created = self._tools.create(ToolCreate(
            name=_unique_tool_name(self._db, proposed.name),
            tool_type=ToolType.BUILTIN,
            description=proposed.description or str(BUILTIN_SPECS[kind]["description"]),
            enabled=True,
            configuration=cfg,
        ))
        result.created_tool_ids.append(created.id)
        tested = self._tools.test(created.id)
        if tested.tool.status.value == "connected":
            self._bind_targets(result, proposed, created.id)
        else:
            result.failed_items.append({
                "proposal_tool_id": proposed.proposal_tool_id,
                "name": created.name,
                "reason": tested.message,
            })

    def _provision_artifact(
        self,
        proposed: ProposedToolCreation,
        architect_job_id: str | None,
        result: ProvisioningResult,
    ) -> None:
        cfg = {
            "auto_created": True,
            "risk_level": "read_only",
            **({"created_by_architect_job_id": architect_job_id} if architect_job_id else {}),
        }
        created = self._tools.create(ToolCreate(
            name=_unique_tool_name(self._db, proposed.name),
            tool_type=ToolType.ARTIFACT,
            description=proposed.description or "Create and update run-scoped artifacts.",
            enabled=True,
            configuration=cfg,
        ))
        result.created_tool_ids.append(created.id)
        tested = self._tools.test(created.id)
        if tested.tool.status.value == "connected":
            self._bind_targets(result, proposed, created.id)
        else:
            result.failed_items.append({
                "proposal_tool_id": proposed.proposal_tool_id,
                "name": created.name,
                "reason": tested.message,
            })

    def _provision_http_api(
        self,
        proposed: ProposedToolCreation,
        approval: ApprovedToolCreation,
        merged_config: dict[str, Any],
        architect_job_id: str | None,
        result: ProvisioningResult,
    ) -> None:
        url = merged_config.get("url")
        if not isinstance(url, str) or not url.strip():
            raise RunRequestError("ARCHITECT_TOOL_INVALID", "HTTP API tool requires a valid HTTPS URL.", status_code=400)
        try:
            validate_outbound_url(url, require_https=True, require_dns=False, label="HTTP Tool URL")
        except ValueError as error:
            raise RunRequestError("ARCHITECT_TOOL_UNSAFE", str(error), status_code=400) from error

        cfg = {
            "method": str(merged_config.get("method", "GET")).upper(),
            "url": url.strip(),
            "headers": dict(merged_config.get("headers") or {}),
            "query": dict(merged_config.get("query") or {}),
            "input_schema": dict(merged_config.get("input_schema") or {"type": "object", "properties": {}}),
            "output_handling": str(merged_config.get("output_handling") or "json"),
            "timeout": merged_config.get("timeout", 30),
            "test_arguments": dict(merged_config.get("test_arguments") or {}),
            "auto_created": True,
            "risk_level": proposed.risk_level,
            **({"created_by_architect_job_id": architect_job_id} if architect_job_id else {}),
            **({"source_url": proposed.source_url or url.strip()}),
        }
        needs_secret = proposed.requires_secret or _contains_secret_placeholder(cfg)
        created = self._tools.create(ToolCreate(
            name=_unique_tool_name(self._db, proposed.name),
            tool_type=ToolType.HTTP_API,
            description=proposed.description,
            enabled=True,
            secret_id=approval.secret_id,
            configuration=cfg,
        ))
        result.created_tool_ids.append(created.id)
        if needs_secret and not approval.secret_id:
            result.needs_setup_tool_ids.append(created.id)
            result.warnings.append(
                f"Saved HTTP API tool '{created.name}' as not_configured; attach a Secret to connect and bind."
            )
            return
        tested = self._tools.test(created.id)
        if tested.tool.status.value == "connected":
            self._bind_targets(result, proposed, created.id)
        else:
            result.failed_items.append({
                "proposal_tool_id": proposed.proposal_tool_id,
                "name": created.name,
                "reason": tested.message,
            })
            result.warnings.append(f"Created HTTP API tool '{created.name}', but connection test failed: {tested.message}")

    def _provision_streamable_http_mcp(
        self,
        proposed: ProposedToolCreation,
        approval: ApprovedToolCreation,
        merged_config: dict[str, Any],
        architect_job_id: str | None,
        result: ProvisioningResult,
    ) -> None:
        url = merged_config.get("url")
        if not isinstance(url, str) or not url.strip():
            raise RunRequestError("ARCHITECT_TOOL_INVALID", "MCP Streamable HTTP tool requires a valid HTTPS URL.", status_code=400)
        try:
            validate_outbound_url(url, require_https=True, require_dns=False, label="MCP Endpoint URL")
        except ValueError as error:
            raise RunRequestError("ARCHITECT_TOOL_UNSAFE", str(error), status_code=400) from error

        cfg = {
            "url": url.strip(),
            "headers": dict(merged_config.get("headers") or {}),
            "timeout": merged_config.get("timeout", 30),
            "auto_created": True,
            "risk_level": proposed.risk_level,
            **({"created_by_architect_job_id": architect_job_id} if architect_job_id else {}),
            **({"source_url": proposed.source_url or url.strip()}),
        }
        needs_secret = proposed.requires_secret or _contains_secret_placeholder(cfg)
        created = self._tools.create(ToolCreate(
            name=_unique_tool_name(self._db, proposed.name),
            tool_type=ToolType.MCP,
            transport_type=MCPTransportType.STREAMABLE_HTTP,
            description=proposed.description,
            enabled=True,
            secret_id=approval.secret_id,
            configuration=cfg,
        ))
        result.created_tool_ids.append(created.id)
        if needs_secret and not approval.secret_id:
            result.needs_setup_tool_ids.append(created.id)
            result.warnings.append(
                f"Saved MCP server '{created.name}' as not_configured; attach a Secret to discover and bind."
            )
            return
        try:
            self._tools.discover(created.id)
            selected_ok = self._select_all_mcp_tools(created.id)
            refreshed = self._db.get(ToolConnection, created.id)
            if refreshed and refreshed.status == "connected" and selected_ok:
                self._bind_targets(result, proposed, created.id)
            else:
                result.failed_items.append({
                    "proposal_tool_id": proposed.proposal_tool_id,
                    "name": created.name,
                    "reason": "MCP server discovered no selectable tools.",
                })
        except Exception as error:
            result.failed_items.append({
                "proposal_tool_id": proposed.proposal_tool_id,
                "name": created.name,
                "reason": ToolService._safe_error(error, "MCP discovery failed"),
            })
            result.warnings.append(f"Created MCP server '{created.name}', but discovery failed.")
