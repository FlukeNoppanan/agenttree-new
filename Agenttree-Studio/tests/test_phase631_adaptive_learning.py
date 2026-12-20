"""Phase 6.3.1 Adaptive Knowledge Intelligence & Research Workspace Tests.

Covers Part 14 Test Groups A–E:
- Group A: Open-Domain Semantic Understanding (10 specified domains + unseen domains, Thai/EN/mixed)
- Group B: Adaptive External Research (query validation, progressive reformulation, stagnation, open-domain sources)
- Group C: Requirement-Level Sufficiency & Evidence Integrity (off-domain high-authority rejection, 90% threshold, gate_block_reason consistency)
- Group D: Research Controls (pause, stop, extend_research_budget, reclassify_job_domain & checkpoint invalidation)
- Group E: Knowledge Accumulation, Warm Reuse & Non-Destructive Quarantine
"""
from __future__ import annotations

from types import SimpleNamespace
import pytest

from backend.learning import akaa, knowledge, open_domain, requirements, research, rksa
from backend.learning.adaptive_research import (
    RESEARCH_MODE_PRESETS,
    build_research_plan,
    evaluate_stagnation,
    resolve_research_budget,
    validate_search_query,
)
from backend.learning.contracts import LearningOptions, LearningPolicy, Requirements
from backend.learning.evidence_integrity import (
    KnowledgeStatus,
    SufficiencyGateStatus,
    determine_sufficiency_gate,
    evaluate_evidence_5d,
)
from backend.models.auth import User
from backend.models.runtime_policy import ArchitectJob
from backend.models.knowledge import KnowledgeItem, KnowledgeSource
from backend.learning.rksa import Criterion, Requirement
from backend.services import architect_jobs


MANGROVE_PRODUCTION_BRIEF = (
    "สร้างทีม AI สำหรับติดตามและประเมินสุขภาพระบบนิเวศป่าชายเลนอย่างต่อเนื่อง "
    "โดยสามารถวิเคราะห์ข้อมูลจากหลายแหล่งพร้อมกัน ได้แก่ เสียงธรรมชาติในพื้นที่ "
    "ภาพถ่ายทางอากาศจากโดรนเพื่อตรวจจับการเปลี่ยนแปลงของพืชพรรณ และข้อมูลจากเซนเซอร์สิ่งแวดล้อม "
    "(ความเค็ม ระดับน้ำ อุณหภูมิ และปริมาณน้ำฝน)\n\n"
    "ทีมต้องสามารถเชื่อมโยงข้อมูลเชิงพื้นที่และเวลา เพื่อแยกแยะการเปลี่ยนแปลงตามฤดูกาล "
    "ออกจากความเสื่อมโทรมของระบบนิเวศ ตรวจจับสัญญาณความผิดปกติของความหลากหลายทางชีวภาพ "
    "จัดทำแผนที่ความเสี่ยง และเสนอแนวทางการฟื้นฟูระบบนิเวศที่เหมาะสมสำหรับนักวิจัยและหน่วยงานภาครัฐ\n\n"
    "ให้ออกแบบโครงสร้าง Root, Manager และ Specialist จำนวนไม่เกิน 6 Agents"
)


@pytest.fixture
def admin_user(database):
    user = User(
        username="qa_adaptive_admin",
        username_key="qa_adaptive_admin",
        password_hash="hashed_pw",
        is_admin=True,
        is_primary_admin=True,
        is_active=True,
        must_change_password=False,
    )
    database.add(user)
    database.commit()
    database.refresh(user)
    return user


def _req_obj(brief: str, max_agents: int = 6) -> Requirements:
    return Requirements(objective=brief, max_agents=max_agents, language="th", category="general")


def _make_req(
    req_id: str,
    domain: str,
    topic: str,
    title: str,
    description: str,
    *,
    required_knowledge: tuple[str, ...] = (),
    acceptance_criteria: tuple[str, ...] = (),
    search_concepts: tuple[str, ...] = (),
    excluded_contexts: tuple[str, ...] = (),
) -> Requirement:
    return Requirement(
        id=req_id,
        category="DOMAIN_KNOWLEDGE",
        domain=domain,
        topic=topic,
        title=title,
        subdomain=topic,
        description=description,
        priority="critical",
        importance="critical",
        weight=1,
        required_knowledge=required_knowledge,
        acceptance_criteria=acceptance_criteria,
        search_concepts=search_concepts,
        excluded_contexts=excluded_contexts,
        criteria=(
            Criterion(id=f"{req_id}:applicability", kind="applicability", description=f"Domain applicability for {title}"),
            Criterion(id=f"{req_id}:capability", kind="capability", description=f"Roles and methods for {title}"),
            Criterion(id=f"{req_id}:verification", kind="verification", description=f"Quality verification for {title}"),
        ),
    )


# ─────────────────────────────────────────────────────────────────────────────
# GROUP A: OPEN-DOMAIN SEMANTIC UNDERSTANDING
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupAOpenDomainUnderstanding:
    """Proves open-domain semantic classification generalizes without hardcoded domain ceiling."""

    def test_mangrove_production_brief_no_network_or_translation_hijack(self):
        payload = open_domain.deterministic_open_domain_analyse(MANGROVE_PRODUCTION_BRIEF, max_agents=6)
        spec = rksa.freeze(_req_obj(MANGROVE_PRODUCTION_BRIEF, 6), 90, open_domain_payload=payload)

        assert payload.intent.primary_domain.domain_name != "network"
        assert payload.intent.primary_domain.domain_name != "translation"
        assert "network" not in spec.domains
        assert "translation" not in spec.domains
        assert payload.intent.primary_domain.domain_name in {"environmental_ecology", "remote_sensing_geospatial"}

        all_domains = {payload.intent.primary_domain.domain_name} | {
            d.domain_name for d in payload.intent.secondary_domains
        }
        assert len(all_domains) >= 4
        assert "environmental_ecology" in all_domains
        assert "bioacoustics" in all_domains
        assert "remote_sensing_geospatial" in all_domains
        assert "environmental_sensing" in all_domains

        domain_reqs = [r for r in spec.requirements if r.category == "DOMAIN_KNOWLEDGE"]
        non_domain_reqs = [r for r in spec.non_domain_requirements if r.category != "DOMAIN_KNOWLEDGE"]
        assert len(domain_reqs) >= 3
        assert len(non_domain_reqs) >= 1
        assert all(r.domain not in {"network", "translation"} for r in domain_reqs)
        assert all(r.acceptance_criteria for r in domain_reqs)

    def test_thai_change_word_never_triggers_translation(self):
        clause = "ตรวจจับการเปลี่ยนแปลงของพืชพรรณตามฤดูกาล"
        assert requirements.classify_clause(clause) != ("DOMAIN_KNOWLEDGE", "translation", "translation")

    def test_monitoring_word_context_disambiguation(self):
        cases = [
            ("Enterprise network monitoring with BGP, OSPF, VLANs, SNMP, and Cisco firewalls", "network"),
            ("Smart agriculture monitoring of crop irrigation, soil moisture, and pest yield", "smart_agriculture"),
            ("Ocean environmental monitoring of marine salinity, water quality, and tide hydrology", "environmental_sensing"),
            ("Industrial equipment monitoring for rotary turbine vibration and predictive maintenance", "industrial_reliability"),
            ("Wildlife acoustic monitoring of nocturnal birdsong soundscapes and biodiversity", "bioacoustics"),
            ("Patient clinical monitoring of hospital ECG vital signs and ICU triage alerts", "clinical_healthcare"),
        ]
        for brief, expected_domain in cases:
            payload = open_domain.deterministic_open_domain_analyse(brief, max_agents=5)
            all_domains = {payload.intent.primary_domain.domain_name} | {
                d.domain_name for d in payload.intent.secondary_domains
            }
            assert expected_domain in all_domains, f"Brief '{brief}' classified as {all_domains}, expected {expected_domain}"
            if expected_domain != "network":
                assert payload.intent.primary_domain.domain_name != "network"

    @pytest.mark.parametrize("name,brief,forbidden_domains,expected_any", [
        (
            "1_mangrove_ecosystem",
            MANGROVE_PRODUCTION_BRIEF,
            {"network", "translation"},
            {"environmental_ecology", "bioacoustics", "remote_sensing_geospatial", "environmental_sensing"},
        ),
        (
            "2_enterprise_network_monitoring",
            "Design an enterprise network monitoring team for multi-site campus VLANs, BGP routing, firewalls, and SNMP telemetry.",
            {"environmental_ecology", "translation"},
            {"network"},
        ),
        (
            "3_smart_agriculture_monitoring",
            "สร้างทีม AI เกษตรอัจฉริยะเพื่อติดตามความชื้นในดิน ระบบชลประทาน สุขภาพพืชผล และเฝ้าระวังศัตรูพืชในแปลงเกษตร",
            {"network", "translation"},
            {"smart_agriculture"},
        ),
        (
            "4_astronomical_observation",
            "Build an astronomical observation team analyzing telescope photometry light curves, spectroscopy, and transient exoplanet events.",
            {"network", "translation"},
            {"astronomy_astrophysics"},
        ),
        (
            "5_archaeological_artifact_preservation",
            "ออกแบบทีมอนุรักษ์โบราณวัตถุและงานโบราณคดี เพื่อวิเคราะห์วัสดุแบบไม่ทำลาย จัดทำทะเบียนมรดกทางวัฒนธรรม และประเมินสภาพการเสื่อมสลาย",
            {"network", "translation"},
            {"archaeology_heritage"},
        ),
        (
            "6_food_fermentation_quality",
            "Create a food fermentation quality analysis team monitoring microbial starter culture activity, pH level, HACCP food safety, and sensory quality.",
            {"network", "translation"},
            {"food_fermentation_science"},
        ),
        (
            "7_wildlife_acoustic_research",
            "ทีมวิจัยเสียงสัตว์ป่าและระบบนิเวศ วิเคราะห์เสียงนกและแมลงจากเครื่องบันทึกเสียงอัตโนมัติเพื่อประเมินความหลากหลายทางชีวภาพ",
            {"network", "translation"},
            {"bioacoustics", "environmental_ecology"},
        ),
        (
            "8_ocean_environmental_monitoring",
            "Ocean environmental monitoring team tracking marine salinity, water temperature, tide hydrology, and coastal ecosystem shifts.",
            {"network", "translation"},
            {"environmental_sensing", "environmental_ecology"},
        ),
        (
            "9_industrial_equipment_monitoring",
            "สร้างทีม AI เฝ้าระวังเครื่องจักรอุตสาหกรรม วิเคราะห์การสั่นสะเทือนของลูกปืนและอุณหภูมิเพื่อบำรุงรักษาเชิงพยากรณ์ในโรงงาน",
            {"network", "translation"},
            {"industrial_reliability"},
        ),
        (
            "10_multi_domain_research_team",
            "Design a multi-domain coastal research team combining mangrove ecology, UAV remote sensing, passive acoustic monitoring, and ocean salinity sensors.",
            {"network", "translation"},
            {"environmental_ecology", "remote_sensing_geospatial", "bioacoustics", "environmental_sensing"},
        ),
    ])
    def test_ten_mandatory_part14_domains(self, name, brief, forbidden_domains, expected_any):
        payload = open_domain.deterministic_open_domain_analyse(brief, max_agents=6)
        found = {payload.intent.primary_domain.domain_name} | {
            d.domain_name for d in payload.intent.secondary_domains
        }
        assert not (found & forbidden_domains), f"{name}: found forbidden domains {found & forbidden_domains}"
        assert found & expected_any, f"{name}: expected one of {expected_any}, got {found}"

    @pytest.mark.parametrize("unseen_brief", [
        "Design a quantum error correction research team optimizing surface code syndrome decoders and qubit coherence calibration.",
        "Build a paleontology fossil dating team performing radiometric stratigraphy and microfossil morphometric classification.",
        "Create a coral reef bleaching assessment team studying zooxanthellae symbiosis, thermal stress thresholds, and reef recovery.",
    ])
    def test_unseen_domains_dynamically_discovered_without_hardcoding(self, unseen_brief):
        payload = open_domain.deterministic_open_domain_analyse(unseen_brief, max_agents=5)
        dom = payload.intent.primary_domain
        assert dom.domain_name not in {"network", "translation", "general"}
        assert dom.status in {"classified", "needs_classification"}
        assert dom.search_concepts, "Dynamic unseen domain must still generate meaningful search concepts"

    def test_domain_alignment_validation_catches_and_reclassifies_mismatch(self):
        bad_desc = open_domain.DomainDescriptor(
            domain_name="network",
            display_name="Enterprise Network Monitoring",
            subdomains=["monitoring"],
            search_concepts=["network and server infrastructure monitoring"],
            confidence=0.8,
            status="classified",
        )
        bad_payload = open_domain.OpenDomainAnalysisPayload(
            intent=open_domain.UserIntentAnalysis(
                user_goal="Monitor network servers",
                primary_domain=bad_desc,
                classification_source="learning_model",
                classification_version=1,
            ),
            requirements=[
                open_domain.OpenDomainRequirementDraft(
                    title="Network Observability",
                    description="Network and server infrastructure monitoring",
                    category="DOMAIN_KNOWLEDGE",
                    domain="network",
                    subdomain="monitoring",
                    critical=True,
                )
            ],
        )
        repaired, validation = open_domain.validate_domain_alignment(MANGROVE_PRODUCTION_BRIEF, bad_payload)
        assert validation.reclassified is True
        assert repaired.intent.primary_domain.domain_name != "network"
        assert repaired.intent.classification_version >= 2
        assert len(repaired.intent.classification_history) >= 1


# ─────────────────────────────────────────────────────────────────────────────
# GROUP B: ADAPTIVE EXTERNAL RESEARCH
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupBAdaptiveResearch:
    """Proves query validation, reformulation, stagnation detection, and open-domain sources."""

    def test_abstract_requirement_verbs_cannot_consume_research_budget(self):
        req = _make_req("sorting", "required", "required", "Required",
                        "Required: provide evidence that Python sorting preserves equal-key order.",
                        search_concepts=("required", "provide"))
        plan = build_research_plan(req)
        assert "Python sorting" in plan.primary_query
        bogus = validate_search_query("Required official guidelines methodology", req=req, brief=req.description)
        assert not bogus.valid and bogus.rejection_code == "generic_query"

    def _mangrove_req(self) -> Requirement:
        return _make_req(
            "r_bio_01",
            "bioacoustics",
            "passive_acoustic",
            "Bioacoustic Biodiversity Monitoring",
            "Passive acoustic monitoring of mangrove birdsong and insect soundscapes for biodiversity assessment.",
            required_knowledge=("passive acoustic monitoring indices", "bioacoustic soundscape classification"),
            acceptance_criteria=("Identify bioacoustic biodiversity indices", "Define audio sampling & calibration criteria"),
            search_concepts=("passive acoustic monitoring mangrove biodiversity", "bioacoustic soundscape indices"),
            excluded_contexts=("network_infrastructure", "azure_networking", "server_monitoring"),
        )

    def test_pre_dispatch_query_validator_blocks_off_domain_network_query(self):
        req = self._mangrove_req()
        bad = validate_search_query(
            "network and server infrastructure monitoring observability official guidelines",
            req=req,
            brief=MANGROVE_PRODUCTION_BRIEF,
        )
        assert bad.valid is False
        assert bad.rejection_code in {"off_domain_query", "excluded_context_collision", "unaligned_query"}

    def test_pre_dispatch_query_validator_accepts_aligned_and_blocks_duplicates(self):
        req = self._mangrove_req()
        good_q = "passive acoustic monitoring mangrove biodiversity official guidelines"
        ok = validate_search_query(good_q, req=req, brief=MANGROVE_PRODUCTION_BRIEF)
        assert ok.valid is True
        assert ok.aligned_concepts

        dup = validate_search_query(good_q, req=req, brief=MANGROVE_PRODUCTION_BRIEF, already_queried={good_q})
        assert dup.valid is False
        assert dup.rejection_code == "duplicate_query"

        near_dup = validate_search_query(
            "passive acoustic monitoring mangrove biodiversity standards guidelines",
            req=req,
            brief=MANGROVE_PRODUCTION_BRIEF,
            already_queried={good_q},
        )
        assert near_dup.valid is False
        assert near_dup.rejection_code == "near_duplicate_query"

    def test_research_plan_progressive_strategy_reformulation(self):
        req = self._mangrove_req()
        tried: set[str] = set()
        strategies_seen: list[str] = []
        queries_seen: list[str] = []
        for idx in range(4):
            plan = build_research_plan(req, tried_queries=tried, strategy_index=idx)
            assert plan.primary_query not in tried
            assert "network and server" not in plan.primary_query.casefold()
            tried.add(plan.primary_query)
            strategies_seen.append(plan.strategy)
            queries_seen.append(plan.primary_query)
        assert len(set(strategies_seen)) >= 3
        assert len(set(queries_seen)) == 4

    def test_stagnation_detection_recommends_strategy_switch_then_pause(self):
        st1 = evaluate_stagnation(stagnant_rounds=1, stagnation_threshold=3, iterations=[{"source_ids": []}])
        assert st1["stagnant"] is False
        assert st1["recommended_action"] == "switch_strategy"

        st3 = evaluate_stagnation(
            stagnant_rounds=3,
            stagnation_threshold=3,
            iterations=[{"source_ids": []}, {"source_ids": []}],
            off_domain_rejections=3,
        )
        assert st3["stagnant"] is True
        assert "off_domain_results" in st3["causes"]
        assert st3["recommended_action"] == "reclassify_or_pause"

    def test_open_domain_publishers_recognized_beyond_it_sites(self):
        for url in [
            "https://www.nature.com/articles/s41598-024-00001-x",
            "https://www.fao.org/forestry/mangroves/en/",
            "https://www.iucn.org/resources/mangrove-assessment",
            "https://oceanservice.noaa.gov/ecosystems/coastal/mangroves.html",
            "https://earthdata.nasa.gov/topics/biosphere/mangroves",
            "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC123456/",
        ]:
            assert research.reliability(url) == "primary", f"Authoritative open-domain URL not recognized: {url}"
            assert research.source_type(url) in {
                "academic_research", "government_publication", "international_organization", "university_publication"
            }

    def test_research_mode_budget_resolution_and_extensions(self):
        policy = LearningPolicy()
        std = resolve_research_budget(policy, mode_override="standard")
        ext = resolve_research_budget(policy, mode_override="extended")
        cont = resolve_research_budget(policy, mode_override="continuous")
        assert std.max_iterations < ext.max_iterations < cont.max_iterations
        assert std.max_queries < ext.max_queries < cont.max_queries
        assert cont.max_iterations <= 30 and cont.max_queries <= 40

        bumped = resolve_research_budget(
            policy, mode_override="standard", prior_iterations=3, prior_queries=4,
            extra_iterations=3, extra_queries=4,
        )
        assert bumped.max_iterations >= 6
        assert bumped.max_queries >= 8


# ─────────────────────────────────────────────────────────────────────────────
# GROUP C: REQUIREMENT SUFFICIENCY & EVIDENCE INTEGRITY
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupCEvidenceIntegrityAndRKSA:
    """Proves off-domain authoritative docs are rejected and RKSA 90% gate stays honest."""

    def test_high_authority_microsoft_learn_azure_rejected_for_mangrove_ecology(self):
        req = _make_req(
            "r_eco_01",
            "environmental_ecology",
            "mangrove_health",
            "Mangrove Ecosystem Health Indicators",
            "Ecological indicators and restoration assessment for mangrove coastal ecosystems.",
            required_knowledge=("mangrove ecological health indicators", "coastal habitat degradation assessment"),
            search_concepts=("mangrove ecosystem health ecological indicators",),
            excluded_contexts=("network_infrastructure", "azure_networking", "server_monitoring"),
        )
        azure_source = SimpleNamespace(
            url="https://learn.microsoft.com/en-us/azure/architecture/networking/guide/network-observability",
            publisher="learn.microsoft.com",
            reliability="primary",
            title="Network monitoring and observability | Microsoft Learn",
        )
        azure_item = SimpleNamespace(
            id="source:azure123",
            kind="source",
            domain="environmental_ecology",
            topic="mangrove_health",
            text="Azure Monitor Network Insights provides central topology and virtual network gateway observability for enterprise VLANs and subnets.",
            source=azure_source,
            reason=None,
        )
        off_reason = akaa._off_domain_reason(req, azure_item)
        assert off_reason is not None and "off_domain" in off_reason
        ev = evaluate_evidence_5d(
            requirement=req,
            item=azure_item,
            supported_criteria_count=1,
            total_mandatory_criteria=3,
            corroborating_sources=1,
            lexical_overlap=0.0,
            freshness_days=90,
            title=azure_source.title,
            off_domain_reason=off_reason,
        )
        assert ev.source_quality >= 0.85, "Source quality itself is high (Microsoft Learn)"
        assert ev.domain_compatibility == 0.0, "Domain compatibility must be 0.0 for Azure vs Mangrove"
        assert ev.status == KnowledgeStatus.REJECTED
        assert any("off_domain" in r for r in ev.reasons)

    def test_genuine_mangrove_scientific_source_accepted(self):
        req = _make_req(
            "r_eco_01",
            "environmental_ecology",
            "mangrove_health",
            "Mangrove Ecosystem Health Indicators",
            "Ecological indicators and restoration assessment for mangrove coastal ecosystems.",
            required_knowledge=("mangrove ecological health indicators", "coastal habitat degradation assessment"),
            search_concepts=("mangrove ecosystem health ecological indicators",),
            excluded_contexts=("network_infrastructure", "azure_networking"),
        )
        fao_source = SimpleNamespace(
            url="https://www.fao.org/forestry/mangroves/ecological-indicators",
            publisher="fao.org",
            reliability="primary",
            title="FAO Mangrove Ecosystem Health Assessment",
        )
        fao_item = SimpleNamespace(
            id="source:fao_mangrove_01",
            kind="source",
            domain="environmental_ecology",
            topic="mangrove_health",
            text=(
                "FAO mangrove ecosystem health assessment evaluates canopy cover, coastal wetland salinity regimes, "
                "biodiversity indicators, and habitat restoration criteria to separate seasonal shifts from degradation."
            ),
            source=fao_source,
            reason=None,
        )
        assert akaa._off_domain_reason(req, fao_item) is None
        ev = evaluate_evidence_5d(
            requirement=req,
            item=fao_item,
            supported_criteria_count=3,
            total_mandatory_criteria=3,
            corroborating_sources=1,
            lexical_overlap=0.35,
            freshness_days=90,
            title=fao_source.title,
        )
        assert ev.status == KnowledgeStatus.ACCEPTED
        assert ev.domain_compatibility >= 0.7
        assert ev.requirement_support >= 0.9

    def test_rksa_threshold_remains_90_and_blocked_when_critical_missing(self):
        payload = open_domain.deterministic_open_domain_analyse(MANGROVE_PRODUCTION_BRIEF, max_agents=6)
        spec = rksa.freeze(_req_obj(MANGROVE_PRODUCTION_BRIEF, 6), 90, open_domain_payload=payload)
        decision = rksa.evaluate(spec, [])
        assert decision.threshold == 90.0
        assert decision.sufficient is False
        gate, crit_missing, _ = determine_sufficiency_gate(decision, spec)
        assert gate == SufficiencyGateStatus.BLOCKED
        assert len(crit_missing) >= 1

    def test_not_required_brief_without_domain_knowledge_is_not_blocked(self):
        simple_brief = "สร้างทีมผู้ช่วยตอบคำถามทั่วไป มี Root และ Specialist 2 ตัว ส่งคำตอบเป็น Markdown"
        payload = open_domain.deterministic_open_domain_analyse(simple_brief, max_agents=3)
        spec = rksa.freeze(_req_obj(simple_brief, 3), 90, open_domain_payload=payload)
        if not spec.requirements:
            decision = rksa.evaluate(spec, [])
            gate, _, _ = determine_sufficiency_gate(decision, spec)
            assert gate == SufficiencyGateStatus.NOT_REQUIRED
            assert decision.sufficient is True


# ─────────────────────────────────────────────────────────────────────────────
# GROUP D: RESEARCH CONTROLS (PAUSE / STOP / EXTEND BUDGET / RECLASSIFY)
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupDResearchControls:
    """Proves real backend Pause, Stop, Extend Budget, and Reclassify + Checkpoint Invalidation."""

    def _make_job(self, db, user_id: str, state: str = "blocked") -> ArchitectJob:
        from datetime import datetime, timedelta, timezone
        from uuid import uuid4

        now = datetime.now(timezone.utc)
        job = ArchitectJob(
            owner=user_id,
            submission=str(uuid4()),
            digest=f"digest-{uuid4().hex[:16]}",
            model="qwen-3.8-27b",
            provider="cerebras",
            state=state,
            attempt=1,
            deadline=now + timedelta(minutes=10),
            policy={
                "_request_payload": {
                    "requirements": MANGROVE_PRODUCTION_BRIEF,
                    "max_agents": 6,
                    "learning": {
                        "enabled": True,
                        "external_research": True,
                        "research_mode": "standard",
                    },
                }
            },
            learning_checkpoint={
                "job_id": "placeholder",
                "classification_version": 1,
                "continue_research_rounds": 1,
                "gate_block_reason": "Previous wrong-domain block",
                "missing_requirements": ["wrong_req_1"],
                "critical_missing_ids": ["wrong_req_1"],
                "stages": {
                    "learning_retrieval": {"stage": "learning_retrieval", "status": "completed"},
                    "evidence_evaluation": {"stage": "evidence_evaluation", "status": "completed"},
                },
            },
            history=[],
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job

    def test_pause_and_stop_queued_jobs_persist_state(self, database, admin_user):
        job_p = self._make_job(database, admin_user.id, state="queued")
        architect_jobs._pending[job_p.id] = architect_jobs.Event()
        paused = architect_jobs.pause_job(database, job_p)
        assert paused["state"] == "paused"
        assert "paused" in (paused.get("error") or "").casefold()

        job_s = self._make_job(database, admin_user.id, state="queued")
        architect_jobs._pending[job_s.id] = architect_jobs.Event()
        stopped = architect_jobs.stop_job(database, job_s)
        assert stopped["state"] == "stopped"
        assert "stopped" in (stopped.get("error") or "").casefold()

    def test_extend_research_budget_respects_policy_cap_without_hardcoded_2(self, database, admin_user):
        job = self._make_job(database, admin_user.id, state="paused")
        res = architect_jobs.extend_research_budget(
            database,
            admin_user,
            job,
            extra_iterations=3,
            extra_queries=4,
            extra_documents=6,
            extra_seconds=45,
            research_mode="extended",
            resume_now=False,
        )
        database.refresh(job)
        ckpt = job.learning_checkpoint
        assert ckpt["budget_extension"]["extra_iterations"] == 3
        assert ckpt["budget_extension"]["extra_queries"] == 4
        assert job.policy["_request_payload"]["learning"]["research_mode"] == "extended"
        assert res["state"] == "paused"

    def test_reclassify_domain_increments_version_and_invalidates_stale_checkpoint(self, database, admin_user):
        job = self._make_job(database, admin_user.id, state="blocked")
        res = architect_jobs.reclassify_job_domain(
            database,
            admin_user,
            job,
            primary_domain="environmental_ecology",
            display_name="Mangrove Ecosystem Science",
            subdomains=["bioacoustics", "remote_sensing"],
            search_concepts=["mangrove ecosystem health", "passive acoustic monitoring"],
            excluded_contexts=["network_infrastructure", "azure_networking"],
            reason="Corrected misclassification from network to mangrove ecology",
            resume_research=False,
        )
        database.refresh(job)
        ckpt = job.learning_checkpoint
        assert ckpt["classification_version"] >= 2
        assert ckpt["open_domain_override"]["intent"]["primary_domain"]["domain_name"] == "environmental_ecology"
        assert ckpt["evidence"] is None
        assert ckpt["missing_requirements"] == []
        assert ckpt["critical_missing_ids"] == []
        assert ckpt["continue_research_rounds"] == 0
        assert res["state"] == "blocked"
        assert res["missing_requirements"] == []
        assert res["critical_missing_ids"] == []


# ─────────────────────────────────────────────────────────────────────────────
# GROUP E: KNOWLEDGE ACCUMULATION & NON-DESTRUCTIVE QUARANTINE
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupEKnowledgeAccumulationAndQuarantine:
    """Proves open-domain retention, cross-domain isolation on retrieval, and non-destructive quarantine."""

    def test_cross_domain_retrieval_isolation_and_quarantine(self, database, admin_user):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        net_item = KnowledgeItem(
            owner_id=admin_user.id,
            domain="network",
            topic="monitoring",
            statement="SNMP and NetFlow telemetry monitor campus router interfaces.",
            fingerprint="fp_test_net_001",
            status="active",
            verified_at=now,
            expires_at=now + timedelta(days=90),
        )
        eco_item = KnowledgeItem(
            owner_id=admin_user.id,
            domain="environmental_ecology",
            topic="mangrove_health",
            statement="Mangrove canopy cover and tidal salinity regimes measure wetland ecosystem resilience.",
            fingerprint="fp_test_eco_001",
            status="active",
            verified_at=now,
            expires_at=now + timedelta(days=90),
        )
        database.add_all([net_item, eco_item])
        database.flush()
        database.add(KnowledgeSource(
            knowledge_id=eco_item.id,
            fingerprint="src_fp_eco_001",
            retrieved_at=now,
            evidence={
                "url": "https://www.fao.org/forestry/mangroves/test",
                "publisher": "fao.org",
                "license": "open_research_or_government_public",
                "content_hash": "hash_eco_001",
                "quote": eco_item.statement,
                "validity_status": "verified",
            },
        ))
        database.commit()

        payload = open_domain.deterministic_open_domain_analyse(MANGROVE_PRODUCTION_BRIEF, max_agents=6)
        spec = rksa.freeze(_req_obj(MANGROVE_PRODUCTION_BRIEF, 6), 90, open_domain_payload=payload)
        found = knowledge.retrieve(database, admin_user.id, spec, limit=10)
        found_ids = {item.id for item in found}
        assert eco_item.id in found_ids, "Ecology item must be retrieved for Mangrove brief"
        assert net_item.id not in found_ids, "Network item must NEVER bleed into Mangrove ecology retrieval"

        ok = knowledge.quarantine_item(database, admin_user.id, eco_item.id, "Audited for re-verification")
        assert ok is True
        database.refresh(eco_item)
        assert eco_item.status == "quarantined"
        src = database.query(KnowledgeSource).filter_by(knowledge_id=eco_item.id).first()
        assert src is not None
        assert src.evidence["validity_status"] == "quarantined"
        assert src.evidence["audit_history"][-1]["action"] == "quarantined"

        found_after = knowledge.retrieve(database, admin_user.id, spec, limit=10)
        assert eco_item.id not in {item.id for item in found_after}


# ─────────────────────────────────────────────────────────────────────────────
# GROUP F: REAL-TIME REQUIREMENT SNAPSHOTS DURING RUNNING STATE (UX PART 4)
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupFLiveRequirementSnapshots:
    """Proves Knowledge Requirements & active queries appear in real time while a job is still running."""

    def test_akaa_emits_live_snapshots_before_research_completes(self, database, admin_user):
        from time import monotonic
        from types import SimpleNamespace
        from backend.learning.contracts import SourceEvidence
        from backend.learning.store import policy as learning_policy
        from backend.services.architect_jobs import _build_learning_gate_diagnostics
        from backend.services.architect_multistage import init_pipeline_state

        snapshots: list[dict] = []
        search_called_after_m1 = {"ok": False}

        def _fake_research(search_cfg, queries, eff, deadline, check, diagnostics, **kwargs):
            # M1 (requirements_ready) AND M3 (researching) MUST already have fired BEFORE search returns!
            phases_so_far = [s["active_phase"] for s in snapshots]
            if "requirements_ready" in phases_so_far and "researching" in phases_so_far:
                search_called_after_m1["ok"] = True
            q = queries[0]
            return [
                SourceEvidence(
                    url="https://www.fao.org/forestry/mangroves/live-test",
                    title="FAO Mangrove Ecological Health Guidelines",
                    excerpt="Mangrove canopy cover, tidal salinity, and bioacoustic biodiversity indicators measure estuarine health.",
                    reliability="primary",
                    license="open_research_or_government_public",
                    retrieved_at="2026-12-09T12:00:00+00:00",
                    query=q,
                    content_hash="live_test_hash_001",
                )
            ]

        from backend.models.runtime_policy import RuntimePolicy
        database.add(RuntimePolicy(scope="studio:experience-memory", values={"research_enabled": True}))
        database.commit()

        payload = open_domain.deterministic_open_domain_analyse(MANGROVE_PRODUCTION_BRIEF, max_agents=6)
        effective = learning_policy(database)
        opts = LearningOptions(external_research=True, retain=False, knowledge_mode="akaa")
        akaa.prepare(
            database,
            admin_user,
            _req_obj(MANGROVE_PRODUCTION_BRIEF, 6),
            "deterministic",
            opts,
            effective,
            monotonic() + 30.0,
            lambda: None,
            lambda *_: None,
            embed=lambda *_: None,
            call_io=lambda fn, timeout=10: fn(),
            search_config=lambda: SimpleNamespace(provider="searxng", url="http://searxng:8080"),
            research=_fake_research,
            open_domain_payload=payload,
            job_id="job-live-test",
            on_live_update=lambda snap: snapshots.append(snap),
        )

        phases = [s["active_phase"] for s in snapshots]
        assert "requirements_ready" in phases
        assert "internal_evaluated" in phases
        assert "researching" in phases
        assert search_called_after_m1["ok"] is True

        m1 = next(s for s in snapshots if s["active_phase"] == "requirements_ready")
        assert m1["is_live"] is True
        assert m1["domain_requirements_count"] >= 2
        assert len(m1["requirement_sufficiency"]) == m1["domain_requirements_count"]
        assert all(r["status"] == "PENDING" for r in m1["requirement_sufficiency"])

        m3 = next(s for s in snapshots if s["active_phase"] == "researching")
        assert m3["current_query"]
        assert any(r["status"] == "RESEARCHING" for r in m3["requirement_sufficiency"])

        # Worker phase names change between checkpoints. Each API read must retain
        # the persisted topics, including when the browser reattaches mid-search.
        state = init_pipeline_state("job-live-test")
        state.live_learning = m3
        for phase in ("running", "learning_retrieval", "researching", "verifying", "waiting_for_provider"):
            job = SimpleNamespace(id=state.job_id, state=phase, policy={})
            live_diag = _build_learning_gate_diagnostics(state, job)
            assert live_diag["is_live"] is True
            assert live_diag["current_query"] == m3["current_query"]
            assert len(live_diag["requirement_sufficiency"]) == m3["domain_requirements_count"]

        failed = SimpleNamespace(id=state.job_id, state="failed", policy={}, error="Worker stopped")
        last_snapshot = _build_learning_gate_diagnostics(state, failed)
        assert last_snapshot["is_live"] is False
        assert last_snapshot["current_query"] is None
        assert all(row["status"] != "RESEARCHING" for row in last_snapshot["requirement_sufficiency"])
        assert m3["current_query"]




def test_continuous_renews_batches_until_explicit_total_is_exhausted(database, admin_user):
    from time import monotonic
    from types import SimpleNamespace
    from backend.learning.contracts import ContinuousResearchLimits
    from backend.learning.store import policy as learning_policy
    from backend.models.runtime_policy import RuntimePolicy

    database.add(RuntimePolicy(scope="studio:experience-memory", values={
        "research_enabled": True, "continuous_batch_iterations": 2,
        "continuous_batch_queries": 2, "stagnation_threshold": 3, "per_requirement_budget": 3,
    }))
    database.commit()
    opts = LearningOptions(
        external_research=True, retain=False, knowledge_mode="akaa", research_mode="continuous",
        continuous_limits=ContinuousResearchLimits(queries=4, iterations=6),
    )
    calls: list[str] = []
    checkpoints: list[dict] = []

    def search(_provider, queries, _policy, _deadline, check, diagnostics, **_):
        check()
        calls.extend(queries)
        diagnostics.queries_attempted += 1
        diagnostics.search_succeeded += 1
        diagnostics.documents_attempted += 1
        return []

    common = dict(
        embed=lambda *_: None, call_io=lambda fn, timeout: fn(),
        search_config=lambda: SimpleNamespace(provider="fixture"),
        research=search, job_id="continuous-budget-fixture",
        on_research_checkpoint=checkpoints.append,
    )
    brief = "Design an enterprise network team that must verify VLAN segmentation."
    payload = open_domain.deterministic_open_domain_analyse(brief, max_agents=6)
    before, _ = akaa.prepare(
        database, admin_user, _req_obj(brief, 6), "deterministic", opts,
        learning_policy(database), monotonic() + 45, lambda: None, lambda *_: None,
        open_domain_payload=payload, pause_requested=lambda: len(calls) == 1, **common,
    )
    assert before.evidence.akaa["termination"] == "paused"
    paused = checkpoints[-1]
    assert paused["research_budget"]["queries_used"] == 1

    after, _ = akaa.prepare(
        database, admin_user, _req_obj(brief, 6), "deterministic", opts,
        learning_policy(database), monotonic() + 45, lambda: None, lambda *_: None,
        continue_research=True, research_checkpoint=paused, **common,
    )
    trace = after.evidence.akaa
    assert trace["termination"] == "research_budget"
    assert len(calls) == len(set(calls)) == 4
    assert trace["research_budget"]["queries_used"] == 4
    assert trace["research_budget"]["documents_used"] == 4
    assert trace["research_budget"]["extensions_used"] == 0
    assert len({row["batch"] for row in trace["iterations"]}) == 2

    stopped, _ = akaa.prepare(
        database, admin_user, _req_obj(brief, 6), "deterministic", opts,
        learning_policy(database), monotonic() + 45, lambda: None, lambda *_: None,
        continue_research=True, research_checkpoint=checkpoints[-1], stop_requested=lambda: True, **common,
    )
    assert stopped.evidence.akaa["termination"] == "stopped"
    assert len(calls) == 4


def test_primary_medical_methods_cannot_satisfy_an_rpg_design_requirement():
    brief = "Design an open-world RPG and deliver a Game Design Document with quality assessment."
    requirement = _make_req(
        "rpg", "rpg_open", "game", "Quest design and verification",
        "Design and validate open-world game mechanics, quests and player progression.",
        search_concepts=("quality assessment", "game mechanics", "quest design"),
    )
    specification = rksa.Specification(objective=brief, domains=("rpg_open",), requirements=(requirement,))
    primary = SimpleNamespace(url="https://pmc.ncbi.nlm.nih.gov/articles/PMC12203881/", reliability="primary")
    item = SimpleNamespace(id="source:paper", kind="source", domain="rpg_open", topic="game", reason=None,
        text="This quality assessment instrument evaluates evidence synthesis of real-world medical studies.", source=primary)
    assert requirements.domain(brief) == "rpg_open"
    assert akaa._off_domain_reason(requirement, item) == "off_domain_missing_rpg_context"
    assert not akaa.verify(specification, [item])
    decision = rksa.evaluate(specification, akaa.verify(specification, [item]))
    assert decision.coverage == 0 and not decision.sufficient
    assert knowledge.source_license(primary.url, "No licence recorded") is None
    assert knowledge.source_license(primary.url, "https://creativecommons.org/licenses/by/4.0/") == "CC-BY-4.0"
