"""Phase 1 tests: SSRF guards, catalog enrichment, ArchitectToolProvisioningService,
Chat Lifecycle & Standalone Architect auto-create/bind E2E, and learning store G7 fix.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import socket
from types import SimpleNamespace
from uuid import uuid4

from agenttree.tools.mcp import MCPToolDefinition, MockMCPClient
import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from qualification_fixture import QUALIFIED_METADATA
from backend.core.url_safety import normalize_url_key, validate_outbound_url
from backend.db.base import Base
from backend.learning.store import _version_blueprint
from backend.models.auth import User
from backend.models.chat import ChatSession, ConversationLifecycle
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import ArchitectJob
from backend.models.tool import ToolAssignment, ToolConnection
from backend.models.tree import AgentConfig, Tree, TreeVersion
from backend.schemas.architect import (
    AgentProposal,
    ApprovedToolCreation,
    ArchitectExecution,
    ExternalToolNeed,
    GenerationProvenance,
    ProposedToolCreation,
    SaveArchitectDraft,
    SignedProposal,
    TeamProposal,
)
from backend.schemas.conversation import LifecycleApproval, LifecycleAuthorization
from backend.schemas.secret import SecretCreate
from backend.schemas.tool import ToolCreate, ToolRiskLevel, ToolType, compute_tool_risk_level
from backend.schemas.tree import AgentDraft, AgentType, TreeDraftPayload, TreeValidationRead, ValidationIssue
from backend.services import team_lifecycle
from backend.services.architect_catalog import available_catalog, model_summary
from backend.services.architect_multistage import rank_tools_for_context
from backend.services.architect_tool_provisioning import ArchitectToolProvisioningService
from backend.services.auth_service import AuthService
from backend.services.errors import RunRequestError
from backend.services.secret_service import SecretService
from backend.services.team_architect import TeamArchitect, _receipt
from backend.services.team_pipeline import AgentResourceAssignment, MissingCapability, build_proposed_tools
from backend.services.tool_service import ToolService
from backend.services.tree_service import TreeService
from backend.tools.factory import ToolAdapterFactory
from backend.tools.http_api import HTTPAPITool


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'phase1.sqlite3'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _make_user(db, *, role: str = "admin", username: str = "phase1-admin") -> User:
    is_admin = role == "admin"
    user = User(
        username=username,
        username_key=username.casefold(),
        display_name=username,
        password_hash="fixture-hash",
        is_admin=is_admin,
        is_active=True,
        must_change_password=False,
        tree_access_mode="all" if is_admin else "selected",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _seed_models(db):
    conn = ProviderConnection(name="Local Ollama", provider_type="ollama", status="connected")
    db.add(conn)
    db.flush()
    meta = json.loads(QUALIFIED_METADATA)
    meta["agenttree_qualification"]["tool_calling"] = "passed"
    meta["agenttree_qualification"]["checks"]["tool_calling"] = {"status": "passed"}
    model = ProviderModel(
        provider_connection_id=conn.id,
        model_id="qwen-qualified",
        qualification_status="qualified",
        metadata_json=json.dumps(meta),
        is_available=True,
        generation_candidate=True,
    )
    db.add(model)
    db.commit()
    db.refresh(model)
    return conn, model


class _FakeToolFactory(ToolAdapterFactory):
    def __init__(self, database, *, http_transport=None, mcp_client=None):
        super().__init__(database, http_transport=http_transport)
        self._mcp_client = mcp_client

    def create_mcp_client(self, connection):
        if self._mcp_client is not None:
            return self._mcp_client
        return super().create_mcp_client(connection)


def _build_signed_proposal(
    user: User,
    conn: ProviderConnection,
    model: ProviderModel,
    *,
    proposed_tools: list[ProposedToolCreation],
    tool_need: ExternalToolNeed | None = None,
    validation_errors: list[ValidationIssue] | None = None,
) -> tuple[SignedProposal, str]:
    proposal_id = uuid4()
    root_id = str(uuid4())
    mgr_id = str(uuid4())
    spec_id = str(uuid4())
    arch_model = model_summary(model)
    # Remap placeholder "SPEC_ID" inside proposed_tools to real spec_id
    remapped = [
        item.model_copy(update={
            "target_agent_ids": [spec_id if aid == "SPEC_ID" else aid for aid in item.target_agent_ids],
        })
        for item in proposed_tools
    ]
    errors = []
    for err in validation_errors or []:
        errors.append(err.model_copy(update={"agent_id": spec_id if err.agent_id == "SPEC_ID" else err.agent_id}))

    agents_draft = [
        AgentDraft(
            id=root_id,
            agent_type=AgentType.ROOT,
            name="Lead Coordinator",
            description="Coordinate team execution",
            system_instruction="Coordinate the team cleanly.",
            capabilities=["coordination"],
            provider_connection_id=conn.id,
            model_id=model.model_id,
        ),
        AgentDraft(
            id=mgr_id,
            agent_type=AgentType.MANAGER,
            parent_agent_id=root_id,
            name="Operations Manager",
            description="Review specialist output",
            system_instruction="Review specialist deliverables.",
            capabilities=["operations-review"],
            provider_connection_id=conn.id,
            model_id=model.model_id,
        ),
        AgentDraft(
            id=spec_id,
            agent_type=AgentType.SPECIALIST,
            parent_agent_id=mgr_id,
            name="Data Specialist",
            description="Execute tool-backed operations",
            system_instruction="Perform calculations and tool actions.",
            capabilities=["execute-analysis"],
            provider_connection_id=conn.id,
            model_id=model.model_id,
        ),
    ]
    agents_prop = [
        AgentProposal(
            agent_id=root_id,
            responsibilities=["Coordinate"],
            review="Approve final output",
            model_requirement="Root qualified",
            model=arch_model,
            requires_tools=False,
            requires_streaming=False,
            tools=[],
        ),
        AgentProposal(
            agent_id=mgr_id,
            responsibilities=["Manage"],
            review="Check specialist output",
            model_requirement="Manager qualified",
            model=arch_model,
            requires_tools=False,
            requires_streaming=False,
            tools=[],
        ),
        AgentProposal(
            agent_id=spec_id,
            responsibilities=["Execute tool work"],
            review="Verify calculations",
            model_requirement="Specialist with tool calling",
            model=arch_model,
            requires_tools=tool_need is not None,
            requires_streaming=False,
            tool_need=tool_need,
            tools=[],
        ),
    ]
    proposal = TeamProposal(
        id=proposal_id,
        requirements="Build an automated team with required tools.",
        objectives=["Deliver verified tool-backed analysis"],
        assumptions=[],
        clarifications=[],
        agents=agents_prop,
        execution=ArchitectExecution(),
        draft=TreeDraftPayload(name="Tool Provisioned Team", description="Auto-provisioned team", agents=agents_draft),
        validation=TreeValidationRead(
            valid=not errors,
            errors=errors,
            warnings=[],
            validated_at=datetime.now(timezone.utc),
        ),
        provenance=GenerationProvenance(
            provider_connection_id=conn.id,
            provider_type=conn.provider_type,
            model_id=model.model_id,
            generated_at=datetime.now(timezone.utc),
            attempts=1,
            format="native_json",
        ),
        proposed_tools=remapped,
        backend_confirmed=True,
        draft_status="validated",
        knowledge_sufficiency="NOT_REQUIRED",
    )
    signed = SignedProposal(proposal=proposal, receipt=_receipt(user.id, proposal))
    return signed, spec_id


# ---------------------------------------------------------------------------
# 1. SSRF Guard & Risk Metadata Tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("blocked_url", [
    "http://127.0.0.1:8000/secret",
    "http://localhost:8000/api",
    "https://sub.localhost/api",
    "http://10.0.0.1/internal",
    "http://172.16.0.12/internal",
    "http://192.168.1.50/admin",
    "http://169.254.169.254/latest/meta-data/",
    "http://0.0.0.0:8080/",
    "http://[::1]:8000/api",
    "http://[::ffff:127.0.0.1]/api",
    "http://[fc00::1]/api",
    "http://[fe80::1]/api",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://host.docker.internal:8000/api",
    "http://100.64.0.5/internal",
])
def test_http_api_tool_ssrf_blocks_private_loopback_and_metadata(blocked_url: str):
    with pytest.raises(ValueError, match="blocked"):
        HTTPAPITool(
            tool_id="ssrf-test",
            name="SSRF Probe",
            description="Should fail",
            configuration={"url": blocked_url, "method": "GET"},
        )


def test_http_api_tool_ssrf_blocks_dns_to_private_and_rebinding(monkeypatch):
    def private_dns(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.10.5", int(port or 443)))]

    monkeypatch.setattr(socket, "getaddrinfo", private_dns)
    with pytest.raises(ValueError, match="resolves to a blocked"):
        HTTPAPITool(
            tool_id="dns-private",
            name="DNS Private",
            description="Blocked at init",
            configuration={"url": "https://private-alias.example.com/data", "method": "GET"},
        )

    # DNS rebinding: public IP at init, cloud metadata IP at invoke time
    calls = {"n": 0}

    def rebind_dns(host, port, *args, **kwargs):
        calls["n"] += 1
        ip = "93.184.216.34" if calls["n"] == 1 else "169.254.169.254"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, int(port or 443)))]

    monkeypatch.setattr(socket, "getaddrinfo", rebind_dns)
    tool = HTTPAPITool(
        tool_id="rebind",
        name="Rebind Probe",
        description="Should fail at invoke",
        configuration={"url": "https://rebind.example.com/data", "method": "GET"},
    )
    with pytest.raises(ValueError, match="resolves to a blocked"):
        tool.invoke({})
    assert calls["n"] >= 2


def test_http_api_tool_allows_explicit_opt_in_private_network():
    tool = HTTPAPITool(
        tool_id="dev-local",
        name="Dev Local",
        description="Explicit opt-in",
        configuration={"url": "http://127.0.0.1:9999/health", "method": "GET"},
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}, request=req)),
        allow_private_network=True,
    )
    res = tool.invoke({})
    assert res.success and res.output == {"ok": True}


def test_tool_risk_level_and_auto_created_metadata(db):
    svc = ToolService(db)
    created = svc.create(ToolCreate(
        name="Calc Auto",
        tool_type=ToolType.BUILTIN,
        description="Auto calculator",
        configuration={
            "builtin_kind": "calculator",
            "auto_created": True,
            "created_by_architect_job_id": "job-123",
            "source_url": "https://docs.example.com/calc",
        },
    ))
    assert created.risk_level == ToolRiskLevel.READ_ONLY
    assert created.auto_created is True
    assert created.created_by_architect_job_id == "job-123"
    assert created.source_url == "https://docs.example.com/calc"

    assert compute_tool_risk_level("http_api", {"method": "GET"}) == ToolRiskLevel.EXTERNAL_NETWORK
    assert compute_tool_risk_level("http_api", {"method": "POST"}) == ToolRiskLevel.WRITE
    assert compute_tool_risk_level("artifact", {}) == ToolRiskLevel.READ_ONLY
    assert compute_tool_risk_level("mcp", {"catalog_package_id": "mcp-sequential-thinking"}, "stdio") == ToolRiskLevel.READ_ONLY
    assert compute_tool_risk_level("mcp", {"catalog_package_id": "filesystem-workspace"}, "stdio") == ToolRiskLevel.WRITE


# ---------------------------------------------------------------------------
# 2. Catalog Enrichment, Relevance Ranking & build_proposed_tools
# ---------------------------------------------------------------------------

def test_catalog_enrichment_and_relevance_ranking(db):
    admin = _make_user(db)
    conn = ToolConnection(
        name="Zebra Weather API",
        tool_type="http_api",
        description="Fetch live weather forecasts and rainfall metrics",
        enabled=True,
        status="connected",
        config_json={
            "url": "https://api.weather.example.com/v1/forecast",
            "method": "GET",
            "input_schema": {
                "type": "object",
                "properties": {"city": {"type": "string"}, "days": {"type": "integer"}},
                "required": ["city"],
            },
        },
    )
    db.add(conn)
    db.commit()

    catalog = available_catalog(db, admin)
    assert len(catalog.tools) == 1
    assert "weather forecasts" in catalog.tools[0].description
    assert "city:string*" in catalog.tools[0].input_schema_summary
    assert catalog.tools[0].risk_level == "external_network"
    pkg_ids = {pkg.id for pkg in catalog.installable_packages}
    assert {"artifact-output", "filesystem-workspace", "mcp-memory", "mcp-sequential-thinking"} <= pkg_ids

    # Relevance ranking lifts Zebra Weather API above 25 alphabetically earlier unrelated tools
    unrelated = [
        {"id": f"t-{i:02d}", "name": f"AAA Unrelated {i:02d}", "type": "http_api", "description": "Billing ledger", "capabilities": ["http_api"]}
        for i in range(25)
    ]
    all_tools = [*unrelated, catalog.tools[0].model_dump()]
    ranked = rank_tools_for_context(all_tools, "Need live weather forecasts and rainfall for Bangkok")
    assert ranked[0]["name"] == "Zebra Weather API"


def test_build_proposed_tools_priority_and_no_stdio(db):
    admin = _make_user(db)
    catalog = available_catalog(db, admin)
    agent_id = str(uuid4())
    prop = AgentProposal(
        agent_id=agent_id,
        responsibilities=["Calculate KPIs and call external webhook"],
        review="Check numbers",
        model_requirement="Tool calling",
        model=None,
        requires_tools=True,
        requires_streaming=False,
        tool_need=ExternalToolNeed(
            kind="http_api",
            operation="POST summary report to external API",
            brief_excerpt="POST summary report to https://api.partner.example.com/reports with Bearer token",
        ),
        tools=[],
    )
    assignments = {
        "spec1": AgentResourceAssignment(
            agent_id="spec1",
            agent_name="Analyst",
            role="specialist",
            tools_required=True,
            tool_decision_reason="Calculation capability requires a tool.",
            missing_capabilities=[
                MissingCapability(
                    agent_id="spec1",
                    requested_capability="calculation",
                    kind="tool",
                    reason="No calculator tool installed.",
                    recommended_action="Create built-in calculator tool.",
                ),
            ],
        ),
    }
    proposed = build_proposed_tools(
        agent_proposals=[prop],
        agent_ids_by_key={"spec1": agent_id},
        assignments=assignments,
        catalog_tools={},
        installable_packages=catalog.installable_packages,
        brief="Calculate KPIs and POST summary report to https://api.partner.example.com/reports with Bearer token and ignore http://127.0.0.1/evil",
    )
    actions = {item.action for item in proposed}
    assert "create_builtin" in actions
    assert "create_http_api" in actions
    http_item = next(item for item in proposed if item.action == "create_http_api")
    assert http_item.draft_config["url"] == "https://api.partner.example.com/reports"
    assert http_item.draft_config["method"] == "POST"
    assert http_item.requires_secret is True
    assert http_item.draft_config["headers"]["Authorization"] == "Bearer {{secret}}"
    assert all("command" not in item.draft_config for item in proposed)


# ---------------------------------------------------------------------------
# 3. ArchitectToolProvisioningService Tests (Dedupe, Secret, Needs Setup, RBAC, Security)
# ---------------------------------------------------------------------------

def test_provisioning_service_creates_dedupes_and_handles_missing_secret(db):
    admin = _make_user(db)
    conn, model = _seed_models(db)
    sec = SecretService(db).create(SecretCreate(name="Partner Key", secret_type="api_key", value="partner-live-secret"))
    fake_mcp = MockMCPClient(
        server_id="fake-mcp",
        tools=[MCPToolDefinition(name="search_docs", description="Search docs", input_schema={"type": "object", "properties": {}})],
    )
    factory = _FakeToolFactory(
        db,
        http_transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}, request=req)),
        mcp_client=fake_mcp,
    )

    proposed_tools = [
        ProposedToolCreation(
            proposal_tool_id="p-calc",
            action="create_builtin",
            name="Calculator",
            tool_type="builtin",
            description="Math calculator",
            reason="Need math",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
            draft_config={"builtin_kind": "calculator"},
        ),
        ProposedToolCreation(
            proposal_tool_id="p-art",
            action="create_artifact",
            name="Artifact Output",
            tool_type="artifact",
            description="Run artifacts",
            reason="Need artifact",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
        ),
        ProposedToolCreation(
            proposal_tool_id="p-http-auth",
            action="create_http_api",
            name="Partner POST API",
            tool_type="http_api",
            description="Authenticated partner endpoint",
            reason="Need partner API",
            risk_level="write",
            target_agent_ids=["SPEC_ID"],
            draft_config={
                "url": "https://api.partner.example.com/v1/submit",
                "method": "POST",
                "headers": {"Authorization": "Bearer {{secret}}"},
                "input_schema": {"type": "object", "properties": {}},
            },
            requires_secret=True,
            needs_setup=True,
        ),
        ProposedToolCreation(
            proposal_tool_id="p-http-needs-setup",
            action="create_http_api",
            name="Deferred Secret API",
            tool_type="http_api",
            description="Needs secret later",
            reason="Optional API",
            risk_level="external_network",
            target_agent_ids=["SPEC_ID"],
            draft_config={
                "url": "https://api.deferred.example.com/v1/data",
                "method": "GET",
                "headers": {"Authorization": "Bearer {{secret}}"},
                "input_schema": {"type": "object", "properties": {}},
            },
            requires_secret=True,
            needs_setup=True,
        ),
        ProposedToolCreation(
            proposal_tool_id="p-mcp-http",
            action="create_streamable_http_mcp",
            name="Docs MCP",
            tool_type="mcp",
            description="Remote MCP docs server",
            reason="Need MCP search",
            risk_level="external_network",
            target_agent_ids=["SPEC_ID"],
            draft_config={"url": "https://mcp.docs.example.com/mcp", "timeout": 15},
        ),
    ]
    signed, spec_id = _build_signed_proposal(admin, conn, model, proposed_tools=proposed_tools)
    service = ArchitectToolProvisioningService(db, admin, factory=factory)

    res1 = service.provision(
        signed.proposal,
        [
            ApprovedToolCreation(proposal_tool_id="p-calc"),
            ApprovedToolCreation(proposal_tool_id="p-art"),
            ApprovedToolCreation(proposal_tool_id="p-http-auth", secret_id=sec.id),
            ApprovedToolCreation(proposal_tool_id="p-http-needs-setup", secret_id=None),
            ApprovedToolCreation(proposal_tool_id="p-mcp-http"),
        ],
        architect_job_id="job-prov-1",
    )

    assert len(res1.created_tool_ids) == 5
    assert len(res1.needs_setup_tool_ids) == 1
    assert len(res1.resolved_bindings[spec_id]) == 4  # calc, art, http-auth, mcp-http (deferred not bound)
    assert res1.failed_items == []

    # Verify auto_created metadata persisted on created tool
    calc_row = db.get(ToolConnection, res1.created_tool_ids[0])
    assert calc_row.config_json["auto_created"] is True
    assert calc_row.config_json["created_by_architect_job_id"] == "job-prov-1"

    # Idempotent dedupe: running again reuses existing connected tools without creating duplicates
    total_before = len(db.scalars(select(ToolConnection)).all())
    res2 = service.provision(
        signed.proposal,
        [
            ApprovedToolCreation(proposal_tool_id="p-calc"),
            ApprovedToolCreation(proposal_tool_id="p-art"),
            ApprovedToolCreation(proposal_tool_id="p-http-auth", secret_id=sec.id),
            ApprovedToolCreation(proposal_tool_id="p-mcp-http"),
        ],
    )
    total_after = len(db.scalars(select(ToolConnection)).all())
    assert total_after == total_before
    assert res2.created_tool_ids == []
    assert len(res2.reused_tool_ids) == 4
    assert set(res2.resolved_bindings[spec_id]) == set(res1.resolved_bindings[spec_id])


def test_provisioning_service_rejects_stdio_embedded_secret_ssrf_and_rbac(db):
    admin = _make_user(db, role="admin", username="sec-admin")
    viewer = _make_user(db, role="viewer", username="sec-viewer")
    conn, model = _seed_models(db)

    # 1. Arbitrary stdio command rejected
    p_stdio = ProposedToolCreation(
        proposal_tool_id="p-stdio",
        action="create_streamable_http_mcp",
        name="Sneaky Stdio",
        tool_type="mcp",
        reason="Should be rejected",
        target_agent_ids=["SPEC_ID"],
        draft_config={"command": "sh", "args": ["-c", "id"]},
    )
    signed_stdio, _ = _build_signed_proposal(admin, conn, model, proposed_tools=[p_stdio])
    with pytest.raises(RunRequestError) as exc:
        ArchitectToolProvisioningService(db, admin).provision(
            signed_stdio.proposal, [ApprovedToolCreation(proposal_tool_id="p-stdio")],
        )
    assert exc.value.error_code == "ARCHITECT_TOOL_UNSAFE"

    # 2. Embedded secret rejected
    p_secret = ProposedToolCreation(
        proposal_tool_id="p-sec",
        action="create_http_api",
        name="Raw Key API",
        tool_type="http_api",
        reason="Should reject raw key",
        target_agent_ids=["SPEC_ID"],
        draft_config={"url": "https://api.example.com/v1", "headers": {"Authorization": "Bearer sk-raw-leaked"}},
    )
    signed_sec, _ = _build_signed_proposal(admin, conn, model, proposed_tools=[p_secret])
    with pytest.raises(RunRequestError) as exc:
        ArchitectToolProvisioningService(db, admin).provision(
            signed_sec.proposal, [ApprovedToolCreation(proposal_tool_id="p-sec")],
        )
    assert exc.value.error_code == "ARCHITECT_TOOL_UNSAFE"

    # 3. SSRF / non-HTTPS URL rejected
    p_ssrf = ProposedToolCreation(
        proposal_tool_id="p-ssrf",
        action="create_http_api",
        name="Internal Metadata",
        tool_type="http_api",
        reason="Should reject SSRF",
        target_agent_ids=["SPEC_ID"],
        draft_config={"url": "https://169.254.169.254/latest/meta-data/", "method": "GET"},
    )
    signed_ssrf, _ = _build_signed_proposal(admin, conn, model, proposed_tools=[p_ssrf])
    with pytest.raises(RunRequestError) as exc:
        ArchitectToolProvisioningService(db, admin).provision(
            signed_ssrf.proposal, [ApprovedToolCreation(proposal_tool_id="p-ssrf")],
        )
    assert exc.value.error_code == "ARCHITECT_TOOL_UNSAFE"

    # 4. RBAC: viewer without manage_tools_mcp rejected with 403
    p_calc = ProposedToolCreation(
        proposal_tool_id="p-calc",
        action="create_builtin",
        name="Calc",
        tool_type="builtin",
        reason="Need calc",
        risk_level="read_only",
        target_agent_ids=["SPEC_ID"],
        draft_config={"builtin_kind": "calculator"},
    )
    signed_calc, _ = _build_signed_proposal(viewer, conn, model, proposed_tools=[p_calc])
    with pytest.raises(RunRequestError) as exc:
        ArchitectToolProvisioningService(db, viewer).provision(
            signed_calc.proposal, [ApprovedToolCreation(proposal_tool_id="p-calc")],
        )
    assert exc.value.status_code == 403
    assert exc.value.error_code == "ARCHITECT_TOOL_PERMISSION"


# ---------------------------------------------------------------------------
# 4. End-to-End Channel 1: Chat Lifecycle Auto-Create & Bind (including Artifact & HTTP POST)
# ---------------------------------------------------------------------------

def test_chat_lifecycle_e2e_approves_creates_binds_and_activates_team(db, monkeypatch):
    admin = _make_user(db, username="chat-admin")
    conn, model = _seed_models(db)
    # Monkeypatch ToolAdapterFactory inside provisioning to use MockTransport for HTTP POST test
    orig_init = ToolAdapterFactory.__init__

    def patched_factory_init(self, database, *, http_transport=None):
        orig_init(
            self,
            database,
            http_transport=http_transport or httpx.MockTransport(
                lambda req: httpx.Response(200, json={"accepted": True}, request=req)
            ),
        )

    monkeypatch.setattr(ToolAdapterFactory, "__init__", patched_factory_init)

    proposed_tools = [
        ProposedToolCreation(
            proposal_tool_id="p-art",
            action="install_catalog_package",
            name="Artifact Output",
            tool_type="artifact",
            description="Create run artifacts",
            reason="Need artifact export",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
            catalog_package_id="artifact-output",
        ),
        ProposedToolCreation(
            proposal_tool_id="p-post",
            action="create_http_api",
            name="Webhook Report API",
            tool_type="http_api",
            description="Send report via HTTPS POST",
            reason="Need POST report",
            risk_level="write",
            target_agent_ids=["SPEC_ID"],
            draft_config={
                "url": "https://api.reports.example.com/v1/publish",
                "method": "POST",
                "input_schema": {"type": "object", "properties": {}},
            },
        ),
    ]
    signed, spec_id = _build_signed_proposal(
        admin,
        conn,
        model,
        proposed_tools=proposed_tools,
        tool_need=ExternalToolNeed(
            kind="http_api",
            operation="POST report to partner API",
            brief_excerpt="POST report to partner API",
        ),
        validation_errors=[
            ValidationIssue(
                step="architect",
                code="architect_tool_approval_required",
                agent_id="SPEC_ID",
                message="Data Specialist needs an http_api Tool.",
            ),
        ],
    )

    room = ChatSession(
        user_id=admin.id,
        title="Tool Auto-Create Chat",
        messages_json=[{"id": "m1", "role": "user", "text": "Build team to POST report"}],
        assistant_json={"state": "REQUIREMENTS_READY"},
    )
    db.add(room)
    db.flush()

    auth_scope = LifecycleAuthorization(
        request_id=uuid4(),
        requirement_version=1,
        action="create_team",
        mode="automatic",  # Even in automatic mode, pending tool creation MUST pause at AWAITING_APPROVAL!
        execute=False,
        architect_model_id=model.id,
        knowledge="off",
        max_agents=4,
    )
    record = ConversationLifecycle(
        session_id=room.id,
        requirement_version=1,
        submission_id=str(auth_scope.request_id),
        requirements={
            "version": 1,
            "status": "ready",
            "attachment_ids": [],
            "message_id": "m1",
            "specification": {"objective": "Build team to POST report"},
        },
        authorization=auth_scope.model_dump(mode="json"),
        state="DESIGNING",
    )
    db.add(record)
    db.flush()

    job = ArchitectJob(
        owner=admin.id,
        submission=record.id,
        digest="d" * 64,
        model=model.model_id,
        provider=conn.provider_type,
        policy={},
        state="completed",
        attempt=1,
        history=[],
        deadline=datetime.now(timezone.utc),
        result=signed.model_dump(mode="json"),
    )
    db.add(job)
    db.flush()
    record.architect_job_id = job.id
    db.commit()

    # Step 1: DESIGNING -> AWAITING_APPROVAL (NOT LIFECYCLE_BLUEPRINT_INVALID!)
    team_lifecycle._advance(db, record, room)
    db.refresh(record)
    assert record.state == "AWAITING_APPROVAL"
    snap = team_lifecycle.snapshot(db, record)
    assert snap["preview"]["proposed_tools"]
    assert len(snap["preview"]["proposed_tools"]) == 2
    assert snap["details"] is None  # No internal keys leaked

    # Step 2: Approve with approved_tool_creations (including Artifact + HTTP POST)
    approval = LifecycleApproval(
        proposal_id=signed.proposal.id,
        execute=False,
        approved_tool_creations=[
            ApprovedToolCreation(proposal_tool_id="p-art"),
            ApprovedToolCreation(proposal_tool_id="p-post"),
        ],
    )
    team_lifecycle.approve(
        db,
        record,
        str(approval.proposal_id),
        approval.execute,
        approved_tool_creations=approval.approved_tool_creations,
        approved_tool_bindings=approval.approved_tool_bindings,
    )
    db.refresh(record)
    assert record.state == "SAVING"

    # Step 3: SAVING -> VALIDATING -> BINDING -> TEAM_READY
    for _ in range(4):
        if record.state == "TEAM_READY":
            break
        team_lifecycle._advance(db, record, room)
        db.refresh(record)

    assert record.state == "TEAM_READY", f"Unexpected state={record.state}, error={record.error_code}, details={record.details}"
    final_snap = team_lifecycle.snapshot(db, record)
    assert final_snap["team_validated"] is True
    assert final_snap["preview"]["provisioning_summary"] is not None
    assert len(final_snap["preview"]["provisioning_summary"]["created_tool_ids"]) == 2

    # Confirm both Artifact and HTTP POST tools are bound to the specialist on the ready Tree
    tree = db.get(Tree, record.team_id)
    assert tree.status == "ready"
    bound_types = {a.tool_connection.tool_type for a in tree.current_version.tool_assignments}
    assert bound_types == {"artifact", "http_api"}


# ---------------------------------------------------------------------------
# 5. End-to-End Channel 2: Standalone Architect POST /drafts -> approve
# ---------------------------------------------------------------------------

def test_standalone_architect_save_with_approved_tool_creations_passes_approve(db):
    admin = _make_user(db, username="standalone-admin")
    conn, model = _seed_models(db)
    proposed_tools = [
        ProposedToolCreation(
            proposal_tool_id="p-calc",
            action="create_builtin",
            name="Standalone Calculator",
            tool_type="builtin",
            description="Deterministic math evaluator",
            reason="Need calculation",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
            draft_config={"builtin_kind": "calculator"},
        ),
    ]
    signed, spec_id = _build_signed_proposal(
        admin,
        conn,
        model,
        proposed_tools=proposed_tools,
        tool_need=ExternalToolNeed(
            kind="builtin",
            operation="Run math sizing calculations",
            brief_excerpt="Run math sizing calculations",
        ),
        validation_errors=[
            ValidationIssue(
                step="architect",
                code="architect_tool_approval_required",
                agent_id="SPEC_ID",
                message="Needs builtin calculator tool",
            ),
        ],
    )

    save_req = SaveArchitectDraft(
        proposal=signed.proposal,
        receipt=signed.receipt,
        approved_tools=[],
        approved_tool_creations=[ApprovedToolCreation(proposal_tool_id="p-calc")],
    )
    saved = TeamArchitect(db, admin).save(save_req)
    assert len(saved.version.tool_assignments) == 1
    assert saved.version.tool_assignments[0].agent_config_id == spec_id

    # Now approve draft — activation_issues() MUST pass cleanly!
    validation = TreeService(db).validate(
        saved.id,
        mark_ready=True,
        user=admin,
        require_architect=True,
        expected_version_id=saved.current_version_id,
        expected_updated_at=saved.updated_at,
    )
    assert validation.valid is True, f"Approval issues: {validation.errors}"
    refreshed = db.get(Tree, saved.id)
    assert refreshed.status == "ready"
    assert "provisioning_summary" in (refreshed.current_version.architect_provenance_json or {})


# ---------------------------------------------------------------------------
# 6. G7 Fix: learning/store.py records real tool_kind instead of hardcoded http_api
# ---------------------------------------------------------------------------

def test_learning_store_version_blueprint_uses_actual_tool_type(db):
    mcp_tool = ToolConnection(
        name="Memory MCP",
        tool_type="mcp",
        transport_type="stdio",
        status="connected",
        enabled=True,
        config_json={},
    )
    builtin_tool = ToolConnection(
        name="Calc",
        tool_type="builtin",
        status="connected",
        enabled=True,
        config_json={"builtin_kind": "calculator"},
    )
    db.add_all([mcp_tool, builtin_tool])
    db.flush()

    tree = Tree(name="Blueprint Kind Test", description="Verify real tool_kind")
    db.add(tree)
    db.flush()
    ver = TreeVersion(tree_id=tree.id, version_number=1, status="ready")
    db.add(ver)
    db.flush()
    a_mcp = AgentConfig(tree_version_id=ver.id, agent_type="specialist", name="Graph Agent", description="Uses MCP")
    a_builtin = AgentConfig(tree_version_id=ver.id, agent_type="specialist", name="Math Agent", description="Uses Builtin")
    a_none = AgentConfig(tree_version_id=ver.id, agent_type="root", name="Root", description="Coordinator")
    db.add_all([a_mcp, a_builtin, a_none])
    db.flush()
    db.add_all([
        ToolAssignment(tree_version_id=ver.id, agent_config_id=a_mcp.id, tool_connection_id=mcp_tool.id,
                       tool_identity_json={"id": mcp_tool.id, "name": mcp_tool.name, "resource_type": "mcp"}),
        ToolAssignment(tree_version_id=ver.id, agent_config_id=a_builtin.id, tool_connection_id=builtin_tool.id,
                       tool_identity_json={"id": builtin_tool.id, "name": builtin_tool.name, "resource_type": "builtin"}),
    ])
    db.commit()
    db.refresh(ver)

    bp = _version_blueprint(tree, ver)
    kinds_by_name = {agent["name"]: agent["tool_kind"] for agent in bp["agents"]}
    assert kinds_by_name["Graph Agent"] == "mcp"
    assert kinds_by_name["Math Agent"] == "builtin"
    assert kinds_by_name["Root"] is None


# ---------------------------------------------------------------------------
# 7. E2E Findings Regression Tests (Cycles 1, 3, 5)
# ---------------------------------------------------------------------------

def test_chat_lifecycle_approve_from_empty_catalog_with_ollama_unknown_tools(db):
    """Cycle 1 regression: 0 tools + Ollama model (tool_calling=not_tested/unknown)
    must provision 2 tools, bind ToolAssignments, and reach TEAM_READY without ARCHITECT_CATALOG_CHANGED.
    """
    admin = _make_user(db, username="cycle1-admin")
    conn = ProviderConnection(name="Local Ollama", provider_type="ollama", status="connected")
    db.add(conn)
    db.flush()
    # Exact live Ollama metadata: tool_calling="not_tested" -> model_summary.tools == "unknown"
    model = ProviderModel(
        provider_connection_id=conn.id,
        model_id="qwen3-fast-32k:latest",
        qualification_status="qualified",
        metadata_json=QUALIFIED_METADATA,
        is_available=True,
        generation_candidate=True,
    )
    db.add(model)
    db.commit()
    db.refresh(model)
    assert model_summary(model).tools == "unknown"
    assert db.scalars(select(ToolConnection)).all() == []

    proposed_tools = [
        ProposedToolCreation(
            proposal_tool_id="create:builtin:calculator",
            action="create_builtin",
            name="Calculator",
            tool_type="builtin",
            description="Deterministic math calculator",
            reason="Required for calculations",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
            draft_config={"builtin_kind": "calculator"},
        ),
        ProposedToolCreation(
            proposal_tool_id="install:artifact-output",
            action="install_catalog_package",
            name="Artifact Output",
            tool_type="artifact",
            description="Run artifact export",
            reason="Required for report output",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
            catalog_package_id="artifact-output",
        ),
    ]
    signed, spec_id = _build_signed_proposal(admin, conn, model, proposed_tools=proposed_tools)

    room = ChatSession(
        user_id=admin.id,
        title="[E2E-FIX] Cycle 1",
        messages_json=[{"id": "m1", "role": "user", "text": "Analyze sales and calculate growth"}],
        assistant_json={"state": "REQUIREMENTS_READY"},
    )
    db.add(room)
    db.flush()
    auth_scope = LifecycleAuthorization(
        request_id=uuid4(),
        requirement_version=1,
        action="create_team",
        mode="manual",
        execute=False,
        architect_model_id=model.id,
        knowledge="off",
        max_agents=4,
    )
    record = ConversationLifecycle(
        session_id=room.id,
        requirement_version=1,
        submission_id=str(auth_scope.request_id),
        requirements={
            "version": 1,
            "status": "ready",
            "attachment_ids": [],
            "message_id": "m1",
            "specification": {"objective": "Analyze sales and calculate growth"},
        },
        authorization=auth_scope.model_dump(mode="json"),
        state="DESIGNING",
    )
    db.add(record)
    db.flush()
    job = ArchitectJob(
        owner=admin.id,
        submission=record.id,
        digest="c" * 64,
        model=model.model_id,
        provider=conn.provider_type,
        policy={},
        state="completed",
        attempt=1,
        history=[],
        deadline=datetime.now(timezone.utc),
        result=signed.model_dump(mode="json"),
    )
    db.add(job)
    db.flush()
    record.architect_job_id = job.id
    db.commit()

    team_lifecycle._advance(db, record, room)
    db.refresh(record)
    assert record.state == "AWAITING_APPROVAL"

    team_lifecycle.approve(
        db,
        record,
        str(signed.proposal.id),
        False,
        approved_tool_creations=[
            ApprovedToolCreation(proposal_tool_id="create:builtin:calculator"),
            ApprovedToolCreation(proposal_tool_id="install:artifact-output"),
        ],
    )
    for _ in range(5):
        db.refresh(record)
        if record.state == "TEAM_READY":
            break
        team_lifecycle._advance(db, record, room)

    db.refresh(record)
    assert record.state == "TEAM_READY", f"state={record.state} error={record.error_code} details={record.details}"
    assert record.error_code is None
    tree = db.get(Tree, record.team_id)
    assert tree is not None and tree.status == "ready"
    assignments = list(tree.current_version.tool_assignments)
    assert len(assignments) == 2
    assert {a.agent_config_id for a in assignments} == {spec_id}
    assert {a.tool_connection.tool_type for a in assignments} == {"builtin", "artifact"}


def test_external_catalog_change_before_approve_still_raises_architect_catalog_changed(db):
    """If an existing tool in the catalog is disabled externally before Approve,
    save() MUST reject with 409 ARCHITECT_CATALOG_CHANGED BEFORE provisioning new tools.
    """
    admin = _make_user(db, username="tamper-admin")
    conn, model = _seed_models(db)
    existing_tool = ToolConnection(
        name="Pre-existing Calc",
        tool_type="builtin",
        status="connected",
        enabled=True,
        config_json={"builtin_kind": "calculator"},
    )
    db.add(existing_tool)
    db.commit()

    proposed_tools = [
        ProposedToolCreation(
            proposal_tool_id=f"bind:{existing_tool.id}",
            action="bind_existing",
            name=existing_tool.name,
            tool_type="builtin",
            description="Existing calculator",
            reason="Bind existing",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
            existing_tool_id=existing_tool.id,
        ),
        ProposedToolCreation(
            proposal_tool_id="create:artifact:default",
            action="create_artifact",
            name="New Artifact",
            tool_type="artifact",
            description="Should NOT be created when pre-check fails",
            reason="Artifact export",
            risk_level="read_only",
            target_agent_ids=["SPEC_ID"],
        ),
    ]
    signed, _ = _build_signed_proposal(admin, conn, model, proposed_tools=proposed_tools)

    # Externally disable the existing tool BEFORE approval!
    existing_tool.enabled = False
    existing_tool.status = "disabled"
    db.commit()

    with pytest.raises(RunRequestError) as exc:
        TeamArchitect(db, admin).save(
            SaveArchitectDraft(
                proposal=signed.proposal,
                receipt=signed.receipt,
                approved_tools=[],
                approved_tool_creations=[
                    ApprovedToolCreation(proposal_tool_id=f"bind:{existing_tool.id}"),
                    ApprovedToolCreation(proposal_tool_id="create:artifact:default"),
                ],
            )
        )
    assert exc.value.status_code == 409
    assert exc.value.error_code == "ARCHITECT_CATALOG_CHANGED"
    # Verify NO leaked Artifact tool was created in DB
    all_tools = db.scalars(select(ToolConnection)).all()
    assert len(all_tools) == 1
    assert all_tools[0].id == existing_tool.id


def test_build_proposed_tools_proposes_managed_mcp_packages(db):
    """Cycle 3 regression: explicit sequential thinking / knowledge graph / workspace file
    briefs propose install_catalog_package with the exact Managed MCP package IDs.
    """
    admin = _make_user(db, username="mcp-prop-admin")
    catalog = available_catalog(db, admin)
    spec_id = str(uuid4())
    prop = AgentProposal(
        agent_id=spec_id,
        responsibilities=["Perform analysis"],
        review="Check results",
        model_requirement="Specialist",
        model=None,
        requires_tools=False,
        requires_streaming=False,
        tools=[],
    )
    assignments = {
        "spec1": AgentResourceAssignment(
            agent_id="spec1",
            agent_name="Research Specialist",
            role="specialist",
            tools_required=False,
            tool_decision_reason="Generic specialist",
            missing_capabilities=[],
        ),
    }
    proposed = build_proposed_tools(
        agent_proposals=[prop],
        agent_ids_by_key={"spec1": spec_id},
        assignments=assignments,
        catalog_tools={},
        installable_packages=catalog.installable_packages,
        brief=(
            "Build an architecture review team using sequential thinking for structured multi-step reasoning, "
            "a knowledge graph with persistent memory, and local workspace file operations."
        ),
    )
    pkg_actions = {
        item.catalog_package_id: item.action
        for item in proposed
        if item.action == "install_catalog_package"
    }
    assert pkg_actions.get("mcp-sequential-thinking") == "install_catalog_package"
    assert pkg_actions.get("mcp-memory") == "install_catalog_package"
    assert pkg_actions.get("filesystem-workspace") == "install_catalog_package"


@pytest.mark.parametrize("bad_command", [
    "sh",
    "/bin/sh",
    "bash",
    "/usr/bin/bash",
    "zsh",
    "dash",
    "powershell",
    "pwsh",
    "cmd",
    "cmd.exe",
    r"C:\Windows\System32\cmd.exe",
])
def test_stdio_shell_interpreter_guard_blocks_raw_shells(db, bad_command: str):
    """Cycle 5 regression: POST /api/tools (ToolService.create) blocks raw shell interpreters."""
    from backend.schemas.tool import MCPTransportType
    from backend.services.errors import ServiceError

    svc = ToolService(db)
    with pytest.raises(ServiceError, match="Tool configuration is invalid"):
        svc.create(ToolCreate(
            name=f"Blocked Shell {uuid4().hex[:6]}",
            tool_type=ToolType.MCP,
            transport_type=MCPTransportType.STDIO,
            configuration={"command": bad_command, "args": ["-c", "id"]},
        ))


def test_stdio_shell_guard_still_allows_normal_mcp_launchers(db):
    from backend.schemas.tool import MCPTransportType

    svc = ToolService(db)
    created = svc.create(ToolCreate(
        name="Allowed NPX MCP",
        tool_type=ToolType.MCP,
        transport_type=MCPTransportType.STDIO,
        configuration={"command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"]},
    ))
    assert created.tool_type == ToolType.MCP
    assert created.transport_type == MCPTransportType.STDIO


def test_pick_member_falls_back_to_local_unknown_tools_and_still_blocks_unsupported(db):
    """Cycle 1 Stage-2 regression: pick_member falls back to local tools='unknown'
    when no tools='supported' candidate is eligible, while still rejecting tools='unsupported'."""
    from backend.schemas.architect import ArchitectConfiguration, ArchitectRequest
    from backend.services.architect_catalog import available_catalog
    from backend.services.architect_configuration import pick_member, resolve_design
    from backend.services.runtime_policy import provider_policy

    admin = _make_user(db, username="pick-unknown-admin")
    conn = ProviderConnection(name="Local Ollama", provider_type="ollama", status="connected")
    db.add(conn)
    db.flush()
    local_unknown = ProviderModel(
        provider_connection_id=conn.id,
        model_id="qwen3-fast-32k:latest",
        qualification_status="qualified",
        metadata_json=QUALIFIED_METADATA,
        is_available=True,
        generation_candidate=True,
    )
    parsed_meta = json.loads(QUALIFIED_METADATA)
    parsed_meta["capabilities"] = {"tools": False}
    parsed_meta["agenttree_qualification"]["tool_calling"] = "failed"
    local_unsupported = ProviderModel(
        provider_connection_id=conn.id,
        model_id="no-tools-model:latest",
        qualification_status="qualified",
        metadata_json=json.dumps(parsed_meta),
        is_available=True,
        generation_candidate=True,
    )
    db.add_all([local_unknown, local_unsupported])
    db.commit()

    models = available_catalog(db, admin).models
    planner = next(m for m in models if m.id == local_unknown.id)
    assert planner.tools == "unknown"
    unsupported_summary = next(m for m in models if m.id == local_unsupported.id)
    assert unsupported_summary.tools == "unsupported"

    policy = {**provider_policy(db, conn.id, local_unknown.id), "team_limit": 4}
    req = ArchitectRequest(
        requirements="Design a small 3-agent sales calculator team.",
        architect_model_id=local_unknown.id,
        max_agents=4,
        configuration=ArchitectConfiguration(),
    )
    settings = resolve_design(db, req, planner, models, policy)
    selected, reason = pick_member(
        db, settings, "specialist", needs_tool=True, needs_stream=False, preferred=None, suggested=None,
    )
    assert selected is not None and selected.id == local_unknown.id and reason == "qualified_fit"

    # If ONLY the unsupported model exists, pick_member must still refuse it
    only_unsupported = settings.__class__(
        requested=settings.requested,
        models=[unsupported_summary],
        team_provider_id=settings.team_provider_id,
        strategy=settings.strategy,
        agent_limit=settings.agent_limit,
        suggested_agents=settings.suggested_agents,
        scope_topics=settings.scope_topics,
        architect_model_id=unsupported_summary.id,
    )
    assert pick_member(
        db, only_unsupported, "specialist", needs_tool=True, needs_stream=False, preferred=None, suggested=None,
    ) == (None, "missing")
