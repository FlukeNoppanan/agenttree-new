"""Phase 6.3.1 — Critical Learning Gate Correction Regression Suite.

Covers all mandatory requirements from the Learning Gate Correction specification:
  Section 2: 7-category atomic requirement extraction & classification (including OUTPUT_CONTRACT)
  Section 3: Team Design Sufficiency vs Task Execution Sufficiency (NOT_REQUIRED vs BLOCKED at 90%)
  Section 4: Complete evidence accounting (zero silent unmapped items, separate from missing requirements)
  Section 5: External research per-iteration doc budget, non-duplicate query refinement, retention & warm reuse
  Section 6: Deterministic governance over Learning verifier outputs + verifier diagnostics
  Section 7: Rich learning_gate_diagnostics + bounded continue_research checkpoint resume (max 2 rounds)
"""

from __future__ import annotations

from datetime import datetime, timezone
from threading import Event
from time import monotonic

import pytest

from backend.learning import akaa, engine, knowledge, rksa
from backend.learning.contracts import LearningOptions, SourceEvidence
from backend.learning.evidence_integrity import KnowledgeStatus, SufficiencyGateStatus
from backend.learning.requirements import REQUIREMENT_CATEGORIES, analyse, classify_clause, split_clauses_with_spans
from backend.learning.research import ResearchDiagnostics
from backend.models.auth import User
from backend.models.knowledge import KnowledgeItem
from backend.models.runtime_policy import ArchitectJob, RuntimePolicy
from backend.services import architect_jobs
from backend.services.errors import RunRequestError


# ---------------------------------------------------------------------------
# Exact Production Regression Briefs (Sections 1 & 8)
# ---------------------------------------------------------------------------

RETAIL_CSV_PRODUCTION_BRIEF = (
    "สร้างทีม AI สำหรับวิเคราะห์ข้อมูลยอดขายของธุรกิจค้าปลีก โดยสามารถวิเคราะห์ข้อมูลจากไฟล์ CSV "
    "ตรวจสอบความผิดปกติของข้อมูล วิเคราะห์แนวโน้มยอดขาย พฤติกรรมลูกค้า และประสิทธิภาพของสินค้าแต่ละประเภท\n\n"
    "ทีมต้องสามารถนำผลการวิเคราะห์มาจัดทำข้อเสนอแนะทางธุรกิจ สร้างกราฟและตารางสรุป "
    "พร้อมจัดทำรายงานที่ผู้บริหารสามารถอ่านและนำไปใช้ตัดสินใจได้\n\n"
    "ให้ออกแบบโครงสร้าง Root, Manager และ Specialist ตามความเหมาะสม จำนวนไม่เกิน 6 Agents "
    "โดยแบ่งหน้าที่ตามความเชี่ยวชาญ มีการส่งต่อผลลัพธ์และตรวจสอบความถูกต้องระหว่าง Agent\n\n"
    "พิจารณามอบหมาย Skills และ Tools สำหรับการอ่านไฟล์ การวิเคราะห์ข้อมูล การคำนวณ การสร้างกราฟ "
    "และการจัดทำรายงานตามความจำเป็น โดยเลือกจากความสามารถที่มีอยู่จริงในระบบ"
)

GENERAL_QA_BRIEF = (
    "สร้างทีมผู้ช่วยตอบคำถามทั่วไปให้พนักงานในบริษัท แบ่งเป็น Root, Manager และ Specialist "
    "ช่วยสรุปคำตอบให้อ่านง่ายและตรวจสอบความถูกต้องก่อนส่งมอบ จำนวนไม่เกิน 4 Agents"
)

CHINESE_NOVEL_BRIEF = (
    "สร้างทีมแปลนิยายจีนเป็นไทย แบ่งหน้าที่ผู้แปล ผู้ตรวจสอบความถูกต้องของเนื้อหา และผู้เกลาสำนวนภาษาไทยให้เป็นธรรมชาติ "
    "ออกแบบโครงสร้าง Root, Manager และ Specialist จำนวนไม่เกิน 5 Agents"
)

ENTERPRISE_NETWORK_BRIEF = (
    "ออกแบบทีมวิศวกรเครือข่ายองค์กรสำหรับสำนักงาน 350 พนักงาน ต้องออกแบบโครงสร้าง VLAN segmentation, "
    "IP addressing และ subnetting, DHCP/DNS, รวมถึงมาตรการ Network Security, Firewall และ ACL "
    "ต้องมีโครงสร้าง Root, Manager และ Specialist ไม่เกิน 6 Agents"
)

SOFTWARE_DEV_BRIEF = (
    "สร้างทีมพัฒนาซอฟต์แวร์เว็บแอปพลิเคชันสำหรับทีมธุรกิจขนาดกลาง แบ่งบทบาทวางแผนงาน พัฒนาโค้ด และตรวจสอบคุณภาพโค้ด "
    "ออกแบบโครงสร้าง Root, Manager และ Specialist ไม่เกิน 6 Agents"
)

SOFTWARE_OFFLINE_LOAD_BRIEF = (
    "Design an AI team to architect an offline air-gapped examination software platform "
    "that must pass concurrent load testing for 500 concurrent users without internet access. "
    "Use Root, Manager, and Specialists (max 6 agents)."
)


# ---------------------------------------------------------------------------
# Section 2 & 3: Requirement Classification & Team Design vs Task Execution
# ---------------------------------------------------------------------------

def test_sec2_seven_categories_and_retail_csv_atomic_classification():
    assert set(REQUIREMENT_CATEGORIES) == {
        "DOMAIN_KNOWLEDGE",
        "TEAM_STRUCTURE",
        "WORKFLOW",
        "CAPABILITY",
        "QUALITY_CONSTRAINT",
        "RUNTIME_REQUIREMENT",
        "OUTPUT_CONTRACT",
    }

    clauses = split_clauses_with_spans(RETAIL_CSV_PRODUCTION_BRIEF)
    assert len(clauses) >= 6, f"Expected atomic splitting of multi-concern paragraphs, got {len(clauses)}"

    spec = rksa.freeze(analyse(RETAIL_CSV_PRODUCTION_BRIEF, 6), freshness_days=90)
    # ZERO false DOMAIN_KNOWLEDGE requirements (especially NOT document/document from "รายงาน"!)
    assert len(spec.requirements) == 0, f"Unexpected domain requirements: {spec.requirements}"
    assert len(spec.non_domain_requirements) >= 6

    non_domain_cats = {r.category for r in spec.non_domain_requirements}
    assert "CAPABILITY" in non_domain_cats
    assert "OUTPUT_CONTRACT" in non_domain_cats
    assert "TEAM_STRUCTURE" in non_domain_cats
    assert "WORKFLOW" in non_domain_cats

    # Verify RKSA evaluate() returns NOT_REQUIRED (NOT BLOCKED and NOT fake SUFFICIENT with gaps)
    decision = rksa.evaluate(spec, [], threshold=90)
    assert decision.sufficient is True
    assert decision.reasons == ("not_required",)
    assert decision.critical_total == 0


def test_sec2_all_five_mandatory_briefs_and_genuine_critical_design_gate():
    # Briefs 1, 2, 3, 5: No specialized external domain knowledge needed for team design -> NOT_REQUIRED
    for label, brief in (
        ("general_qa", GENERAL_QA_BRIEF),
        ("chinese_novel", CHINESE_NOVEL_BRIEF),
        ("retail_csv", RETAIL_CSV_PRODUCTION_BRIEF),
        ("software_dev", SOFTWARE_DEV_BRIEF),
    ):
        spec = rksa.freeze(analyse(brief, 6), freshness_days=90)
        decision = rksa.evaluate(spec, [], threshold=90)
        assert len(spec.requirements) == 0, f"{label} unexpectedly created domain requirements: {spec.requirements}"
        assert len(spec.non_domain_requirements) >= 1
        assert decision.reasons == ("not_required",), f"{label} expected not_required, got {decision.reasons}"

    # Brief 4 (Enterprise Network) & Brief 6 (Offline/Load Software): Genuine critical design knowledge -> MUST BLOCK!
    for label, brief, expected_topics in (
        ("enterprise_network", ENTERPRISE_NETWORK_BRIEF, {"network_segmentation", "ip_addressing_services", "network_security"}),
        ("software_offline", SOFTWARE_OFFLINE_LOAD_BRIEF, {"offline_delivery", "load_testing"}),
    ):
        spec = rksa.freeze(analyse(brief, 6), freshness_days=90)
        topics = {r.topic for r in spec.requirements}
        assert expected_topics.issubset(topics), f"{label} missing expected topics {expected_topics}, got {topics}"
        critical_reqs = [r for r in spec.requirements if r.priority == "critical"]
        assert len(critical_reqs) >= 2, f"{label} must preserve critical priority on genuine design requirements"
        for cr in critical_reqs:
            assert cr.critical_reason.strip(), f"Critical requirement {cr.id} must explain why it is critical"
        decision = rksa.evaluate(spec, [], threshold=90)
        assert decision.sufficient is False
        assert "critical_requirement_gap" in decision.reasons
        assert decision.threshold == 90  # Threshold strictly preserved!


def test_sec2_explicit_clause_classification_examples():
    assert classify_clause("สามารถวิเคราะห์ข้อมูลจากไฟล์ CSV")[0] == "CAPABILITY"
    assert classify_clause("สร้างกราฟและตารางสรุป พร้อมจัดทำรายงานที่ผู้บริหารสามารถอ่านและนำไปใช้ตัดสินใจได้")[0] == "OUTPUT_CONTRACT"
    assert classify_clause("ให้ออกแบบโครงสร้าง Root, Manager และ Specialist จำนวนไม่เกิน 6 Agents")[0] == "TEAM_STRUCTURE"
    assert classify_clause("มีการส่งต่อผลลัพธ์และตรวจสอบความถูกต้องระหว่าง Agent")[0] == "WORKFLOW"
    assert classify_clause("ออกแบบ VLAN segmentation, Firewall และ ACL สำหรับเครือข่ายองค์กร")[0] == "DOMAIN_KNOWLEDGE"


# ---------------------------------------------------------------------------
# Section 3, 4, 5, 6: AKAA End-to-End (NOT_REQUIRED, Cross-Language, Accounting,
# Per-Iteration Doc Budget, Query Refinement, Retention & Warm Reuse, Verifier)
# ---------------------------------------------------------------------------

def _make_user(db) -> User:
    user = User(
        username="gate-audit-user",
        username_key="gate-audit-user",
        password_hash="not-used",
        is_admin=True,
        is_active=True,
    )
    db.add(user)
    db.commit()
    return user


def test_sec3_retail_csv_akaa_not_required_skips_web_search_even_when_enabled(database):
    user = _make_user(database)
    database.add(RuntimePolicy(scope="studio:experience-memory", values={"research_enabled": True}))
    database.commit()

    search_calls = []

    def fail_if_searched(*args, **kwargs):
        search_calls.append(args)
        raise AssertionError("External search must NOT run when sufficiency is NOT_REQUIRED!")

    options = LearningOptions(external_research=True, retain=True, knowledge_mode="akaa")
    rec, _ = akaa.prepare(
        database, user, analyse(RETAIL_CSV_PRODUCTION_BRIEF, 6), "deterministic", options,
        akaa.learning_policy(database), monotonic() + 30, lambda: None, lambda *_: None,
        embed=lambda *_: None, call_io=lambda fn, timeout=None: fn(),
        search_config=object, research=fail_if_searched,
    )
    assert len(search_calls) == 0
    audit = rec.evidence.akaa
    assert audit["sufficiency_status"] == SufficiencyGateStatus.NOT_REQUIRED.value
    assert audit["sufficiency_detail_status"] == "NOT_REQUIRED"
    assert audit["termination"] == "not_required"
    assert rec.evidence.research == "not_needed"
    assert audit["evidence_summary"]["missing_requirements_count"] == 0
    assert audit["knowledge_package"]["critical_missing_ids"] == []


def test_sec4_sec5_cross_language_accounting_per_iter_budget_retention_and_warm_reuse(database):
    user = _make_user(database)
    database.add(RuntimePolicy(
        scope="studio:experience-memory",
        values={"research_enabled": True, "research_iterations": 2, "search_queries": 4, "fetched_documents": 4},
    ))
    database.commit()

    # Brief in THAI with genuine critical network design requirements
    thai_net_brief = (
        "ออกแบบเครือข่ายองค์กรสำหรับสำนักงาน 300 พนักงาน "
        "ต้องแบ่ง VLAN segmentation และ routing อย่างชัดเจน "
        "ต้องวางระบบ Firewall และ ACL เพื่อความปลอดภัยเครือข่าย"
    )

    recorded_queries: list[str] = []
    recorded_caps: list[int | None] = []

    def fake_research(search, queries, effective, deadline, check, diagnostics, *, max_docs_this_call=None):
        q = queries[0]
        recorded_queries.append(q)
        recorded_caps.append(max_docs_this_call)
        diagnostics.queries_attempted += 1
        diagnostics.search_succeeded = True
        now_iso = datetime.now(timezone.utc).isoformat()

        if len(recorded_queries) == 1:
            # Round 1 returns 1 authoritative primary doc covering VLAN segmentation + 1 completely off-topic doc!
            diagnostics.documents_attempted += 2
            return [
                SourceEvidence(
                    title="NIST Campus VLAN Segmentation & Routing Architecture Guide",
                    url="https://csrc.nist.gov/publications/vlan-segmentation-guide",
                    query=q,
                    reliability="primary",
                    license="US-GOV-PD",
                    retrieved_at=now_iso,
                    content_hash="hash-nist-vlan-01",
                    excerpt=(
                        "Enterprise campus network architecture requires dedicated VLAN segmentation and routing "
                        "roles where a specialist engineer designs isolation boundaries and an independent reviewer "
                        "validates and audits every routing table for 300 employees."
                    ),
                ),
                SourceEvidence(
                    title="Unrelated Cooking Recipe Page",
                    url="https://example.org/pasta-recipe",
                    query=q,
                    reliability="public",
                    license="unknown",
                    retrieved_at=now_iso,
                    content_hash="hash-offtopic-02",
                    excerpt=(
                        "Boil salted water in a large pot for ten minutes, simmer crushed tomatoes with fresh basil "
                        "and olive oil over gentle heat, then toss handmade pasta gently before serving warm."
                    ),
                ),
            ]
        # Round 2 refines query to cover Firewall & ACL network security!
        diagnostics.documents_attempted += 1
        return [
            SourceEvidence(
                title="NIST Enterprise Firewall & ACL Network Security Guidelines",
                url="https://csrc.nist.gov/publications/firewall-acl-security",
                query=q,
                reliability="primary",
                license="US-GOV-PD",
                retrieved_at=now_iso,
                content_hash="hash-nist-sec-03",
                excerpt=(
                    "Enterprise network security architecture assigns a specialist engineer to design firewall "
                    "policies and inter-VLAN ACL controls while an independent security auditor verifies and "
                    "validates firewall rules for 300 employees."
                ),
            )
        ]

    options = LearningOptions(external_research=True, retain=True, knowledge_mode="akaa")
    rec1, _ = akaa.prepare(
        database, user, analyse(thai_net_brief, 6), "deterministic", options,
        akaa.learning_policy(database), monotonic() + 30, lambda: None, lambda *_: None,
        embed=lambda *_: None, call_io=lambda fn, timeout=None: fn(),
        search_config=object, research=fake_research,
    )

    # Section 5: Iteration 1 respected per-iteration cap (2 out of 4), allowing Iteration 2 to run a DIFFERENT query!
    assert len(recorded_queries) == 2
    assert recorded_caps[0] == 2
    assert recorded_queries[0] != recorded_queries[1], "Must refine query rather than repeating identical query"

    # Section 4: Cross-language Thai requirements matched English NIST sources AND off-topic source explicitly classified!
    audit1 = rec1.evidence.akaa
    sc = audit1["knowledge_package"]["status_counts"]
    bucket_sum = (
        sc["accepted"] + sc["rejected"] + sc["pending"] + sc["insufficient"]
        + sc["expired"] + sc["ineligible"] + sc["unmapped"] + sc["evaluation_error"]
    )
    assert bucket_sum == sc["retrieved"], f"Disposition sum {bucket_sum} != retrieved {sc['retrieved']}: {sc}"
    assert sc["accepted"] >= 2, f"Cross-language NIST sources must be accepted, got {sc}"
    assert sc["unmapped"] == 0, f"Zero silent unmapped items allowed, got {sc}"
    assert sc["ineligible"] >= 1, f"Off-topic cooking page must be explicitly classified as INELIGIBLE, got {sc}"

    # Section 5: Verified knowledge retained in DB with provenance!
    assert len(audit1["retained_ids"]) >= 2
    stored_items = database.query(KnowledgeItem).filter(KnowledgeItem.owner_id == user.id).all()
    assert len(stored_items) >= 2
    assert audit1["sufficiency_status"] == "READY"

    # Section 8: Warm Reuse — Job 2 with external_research=True MUST reuse stored knowledge & SKIP web search!
    warm_searches = []

    def fail_on_warm_search(*args, **kwargs):
        warm_searches.append(args)
        raise AssertionError("Warm reuse with sufficient internal knowledge must NOT search web!")

    rec2, _ = akaa.prepare(
        database, user, analyse(thai_net_brief, 6), "deterministic", options,
        akaa.learning_policy(database), monotonic() + 30, lambda: None, lambda *_: None,
        embed=lambda *_: None, call_io=lambda fn, timeout=None: fn(),
        search_config=object, research=fail_on_warm_search,
    )
    assert len(warm_searches) == 0
    audit2 = rec2.evidence.akaa
    assert audit2["sufficiency_status"] == "READY"
    assert audit2["termination"] == "internal_sufficient"
    assert rec2.evidence.research == "not_needed"


def test_sec6_deterministic_validation_rejects_hallucinated_verifier_quotes_and_logs_diagnostics(database):
    user = _make_user(database)
    database.add(RuntimePolicy(scope="studio:experience-memory", values={"research_enabled": True}))
    database.commit()

    def public_source_research(search, queries, effective, deadline, check, diagnostics, *, max_docs_this_call=None):
        diagnostics.queries_attempted += 1
        diagnostics.documents_attempted += 1
        diagnostics.search_succeeded = True
        return [
            SourceEvidence(
                title="Public Networking Guide",
                url="https://netguide.example.org/vlan",
                query=queries[0],
                reliability="public",
                license="unknown",
                retrieved_at=datetime.now(timezone.utc).isoformat(),
                content_hash="hash-pub-01",
                excerpt=(
                    "VLAN segmentation separates campus network broadcast domains for enterprise offices so each "
                    "department operates within a distinct routed subnet with clear specialist review procedures."
                ),
            )
        ]

    # Simulate a weak local model emitting a fabricated quote not in the excerpt!
    def hallucinating_verifier(dataset):
        req_id = dataset["requirements"][0]["id"]
        crit_id = dataset["requirements"][0]["criteria"][0]["id"]
        ev_id = dataset["evidence"][0]["id"]
        return akaa.SemanticVerification(claims=[
            akaa.SemanticClaim(
                requirement_id=req_id,
                criterion_id=crit_id,
                evidence_id=ev_id,
                disposition="supported",
                quote="This fabricated sentence does not exist anywhere in the source text at all.",
                rationale="Hallucinated test claim",
            )
        ])

    brief = "ออกแบบระบบ VLAN segmentation สำหรับเครือข่ายองค์กร 200 เครื่อง ต้องมี Root, Manager, Specialist"
    rec, _ = akaa.prepare(
        database, user, analyse(brief, 6), "deterministic",
        LearningOptions(external_research=True, retain=False, knowledge_mode="akaa"),
        akaa.learning_policy(database), monotonic() + 30, lambda: None, lambda *_: None,
        embed=lambda *_: None, call_io=lambda fn, timeout=None: fn(),
        search_config=object, research=public_source_research, verifier=hallucinating_verifier,
    )
    audit = rec.evidence.akaa
    vdiag = audit["verifier_diagnostics"]
    assert vdiag["invoked"] >= 1
    assert vdiag["claims_returned"] >= 1
    assert vdiag["claims_accepted"] == 0
    assert vdiag["claims_rejected_invalid_quote"] >= 1
    # Gate MUST stay BLOCKED (never passes on hallucinated claims!)
    assert audit["sufficiency_status"] == "BLOCKED"


def test_sec6_local_model_criterion_id_echo_normalized_deterministically():
    spec = rksa.freeze(analyse("ต้องออกแบบ VLAN segmentation และ routing สำหรับ 300 พนักงาน", 6), freshness_days=90)
    vlan_req = next(r for r in spec.requirements if r.topic == "network_segmentation")
    ver_crit = next(c for c in vlan_req.criteria if c.kind == "verification")
    now_iso = datetime.now(timezone.utc).isoformat()
    quote = "An independent network reviewer validates and audits VLAN isolation boundaries for 300 employees."
    item = akaa.Evidence(
        id="source:nist-vlan-local-test",
        kind="source",
        domain="network",
        topic="network_segmentation",
        text=f"Enterprise campus VLAN segmentation design guide. {quote}",
        verified_at=now_iso,
        source=SourceEvidence(
            title="NIST VLAN Guide",
            url="https://csrc.nist.gov/publications/vlan-test",
            query="VLAN segmentation official guidelines",
            reliability="primary",
            license="US-GOV-PD",
            retrieved_at=now_iso,
            content_hash="hash-local-norm-1",
            excerpt=f"Enterprise campus VLAN segmentation design guide. {quote}",
        ),
    )
    # Simulate ollama/qwen3-fast-instruct echoing criterion_id into requirement_id
    echoed_claim = akaa.SemanticClaim(
        requirement_id=ver_crit.id,
        criterion_id=ver_crit.id,
        evidence_id=item.id,
        disposition="supported",
        quote=quote,
        rationale="Exact verbatim quote naming reviewer validation.",
    )
    mappings = akaa.verify(spec, [item], [echoed_claim])
    assert any(
        m.requirement_id == vlan_req.id
        and m.criterion_id == ver_crit.id
        and m.disposition == "supported"
        and m.reason == "anchored_semantic"
        for m in mappings
    )
    assert not any(m.reason == "invalid_reference" for m in mappings)


# ---------------------------------------------------------------------------
# Section 7: Rich learning_gate_diagnostics & Continue Research Checkpoint Resume
# ---------------------------------------------------------------------------

def test_sec7_blocked_diagnostics_and_continue_research_checkpoint_cap(database, monkeypatch):
    user = _make_user(database)
    now = datetime.now(timezone.utc)
    ckpt = {
        "schema_version": 2,
        "job_id": "job-blocked-diag-1",
        "request_payload": {
            "requirements": ENTERPRISE_NETWORK_BRIEF,
            "architect_model_id": "model-1",
            "max_agents": 6,
            "budget": "balanced",
            "learning": {"external_research": True, "retain": True, "knowledge_mode": "akaa"},
        },
        "current_stage": "knowledge_sufficiency",
        "stages": {
            "learning_retrieval": {"job_id": "job-blocked-diag-1", "stage_id": "learning_retrieval", "status": "completed", "items_processed": 2, "summary": "Retrieved 2"},
            "evidence_evaluation": {"job_id": "job-blocked-diag-1", "stage_id": "evidence_evaluation", "status": "completed", "items_processed": 2, "summary": "Evaluated 2"},
            "knowledge_sufficiency": {"job_id": "job-blocked-diag-1", "stage_id": "knowledge_sufficiency", "status": "blocked", "items_processed": 1, "summary": "BLOCKED"},
        },
        "knowledge_sufficiency": "BLOCKED",
        "missing_requirements": [
            {
                "requirement_id": "req-net-sec",
                "category": "DOMAIN_KNOWLEDGE",
                "domain": "network",
                "topic": "network_security",
                "priority": "critical",
                "description": "ต้องวางระบบ Firewall และ ACL เพื่อความปลอดภัยเครือข่าย",
                "critical_reason": "Mandatory specialized design facet 'network_security' requires verified evidence before team design.",
            }
        ],
        "critical_missing_ids": ["req-net-sec"],
        "continue_research_rounds": 0,
        "continue_research_requested": False,
        "evidence": {
            "schema_version": 3,
            "analysis": "deterministic",
            "retrieval": "lexical_metadata",
            "decision": "insufficient",
            "research": "budget_exhausted",
            "matches": [],
            "sources": [],
            "adaptation": [],
            "limitations": ["Critical requirements missing verified evidence."],
            "elapsed_ms": 1200,
            "research_trace": {
                "provider": "SearXNG",
                "queries": [{"query": "enterprise network security firewall official guidelines", "outcome": "completed", "discoveries": 4}],
                "pages": [],
                "discovered": 4,
                "extracted": 2,
                "limits_reached": ["pages"],
                "service_error": None,
            },
            "akaa": {
                "audit_id": "audit-1",
                "termination": "research_budget",
                "iterations": [{"iteration": 1, "query": "enterprise network security firewall official guidelines", "coverage": 0.0}],
                "decision": {"coverage": 0.0, "threshold": 90, "sufficient": False, "critical_met": 0, "critical_total": 1, "contradiction_gate": True, "requirements": []},
                "policy": {"sufficiency_threshold": 90},
                "specification": {"domains": ["network"], "requirements": [{"id": "req-net-sec"}], "non_domain_requirements": [{"id": "non-1"}]},
                "sufficiency_status": "BLOCKED",
                "sufficiency_detail_status": "BLOCKED",
                "knowledge_package": {
                    "coverage": 0.0,
                    "sufficiency_status": "BLOCKED",
                    "sufficiency_detail_status": "BLOCKED",
                    "status_counts": {
                        "retrieved": 2, "evaluated": 2, "accepted": 0, "rejected": 1,
                        "pending": 0, "insufficient": 0, "expired": 0, "ineligible": 1,
                        "unmapped": 0, "evaluation_error": 0, "missing_requirements_count": 1,
                    },
                    "missing_requirements": [
                        {
                            "requirement_id": "req-net-sec",
                            "category": "DOMAIN_KNOWLEDGE",
                            "domain": "network",
                            "topic": "network_security",
                            "priority": "critical",
                            "description": "ต้องวางระบบ Firewall และ ACL เพื่อความปลอดภัยเครือข่าย",
                            "critical_reason": "Mandatory specialized design facet 'network_security' requires verified evidence before team design.",
                        }
                    ],
                    "accepted_evidence": [],
                    "rejected_evidence": [
                        {
                            "evidence_id": "source:bad-1",
                            "requirement_id": "req-net-sec",
                            "title": "Off-topic page",
                            "kind": "source",
                            "domain": "general",
                            "status": "INELIGIBLE",
                            "evaluation_label": "REJECTED",
                            "reasons": ["off_topic_or_unrelated_domain"],
                            "source_url": "https://example.org/offtopic",
                            "confidence": 0.0,
                        }
                    ],
                    "pending_candidates": [],
                },
            },
        },
    }
    job = ArchitectJob(
        id="job-blocked-diag-1",
        owner=user.id,
        submission="sub-diag-1",
        digest="dig-1",
        state="blocked",
        provider="cerebras",
        model="qwen-3.8-27b",
        policy={"_request_payload": ckpt["request_payload"], "_learning_enabled": True, "job_workers": 2, "job_queue": 4, "architect_seconds": 120, "beat_seconds": 10},
        deadline=now,
        heartbeat=now,
        learning_checkpoint=ckpt,
        history=[],
    )
    database.add(job)
    database.commit()

    snap = architect_jobs.status(job)
    assert snap["can_continue_research"] is True
    diag = snap["learning_gate_diagnostics"]
    assert diag is not None
    assert diag["evidence_counts"]["retrieved"] == 2
    assert diag["evidence_counts"]["ineligible"] == 1
    assert diag["evidence_counts"]["missing_requirements"] == 1
    assert diag["missing_requirements"][0]["category"] == "DOMAIN_KNOWLEDGE"
    assert "network_security" in diag["missing_requirements"][0]["critical_reason"]
    assert diag["research"]["iterations_count"] == 1
    assert diag["research"]["queries"] == ["enterprise network security firewall official guidelines"]
    assert diag["research"]["termination"] == "research_budget"
    assert len(diag["discovered_evidence"]) == 1
    assert diag["discovered_evidence"][0]["reasons"] == ["off_topic_or_unrelated_domain"]

    # Hard cap enforcement: once continue_research_rounds == MAX_CONTINUE_RESEARCH_ROUNDS, must reject with 409!
    job.learning_checkpoint = {**ckpt, "continue_research_rounds": architect_jobs.MAX_CONTINUE_RESEARCH_ROUNDS}
    database.commit()
    database.refresh(job)
    snap_capped = architect_jobs.status(job)
    assert snap_capped["can_continue_research"] is False
    assert "Maximum checkpoint research extension rounds reached" in snap_capped["learning_gate_diagnostics"]["research"]["continue_research_blocked_reason"]

    # Mock catalog so we reach the hard-cap guard inside resume_job
    fake_model = type("M", (), {"id": "model-1", "architect_eligible": True, "provider_connection_id": "pc-1", "provider_name": "cerebras", "model_id": "qwen-3.8-27b"})()
    monkeypatch.setattr(architect_jobs, "available_catalog", lambda *_: type("C", (), {"models": [fake_model]})())
    monkeypatch.setattr(architect_jobs, "provider_policy", lambda *_: {"job_workers": 2, "job_queue": 4, "architect_seconds": 120, "beat_seconds": 10})
    with pytest.raises(RunRequestError) as exc_info:
        architect_jobs.resume_job(database, user, job, continue_research=True)
    assert exc_info.value.error_code == "RESEARCH_BUDGET_EXHAUSTED"
    assert exc_info.value.status_code == 409
