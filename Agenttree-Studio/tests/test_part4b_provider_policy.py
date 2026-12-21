"""Part 4B Offline Regression Tests: Studio Provider Policy, VRAM Guard, Residency & Discovery."""
from __future__ import annotations

import json

import httpx
import pytest

from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import RuntimePolicy
from backend.models.tool import ToolAssignment, ToolConnection
from backend.models.tree import AgentConfig, OutputConfig, Tree, TreeVersion, TriggerConfig
from backend.providers.ollama import OllamaAdapter
from backend.schemas.conversation import LifecycleAuthorization
from backend.services import conversations
from backend.services.model_capabilities import cross_connection_residency_allows, ollama_model_footprint, ollama_vram_guard_allows
from backend.services.model_presets import local_defaults
from backend.services.runtime_builder import RuntimeBuilder
from backend.services.runtime_policy import CONTROLS, describe, resolve

QUAL_META = {
    "agenttree_qualification": {
        "version": 1,
        "generation": "passed",
        "structured_output": "passed",
        "tool_calling": "passed",
        "checks": {
            "generation": {"status": "passed"},
            "structured_output": {"status": "passed"},
            "triage": {"status": "passed"},
            "root_planning": {"status": "passed"},
            "decomposition": {"status": "passed"},
            "manager_review": {"status": "passed"},
            "final_review": {"status": "passed"},
        },
    }
}


def _seed_tree(
    db,
    *,
    conn_id: str,
    model_id: str,
    root_settings: dict | None = None,
    spec_settings: dict | None = None,
    attach_tool_to_spec: bool = False,
) -> Tree:
    tree = Tree(id="tree-p4b", name="Part4B Team", description="Regression tree", status="ready")
    ver = TreeVersion(id="ver-p4b", tree_id="tree-p4b", version_number=1, status="ready")
    tree.current_version_id = "ver-p4b"
    root = AgentConfig(
        id="ag-root", tree_version_id="ver-p4b", agent_type="root", name="Root",
        provider_connection_id=conn_id, model_id=model_id,
        capabilities_json=["orchestrate"], settings_json=root_settings,
    )
    mgr = AgentConfig(
        id="ag-mgr", tree_version_id="ver-p4b", agent_type="manager", name="Manager",
        parent_agent_id="ag-root", provider_connection_id=conn_id, model_id=model_id,
        capabilities_json=["manage"],
    )
    spec = AgentConfig(
        id="ag-spec", tree_version_id="ver-p4b", agent_type="specialist", name="Specialist",
        parent_agent_id="ag-mgr", provider_connection_id=conn_id, model_id=model_id,
        capabilities_json=["analyze"], settings_json=spec_settings,
    )
    trig = TriggerConfig(id="tr-p4b", tree_version_id="ver-p4b", trigger_type="manual_form", config_json={"fields": []})
    out = OutputConfig(id="out-p4b", tree_version_id="ver-p4b", output_type="markdown", delivery_type="show_in_web", config_json={})
    db.add_all([tree, ver, root, mgr, spec, trig, out])
    if attach_tool_to_spec:
        tool = ToolConnection(
            id="tool-art", name="Artifact Writer", tool_type="artifact",
            status="connected", config_json={},
        )
        assign = ToolAssignment(
            id="ta-1", tree_version_id="ver-p4b", agent_config_id="ag-spec", tool_connection_id="tool-art",
        )
        db.add_all([tool, assign])
    db.commit()
    return tree


# ---------------------------------------------------------------------------
# RC-P4-1 & RC-P4-2: Specialist/root_synthesis Recovery + Tool Check + VRAM Guard
# ---------------------------------------------------------------------------
def test_rc_p4_1_and_2_specialist_and_root_synthesis_failover_with_vram_and_tool_guards(database):
    conn = ProviderConnection(
        id="conn-ollama", name="Local Ollama", provider_type="ollama",
        base_url="http://127.0.0.1:19999", status="connected",
    )
    database.add(conn)
    m_primary = ProviderModel(
        id="m-fast-4b", provider_connection_id="conn-ollama", model_id="qwen3-fast-instruct:latest",
        display_name="qwen3-fast-instruct:latest", is_available=True, generation_candidate=True,
        qualification_status="qualified",
        metadata_json=json.dumps({**QUAL_META, "size": 2_500_000_000, "details": {"parameter_size": "4.0B"}}),
    )
    m_same_4b = ProviderModel(
        id="m-32k-4b", provider_connection_id="conn-ollama", model_id="qwen3-fast-32k:latest",
        display_name="qwen3-fast-32k:latest", is_available=True, generation_candidate=True,
        qualification_status="qualified",
        metadata_json=json.dumps({**QUAL_META, "size": 2_500_000_000, "details": {"parameter_size": "4.0B"}}),
    )
    m_no_tools_4b = ProviderModel(
        id="m-notools-4b", provider_connection_id="conn-ollama", model_id="qwen3-notools-4b:latest",
        display_name="qwen3-notools-4b:latest", is_available=True, generation_candidate=True,
        qualification_status="qualified",
        metadata_json=json.dumps({
            **QUAL_META, "size": 2_400_000_000, "capabilities": {"tool_calling": False},
        }),
    )
    m_big_8b = ProviderModel(
        id="m-big-8b", provider_connection_id="conn-ollama", model_id="qwen3-learning-8b:latest",
        display_name="qwen3-learning-8b:latest", is_available=True, generation_candidate=True,
        qualification_status="qualified",
        metadata_json=json.dumps({**QUAL_META, "size": 5_200_000_000, "details": {"parameter_size": "8.2B"}}),
    )
    database.add_all([m_primary, m_same_4b, m_no_tools_4b, m_big_8b])
    database.flush()

    tree = _seed_tree(database, conn_id="conn-ollama", model_id="qwen3-fast-instruct:latest", attach_tool_to_spec=True)
    bundle = RuntimeBuilder(database).build(tree.id)
    try:
        by_name = {p.config.provider_name: p for p in bundle.runtime.providers}
        root_prov = by_name[bundle.runtime.provider_bindings["ag-root"]]
        spec_prov = by_name[bundle.runtime.provider_bindings["ag-spec"]]

        root_rec = root_prov.decision_recovery["ag-root"]
        spec_rec = spec_prov.decision_recovery["ag-spec"]

        # RC-P4-1: Root includes root_synthesis; Specialist gets RecoveryPolicy too!
        assert "root_synthesis" in root_rec.primary.strategies
        assert "specialist" in spec_rec.primary.strategies

        # RC-P4-2: 8B (5.2GB) is excluded by VRAM guard for 4B (2.5GB) under Balanced mode (mode=1)
        root_models = [c.model for c in root_rec.candidates]
        assert "qwen3-fast-32k:latest" in root_models
        assert "qwen3-learning-8b:latest" not in root_models

        # RC-P4-1 tool guard: Specialist with bound tool excludes m_no_tools_4b AND excludes 8B
        spec_models = [c.model for c in spec_rec.candidates]
        assert spec_models == ["qwen3-fast-32k:latest"]
    finally:
        bundle.close()

    # Unit checks for VRAM guard helper
    assert ollama_model_footprint(json.dumps({"details": {"parameter_size": "4.0B"}})) == 4_000_000_000
    assert ollama_vram_guard_allows(2_500_000_000, 5_200_000_000, mode=1) is False
    assert ollama_vram_guard_allows(2_500_000_000, 2_600_000_000, mode=1) is True
    assert ollama_vram_guard_allows(2_500_000_000, 5_200_000_000, mode=2) is True  # Quality First permits larger


# ---------------------------------------------------------------------------
# RC-P4-3: Safe Cross-Provider Failover & Data-Residency Guard
# ---------------------------------------------------------------------------
def test_rc_p4_3_data_residency_guard_blocks_local_to_cloud_and_allows_local_to_local(database):
    assert cross_connection_residency_allows("ollama", "openai", allow_local_to_cloud=False) is False
    assert cross_connection_residency_allows("ollama", "openai", allow_local_to_cloud=True) is True
    assert cross_connection_residency_allows("ollama", "ollama", allow_local_to_cloud=False) is True
    assert cross_connection_residency_allows("openai", "groq", allow_local_to_cloud=False) is True

    conn_local_1 = ProviderConnection(
        id="conn-loc-1", name="Ollama A", provider_type="ollama",
        base_url="http://127.0.0.1:19991", status="connected",
    )
    conn_local_2 = ProviderConnection(
        id="conn-loc-2", name="Ollama B", provider_type="ollama",
        base_url="http://127.0.0.1:19992", status="connected",
    )
    conn_cloud = ProviderConnection(
        id="conn-cloud", name="OpenAI Cloud", provider_type="openai",
        base_url="https://api.openai.com/v1", status="connected",
    )
    database.add_all([conn_local_1, conn_local_2, conn_cloud])
    database.add_all([
        ProviderModel(
            id="m-loc-1", provider_connection_id="conn-loc-1", model_id="qwen3-4b",
            display_name="qwen3-4b", is_available=True, generation_candidate=True,
            qualification_status="qualified",
            metadata_json=json.dumps({**QUAL_META, "size": 2_500_000_000}),
        ),
        ProviderModel(
            id="m-loc-2", provider_connection_id="conn-loc-2", model_id="qwen3-4b-backup",
            display_name="qwen3-4b-backup", is_available=True, generation_candidate=True,
            qualification_status="qualified",
            metadata_json=json.dumps({**QUAL_META, "size": 2_500_000_000}),
        ),
        ProviderModel(
            id="m-cloud-1", provider_connection_id="conn-cloud", model_id="gpt-4.1-mini",
            display_name="gpt-4.1-mini", is_available=True, generation_candidate=True,
            qualification_status="qualified",
            metadata_json=json.dumps(QUAL_META),
        ),
    ])
    database.add(RuntimePolicy(scope="system", values={"failover_cross_connection": 1}))
    database.flush()

    tree = _seed_tree(database, conn_id="conn-loc-1", model_id="qwen3-4b")
    bundle = RuntimeBuilder(database).build(tree.id)
    try:
        by_name = {p.config.provider_name: p for p in bundle.runtime.providers}
        root_rec = by_name[bundle.runtime.provider_bindings["ag-root"]].decision_recovery["ag-root"]
        assert root_rec.allow_cross_connection is True
        conns = {(c.connection, c.model) for c in root_rec.candidates}
        # Local->Local allowed; Local->Cloud strictly blocked by residency guard!
        assert ("conn-loc-2", "qwen3-4b-backup") in conns
        assert ("conn-cloud", "gpt-4.1-mini") not in conns
    finally:
        bundle.close()


# ---------------------------------------------------------------------------
# RC-P4-5: Configurable assistant_turn_seconds & Lifecycle max_run_seconds=900
# ---------------------------------------------------------------------------
def test_rc_p4_5_long_running_timeout_defaults_and_policy_control(database):
    assert "assistant_turn_seconds" in CONTROLS
    assert CONTROLS["assistant_turn_seconds"].default == 300
    assert conversations.TURN_LIMIT_SECONDS == 300

    values, _, _ = resolve(database)
    assert values["assistant_turn_seconds"] == 300

    database.add(RuntimePolicy(scope="system", values={"assistant_turn_seconds": 600}))
    database.commit()
    values_updated, _, _ = resolve(database)
    assert values_updated["assistant_turn_seconds"] == 600

    auth = LifecycleAuthorization(
        request_id="00000000-0000-0000-0000-000000000001",
        requirement_version=1,
        action="use_bound_team",
    )
    assert auth.max_run_seconds == 900


# ---------------------------------------------------------------------------
# RC-P4-6 & RC-P4-8: Ollama queue_seconds=300 Preset & Embedding Model Filter
# ---------------------------------------------------------------------------
def test_rc_p4_6_ollama_recommended_queue_seconds_is_300(database):
    preset = local_defaults("ollama", "qwen3-fast-instruct:latest")
    assert preset["provider_concurrency"] == 1
    assert preset["queue_seconds"] == 300

    conn = ProviderConnection(
        id="conn-o-preset", name="Ollama Preset", provider_type="ollama",
        base_url="http://127.0.0.1:19999", status="connected",
    )
    database.add(conn)
    database.flush()
    desc = describe(database, "provider/conn-o-preset")
    assert desc["controls"]["queue_seconds"]["value"] == 300
    assert desc["controls"]["queue_seconds"]["source"] == "recommended"


def test_rc_p4_8_ollama_discovery_marks_embedding_and_rerank_models_non_generation():
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "models": [
                {"name": "qwen3-fast-instruct:latest", "size": 2_500_000_000, "details": {"family": "qwen3"}},
                {"name": "qwen3-embedding:0.6b", "size": 639_000_000, "details": {"family": "qwen3"}},
                {"name": "nomic-embed-text:latest", "size": 274_000_000, "details": {"family": "nomic-bert"}},
                {"name": "bge-reranker-v2-m3:latest", "size": 560_000_000},
            ],
        })

    client = httpx.Client(transport=httpx.MockTransport(respond))
    discovered = OllamaAdapter("http://ollama.test/", client=client).discover_models(None)
    by_id = {m.model_id: m.generation_candidate for m in discovered}
    assert by_id == {
        "qwen3-fast-instruct:latest": True,
        "qwen3-embedding:0.6b": False,
        "nomic-embed-text:latest": False,
        "bge-reranker-v2-m3:latest": False,
    }


# ---------------------------------------------------------------------------
# RC-P4-9: root_synthesis_tokens Wiring & failover_mode=4 (Cost First)
# ---------------------------------------------------------------------------
def test_rc_p4_9_root_synthesis_tokens_and_cost_first_failover(database):
    conn = ProviderConnection(
        id="conn-cf", name="Ollama CF", provider_type="ollama",
        base_url="http://127.0.0.1:19999", status="connected",
    )
    database.add(conn)
    database.add_all([
        ProviderModel(
            id="m-cf-main", provider_connection_id="conn-cf", model_id="qwen3-4b-main",
            display_name="qwen3-4b-main", is_available=True, generation_candidate=True,
            qualification_status="qualified",
            metadata_json=json.dumps({**QUAL_META, "size": 2_500_000_000}),
        ),
        ProviderModel(
            id="m-cf-small", provider_connection_id="conn-cf", model_id="qwen3-1.7b-small",
            display_name="qwen3-1.7b-small", is_available=True, generation_candidate=True,
            qualification_status="qualified",
            metadata_json=json.dumps({**QUAL_META, "size": 1_100_000_000}),
        ),
        ProviderModel(
            id="m-cf-med", provider_connection_id="conn-cf", model_id="qwen3-3b-med",
            display_name="qwen3-3b-med", is_available=True, generation_candidate=True,
            qualification_status="qualified",
            metadata_json=json.dumps({**QUAL_META, "size": 2_000_000_000}),
        ),
    ])
    database.add(RuntimePolicy(scope="system", values={"failover_mode": 4, "root_synthesis_tokens": 3072}))
    database.flush()

    tree = _seed_tree(database, conn_id="conn-cf", model_id="qwen3-4b-main")
    bundle = RuntimeBuilder(database).build(tree.id)
    try:
        by_name = {p.config.provider_name: p for p in bundle.runtime.providers}
        root_prov = by_name[bundle.runtime.provider_bindings["ag-root"]]
        assert root_prov.token_budget.stage_output["root_synthesis"] == 3072
        root_rec = root_prov.decision_recovery["ag-root"]
        # Cost First prefers smallest qualified model first instead of clearing alternatives!
        assert [c.model for c in root_rec.candidates] == ["qwen3-1.7b-small", "qwen3-3b-med"]
    finally:
        bundle.close()
