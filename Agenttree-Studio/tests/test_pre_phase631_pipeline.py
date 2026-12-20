"""Pre-Phase 6.3.1 Comprehensive Test Suite — All 15 Required Test Cases (Evidence Integrity + 6-Stage Team Pipeline)."""

from __future__ import annotations

from datetime import timedelta

from backend.learning import akaa, rksa
from backend.learning.contracts import Requirements, SourceEvidence
from backend.learning.evidence_integrity import (
    EvidenceEvaluationPolicy,
    KnowledgeStatus,
    SufficiencyGateStatus,
    build_knowledge_package,
    deduplicate_evidence_items,
    determine_sufficiency_gate,
    evaluate_evidence_5d,
)
from backend.models.common import utc_now
from backend.services.team_pipeline import (
    AgentDefinition,
    BlueprintAgentSlot,
    ModelRegistryEntry,
    SkillRegistryEntry,
    TaskNode,
    TeamBlueprint,
    ToolRegistryEntry,
    assemble_team_definition,
    assign_capabilities_skills_tools,
    build_dependency_dag,
)


def _req(req_id: str, domain: str = "network", topic: str = "network_segmentation",
         priority: str = "required", weight: float = 3.0) -> rksa.Requirement:
    return rksa.Requirement(
        id=req_id,
        description=f"Design {topic} for {domain} with VLAN routing and review",
        domain=domain,
        topic=topic,
        priority=priority,
        weight=weight,
        criteria=(
            rksa.Criterion(id=f"{req_id}:applicability", kind="applicability", description="Applicable", mandatory=True),
            rksa.Criterion(id=f"{req_id}:capability", kind="capability", description="Capability", mandatory=True),
            rksa.Criterion(id=f"{req_id}:verification", kind="verification", description="Verification", mandatory=True),
        ),
    )


def _validated_ev(ev_id: str, domain: str = "network", topic: str = "network_segmentation",
                  text: str | None = None, reason: str | None = None, kind: str = "experience", source=None):
    return akaa.Evidence(
        id=ev_id,
        kind=kind,
        domain=domain,
        topic=topic,
        text=text or "Network specialist handles VLAN segmentation routing design and performs validation review audit.",
        verified_at=utc_now(),
        source=source,
        reason=reason,
    )


def _model(roles=("root", "manager", "specialist"), supports_tools: bool = True) -> ModelRegistryEntry:
    return ModelRegistryEntry(
        provider_connection_id="prov-1", model_id="qwen3-fast-32k:latest",
        roles=list(roles), supports_tools=supports_tools,
    )


# ---------------------------------------------------------------------------
# Case 1: Validated prior experience -> ACCEPTED & READY
# ---------------------------------------------------------------------------
def test_01_validated_prior_experience_accepted_and_ready():
    req = _req("r1", priority="critical", weight=5.0)
    spec = rksa.Specification(objective="Enterprise VLAN segmentation", domains=("network",), requirements=(req,))
    ev = _validated_ev("experience:case-validated-1:network")
    mappings = akaa.verify(spec, [ev])
    decision = rksa.evaluate(spec, mappings, threshold=90.0)
    assert decision.sufficient is True

    eval_rec = evaluate_evidence_5d(
        requirement=req, item=ev, supported_criteria_count=3, total_mandatory_criteria=3,
        corroborating_sources=1, lexical_overlap=0.7, freshness_days=90,
    )
    assert eval_rec.status == KnowledgeStatus.ACCEPTED
    pkg = build_knowledge_package(spec=spec, decision=decision, evidence=[ev], mappings=mappings,
                                  evaluations=[eval_rec], iterations=[], termination="internal_sufficient")
    assert pkg.sufficiency_status == SufficiencyGateStatus.READY
    assert len(pkg.accepted_evidence) == 1
    assert pkg.status_counts["accepted"] == 1


# ---------------------------------------------------------------------------
# Case 2: Data exists but insufficient coverage -> INSUFFICIENT_EVIDENCE
# ---------------------------------------------------------------------------
def test_02_existing_data_with_insufficient_coverage():
    req = _req("r2", priority="required", weight=3.0)
    spec = rksa.Specification(objective="Enterprise VLAN segmentation", domains=("network",), requirements=(req,))
    ev = _validated_ev("experience:case-partial:network", text="Basic VLAN overview without any roles or tests.")
    eval_rec = evaluate_evidence_5d(
        requirement=req, item=ev, supported_criteria_count=0, total_mandatory_criteria=3,
        corroborating_sources=1, lexical_overlap=0.5, freshness_days=90,
    )
    assert eval_rec.status == KnowledgeStatus.INSUFFICIENT_EVIDENCE
    decision = rksa.evaluate(spec, [], threshold=90.0)
    pkg = build_knowledge_package(spec=spec, decision=decision, evidence=[ev], mappings=[],
                                  evaluations=[eval_rec], iterations=[], termination="incomplete")
    assert pkg.sufficiency_status == SufficiencyGateStatus.READY_WITH_GAPS
    assert pkg.accepted_evidence == []
    assert len(pkg.missing_requirements) == 1


# ---------------------------------------------------------------------------
# Case 3: No prior experience -> external primary source accepted
# ---------------------------------------------------------------------------
def test_03_no_prior_experience_external_primary_source_verified():
    req = _req("r3", priority="critical", weight=5.0)
    spec = rksa.Specification(objective="VLAN segmentation external", domains=("network",), requirements=(req,))
    src = SourceEvidence(
        title="NIST Network Segmentation", url="https://csrc.nist.gov/vlan",
        query="VLAN segmentation", content_hash="a" * 64, retrieved_at=utc_now().isoformat(),
        reliability="primary", license="US-GOV-PD",
        excerpt="VLAN segmentation design requires specialist role assignment and validation audit review.",
    )
    ev = _validated_ev("source:nist-1", kind="source", text=src.excerpt, source=src)
    eval_rec = evaluate_evidence_5d(
        requirement=req, item=ev, supported_criteria_count=3, total_mandatory_criteria=3,
        corroborating_sources=1, lexical_overlap=0.8, freshness_days=90,
    )
    assert eval_rec.status == KnowledgeStatus.ACCEPTED
    assert eval_rec.scores.reliability >= 0.85


# ---------------------------------------------------------------------------
# Case 4: Partial search results -> READY_WITH_GAPS (critical met, non-critical missing)
# ---------------------------------------------------------------------------
def test_04_partial_search_results_ready_with_gaps():
    r_crit = _req("r-crit", topic="network_segmentation", priority="critical", weight=5.0)
    r_opt = _req("r-opt", topic="monitoring", priority="optional", weight=1.0)
    spec = rksa.Specification(objective="Network with optional monitoring", domains=("network",), requirements=(r_crit, r_opt))
    mappings = [
        rksa.Mapping(requirement_id="r-crit", criterion_id=f"r-crit:{k}", evidence_id="source:s1",
                     disposition="supported", reason="anchored_semantic", quote="VLAN segmentation verified quote")
        for k in ("applicability", "capability", "verification")
    ]
    decision = rksa.evaluate(spec, mappings, threshold=90.0)
    gate, crit_missing, non_crit_missing = determine_sufficiency_gate(decision, spec)
    assert decision.coverage < 90.0
    assert gate == SufficiencyGateStatus.READY_WITH_GAPS
    assert crit_missing == []
    assert non_crit_missing == ["r-opt"]


# ---------------------------------------------------------------------------
# Case 5: Search finds nothing -> BLOCKED and zero fabricated evidence
# ---------------------------------------------------------------------------
def test_05_search_finds_no_data_blocked_no_fabrication():
    req = _req("r-crit-empty", priority="critical", weight=5.0)
    spec = rksa.Specification(objective="Critical requirement with zero evidence", domains=("network",), requirements=(req,))
    decision = rksa.evaluate(spec, [], threshold=90.0)
    pkg = build_knowledge_package(spec=spec, decision=decision, evidence=[], mappings=[],
                                  evaluations=[], iterations=[{"iteration": 1, "query": "test", "coverage": 0}],
                                  termination="no_useful_sources")
    assert pkg.sufficiency_status == SufficiencyGateStatus.BLOCKED
    assert pkg.accepted_evidence == []
    assert pkg.critical_missing_ids == ["r-crit-empty"]


# ---------------------------------------------------------------------------
# Case 6: Duplicate experiences across domains & 3 criteria deduplicated (preserving distinct IDs!)
# ---------------------------------------------------------------------------
def test_06_duplicate_experiences_deduplicated_preserving_distinct_sources():
    req = _req("r-dup", priority="required", weight=3.0)
    spec = rksa.Specification(objective="Enterprise VLAN", domains=("network",), requirements=(req,))
    # Same experience case-A repeated across two domains + distinct experience case-B with similar text
    ev_a1 = _validated_ev("experience:case-A:network", reason="provisional_experience")
    ev_a2 = _validated_ev("experience:case-A:software", reason="provisional_experience")
    ev_b1 = _validated_ev("experience:case-B:network", reason="provisional_experience")

    deduped, removed = deduplicate_evidence_items([ev_a1, ev_a2, ev_b1])
    assert removed == 1
    assert len(deduped) == 2  # case-A kept once, distinct case-B preserved!

    # akaa.verify() must emit ONLY ONE rejection per unique provisional experience (NOT 3x per criterion!)
    mappings = akaa.verify(spec, deduped)
    case_a_mappings = [m for m in mappings if m.evidence_id == "experience:case-A:network"]
    assert len(case_a_mappings) == 1
    assert case_a_mappings[0].reason == "provisional_experience"


# ---------------------------------------------------------------------------
# Case 7: Pending (provisional) experience never counted as accepted or sent as confirmed
# ---------------------------------------------------------------------------
def test_07_pending_experience_excluded_from_accepted_evidence():
    req = _req("r-pend", priority="critical", weight=5.0)
    spec = rksa.Specification(objective="Network with pending draft", domains=("network",), requirements=(req,))
    ev = _validated_ev("experience:draft-1:network", reason="provisional_experience")
    mappings = akaa.verify(spec, [ev])
    decision = rksa.evaluate(spec, mappings, threshold=90.0)
    eval_rec = evaluate_evidence_5d(
        requirement=req, item=ev, supported_criteria_count=0, total_mandatory_criteria=3,
        corroborating_sources=0, lexical_overlap=0.9, freshness_days=90, title="Draft Network Team",
    )
    assert eval_rec.status == KnowledgeStatus.PENDING_EVALUATION
    pkg = build_knowledge_package(spec=spec, decision=decision, evidence=[ev], mappings=mappings,
                                  evaluations=[eval_rec], iterations=[], termination="incomplete")
    assert pkg.accepted_evidence == []
    assert len(pkg.pending_candidates) == 1
    assert pkg.status_counts["accepted"] == 0
    assert pkg.status_counts["pending"] == 1


# ---------------------------------------------------------------------------
# Case 8: Critical requirement missing -> BLOCKED
# ---------------------------------------------------------------------------
def test_08_missing_critical_requirement_blocks_sufficiency_gate():
    r_crit = _req("crit-1", topic="disaster_recovery", priority="critical", weight=5.0)
    r_norm = _req("norm-1", topic="network_segmentation", priority="required", weight=95.0)
    spec = rksa.Specification(objective="Critical DR missing", domains=("network",), requirements=(r_crit, r_norm))
    mappings = [
        rksa.Mapping(requirement_id="norm-1", criterion_id=f"norm-1:{k}", evidence_id="ev-1",
                     disposition="supported", reason="anchored_fact", quote="Supported network fact")
        for k in ("applicability", "capability", "verification")
    ]
    decision = rksa.evaluate(spec, mappings, threshold=90.0)
    gate, crit_missing, _ = determine_sufficiency_gate(decision, spec)
    assert decision.coverage == 95.0
    assert gate == SufficiencyGateStatus.BLOCKED
    assert crit_missing == ["crit-1"]


# ---------------------------------------------------------------------------
# Cases 9, 10, 11, 12, 13, 14: Stage 3 Intelligent Capability, Skill & Tool Assignment
# ---------------------------------------------------------------------------
def _agent(aid: str, role: str, name: str, instructions: str, caps: list[str],
           parent_id: str | None = None, supports_tools: bool = True) -> AgentDefinition:
    return AgentDefinition(
        agent_id=aid, role=role, parent_id=parent_id, name=name,
        system_instructions=instructions,
        responsibilities=[instructions],
        input_contract={"type": "object"}, output_contract={"type": "object"},
        capabilities=caps,
        model_selection=_model(roles=(role,), supports_tools=supports_tools),
    )


def test_09_to_14_intelligent_skill_and_tool_assignment():
    skill_registry = [
        SkillRegistryEntry(id="sk-doc", name="Document Authoring Guide", domain="documentation",
                           tags=["pdf", "document", "editorial", "writing"],
                           instructions="Structure reports with executive summary, tables, and references."),
        SkillRegistryEntry(id="sk-rev", name="Architecture Review Rubric", domain="review",
                           tags=["review", "strategy", "audit"],
                           instructions="Check completeness, security constraints, and consistency."),
    ]
    tool_registry = [
        ToolRegistryEntry(id="t-pdf", name="PDF Report Generator", tool_type="mcp",
                          description="Create PDF files from structured markdown",
                          capabilities=["pdf", "file_export"], input_schema={"type": "object"}),
        ToolRegistryEntry(id="t-calc", name="Safe Calculator", tool_type="builtin",
                          description="Evaluate arithmetic formulas",
                          capabilities=["calculator", "math"], input_schema={"type": "object"}),
        ToolRegistryEntry(id="t-lookup", name="Local Inventory Lookup", tool_type="builtin",
                          description="Look up server inventory records",
                          capabilities=["local_data_lookup", "lookup"], input_schema={"type": "object"}),
        ToolRegistryEntry(id="t-unauth-api", name="Restricted External API", tool_type="http_api",
                          description="Fetch record from external api",
                          capabilities=["http_api", "lookup"], input_schema={"type": "object"},
                          requires_credentials=True, has_credentials=False, authorized=True),
    ]

    # Case 9: Agent not needing any Tool
    a_no_tool = _agent("a9", "root", "Strategy Root", "Coordinate team goals and synthesize final prose response.", ["planning"])
    # Case 10: Agent needing PDF file generation Tool + Document Skill
    a_pdf = _agent("a10", "specialist", "PDF Publisher", "Write executive document and generate PDF report file.", ["pdf", "document"], parent_id="m1")
    # Case 11: Agent needing multiple Tools (Calculator + Local Lookup)
    a_multi = _agent("a11", "specialist", "Sizing Analyst", "Lookup server inventory records and calculate bandwidth sizing formulas.", ["inventory", "math"], parent_id="m1")
    # Case 12: Agent needing Skills ONLY, NO Tools
    a_skill_only = _agent("a12", "manager", "Editorial Review Manager", "Review architecture quality and editorial writing consistency.", ["review", "writing"], parent_id="a9")
    # Case 13: Agent needing a Tool NOT in registry (knowledge_graph MCP absent from this registry)
    a_missing_tool = _agent("a13", "specialist", "Graph Specialist", "Query the knowledge graph entity memory via mcp memory.", ["graph"], parent_id="m1")

    assignments, missing = assign_capabilities_skills_tools(
        agent_definitions={a.agent_id: a for a in (a_no_tool, a_pdf, a_multi, a_skill_only, a_missing_tool)},
        tool_registry=tool_registry,
        skill_registry=skill_registry,
    )

    # Case 9: Zero tools assigned, explicit not-required reason
    assert assignments["a9"].tools_required is False
    assert assignments["a9"].tools_assigned == []
    assert "No executable Tool required" in assignments["a9"].tool_decision_reason

    # Case 10: PDF Tool + Document Skill assigned
    assert assignments["a10"].tools_required is True
    assert [t["id"] for t in assignments["a10"].tools_assigned] == ["t-pdf"]
    assert any(s["id"] == "sk-doc" for s in assignments["a10"].skills_assigned)

    # Case 11: Multiple Tools assigned (Calculator + Lookup)
    assert {t["id"] for t in assignments["a11"].tools_assigned} == {"t-calc", "t-lookup"}

    # Case 12: Skills assigned, NO Tools assigned
    assert len(assignments["a12"].skills_assigned) >= 1
    assert assignments["a12"].tools_required is False
    assert assignments["a12"].tools_assigned == []

    # Case 13: Missing Tool reported cleanly, NO fake tool created!
    assert assignments["a13"].tools_assigned == []
    assert any(m.kind == "tool" and m.requested_capability == "knowledge_graph" for m in assignments["a13"].missing_capabilities)

    # Case 14: Tool lacking credentials/permission MUST NOT be assigned
    a_creds = _agent("a14", "specialist", "API Fetcher", "Fetch record via external api query.", ["api"], parent_id="m1")
    cred_assignments, cred_missing = assign_capabilities_skills_tools(
        agent_definitions={"a14": a_creds},
        tool_registry=[tool_registry[3]],  # Only Restricted External API (missing credentials!)
        skill_registry=[],
    )
    assert cred_assignments["a14"].tools_assigned == []
    assert any(m.kind == "credentials" for m in cred_missing)


# ---------------------------------------------------------------------------
# Case 15: Full Multi-Agent Team Assembly with Dependencies (DAG) & 9-Stage Trace
# ---------------------------------------------------------------------------
def test_15_multi_agent_team_assembly_with_dag_and_9_stage_trace():
    req = _req("r-15", priority="critical", weight=5.0)
    spec = rksa.Specification(objective="Enterprise IT Architecture Team", domains=("network",), requirements=(req,))
    ev = _validated_ev("experience:validated-15:network")
    mappings = akaa.verify(spec, [ev])
    decision = rksa.evaluate(spec, mappings, threshold=90.0)
    eval_rec = evaluate_evidence_5d(
        requirement=req, item=ev, supported_criteria_count=3, total_mandatory_criteria=3,
        corroborating_sources=1, lexical_overlap=0.75, freshness_days=90,
    )
    pkg = build_knowledge_package(spec=spec, decision=decision, evidence=[ev], mappings=mappings,
                                  evaluations=[eval_rec], iterations=[], termination="internal_sufficient")

    blueprint = TeamBlueprint(
        team_objective="Enterprise IT Architecture Team",
        agent_count=4,
        agents=[
            BlueprintAgentSlot(agent_id="root-1", role="root", name="Chief Architect", responsibilities=["Final planning and synthesis"], task_summary="Lead"),
            BlueprintAgentSlot(agent_id="mgr-1", role="manager", parent_id="root-1", name="Infra Manager", responsibilities=["Decompose and review infra tasks"], task_summary="Manage"),
            BlueprintAgentSlot(agent_id="spec-1", role="specialist", parent_id="mgr-1", name="Sizing Specialist", responsibilities=["Calculate network sizing formulas"], task_summary="Size"),
            BlueprintAgentSlot(agent_id="spec-2", role="specialist", parent_id="mgr-1", name="Doc Specialist", responsibilities=["Generate PDF architecture report"], task_summary="Publish"),
        ],
    )
    agents = {
        "root-1": _agent("root-1", "root", "Chief Architect", "Lead overall planning and final architecture review.", ["planning"]),
        "mgr-1": _agent("mgr-1", "manager", "Infra Manager", "Coordinate infrastructure specialists and review outputs.", ["infrastructure"], parent_id="root-1"),
        "spec-1": _agent("spec-1", "specialist", "Sizing Specialist", "Calculate capacity and bandwidth sizing formulas.", ["sizing", "math"], parent_id="mgr-1"),
        "spec-2": _agent("spec-2", "specialist", "Doc Specialist", "Compile final report and generate PDF document.", ["pdf", "documentation"], parent_id="mgr-1"),
    }
    tools = [
        ToolRegistryEntry(id="t-calc", name="Safe Calculator", tool_type="builtin", capabilities=["calculator", "math"], input_schema={"type": "object"}),
        ToolRegistryEntry(id="t-pdf", name="PDF Exporter", tool_type="mcp", capabilities=["pdf"], input_schema={"type": "object"}),
    ]
    skills = [
        SkillRegistryEntry(id="sk-doc", name="Tech Report Standard", domain="documentation", tags=["pdf", "report"], instructions="Include RTO/RPO summary."),
    ]
    tasks = [
        TaskNode(task_id="t1-size", owner_agent_id="spec-1", reviewer_agent_id="mgr-1", description="Compute sizing", depends_on=[]),
        TaskNode(task_id="t2-pdf", owner_agent_id="spec-2", reviewer_agent_id="mgr-1", description="Export PDF", depends_on=["t1-size"]),
        TaskNode(task_id="t3-final", owner_agent_id="root-1", reviewer_agent_id="root-1", description="Final signoff", depends_on=["t2-pdf"]),
    ]

    assembled = assemble_team_definition(
        knowledge_package=pkg,
        blueprint=blueprint,
        agent_definitions=agents,
        tool_registry=tools,
        skill_registry=skills,
        task_nodes=tasks,
    )
    assert assembled.backend_confirmed is True
    assert assembled.validation.valid is True
    assert assembled.dependency_dag.has_cycle is False
    assert assembled.dependency_dag.parallel_groups == [["t1-size"], ["t2-pdf"], ["t3-final"]]
    assert [s.stage for s in assembled.execution_trace] == [
        "learning_retrieval", "evidence_evaluation", "knowledge_sufficiency",
        "team_blueprint", "agent_definition", "capability_assignment",
        "dependency_mapping", "team_validation", "team_assembly",
    ]

    # Verify cycle detection rejects cyclic dependency graphs!
    cyclic = build_dependency_dag([
        TaskNode(task_id="a", owner_agent_id="spec-1", description="A", depends_on=["b"]),
        TaskNode(task_id="b", owner_agent_id="spec-2", description="B", depends_on=["a"]),
    ])
    assert cyclic.has_cycle is True
    assert set(cyclic.cycle_nodes) == {"a", "b"}
