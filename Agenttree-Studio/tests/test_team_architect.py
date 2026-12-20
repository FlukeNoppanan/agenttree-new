"""Offline Architect acceptance against the real Studio API and Core Run path."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Barrier, Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace

from agenttree.providers import BaseProvider, CerebrasProvider, ProviderCapabilities, ProviderConfig, ProviderResponse
from agenttree.providers.exceptions import (
    ProviderAuthenticationError, ProviderConfigurationError, ProviderInvalidRequestError, ProviderRateLimitError,
    ProviderTimeoutError,
)
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from qualification_fixture import QUALIFIED_METADATA
from backend.db.base import Base
from backend.models.auth import User
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.run import Run
from backend.models.tool import ToolConnection
from backend.models.tree import Tree, TreeVersion
from backend.schemas.architect import ArchitectRequest, SaveArchitectDraft
from backend.schemas.secret import SecretCreate
from backend.services import team_architect
from backend.services.errors import ResourceConflictError, RunRequestError
from backend.services.secret_service import SecretService
from backend.services.tree_service import TreeService
from tests.test_public_api import clients  # noqa: F401


class ScriptedArchitect(BaseProvider):
    def __init__(self, outcomes, *, native=False, config=None):
        super().__init__(config or ProviderConfig("architect-fixture", model="architect-text"))
        self.outcomes = iter(outcomes)
        self.requests = []
        self.native = native

    @property
    def capabilities(self):
        return ProviderCapabilities(structured_output=self.native)

    def generate(self, request):
        self.requests.append(request)
        value = next(self.outcomes)
        if isinstance(value, Exception):
            raise value
        if callable(value):
            value = value(request)
        if isinstance(value, ProviderResponse):
            return value
        return ProviderResponse(content=value if isinstance(value, str) else json.dumps(value),
                                provider=self.name, model=self.config.model)


def seed(database):
    connection = ProviderConnection(name="Local fixture", provider_type="ollama", status="connected")
    database.add(connection)
    database.flush()
    role_model = ProviderModel(provider_connection_id=connection.id, model_id="controller",
                               qualification_status="qualified", metadata_json=QUALIFIED_METADATA)
    planner = ProviderModel(
        provider_connection_id=connection.id, model_id="architect-text", qualification_status="limited",
        metadata_json=json.dumps({"agenttree_qualification": {"version": 1, "generation": "passed",
            "checks": {"structured_output": {"status": "passed"}}}}),
    )
    text_model = ProviderModel(provider_connection_id=connection.id, model_id="text-only", qualification_status="limited")
    off = ProviderModel(provider_connection_id=connection.id, model_id="offline", qualification_status="qualified",
                        is_available=False, metadata_json=QUALIFIED_METADATA)
    tool = ToolConnection(name="Approved read fixture", description="Untrusted description absent from prompt",
                          tool_type="http_api", status="connected", enabled=True,
                          config_json={"fixture_secret": "unused-in-architect"})
    database.add_all([role_model, planner, text_model, off, tool])
    database.commit()
    return SimpleNamespace(connection=connection.id, role=role_model.id, architect=planner.id,
                           text=text_model.id, offline=off.id, tool=tool.id)


def design(domain, areas, *, tool=None, tool_need=None):
    def agent(key, role, name, domain_capability, parent=None):
        return {"key": key, "role": role, "parent": parent, "name": name, "description": f"Handle {domain_capability}",
                "responsibilities": [f"Deliver {domain_capability}"], "review": f"Verify {domain_capability} against the brief",
                "instructions": f"Provide evidence for {domain_capability}. Work within the assigned scope.",
                "capabilities": [domain_capability], "model_requirement": "Qualified for this role", "model_ref": None}
    agents = [agent("root", "root", f"{domain} Lead", "coordination")]
    for index, (management, specialization) in enumerate(areas):
        agents.extend([
            agent(f"manager{index}", "manager", f"{management.title()} Manager", management, "root"),
            agent(f"worker{index}", "specialist", f"{specialization.title()} Specialist", specialization, f"manager{index}"),
        ])
    if tool:
        agents[-1]["tools"] = [{"tool_id": tool, "reason": "Read supporting reference data"}]
    if tool_need:
        agents[-1]["tool_need"] = tool_need
    return {"name": f"{domain} Team", "description": f"Deliver the {domain} work",
            "objectives": [f"Process {domain} requests"], "assumptions": ["Inputs are available"],
            "clarifications": ["Confirm the preferred handoff format"],
            "agents": agents, "execution": {"max_manager_revisions": 1, "max_final_revisions": 1,
                                           "constraints": ["Keep each review bounded"]}}


@pytest.fixture
def architecture(database, monkeypatch):
    model = seed(database)
    user = User(username="architect", username_key="architect", password_hash="unused", is_admin=True)
    database.add(user)
    database.commit()
    request = ArchitectRequest(requirements="Design a team to plan and check document work.",
                               architect_model_id=model.architect, preferred_model_id=model.text)
    return model, user, request


@pytest.mark.parametrize("failure", ["malformed", "duplicate", "parent", "second_root", "tool_scope",
                                    "unknown_tool", "streaming_scope", "team_size", "invalid_capability",
                                    "extra_privileges"])
def test_repair_corrects_only_bounded_design_failures(database, architecture, monkeypatch, failure):
    models, user, request = architecture
    good = design("Documentation", [("review", "summarization")], tool=models.tool)
    bad = deepcopy(good)
    if failure == "malformed":
        bad = "not JSON"
    elif failure == "duplicate":
        bad["agents"][2]["key"] = "root"
    elif failure == "parent":
        bad["agents"][2]["parent"] = "root"
    elif failure == "second_root":
        bad["agents"][2]["role"] = "root"
    elif failure == "tool_scope":
        for agent in bad["agents"]:
            agent["requires_tools"] = True
    elif failure == "unknown_tool":
        bad["agents"][-1]["tools"][0]["tool_id"] = "invented-tool"
    elif failure == "streaming_scope":
        bad["agents"][0]["requires_streaming"] = True
    elif failure == "team_size":
        bad = design("Too many", [("lead", "edit"), ("test", "check")])
        request = request.model_copy(update={"max_agents": 3})
    elif failure == "invalid_capability":
        bad["agents"][2]["capabilities"] = ["!!!"]
    else:
        bad["agents"][0]["permissions"] = ["manage_secrets"]
    provider = ScriptedArchitect([bad, good], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    signed = team_architect.TeamArchitect(database, user).generate(request, Event())
    assert signed.proposal.validation.valid
    assert signed.proposal.provenance.attempts == 2
    assert signed.proposal.provenance.format == "native_json"
    assert signed.proposal.draft.agents[0].model_id == "controller"
    assert signed.proposal.draft.agents[-1].model_id == "text-only"
    assert signed.proposal.clarifications == ["Confirm the preferred handoff format"]
    assert signed.proposal.draft.tool_assignments == []
    assert not signed.proposal.agents[-1].tools[0].can_bind
    assert all(adapter_request.response_format["type"] == "json_schema" for adapter_request in provider.requests)
    assert all(not item.requires_tools for item in signed.proposal.agents)
    assert json.loads(provider.requests[-1].prompt)["validation_feedback"]
    assert "unused-in-architect" not in provider.requests[0].prompt
    assert "Untrusted description" not in provider.requests[0].prompt
    assert database.scalar(select(func.count()).select_from(Tree)) == 0


def test_repair_exhaustion_and_output_limit(database, architecture, monkeypatch):
    _, user, request = architecture
    monkeypatch.setenv("AGENTTREE_ARCHITECT_MAX_OUTPUT_BYTES", "1024")
    monkeypatch.setenv("AGENTTREE_ARCHITECT_REPAIR_LIMIT", "1")
    provider = ScriptedArchitect(["x" * 3300, {"teams": []}])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    with pytest.raises(RunRequestError) as captured:
        team_architect.TeamArchitect(database, user).generate(request, Event())
    assert captured.value.error_code == "ARCHITECT_REPAIR_EXHAUSTED"
    assert len(provider.requests) == 2


def test_full_stack_uses_shared_role_model_and_repairs_unproven_tool_flags(database, architecture, monkeypatch):
    models, user, request = architecture
    good = design("Full Stack", [("delivery", "requirements")])
    for key in ("architecture", "frontend", "backend-qa"):
        extra = deepcopy(good["agents"][-1])
        extra.update(key=key, name=key, capabilities=[key])
        good["agents"].append(extra)
    for agent in good["agents"]:
        agent["model_ref"] = "unauthorized-model"
    bad = deepcopy(good)
    for agent in bad["agents"]:
        agent["requires_tools"] = True
    generator = ScriptedArchitect([bad, good])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    request = request.model_copy(update={"requirements": "Plan full stack delivery, requirements, architecture, frontend, backend and QA as text.",
                                        "preferred_model_id": models.role})
    service = team_architect.TeamArchitect(database, user)
    signed = service.generate(request, Event())
    assert len(signed.proposal.draft.agents) == 6 and signed.proposal.validation.valid
    assert {(agent.provider_connection_id, agent.model_id) for agent in signed.proposal.draft.agents} == {
        (models.connection, "controller"),
    }
    assert all(not agent.requires_tools and not agent.requires_streaming for agent in signed.proposal.agents)
    assert len(generator.requests) == 2
    assert "Required Tool scope" in json.loads(generator.requests[1].prompt)["validation_feedback"]
    assert service.save(SaveArchitectDraft(**signed.model_dump())).status == "draft"


def test_chat_adapter_recovers_from_reasoning_only_truncation(database, architecture, monkeypatch):
    models, user, request = architecture
    provider = CerebrasProvider(ProviderConfig("offline-wire", model="architect-text"), api_key="fixture")
    chosen = design("Documents", [("manage", "extract")])
    calls = []
    def response(_path, payload, **_options):
        calls.append(payload)
        if len(calls) == 1:
            return {"choices": [{"finish_reason": "length", "message": {"reasoning_content": "private synthetic reasoning"}}]}
        return {"choices": [{"finish_reason": "stop", "message": {
            "content": "<think>private synthetic reasoning</think>\n" + json.dumps({"team_design": chosen}),
        }}]}
    monkeypatch.setattr(provider, "_json_request", response)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    signed = team_architect.TeamArchitect(database, user).generate(request, Event())
    assert len(calls) == signed.proposal.provenance.attempts == 2
    assert "truncated" in calls[-1]["messages"][-1]["content"]
    assert "private synthetic reasoning" not in str(signed) + str(calls[-1])
    assert calls[0]["response_format"]["type"] == "json_schema"
    assert "description" in calls[0]["response_format"]["json_schema"]["schema"]["properties"]
    stored = json.loads(database.get(ProviderModel, models.architect).metadata_json)
    assert stored["architect_qualification"]["status"] == "verified"


def test_architect_retries_without_unsupported_native_format(database, architecture, monkeypatch):
    _, user, request = architecture
    provider = ScriptedArchitect([
        ProviderInvalidRequestError("private vendor response", unsupported_parameter="response_format"),
        design("Documents", [("manage", "extract")]),
    ], native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    proposal = team_architect.TeamArchitect(database, user).generate(request, Event()).proposal
    assert proposal.provenance.format == "prompt_json" and provider.requests[1].response_format is None
    assert "private vendor response" not in provider.requests[1].prompt


@pytest.mark.parametrize(("output", "diagnostic"), [
    ("not JSON", "Invalid JSON"),
    ({"unknown-field-with-private-content": []}, "Required fields missing"),
    (ProviderResponse(content="{}", provider="mock", finish_reason="length"), "Output was truncated"),
    ("<think>private synthetic reasoning</think>", "no final JSON"),
])
def test_architect_errors_classify_safe_output_failures(database, architecture, monkeypatch, output, diagnostic):
    models, user, request = architecture
    provider = ScriptedArchitect([output, output])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    with pytest.raises(RunRequestError, match=diagnostic) as error:
        team_architect.TeamArchitect(database, user).generate(request, Event())
    assert error.value.error_code == "ARCHITECT_REPAIR_EXHAUSTED" and len(provider.requests) == 2
    assert "private" not in str(error.value)
    stored = json.loads(database.get(ProviderModel, models.architect).metadata_json)
    assert stored["architect_qualification"]["status"] == "failed"
    assert stored["agenttree_qualification"]["generation"] == "passed"


def test_legacy_generated_draft_can_be_repaired_without_losing_user_edits(clients, monkeypatch):
    admin, anonymous, factory = clients
    with factory() as db:
        models = seed(db)
    generator = ScriptedArchitect([design("Docs", [("manage", "extract")])])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    proposal = admin.post("/api/architect/proposals", json={
        "architect_model_id": models.architect, "requirements": "Create a team to review documents as text.",
    }).json()
    tree = admin.post("/api/architect/drafts", json=proposal).json()
    tree_path = f"/api/trees/{tree['id']}"
    path = f"/api/architect/drafts/{tree['id']}"
    agents = proposal["proposal"]["draft"]["agents"]
    agents[0]["system_instruction"] = "Keep this user-authored instruction."
    agents[0]["provider_connection_id"] = agents[0]["model_id"] = None
    preconditions = {"expected_version_id": tree["current_version_id"], "expected_updated_at": tree["updated_at"]}
    config = {**proposal["proposal"]["draft"], **preconditions}
    edited = admin.put(tree_path + "/version", json=config)
    tree = edited.json()
    root = next(agent for agent in tree["version"]["agents"] if agent["agent_type"] == "root")
    with factory() as db:
        version = db.get(TreeVersion, tree["current_version_id"])
        provenance = deepcopy(version.architect_provenance_json)
        provenance["agent_requirements"][root["id"]]["tools"] = True
        version.architect_provenance_json = provenance
        db.commit()

    assert anonymous.get(path + "/review").status_code == 401
    review = admin.get(path + "/review").json()
    assert not review["valid"]
    assert {"architect_model_incompatible", "architect_tool_approval_required"} <= {e["code"] for e in review["errors"]}
    waiver = {"waive_tool_requirements": [root["id"]], "resolve_missing_models": True}
    assert admin.patch(path, json={**preconditions, **waiver}).status_code == 409
    preconditions["expected_updated_at"] = tree["updated_at"]
    repaired = admin.patch(path, json={**preconditions, **waiver})
    assert repaired.status_code == 200, repaired.text
    updated = repaired.json()
    assert updated["status"] == "draft" and updated["current_version_id"] == tree["current_version_id"]
    updated_root = next(agent for agent in updated["version"]["agents"] if agent["id"] == root["id"])
    assert updated_root["system_instruction"] == root["system_instruction"]
    assert updated_root["model_id"] == "controller" and updated_root["provider_connection_id"] == models.connection
    assert admin.get(path + "/review").json()["valid"]
    preconditions["expected_updated_at"] = updated["updated_at"]
    assert admin.post(path + "/approve", json={**preconditions, "reviewed": True}).json()["valid"]
    monkeypatch.setattr("backend.services.runtime_builder.create_generation_provider",
                        lambda connection, model, credential, provider_name: ScriptedArchitect(
                            [{"delegate": False, "direct_output": "Document review ready"}],
                            config=ProviderConfig(provider_name, model=model)))
    run = admin.post(tree_path + "/test-run", json={"input": {"input": "Summarize the document"}, "execution_mode": "fast"}).json()
    assert run["status"] == "completed", run.get("error_message")


@pytest.mark.parametrize(("failure", "code"), [
    (ProviderAuthenticationError("private vendor detail"), "ARCHITECT_CREDENTIALS"),
    (ProviderRateLimitError("private vendor detail"), "ARCHITECT_RATE_LIMIT"),
    (ProviderTimeoutError("private vendor detail"), "ARCHITECT_TIMEOUT"),
    (ProviderConfigurationError("private vendor detail"), "ARCHITECT_STRUCTURED_UNSUPPORTED"),
])
def test_generation_errors_are_safe_without_repair(database, architecture, monkeypatch, failure, code):
    _, user, request = architecture
    provider = ScriptedArchitect([failure])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    with pytest.raises(RunRequestError) as captured:
        team_architect.TeamArchitect(database, user).generate(request, Event())
    assert captured.value.error_code == code and "private" not in str(captured.value)
    assert len(provider.requests) == 1


def test_architect_cancellation_releases_the_waiter(database, architecture, monkeypatch):
    _, user, request = architecture
    cancelled, release, entered, completed = Event(), Event(), Event(), Event()

    def block(_):
        entered.set()
        release.wait(5)
        completed.set()
        return {}

    def cancel_after_entry():
        assert entered.wait(3)
        cancelled.set()

    provider = ScriptedArchitect([block])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    trigger = Thread(target=cancel_after_entry)
    trigger.start()
    try:
        with pytest.raises(RunRequestError) as captured:
            team_architect.TeamArchitect(database, user).generate(request, cancelled)
        assert captured.value.error_code == "ARCHITECT_CANCELLED"
        assert not completed.is_set()
        assert database.scalar(select(func.count()).select_from(Tree)) == 0
    finally:
        release.set()
        trigger.join(3)
        assert completed.wait(3)


def test_architect_enforces_a_wall_clock_deadline(database, architecture, monkeypatch):
    _, user, request = architecture
    blocked = Event()
    provider = ScriptedArchitect([lambda _: blocked.wait(5)])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    monkeypatch.setenv("AGENTTREE_ARCHITECT_TIMEOUT_SECONDS", "1")
    started = monotonic()
    try:
        with pytest.raises(RunRequestError) as expired:
            team_architect.TeamArchitect(database, user).generate(request, Event())
        assert expired.value.error_code == "ARCHITECT_TIMEOUT"
        assert 0.8 <= monotonic() - started < 4
        assert len(provider.requests) == 1
    finally:
        blocked.set()


def test_unavailable_architect_model_and_incomplete_proposal(database, architecture, monkeypatch):
    models, user, request = architecture
    service = team_architect.TeamArchitect(database, user)
    with pytest.raises(RunRequestError, match="structured-output qualification"):
        service.generate(request.model_copy(update={"architect_model_id": models.text}), Event())
    request = request.model_copy(update={"requirements": "Design a team to fetch records from an HTTP API."})
    provider = ScriptedArchitect([design("Document", [("analysis", "extraction")], tool=models.tool,
        tool_need={"kind": "http_api", "operation": "Fetch records", "brief_excerpt": "fetch records from an HTTP API"})])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    result = service.generate(request, Event())
    assert not result.proposal.validation.valid
    assert result.proposal.draft.agents[-1].model_id == "text-only"
    assert {"architect_model_feature_required", "architect_tool_approval_required"} <= {
        issue.code for issue in result.proposal.validation.errors
    }


def test_catalog_and_receipt_follow_current_user_permissions(clients, monkeypatch):
    admin, member, factory = clients
    with factory() as db:
        models = seed(db)
    user = admin.post("/api/users", json={"username": "architect_member",
        "password": "fixture-password-2026", "permissions": ["manage_trees_agents"],
        "tree_access_mode": "selected", "allowed_tree_ids": []}).json()
    assert member.post("/api/auth/login", json={"username": "architect_member",
        "password": "fixture-password-2026"}).status_code == 200
    assert member.post("/api/auth/change-password", json={"current_password": "fixture-password-2026",
        "new_password": "fixture-replacement-2026"}).status_code == 200
    request = {"requirements": "Organize and review monthly reports.", "architect_model_id": models.architect}
    generator = ScriptedArchitect([design("Reports", [("organization", "reports")])] * 2)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    assert member.get("/api/architect/catalog").json() == {
        "models": [], "tools": [], "can_view_models": False, "can_view_tools": False,
    }
    assert member.post("/api/architect/proposals", json=request).status_code == 403
    assert not generator.requests
    permissions = ["manage_trees_agents", "manage_providers_models"]
    assert admin.put(f"/api/users/{user['id']}", json={"permissions": permissions}).status_code == 200
    catalog = member.get("/api/architect/catalog").json()
    assert catalog["models"] and catalog["tools"] == []
    assert member.post("/api/architect/proposals", json={**request, "requirements": "   "}).status_code == 422
    assert member.post("/api/architect/proposals", json={**request, "max_agents": 13}).status_code == 422
    generated = member.post("/api/architect/proposals", json=request)
    assert generated.status_code == 200, generated.text
    signed = generated.json()
    assert admin.post("/api/architect/drafts", json=signed).status_code == 403
    altered = deepcopy(signed)
    altered["proposal"]["draft"]["agents"][0]["system_instruction"] = "Use a different instruction after review."
    assert member.post("/api/architect/drafts", json=altered).json()["error"]["code"] == "ARCHITECT_RECEIPT_INVALID"
    with factory() as db:
        db.get(ProviderModel, models.architect).is_available = False
        db.commit()
    changed = member.post("/api/architect/drafts", json=signed)
    assert changed.status_code == 409 and changed.json()["error"]["code"] == "ARCHITECT_CATALOG_CHANGED"
    with factory() as db:
        db.get(ProviderModel, models.architect).is_available = True
        db.commit()
    tree = member.post("/api/architect/drafts", json=signed).json()
    assert tree["status"] == "draft"
    assert admin.put(f"/api/users/{user['id']}", json={"allowed_tree_ids": []}).status_code == 200
    review = member.post(f"/api/architect/drafts/{tree['id']}/approve", json={
        "expected_version_id": tree["current_version_id"], "expected_updated_at": tree["updated_at"], "reviewed": True,
    })
    assert review.status_code == 403


def test_required_tool_needs_explicit_selection_and_current_permission(clients, monkeypatch, tmp_path):
    admin, _, factory = clients
    with factory() as db:
        models = seed(db)
        secret = SecretService(db).create(SecretCreate(name="Synthetic", value="fixture-only-credential"))
        connection = db.get(ProviderConnection, models.connection)
        connection.provider_type, connection.secret_id = "openai", secret.id
        role_model = db.get(ProviderModel, models.role)
        role_model.metadata_json = json.dumps({**json.loads(QUALIFIED_METADATA), "capabilities": {"tools": True}})
        tool = db.get(ToolConnection, models.tool)
        tool.tool_type = "artifact"
        db.commit()
    generator = ScriptedArchitect([design("Documents", [("organize", "extract")], tool=models.tool,
        tool_need={"kind":"artifact", "operation":"Save a text artifact", "brief_excerpt":"save a text artifact"})] * 2)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    request = {"requirements": "Organize received documents, extract fields, and save a text artifact.", "architect_model_id": models.architect}
    generated = admin.post("/api/architect/proposals", json=request)
    assert generated.status_code == 200, generated.text
    signed = generated.json()
    specialist = signed["proposal"]["agents"][-1]
    assert specialist["tools"][0]["can_bind"] is True
    assert "unused-in-architect" not in str(generator.requests[0])
    assert "Untrusted description" not in str(generator.requests[0])
    assert "fixture-only-credential" not in str(generator.requests[0])
    assert admin.post("/api/architect/drafts", json={**signed, "approved_tools": [
        {"agent_id": specialist["agent_id"], "tool_id": "unknown"}]}).status_code == 422
    unbound = admin.post("/api/architect/drafts", json=signed).json()
    assert unbound["version"]["tool_assignments"] == []
    review = {"expected_version_id": unbound["current_version_id"], "expected_updated_at": unbound["updated_at"], "reviewed": True}
    rejected = admin.post(f"/api/architect/drafts/{unbound['id']}/approve", json=review)
    assert rejected.status_code == 200 and not rejected.json()["valid"]
    assert "architect_tool_approval_required" in {issue["code"] for issue in rejected.json()["errors"]}

    signed = admin.post("/api/architect/proposals", json=request).json()
    approved = {"agent_id": signed["proposal"]["agents"][-1]["agent_id"], "tool_id": models.tool}
    saved = admin.post("/api/architect/drafts", json={**signed, "approved_tools": [approved]})
    assert saved.status_code == 201, saved.text
    tree = saved.json()
    assert [item["tool_connection_id"] for item in tree["version"]["tool_assignments"]] == [models.tool]
    approval_url = f"/api/architect/drafts/{tree['id']}/approve"
    review = {
        "expected_version_id": tree["current_version_id"], "expected_updated_at": tree["updated_at"], "reviewed": True,
    }
    with factory() as db:
        db.get(ToolConnection, models.tool).enabled = False
        db.commit()
    assert not admin.post(approval_url, json=review).json()["valid"]
    with factory() as db:
        db.get(ToolConnection, models.tool).enabled = True
        db.commit()
    result = admin.post(approval_url, json=review)
    assert result.status_code == 200 and result.json()["valid"], result.text

    body = b"Fixture invoice: 2 paper folders."

    class ArtifactRuntime(BaseProvider):
        @property
        def capabilities(self):
            return ProviderCapabilities(tool_calling=True)

        def generate(self, request):
            strategy = request.metadata.get("strategy")
            decisions = {
                "root_planning": {"delegate": True},
                "triage": {"objective": "Extract invoice quantity", "required_capabilities": ["organize"]},
                "decomposition": {"subtasks": [{"objective": "Store extraction", "required_capabilities": ["extract"]}]},
                "manager_review": {"decision": "pass", "feedback": "Output matches the fixture"},
                "final_review": {"decision": "pass", "feedback": "Deliver the extracted report"},
            }
            if strategy in decisions:
                return ProviderResponse(json.dumps(decisions[strategy]), self.name)
            if request.tools and not request.tool_history:
                arguments = json.dumps({"name": "extraction.txt", "type": "text", "content": body.decode()})
                return ProviderResponse("", self.name, tool_calls=(
                    {"id": "write-extraction", "function": {"name": "create_artifact", "arguments": arguments}},
                ))
            return ProviderResponse("Extracted 2 paper folders.", self.name)

    monkeypatch.setenv("AGENTTREE_STUDIO_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setattr("backend.services.runtime_builder.create_generation_provider",
        lambda connection, model, credential, provider_name: ArtifactRuntime(ProviderConfig(provider_name, model=model)))
    run = admin.post(f"/api/trees/{tree['id']}/test-run", json={
        "input": {"input": "Write the fixture invoice extraction as a text artifact."}, "execution_mode": "deep",
    }).json()
    assert run["status"] == "completed", run.get("error_message")
    manifest = admin.get(f"/api/studio/runs/{run['id']}/artifacts").json()["artifacts"]
    artifact, = manifest
    assert artifact["is_final"] and artifact["sha256"] == sha256(body).hexdigest()
    download = admin.get(f"/api/studio/runs/{run['id']}/artifacts/{artifact['artifact_id']}")
    assert download.content == body
    assert download.headers["Digest"] == f"sha-256={artifact['sha256']}"


def test_approval_checks_review_revision_before_validating_a_newer_invalid_draft(clients, monkeypatch):
    admin, _, factory = clients
    with factory() as db:
        models = seed(db)
    generator = ScriptedArchitect([design("Reports", [("inventory", "document-review")])])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    proposal = admin.post("/api/architect/proposals", json={
        "requirements": "Check the monthly report against the source documents.",
        "architect_model_id": models.architect,
    }).json()
    saved = admin.post("/api/architect/drafts", json=proposal)
    assert saved.status_code == 201
    tree = saved.json()
    previous = {"expected_version_id": tree["current_version_id"], "expected_updated_at": tree["updated_at"]}
    configuration = proposal["proposal"]["draft"]
    configuration["agents"][0]["model_id"] = None
    edited = admin.put(f"/api/trees/{tree['id']}/version", json={**configuration, **previous})
    assert edited.status_code == 200, edited.text

    path = f"/api/architect/drafts/{tree['id']}/approve"
    assert admin.post(path, json={**previous, "reviewed": True}).status_code == 409
    stamp = edited.json()["updated_at"]
    review = admin.post(path, json={**previous, "reviewed": True, "expected_updated_at": stamp})
    assert review.status_code == 200 and not review.json()["valid"]
    current = admin.get(f"/api/trees/{tree['id']}").json()
    assert current["status"] == "draft" and current["updated_at"] == stamp


def test_concurrent_builder_edits_preserve_architect_draft_revision(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'concurrent.sqlite'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    generator = ScriptedArchitect([design("Concurrent", [("inventory", "documents")])])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    with factory() as database:
        models = seed(database)
        user = User(username="reviewer", username_key="reviewer", password_hash="unused", is_admin=True)
        database.add(user)
        database.commit()
        architect = team_architect.TeamArchitect(database, user)
        signed = architect.generate(ArchitectRequest(requirements="Design a team for verifying documents.",
                                                    architect_model_id=models.architect), Event())
        draft = architect.save(SaveArchitectDraft(**signed.model_dump()))
    start = Barrier(2)

    def edit(name):
        with factory() as database:
            service = TreeService(database)
            expected = service.get(draft.id)
            start.wait(timeout=5)
            payload = signed.proposal.draft.model_copy(update={
                "name": name, "expected_version_id": expected.current_version_id,
                "expected_updated_at": expected.updated_at,
            })
            try:
                return service.save_draft(draft.id, payload).name
            except ResourceConflictError:
                return None

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(edit, ["First editor", "Second editor"])
        assert (first is None) != (second is None)
        with factory() as database:
            persisted = TreeService(database).get(draft.id)
            assert persisted.name == (first or second)
            assert persisted.status == "draft" and persisted.current_version_id == draft.current_version_id
            assert persisted.version.architect_provenance == draft.version.architect_provenance
    finally:
        engine.dispose()


@pytest.mark.parametrize(("domain", "brief", "areas", "task", "direct", "synthesized"), [
    ("Web", "Design a team to implement and test a tag-normalization function for a web form.",
     [("delivery", "frontend"), ("testing", "quality")],
     "Specify normalizeTag for input ' Blue ', whitespace-only input, and non-string input.",
     "The normalized value is blue.",
     "Trim surrounding whitespace and lowercase the tag. Reject whitespace-only and non-string input."),
    ("Network", "Plan address allocation and basic troubleshooting for an isolated two-VLAN documentation lab.",
     [("inventory", "documentation")],
     "Calculate the first host of 192.0.2.64/26 and distinguish it from the broadcast address in this lab.",
     "The first host is 192.0.2.65.",
     "For 192.0.2.64/26, hosts are 192.0.2.65 through 192.0.2.126. The broadcast address is 192.0.2.127."),
    ("Research", "Create a team to extract figures from supplied documents and check citations before summarizing.",
     [("collection", "research"), ("review", "citations")],
     "Document A reports 12 samples. Document B reports 8 distinct samples. Summarize and cite both.",
     "The documents report 20 samples in total.",
     "Document A reports 12 samples and Document B reports 8 distinct samples. The combined total is 20."),
    ("Budget", "Design a small, low-token team to classify short receiving slips and check the totals.",
     [("classification", "receiving")],
     "Classify a shipment of 3 folders and 2 pens by category and give the total item count.",
     "There are 5 items.",
     "Receiving slip: 3 folders and 2 pens. The two categories total 5 items."),
    ("Event", "Design a team for a community workshop with logistics, accessibility, and budget specialties.",
     [("planning", "logistics"), ("inclusion", "accessibility"), ("finance", "budgeting")],
     "Plan a 15-person workshop. Materials cost 45 and room rental costs 30 out of a budget of 80.",
     "Total cost is 75 and 5 remains.",
     "Reserve seating for 15, confirm step-free access with the venue, and allocate 75 of 80, leaving 5."),
    ("Records", "Organize our records and improve the process. The contents and the retention rules are unclear.",
     [("scoping", "records")],
     "Provide the first safe step with no sample files and no known retention period.",
     "Confirm the record type and retention policy first.",
     "Request sample categories and the retention policy. Inventory records without moving or deleting any files."),
], ids=["software", "isolated-network", "document-research", "low-cost", "multiple-specialties", "ambiguous"])
def test_end_to_end_generated_trees_execute_with_existing_runtime(
    clients, monkeypatch, domain, brief, areas, task, direct, synthesized,
):
    admin, anonymous, factory = clients
    with factory() as db:
        models = seed(db)
    proposed = design(domain, areas, tool=models.tool if domain == "Research" else None)
    proposed["objectives"] = [task]
    proposed["assumptions"] = ["Only the synthetic information in the task may be used."]
    if domain == "Records":
        proposed["clarifications"] = ["Which types of records exist?", "What retention policy is authorized?"]
        invalid = deepcopy(proposed)
        invalid["agents"][-1]["parent"] = "unlisted-manager"
        generator = ScriptedArchitect([invalid, proposed])
    else:
        generator = ScriptedArchitect([proposed])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: generator)
    run_waiting, release_run = Event(), Event()
    dependency_inputs, revision_inputs = [], []

    class TeamRuntime(BaseProvider):
        def __init__(self, name, model):
            super().__init__(ProviderConfig(name, model=model))
            self.root_sessions = 0
            self.manager_sessions = {}

        def generate(self, request):
            strategy = request.metadata.get("strategy")
            context = request.context or {}
            marker = json.dumps([request.prompt, context], default=str)
            if "acceptance-fail" in marker:
                raise ProviderAuthenticationError("Synthetic runtime fixture")
            if "acceptance-cancel" in marker:
                run_waiting.set()
                release_run.wait(5)
            if strategy == "root_planning":
                data = {"delegate": True} if "Verify independently" in marker else {
                    "delegate": False, "direct_output": direct,
                }
            elif strategy == "triage":
                data = {"objective": brief, "required_capabilities": [entry[0] for entry in areas]}
            elif strategy == "decomposition":
                capability = context["available_specialist_capabilities"][0]
                data = {"subtasks": [
                    {"objective": f"Collect {capability}", "required_capabilities": [capability]},
                    {"objective": f"Verify {capability}", "required_capabilities": [capability], "depends_on": [0]},
                ]}
            elif strategy == "manager_review":
                if "phase3-partial" in marker and context.get("manager", {}).get("name") == "Testing Manager":
                    return ProviderResponse(json.dumps({"decision": "fail", "feedback": "Test evidence is missing"}), self.name)
                manager = context.get("manager", {}).get("id", "manager")
                rounds = self.manager_sessions.get(manager, 0)
                self.manager_sessions[manager] = rounds + 1
                data = {"decision": "revise", "feedback": "Add evidence"} if rounds == 0 else {
                    "decision": "pass", "feedback": "Evidence accepted",
                }
            elif strategy == "manager_synthesis":
                data = {"kind": "handoff", "content": synthesized, "missing_requirements": []}
            elif strategy == "final_review":
                self.root_sessions += 1
                targets = [outcome["subtask_id"] for manager in context["manager_review_result"]["manager_results"]
                           for outcome in manager["subtask_outcomes"]]
                data = {"decision": "revise", "feedback": "Reconsider coverage",
                        "metadata": {"target_subtask_ids": targets}} if self.root_sessions == 1 and "phase3-partial" not in marker else {
                    "decision": "pass", "feedback": "Coverage accepted",
                }
            else:
                subtask = context.get("subtask", {})
                metadata = subtask.get("metadata", {})
                if request.prompt.startswith("Verify "):
                    dependency_inputs.append(metadata.get("dependency_outputs"))
                if revision := metadata.get("revision"):
                    revision_inputs.append(revision)
                return ProviderResponse(content=synthesized, provider=self.name, model=self.config.model)
            return ProviderResponse(content=json.dumps(data), provider=self.name, model=self.config.model)

    monkeypatch.setattr("backend.services.runtime_builder.create_generation_provider",
                        lambda connection, model, credential, provider_name: TeamRuntime(provider_name, model))

    assert anonymous.get("/api/architect/catalog").status_code == 401
    catalog = admin.get("/api/architect/catalog").json()
    assert {entry["id"] for entry in catalog["models"]} == {models.role, models.architect, models.text}
    began = monotonic()
    response = admin.post("/api/architect/proposals", json={
        "requirements": brief, "architect_model_id": models.architect, "preferred_model_id": models.text,
        "budget": "low_cost" if domain == "Budget" else "balanced", "max_agents": 3 if domain == "Budget" else 8,
    })
    architect_ms = round((monotonic() - began) * 1000)
    assert response.status_code == 200, response.text
    signed = response.json()
    assert signed["proposal"]["validation"]["valid"]
    assert len(signed["proposal"]["draft"]["agents"]) == 1 + 2 * len(areas)
    assert len(generator.requests) == (2 if domain == "Records" else 1)
    requested = json.loads(generator.requests[0].prompt)["input"]
    assert requested["requirements"] == brief
    if domain == "Budget":
        assert requested["max_agents"] == 3 and requested["budget_preference"] == "low_cost"
    if domain == "Records":
        assert "retention policy" in " ".join(signed["proposal"]["clarifications"])
        assert json.loads(generator.requests[1].prompt)["validation_feedback"]
    if domain == "Research":
        assert signed["proposal"]["agents"][-1]["tools"][0]["name"] == "Approved read fixture"
        assert not signed["proposal"]["agents"][-1]["tools"][0]["can_bind"]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tree)) == 0
        assert db.scalar(select(func.count()).select_from(Run)) == 0

    saved = admin.post("/api/architect/drafts", json=signed)
    assert saved.status_code == 201, saved.text
    tree = saved.json()
    assert tree["status"] == "draft" and tree["version_number"] == 1
    assert admin.post("/api/architect/drafts", json=signed).json()["id"] == tree["id"]
    prefix = f"/api/trees/{tree['id']}"
    approve = f"/api/architect/drafts/{tree['id']}/approve"
    assert admin.post(f"{prefix}/validate?mark_ready=true").status_code == 409
    premature = admin.post(f"{prefix}/test-run", json={"input": {"input": "Do not run a draft"}})
    assert premature.status_code == 409 and premature.json()["error"]["code"] == "ARCHITECT_APPROVAL_REQUIRED"
    plan = signed["proposal"]["draft"]
    assert admin.post(f"/api/trees/validate-draft?tree_id={tree['id']}", json=plan).json()["valid"]
    stale = {"expected_version_id": tree["current_version_id"], "expected_updated_at": tree["updated_at"], "reviewed": True}
    updated = admin.put(f"{prefix}/version", json={**plan, "name": f"{domain} Team reviewed",
        "expected_version_id": tree["current_version_id"], "expected_updated_at": tree["updated_at"]})
    assert updated.status_code == 200, updated.text
    tree = updated.json()
    assert tree["status"] == "draft" and tree["version_number"] == 1
    assert admin.post(approve, json=stale).status_code == 409
    review = {**stale, "expected_updated_at": tree["updated_at"]}
    assert admin.post(approve, json={**review, "reviewed": False}).status_code == 422
    approved = admin.post(approve, json=review)
    assert approved.status_code == 200 and approved.json()["valid"], approved.text
    ready = admin.get(prefix).json()
    assert ready["status"] == "ready" and ready["version"]["architect_provenance"]["approved_at"]
    assert ready["current_version_id"] == tree["current_version_id"]

    results = {}
    for mode in ("fast", "deep"):
        run_task = task if mode == "fast" else f"Verify independently. {task}"
        result = admin.post(f"{prefix}/test-run", json={"input": {"input": run_task}, "execution_mode": mode})
        assert result.status_code == 200, result.text[:800]
        run = result.json()
        assert run["status"] == "completed", (run.get("error_message"), [
            event["payload"].get("metadata") for event in run["trace"]
            if event["event_type"].startswith("structured_decision.")
        ])
        assert run["tree_version_id"] == ready["current_version_id"]
        expected = direct if mode == "fast" else synthesized
        assert expected in json.dumps(run["output"])
        history = admin.get(f"/api/runs/{run['id']}").json()
        assert history["output"] == run["output"]
        trace = [event["event_type"] for event in history["trace"]]
        results[mode] = {
            "task": run_task, "status": run["status"], "final_value": run["output"]["value"],
            "elapsed_ms": run["duration_ms"], "provider_calls": len(run["usage"]["calls"]),
            "reported_total_tokens": run["usage"]["total_tokens"],
            "dependency_events_in_history": trace.count("subtask.dependency.completed"),
            "manager_revisions": trace.count("orchestration.revision_started"),
            "root_revisions": trace.count("orchestration.final_revision_completed"),
        }
        if mode == "fast":
            assert "root.direct_response" in trace and "root.synthesis.completed" not in trace
        else:
            assert "subtask.dependency.completed" in trace
            assert "orchestration.revision_started" in trace
            assert "orchestration.final_revision_completed" in trace
            assert "root.synthesis.completed" in trace
            cursor_url = f"/api/studio/runs/{run['id']}"
            events, after = [], 0
            while True:
                page = admin.get(cursor_url + "/events", params={"after": after, "limit": 500}).json()
                events.extend(page["events"])
                if not page["has_more"]:
                    break
                after = page["next_after"]
            dependency_events = [item for item in events if item["type"] == "subtask.dependency.completed"]
            assert len(dependency_events) == len(areas) * 4
            assert dependency_inputs and all(
                len(inputs) == 1 and inputs[0]["outputs"] == [synthesized] for inputs in dependency_inputs
            )
            manager_rounds = [revision for revision in revision_inputs if revision["revision_number"] == 1]
            root_rounds = [revision for revision in revision_inputs if revision["revision_number"] == 0]
            assert len(manager_rounds) == len(areas)
            assert all(revision["feedback"] == "Add evidence" for revision in manager_rounds)
            assert len(root_rounds) == len(areas) * 2
            assert all(revision["feedback"] == "Reconsider coverage" for revision in root_rounds)
            tail = admin.get(cursor_url + "/stream", headers={"Last-Event-ID": str(dependency_events[-2]["sequence"])})
            assert f"id: {dependency_events[-1]['sequence']}\n" in tail.text

    if domain == "Web":
        partial = admin.post(f"{prefix}/test-run", json={
            "input": {"input": "Verify independently. phase3-partial: we have delivery evidence but lack test evidence."},
            "execution_mode": "deep",
        }).json()
        assert partial["status"] == "completed" and partial["final_status"] == "completed", partial.get("error_message")
        assert "subtask.dependency.blocked" in {event["event_type"] for event in partial["trace"]}
        failed = admin.post(f"{prefix}/test-run", json={"input": {"input": "acceptance-fail"}, "execution_mode": "fast"})
        assert failed.status_code == 200 and failed.json()["status"] == "failed"
        assert "Synthetic runtime fixture" not in failed.text
        cancelled = admin.post("/api/studio/runs", json={
            "tree_id": ready["id"], "input": "acceptance-cancel", "execution_mode": "fast",
        })
        assert cancelled.status_code == 202, cancelled.text
        run_url = f"/api/studio/runs/{cancelled.json()['run_id']}"
        try:
            assert run_waiting.wait(3)
            assert admin.post(run_url + "/cancel").json()["cancellation_requested"]
        finally:
            release_run.set()
        deadline = monotonic() + 5
        while monotonic() < deadline and admin.get(run_url).json()["status"] != "cancelled":
            sleep(0.03)
        assert admin.get(run_url).json()["status"] == "cancelled"
        assert "execution.cancelled" in admin.get(run_url + "/stream").text

    replacement = admin.put(f"{prefix}/configuration", json={**plan, "name": f"{domain} Team revised",
        "expected_version_id": ready["current_version_id"], "expected_updated_at": ready["updated_at"]})
    assert replacement.status_code == 200, replacement.text
    version = replacement.json()["version"]
    assert version["version_number"] == 2 and version["status"] == "ready"
    provenance = version["architect_provenance"]
    assert provenance["proposal_id"] == ready["version"]["architect_provenance"]["proposal_id"]
    assert set(provenance["agent_requirements"]) == {agent["id"] for agent in version["agents"]}
    assert admin.get(f"/api/runs/{run['id']}").json()["tree_version_id"] == ready["current_version_id"]

    if evidence_dir := os.environ.get("AGENTTREE_RELEASE_EVIDENCE_DIR"):
        proposal = signed["proposal"]
        evidence = {
            "evidence_mode": "offline-scripted-adapters", "brief": brief, "generation_ms": architect_ms,
            "generation_calls": len(generator.requests), "objectives": proposal["objectives"],
            "assumptions": proposal["assumptions"], "clarifications": proposal["clarifications"],
            "configuration": proposal["draft"], "agents": proposal["agents"], "runs": results,
        }
        Path(evidence_dir, f"{domain.lower()}.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
