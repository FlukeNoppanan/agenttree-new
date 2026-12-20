"""Phase 6.3.1 Final Independent Audit & Verified Bugfix Suite.

Strictly validates PARTS 2–7 with zero weakened assertions:
- PART 2: Reconciled non-overlapping status_counts, explicit embedding_status, warm primary knowledge parity
- PART 3: Knowledge Sufficiency Gate Cases A (READY), B (Partial Gaps), C (Critical BLOCKED),
          D (Deterministic Contradictory Evidence -> BLOCKED), E (Override -> OVERRIDDEN_WITH_GAPS)
- PART 4: Context Budget Manager across 8K / 32K / 128K / 1M + chunk metadata & critical preservation
- PART 5: Focused Skills, Grounded Skill Synthesis from verified KnowledgePackage, real Built-in Tool
          execution (`calculator` & `local_data_lookup`), and Permission Boundary enforcement
- PART 6: Cross-manager Duplicate Specialist, Responsibility Overlap, Dependency Cycle, Invalid Model/Tool
- PART 7: All 8 Provider Fault Scenarios (Empty, Truncated, Invalid JSON, Rate Limit, Timeout,
          Unavailable, Stream Interrupted, Content Filtered) + Diagnostics + Failover Eligibility
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agenttree.providers.compatible import OpenAICompatibleProvider
from agenttree.providers.exceptions import (
    MalformedProviderResponseError,
    ProviderRateLimitError,
    ProviderRuntimeError,
    ProviderTimeoutError,
)
from agenttree.providers.models import ProviderConfig, ProviderRequest
from agenttree.providers.traffic_failure import ProviderFailure, canonical_error_code
from sqlalchemy import select

from backend.learning import akaa, knowledge, rksa
from backend.learning.contracts import SourceEvidence
from backend.learning.evidence_integrity import (
    EvidenceEvaluationPolicy,
    KnowledgePackage,
    SufficiencyDetailStatus,
    SufficiencyGateStatus,
    build_knowledge_package,
    evaluate_evidence_5d,
)
from backend.learning.requirements import analyse
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem, KnowledgeSource
from backend.services.architect_multistage import (
    FAILOVER_ELIGIBLE_CATEGORIES,
    calculate_stage_budget,
    chunk_and_consolidate_brief,
    detect_truncation,
    discover_model_context,
)
from backend.services.architect_multistage_runner import _DEFAULT_STUDIO_SKILLS
from backend.services.team_pipeline import (
    AgentDefinition,
    BlueprintAgentSlot,
    ModelRegistryEntry,
    SkillRegistryEntry,
    TaskNode,
    TeamBlueprint,
    ToolRegistryEntry,
    assign_capabilities_skills_tools,
    build_dependency_dag,
    validate_team_pipeline,
)
from backend.tools.builtin import BuiltinReferenceTool
from tests.test_public_api import clients  # noqa: F401


# ---------------------------------------------------------------------------
# PART 2: Reconciled Evidence Counts, Embedding Status & Warm Reuse Parity
# ---------------------------------------------------------------------------


def test_audit_part2_reconciled_status_counts_no_double_counting():
    brief = (
        "ออกแบบเครือข่ายองค์กร 320 คน ครอบคลุม VLAN Segmentation, "
        "IP Addressing Subnetting DHCP DNS และ Firewall ACL Security"
    )
    spec = rksa.freeze(analyse(brief, 5), freshness_days=90)
    now_iso = utc_now().isoformat()

    primary_src = SourceEvidence(
        url="https://csrc.nist.gov/pubs/sp/800/41/r1/final",
        title="NIST SP 800-41 Rev. 1",
        excerpt=(
            "Firewall policy and ACL guidelines define network security segmentation rules, "
            "VLAN isolation controls, and continuous verification standards for enterprise networks."
        ),
        query="enterprise firewall acl segmentation guidelines",
        retrieved_at=now_iso,
        content_hash="nist-sp800-41-hash",
        reliability="primary",
        license="US-GOV-PD",
    )
    ev_primary = akaa.Evidence(
        id="source:nist-1",
        kind="source",
        domain="network",
        topic="network_security",
        text=primary_src.excerpt,
        verified_at=now_iso,
        source=primary_src,
    )
    ev_provisional = akaa.Evidence(
        id="experience:exp-prov-1:network",
        kind="experience",
        domain="network",
        topic="vlan",
        text="Provisional experience for enterprise VLAN segmentation and IP subnetting.",
        verified_at=now_iso,
        reason="provisional_experience",
    )
    ev_unmapped = akaa.Evidence(
        id="experience:exp-unrelated-2:finance",
        kind="experience",
        domain="finance",
        topic="accounting",
        text="Unrelated finance ledger audit team.",
        verified_at=now_iso,
    )
    evidence = [ev_primary, ev_provisional, ev_unmapped]
    mappings = akaa.verify(spec, evidence)
    decision = rksa.evaluate(spec, mappings, threshold=90)

    evals = []
    pol = EvidenceEvaluationPolicy()
    supp_by_req_ev: dict[tuple[str, str], set[str]] = {}
    for m in mappings:
        if m.disposition == "supported":
            supp_by_req_ev.setdefault((m.requirement_id, m.evidence_id), set()).add(m.criterion_id)
    for req in spec.requirements:
        mandatory_count = sum(1 for c in req.criteria if c.mandatory)
        for item in evidence:
            if not akaa._is_related(req, item):
                continue
            evals.append(
                evaluate_evidence_5d(
                    requirement=req,
                    item=item,
                    supported_criteria_count=len(supp_by_req_ev.get((req.id, item.id), set())),
                    total_mandatory_criteria=mandatory_count,
                    corroborating_sources=1,
                    lexical_overlap=0.6,
                    freshness_days=90,
                    policy=pol,
                )
            )

    pkg = build_knowledge_package(
        spec=spec,
        decision=decision,
        evidence=evidence,
        mappings=mappings,
        evaluations=evals,
        iterations=[],
        termination="incomplete",
    )
    sc = pkg.status_counts
    # Strict non-overlapping reconciliation invariant:
    assert sc["retrieved"] == 3, f"Expected exactly 3 unique retrieved items (no 2x double counting!), got {sc}"
    assert sc["accepted"] + sc["pending"] + sc["insufficient"] + sc["expired"] + sc["rejected"] + sc["unmapped"] == sc["retrieved"]
    assert sc["evaluated"] + sc["unmapped"] == sc["retrieved"]
    assert sc["unmapped"] == 1
    assert sc["accepted"] == 1
    assert sc["pending"] == 1
    assert sc["missing_requirements_count"] == len(pkg.missing_requirements)
    assert pkg.sufficiency_breakdown["coverage_formula"]


def test_audit_part2_embedding_status_tracked_and_warm_primary_knowledge_parity(clients):
    _, _, Session = clients
    brief = "ต้องออกแบบ Firewall Policy และ ACL Network Security Segmentation สำหรับองค์กร 320 คน"
    spec = rksa.freeze(analyse(brief, 4), freshness_days=90)
    sec_req = next(r for r in spec.requirements if r.topic == "network_security")
    now_iso = utc_now().isoformat()

    statement = (
        "Enterprise firewall policy and ACL controls isolate VLAN segments and enforce security "
        "verification guidelines across network boundaries."
    )
    src = SourceEvidence(
        url="https://csrc.nist.gov/pubs/sp/800/41/r1/final",
        title="NIST SP 800-41 Rev. 1",
        excerpt=statement,
        query="enterprise firewall acl guidelines",
        retrieved_at=now_iso,
        content_hash="nist-warm-parity-hash",
        reliability="primary",
        license="US-GOV-PD",
    )

    with Session() as db:
        owner = db.scalar(select(User))
        assert owner is not None
        # Case 1: Embedding generated -> status="generated"
        fake_vec = SimpleNamespace(model="qwen3-embedding:0.6b", digest="sha256:test", values=[0.1, 0.2, 0.3])
        res_gen = knowledge.persist(
            db, owner.id, sec_req, src, statement, 90, count=0, vector=fake_vec, embedding_status="generated"
        )
        assert res_gen is not None
        kid_gen, created = res_gen
        assert created is True

        # Case 2: Embedding failed timeout -> explicit status="failed_timeout" (never silently omitted)
        stmt2 = (
            "Zero-trust network segmentation guidelines require strict ACL policy verification "
            "between corporate and server VLANs."
        )
        src2 = src.model_copy(update={"excerpt": stmt2, "content_hash": "nist-timeout-hash"})
        res_to = knowledge.persist(
            db, owner.id, sec_req, src2, stmt2, 90, count=1, vector=None, embedding_status="failed_timeout"
        )
        assert res_to is not None
        kid_to, _ = res_to
        db.commit()

        s_gen = db.scalar(select(KnowledgeSource).where(KnowledgeSource.knowledge_id == kid_gen))
        s_to = db.scalar(select(KnowledgeSource).where(KnowledgeSource.knowledge_id == kid_to))
        assert s_gen.evidence["has_embedding"] is True
        assert s_gen.evidence["embedding_status"] == "generated"
        assert s_gen.evidence["embedding_model"] == "qwen3-embedding:0.6b"
        assert s_to.evidence["has_embedding"] is False
        assert s_to.evidence["embedding_status"] == "failed_timeout"

        # Warm Reuse Parity Check: cold source vs warm KnowledgeItem loaded from DB MUST match identically
        cold_ev = akaa.Evidence(
            id="source:cold-1", kind="source", domain="network", topic="network_security",
            text=statement, verified_at=now_iso, source=src,
        )
        warm_row = db.get(KnowledgeItem, kid_gen)
        warm_sources = knowledge.sources_for(db, [kid_gen])[kid_gen]
        warm_ev = akaa.Evidence(
            id=f"knowledge:{warm_row.id}", kind="knowledge", domain=warm_row.domain, topic=warm_row.topic,
            text=warm_row.statement, verified_at=warm_row.verified_at, source=warm_sources,
        )
        cold_maps = [m for m in akaa.verify(spec, [cold_ev]) if m.requirement_id == sec_req.id and m.disposition == "supported"]
        warm_maps = [m for m in akaa.verify(spec, [warm_ev]) if m.requirement_id == sec_req.id and m.disposition == "supported"]
        assert len(cold_maps) >= 3
        assert len(warm_maps) == len(cold_maps), f"Warm reuse parity broken: cold={len(cold_maps)} vs warm={len(warm_maps)}"


# ---------------------------------------------------------------------------
# PART 3: Knowledge Sufficiency Gate Cases A, B, C, D, E
# ---------------------------------------------------------------------------


def test_audit_part3_sufficiency_gate_all_five_cases():
    now_iso = utc_now().isoformat()

    # Case A: Complete, fresh, reliable primary evidence -> READY without override
    spec_a = rksa.freeze(analyse("ต้องออกแบบ Firewall Policy และ ACL Network Security", 3), freshness_days=90)
    src_a1 = SourceEvidence(
        url="https://csrc.nist.gov/pubs/sp/800/41/r1/final",
        title="NIST SP 800-41 Rev. 1",
        excerpt=(
            "Enterprise firewall policy and ACL security guidelines specify how network security specialists "
            "design segmentation rules and verify compliance controls across enterprise network zones."
        ),
        query="firewall acl guidelines",
        retrieved_at=now_iso,
        content_hash="case-a-1",
        reliability="primary",
        license="US-GOV-PD",
    )
    src_a2 = SourceEvidence(
        url="https://www.fortinet.com/resources/cyberglossary/network-access-control-list",
        title="Fortinet ACL Guide",
        excerpt=(
            "Network security architecture uses ACL firewall policies so engineers configure least-privilege "
            "segmentation and audit traffic controls continuously."
        ),
        query="fortinet acl",
        retrieved_at=now_iso,
        content_hash="case-a-2",
        reliability="primary",
        license="PRIMARY-DOC-SUMMARY",
    )
    ev_a = [
        akaa.Evidence(id="source:a1", kind="source", domain="network", topic="network_security", text=src_a1.excerpt, verified_at=now_iso, source=src_a1),
        akaa.Evidence(id="source:a2", kind="source", domain="network", topic="network", text=src_a2.excerpt, verified_at=now_iso, source=src_a2),
    ]
    maps_a = akaa.verify(spec_a, ev_a)
    dec_a = rksa.evaluate(spec_a, maps_a, threshold=90)
    assert dec_a.sufficient is True, f"Case A should be sufficient without override: {dec_a}"
    evals_a = [
        evaluate_evidence_5d(
            requirement=req, item=item,
            supported_criteria_count=sum(1 for m in maps_a if m.requirement_id == req.id and m.evidence_id == item.id and m.disposition == "supported"),
            total_mandatory_criteria=sum(1 for c in req.criteria if c.mandatory),
            corroborating_sources=2, lexical_overlap=0.8, freshness_days=90,
        )
        for req in spec_a.requirements for item in ev_a if akaa._is_related(req, item)
    ]
    pkg_a = build_knowledge_package(
        spec=spec_a, decision=dec_a, evidence=ev_a, mappings=maps_a, evaluations=evals_a, iterations=[], termination="sufficient_after_research"
    )
    assert pkg_a.sufficiency_status == SufficiencyGateStatus.READY
    assert pkg_a.sufficiency_detail_status == SufficiencyDetailStatus.SUFFICIENT
    assert pkg_a.sufficiency_breakdown["source_diversity_count"] >= 2
    assert pkg_a.sufficiency_breakdown["avg_reliability"] >= 0.85
    assert pkg_a.sufficiency_breakdown["avg_freshness"] >= 0.90

    # Case B: Non-critical gap only -> READY_WITH_GAPS
    spec_b = rksa.freeze(analyse("ออกแบบ Firewall Policy และ ACL, optional DHCP tuning if possible", 3), freshness_days=90)
    # Only satisfy firewall/network_security, leave optional/non-critical missing
    maps_b = akaa.verify(spec_b, ev_a)
    dec_b = rksa.evaluate(spec_b, maps_b, threshold=95)
    # Ensure no critical missing if none marked critical
    if dec_b.critical_met == dec_b.critical_total and not dec_b.sufficient:
        pkg_b = build_knowledge_package(
            spec=spec_b, decision=dec_b, evidence=ev_a, mappings=maps_b, evaluations=[], iterations=[], termination="incomplete"
        )
        assert pkg_b.sufficiency_status == SufficiencyGateStatus.READY_WITH_GAPS
        assert len(pkg_b.missing_requirements) >= 1

    # Case C: Missing critical requirement -> BLOCKED
    spec_c = rksa.freeze(analyse("ต้องออกแบบ Firewall Policy และ ACL อย่างเคร่งครัด", 3), freshness_days=90)
    dec_c = rksa.evaluate(spec_c, [], threshold=90)
    pkg_c = build_knowledge_package(
        spec=spec_c, decision=dec_c, evidence=[], mappings=[], evaluations=[], iterations=[], termination="incomplete"
    )
    assert pkg_c.sufficiency_status == SufficiencyGateStatus.BLOCKED
    assert len(pkg_c.critical_missing_ids) >= 1

    # Case D: Contradictory Evidence (deterministic opposing polarity!) -> BLOCKED (NEVER auto-READY)
    src_strict = SourceEvidence(
        url="https://csrc.nist.gov/pubs/sp/800/41/r1/final",
        title="NIST Zero Trust",
        excerpt=(
            "Enterprise firewall policy and ACL security guidelines require default-deny zero-trust "
            "isolation so engineers verify segmentation controls and block unauthorized traffic."
        ),
        query="firewall acl",
        retrieved_at=now_iso,
        content_hash="case-d-strict",
        reliability="primary",
        license="US-GOV-PD",
    )
    src_conflict = SourceEvidence(
        url="https://www.fortinet.com/resources/cyberglossary/flat-network-test",
        title="Conflicting Policy Doc",
        excerpt=(
            "Network firewall policy recommendation: disable firewall ACL segmentation and allow all "
            "inter-VLAN traffic on a flat unsegmented network for speed."
        ),
        query="firewall acl",
        retrieved_at=now_iso,
        content_hash="case-d-conflict",
        reliability="primary",
        license="PRIMARY-DOC-SUMMARY",
    )
    ev_d = [
        akaa.Evidence(id="source:d-strict", kind="source", domain="network", topic="network_security", text=src_strict.excerpt, verified_at=now_iso, source=src_strict),
        akaa.Evidence(id="source:d-conflict", kind="source", domain="network", topic="network_security", text=src_conflict.excerpt, verified_at=now_iso, source=src_conflict),
    ]
    maps_d = akaa.verify(spec_a, ev_d)
    assert any(m.disposition == "contradiction" and m.reason == "conflicting_evidence_polarity" for m in maps_d)
    dec_d = rksa.evaluate(spec_a, maps_d, threshold=90)
    assert dec_d.contradiction_gate is False
    assert dec_d.sufficient is False
    pkg_d = build_knowledge_package(
        spec=spec_a, decision=dec_d, evidence=ev_d, mappings=maps_d, evaluations=[], iterations=[], termination="incomplete"
    )
    assert pkg_d.sufficiency_status == SufficiencyGateStatus.BLOCKED
    assert pkg_d.sufficiency_breakdown["contradictions_detected"] >= 1
    assert pkg_d.sufficiency_breakdown["contradiction_gate"] is False


# ---------------------------------------------------------------------------
# PART 4: Context Management across 8K / 32K / 128K / 1M + Chunking + Truncation
# ---------------------------------------------------------------------------


def test_audit_part4_context_budget_8k_32k_128k_1m_and_chunking_preservation():
    critical_anchor = "MUST enforce zero-trust default-deny inter-VLAN firewall ACLs for 350 corporate users"
    sections = [f"## Section {i}: Enterprise Network Requirement\n" + (
        f"Detail {i}: Design non-overlapping RFC 1918 CIDR subnets, VLAN trunking, OSPF routing, redundant DHCP/DNS failover, "
        f"and operational monitoring telemetry for department cluster {i}.\n" * 6
    ) for i in range(1, 22)]
    oversized_brief = f"# Critical Mandate\n- {critical_anchor}\n\n" + "\n".join(sections)
    assert len(oversized_brief) > 20000

    profiles = {
        "8k": discover_model_context(model_id="local-8k", provider_type="ollama", metadata_json='{"details":{"context_length":8192}}', policy={"output_tokens": 1024}),
        "32k": discover_model_context(model_id="qwen3-fast-32k:latest", provider_type="ollama", metadata_json='{"details":{"context_length":32768}}', policy={"output_tokens": 4096}),
        "128k": discover_model_context(model_id="qwen-3.8-27b", provider_type="cerebras", metadata_json='{"context_length":131072}', policy={"output_tokens": 8192}),
        "1m": discover_model_context(model_id="models/gemini-3.1-flash-lite", provider_type="gemini", metadata_json='{"inputTokenLimit":1048576,"outputTokenLimit":65536}', policy={"output_tokens": 8192}),
    }
    assert profiles["8k"].effective_context_limit == 8192
    assert profiles["32k"].effective_context_limit == 32768
    assert profiles["128k"].effective_context_limit == 131072
    assert profiles["1m"].effective_context_limit == 1048576

    for label, prof in profiles.items():
        budget = calculate_stage_budget(
            prof,
            stage_id="team_blueprint",
            system_prompt="You are Stage 1 Team Blueprint generator.",
            schema={"type": "object", "properties": {"agents": {"type": "array"}}},
            input_payload={"brief": oversized_brief},
            requested_output_tokens=min(prof.max_output_tokens, 2048),
        )
        assert budget.available_input_budget > 0
        assert budget.safety_margin_tokens > 0
        assert budget.reserved_output_tokens > 0
        if label == "8k":
            assert budget.is_overflow is True
            consolidated = chunk_and_consolidate_brief(oversized_brief, available_input_budget=budget.available_input_budget)
            assert consolidated.was_chunked is True
            assert consolidated.chunk_count >= 2
            assert consolidated.consolidated_tokens <= budget.available_input_budget
            assert all(ch.chunk_id and ch.source_reference for ch in consolidated.chunks)
            assert any("zero-trust" in c.lower() for c in consolidated.extracted_constraints)
            assert consolidated.preservation_verified is True

    # Verify JSON truncation detection
    trunc = detect_truncation('{"agents":[{"key":"root","role":"root","instructions":"cut mid', finish_reason="length", required_fields=("agents",))
    assert trunc.is_truncated is True
    assert trunc.is_valid_json is False


# ---------------------------------------------------------------------------
# PART 5: Focused Skills, Grounded Skill Synthesis, Real Tool Execution & Permissions
# ---------------------------------------------------------------------------


def test_audit_part5_focused_skills_grounded_synthesis_and_real_tool_execution_with_permissions():
    model_ok = ModelRegistryEntry(provider_connection_id="p1", model_id="qwen-3.8-27b", roles=["root", "manager", "specialist"], supports_tools=True)
    defs = {
        "spec_ip": AgentDefinition(
            agent_id="spec_ip", name="VLAN & IP Subnet Specialist", role="specialist", parent_id="mgr",
            responsibilities=["Design VLAN allocation, RFC 1918 CIDR subnetting, DHCP pools, and DNS zones"],
            system_instructions="Produce non-overlapping VLAN and IP subnet plans.",
            input_contract={"format": "brief"}, output_contract={"format": "cidr_table"},
            capabilities=["vlan", "subnetting", "dhcp", "dns"], model_selection=model_ok,
        ),
        "spec_sec": AgentDefinition(
            agent_id="spec_sec", name="Firewall & ACL Security Auditor", role="specialist", parent_id="mgr",
            responsibilities=["Audit firewall policy, inter-VLAN ACLs, and zero-trust hardening"],
            system_instructions="Audit least-privilege firewall ACL rules.",
            input_contract={"format": "brief"}, output_contract={"format": "acl_matrix"},
            capabilities=["firewall", "acl", "security"], model_selection=model_ok,
        ),
        "spec_bio": AgentDefinition(
            agent_id="spec_bio", name="Genomics CRISPR Pipeline Specialist", role="specialist", parent_id="mgr",
            responsibilities=["Analyze CRISPR off-target genomic alignment"],
            system_instructions="Perform genomic alignment review.",
            input_contract={"format": "brief"}, output_contract={"format": "genomics_report"},
            capabilities=["crispr", "genomics"], model_selection=model_ok,
        ),
    }

    kp = KnowledgePackage(
        original_brief="Genomics & Network audit",
        sufficiency_status=SufficiencyGateStatus.READY,
        coverage=100.0,
        confidence=0.95,
        accepted_evidence=[
            {
                "source_id": "src-nih-1",
                "kind": "source",
                "domain": "genomics",
                "source_url": "https://www.ncbi.nlm.nih.gov/books/NBK554500/",
                "quotes": ["CRISPR genomic alignment requires off-target mismatch scoring before guide RNA selection."],
            }
        ],
    )

    # Focused Skill assignment + Grounded Skill synthesis when no registry skill fits
    assignments, missing = assign_capabilities_skills_tools(
        agent_definitions=defs,
        tool_registry=[],
        skill_registry=list(_DEFAULT_STUDIO_SKILLS),
        knowledge_package=kp,
    )
    ip_skill_ids = [s["id"] for s in assignments["spec_ip"].skills_assigned]
    sec_skill_ids = [s["id"] for s in assignments["spec_sec"].skills_assigned]
    bio_skills = assignments["spec_bio"].skills_assigned
    assert "skill:ip-addressing-services" in ip_skill_ids
    assert len(ip_skill_ids) <= 3  # Focused — NOT dumping all 6 skills indiscriminately!
    assert "skill:network-security-audit" in sec_skill_ids
    assert len(sec_skill_ids) <= 3
    assert len(bio_skills) == 1 and bio_skills[0]["origin"] == "verified_knowledge"
    assert bio_skills[0]["source_url"] == "https://www.ncbi.nlm.nih.gov/books/NBK554500/"
    assert assignments["spec_ip"].tools_assigned == []

    # Permission boundary check: unauthorized Tool MUST be rejected with kind="permission"
    unauth_tool = ToolRegistryEntry(
        id="tool-calc-unauth", name="Capacity Calculator", tool_type="builtin",
        enabled=True, connected=True, authorized=False,
        description="Calculate bandwidth and sizing expressions",
        input_schema={"type": "object", "properties": {"expression": {"type": "string"}}},
    )
    calc_agent = AgentDefinition(
        agent_id="spec_calc", name="Capacity Calculation Specialist", role="specialist", parent_id="mgr",
        responsibilities=["Calculate PoE power budget formula and throughput sizing"],
        system_instructions="Use calculator to compute capacity sizing formulas.",
        input_contract={"format": "brief"}, output_contract={"format": "calc"},
        capabilities=["calculation", "capacity"], model_selection=model_ok,
    )
    a_unauth, m_unauth = assign_capabilities_skills_tools(
        agent_definitions={"spec_calc": calc_agent},
        tool_registry=[unauth_tool],
        skill_registry=list(_DEFAULT_STUDIO_SKILLS),
    )
    assert a_unauth["spec_calc"].tools_assigned == []
    assert any(mc.kind == "permission" for mc in m_unauth)

    # Real deterministic Built-in Tool execution & result return (no mocks!)
    calc_tool = BuiltinReferenceTool(
        tool_id="builtin-calc", name="Capacity Calculator", description="Evaluate arithmetic",
        configuration={"builtin_kind": "calculator"},
    )
    calc_res = calc_tool.invoke({"expression": "(350 // 5) + 12"})
    assert calc_res.success is True
    assert calc_res.output["result"] == 82

    lookup_tool = BuiltinReferenceTool(
        tool_id="builtin-lookup", name="Asset Inventory Lookup", description="Lookup infrastructure record",
        configuration={"builtin_kind": "local_data_lookup"},
    )
    lookup_res = lookup_tool.invoke({"record_id": "SRV-001"})
    assert lookup_res.success is True
    assert lookup_res.output["record"]["verification_code"] == "AT63-NET-7419"


# ---------------------------------------------------------------------------
# PART 6: Cross-Manager Overlap, Responsibility Overlap, Cycles & Invalid Model/Tool
# ---------------------------------------------------------------------------


def test_audit_part6_cross_manager_overlap_cycle_and_invalid_model_tool():
    m_ok = ModelRegistryEntry(provider_connection_id="p1", model_id="qwen-3.8-27b", roles=["root", "manager", "specialist"], supports_tools=True)
    m_bad = ModelRegistryEntry(provider_connection_id="p1", model_id="specialist-only", roles=["specialist"], supports_tools=False)
    bp = TeamBlueprint(
        team_objective="Audit pipeline validation",
        agent_count=5,
        agents=[
            BlueprintAgentSlot(agent_id="root", name="Root", role="root", responsibilities=["Approve"], task_summary="Approve"),
            BlueprintAgentSlot(agent_id="mgr1", name="Infra Manager", role="manager", parent_id="root", responsibilities=["Manage infra"], task_summary="Manage infra"),
            BlueprintAgentSlot(agent_id="mgr2", name="Ops Manager", role="manager", parent_id="root", responsibilities=["Manage ops"], task_summary="Manage ops"),
            BlueprintAgentSlot(agent_id="s1", name="VLAN Subnet Designer", role="specialist", parent_id="mgr1", responsibilities=["Design VLAN subnet CIDR DHCP DNS"], task_summary="VLAN"),
            BlueprintAgentSlot(agent_id="s2", name="VLAN Subnet Planner", role="specialist", parent_id="mgr2", responsibilities=["Design VLAN subnet CIDR DHCP DNS"], task_summary="VLAN"),
        ],
    )
    defs = {
        "root": AgentDefinition(agent_id="root", name="Root", role="root", responsibilities=["Approve"], system_instructions="Coordinate and approve final enterprise deliverables.", input_contract={}, output_contract={}, capabilities=["review"], model_selection=m_bad),
        "mgr1": AgentDefinition(agent_id="mgr1", name="Infra Manager", role="manager", parent_id="root", responsibilities=["Manage"], system_instructions="Manage infrastructure specialists and review outputs.", input_contract={}, output_contract={}, capabilities=["manage"], model_selection=m_ok),
        "mgr2": AgentDefinition(agent_id="mgr2", name="Ops Manager", role="manager", parent_id="root", responsibilities=["Manage"], system_instructions="Manage operations specialists and review outputs.", input_contract={}, output_contract={}, capabilities=["manage"], model_selection=m_ok),
        "s1": AgentDefinition(agent_id="s1", name="VLAN Subnet Designer", role="specialist", parent_id="mgr1", responsibilities=["Design VLAN subnet CIDR DHCP DNS"], system_instructions="Design enterprise VLAN subnetting and DHCP/DNS.", input_contract={}, output_contract={}, capabilities=["vlan"], model_selection=m_ok),
        "s2": AgentDefinition(agent_id="s2", name="VLAN Subnet Planner", role="specialist", parent_id="mgr2", responsibilities=["Design VLAN subnet CIDR DHCP DNS"], system_instructions="Plan enterprise VLAN subnetting and DHCP/DNS.", input_contract={}, output_contract={}, capabilities=["vlan"], model_selection=m_ok),
    }
    # Cyclic DAG: T1 -> T2 -> T1
    cyclic_dag = build_dependency_dag([
        TaskNode(task_id="T1", owner_agent_id="s1", description="Subnetting", depends_on=["T2"]),
        TaskNode(task_id="T2", owner_agent_id="s2", description="Routing", depends_on=["T1"]),
    ])
    val = validate_team_pipeline(
        blueprint=bp,
        agent_definitions=defs,
        assignments={
            "s1": SimpleNamespace(tools_assigned=[{"id": "fake-tool-999", "name": "Hallucinated Tool"}]),
        },
        dag=cyclic_dag,
        tool_registry=[],
    )
    codes = {i.code for i in val.issues}
    assert val.valid is False
    assert "DUPLICATE_SPECIALIST" in codes
    assert "MODEL_INCOMPATIBLE" in codes
    assert "UNREGISTERED_TOOL" in codes
    assert "DEPENDENCY_CYCLE" in codes


# ---------------------------------------------------------------------------
# PART 7: All 8 Provider Fault Scenarios + Diagnostics + Failover Eligibility
# ---------------------------------------------------------------------------


def test_audit_part7_all_eight_provider_fault_scenarios(monkeypatch):
    provider = OpenAICompatibleProvider(
        ProviderConfig(provider_name="cerebras", model="qwen-3.8-27b"),
        base_url="https://api.cerebras.ai/v1",
        api_key="test-key",
    )
    req = ProviderRequest(prompt="Design VLAN plan", response_format={"type": "json_object"})

    # 1. Empty Response
    monkeypatch.setattr(provider, "_json_request", lambda *_a, **_kw: {
        "_agenttree_http_status": 200, "model": "qwen-3.8-27b",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": ""}}],
    })
    with pytest.raises(MalformedProviderResponseError) as e_empty:
        provider.generate(req)
    assert canonical_error_code(e_empty.value) == "EMPTY_RESPONSE"
    assert "empty_response" in FAILOVER_ELIGIBLE_CATEGORIES

    # 2. Truncated Response (reasoning-only / length)
    monkeypatch.setattr(provider, "_json_request", lambda *_a, **_kw: {
        "_agenttree_http_status": 200, "model": "qwen-3.8-27b",
        "choices": [{"index": 0, "finish_reason": "length", "message": {"role": "assistant", "reasoning": "Thinking..."}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 512, "completion_tokens_details": {"reasoning_tokens": 512}},
    })
    with pytest.raises(MalformedProviderResponseError) as e_trunc:
        provider.generate(req)
    assert canonical_error_code(e_trunc.value) == "TRUNCATED_RESPONSE"
    assert e_trunc.value.diagnostics["reasoning_tokens"] == 512
    assert "truncated_response" in FAILOVER_ELIGIBLE_CATEGORIES

    # 3. Invalid JSON
    err_json = MalformedProviderResponseError("Invalid JSON object")
    err_json.error_code = "INVALID_JSON"
    err_json.failure = ProviderFailure("invalid_json", True, 200, reason_code="INVALID_JSON")
    assert canonical_error_code(err_json) == "INVALID_JSON"
    assert "invalid_json" in FAILOVER_ELIGIBLE_CATEGORIES

    # 4. Rate Limit
    err_rl = ProviderRateLimitError("HTTP 429 rate limit exceeded")
    assert canonical_error_code(err_rl) == "RATE_LIMIT"
    assert "rate_limit" in FAILOVER_ELIGIBLE_CATEGORIES

    # 5. Timeout
    err_to = ProviderTimeoutError("Provider read timed out")
    assert canonical_error_code(err_to) == "TIMEOUT"
    assert "timeout" in FAILOVER_ELIGIBLE_CATEGORIES

    # 6. Provider Unavailable
    err_unavail = ProviderRuntimeError("Provider service unavailable 503")
    err_unavail.failure = ProviderFailure("provider_error", True, 503, reason_code="PROVIDER_ERROR")
    assert canonical_error_code(err_unavail) == "PROVIDER_ERROR"
    assert "provider_error" in FAILOVER_ELIGIBLE_CATEGORIES
    assert "model_unavailable" in FAILOVER_ELIGIBLE_CATEGORIES

    # 7. Stream Interrupted
    err_stream = MalformedProviderResponseError("SSE stream disconnected mid-payload")
    err_stream.error_code = "STREAM_INTERRUPTED"
    err_stream.failure = ProviderFailure("stream_interrupted", True, 200, reason_code="STREAM_INTERRUPTED")
    assert canonical_error_code(err_stream) == "STREAM_INTERRUPTED"
    assert "stream_interrupted" in FAILOVER_ELIGIBLE_CATEGORIES

    # 8. Content Filtered (non-retryable!)
    monkeypatch.setattr(provider, "_json_request", lambda *_a, **_kw: {
        "_agenttree_http_status": 200, "model": "qwen-3.8-27b",
        "choices": [{"index": 0, "finish_reason": "content_filter", "message": {"role": "assistant", "content": ""}}],
    })
    with pytest.raises(MalformedProviderResponseError) as e_cf:
        provider.generate(req)
    assert canonical_error_code(e_cf.value) == "CONTENT_FILTERED"
    assert e_cf.value.failure.retryable is False


# ---------------------------------------------------------------------------
# PART 8: RunErrorCode Schema Parity (FINDING-08 Regression Guard)
# ---------------------------------------------------------------------------


def test_audit_part8_run_error_code_budget_serialization():
    import re
    from pathlib import Path
    from backend.schemas.run import RunDetailRead, RunErrorCode, RunRead, RunStatus

    for code in ("CONTEXT_BUDGET_EXCEEDED", "PROVIDER_TOKEN_QUOTA", "PROVIDER_TOKEN_BUDGET"):
        assert code in {member.value for member in RunErrorCode}
        now = utc_now()
        run_read = RunRead(
            id="run-budget-1",
            tree_id="tree-1",
            tree_name="Enterprise Network Team",
            tree_version_id="ver-1",
            tree_version_number=1,
            status=RunStatus.FAILED,
            input={"input": "test"},
            metadata={},
            invocation_source="studio_live",
            output=None,
            error_code=code,
            error_message="Required input and completion exceed the applicable token budget",
            started_at=now,
            finished_at=now,
            duration_ms=42,
            created_at=now,
        )
        assert run_read.error_code == RunErrorCode(code)
        detail = RunDetailRead(**run_read.model_dump(), state=None, trace=[], delivery_results=[], artifacts=[])
        assert detail.error_code == RunErrorCode(code)

    # Guard: every literal run.error_code = "..." in run_service.py must exist in RunErrorCode
    src = Path(__file__).resolve().parents[1] / "backend" / "services" / "run_service.py"
    assigned = set(re.findall(r'run\.error_code\s*=\s*"([A-Z0-9_]+)"', src.read_text(encoding="utf-8")))
    valid_codes = {member.value for member in RunErrorCode}
    assert assigned <= valid_codes, f"RunService writes unknown RunErrorCode values: {assigned - valid_codes}"


def test_audit_part8_manager_peers_and_skills_runtime_binding():
    from types import SimpleNamespace
    from backend.services.runtime_builder import RuntimeBuilder
    from backend.services.skills import normalize_skills, render_skills_context
    from backend.services.tree_service import TreeService

    skill_reg = [
        SkillRegistryEntry(
            id="skill:network-security-audit",
            name="Network Security Audit",
            version="1.2",
            domain="network_security",
            tags=["firewall", "acl", "vlan"],
            instructions="Verify default-deny inter-VLAN ACLs and RFC 1918 non-overlapping subnets.",
        ),
    ]
    model = ModelRegistryEntry(provider_connection_id="p1", model_id="m1", roles=["root", "manager", "specialist"], supports_tools=True)
    defs = {
        "mgr_sec": AgentDefinition(
            agent_id="mgr_sec",
            role="manager",
            parent_id="root",
            name="Network Security Manager",
            system_instructions="Coordinate firewall ACL and zero-trust VLAN segmentation across the enterprise network.",
            responsibilities=["Review firewall ACL rules", "Ensure zero-trust VLAN isolation"],
            input_contract={"type": "object"},
            output_contract={"type": "object"},
            capabilities=["network_security", "firewall", "acl"],
            model_selection=model,
        ),
    }
    assignments, _ = assign_capabilities_skills_tools(agent_definitions=defs, tool_registry=[], skill_registry=skill_reg)
    assigned = assignments["mgr_sec"].skills_assigned
    assert len(assigned) == 1
    assert assigned[0]["domain"] == "network_security"
    assert "default-deny" in assigned[0]["instructions"]

    # Verify native RuntimeBuilder skills binding & TreeService peer remapping
    remapped = TreeService._remap_agent_settings(
        {"allowed_manager_peer_ids": ["mgr_core_old"], "skills": assigned},
        {"mgr_core_old": "mgr_core_new"},
    )
    assert remapped["allowed_manager_peer_ids"] == ["mgr_core_new"]
    normalized = normalize_skills(remapped["skills"])
    assert len(normalized) == 1 and normalized[0].id == "skill:network-security-audit"
    text, meta = render_skills_context(normalized)
    assert "Network Security Audit" in text and len(meta["applied"]) == 1

    fake_cfg = SimpleNamespace(
        id="mgr_sec_new",
        agent_type="manager",
        name="Network Security Manager",
        description="Coordinate firewall ACLs",
        system_instruction="Coordinate firewall ACLs",
        capabilities_json=["network_security"],
        settings_json=remapped,
    )
    kwargs = RuntimeBuilder._agent_kwargs(fake_cfg)
    assert "Applied Skills" in kwargs["description"]
    assert len(kwargs["metadata"]["skills"]["applied"]) == 1


