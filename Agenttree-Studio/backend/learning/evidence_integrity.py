"""Pre-Phase 6.3.1 Self-Learning Evidence Integrity:
- Unique Experience Identity & Deduplication (preserving distinct sources)
- 6-State Knowledge Lifecycle (retrieved, pending_evaluation, accepted, rejected, insufficient_evidence, expired)
- 5-Dimensional Evidence Evaluation (relevance, reliability, coverage, recency, corroboration)
- 3-State Knowledge Sufficiency Gate (READY, READY_WITH_GAPS, BLOCKED)
- Structured KnowledgePackage for AI Team Architect
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum
from hashlib import sha256
import json
from typing import Any, Literal

from pydantic import Field

from backend.learning.contracts import Contract


class KnowledgeStatus(str, Enum):
    RETRIEVED = "retrieved"
    PENDING_EVALUATION = "pending_evaluation"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    EXPIRED = "expired"
    INELIGIBLE = "ineligible"
    UNMAPPED = "unmapped"
    EVALUATION_ERROR = "evaluation_error"


class SufficiencyGateStatus(str, Enum):
    READY = "READY"
    NOT_REQUIRED = "NOT_REQUIRED"
    READY_WITH_GAPS = "READY_WITH_GAPS"
    BLOCKED = "BLOCKED"


class SufficiencyDetailStatus(str, Enum):
    SUFFICIENT = "SUFFICIENT"
    NOT_REQUIRED = "NOT_REQUIRED"
    INSUFFICIENT = "INSUFFICIENT"
    BLOCKED = "BLOCKED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    OVERRIDDEN_WITH_GAPS = "OVERRIDDEN_WITH_GAPS"


class EvidenceEvaluationPolicy(Contract):
    """Configurable thresholds for 5-dimensional evidence acceptance."""
    min_relevance: float = Field(default=0.45, ge=0.0, le=1.0)
    min_reliability: float = Field(default=0.60, ge=0.0, le=1.0)
    min_coverage: float = Field(default=0.33, ge=0.0, le=1.0)
    min_recency: float = Field(default=0.25, ge=0.0, le=1.0)
    min_corroboration_for_public: int = Field(default=2, ge=1, le=10)
    sufficiency_threshold: float = Field(default=90.0, gt=0.0, le=100.0)


class DimensionScores(Contract):
    relevance: float = Field(ge=0.0, le=1.0)
    reliability: float = Field(ge=0.0, le=1.0)
    coverage: float = Field(ge=0.0, le=1.0)
    recency: float = Field(ge=0.0, le=1.0)
    corroboration: float = Field(ge=0.0, le=1.0)


class EvidenceEvaluationRecord(Contract):
    evidence_id: str
    unique_key: str
    kind: str
    source_id: str
    title: str = ""
    domain: str = "general"
    requirement_id: str
    status: KnowledgeStatus
    evaluation_label: Literal["ACCEPTED", "REJECTED", "PENDING"] = "PENDING"
    scores: DimensionScores
    source_quality: float = Field(default=0.0, ge=0.0, le=1.0)
    domain_compatibility: float = Field(default=0.0, ge=0.0, le=1.0)
    requirement_relevance: float = Field(default=0.0, ge=0.0, le=1.0)
    requirement_support: float = Field(default=0.0, ge=0.0, le=1.0)
    freshness: float = Field(default=1.0, ge=0.0, le=1.0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reasons: list[str] = Field(default_factory=list)
    source_url: str | None = None
    excerpt: str = ""
    content_fingerprint: str = ""


class KnowledgePackage(Contract):
    """Structured, provenance-preserving Knowledge Package sent to AI Team Architect."""
    original_brief: str
    intent_analysis: dict[str, Any] | None = None
    domain_descriptors: list[dict[str, Any]] = Field(default_factory=list)
    knowledge_requirements: list[dict[str, Any]] = Field(default_factory=list)
    non_domain_requirements: list[dict[str, Any]] = Field(default_factory=list)
    requirement_sufficiency: list[dict[str, Any]] = Field(default_factory=list)
    accepted_evidence: list[dict[str, Any]] = Field(default_factory=list)
    pending_candidates: list[dict[str, Any]] = Field(default_factory=list)
    source_references: list[dict[str, Any]] = Field(default_factory=list)
    evidence_evaluation: list[EvidenceEvaluationRecord] = Field(default_factory=list)
    missing_requirements: list[dict[str, Any]] = Field(default_factory=list)
    critical_missing_ids: list[str] = Field(default_factory=list)
    sufficiency_status: SufficiencyGateStatus
    sufficiency_detail_status: SufficiencyDetailStatus = SufficiencyDetailStatus.INSUFFICIENT
    gate_block_reason: str = ""
    coverage: float
    confidence: float = Field(ge=0.0, le=1.0)
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    retrieval_history: list[dict[str, Any]] = Field(default_factory=list)
    status_counts: dict[str, int] = Field(default_factory=dict)
    sufficiency_breakdown: dict[str, Any] = Field(default_factory=dict)


def content_fingerprint(text: str) -> str:
    normalized = " ".join((text or "").casefold().split())
    return sha256(normalized.encode("utf-8")).hexdigest()[:24]


def canonical_source_id(kind: str, raw_id: str) -> str:
    """Extract canonical source ID consistently across evidence items and evaluation records."""
    if kind == "experience" and raw_id.startswith("experience:"):
        parts = raw_id.split(":")
        return parts[1] if len(parts) >= 2 else raw_id
    if ":" in raw_id:
        return raw_id.split(":", 1)[1]
    return raw_id


def unique_evidence_identity(kind: str, source_id: str, text: str) -> str:
    """Stable unique key preserving distinct sources even if text is similar."""
    fp = content_fingerprint(text)
    return f"{kind}:{canonical_source_id(kind, source_id)}:{fp}"


def deduplicate_evidence_items(items: list[Any]) -> tuple[list[Any], int]:
    """Deduplicate evidence items by (kind, canonical_source_id) without merging distinct sources.

    For experiences, `experience:<case_id>:<domain>` normalizes source_id to `<case_id>`
    so the same ExperienceCase retrieved across multiple domains appears only once,
    while two different ExperienceCases (different case_id) are both preserved.
    """
    seen: dict[tuple[str, str], Any] = {}
    ordered: list[Any] = []
    removed = 0
    for item in items:
        raw_id = str(getattr(item, "id", ""))
        kind = str(getattr(item, "kind", "unknown"))
        if kind == "experience" and raw_id.startswith("experience:"):
            parts = raw_id.split(":")
            source_key = parts[1] if len(parts) >= 2 else raw_id
        elif kind == "knowledge" and raw_id.startswith("knowledge:"):
            source_key = raw_id.split(":", 1)[1]
        elif kind == "pattern" and raw_id.startswith("pattern:"):
            source_key = raw_id.split(":", 1)[1]
        elif kind == "source" and getattr(item, "source", None) is not None:
            src = item.source
            source_key = f"{getattr(src, 'url', raw_id)}:{getattr(src, 'content_hash', '')}"
        else:
            source_key = f"{raw_id}:{content_fingerprint(getattr(item, 'text', ''))}"

        key = (kind, source_key)
        if key in seen:
            removed += 1
            continue
        seen[key] = item
        ordered.append(item)
    return ordered, removed


def _parse_ts(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def evaluate_evidence_5d(
    *,
    requirement: Any,
    item: Any,
    supported_criteria_count: int | float,
    total_mandatory_criteria: int,
    corroborating_sources: int,
    lexical_overlap: float,
    freshness_days: int,
    policy: EvidenceEvaluationPolicy | None = None,
    has_contradiction: bool = False,
    title: str = "",
    domain_compatibility: float | None = None,
    off_domain_reason: str | None = None,
) -> EvidenceEvaluationRecord:
    """Evaluate one evidence item against one requirement across 5 explicit dimensions.

    Strictly separates:
      - Source Quality (publisher authority / reliability)
      - Domain Compatibility (true semantic/conceptual alignment, penalized on excluded contexts)
      - Requirement Relevance (actual concept overlap with requirement, never spoofed by copied tags)
      - Requirement Support (criteria substantiated by verified quotes)
    """
    pol = policy or EvidenceEvaluationPolicy()
    kind = str(getattr(item, "kind", "unknown"))
    raw_id = str(getattr(item, "id", ""))
    reason_tag = getattr(item, "reason", None)
    text = str(getattr(item, "text", ""))
    source_obj = getattr(item, "source", None)

    if kind == "experience" and raw_id.startswith("experience:"):
        source_id = raw_id.split(":")[1] if len(raw_id.split(":")) >= 2 else raw_id
    elif ":" in raw_id:
        source_id = raw_id.split(":", 1)[1]
    else:
        source_id = raw_id

    source_url = None
    if kind == "source" and source_obj is not None:
        source_url = getattr(source_obj, "url", None)
    elif kind == "knowledge" and isinstance(source_obj, list) and source_obj:
        first = source_obj[0]
        if isinstance(first, dict):
            source_url = first.get("url")

    # 1. Domain Compatibility & Requirement Relevance (separate from Source Quality!)
    raw_domain_match = 1.0 if getattr(item, "domain", None) == getattr(requirement, "domain", None) else 0.0
    raw_topic_match = 1.0 if getattr(item, "topic", None) == getattr(requirement, "topic", None) else 0.5 if raw_domain_match else 0.0
    norm_overlap = max(0.0, min(1.0, float(lexical_overlap)))

    # External web pages inherit (req.domain, req.topic) from the query router, so
    # do NOT award an automatic 0.75 relevance floor when concept overlap is near zero!
    if domain_compatibility is not None:
        dom_compat = max(0.0, min(1.0, float(domain_compatibility)))
    elif kind == "source":
        dom_compat = 1.0 if (raw_domain_match and norm_overlap >= 0.04) else (0.5 if raw_domain_match and norm_overlap > 0 else 0.0)
    else:
        dom_compat = raw_domain_match

    if off_domain_reason:
        dom_compat = 0.0

    # Requirement relevance combines concept overlap + genuine domain compatibility + criterion support
    support_ratio = round(min(1.0, float(supported_criteria_count) / max(1, total_mandatory_criteria)), 4)
    if kind == "source":
        req_relevance = round(
            min(1.0, dom_compat * (0.40 + 0.35 * min(1.0, norm_overlap * 4.0) + 0.25 * support_ratio)),
            4,
        )
    elif kind == "knowledge" and domain_compatibility is not None:
        req_relevance = round(dom_compat * (0.50 + 0.30 * min(1.0, norm_overlap * 4.0) + 0.20 * support_ratio), 4)
    else:
        req_relevance = round(
            min(1.0, dom_compat * (0.45 * raw_domain_match + 0.30 * raw_topic_match + 0.25 * norm_overlap)),
            4,
        )
    relevance = req_relevance

    # 2. Source Quality / Reliability (independent of relevance!)
    if reason_tag == "provisional_experience":
        reliability = 0.20
    elif kind == "pattern":
        reliability = 0.90
    elif kind == "experience":
        reliability = 0.85
    elif kind == "knowledge":
        reliability = 0.85 if source_obj else 0.20
    elif kind == "source" and source_obj is not None:
        rel_label = getattr(source_obj, "reliability", "public")
        reliability = 0.90 if rel_label in {"primary", "academic"} else 0.65 if corroborating_sources >= pol.min_corroboration_for_public else 0.40
    else:
        reliability = 0.30
    source_quality = reliability

    # 3. Requirement Support / Coverage
    coverage = support_ratio

    # 4. Recency
    now = datetime.now(timezone.utc)
    verified_at = _parse_ts(getattr(item, "verified_at", now))
    age_days = max(0.0, (now - verified_at).total_seconds() / 86400.0)
    ttl = max(1, int(getattr(requirement, "freshness_days", None) or freshness_days or 90))
    if reason_tag in {"stale", "archived", "stale_or_no_current_reference"} or age_days > ttl:
        recency = 0.0
    else:
        recency = round(max(0.0, 1.0 - (age_days / (ttl * 1.25))), 4)

    # 5. Corroboration
    if kind in {"pattern", "knowledge"} and corroborating_sources >= 1:
        corroboration = round(min(1.0, 0.5 + 0.25 * corroborating_sources), 4)
    elif kind == "source" and source_obj is not None and getattr(source_obj, "reliability", "") in {"primary", "academic"}:
        corroboration = round(min(1.0, 0.75 + 0.125 * max(0, corroborating_sources - 1)), 4)
    else:
        corroboration = round(min(1.0, corroborating_sources / max(1, pol.min_corroboration_for_public)), 4)

    scores = DimensionScores(
        relevance=relevance,
        reliability=reliability,
        coverage=coverage,
        recency=recency,
        corroboration=corroboration,
    )

    # Determine explicit KnowledgeStatus & reasons — High Source Quality NEVER overrides off-domain or low relevance!
    reasons: list[str] = []
    if off_domain_reason or dom_compat < 0.35:
        status = KnowledgeStatus.REJECTED
        reasons.append(off_domain_reason or "off_domain_source")
    elif reason_tag in {"stale", "archived", "stale_or_no_current_reference"} or recency == 0.0:
        status = KnowledgeStatus.EXPIRED
        reasons.append(reason_tag or "expired_ttl")
    elif reason_tag == "provisional_experience":
        status = KnowledgeStatus.PENDING_EVALUATION
        reasons.append("provisional_experience")
    elif has_contradiction:
        status = KnowledgeStatus.REJECTED
        reasons.append("material_contradiction")
    elif reason_tag in {"provenance_missing", "incompatible_offline", "incompatible_version", "incompatible_scale", "quarantined"}:
        status = KnowledgeStatus.REJECTED
        reasons.append(reason_tag)
    else:
        if relevance < pol.min_relevance:
            reasons.append("low_relevance")
        if reliability < pol.min_reliability:
            reasons.append("low_reliability")
        if recency < pol.min_recency:
            reasons.append("low_recency")
        if kind == "source" and source_obj is not None and getattr(source_obj, "reliability", "") not in {"primary", "academic"}:
            if corroborating_sources < pol.min_corroboration_for_public:
                reasons.append("uncorroborated_public_source")

        if not source_id.strip():
            reasons.append("missing_source_reference")
        if reasons:
            status = KnowledgeStatus.REJECTED
        elif coverage < pol.min_coverage:
            status = KnowledgeStatus.INSUFFICIENT_EVIDENCE
            reasons.append("insufficient_criterion_coverage")
        else:
            status = KnowledgeStatus.ACCEPTED
            reasons.append("verified_5d_acceptance")

    eval_label: Literal["ACCEPTED", "REJECTED", "PENDING"] = (
        "ACCEPTED" if status == KnowledgeStatus.ACCEPTED
        else "PENDING" if status == KnowledgeStatus.PENDING_EVALUATION
        else "REJECTED"
    )
    ev_confidence = round(
        0.35 * relevance + 0.30 * reliability + 0.20 * coverage + 0.10 * recency + 0.05 * corroboration,
        4,
    )
    return EvidenceEvaluationRecord(
        evidence_id=raw_id,
        unique_key=unique_evidence_identity(kind, source_id, text),
        kind=kind,
        source_id=source_id,
        title=title or source_id,
        domain=str(getattr(item, "domain", None) or getattr(requirement, "domain", "general")),
        requirement_id=str(getattr(requirement, "id", "")),
        status=status,
        evaluation_label=eval_label,
        scores=scores,
        source_quality=round(source_quality, 4),
        domain_compatibility=round(dom_compat, 4),
        requirement_relevance=round(req_relevance, 4),
        requirement_support=round(coverage, 4),
        freshness=recency,
        confidence=ev_confidence,
        reasons=reasons,
        source_url=source_url,
        excerpt=" ".join(text.split())[:260],
        content_fingerprint=content_fingerprint(text),
    )


def evaluate_unmapped_evidence_item(
    *,
    item: Any,
    reason: str = "off_topic_or_unrelated_domain",
    status: KnowledgeStatus = KnowledgeStatus.INELIGIBLE,
    title: str = "",
) -> EvidenceEvaluationRecord:
    """Classify a retrieved evidence item that did not map to any domain requirement.

    Guarantees ZERO silently unclassified evidence items (Section 4 accounting invariant).
    """
    kind = str(getattr(item, "kind", "unknown"))
    raw_id = str(getattr(item, "id", ""))
    text = str(getattr(item, "text", ""))
    source_obj = getattr(item, "source", None)
    source_id = canonical_source_id(kind, raw_id)
    source_url = None
    src_qual = 0.0
    if kind == "source" and source_obj is not None:
        source_url = getattr(source_obj, "url", None)
        title = title or getattr(source_obj, "title", "")
        src_qual = 0.90 if getattr(source_obj, "reliability", "public") in {"primary", "academic"} else 0.45
    elif kind == "knowledge" and isinstance(source_obj, list) and source_obj:
        first = source_obj[0]
        if isinstance(first, dict):
            source_url = first.get("url")
            title = title or first.get("title", "")
        src_qual = 0.85
    eval_label: Literal["ACCEPTED", "REJECTED", "PENDING"] = (
        "PENDING" if status == KnowledgeStatus.PENDING_EVALUATION else "REJECTED"
    )
    return EvidenceEvaluationRecord(
        evidence_id=raw_id,
        unique_key=unique_evidence_identity(kind, source_id, text),
        kind=kind,
        source_id=source_id,
        title=title or source_id,
        domain=str(getattr(item, "domain", None) or "general"),
        requirement_id="",
        status=status,
        evaluation_label=eval_label,
        scores=DimensionScores(relevance=0.0, reliability=src_qual, coverage=0.0, recency=1.0, corroboration=0.0),
        source_quality=src_qual,
        domain_compatibility=0.0,
        requirement_relevance=0.0,
        requirement_support=0.0,
        freshness=1.0,
        confidence=0.0,
        reasons=[reason],
        source_url=source_url,
        excerpt=" ".join(text.split())[:260],
        content_fingerprint=content_fingerprint(text),
    )


def determine_sufficiency_gate(decision: Any, spec: Any) -> tuple[SufficiencyGateStatus, list[str], list[str]]:
    """Map RKSA decision to explicit READY / NOT_REQUIRED / READY_WITH_GAPS / BLOCKED gate."""
    if not getattr(spec, "requirements", ()) or getattr(decision, "reasons", ()) == ("not_required",):
        return SufficiencyGateStatus.NOT_REQUIRED, [], []
    by_id = {req.id: req for req in spec.requirements}
    critical_missing = [
        row.requirement_id for row in decision.requirements
        if row.score < 1 and by_id[row.requirement_id].priority == "critical"
    ]
    non_critical_missing = [
        row.requirement_id for row in decision.requirements
        if row.score < 1 and by_id[row.requirement_id].priority != "critical"
    ]
    if getattr(spec, "version", 1) >= 2:
        if not decision.sufficient:
            return SufficiencyGateStatus.BLOCKED, critical_missing, non_critical_missing
        # When all critical requirements are met and weighted required coverage reached threshold,
        # only optional/supplementary gaps or weak (<0.5) non-critical items downgrade READY -> READY_WITH_GAPS.
        material_non_critical_gaps = [
            row.requirement_id for row in decision.requirements
            if row.score < 1
            and by_id[row.requirement_id].priority != "critical"
            and (by_id[row.requirement_id].priority in ("supplementary", "optional") or row.score < 0.5)
        ]
        if material_non_critical_gaps:
            return SufficiencyGateStatus.READY_WITH_GAPS, critical_missing, non_critical_missing
        return SufficiencyGateStatus.READY, critical_missing, non_critical_missing
    if decision.sufficient:
        return SufficiencyGateStatus.READY, critical_missing, non_critical_missing
    if critical_missing or not decision.contradiction_gate:
        return SufficiencyGateStatus.BLOCKED, critical_missing, non_critical_missing
    return SufficiencyGateStatus.READY_WITH_GAPS, critical_missing, non_critical_missing


def build_knowledge_package(
    *,
    spec: Any,
    decision: Any,
    evidence: list[Any],
    mappings: list[Any],
    evaluations: list[EvidenceEvaluationRecord],
    iterations: list[dict[str, Any]],
    termination: str,
) -> KnowledgePackage:
    """Assemble the clean KnowledgePackage separating accepted facts, pending candidates, and gaps."""
    gate_status, critical_missing, non_critical_missing = determine_sufficiency_gate(decision, spec)
    by_id = {req.id: req for req in spec.requirements}
    ev_by_id = {item.id: item for item in evidence}

    # Strict separation: ONLY KnowledgeStatus.ACCEPTED enters accepted_evidence!
    accepted_evals = [e for e in evaluations if e.status == KnowledgeStatus.ACCEPTED]
    pending_evals = [e for e in evaluations if e.status == KnowledgeStatus.PENDING_EVALUATION]
    rejected_evals = [e for e in evaluations if e.status == KnowledgeStatus.REJECTED]
    expired_evals = [e for e in evaluations if e.status == KnowledgeStatus.EXPIRED]
    insufficient_evals = [e for e in evaluations if e.status == KnowledgeStatus.INSUFFICIENT_EVIDENCE]
    ineligible_evals = [e for e in evaluations if e.status == KnowledgeStatus.INELIGIBLE]
    eval_error_evals = [e for e in evaluations if e.status == KnowledgeStatus.EVALUATION_ERROR]

    accepted_quotes: dict[tuple[str, str], list[str]] = {}
    for m in mappings:
        if m.disposition in {"supported", "partial"} and m.quote:
            accepted_quotes.setdefault((m.requirement_id, m.evidence_id), []).append(m.quote)

    accepted_evidence: list[dict[str, Any]] = []
    seen_accepted: set[tuple[str, str]] = set()
    for ev_rec in accepted_evals:
        key = (ev_rec.requirement_id, ev_rec.unique_key)
        if key in seen_accepted:
            continue
        seen_accepted.add(key)
        quotes = accepted_quotes.get((ev_rec.requirement_id, ev_rec.evidence_id), [])
        accepted_evidence.append({
            "evidence_id": ev_rec.evidence_id,
            "unique_key": ev_rec.unique_key,
            "kind": ev_rec.kind,
            "source_id": ev_rec.source_id,
            "domain": ev_rec.domain,
            "requirement_id": ev_rec.requirement_id,
            "status": ev_rec.status.value,
            "evaluation_label": ev_rec.evaluation_label,
            "scores": ev_rec.scores.model_dump(mode="json"),
            "freshness": ev_rec.freshness,
            "confidence": ev_rec.confidence,
            "quotes": quotes[:3],
            "source_url": ev_rec.source_url,
        })

    # Pending candidates are tracked separately (deduplicated by unique_key) and NEVER counted as accepted!
    pending_candidates: list[dict[str, Any]] = []
    seen_pending: set[str] = set()
    for p_rec in pending_evals:
        if p_rec.unique_key in seen_pending:
            continue
        seen_pending.add(p_rec.unique_key)
        pending_candidates.append({
            "evidence_id": p_rec.evidence_id,
            "unique_key": p_rec.unique_key,
            "source_id": p_rec.source_id,
            "domain": p_rec.domain,
            "title": p_rec.title,
            "status": p_rec.status.value,
            "evaluation_label": p_rec.evaluation_label,
            "reasons": p_rec.reasons,
        })

    # Source references from accepted evidence only
    source_refs: list[dict[str, Any]] = []
    seen_ref_urls: set[str] = set()
    for ev_rec in accepted_evals:
        item = ev_by_id.get(ev_rec.evidence_id)
        if item is None:
            continue
        if item.kind == "source" and item.source is not None:
            url = getattr(item.source, "url", "")
            if url and url not in seen_ref_urls:
                seen_ref_urls.add(url)
                source_refs.append({
                    "evidence_id": item.id, "url": url,
                    "title": getattr(item.source, "title", ""),
                    "reliability": getattr(item.source, "reliability", "public"),
                    "license": getattr(item.source, "license", None),
                })
        elif item.kind == "knowledge" and isinstance(item.source, list):
            for src in item.source:
                if isinstance(src, dict) and src.get("url") and src["url"] not in seen_ref_urls:
                    seen_ref_urls.add(src["url"])
                    source_refs.append({
                        "evidence_id": item.id, "url": src["url"],
                        "title": src.get("title", ""),
                        "reliability": src.get("reliability", "primary"),
                        "license": src.get("license"),
                    })

    # Per-requirement sufficiency breakdown (PART 3)
    evals_by_req: dict[str, list[EvidenceEvaluationRecord]] = {}
    for ev_rec in evaluations:
        if ev_rec.requirement_id:
            evals_by_req.setdefault(ev_rec.requirement_id, []).append(ev_rec)

    # Index search queries executed per requirement for per-requirement traceability (Part 3.1 & 11.3)
    queries_by_req: dict[str, list[str]] = {}
    for it in iterations:
        if isinstance(it, dict) and it.get("query"):
            for rid in it.get("requirement_ids") or ():
                queries_by_req.setdefault(str(rid), []).append(str(it["query"]))

    requirement_sufficiency: list[dict[str, Any]] = []
    for row in decision.requirements:
        req = by_id[row.requirement_id]
        req_evals = evals_by_req.get(row.requirement_id, [])
        req_accepted = [e.evidence_id for e in req_evals if e.status == KnowledgeStatus.ACCEPTED]
        req_rejected = [
            {"evidence_id": e.evidence_id, "title": e.title, "source_url": e.source_url, "reasons": e.reasons}
            for e in req_evals if e.status in {
                KnowledgeStatus.REJECTED, KnowledgeStatus.EXPIRED,
                KnowledgeStatus.INSUFFICIENT_EVIDENCE, KnowledgeStatus.INELIGIBLE,
            }
        ]
        req_pending = [e.evidence_id for e in req_evals if e.status == KnowledgeStatus.PENDING_EVALUATION]
        req_cov_pct = round(float(row.score) * 100.0, 1)
        req_avg_rel = round(
            sum(e.source_quality for e in req_evals if e.status == KnowledgeStatus.ACCEPTED) / max(1, len(req_accepted)),
            3,
        ) if req_accepted else 0.0
        if row.contradictions:
            req_status = SufficiencyDetailStatus.BLOCKED
            reason = "Material contradiction detected in supporting evidence."
        elif row.score >= 1:
            req_status = SufficiencyDetailStatus.SUFFICIENT
            reason = "All mandatory criteria supported by verified evidence."
        elif req.priority == "critical":
            req_status = SufficiencyDetailStatus.BLOCKED
            reason = getattr(req, "critical_reason", "") or "Critical domain design requirement lacks verified supporting evidence."
        elif req_pending and not req_accepted:
            req_status = SufficiencyDetailStatus.NEEDS_REVIEW
            reason = "Only provisional/pending candidates found; verification or review required."
        else:
            req_status = SufficiencyDetailStatus.INSUFFICIENT
            reason = "Partial or missing evidence for non-critical domain criteria."

        search_seed = " ".join(getattr(req, "search_concepts", ())[:2]) or f"{req.domain.replace('_', ' ')} {req.topic.replace('_', ' ')}"
        recommended_search = f"{search_seed} guidelines and validation criteria" if row.score < 1 else None
        crit_map = {c.id: c.description for c in req.criteria}
        supported_criteria_desc = [crit_map.get(cid, cid) for cid in row.supported]
        missing_criteria_desc = [crit_map.get(cid, cid) for cid in row.unsupported]
        requirement_sufficiency.append({
            "requirement_id": row.requirement_id,
            "title": getattr(req, "title", "") or req.description[:80],
            "description": req.description,
            "category": getattr(req, "category", "DOMAIN_KNOWLEDGE"),
            "domain": req.domain,
            "subdomain": getattr(req, "subdomain", "") or req.topic,
            "topic": req.topic,
            "importance": getattr(req, "importance", "critical" if req.priority == "critical" else "high"),
            "priority": req.priority,
            "priority_rationale": getattr(req, "priority_rationale", None),
            "is_critical": req.priority == "critical",
            "critical_reason": getattr(req, "critical_reason", ""),
            "required_knowledge": list(getattr(req, "required_knowledge", ()) or ()),
            "acceptance_criteria": list(getattr(req, "acceptance_criteria", ()) or [c.description for c in req.criteria]),
            "supported_criteria": supported_criteria_desc,
            "missing_criteria": missing_criteria_desc,
            "score": row.score,
            "coverage_pct": req_cov_pct,
            "reliability_assessment": (
                "high" if req_avg_rel >= 0.80 else "moderate" if req_avg_rel >= 0.60 else "unverified"
            ),
            "status": req_status.value,
            "reason": reason,
            "accepted_evidence_ids": sorted(set(req_accepted)),
            "rejected_evidence": req_rejected[:8],
            "pending_evidence_ids": sorted(set(req_pending)),
            "unsupported_criteria": list(row.unsupported),
            "contradictions": list(row.contradictions),
            "search_history": queries_by_req.get(row.requirement_id, [])[:10],
            "missing_information": missing_criteria_desc if row.score < 1 else [],
            "recommended_search": recommended_search,
        })

    if gate_status == SufficiencyGateStatus.NOT_REQUIRED:
        detail_status = SufficiencyDetailStatus.NOT_REQUIRED
    elif gate_status == SufficiencyGateStatus.READY:
        detail_status = SufficiencyDetailStatus.SUFFICIENT
    elif gate_status == SufficiencyGateStatus.BLOCKED:
        detail_status = SufficiencyDetailStatus.BLOCKED
    elif pending_candidates and not accepted_evidence:
        detail_status = SufficiencyDetailStatus.NEEDS_REVIEW
    else:
        detail_status = SufficiencyDetailStatus.INSUFFICIENT

    missing_requirements = [
        {
            "requirement_id": row.requirement_id,
            "title": getattr(by_id[row.requirement_id], "title", "") or by_id[row.requirement_id].description[:80],
            "description": by_id[row.requirement_id].description,
            "category": getattr(by_id[row.requirement_id], "category", "DOMAIN_KNOWLEDGE"),
            "domain": by_id[row.requirement_id].domain,
            "subdomain": getattr(by_id[row.requirement_id], "subdomain", "") or by_id[row.requirement_id].topic,
            "topic": by_id[row.requirement_id].topic,
            "priority": by_id[row.requirement_id].priority,
            "is_critical": by_id[row.requirement_id].priority == "critical",
            "critical_reason": getattr(by_id[row.requirement_id], "critical_reason", ""),
            "score": row.score,
            "coverage_pct": round(float(row.score) * 100.0, 1),
            "unsupported_criteria": list(row.unsupported),
            "contradictions": list(row.contradictions),
            "recommended_search": (
                " ".join(getattr(by_id[row.requirement_id], "search_concepts", ())[:2])
                or f"{by_id[row.requirement_id].domain.replace('_', ' ')} {by_id[row.requirement_id].topic.replace('_', ' ')}"
            ) + " guidelines",
        }
        for row in decision.requirements
        if row.score < 1
    ]

    gate_rows = [
        row for row in decision.requirements if getattr(spec, "version", 1) < 2
        or by_id[row.requirement_id].priority in ("critical", "required")
    ]
    required_missing = sum(row.score < 1 for row in gate_rows)
    contradictions_detected = sum(len(row.contradictions) for row in gate_rows)

    # Single source of truth for WHY the gate is BLOCKED (never misreports 0 critical missing as "1 critical missing"!)
    gate_block_reason = ""
    if gate_status == SufficiencyGateStatus.BLOCKED:
        block_parts: list[str] = []
        if getattr(spec, "version", 1) >= 2 and required_missing:
            block_parts.append(f"{required_missing} required knowledge topic(s) still need verified evidence")
        elif critical_missing:
            block_parts.append(f"{len(critical_missing)} critical requirement(s) lack verified evidence")
        if contradictions_detected > 0 or not decision.contradiction_gate:
            block_parts.append(f"{max(1, contradictions_detected)} unresolved material contradiction(s) detected")
        gate_block_reason = "; ".join(block_parts) if block_parts else "Knowledge coverage below mandatory sufficiency threshold"

    limitations: list[str] = []
    if gate_status == SufficiencyGateStatus.BLOCKED:
        limitations.append(f"Knowledge Sufficiency Gate is BLOCKED: {gate_block_reason}.")
    elif gate_status == SufficiencyGateStatus.READY_WITH_GAPS:
        limitations.append(
            f"Non-critical knowledge gaps remain ({len(non_critical_missing)} requirement(s)); proceed with documented assumptions."
        )
    if pending_candidates and gate_status != SufficiencyGateStatus.NOT_REQUIRED:
        limitations.append(
            f"{len(pending_candidates)} provisional experience candidate(s) await evaluation and were excluded from accepted evidence."
        )

    confidence = 1.0 if gate_status == SufficiencyGateStatus.NOT_REQUIRED else round(max(0.0, min(1.0, decision.coverage / 100.0)), 4)
    if not decision.contradiction_gate:
        confidence = round(min(confidence, 0.35), 4)

    all_retrieved_keys: set[str] = {e.unique_key for e in evaluations} | {
        unique_evidence_identity(str(getattr(i, "kind", "unknown")), str(getattr(i, "id", "")), str(getattr(i, "text", "")))
        for i in evidence
    }
    accepted_keys = {e.unique_key for e in accepted_evals}
    pending_keys = {e.unique_key for e in pending_evals} - accepted_keys
    insufficient_keys = {e.unique_key for e in insufficient_evals} - accepted_keys - pending_keys
    expired_keys = {e.unique_key for e in expired_evals} - accepted_keys - pending_keys - insufficient_keys
    rejected_keys = {e.unique_key for e in rejected_evals} - accepted_keys - pending_keys - insufficient_keys - expired_keys
    ineligible_keys = {e.unique_key for e in ineligible_evals} - accepted_keys - pending_keys - insufficient_keys - expired_keys - rejected_keys
    eval_error_keys = {e.unique_key for e in eval_error_evals} - accepted_keys - pending_keys - insufficient_keys - expired_keys - rejected_keys - ineligible_keys
    evaluated_keys = accepted_keys | pending_keys | insufficient_keys | expired_keys | rejected_keys | ineligible_keys
    unmapped_keys = all_retrieved_keys - evaluated_keys - eval_error_keys

    from urllib.parse import urlsplit as _urlsplit
    distinct_origins: set[str] = set()
    for ref in source_refs:
        host = (_urlsplit(ref.get("url") or "").hostname or "").lower()
        if host:
            distinct_origins.add(host)
    for ev_item in accepted_evidence:
        if ev_item.get("kind") in {"experience", "pattern"}:
            distinct_origins.add(f"{ev_item['kind']}:{ev_item.get('source_id', '')}")
        elif ev_item.get("source_url"):
            host = (_urlsplit(ev_item["source_url"]).hostname or "").lower()
            if host:
                distinct_origins.add(host)

    avg_reliability = round(
        sum(e.scores.reliability for e in accepted_evals) / len(accepted_evals), 4
    ) if accepted_evals else 0.0
    avg_freshness = round(
        sum(e.freshness for e in accepted_evals) / len(accepted_evals), 4
    ) if accepted_evals else 0.0
    avg_quality = round(
        sum(e.confidence for e in accepted_evals) / len(accepted_evals), 4
    ) if accepted_evals else 0.0

    if contradictions_detected > 0 or not decision.contradiction_gate:
        gate_status = SufficiencyGateStatus.BLOCKED
        detail_status = SufficiencyDetailStatus.BLOCKED
    elif gate_status == SufficiencyGateStatus.READY and accepted_evals and (
        avg_reliability < 0.60 or avg_freshness < 0.25
    ):
        gate_status = SufficiencyGateStatus.READY_WITH_GAPS
        detail_status = SufficiencyDetailStatus.INSUFFICIENT
        limitations.append(
            f"Accepted evidence quality/freshness below strict READY floor (reliability={avg_reliability:.2f}, freshness={avg_freshness:.2f})."
        )

    total_weight = sum(float(req.weight) for req in spec.requirements)
    weighted_score = sum(
        float(by_id[row.requirement_id].weight) * float(row.score)
        for row in decision.requirements
        if row.requirement_id in by_id
    )
    completed_req_count = sum(1 for row in decision.requirements if row.score >= 1)
    coverage_formula = (
        "Not required (0 external domain design knowledge requirements)"
        if gate_status == SufficiencyGateStatus.NOT_REQUIRED
        else f"({weighted_score:.2f} / {total_weight:.2f}) * 100 = {float(decision.coverage):.2f}%"
        if total_weight > 0
        else "0.00%"
    )
    sufficiency_breakdown = {
        "weighted_score": round(weighted_score, 4),
        "total_weight": round(total_weight, 4),
        "coverage_pct": round(float(decision.coverage), 4),
        "coverage_formula": coverage_formula,
        "threshold_pct": float(decision.threshold),
        "total_requirements": len(spec.requirements),
        "completed_requirements": completed_req_count,
        "remaining_requirements": max(0, len(spec.requirements) - completed_req_count),
        "critical_met": int(decision.critical_met),
        "critical_total": int(decision.critical_total),
        "critical_missing_count": len(critical_missing),
        "non_critical_missing_count": len(non_critical_missing),
        "contradiction_gate": bool(decision.contradiction_gate and contradictions_detected == 0),
        "contradictions_detected": contradictions_detected,
        "gate_block_reason": gate_block_reason,
        "source_diversity_count": len(distinct_origins),
        "distinct_source_origins": sorted(distinct_origins),
        "avg_reliability": avg_reliability,
        "avg_freshness": avg_freshness,
        "avg_quality": avg_quality,
    }
    if dimensions := getattr(decision, "dimensions", None):
        sufficiency_breakdown["dimensions"] = {name: dimension.model_dump(mode="json") for name, dimension in dimensions.items()}

    status_counts = {
        "retrieved": len(all_retrieved_keys),
        "evaluated": len(evaluated_keys),
        "accepted": len(accepted_keys),
        "rejected": len(rejected_keys),
        "pending": len(pending_keys),
        "insufficient": len(insufficient_keys),
        "expired": len(expired_keys),
        "ineligible": len(ineligible_keys),
        "unmapped": len(unmapped_keys),
        "evaluation_error": len(eval_error_keys),
        "missing_requirements_count": len(missing_requirements),
        "missing_evidence": len(missing_requirements),
    }

    non_domain_reqs = [
        {
            "id": req.id,
            "title": getattr(req, "title", "") or req.description[:80],
            "description": req.description,
            "category": getattr(req, "category", "TEAM_STRUCTURE"),
            "domain": req.domain,
            "subdomain": getattr(req, "subdomain", "") or req.topic,
            "topic": req.topic,
            "priority": req.priority,
            "source_text": getattr(req, "source_text", req.description),
            "source_span": list(req.source_span) if getattr(req, "source_span", None) else None,
            "related_ids": list(getattr(req, "related_ids", ())),
        }
        for req in getattr(spec, "non_domain_requirements", ())
    ]

    return KnowledgePackage(
        original_brief=spec.objective,
        intent_analysis=getattr(spec, "intent_analysis", None),
        domain_descriptors=list(getattr(spec, "domain_descriptors", ()) or ()),
        knowledge_requirements=[
            {
                "id": req.id,
                "title": getattr(req, "title", "") or req.description[:80],
                "description": req.description,
                "category": getattr(req, "category", "DOMAIN_KNOWLEDGE"),
                "domain": req.domain,
                "subdomain": getattr(req, "subdomain", "") or req.topic,
                "topic": req.topic,
                "importance": getattr(req, "importance", "high"),
                "priority": req.priority,
                "weight": req.weight,
                "critical_reason": getattr(req, "critical_reason", ""),
                "required_knowledge": list(getattr(req, "required_knowledge", ()) or ()),
                "acceptance_criteria": list(getattr(req, "acceptance_criteria", ()) or ()),
                "search_concepts": list(getattr(req, "search_concepts", ()) or ()),
                "source_text": getattr(req, "source_text", req.description),
                "source_span": list(req.source_span) if getattr(req, "source_span", None) else None,
                "related_ids": list(getattr(req, "related_ids", ())),
            }
            for req in spec.requirements
        ],
        non_domain_requirements=non_domain_reqs,
        requirement_sufficiency=requirement_sufficiency,
        accepted_evidence=accepted_evidence,
        pending_candidates=pending_candidates,
        source_references=source_refs,
        evidence_evaluation=evaluations,
        missing_requirements=missing_requirements,
        critical_missing_ids=critical_missing,
        sufficiency_status=gate_status,
        sufficiency_detail_status=detail_status,
        gate_block_reason=gate_block_reason,
        coverage=decision.coverage,
        confidence=confidence,
        assumptions=list(spec.assumptions),
        limitations=limitations,
        retrieval_history=[*iterations, {"termination": termination}],
        status_counts=status_counts,
        sufficiency_breakdown=sufficiency_breakdown,
    )
