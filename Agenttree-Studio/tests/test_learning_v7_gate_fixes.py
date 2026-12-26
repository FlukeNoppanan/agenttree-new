"""Unit tests for v7 Self-Learning Gate, Query-Focused Windowing, Proportional RKSA,
Scoped Material Contradiction, and Synchronous Knowledge Embedding + Queue Drain."""
from __future__ import annotations

from time import monotonic
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.learning import akaa, knowledge
from backend.learning.contracts import LearningOptions, SourceEvidence
from backend.learning.embeddings import Vector
from backend.learning.evidence_integrity import SufficiencyGateStatus, determine_sufficiency_gate
from backend.learning.open_domain import (
    DomainDescriptor,
    OpenDomainAnalysisPayload,
    OpenDomainRequirementDraft,
    UserIntentAnalysis,
    open_domain_prompt_instructions,
    validate_and_repair_requirements,
)
from backend.learning.requirements import analyse
from backend.learning.rksa import Criterion, Mapping, Requirement, Specification, canonical, evaluate
from backend.learning.semantic_verification import (
    VERIFIER_PASSAGE_CHARS,
    SemanticClaim,
    SemanticVerification,
    quote_spans,
    select_passage,
)
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem, KnowledgeSource
from backend.models.runtime_policy import RuntimePolicy
from tests.test_team_architect import architecture, seed  # noqa: F401


# ---------------------------------------------------------------------------
# 1. No LLM-guessed numbers or "The system..." in DOMAIN_KNOWLEDGE criteria + critical cap
# ---------------------------------------------------------------------------

def test_v7_sanitizes_guessed_numbers_and_system_prefixes_and_caps_criticals():
    prompt = open_domain_prompt_instructions()
    assert "NEVER fabricate or guess specific numeric thresholds" in prompt
    assert "NEVER start criteria with 'The system...'" in prompt
    assert "1-2 concise core DOMAIN_KNOWLEDGE" in prompt

    brief = (
        "Design an AI team to monitor occupational heat stress and drinking water safety "
        "grounded in authoritative NIOSH, OSHA, and WHO guidelines."
    )
    primary = DomainDescriptor(
        domain_name="occupational_health_safety",
        display_name="Occupational Health & Water Safety",
        search_concepts=["NIOSH WBGT heat stress", "WHO drinking water guidelines"],
        excluded_contexts=["network_infrastructure"],
    )
    intent = UserIntentAnalysis(
        user_goal=brief,
        primary_domain=primary,
        domain_knowledge_required=True,
        classification_source="learning_model",
    )
    r1 = OpenDomainRequirementDraft(
        title="WHO Chemical Parameter Standards",
        description="Authoritative WHO drinking water chemical parameter guidelines.",
        category="DOMAIN_KNOWLEDGE",
        domain="occupational_health_safety",
        subdomain="who_chemical",
        critical=True,
        importance="critical",
        acceptance_criteria=[
            "pH range defined as 6.5-8.5 as per WHO guidelines",
            "Turbidity limit set at 5 NTU (with 1 NTU preferred) for drinking water",
            "The system correctly identifies the WHO guideline value for E. coli as 0 CFU/100mL",
        ],
        search_concepts=["WHO drinking water chemical parameters"],
    )
    r2 = OpenDomainRequirementDraft(
        title="NIOSH Heat Stress Acclimatization",
        description="Authoritative NIOSH/OSHA heat stress and acclimatization protocols.",
        category="DOMAIN_KNOWLEDGE",
        domain="occupational_health_safety",
        subdomain="niosh_heat",
        critical=True,
        importance="critical",
        acceptance_criteria=[
            "The system implements the OSHA/NIOSH acclimatization schedule (e.g., 50% of normal work on Day 1, 100% by Day 14).",
            "Sampling depth specified as 0-20 cm with CV < 15% per ISO 14235",
            "Authoritative WBGT heat stress assessment framework published by NIOSH",
        ],
        search_concepts=["NIOSH WBGT acclimatization"],
    )
    r3 = OpenDomainRequirementDraft(
        title="Secondary Water Testing Protocol",
        description="Additional field water testing documentation.",
        category="DOMAIN_KNOWLEDGE",
        domain="occupational_health_safety",
        subdomain="field_water",
        critical=True,
        importance="critical",
        acceptance_criteria=[
            "Authoritative water sampling and laboratory preservation methodology per WHO",
            "Key chemical and microbiological parameters for drinking water safety",
        ],
        search_concepts=["WHO water sampling preservation"],
    )
    payload = OpenDomainAnalysisPayload(intent=intent, requirements=[r1, r2, r3])
    repaired, result = validate_and_repair_requirements(brief, payload)

    assert result.repaired_count >= 3
    dk = [r for r in repaired.requirements if r.category == "DOMAIN_KNOWLEDGE"]
    # Max 2 critical DOMAIN_KNOWLEDGE items kept critical
    assert sum(1 for r in dk if r.critical) == 2
    assert dk[2].critical is False

    # All guessed numbers & "The system..." prefixes removed while preserving standard hints
    for crit in dk[0].acceptance_criteria:
        assert "6.5-8.5" not in crit
        assert "5 NTU" not in crit
        assert not crit.lower().startswith("the system")
    assert any("WHO" in c for c in dk[0].acceptance_criteria)

    for crit in dk[1].acceptance_criteria:
        assert "50%" not in crit
        assert "0-20 cm" not in crit
        assert "< 15%" not in crit
        assert not crit.lower().startswith("the system")
    assert "Authoritative WBGT heat stress assessment framework published by NIOSH" in dk[1].acceptance_criteria
    assert any("ISO 14235" in c for c in dk[1].acceptance_criteria)


def test_v7_preserves_explicit_user_brief_numbers_and_pollutant_names():
    brief = "Design a PM2.5 monitoring team compliant with WHO 2021 guidelines for a facility with 45 workers."
    primary = DomainDescriptor(
        domain_name="air_quality",
        display_name="Air Quality",
        search_concepts=["WHO 2021 PM2.5"],
    )
    intent = UserIntentAnalysis(
        user_goal=brief,
        primary_domain=primary,
        domain_knowledge_required=True,
        classification_source="learning_model",
    )
    req = OpenDomainRequirementDraft(
        title="PM2.5 Air Quality Standards",
        description="PM2.5 guidelines per WHO 2021 for 45 workers.",
        category="DOMAIN_KNOWLEDGE",
        domain="air_quality",
        subdomain="pm25",
        acceptance_criteria=[
            "Authoritative WHO 2021 PM2.5 air quality assessment guidelines",
            "Exposure assessment methods applicable to 45 workers in an indoor facility",
        ],
        search_concepts=["WHO 2021 PM2.5"],
    )
    repaired, _ = validate_and_repair_requirements(brief, OpenDomainAnalysisPayload(intent=intent, requirements=[req]))
    assert repaired.requirements[0].acceptance_criteria == req.acceptance_criteria


# ---------------------------------------------------------------------------
# 2. Query-Focused Windowing for long PDF/HTML documents + quote span safety
# ---------------------------------------------------------------------------

def test_v7_query_focused_window_skips_pdf_cover_toc_and_bibliography():
    cover = (
        "World Health Organization\n"
        "Guidelines for Drinking-Water Quality, Fourth Edition\n"
        "ISBN 978-92-4-004506-4\n"
        "All rights reserved. Copyright 2022 World Health Organization.\n"
        "Preface and Acknowledgements: Many contributors assisted in editing this manual.\n"
    ) * 4
    toc = (
        "Table of Contents\n"
        "1. Introduction to drinking water quality ...................... 1\n"
        "2. Microbial hazards and E. coli turbidity .................... 15\n"
        "3. Chemical parameters pH residual chlorine ................... 42\n"
        "4. Surveillance and sampling frequency ........................ 78\n"
        "5. Disinfection and turbidity management ...................... 112\n"
        "6. Annexes and guideline tables ............................... 185\n"
    ) * 5
    filler = (
        "Administrative procedures for regional workshops and committee meetings are archived in the secretariat "
        "repository. Delegates reviewed editorial formatting and translation conventions across member states.\n\n"
    ) * 18
    target_section = (
        "Chapter 8: Chemical and Microbial Guideline Parameters for Drinking Water Safety.\n"
        "WHO drinking water guidelines establish Escherichia coli (E. coli) and thermotolerant coliform bacteria "
        "as the primary microbial indicators of faecal contamination, requiring zero detectable E. coli per 100 mL "
        "in treated water entering the distribution system. Standard enumeration uses membrane filtration (MF) "
        "and multiple-tube fermentation (MPN) procedures.\n\n"
        "For effective chlorine disinfection and operational monitoring, turbidity should be maintained below "
        "1 NTU where feasible and always below 5 NTU, while free residual chlorine at the point of delivery "
        "ensures ongoing microbial protection alongside operational pH monitoring across treatment stages."
    )
    bibliography = (
        "References\n"
        "Smith et al. (2018) Water treatment review. doi: 10.1000/water1.\n"
        "Jones et al. (2019) Drinking water turbidity. doi: 10.1000/water2.\n"
        "Brown et al. (2020) Microbial coliform testing. doi: 10.1000/water3.\n"
        "Taylor et al. (2021) Residual chlorine decay. doi: 10.1000/water4.\n"
    ) * 5

    full_pdf_text = "\n\n".join([cover, toc, filler, target_section, bibliography])
    assert len(full_pdf_text) > 7000

    query_ctx = (
        "WHO drinking water quality standards E. coli membrane filtration MPN "
        "turbidity residual chlorine disinfection monitoring"
    )
    window = select_passage(full_pdf_text, query_ctx, limit=VERIFIER_PASSAGE_CHARS)
    assert len(window) <= VERIFIER_PASSAGE_CHARS
    assert "Escherichia coli (E. coli)" in window
    assert "membrane filtration (MF)" in window
    assert "free residual chlorine" in window
    # Cover / TOC should not dominate over actual Chapter 8 content
    assert "Table of Contents" not in window

    # Every span emitted by quote_spans() MUST be a verbatim contiguous substring of full_pdf_text
    spans = quote_spans(window)
    assert spans
    full_canon = canonical(full_pdf_text)
    for span in spans:
        assert canonical(span) in full_canon

    # Multi-section dispersed PDF: Chapter 3 (microbial) and Chapter 9 (chemical) separated by >5,000 chars
    sec_microbial = (
        "Chapter 3: Microbial Monitoring.\n"
        "WHO guidelines establish Escherichia coli (E. coli) enumeration via membrane filtration (MF) "
        "and multiple-tube fermentation (MPN) procedures as primary microbial safety verification."
    )
    sec_chemical = (
        "Chapter 9: Disinfection and Chemical Controls.\n"
        "Operational turbidity control and free residual chlorine monitoring across distribution networks "
        "ensure persistent disinfection efficacy at the point of delivery."
    )
    dispersed_pdf = "\n\n".join([cover, toc, sec_microbial, filler, filler, sec_chemical, bibliography])
    dispersed_window = select_passage(dispersed_pdf, query_ctx, limit=VERIFIER_PASSAGE_CHARS)
    assert len(dispersed_window) <= VERIFIER_PASSAGE_CHARS
    assert "membrane filtration (MF)" in dispersed_window
    assert "free residual chlorine" in dispersed_window
    assert "Table of Contents" not in dispersed_window
    for span in quote_spans(dispersed_window):
        assert canonical(span) in canonical(dispersed_pdf)


# ---------------------------------------------------------------------------
# 3. Proportional RKSA scoring & scoped material_contradiction
# ---------------------------------------------------------------------------

def test_v7_proportional_rksa_scoring_and_ready_threshold():
    def mk_req(rid: str, weight: float, priority: str) -> Requirement:
        return Requirement(
            id=rid,
            description=f"Domain requirement {rid}",
            domain="soil_health",
            topic=rid,
            priority=priority,  # type: ignore[arg-type]
            weight=weight,
            criteria=(
                Criterion(id=f"{rid}:app", kind="applicability", description="Standard framework"),
                Criterion(id=f"{rid}:cap", kind="capability", description="Key indicators"),
                Criterion(id=f"{rid}:ver", kind="verification", description="Measurement method"),
            ),
        )

    # Single requirement with 2/3 SUPPORTS -> proportional 0.6667 (NOT capped at 0.5)
    spec_one = Specification(objective="Soil health", domains=("soil_health",), requirements=(mk_req("r1", 5, "critical"),), version=2)
    m_two_of_three = [
        Mapping(requirement_id="r1", criterion_id="r1:app", evidence_id="src-1", disposition="supported", reason="anchored_semantic"),
        Mapping(requirement_id="r1", criterion_id="r1:cap", evidence_id="src-2", disposition="supported", reason="anchored_semantic"),
    ]
    d_two = evaluate(spec_one, m_two_of_three, threshold=90.0)
    assert pytest.approx(d_two.requirements[0].score, abs=1e-3) == 2 / 3
    assert pytest.approx(d_two.coverage, abs=0.1) == 66.67
    assert not d_two.sufficient

    # 2 SUPPORTS + 1 PARTIAL -> 2.5 / 3 = 0.8333
    m_two_plus_partial = [
        *m_two_of_three,
        Mapping(requirement_id="r1", criterion_id="r1:ver", evidence_id="src-3", disposition="partial", reason="anchored_semantic_partial"),
    ]
    d_25 = evaluate(spec_one, m_two_plus_partial, threshold=90.0)
    assert pytest.approx(d_25.requirements[0].score, abs=1e-3) == 2.5 / 3
    assert set(d_25.requirements[0].evidence_ids) == {"src-1", "src-2", "src-3"}

    # Critical req fully met (1.0, weight 5) + required req at 2.5/3 (0.8333, weight 3) -> weighted 93.75% >= 90% -> READY!
    spec_two = Specification(
        objective="Soil health and sampling",
        domains=("soil_health",),
        requirements=(mk_req("crit", 5, "critical"), mk_req("req", 3, "required")),
        version=2,
    )
    mappings_ready = [
        Mapping(requirement_id="crit", criterion_id="crit:app", evidence_id="s1", disposition="supported", reason="anchored_semantic"),
        Mapping(requirement_id="crit", criterion_id="crit:cap", evidence_id="s1", disposition="supported", reason="anchored_semantic"),
        Mapping(requirement_id="crit", criterion_id="crit:ver", evidence_id="s2", disposition="supported", reason="anchored_semantic"),
        Mapping(requirement_id="req", criterion_id="req:app", evidence_id="s3", disposition="supported", reason="anchored_semantic"),
        Mapping(requirement_id="req", criterion_id="req:cap", evidence_id="s3", disposition="supported", reason="anchored_semantic"),
        Mapping(requirement_id="req", criterion_id="req:ver", evidence_id="s4", disposition="partial", reason="anchored_semantic_partial"),
    ]
    d_ready = evaluate(spec_two, mappings_ready, threshold=90.0)
    assert d_ready.critical_met == 1 and d_ready.critical_total == 1
    assert d_ready.coverage >= 90.0
    assert d_ready.sufficient is True
    assert determine_sufficiency_gate(d_ready, spec_two)[0] == SufficiencyGateStatus.READY


def test_v7_scoped_material_contradiction_ignores_single_source_llm_guess_but_blocks_user_or_dual_source():
    # Case A: User brief has NO numbers; LLM guessed "50% on Day 1"; single NIOSH source disagrees -> NOT material contradiction
    c1 = Criterion(
        id="heat:app",
        kind="applicability",
        description="Acclimatization schedule specifies 50% of normal work on Day 1 and 100% by Day 14.",
    )
    req = Requirement(
        id="heat",
        description="NIOSH and OSHA occupational heat stress acclimatization guidelines.",
        domain="occupational_heat",
        topic="acclimatization",
        priority="critical",
        weight=5,
        criteria=(c1,),
        search_concepts=("NIOSH acclimatization schedule",),
    )
    spec_v2 = Specification(
        objective="Design an AI team for occupational heat stress monitoring grounded in NIOSH and OSHA standards.",
        domains=("occupational_heat",),
        requirements=(req,),
        version=2,
    )
    quote_niosh = "NIOSH recommends new workers start with 20% exposure on Day 1 and increase by 20% each additional day."
    src_niosh = SourceEvidence(
        title="NIOSH Heat Stress Criteria",
        url="https://www.cdc.gov/niosh/docs/2016-106/",
        query="NIOSH acclimatization",
        content_hash="niosh-1",
        retrieved_at=utc_now().isoformat(),
        reliability="primary",
        excerpt=quote_niosh,
    )
    ev_niosh = akaa.Evidence("source:niosh", "source", req.domain, req.topic, quote_niosh, utc_now(), source=src_niosh)
    claim_conflict = SemanticClaim(
        requirement_id=req.id,
        criterion_id=c1.id,
        evidence_id=ev_niosh.id,
        verdict="CONTRADICTS",
        quote=quote_niosh,
        reason="NIOSH specifies 20% on Day 1, not 50%.",
    )
    mapped_a = akaa.verify(spec_v2, [ev_niosh], [claim_conflict], reviewed={(req.id, ev_niosh.id)}, require_semantic=True)
    assert mapped_a[0].disposition == "rejected"
    assert mapped_a[0].reason == "ungrounded_single_source_conflict"
    dec_a = evaluate(spec_v2, mapped_a)
    assert dec_a.contradiction_gate is True
    assert "material_contradiction" not in dec_a.reasons

    # Case B: Two independent primary sources disagree (OSHA SUPPORTS vs CDC CONTRADICTS)
    # Under v8, when a primary source already supports an ungrounded (non-brief) criterion,
    # a single contradicting source is logged as conflict_note_primary_supported (does NOT zero score),
    # whereas when the constraint IS stated in the user brief, dual primary conflict triggers material_contradiction.
    quote_other = "OSHA acclimatization schedule specifies 50% of normal work on Day 1 for returning workers."
    src_other = SourceEvidence(
        title="OSHA Heat Guide",
        url="https://www.osha.gov/heat-exposure/acclimatization",
        query="OSHA acclimatization",
        content_hash="osha-1",
        retrieved_at=utc_now().isoformat(),
        reliability="primary",
        excerpt=quote_other,
    )
    ev_other = akaa.Evidence("source:osha", "source", req.domain, req.topic, quote_other, utc_now(), source=src_other)
    claim_support = SemanticClaim(
        requirement_id=req.id,
        criterion_id=c1.id,
        evidence_id=ev_other.id,
        verdict="SUPPORTS",
        quote=quote_other,
        reason="OSHA explicitly states 50% on Day 1.",
    )
    mapped_b_ungrounded = akaa.verify(
        spec_v2,
        [ev_niosh, ev_other],
        [claim_conflict, claim_support],
        reviewed={(req.id, ev_niosh.id), (req.id, ev_other.id)},
        require_semantic=True,
    )
    assert any(m.reason == "conflict_note_primary_supported" for m in mapped_b_ungrounded)
    dec_b_ungrounded = evaluate(spec_v2, mapped_b_ungrounded)
    assert dec_b_ungrounded.contradiction_gate is True
    assert dec_b_ungrounded.requirements[0].score == 1.0

    spec_v2_brief_50 = spec_v2.model_copy(
        update={
            "objective": (
                "Design a heat stress team enforcing 50% of normal work on Day 1 and 100% by Day 14 per NIOSH and OSHA."
            )
        }
    )
    mapped_b = akaa.verify(
        spec_v2_brief_50,
        [ev_niosh, ev_other],
        [claim_conflict, claim_support],
        reviewed={(req.id, ev_niosh.id), (req.id, ev_other.id)},
        require_semantic=True,
    )
    assert any(m.disposition == "contradiction" for m in mapped_b)
    dec_b = evaluate(spec_v2_brief_50, mapped_b)
    assert dec_b.contradiction_gate is False
    assert "material_contradiction" in dec_b.reasons

    # Case C: Explicit number stated in user brief ("20% on Day 1") contradicted by single source -> MATERIAL contradiction
    spec_user_num = Specification(
        objective="Design a heat stress team enforcing NIOSH 20% exposure on Day 1 for new workers.",
        domains=("occupational_heat",),
        requirements=(
            req.model_copy(
                update={
                    "criteria": (
                        Criterion(
                            id="heat:app",
                            kind="applicability",
                            description="NIOSH acclimatization enforces 20% exposure on Day 1.",
                        ),
                    )
                }
            ),
        ),
        version=2,
    )
    quote_bad = "NIOSH acclimatization permits 80% exposure on Day 1 for new workers."
    ev_bad = akaa.Evidence(
        "source:bad",
        "source",
        req.domain,
        req.topic,
        quote_bad,
        utc_now(),
        source=src_other.model_copy(update={"excerpt": quote_bad}),
    )
    claim_user_conflict = SemanticClaim(
        requirement_id=req.id,
        criterion_id="heat:app",
        evidence_id=ev_bad.id,
        verdict="CONTRADICTS",
        quote=quote_bad,
        reason="80% conflicts with user-required 20% on Day 1.",
    )
    mapped_c = akaa.verify(
        spec_user_num,
        [ev_bad],
        [claim_user_conflict],
        reviewed={(req.id, ev_bad.id)},
        require_semantic=True,
    )
    assert mapped_c[0].disposition == "contradiction"
    assert evaluate(spec_user_num, mapped_c).contradiction_gate is False


# ---------------------------------------------------------------------------
# 4. Synchronous embedding on Retain + fallback to queued + queue drain
# ---------------------------------------------------------------------------

def test_v7_synchronous_embedding_during_retain_and_timeout_fallback(database, architecture, monkeypatch):
    _, user, _ = architecture
    c1 = Criterion(id="w:app", kind="applicability", description="Authoritative WHO drinking water guidelines.")
    c2 = Criterion(id="w:cap", kind="capability", description="Key microbial safety indicators.")
    req = Requirement(
        id="w",
        description="WHO drinking water safety standards.",
        domain="drinking_water",
        topic="who_water",
        priority="critical",
        weight=5,
        criteria=(c1, c2),
        search_concepts=("WHO drinking water guidelines",),
    )
    spec = Specification(objective=req.description, domains=(req.domain,), requirements=(req,), version=2)
    monkeypatch.setattr(akaa, "freeze", lambda *_args, **_kwargs: spec)
    # Pretend native retrieval is enabled with a pinned generation (on SQLite, persist skips PG SQL but still embeds!)
    monkeypatch.setattr(akaa.native_retrieval, "available", lambda _db: True)
    monkeypatch.setattr(akaa.native_retrieval, "search", lambda *a, **kw: akaa.native_retrieval.Candidates([], {"route": "mock"}))
    monkeypatch.setattr(knowledge, "drain_pending_index_jobs", lambda *a, **kw: {"drained": 0, "failed": 0, "skipped": 0})

    database.add(
        RuntimePolicy(
            scope="studio:experience-memory",
            values={
                "retrieval_profile": "native",
                "native_model": "qwen3-embedding:0.6b",
                "native_digest": "digest-v7",
                "research_enabled": True,
                "knowledge_retention": True,
                "search_queries": 2,
                "research_iterations": 2,
                "fetched_documents": 4,
            },
        )
    )
    database.commit()

    quote = "WHO drinking water guidelines require absence of E. coli in any 100 mL sample of treated water."
    src = SourceEvidence(
        title="WHO Guidelines",
        url="https://www.who.int/publications/drinking-water",
        query="WHO drinking water guidelines",
        content_hash="who-hash-v7",
        retrieved_at=utc_now().isoformat(),
        reliability="primary",
        excerpt=f"Technical overview. {quote} Operational monitoring applies continuously.",
        license="PRIMARY-DOC-SUMMARY",
    )

    def fake_research(_search, _queries, _policy, _deadline, _check, diagnostics, **_kw):
        diagnostics.queries_attempted += 1
        diagnostics.search_succeeded += 1
        diagnostics.documents_attempted += 1
        return [src]

    def fake_verifier(payload):
        ev_id = payload["evidence"][0]["id"]
        # Support ONLY c1 (so decision.sufficient is False — verifying intermediate round STILL embeds!)
        return SemanticVerification(
            claims=[
                SemanticClaim(
                    requirement_id=req.id,
                    criterion_id=c1.id,
                    evidence_id=ev_id,
                    verdict="SUPPORTS",
                    quote=quote,
                    reason="Direct WHO drinking water standard quote.",
                )
            ]
        )

    embed_calls: list[str] = []

    def fake_embed(text_val, timeout=None):
        embed_calls.append(text_val)
        return Vector(model="qwen3-embedding:0.6b", digest="digest-v7", values=[0.01] * 1024)

    rec, _ = akaa.prepare(
        database,
        user,
        analyse(req.description, 4),
        "deterministic",
        LearningOptions(knowledge_mode="akaa", external_research=True, retain=True),
        akaa.learning_policy(database),
        monotonic() + 60,
        lambda: None,
        lambda *_: None,
        embed=fake_embed,
        call_io=lambda fn, timeout=None: fn(),
        search_config=object,
        research=fake_research,
        verifier=fake_verifier,
    )
    audit = rec.evidence.akaa
    assert audit["embedding_summary"].get("generated", 0) >= 1
    assert audit["embedding_summary"].get("queued", 0) == 0
    retained_id = audit["retained_ids"][0]
    item = database.get(KnowledgeItem, retained_id)
    assert item is not None and isinstance(item.embedding, dict)
    assert item.embedding["model"] == "qwen3-embedding:0.6b"
    assert len(item.embedding["values"]) == 1024
    srcs = knowledge.sources_for(database, [retained_id])[retained_id]
    assert srcs[0]["has_embedding"] is True
    assert srcs[0]["embedding_status"] == "generated"

    # Now verify timeout fallback sets embedding_status="queued" cleanly without failing
    quote2 = "WHO drinking water monitoring tracks microbial safety indicators alongside turbidity and residual chlorine across distribution zones."
    src2 = src.model_copy(
        update={
            "url": "https://www.who.int/publications/drinking-water-2",
            "content_hash": "who-hash-v7-2",
            "excerpt": f"Technical overview. {quote2} Operational field verification applies continuously.",
        }
    )

    def fake_research_2(_search, _queries, _policy, _deadline, _check, diagnostics, **_kw):
        diagnostics.queries_attempted += 1
        diagnostics.search_succeeded += 1
        diagnostics.documents_attempted += 1
        return [src2]

    def fake_verifier_2(payload):
        ev_id = payload["evidence"][0]["id"]
        return SemanticVerification(
            claims=[
                SemanticClaim(
                    requirement_id=req.id,
                    criterion_id=c2.id,
                    evidence_id=ev_id,
                    verdict="SUPPORTS",
                    quote=quote2,
                    reason="Supports indicator monitoring.",
                )
            ]
        )

    def timeout_embed(_text, _timeout=None):
        raise TimeoutError("ollama timeout")

    rec2, _ = akaa.prepare(
        database,
        user,
        analyse(req.description, 4),
        "deterministic",
        LearningOptions(knowledge_mode="akaa", external_research=True, retain=True, use_memory=False),
        akaa.learning_policy(database),
        monotonic() + 60,
        lambda: None,
        lambda *_: None,
        embed=timeout_embed,
        call_io=lambda fn, timeout=None: fn(),
        search_config=object,
        research=fake_research_2,
        verifier=fake_verifier_2,
    )
    assert rec2.evidence.akaa["embedding_summary"].get("queued", 0) >= 1


def test_v7_drain_pending_index_jobs_updates_vectors_and_deletes_queue_rows():
    # On SQLite, drain_pending_index_jobs is a clean no-op
    sqlite_db = MagicMock()
    sqlite_db.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    assert knowledge.drain_pending_index_jobs(sqlite_db) == {"drained": 0, "failed": 0, "skipped": 0}

    # Simulate PostgreSQL pending queue with 1 pending knowledge item
    pg_db = MagicMock()
    pg_db.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    pg_db.scalar.return_value = True
    pending_row = {"knowledge_id": "k-1", "attempts": 0, "statement": "WHO guideline statement."}
    pg_db.execute.return_value.mappings.return_value = [pending_row]
    mock_item = SimpleNamespace(id="k-1", status="active", embedding=None)
    mock_src = SimpleNamespace(evidence={"has_embedding": False, "embedding_status": "queued"})
    pg_db.get.return_value = mock_item
    pg_db.scalars.return_value = [mock_src]

    def fake_embed(text_val, _timeout):
        return Vector(model="qwen3-embedding:0.6b", digest="dig-1", values=[0.02] * 1024)

    stats = knowledge.drain_pending_index_jobs(
        pg_db,
        generation=("qwen3-embedding:0.6b", "dig-1"),
        embed=fake_embed,
        limit=10,
    )
    assert stats == {"drained": 1, "failed": 0, "skipped": 0}
    assert mock_item.embedding["model"] == "qwen3-embedding:0.6b"
    assert len(mock_item.embedding["values"]) == 1024
    assert mock_src.evidence["has_embedding"] is True
    assert mock_src.evidence["embedding_status"] == "generated"
    assert pg_db.commit.called

    # Also verify default OllamaEmbeddings auto-discovery path (no explicit embed/generation passed)
    from backend.learning import embeddings as emb_mod
    fake_connector = SimpleNamespace(
        origin="http://127.0.0.1:11434",
        model="qwen3-embedding:0.6b",
        identity=lambda timeout=3.0: ("qwen3-embedding:0.6b", "dig-1"),
        embed=fake_embed,
    )
    orig_cls = emb_mod.OllamaEmbeddings
    emb_mod.OllamaEmbeddings = lambda: fake_connector  # type: ignore[assignment]
    try:
        stats_auto = knowledge.drain_pending_index_jobs(pg_db, limit=10)
    finally:
        emb_mod.OllamaEmbeddings = orig_cls  # type: ignore[assignment]
    assert stats_auto == {"drained": 1, "failed": 0, "skipped": 0}
