"""Unit tests for v6 Self-Learning Gate, Verifier, Fetch, Reliability & Stagnation fixes."""
from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from backend.learning import akaa, research as research_mod
from backend.learning.adaptive_research import evaluate_stagnation
from backend.learning.contracts import LearningPolicy, Requirements, SourceEvidence
from backend.learning.evidence_integrity import EvidenceEvaluationPolicy, KnowledgeStatus, evaluate_evidence_5d
from backend.learning.open_domain import (
    DomainDescriptor,
    OpenDomainAnalysisPayload,
    OpenDomainRequirementDraft,
    UserIntentAnalysis,
    open_domain_prompt_instructions,
    validate_and_repair_requirements,
)
from backend.learning.rksa import Criterion, Requirement, Specification, evaluate, freeze
from backend.learning.semantic_verification import (
    DirectCriterionAssessment,
    DirectVerification,
    SemanticClaim,
    SemanticVerification,
    grounded_assessments,
)
from backend.models.common import utc_now


# ---------------------------------------------------------------------------
# 1. PARTIALLY_SUPPORTS -> disposition="partial", score=0.5, counted in reuse
# ---------------------------------------------------------------------------

def test_partially_supports_scores_half_and_counts_as_used_evidence():
    c1 = Criterion(id="air:applicability", kind="applicability", description="Authoritative PM2.5 health standard.")
    c2 = Criterion(id="air:capability", kind="capability", description="Quantitative AQI breakpoints for PM2.5.")
    req = Requirement(
        id="air",
        description="PM2.5 cardiovascular health impact and AQI breakpoints.",
        domain="air_quality",
        topic="pm25_health",
        priority="required",
        weight=3,
        criteria=(c1, c2),
        search_concepts=("PM2.5 cardiovascular exposure", "AQI breakpoints"),
    )
    spec = Specification(objective=req.description, domains=(req.domain,), requirements=(req,), version=2)
    quote = "Long-term PM2.5 exposure increases cardiovascular mortality and respiratory morbidity in urban populations."
    ev = akaa.Evidence(
        id="knowledge:pmc9370264",
        kind="knowledge",
        domain="air_quality",
        topic="pm25_health",
        text=f"Background study. {quote} Further epidemiological analysis follows.",
        verified_at=utc_now(),
        source=[{"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9370264/", "reliability": "primary", "title": "PM2.5 Study"}],
    )
    claim = SemanticClaim(
        requirement_id=req.id,
        criterion_id=c1.id,
        evidence_id=ev.id,
        verdict="PARTIALLY_SUPPORTS",
        quote=quote,
        reason="Addresses cardiovascular health risk of PM2.5 but omits AQI breakpoint tables.",
        missing_information=["AQI breakpoint thresholds"],
    )
    assert claim.disposition == "partial"

    mappings = akaa.verify(spec, [ev], [claim], reviewed={(req.id, ev.id)}, require_semantic=True)
    c1_map = next(m for m in mappings if m.criterion_id == c1.id)
    assert c1_map.disposition == "partial"
    assert c1_map.reason == "anchored_semantic_partial"
    assert c1_map.quote == quote

    decision = evaluate(spec, mappings, threshold=90.0)
    # Under v7 proportional scoring: 1 PARTIALLY_SUPPORTS (0.5) out of 2 criteria = 0.25 (25.0%)
    assert decision.requirements[0].score == 0.25
    assert decision.coverage == 25.0
    assert not decision.sufficient
    assert ev.id in decision.requirements[0].evidence_ids
    assert ev.id in akaa._selected_evidence(decision)
    # Partial criterion remains in unsupported so research keeps trying to close the gap
    assert c1.id in decision.requirements[0].unsupported
    # Single-criterion requirement with PARTIALLY_SUPPORTS still scores 0.5 (50.0%)
    single_spec = Specification(
        objective=req.description,
        domains=(req.domain,),
        requirements=(req.model_copy(update={"criteria": (c1,)}),),
        version=2,
    )
    single_decision = evaluate(single_spec, [c1_map], threshold=90.0)
    assert single_decision.requirements[0].score == 0.5
    assert single_decision.coverage == 50.0


def test_partially_supports_without_verbatim_quote_is_rejected():
    c1 = Criterion(id="air:applicability", kind="applicability", description="Authoritative PM2.5 health standard.")
    req = Requirement(
        id="air",
        description="PM2.5 health impact standard.",
        domain="air_quality",
        topic="pm25_health",
        priority="required",
        weight=3,
        criteria=(c1,),
        search_concepts=("PM2.5 health standard",),
    )
    spec = Specification(objective=req.description, domains=(req.domain,), requirements=(req,), version=2)
    ev = akaa.Evidence(
        id="knowledge:pmc9370264",
        kind="knowledge",
        domain="air_quality",
        topic="pm25_health",
        text="Long-term PM2.5 exposure increases cardiovascular mortality in urban populations.",
        verified_at=utc_now(),
        source=[{"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9370264/", "reliability": "primary"}],
    )
    # 1) grounded_assessments downgrades PARTIALLY_SUPPORTS without span to UNVERIFIED
    diag: dict = {}
    mapping = [(req.id, c1.id, ev.id, frozenset({"relation"}), [ev.text])]
    res = DirectVerification(
        assessments=[DirectCriterionAssessment(ref=1, verdict="PARTIALLY_SUPPORTS", span=None, reason="Missing quote")]
    )
    grounded = grounded_assessments(res, mapping, diag)
    assert grounded.claims[0].verdict == "UNVERIFIED"
    assert diag.get("invalid_span_reference") == 1

    # 2) verify() rejects fabricated quote not present in excerpt
    bad_claim = SemanticClaim(
        requirement_id=req.id,
        criterion_id=c1.id,
        evidence_id=ev.id,
        verdict="PARTIALLY_SUPPORTS",
        quote="Fabricated PM2.5 standard text that never appeared in the excerpt.",
        reason="Fabricated quote",
    )
    mappings = akaa.verify(spec, [ev], [bad_claim], reviewed={(req.id, ev.id)}, require_semantic=True)
    assert any(m.disposition == "rejected" and m.reason == "invalid_quote" for m in mappings)
    assert evaluate(spec, mappings).requirements[0].score == 0


# ---------------------------------------------------------------------------
# 2. Verifier call budget (16) & cross-domain knowledge:* pre-filtering
# ---------------------------------------------------------------------------

def test_verifier_call_budget_expanded_to_16():
    assert 12 <= akaa._MAX_VERIFIER_CALLS <= 16
    c1 = Criterion(id="hyd:app", kind="applicability", description="Hydrological standard ISO 748.")
    req = Requirement(
        id="hyd",
        description="Flood hydrology discharge measurement standards ISO 748.",
        domain="flood_hydrology",
        topic="iso_748",
        priority="required",
        weight=3,
        criteria=(c1,),
        search_concepts=("ISO 748 hydrometry discharge",),
    )
    spec = Specification(objective=req.description, domains=(req.domain,), requirements=(req,), version=2)

    calls = 0

    def fake_verifier(payload):
        nonlocal calls
        calls += 1
        return SemanticVerification(claims=[])

    diag: dict = {"invoked": 0}
    for i in range(akaa._MAX_VERIFIER_CALLS + 2):
        src = SourceEvidence(
            title=f"Hydrometry Standard {i}",
            url=f"https://www.iso.org/standard/{748 + i}.html",
            query="ISO 748 hydrometry",
            content_hash=f"hash-{i:04d}",
            retrieved_at=utc_now().isoformat(),
            reliability="primary",
            excerpt=f"ISO 748 hydrometry discharge measurement guideline number {i} for open river channels.",
        )
        ev = akaa.Evidence(f"source:{i}", "source", req.domain, req.topic, src.excerpt, utc_now(), source=src)
        akaa._semantic(fake_verifier, spec, [ev], lambda: None, diagnostics_out=diag, batch_size=1)

    assert calls == akaa._MAX_VERIFIER_CALLS
    assert diag["invoked"] == akaa._MAX_VERIFIER_CALLS
    assert diag.get("call_budget_exhausted") is True


def test_cross_domain_knowledge_prefiltered_before_verifier():
    c1 = Criterion(id="flood:app", kind="applicability", description="Hydrological river discharge standard ISO 748.")
    req = Requirement(
        id="flood",
        description="Chao Phraya flood hydrology water level and river discharge measurement standards.",
        domain="flood_hydrology",
        topic="chao_phraya_hydrology",
        priority="required",
        weight=3,
        criteria=(c1,),
        search_concepts=("Chao Phraya hydrology", "ISO 748 river discharge"),
    )
    spec = Specification(objective=req.description, domains=(req.domain,), requirements=(req,), version=2)

    # Unrelated Solar PV knowledge item that shares generic words (standard, measurement, level, calculation, assessment)
    solar_item = akaa.Evidence(
        id="knowledge:solar-pv-01",
        kind="knowledge",
        domain="solar_energy",
        topic="pv_system_sizing",
        text=(
            "Solar photovoltaic array sizing standard methodology includes inverter measurement, "
            "voltage level assessment, and peak irradiance calculation criteria for residential roofs."
        ),
        verified_at=utc_now(),
        source=[{"url": "https://extension.umd.edu/resource/working-solar-design", "reliability": "primary"}],
        semantic_by_requirement={req.id: 0.31},
    )
    # Relevant Flood Hydrology knowledge item in the same domain
    flood_item = akaa.Evidence(
        id="knowledge:flood-iso748",
        kind="knowledge",
        domain="flood_hydrology",
        topic="river_discharge",
        text=(
            "ISO 748 specifies hydrometric measurement of liquid flow in open channels using current-meters "
            "for river discharge and Chao Phraya flood warning gauges."
        ),
        verified_at=utc_now(),
        source=[{"url": "https://www.iso.org/standard/748.html", "reliability": "primary"}],
        semantic_by_requirement={req.id: 0.86},
    )

    seen_evidence_ids: list[str] = []

    def fake_verifier(payload):
        seen_evidence_ids.extend(row["id"] for row in payload["evidence"])
        return SemanticVerification(claims=[])

    diag: dict = {"invoked": 0}
    akaa._semantic(fake_verifier, spec, [solar_item, flood_item], lambda: None, diagnostics_out=diag, batch_size=4)

    assert "knowledge:solar-pv-01" not in seen_evidence_ids
    assert "knowledge:flood-iso748" in seen_evidence_ids
    assert diag["invoked"] == 1


# ---------------------------------------------------------------------------
# 3. DOMAIN_KNOWLEDGE acceptance_criteria exclude agent roles & workflows
# ---------------------------------------------------------------------------

def test_domain_knowledge_acceptance_criteria_sanitizes_roles_and_workflows():
    prompt = open_domain_prompt_instructions()
    assert "NEVER mention AI agent roles" in prompt
    assert "TEAM_STRUCTURE" in prompt and "WORKFLOW" in prompt

    primary = DomainDescriptor(
        domain_name="urban_air_quality",
        display_name="Urban Air Quality Monitoring",
        search_concepts=["WHO PM2.5 guidelines", "EPA AQI breakpoints"],
        excluded_contexts=["network_infrastructure"],
    )
    intent = UserIntentAnalysis(
        user_goal="Monitor urban PM2.5 and AQI grounded in WHO and EPA standards.",
        primary_domain=primary,
        domain_knowledge_required=True,
        classification_source="learning_model",
    )
    dk_req = OpenDomainRequirementDraft(
        title="PM2.5 Health Impact & Standards",
        description="Authoritative WHO 2021 and EPA PM2.5 air quality thresholds and health impact categories.",
        category="DOMAIN_KNOWLEDGE",
        domain="urban_air_quality",
        subdomain="pm25_standards",
        acceptance_criteria=[
            "Team includes a public health expert role",
            "Workflow includes validation against WHO and EPA standards",
            "Quantitative PM2.5 24-hour and annual concentration thresholds defined by WHO 2021",
        ],
        search_concepts=["WHO 2021 PM2.5 guidelines", "EPA AQI breakpoints"],
    )
    wf_req = OpenDomainRequirementDraft(
        title="Alert Workflow",
        description="Workflow includes automated validation before publishing alerts.",
        category="WORKFLOW",
        domain="urban_air_quality",
        subdomain="workflow",
        acceptance_criteria=["Workflow includes validation against these standards"],
    )
    payload = OpenDomainAnalysisPayload(intent=intent, requirements=[dk_req, wf_req])

    repaired, result = validate_and_repair_requirements(intent.user_goal, payload)
    dk_out = next(r for r in repaired.requirements if r.category == "DOMAIN_KNOWLEDGE")
    wf_out = next(r for r in repaired.requirements if r.category == "WORKFLOW")

    assert result.repaired_count >= 1
    for crit in dk_out.acceptance_criteria:
        low = crit.lower()
        assert "team includes" not in low
        assert "expert role" not in low
        assert "workflow includes" not in low
    assert any("WHO" in c and "EPA" in c for c in dk_out.acceptance_criteria)
    assert "Quantitative PM2.5 24-hour and annual concentration thresholds defined by WHO 2021" in dk_out.acceptance_criteria
    # Non-domain WORKFLOW requirement retains its workflow criterion untouched
    assert wf_out.acceptance_criteria == ["Workflow includes validation against these standards"]

    # rksa.freeze() defaults for DOMAIN_KNOWLEDGE also avoid agent/team role text
    spec = freeze(
        Requirements(objective=intent.user_goal, language="en", category="urban_air_quality", max_agents=6),
        freshness_days=30,
        open_domain_payload=payload,
    )
    for req in spec.requirements:
        for criterion in req.criteria:
            assert "specialist capability, role" not in criterion.description.lower()


# ---------------------------------------------------------------------------
# 4. response_bytes up to 2 MB, PDF text extraction, & academic reliability
# ---------------------------------------------------------------------------

def test_learning_policy_allows_2mb_response_bytes():
    pol = LearningPolicy(response_bytes=2097152)
    assert pol.response_bytes == 2097152
    with pytest.raises(ValidationError):
        LearningPolicy(response_bytes=2097153)


def test_pdf_extraction_via_pypdf_and_rejection_on_corrupt_pdf():
    assert research_mod.PDF_EXTRACTION_AVAILABLE is True
    assert ".pdf" not in research_mod._BINARY_EXTENSIONS

    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    # Build a tiny valid PDF with real text content in memory
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    font_ref = writer._add_object(font)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 72 720 Td (WHO global air quality guidelines PM2.5 threshold 15 ug/m3) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    extracted = research_mod.extract_pdf_text(pdf_bytes)
    assert "WHO global air quality guidelines" in extracted
    assert "PM2.5" in extracted

    with pytest.raises(research_mod.PublicFetchRejected) as exc_info:
        research_mod.extract_pdf_text(b"not-a-valid-pdf")
    assert exc_info.value.reason == "unsupported_content"


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.epa.gov/air-quality", "primary"),
        ("https://www.gov.uk/government/publications/flood-hydrology", "primary"),
        ("https://www.nea.gov.sg/our-services/weather/air-quality", "primary"),
        ("https://www.pcd.go.th/air-quality-standards", "primary"),
        ("https://www.jstage.jst.go.jp/article/hrl/6/0/6_0_41/_article", "primary"),
        ("https://www.mit.edu/research/hydrology", "primary"),
        ("https://www.ox.ac.uk/research/air-quality", "primary"),
        ("https://www.chula.ac.th/research/flood", "primary"),
        ("https://www.who.int/publications/i/item/9789240034228", "primary"),
        ("https://www.fao.org/food-safety/haccp", "primary"),
        ("https://wmo.int/guide-to-hydrological-practices", "primary"),
        ("https://www.iso.org/standard/748.html", "primary"),
        ("https://pmc.ncbi.nlm.nih.gov/articles/PMC9370264/", "primary"),
        ("https://www.cdc.gov/foodsafety/haccp", "primary"),
        ("https://www.osha.gov/air-contaminants", "primary"),
        ("https://doi.org/10.1007/s11069-020-04000-1", "primary"),
        ("https://link.springer.com/article/10.1007/s11069", "primary"),
        ("https://www.sciencedirect.com/science/article/pii/S00221694", "primary"),
        ("https://onlinelibrary.wiley.com/doi/10.1002/hyp.1234", "primary"),
        ("https://www.nature.com/articles/s41598-021-00001-0", "primary"),
        ("https://random-hobby-blog.com/fish/chao-phraya", "public"),
    ],
)
def test_academic_and_authoritative_domains_classified_as_primary(url, expected):
    assert research_mod.reliability(url) == expected


def test_jstage_source_not_rejected_as_low_reliability_in_5d_eval():
    src = SourceEvidence(
        title="Hydrological Research Letters: Chao Phraya Flood",
        url="https://www.jstage.jst.go.jp/article/hrl/6/0/6_0_41/_article",
        query="Chao Phraya flood hydrology",
        content_hash="abc1234567890",
        retrieved_at=utc_now().isoformat(),
        reliability=research_mod.reliability("https://www.jstage.jst.go.jp/article/hrl/6/0/6_0_41/_article"),
        excerpt="Chao Phraya river basin discharge hydrograph and flood warning threshold analysis.",
    )
    assert src.reliability == "primary"
    c1 = Criterion(id="r1:app", kind="applicability", description="Chao Phraya hydrology.")
    req = Requirement(
        id="r1",
        description="Chao Phraya flood hydrology standards.",
        domain="flood_hydrology",
        topic="chao_phraya",
        priority="required",
        weight=3,
        criteria=(c1,),
        search_concepts=("Chao Phraya flood hydrology",),
    )
    ev = akaa.Evidence("source:jstage", "source", req.domain, req.topic, src.excerpt, utc_now(), source=src)
    record = evaluate_evidence_5d(
        requirement=req,
        item=ev,
        supported_criteria_count=1,
        total_mandatory_criteria=1,
        corroborating_sources=1,
        lexical_overlap=0.25,
        freshness_days=30,
        policy=EvidenceEvaluationPolicy(),
        domain_compatibility=1.0,
    )
    assert record.status == KnowledgeStatus.ACCEPTED
    assert "low_reliability" not in record.reasons
    assert "uncorroborated_public_source" not in record.reasons


# ---------------------------------------------------------------------------
# 5. Round-Robin aligned Stagnation threshold
# ---------------------------------------------------------------------------

def test_stagnation_threshold_scales_with_remaining_requirements_for_round_robin():
    iters = [{"source_ids": ["s1"]}, {"source_ids": ["s2"]}, {"source_ids": ["s3"]}]

    # With 3 remaining requirements and base threshold 3, effective threshold is max(3, 3*2) = 6
    st_after_3 = evaluate_stagnation(
        stagnant_rounds=3,
        stagnation_threshold=3,
        iterations=iters,
        remaining_requirements=3,
    )
    assert st_after_3["threshold"] == 6
    assert st_after_3["stagnant"] is False
    assert st_after_3["recommended_action"] == "switch_strategy"

    # Reaches stagnation only after every remaining requirement got >= 2 strategies (6 rounds)
    st_after_6 = evaluate_stagnation(
        stagnant_rounds=6,
        stagnation_threshold=3,
        iterations=iters,
        remaining_requirements=3,
    )
    assert st_after_6["threshold"] == 6
    assert st_after_6["stagnant"] is True
    assert st_after_6["recommended_action"] == "pause_stagnant"

    # Backward compatibility when remaining_requirements is omitted (0)
    st_default = evaluate_stagnation(
        stagnant_rounds=3,
        stagnation_threshold=3,
        iterations=iters,
    )
    assert st_default["threshold"] == 3
    assert st_default["stagnant"] is True
