import json
from copy import deepcopy
from threading import Event
from uuid import uuid4

import pytest

from backend.models.provider import ProviderConnection, ProviderModel
from backend.schemas.architect import ArchitectConfiguration, ArchitectRequest, SaveArchitectDraft
from backend.services import team_architect
from backend.services.architect_catalog import available_catalog
from backend.services.architect_configuration import pick_member, resolve_design
from backend.services.errors import RunRequestError
from backend.services.runtime_policy import provider_policy
from qualification_fixture import QUALIFIED_METADATA
from tests.test_phase631_multistage import _agent_contract, _sample_blueprint
from tests.test_team_architect import ScriptedArchitect, architecture  # noqa: F401


@pytest.mark.parametrize(("brief", "larger", "strategy", "limit"), [
    ("Design a team to proofread a museum newsletter for spelling. Use at most three agents.", False, "economy", 3),
    ("Design a museum digitization team. Assess source credibility and provenance. Plan archival conservation. "
     "Translate exhibit descriptions and maintain a bilingual glossary. Review accessibility and copyright. "
     "Coordinate catalog metadata quality. Use up to eight agents.", True, "balanced", 8),
])
def test_automatic_configuration_applies_to_signed_proposal(database, architecture, monkeypatch, brief, larger, strategy, limit):
    ids, user, _ = architecture
    blueprint = _sample_blueprint(extra_spec=larger)

    def respond(request):
        payload = json.loads(request.prompt)["input"]
        if "agents_to_define" in payload:
            return {"agents": [_agent_contract(agent["key"], cap="documentation") for agent in payload["agents_to_define"]]}
        assert payload["design_strategy"] == strategy
        assert payload["suggested_agents"] == 3 if not larger else 3 < payload["suggested_agents"] <= limit
        return blueprint

    provider = ScriptedArchitect([respond] * 8, native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *_: provider)
    architect = team_architect.TeamArchitect(database, user)
    signed = architect.generate_multistage(ArchitectRequest(requirements=brief, architect_model_id=ids.architect,
                                                            configuration=ArchitectConfiguration()), Event())
    config = signed.proposal.effective_configuration
    assert config.strategy == strategy and config.agent_limit == limit
    assert config.selected_agents == (4 if larger else 3)
    assert config.team_provider_id == ids.connection
    assert set(config.model_decisions.values()) == {"qualified_fit"}
    assert all(agent.provider_connection_id == ids.connection for agent in signed.proposal.draft.agents)
    saved = architect.save(SaveArchitectDraft(proposal=signed.proposal, receipt=signed.receipt))
    assert saved.status == "draft"


def test_manual_and_provider_constraints_are_enforced(database, architecture):
    ids, user, _ = architecture
    other = ProviderConnection(name="Other cloud", provider_type="openai_compatible", status="connected")
    database.add(other)
    database.flush()
    cloud = ProviderModel(provider_connection_id=other.id, model_id="cloud", qualification_status="qualified",
                          metadata_json=QUALIFIED_METADATA)
    database.add(cloud)
    database.commit()
    models = available_catalog(database, user).models
    planner = next(model for model in models if model.id == ids.architect)
    policy = {**provider_policy(database, ids.connection, ids.architect), "team_limit": 5}
    manual = ArchitectConfiguration(model_mode="manual", count_mode="manual", strategy="quality", role_model_ids={"root": ids.role})
    request = ArchitectRequest(requirements="Design a proofing team with at most six members.", architect_model_id=ids.architect,
                               max_agents=4, configuration=manual)
    settings = resolve_design(database, request, planner, models, policy)
    assert settings.strategy == "quality" and settings.agent_limit == 4 and settings.suggested_agents is None
    selected, reason = pick_member(database, settings, "root", needs_tool=False, needs_stream=False, preferred=None, suggested=cloud.id)
    assert selected.id == ids.role and reason == "manual_role"
    assert pick_member(database, settings, "root", needs_tool=False, needs_stream=True, preferred=None, suggested=cloud.id) == (None, "missing")
    remote = manual.model_copy(update={"team_provider_id": other.id, "role_model_ids": {}})
    remote_settings = resolve_design(database, request.model_copy(update={"configuration": remote}), planner, models, policy)
    assert pick_member(database, remote_settings, "root", needs_tool=False, needs_stream=False, preferred=None, suggested=cloud.id) == (None, "missing")
    selected, reason = pick_member(database, remote_settings, "root", needs_tool=False, needs_stream=False, preferred=cloud.id, suggested=None)
    assert selected.id == cloud.id and reason == "preferred"
    architect = team_architect.TeamArchitect(database, user)
    with pytest.raises(RunRequestError, match="structured-output qualification"):
        architect.generate_multistage(request.model_copy(update={"architect_model_id": ids.text}), Event())
    for invalid, message in [
        (manual.model_copy(update={"team_provider_id": str(uuid4())}), "Reconnect the selected team provider"),
        (manual.model_copy(update={"role_model_ids": {"root": cloud.id}}), "qualified on the selected team provider"),
    ]:
        with pytest.raises(RunRequestError, match=message):
            resolve_design(database, request.model_copy(update={"configuration": invalid}), planner, models, policy)
    with pytest.raises(RunRequestError, match="at least three"):
        resolve_design(database, request.model_copy(update={"requirements": "Design a proofing team with at most two members."}),
                       planner, models, policy)


def test_no_compatible_manual_model_is_reviewable_but_cannot_be_approved(database, architecture, monkeypatch):
    ids, user, _ = architecture

    def respond(request):
        payload = json.loads(request.prompt)["input"]
        if "agents_to_define" in payload:
            return {"agents": [deepcopy(_agent_contract(row["key"])) for row in payload["agents_to_define"]]}
        return _sample_blueprint()

    fake = ScriptedArchitect([respond] * 8, native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *_: fake)
    request = ArchitectRequest(requirements="Design a small team to edit a newsletter for spelling.", architect_model_id=ids.architect,
                               configuration=ArchitectConfiguration(model_mode="manual", role_model_ids={"root": ids.text}))
    architect = team_architect.TeamArchitect(database, user)
    signed = architect.generate_multistage(request, Event())
    proposal = signed.proposal
    root = next(agent for agent in proposal.draft.agents if agent.agent_type == "root")
    assert root.model_id is None and root.provider_connection_id is None
    assert proposal.effective_configuration.model_decisions[str(root.id)] == "missing"
    assert not proposal.validation.valid
    assert any(issue.code == "architect_missing_model" for issue in proposal.validation.errors)
    saved = architect.save(SaveArchitectDraft(proposal=proposal, receipt=signed.receipt))
    assert saved.status == "draft"
