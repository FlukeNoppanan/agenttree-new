"""Regression tests for Dot Overnight Root-Cause Fix Sprint (Groups 1 & 2)."""
from __future__ import annotations

import json
from threading import Event
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.base import Base
from backend.learning.adaptive_research import (
    build_research_plan,
    sanitize_search_query,
    validate_search_query,
)
from backend.learning.open_domain import (
    DomainDescriptor,
    OpenDomainAnalysisPayload,
    OpenDomainRequirementDraft,
    UserIntentAnalysis,
    deterministic_open_domain_analyse,
    validate_and_repair_requirements,
)
from backend.learning.semantic_verification import (
    AtomicVerification,
    DirectVerification,
    atomic_request,
    compact_atomic_payload,
)
from backend.models.auth import User, UserPermission
from backend.models.provider import ProviderConnection, ProviderModel
from backend.services.architect_catalog import installable_catalog_packages
from backend.services.architect_multistage import (
    Stage2AgentBatchOutput,
    normalize_stage2_batch_output,
    validate_agent_contract,
)
from backend.services.team_architect import TeamArchitect
from backend.services.team_pipeline import (
    AgentDefinition,
    AgentResourceAssignment,
    BlueprintAgentSlot,
    ModelRegistryEntry,
    ToolRegistryEntry,
    assign_capabilities_skills_tools,
    build_proposed_tools,
)
from tests.qualification_fixture import QUALIFIED_METADATA


# ---------------------------------------------------------------------------
# Group 1A: AKAA Query Sanitizer & Meta-Term Isolation
# ---------------------------------------------------------------------------

def test_akaa_thai_rainwater_brief_strips_dot_sleep_and_team_meta():
    brief = (
        '[DOT-SLEEP] ARCHITECT 19 ออกแบบทีมวางแผนดูแลระบบเก็บน้ำฝนของอาคาร '
        'โดยอ้างอิงเอกสารวิศวกรรมสาธารณะ. Name the team "[DOT-SLEEP] ARCHITECT 19". '
        'Exactly 3 agents (root, manager, specialist). Use local Ollama only, no external model. '
        'Use public sources for research. No external write tools.'
    )
    payload = deterministic_open_domain_analyse(brief)
    assert payload.intent.primary_domain.domain_name == "water_infrastructure_engineering"
    assert "dot_sleep" not in payload.intent.primary_domain.domain_name

    dk_reqs = [r for r in payload.requirements if r.category == "DOMAIN_KNOWLEDGE"]
    assert len(dk_reqs) >= 1
    for req in dk_reqs:
        req_stub = SimpleNamespace(
            id=str(uuid4()),
            title=req.title,
            description=req.description,
            domain=req.domain,
            subdomain=req.subdomain,
            topic=req.subdomain or req.domain,
            search_concepts=req.search_concepts,
            required_knowledge=req.required_knowledge,
            acceptance_criteria=req.acceptance_criteria,
            excluded_contexts=[],
        )
        plan = build_research_plan(req_stub, intent=payload.intent.model_dump())
        for query in [plan.primary_query, *plan.alternative_queries]:
            low = query.casefold()
            for banned in ("dot-sleep", "dot_sleep", "root", "manager", "specialist", "ollama", "cto", "agenttree"):
                assert banned not in low, f"Banned meta term '{banned}' leaked into query: {query}"
            assert "rainwater" in low or "water" in low or "เก็บน้ำฝน" in low
            decision = validate_search_query(query, req=req_stub, brief=brief, intent=payload.intent.model_dump())
            assert decision.valid, f"Expected valid domain query, got rejected: {decision}"


def test_akaa_reclassifies_llm_mislabeled_team_structure_on_urban_heat_brief():
    brief = (
        "[FIX-VERIFY] Design a 3-agent urban heat mitigation planning team using public EPA and WMO "
        "urban cooling and shade canopy references. Exactly 3 agents (root, manager, specialist). "
        "Use local Ollama only."
    )
    # Simulate local 8B model mislabeling TEAM_STRUCTURE / RUNTIME / OUTPUT as DOMAIN_KNOWLEDGE
    noisy_payload = OpenDomainAnalysisPayload(
        intent=UserIntentAnalysis(
            user_goal=brief,
            primary_domain=DomainDescriptor(
                domain_name="team_organization",
                display_name="Team Organization",
                search_concepts=["root manager specialist", "CTO team evaluation"],
            ),
            secondary_domains=[
                DomainDescriptor(domain_name="runtime_operation", display_name="Runtime Operation"),
                DomainDescriptor(domain_name="reporting", display_name="Reporting"),
                DomainDescriptor(domain_name="urban_climate_mitigation", display_name="Urban Heat Mitigation"),
            ],
            classification_source="learning_model",
        ),
        requirements=[
            OpenDomainRequirementDraft(
                title="TEAM_STRUCTURE",
                description="Define the team composition with three roles: root, manager, and specialist.",
                category="DOMAIN_KNOWLEDGE",
                domain="team_organization",
                critical=True,
                search_concepts=["root", "manager", "specialist", "CTO"],
                acceptance_criteria=["Root agent coordinates team design"],
            ),
            OpenDomainRequirementDraft(
                title="RUNTIME_REQUIREMENT",
                description="Capable of operating independently on local Ollama models.",
                category="DOMAIN_KNOWLEDGE",
                domain="runtime_operation",
                critical=True,
                search_concepts=["local Ollama models"],
            ),
            OpenDomainRequirementDraft(
                title="OUTPUT_CONTRACT",
                description="Define final deliverable format for the report.",
                category="DOMAIN_KNOWLEDGE",
                domain="reporting",
                critical=False,
            ),
        ],
    )

    repaired, stats = validate_and_repair_requirements(brief, noisy_payload)
    assert repaired.intent.primary_domain.domain_name == "urban_climate_mitigation"
    sec_names = {d.domain_name for d in repaired.intent.secondary_domains}
    assert not (sec_names & {"team_organization", "runtime_operation", "reporting"})

    dk_reqs = [r for r in repaired.requirements if r.category == "DOMAIN_KNOWLEDGE"]
    assert len(dk_reqs) >= 1
    assert all(r.title not in {"TEAM_STRUCTURE", "RUNTIME_REQUIREMENT", "OUTPUT_CONTRACT"} for r in dk_reqs)
    non_dk_cats = {r.category for r in repaired.requirements if r.category != "DOMAIN_KNOWLEDGE"}
    assert "TEAM_STRUCTURE" in non_dk_cats
    assert "RUNTIME_REQUIREMENT" in non_dk_cats

    req_stub = SimpleNamespace(
        id="r1",
        title=dk_reqs[0].title,
        description=dk_reqs[0].description,
        domain=dk_reqs[0].domain,
        subdomain=dk_reqs[0].subdomain,
        topic=dk_reqs[0].subdomain or dk_reqs[0].domain,
        search_concepts=dk_reqs[0].search_concepts,
        required_knowledge=dk_reqs[0].required_knowledge,
        acceptance_criteria=dk_reqs[0].acceptance_criteria,
        excluded_contexts=[],
    )
    plan = build_research_plan(req_stub, intent=repaired.intent.model_dump())
    assert "urban" in plan.primary_query.casefold() or "heat" in plan.primary_query.casefold()
    assert not any(bad in plan.primary_query.casefold() for bad in ("root", "manager", "specialist", "cto", "ollama", "fix-verify"))


def test_ungrounded_hallucinated_citations_are_sanitized_while_explicit_brief_standards_stay():
    brief_generic = "Design an urban heat mitigation planning team using public environmental references."
    req_hallucinated = OpenDomainRequirementDraft(
        title="Urban Heat Island Mitigation",
        description="Urban heat mitigation strategies.",
        category="DOMAIN_KNOWLEDGE",
        domain="urban_climate_mitigation",
        acceptance_criteria=[
            "Adherence to the NOAA Land Surface Temperature Database (2021)",
            "Reference to the International Energy Agency (IEA) Cool Roof Guidelines (2020)",
        ],
        search_concepts=["urban heat island mitigation"],
    )
    payload = OpenDomainAnalysisPayload(
        intent=UserIntentAnalysis(
            user_goal=brief_generic,
            primary_domain=DomainDescriptor(domain_name="urban_climate_mitigation", display_name="Urban Heat Mitigation"),
            classification_source="learning_model",
        ),
        requirements=[req_hallucinated],
    )
    repaired, _ = validate_and_repair_requirements(brief_generic, payload)
    crits = repaired.requirements[0].acceptance_criteria
    assert all("NOAA" not in c and "IEA" not in c and "(2020)" not in c for c in crits)

    # Explicit brief standard (NIST) must be preserved
    brief_nist = "Design a defensive password hygiene team following NIST SP 800-63B guidelines."
    req_nist = OpenDomainRequirementDraft(
        title="Password Hygiene",
        description="NIST SP 800-63B password guidelines.",
        category="DOMAIN_KNOWLEDGE",
        domain="cybersecurity_identity",
        acceptance_criteria=["Authentication controls compliant with NIST SP 800-63B"],
        search_concepts=["NIST SP 800-63B password guidelines"],
    )
    repaired_nist, _ = validate_and_repair_requirements(
        brief_nist,
        OpenDomainAnalysisPayload(
            intent=UserIntentAnalysis(
                user_goal=brief_nist,
                primary_domain=DomainDescriptor(domain_name="cybersecurity_identity", display_name="Cybersecurity Identity"),
                classification_source="learning_model",
            ),
            requirements=[req_nist],
        ),
    )
    assert any("NIST SP 800-63B" in c for c in repaired_nist.requirements[0].acceptance_criteria)


@pytest.mark.parametrize("bad_query", [
    "What Is Root Management App definition examples",
    "Technical Team Evaluation Complete Framework for CTOs",
    "[DOT-SLEEP] ARCHITECT rainwater harvesting guidelines",
    "[FIX-VERIFY] urban heat mitigation standards",
    "AgentTree multi-agent orchestration workflow",
    "Define composition three root manager specialist documentation",
])
def test_validate_search_query_rejects_meta_team_leaks(bad_query: str):
    req = SimpleNamespace(
        id="r1",
        domain="urban_climate_mitigation",
        subdomain="urban_heat",
        topic="urban_heat",
        title="Urban heat mitigation",
        description="Urban heat island mitigation cooling shade",
        search_concepts=["urban heat island mitigation"],
        required_knowledge=["urban cooling"],
        excluded_contexts=[],
    )
    decision = validate_search_query(bad_query, req=req, brief="Urban heat mitigation")
    assert decision.valid is False
    assert decision.rejection_code == "meta_team_leak"


def test_sanitize_and_validate_preserve_legitimate_domain_phrases():
    cleaned = sanitize_search_query("[DOT-SLEEP] NIST SP 800-63B password manager authentication guidelines")
    assert "password manager" in cleaned.casefold()
    assert "dot-sleep" not in cleaned.casefold()

    req = SimpleNamespace(
        id="r2",
        domain="cybersecurity_identity",
        subdomain="password_hygiene",
        topic="password_hygiene",
        title="Password hygiene",
        description="Defensive password hygiene and password manager best practices NIST SP 800-63B",
        search_concepts=["NIST SP 800-63B password manager guidelines"],
        required_knowledge=["password manager"],
        excluded_contexts=[],
    )
    decision = validate_search_query(cleaned, req=req, brief=req.description)
    assert decision.valid is True


# ---------------------------------------------------------------------------
# Group 1B: Local Verifier Compact Payload & Sub-Batching Acceptance/Rejection
# ---------------------------------------------------------------------------

def test_compact_atomic_payload_deduplicates_shared_passage_spans():
    long_passage = " ".join(
        f"Sentence {i}: Rainwater harvesting catchment sizing requires calculating roof runoff area and rainfall intensity."
        for i in range(1, 35)
    )[:3200]
    dataset = {
        "requirements": [
            {
                "id": f"req-{r}",
                "context": f"Rainwater engineering requirement {r}",
                "topic": "rainwater_harvesting",
                "category": "DOMAIN_KNOWLEDGE",
                "criteria": [
                    {"id": f"req-{r}:applicability", "kind": "applicability", "test": "Standard applicability"},
                    {"id": f"req-{r}:capability", "kind": "capability", "test": "Technical sizing methodology"},
                    {"id": f"req-{r}:verification", "kind": "verification", "test": "Measurement and validation method"},
                ],
            }
            for r in range(1, 5)
        ],
        "evidence": [
            {
                "id": "source:rainwater-1",
                "kind": "source",
                "excerpt": long_passage,
                "requirement_ids": [f"req-{r}" for r in range(1, 5)],
            }
        ],
    }
    raw_payload, mapping = atomic_request(dataset)
    assert len(mapping) == 12
    raw_bytes = len(json.dumps(raw_payload))
    compact = compact_atomic_payload(raw_payload["targets"], direct=True)
    compact_bytes = len(json.dumps(compact))
    assert len(compact["passages"]) == 1
    assert all(t["passage"] == "P1" and "passage_spans" not in t for t in compact["targets"])
    assert raw_bytes > 35_000
    assert compact_bytes < 7_000


def test_local_ollama_verifier_chunks_sub_batches_accepts_domain_and_rejects_off_domain(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        user = User(
            username="verifier-admin",
            username_key="verifier-admin",
            display_name="verifier-admin",
            password_hash="x",
            is_admin=True,
            is_primary_admin=True,
            is_active=True,
            must_change_password=False,
            tree_access_mode="all",
        )
        db.add(user)
        db.flush()
        db.add(UserPermission(user_id=user.id, permission="manage_providers_models"))
        conn = ProviderConnection(name="Local Ollama", provider_type="ollama", status="connected")
        db.add(conn)
        db.flush()
        pm = ProviderModel(
            provider_connection_id=conn.id,
            model_id="qwen3-fast-32k:latest",
            qualification_status="qualified",
            metadata_json=QUALIFIED_METADATA,
            is_available=True,
            generation_candidate=True,
        )
        db.add(pm)
        db.commit()

        model_stub = SimpleNamespace(
            id=pm.id,
            provider_connection_id=conn.id,
            provider_type="ollama",
            model_id="qwen3-fast-32k:latest",
        )
        architect = TeamArchitect(db, user)

        # Build 6 targets (2 requirements x 3 criteria): req-1 is on-domain rainwater, req-2 is off-domain
        passage = (
            "Rainwater harvesting systems size cistern storage capacity using catchment roof area, "
            "runoff coefficient, and local rainfall intensity with first-flush filtration devices."
        )
        dataset = {
            "verification_strategy": "direct",
            "requirements": [
                {
                    "id": "req-rain",
                    "context": "Rainwater harvesting engineering standards",
                    "topic": "rainwater",
                    "category": "DOMAIN_KNOWLEDGE",
                    "criteria": [
                        {"id": "req-rain:a", "kind": "applicability", "test": "Rainwater catchment sizing methodology"},
                        {"id": "req-rain:b", "kind": "capability", "test": "Cistern storage and first-flush filtration"},
                        {"id": "req-rain:c", "kind": "verification", "test": "Runoff coefficient validation"},
                    ],
                },
                {
                    "id": "req-off",
                    "context": "Quantum error correction",
                    "topic": "quantum",
                    "category": "DOMAIN_KNOWLEDGE",
                    "criteria": [
                        {"id": "req-off:a", "kind": "applicability", "test": "Surface code qubit threshold"},
                        {"id": "req-off:b", "kind": "capability", "test": "Syndrome extraction circuit"},
                        {"id": "req-off:c", "kind": "verification", "test": "Logical error rate benchmark"},
                    ],
                },
            ],
            "evidence": [
                {
                    "id": "source:rain-1",
                    "kind": "source",
                    "excerpt": passage,
                    "requirement_ids": ["req-rain", "req-off"],
                }
            ],
        }

        calls: list[dict] = []

        def fake_learning_json(self, model, data, job_deadline, cancelled, *, contract, fields, system, purpose,
                               progress=None, diagnostics=None, schema=None, validate_result=None):
            calls.append(data)
            assert "passages" in data
            assert len(data["targets"]) <= 3
            assessments = []
            for t in data["targets"]:
                is_rain = "rainwater" in t["claim_to_check"].casefold() or "cistern" in t["claim_to_check"].casefold() or "runoff" in t["claim_to_check"].casefold()
                assessments.append({
                    "ref": t["ref"],
                    "verdict": "SUPPORTS" if is_rain else "IRRELEVANT",
                    "span": 1 if is_rain else None,
                    "reason": "Direct rainwater engineering match." if is_rain else "Off-domain topic.",
                })
            parsed = DirectVerification.model_validate({"assessments": assessments})
            if validate_result:
                validate_result(parsed)
            if diagnostics is not None:
                diagnostics["provider_requests"] = 1
            return parsed

        monkeypatch.setattr(TeamArchitect, "_learning_json", fake_learning_json)
        res = architect._verify_learning(model_stub, dataset, monotonic() + 60.0, Event())
        assert len(calls) == 2  # 6 targets chunked cleanly into 2 x 3 sub-batches for Ollama
        assert res.diagnostics.get("sub_batches") == 2
        supported = [c for c in res.claims if c.verdict == "SUPPORTS"]
        rejected = [c for c in res.claims if c.verdict == "IRRELEVANT"]
        assert len(supported) == 3
        assert all(c.requirement_id == "req-rain" and c.quote == passage for c in supported)
        assert len(rejected) == 3
        assert all(c.requirement_id == "req-off" for c in rejected)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Group 2A: Thai Proposed Tools Matching & Ollama tools="unknown" Binding
# ---------------------------------------------------------------------------

def test_thai_brief_proposes_calculator_artifact_and_mcp_memory_without_stage2_tool_need():
    brief = (
        "ออกแบบทีมช่วยวิเคราะห์ธุรกิจ 3 ตัว: ผู้เชี่ยวชาญต้องคำนวณต้นทุน ผลรวม และเปอร์เซ็นต์กำไรด้วยตัวเลขแม่นยำ "
        "พร้อมส่งออกไฟล์สรุปเป็นรายงาน Markdown และเก็บความจำระยะยาวด้วยกราฟความรู้"
    )
    agent_ids = {"root": "id-root", "mgr": "id-mgr", "spec": "id-spec"}
    assignments = {
        "root": AgentResourceAssignment(
            agent_id="root", agent_name="ผู้ประสานงาน", role="root",
            tool_decision_reason="Coordination", missing_capabilities=[],
        ),
        "mgr": AgentResourceAssignment(
            agent_id="mgr", agent_name="ผู้ตรวจสอบ", role="manager",
            tool_decision_reason="Review", missing_capabilities=[],
        ),
        "spec": AgentResourceAssignment(
            agent_id="spec", agent_name="ผู้เชี่ยวชาญวิเคราะห์", role="specialist",
            tool_decision_reason="Generic summary", missing_capabilities=[],
        ),
    }
    agent_proposals = [
        SimpleNamespace(agent_id="id-root", tools=[], tool_need=None),
        SimpleNamespace(agent_id="id-mgr", tools=[], tool_need=None),
        SimpleNamespace(agent_id="id-spec", tools=[], tool_need=None),
    ]
    proposed = build_proposed_tools(
        agent_proposals=agent_proposals,
        agent_ids_by_key=agent_ids,
        assignments=assignments,
        catalog_tools={},
        installable_packages=installable_catalog_packages(),
        brief=brief,
    )
    ids = {p.proposal_tool_id for p in proposed}
    assert "create:builtin:calculator" in ids
    assert "install:artifact-output" in ids
    assert "install:mcp-memory" in ids


def test_chat_lifecycle_json_envelope_thai_proposes_calculator_and_artifact():
    envelope = json.dumps({
        "original_team_size_requirement": "Create exactly 3 agents.",
        "specification": {
            "objective": "ตรวจสอบการคำนวณ 17 * 23 + 5 โดยใช้เครื่องคิดเลขและจัดทำเอกสารสรุปเป็นไฟล์ Markdown",
            "tools": ["builtin calculator", "ไฟล์สรุป Markdown"],
            "deliverables": ["ผลลัพธ์การคำนวณ", "ไฟล์สรุป Markdown"],
            "constraints": ["ห้ามใช้ Cloud Model หรือบริการภายนอก"],
        },
    }, ensure_ascii=False)
    agent_ids = {"root": "id-r", "mgr": "id-m", "spec": "id-s"}
    assignments = {
        "spec": AgentResourceAssignment(
            agent_id="spec", agent_name="ผู้เชี่ยวชาญ", role="specialist",
            tool_decision_reason="No tools", missing_capabilities=[],
        ),
    }
    proposed = build_proposed_tools(
        agent_proposals=[SimpleNamespace(agent_id="id-s", tools=[], tool_need=None)],
        agent_ids_by_key=agent_ids,
        assignments=assignments,
        catalog_tools={},
        installable_packages=installable_catalog_packages(),
        brief=envelope,
    )
    ids = {p.proposal_tool_id for p in proposed}
    assert "create:builtin:calculator" in ids
    assert "install:artifact-output" in ids


def test_ollama_unknown_tools_binds_existing_tool_instead_of_model_compatibility_gap():
    agent_defs = {
        "spec": AgentDefinition(
            agent_id="spec",
            role="specialist",
            parent_id="mgr",
            name="ผู้เชี่ยวชาญการคำนวณ",
            system_instructions="คำนวณต้นทุนและเปอร์เซ็นต์ด้วยเครื่องคิดเลข",
            responsibilities=["คำนวณ 17 * 23 + 5"],
            input_contract={"task": "string"},
            output_contract={"result": "string"},
            capabilities=["perform-calculations"],
            model_selection=ModelRegistryEntry(
                provider_connection_id="conn-ollama",
                model_id="qwen3-fast-32k:latest",
                roles=["root", "manager", "specialist"],
                supports_tools=True,  # chosen.tools != "unsupported"
            ),
        ),
    }
    existing_calc = ToolRegistryEntry(
        id="tool-calc-1",
        name="Calculator",
        tool_type="builtin",
        description="Deterministic math calculator",
        capabilities=["calculator"],
        input_schema={"type": "object", "properties": {"expression": {"type": "string"}}},
        enabled=True,
        connected=True,
        authorized=True,
    )
    assignments, missing = assign_capabilities_skills_tools(
        agent_definitions=agent_defs,
        tool_registry=[existing_calc],
        skill_registry=[],
    )
    assert not any(m.kind == "model_compatibility" for m in missing)
    assert any(t["id"] == "tool-calc-1" for t in assignments["spec"].tools_assigned)


# ---------------------------------------------------------------------------
# Group 2B: Stage-2 Local Model Normalization & Repair (agent_validation_failed)
# ---------------------------------------------------------------------------

def test_normalize_stage2_batch_repairs_renamed_key_extra_fields_and_thai_capabilities():
    slot_by_key = {
        "spec": BlueprintAgentSlot(
            agent_id="spec",
            role="specialist",
            parent_id="mgr",
            name="ผู้เชี่ยวชาญคำนวณและสร้างไฟล์",
            responsibilities=["คำนวณ 17 * 23 + 5", "สร้างไฟล์ Markdown สรุปผล"],
            task_summary="คำนวณตัวเลขและสร้างไฟล์สรุป Markdown",
        ),
    }
    # Simulate noisy local Ollama output: wrong key 'specialist_1', forbidden extra keys,
    # non-ASCII Thai capabilities, missing review, invalid tool_need excerpt
    raw_from_local_llm = {
        "agents": [
            {
                "key": "specialist_1",
                "name": "Extra forbidden field",
                "role": "specialist",
                "instructions": "Calculate arithmetic values accurately and generate a markdown report.",
                "review": "",
                "capabilities": ["คำนวณต้นทุน", "สร้างไฟล์สรุป", "network-design"],
                "tool_need": {"kind": "builtin", "operation": "calc", "brief_excerpt": "not in brief"},
                "tools": [{"tool_id": "nonexistent-tool", "reason": "hallucinated"}],
            }
        ]
    }
    brief = "สร้างทีมคำนวณตัวเลข 17 * 23 + 5 และสร้างไฟล์ Markdown สรุปผล"
    norm_brief = " ".join(brief.casefold().split())
    repaired = normalize_stage2_batch_output(
        raw_from_local_llm,
        expected_keys=["spec"],
        slot_by_key=slot_by_key,
        normalized_brief=norm_brief,
        allowed_tool_ids=set(),
    )
    validated = Stage2AgentBatchOutput.model_validate(repaired)
    assert len(validated.agents) == 1
    agent = validated.agents[0]
    assert agent.key == "spec"
    assert agent.tool_need is None
    assert agent.tools == []
    assert "network-design" not in agent.capabilities
    assert "perform-calculations" in agent.capabilities
    assert "generate-file-artifacts" in agent.capabilities
    errs = validate_agent_contract(agent, allowed_tool_ids=set(), normalized_brief=norm_brief)
    assert errs == []
