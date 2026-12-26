"""Unit tests for v8 Self-Learning fixes grounded in paper_rq2_cold_vs_warm_v7.json:
1. excluded_context_match precision (never reject EPA Effluent Guidelines or ASHRAE 62.1 on incidental sibling prose)
2. Scoped direct contradiction + Primary Support Shield (IAQ WHO chemical overview never zeroes out EPA/CDC/calcengineer or blocks retention)
3. Numeric/formula/count-word sanitizer gaps (dBA, 8-hour TWA, log10/sum formula, five core elements) & international standard primary reliability (ashrae.org, oecd.org, etc.)
"""
from __future__ import annotations

from time import monotonic

import pytest

from backend.learning import akaa, research as research_mod
from backend.learning.contracts import LearningOptions, SourceEvidence
from backend.learning.open_domain import (
    DomainDescriptor,
    OpenDomainAnalysisPayload,
    OpenDomainRequirementDraft,
    UserIntentAnalysis,
    _has_ungrounded_guessed_numbers,
    open_domain_prompt_instructions,
    validate_and_repair_requirements,
)
from backend.learning.requirements import analyse
from backend.learning.rksa import Criterion, Requirement, Specification, evaluate
from backend.learning.semantic_verification import SemanticClaim, SemanticVerification
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem
from backend.models.runtime_policy import RuntimePolicy
from tests.test_team_architect import architecture, seed  # noqa: F401


# ---------------------------------------------------------------------------
# 1. excluded_context_match precision + prompt guidance
# ---------------------------------------------------------------------------

def test_v8_excluded_context_preserves_epa_effluent_and_ashrae_standards_but_blocks_true_off_domain():
    prompt = open_domain_prompt_instructions()
    assert "NEVER place closely related sibling topics" in prompt
    assert "sewage_treatment" in prompt

    # Case A: US EPA Industrial Effluent Guidelines mentioning drinking water / municipal sewage treatment plants in body
    req_ww = Requirement(
        id="ww",
        title="Regulatory Standards for Industrial Wastewater Discharge",
        description="Official industrial wastewater effluent discharge standards covering pH, BOD, COD, and TSS.",
        domain="industrial_wastewater_effluent",
        topic="effluent_guidelines",
        priority="critical",
        weight=5,
        criteria=(
            Criterion(id="ww:app", kind="applicability", description="Authoritative EPA industrial effluent guidelines."),
        ),
        search_concepts=("EPA industrial effluent guidelines", "BOD COD TSS wastewater discharge"),
        excluded_contexts=("drinking_water_treatment", "sewage_treatment_plant_design"),
    )
    epa_effluent = akaa.Evidence(
        id="source:epa-eg",
        kind="source",
        domain=req_ww.domain,
        topic=req_ww.topic,
        text=(
            "Industrial Effluent Guidelines are national wastewater discharge standards developed by US EPA "
            "for industrial categories discharging to surface waters or municipal sewage treatment plants. "
            "These standards regulate BOD, COD, TSS, and pH separately from drinking water treatment rules."
        ),
        verified_at=utc_now(),
        source=SourceEvidence(
            title="Industrial Effluent Guidelines | US EPA",
            url="https://www.epa.gov/eg/industrial-effluent-guidelines",
            query="EPA industrial effluent guidelines",
            content_hash="epa-eg-1",
            retrieved_at=utc_now().isoformat(),
            reliability="primary",
            excerpt="Industrial Effluent Guidelines regulate wastewater discharge to surface waters or municipal sewage treatment plants.",
        ),
    )
    assert akaa._off_domain_reason(req_ww, epa_effluent) is None

    # Case B: ASHRAE 62.1 standard mentioning industrial process safety in body prose
    req_iaq = Requirement(
        id="iaq",
        title="IAQ Standards & Ventilation Metrics for Schools",
        description="ASHRAE 62.1 outdoor air ventilation rates and indoor CO2 guidelines for classrooms.",
        domain="indoor_air_quality",
        topic="school_ventilation",
        priority="critical",
        weight=5,
        criteria=(
            Criterion(id="iaq:app", kind="applicability", description="ASHRAE Standard 62.1 ventilation rates for classrooms."),
        ),
        search_concepts=("ASHRAE 62.1 classroom ventilation", "indoor air quality CO2 ACH"),
        excluded_contexts=("industrial_process_safety", "outdoor_air_pollution"),
    )
    ashrae_doc = akaa.Evidence(
        id="source:ashrae-621",
        kind="source",
        domain=req_iaq.domain,
        topic=req_iaq.topic,
        text=(
            "ASHRAE Standard 62.1 specifies minimum ventilation rates and indoor air quality procedures "
            "for commercial and educational classrooms. Note that industrial process safety exhaust hoods "
            "and outdoor air pollution dispersion are governed by separate statutes."
        ),
        verified_at=utc_now(),
        source=SourceEvidence(
            title="Ventilation for Acceptable Indoor Air Quality - ASHRAE",
            url="https://www.ashrae.org/file%20library/technical%20resources/standards%20and%20guidelines/62_1_2022.pdf",
            query="ASHRAE 62.1 ventilation",
            content_hash="ashrae-621-1",
            retrieved_at=utc_now().isoformat(),
            reliability="primary",
            excerpt="ASHRAE Standard 62.1 specifies minimum ventilation rates and indoor air quality procedures.",
        ),
    )
    assert akaa._off_domain_reason(req_iaq, ashrae_doc) is None

    # Case C: True off-domain document whose title/URL is literally the excluded context with zero target alignment
    off_domain = akaa.Evidence(
        id="source:off-sewage",
        kind="source",
        domain=req_ww.domain,
        topic=req_ww.topic,
        text="This municipal handbook covers residential sewer pipe hydraulics and pump station sizing.",
        verified_at=utc_now(),
        source=SourceEvidence(
            title="Municipal Sewage Treatment Plant Design Handbook",
            url="https://example.org/sewage-treatment-plant-design",
            query="effluent guidelines",
            content_hash="off-sewage-1",
            retrieved_at=utc_now().isoformat(),
            reliability="public",
            excerpt="This municipal handbook covers residential sewer pipe hydraulics and pump station sizing.",
        ),
    )
    assert akaa._off_domain_reason(req_ww, off_domain) == "excluded_context_match:sewage_treatment_plant_design"


# ---------------------------------------------------------------------------
# 2. Direct contradiction check + Primary Support Shield + Non-blocked retention
# ---------------------------------------------------------------------------

def test_v8_iaq_who_overview_contradicts_does_not_zero_score_or_block_primary_retention(database, architecture, monkeypatch):
    _, user, _ = architecture
    c_app = Criterion(
        id="iaq:app",
        kind="applicability",
        description="Cites specific sections of ASHRAE Standard 62.1 regarding outdoor air ventilation rates for classrooms.",
    )
    c_cap = Criterion(
        id="iaq:cap",
        kind="capability",
        description="References WHO or CDC guidelines for indoor ventilation and CO2 monitoring in occupied classrooms.",
    )
    c_ver = Criterion(
        id="iaq:ver",
        kind="verification",
        description="Defines ventilation rate measurement in ACH or cfm per person for enclosed educational spaces.",
    )
    req = Requirement(
        id="iaq",
        title="IAQ Standards & Ventilation Metrics for Schools",
        description="School indoor air quality ventilation rates grounded in ASHRAE 62.1, EPA, and CDC guidelines.",
        domain="indoor_air_quality",
        topic="school_ventilation",
        priority="critical",
        weight=5,
        criteria=(c_app, c_cap, c_ver),
        search_concepts=("ASHRAE 62.1 classroom ventilation", "EPA indoor air quality schools", "CDC ventilation ACH"),
    )
    spec = Specification(
        objective="Design an AI team to monitor classroom indoor air quality and ventilation based on ASHRAE 62.1, EPA, and CDC.",
        domains=(req.domain,),
        requirements=(req,),
        version=2,
    )

    epa_quote = "US EPA IAQ guide specifies outdoor air ventilation rates in cfm per person for school classrooms per ASHRAE Standard 62.1."
    cdc_quote = "CDC Ventilation in Buildings guidance defines air changes per hour (ACH) and CO2 monitoring for occupied classrooms."
    who_overview = "Download (2.7 MB) Overview This book presents WHO guidelines for the protection of public health from selected indoor chemicals."

    src_epa = SourceEvidence(
        title="Reference Guide for Indoor Air Quality in Schools | US EPA",
        url="https://www.epa.gov/iaq-schools/reference-guide-indoor-air-quality-schools",
        query="EPA indoor air quality schools",
        content_hash="epa-iaq-1",
        retrieved_at=utc_now().isoformat(),
        reliability="primary",
        excerpt=f"School IAQ reference. {epa_quote} Regular classroom inspections maintain healthy airflow.",
        license="PRIMARY-DOC-SUMMARY",
    )
    src_cdc = SourceEvidence(
        title="Ventilation in Buildings - CDC",
        url="https://archive.cdc.gov/www_cdc_gov/coronavirus/2019-ncov/community/ventilation.html",
        query="CDC ventilation ACH",
        content_hash="cdc-iaq-1",
        retrieved_at=utc_now().isoformat(),
        reliability="primary",
        excerpt=f"Building airflow guidance. {cdc_quote} Mechanical HVAC filtration supports clean indoor air.",
        license="PRIMARY-DOC-SUMMARY",
    )
    src_who = SourceEvidence(
        title="WHO guidelines for indoor air quality: selected pollutants",
        url="https://www.who.int/publications/i/item/9789289002134",
        query="WHO indoor air quality",
        content_hash="who-iaq-1",
        retrieved_at=utc_now().isoformat(),
        reliability="primary",
        excerpt=f"{who_overview} For each substance, the chapter covers benzene, formaldehyde, and radon exposure pathways.",
        license="PRIMARY-DOC-SUMMARY",
    )

    ev_epa = akaa.Evidence("source:epa", "source", req.domain, req.topic, src_epa.excerpt, utc_now(), source=src_epa)
    ev_cdc = akaa.Evidence("source:cdc", "source", req.domain, req.topic, src_cdc.excerpt, utc_now(), source=src_cdc)
    ev_who = akaa.Evidence("source:who", "source", req.domain, req.topic, src_who.excerpt, utc_now(), source=src_who)

    claims = [
        SemanticClaim(requirement_id=req.id, criterion_id=c_app.id, evidence_id=ev_epa.id, verdict="SUPPORTS", quote=epa_quote, reason="Directly cites ASHRAE 62.1 classroom ventilation rates."),
        SemanticClaim(requirement_id=req.id, criterion_id=c_cap.id, evidence_id=ev_cdc.id, verdict="SUPPORTS", quote=cdc_quote, reason="CDC guidance covers classroom ventilation and CO2 monitoring."),
        SemanticClaim(requirement_id=req.id, criterion_id=c_ver.id, evidence_id=ev_epa.id, verdict="SUPPORTS", quote=epa_quote, reason="Defines ventilation rate in cfm per person."),
        # Bogus WHO overview CONTRADICTS (different topic / chemical pollutants book overview)
        SemanticClaim(requirement_id=req.id, criterion_id=c_app.id, evidence_id=ev_who.id, verdict="CONTRADICTS", quote=who_overview, reason="WHO book covers chemical pollutants and does not mention ASHRAE 62.1."),
        # Even a direct-sounding single CONTRADICTS on c_ver when EPA primary already SUPPORTS c_ver
        SemanticClaim(requirement_id=req.id, criterion_id=c_ver.id, evidence_id=ev_who.id, verdict="CONTRADICTS", quote=who_overview, reason="Different scope for indoor air chemicals."),
    ]
    mapped = akaa.verify(
        spec,
        [ev_epa, ev_cdc, ev_who],
        claims,
        reviewed={(req.id, ev_epa.id), (req.id, ev_cdc.id), (req.id, ev_who.id)},
        require_semantic=True,
    )
    assert not any(m.disposition == "contradiction" for m in mapped)
    assert any(m.reason == "non_direct_topic_conflict" for m in mapped)

    dec = evaluate(spec, mapped, threshold=90.0)
    assert dec.contradiction_gate is True
    assert "material_contradiction" not in dec.reasons
    assert dec.coverage == 100.0
    assert dec.sufficient is True
    assert set(dec.requirements[0].evidence_ids) == {ev_epa.id, ev_cdc.id}

    # Verify full akaa.prepare() retains the passing EPA & CDC items even when WHO returned CONTRADICTS!
    monkeypatch.setattr(akaa, "freeze", lambda *_args, **_kwargs: spec)
    database.add(
        RuntimePolicy(
            scope="studio:experience-memory",
            values={
                "research_enabled": True,
                "knowledge_retention": True,
                "research_iterations": 3,
                "search_queries": 3,
                "fetched_documents": 6,
            },
        )
    )
    database.commit()

    research_batches = [[src_epa], [src_who], [src_cdc]]

    def fake_research(_search, _queries, _policy, _deadline, _check, diagnostics, **_kw):
        diagnostics.queries_attempted += 1
        diagnostics.search_succeeded += 1
        batch = research_batches.pop(0) if research_batches else []
        diagnostics.documents_attempted += len(batch)
        return batch

    def fake_verifier(payload):
        out = []
        for ev in payload["evidence"]:
            eid = ev["id"]
            ex = ev["excerpt"]
            if "ASHRAE Standard 62.1" in ex:
                out.append(SemanticClaim(requirement_id=req.id, criterion_id=c_app.id, evidence_id=eid, verdict="SUPPORTS", quote=epa_quote, reason="EPA cites ASHRAE 62.1."))
                out.append(SemanticClaim(requirement_id=req.id, criterion_id=c_ver.id, evidence_id=eid, verdict="SUPPORTS", quote=epa_quote, reason="Defines cfm per person."))
            elif "air changes per hour" in ex:
                out.append(SemanticClaim(requirement_id=req.id, criterion_id=c_cap.id, evidence_id=eid, verdict="SUPPORTS", quote=cdc_quote, reason="CDC defines ACH and CO2."))
            elif "selected indoor chemicals" in ex:
                out.append(SemanticClaim(requirement_id=req.id, criterion_id=c_app.id, evidence_id=eid, verdict="CONTRADICTS", quote=who_overview, reason="Book overview about selected pollutants, does not cover ASHRAE 62.1."))
        return SemanticVerification(claims=out)

    rec, _ = akaa.prepare(
        database,
        user,
        analyse(spec.objective, 4),
        "deterministic",
        LearningOptions(knowledge_mode="akaa", external_research=True, retain=True, use_memory=False),
        akaa.learning_policy(database).model_copy(
            update={"research_enabled": True, "knowledge_retention": True, "research_iterations": 3, "search_queries": 3, "fetched_documents": 6}
        ),
        monotonic() + 60,
        lambda: None,
        lambda *_: None,
        embed=lambda *_: None,
        call_io=lambda fn, timeout=None: fn(),
        search_config=object,
        research=fake_research,
        verifier=fake_verifier,
    )
    audit = rec.evidence.akaa
    assert audit["decision"]["sufficient"] is True
    assert audit["decision"]["coverage"] == 100.0
    assert len(audit["retained_ids"]) >= 2
    retained_statements = {database.get(KnowledgeItem, kid).statement for kid in audit["retained_ids"]}
    assert epa_quote in retained_statements
    assert cdc_quote in retained_statements


def test_v8_primary_support_shield_blocks_single_contradiction_unless_dual_primary_on_brief_constraint():
    c1 = Criterion(id="n:cap", kind="capability", description="Defines occupational noise exposure threshold for hearing conservation.")
    req = Requirement(
        id="n",
        description="Occupational noise exposure standards per OSHA and NIOSH.",
        domain="occupational_noise",
        topic="noise_exposure",
        priority="critical",
        weight=5,
        criteria=(c1,),
        search_concepts=("OSHA noise exposure", "NIOSH hearing conservation"),
    )
    spec_general = Specification(
        objective="Design an AI team for workplace noise monitoring grounded in OSHA and NIOSH guidelines.",
        domains=(req.domain,),
        requirements=(req,),
        version=2,
    )
    q_osha = "OSHA occupational noise exposure standards establish a hearing conservation threshold for workplace safety."
    q_blog = "Noise exposure threshold is unnecessary for hearing conservation in modern facilities."
    src_osha = SourceEvidence(title="OSHA Noise", url="https://www.osha.gov/noise", query="OSHA noise", content_hash="o1", retrieved_at=utc_now().isoformat(), reliability="primary", excerpt=q_osha)
    src_blog = SourceEvidence(title="Random Blog", url="https://random-blog.example/noise", query="OSHA noise", content_hash="b1", retrieved_at=utc_now().isoformat(), reliability="public", excerpt=q_blog)
    ev_osha = akaa.Evidence("source:osha", "source", req.domain, req.topic, q_osha, utc_now(), source=src_osha)
    ev_blog = akaa.Evidence("source:blog", "source", req.domain, req.topic, q_blog, utc_now(), source=src_blog)

    claims = [
        SemanticClaim(requirement_id=req.id, criterion_id=c1.id, evidence_id=ev_osha.id, verdict="SUPPORTS", quote=q_osha, reason="OSHA confirms threshold."),
        SemanticClaim(requirement_id=req.id, criterion_id=c1.id, evidence_id=ev_blog.id, verdict="CONTRADICTS", quote=q_blog, reason="Contradicts OSHA threshold requirement."),
    ]
    mapped = akaa.verify(spec_general, [ev_osha, ev_blog], claims, reviewed={(req.id, ev_osha.id), (req.id, ev_blog.id)}, require_semantic=True)
    assert any(m.evidence_id == ev_blog.id and m.disposition == "rejected" and m.reason == "conflict_note_primary_supported" for m in mapped)
    dec = evaluate(spec_general, mapped)
    assert dec.contradiction_gate is True
    assert dec.requirements[0].score == 1.0
    assert dec.requirements[0].evidence_ids == (ev_osha.id,)


# ---------------------------------------------------------------------------
# 3. Numeric/formula/count-word sanitizer gaps + international standards reliability
# ---------------------------------------------------------------------------

def test_v8_sanitizer_catches_dba_hyphen_hours_formulas_and_written_counts():
    brief = "Design an AI team to monitor workplace noise exposure and hearing conservation based on NIOSH and OSHA standards."
    leaked_criteria = [
        "Accurately defines the OSHA Action Level as an 8-hour TWA of 85 dBA.",
        "Permissible Exposure Limit set at 90 dBA over an 8-hour workday.",
        "Correctly applies the formula for calculating TWA: TWA = 166.1 * log10(1/T * sum(Ci/Ti)) where Ci is the level.",
        "Identifies the five core elements of an OSHA-compliant HCP: monitoring, audiometric testing, hearing protection, notification, and training.",
        "Specifies that audiometric testing is required at or above the Action Level (85 dBA TWA).",
    ]
    for crit in leaked_criteria:
        assert _has_ungrounded_guessed_numbers(crit, brief), f"Expected sanitizer to flag: {crit}"

    # Standard identifiers like ASHRAE 62.1 and ISO 14235 remain allowed
    assert not _has_ungrounded_guessed_numbers(
        "Cites specific sections of ASHRAE Standard 62.1 regarding outdoor air ventilation rates for classrooms.",
        "Design an AI team for classroom indoor air quality per ASHRAE 62.1.",
    )
    # Explicit user-brief numbers remain allowed
    assert not _has_ungrounded_guessed_numbers(
        "Monitors occupational noise exposure against the user-mandated 85 dBA limit.",
        "Design a workplace noise team enforcing an 85 dBA exposure limit.",
    )

    primary = DomainDescriptor(
        domain_name="occupational_noise",
        display_name="Occupational Noise & Hearing Conservation",
        search_concepts=["OSHA noise exposure", "NIOSH hearing conservation"],
    )
    intent = UserIntentAnalysis(
        user_goal=brief,
        primary_domain=primary,
        domain_knowledge_required=True,
        classification_source="learning_model",
    )
    draft = OpenDomainRequirementDraft(
        title="NIOSH & OSHA Noise Exposure Standards",
        description="Workplace noise exposure limits and hearing conservation requirements.",
        category="DOMAIN_KNOWLEDGE",
        domain="occupational_noise",
        subdomain="noise_standards",
        critical=True,
        importance="critical",
        acceptance_criteria=leaked_criteria,
        search_concepts=["OSHA noise exposure", "NIOSH hearing conservation"],
    )
    repaired, result = validate_and_repair_requirements(brief, OpenDomainAnalysisPayload(intent=intent, requirements=[draft]))
    assert result.repaired_count >= 1
    out_criteria = repaired.requirements[0].acceptance_criteria
    assert len(out_criteria) >= 2
    for crit in out_criteria:
        assert "85 dBA" not in crit
        assert "90 dBA" not in crit
        assert "log10" not in crit
        assert "five core elements" not in crit
        assert "8-hour" not in crit


@pytest.mark.parametrize(
    "url,expected_type",
    [
        ("https://www.ashrae.org/technical-resources/bookstore/standards-62-1-and-62-2", "industry_standard"),
        ("https://www.oecd.org/content/dam/oecd/en/publications/reports/2009/05/ensuring-environmental-compliance.pdf", "international_organization"),
        ("https://www.unep.org/resources/report/wastewater", "international_organization"),
        ("https://www.unesco.org/en/water-quality", "international_organization"),
        ("https://webstore.iec.ch/publication/1234", "industry_standard"),
        ("https://standards.ieee.org/standard/802-1Q/", "academic_research"),
        ("https://www.usp.org/standards", "industry_standard"),
        ("https://www.fao.org/fao-who-codexalimentarius/en/", "international_organization"),
        ("https://www.codexalimentarius.org/standards/", "international_organization"),
        ("https://www.fda.gov/food/guidance-regulation", "government_publication"),
        ("https://www.usda.gov/topics/farming", "government_publication"),
        ("https://www.cdc.gov/niosh/docs/98-126/", "government_publication"),
        ("https://www.osha.gov/noise", "government_publication"),
        ("https://www.epa.gov/eg/industrial-effluent-guidelines", "government_publication"),
        ("https://www.who.int/publications/i/item/9789240045064", "international_organization"),
    ],
)
def test_v8_international_standards_and_agencies_classified_as_primary(url: str, expected_type: str):
    assert research_mod.reliability(url) == "primary"
    assert research_mod.source_type(url) == expected_type
