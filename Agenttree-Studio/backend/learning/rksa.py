"""Immutable requirement and evidence contracts and the deterministic RKSA gate."""
from __future__ import annotations

from decimal import Decimal
from hashlib import sha256
import json
import math
import re
from typing import Literal
from unicodedata import normalize

from pydantic import ConfigDict, Field, model_validator

from backend.learning.contracts import Contract, Requirements
from backend.learning.requirements import (
    CRITICAL_DESIGN_FACETS,
    FACETS,
    TOPICS,
    classify_clause,
    facets,
    private_text,
    split_clauses_with_spans,
)

ALGORITHM = "akaa-rksa/2"
MANDATORY = re.compile(r"\b(must|required|only|without|never|shall|no external|offline)\b|ต้อง|ห้าม|เท่านั้น|ออฟไลน์", re.I)
OPTIONAL = re.compile(r"\b(optional(?:ly)?|nice to have|if possible)\b|ถ้าเป็นไปได้|ไม่บังคับ", re.I)
SUPPLEMENTARY = re.compile(r"\b(supplementary|supporting reference|useful background|for additional context)\b|ข้อมูลเพิ่มเติม|ความรู้เสริม|หลักฐานเสริม", re.I)
FRESHNESS = re.compile(r"\b(latest|current|version|v\d+(?:\.\d+)*)\b|ล่าสุด|เวอร์ชัน", re.I)


def identity(*values: object) -> str:
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def canonical(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


class Frozen(Contract):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Criterion(Frozen):
    id: str
    kind: Literal["applicability", "capability", "verification"]
    description: str
    mandatory: bool = True


RequirementCategoryType = Literal[
    "DOMAIN_KNOWLEDGE",
    "TEAM_STRUCTURE",
    "WORKFLOW",
    "CAPABILITY",
    "QUALITY_CONSTRAINT",
    "RUNTIME_REQUIREMENT",
    "OUTPUT_CONTRACT",
]


class Requirement(Frozen):
    id: str
    description: str
    domain: str
    topic: str
    priority: Literal["critical", "required", "supplementary", "optional"]
    weight: float = Field(gt=0)
    criteria: tuple[Criterion, ...]
    constraints: tuple[str, ...] = ()
    freshness_days: int | None = Field(default=None, ge=1)
    evidence_type: Literal["design", "current_reference"] = "design"
    category: RequirementCategoryType = "DOMAIN_KNOWLEDGE"
    source_text: str = ""
    source_span: tuple[int, int] | None = None
    related_ids: tuple[str, ...] = ()
    critical_reason: str = ""
    title: str = ""
    subdomain: str = ""
    importance: Literal["critical", "high", "medium", "low"] = "high"
    required_knowledge: tuple[str, ...] = ()
    acceptance_criteria: tuple[str, ...] = ()
    search_concepts: tuple[str, ...] = ()
    excluded_contexts: tuple[str, ...] = ()
    classification_version: int = 1
    priority_rationale: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def is_required(self) -> bool:
        return self.priority in ("critical", "required")

    @model_validator(mode="after")
    def validate_criteria(self):
        ids = {item.id for item in self.criteria}
        if not self.criteria or len(ids) != len(self.criteria) or not any(c.mandatory for c in self.criteria):
            raise ValueError("Requirements need unique criteria and at least one mandatory criterion")
        return self


class Specification(Frozen):
    version: int = Field(default=1, ge=1)
    objective: str = Field(min_length=1, max_length=6000)
    domains: tuple[str, ...]
    requirements: tuple[Requirement, ...]
    non_domain_requirements: tuple[Requirement, ...] = ()
    constraints: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    max_agents: int = Field(default=6, ge=3, le=12)
    intent_analysis: dict | None = None
    domain_descriptors: tuple[dict, ...] = ()
    classification_version: int = 1
    extraction_revision: int | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_requirements(self):
        if not self.requirements and not self.non_domain_requirements:
            raise ValueError("A specification needs a nonempty set of unique requirements")
        if len({row.id for row in self.requirements}) != len(self.requirements):
            raise ValueError("Requirement IDs must be unique across the specification")
        criteria = [item.id for row in self.requirements for item in row.criteria]
        if len(set(criteria)) != len(criteria):
            raise ValueError("Criterion IDs must be unique across the specification")
        return self

    @property
    def fingerprint(self):
        return identity(self.model_dump(mode="json"))

    @property
    def all_requirements(self) -> tuple[Requirement, ...]:
        return (*self.requirements, *self.non_domain_requirements)


class Mapping(Frozen):
    requirement_id: str
    criterion_id: str
    evidence_id: str
    disposition: Literal["supported", "partial", "contradiction", "rejected"]
    reason: str
    quote: str = ""


class RequirementResult(Frozen):
    requirement_id: str
    score: float = Field(ge=0.0, le=1.0)
    supported: tuple[str, ...]
    unsupported: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    contradictions: tuple[str, ...]


class Coverage(Frozen):
    passed: int
    total: int
    weighted_pct: float | None


class Decision(Frozen):
    coverage: float
    threshold: float
    critical_met: int
    critical_total: int
    contradiction_gate: bool
    sufficient: bool
    reasons: tuple[str, ...]
    requirements: tuple[RequirementResult, ...]
    dimensions: dict[str, Coverage] | None = Field(default=None, exclude_if=lambda value: value is None)


def evaluate(spec: Specification, mappings: list[Mapping], threshold: float = 90) -> Decision:
    if not math.isfinite(threshold) or not 0 < threshold <= 100:
        raise ValueError("RKSA threshold must be finite and in (0, 100]")
    # When a brief requires ZERO external Domain Knowledge for team design
    # (all requirements are Team Structure, Capability, Workflow, Output Contract, Quality, or Runtime),
    # RKSA explicitly reports NOT_REQUIRED instead of falsely blocking with 0% coverage.
    if not spec.requirements:
        return Decision(
            coverage=100.0,
            threshold=threshold,
            critical_met=0,
            critical_total=0,
            contradiction_gate=True,
            sufficient=True,
            reasons=("not_required",),
            requirements=(),
            dimensions={key: Coverage(passed=0, total=0, weighted_pct=None)
                        for key in ("required", "supplementary", "optional")} if spec.version >= 2 else None,
        )
    index = {}
    for item in mappings:
        index.setdefault((item.requirement_id, item.criterion_id), []).append(item)
    rows = []
    total = weighted = Decimal(0)
    critical_met = critical_total = 0
    contradiction_gate = True
    groups = {"required": [], "supplementary": [], "optional": []}
    for requirement in spec.requirements:
        required = {c.id for c in requirement.criteria if c.mandatory}
        supported, partial_supported, conflicts, evidence_ids = set(), set(), set(), set()
        for criterion in requirement.criteria:
            linked = index.get((requirement.id, criterion.id), ())
            support = {item.evidence_id for item in linked if item.disposition == "supported"}
            partial = {item.evidence_id for item in linked if item.disposition == "partial"}
            contradiction = {item.evidence_id for item in linked if item.disposition == "contradiction"}
            if support and not contradiction:
                supported.add(criterion.id)
                evidence_ids.update(support)
            elif partial and not contradiction:
                partial_supported.add(criterion.id)
                evidence_ids.update(partial)
            if contradiction and criterion.id in required:
                conflicts.update(contradiction)
        if conflicts and (spec.version < 2 or requirement.is_required):
            contradiction_gate = False
        if conflicts:
            score_dec = Decimal(0)
        elif required <= supported:
            score_dec = Decimal(1)
        elif spec.version >= 2:
            mandatory_points = (
                Decimal(len(required & supported))
                + Decimal("0.5") * Decimal(len(required & partial_supported))
            )
            if mandatory_points > 0:
                score_dec = (mandatory_points / Decimal(len(required))).quantize(Decimal("0.0001"))
            elif supported or partial_supported:
                score_dec = Decimal("0.5")
            else:
                score_dec = Decimal(0)
        else:
            score_dec = Decimal("0.5") if (supported or partial_supported) else Decimal(0)
        weight = Decimal(str(requirement.weight))
        groups["required" if requirement.is_required else requirement.priority].append((score_dec, weight))
        total += weight
        weighted += weight * score_dec
        if requirement.priority == "critical":
            critical_total += 1
            critical_met += score_dec == 1
        rows.append(RequirementResult(requirement_id=requirement.id, score=float(score_dec), supported=tuple(sorted(supported)),
            unsupported=tuple(c.id for c in requirement.criteria if c.id not in supported),
            evidence_ids=tuple(sorted(evidence_ids)) if not conflicts or spec.version < 2 else (),
            contradictions=tuple(sorted(conflicts))))
    coverage = weighted * 100 / total
    dimensions = None
    required_gap = False
    gate_coverage = coverage
    if spec.version >= 2:
        dimensions = {}
        for name, items in groups.items():
            group_weight = sum(weight for _, weight in items)
            group_score = sum(score * weight for score, weight in items)
            dimensions[name] = Coverage(passed=sum(score == 1 for score, _ in items), total=len(items),
                                        weighted_pct=float(group_score * 100 / group_weight) if group_weight else None)
        required = dimensions["required"]
        gate_coverage = Decimal(str(required.weighted_pct)) if required.weighted_pct is not None else Decimal(100)
        any_required_zero = any(score <= 0 for score, _ in groups["required"])
        any_required_weak = any(score < Decimal("0.5") for score, _ in groups["required"])
        required_gap = any_required_zero or any_required_weak or (
            required.passed < required.total and gate_coverage < Decimal(str(threshold))
        )
    reasons = tuple(reason for condition, reason in (
        (gate_coverage < Decimal(str(threshold)), "below_threshold"),
        (required_gap, "required_requirement_gap"),
        (critical_met != critical_total, "critical_requirement_gap"),
        (not contradiction_gate, "material_contradiction"),
    ) if condition)
    return Decision(coverage=float(coverage), threshold=threshold, critical_met=critical_met,
        critical_total=critical_total, contradiction_gate=contradiction_gate, sufficient=not reasons,
        reasons=reasons or ("sufficient",), requirements=tuple(rows), dimensions=dimensions)


def _priority(clause: str, *, category: str = "DOMAIN_KNOWLEDGE", topic: str = ""):
    mandatory, optional = MANDATORY.search(clause), OPTIONAL.search(clause)
    if optional and not mandatory:
        return "optional", 1, ""
    if SUPPLEMENTARY.search(clause) and not mandatory:
        return "supplementary", 2, ""
    if mandatory:
        if category == "DOMAIN_KNOWLEDGE":
            # Criticality on DOMAIN_KNOWLEDGE requires genuine design-critical domain scope
            # (specialized facet or explicit architectural/security/compliance verification),
            # never generic Thai "ต้อง" on non-domain or operational report text.
            if topic in CRITICAL_DESIGN_FACETS or re.search(
                r"\b(?:must\s+(?:verify|test|audit|support|enforce|comply|isolate)|offline|air[- ]?gapped|"
                r"firewall|acl|vlan|subnet|zero[- ]?trust|hipaa|pci|gdpr|pdpa|iso\s*27001|rto|rpo|backup)\b|"
                r"ห้าม.*ภายนอก|ออฟไลน์|ไฟร์วอลล์|ความปลอดภัยเครือข่าย|ต้องตรวจสอบความถูกต้อง.*มาตรฐาน",
                clause,
                re.I,
            ):
                reason = (
                    f"Mandatory specialized team-design knowledge ({topic.replace('_', ' ')}) "
                    "affects architecture, safety, or compliance."
                    if topic
                    else "Mandatory domain design constraint requires verified design evidence."
                )
                return "critical", 5, reason
            return "required", 3, ""
        return "required", 3, ""
    return ("optional", 1, "") if optional else ("required", 3, "")


def _clauses(objective: str):
    return tuple(dict.fromkeys(part.strip(" ;•-\t") for part in re.split(r"[\n;]+|(?<=[.!?])\s+|(?=,\s*(?:must|ต้อง|ห้าม))", objective)
                               if part.strip(" ;•-\t")))


MAX_REQUIREMENTS_PER_BATCH = 24
_PRIORITY_RANK = {"critical": 4, "required": 3, "supplementary": 2, "optional": 1}


class RequirementsValidationError(ValueError):
    """Structured diagnostic error when requirements cannot be validated or repaired."""

    def __init__(self, message: str, diagnostic: dict):
        self.diagnostic = diagnostic
        super().__init__(message)


class ExtractedRequirementItem(Contract):
    description: str = Field(min_length=3, max_length=600)
    domain: str = Field(default="general", min_length=1, max_length=64)
    topic: str = Field(default="general", min_length=1, max_length=64)
    priority: Literal["critical", "required", "optional"] = "required"
    weight: float = Field(default=3.0, gt=0)


class ExtractedRequirementsPayload(Contract):
    requirements: list[ExtractedRequirementItem] = Field(min_length=1)


def extract_and_repair_structured_requirements(
    raw_output: str,
    *,
    repair_fn=None,
    max_repairs: int = 2,
    correlation_id: str | None = None,
    events: list | None = None,
) -> tuple[list[ExtractedRequirementItem], dict]:
    """Validate structured requirements JSON with automatic deterministic + callback repair."""
    from agenttree.models import ExecutionEvent

    corr = correlation_id or "req-extract"
    errors: list[str] = []
    attempts = 0
    candidate = raw_output

    def _try_parse(text: str) -> ExtractedRequirementsPayload:
        cleaned = text.strip()
        # Strip markdown code fences if present
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        # Extract outermost JSON object or array
        start_obj = cleaned.find("{")
        start_arr = cleaned.find("[")
        if start_arr != -1 and (start_obj == -1 or start_arr < start_obj):
            end_arr = cleaned.rfind("]")
            if end_arr > start_arr:
                parsed = json.loads(cleaned[start_arr:end_arr + 1])
                if isinstance(parsed, list):
                    return ExtractedRequirementsPayload.model_validate({"requirements": parsed})
        if start_obj != -1:
            end_obj = cleaned.rfind("}")
            if end_obj > start_obj:
                cleaned = cleaned[start_obj:end_obj + 1]
        data = json.loads(cleaned)
        if isinstance(data, list):
            data = {"requirements": data}
        if isinstance(data, dict) and "requirements" in data and isinstance(data["requirements"], list):
            repaired_items = []
            for row in data["requirements"]:
                if isinstance(row, str) and row.strip():
                    repaired_items.append({"description": row.strip()})
                elif isinstance(row, dict):
                    item = dict(row)
                    if "weight" in item and (not isinstance(item["weight"], (int, float)) or item["weight"] <= 0):
                        item["weight"] = 3.0
                    if item.get("priority") not in {"critical", "required", "optional"}:
                        item["priority"] = "required"
                    repaired_items.append(item)
            data = {"requirements": repaired_items}
        return ExtractedRequirementsPayload.model_validate(data)

    for attempt in range(max_repairs + 1):
        try:
            payload = _try_parse(candidate)
            return list(payload.requirements), {
                "valid": True,
                "repair_attempts": attempts,
                "validation_errors": errors,
            }
        except Exception as err:
            errors.append(str(err)[:220])
            if attempt >= max_repairs:
                break
            attempts += 1
            if repair_fn is not None:
                try:
                    candidate = repair_fn(candidate, errors[-1])
                except Exception as repair_err:
                    errors.append(f"repair_failed: {repair_err}"[:220])
                    break
            else:
                # Deterministic fallback: try fixing trailing commas
                candidate = re.sub(r",\s*([}\]])", r"\1", candidate)

    diagnostic = {
        "correlation_id": corr,
        "generated_count": 0,
        "allowed_limit": MAX_REQUIREMENTS_PER_BATCH,
        "repair_attempts": attempts,
        "validation_errors": errors,
        "normalization_result": "failed",
    }
    if events is not None:
        events.append(ExecutionEvent(
            task_id="learning", actor_id="rksa", event_type="context.requirements.validation_failed",
            message="Structured requirements validation failed after repair attempts",
            metadata=diagnostic,
        ))
    raise RequirementsValidationError(
        f"Structured requirements validation failed after {attempts} repair attempt(s): {errors[-1] if errors else 'invalid schema'}",
        diagnostic,
    )


def _merge_requirements(records: list[Requirement]) -> tuple[list[Requirement], int, int]:
    """Deduplicate exact/near-duplicate requirements, then merge by (domain, topic) if > 24."""
    # Step 1: Deduplicate identical IDs / canonical descriptions within same (domain, topic)
    deduped: list[Requirement] = []
    seen_keys: dict[tuple[str, str, str], int] = {}
    dedup_count = 0
    for rec in records:
        sig = (rec.domain, rec.topic, canonical(rec.description))
        if sig in seen_keys:
            dedup_count += 1
            continue
        seen_keys[sig] = len(deduped)
        deduped.append(rec)

    if len(deduped) <= MAX_REQUIREMENTS_PER_BATCH:
        return deduped, dedup_count, 0

    # Step 2: Merge requirements sharing the same (domain, topic) while preserving critical priority & constraints
    grouped: dict[tuple[str, str], list[Requirement]] = {}
    for rec in deduped:
        grouped.setdefault((rec.domain, rec.topic), []).append(rec)

    merged: list[Requirement] = []
    merged_count = 0
    for (dom, top), items in grouped.items():
        if len(items) == 1:
            merged.append(items[0])
            continue
        merged_count += len(items) - 1
        top_priority = max(items, key=lambda r: _PRIORITY_RANK[r.priority]).priority
        max_weight = max(r.weight for r in items)
        all_constraints = tuple(dict.fromkeys(c for r in items for c in r.constraints))
        freshness_values = [r.freshness_days for r in items if r.freshness_days is not None]
        freshness = min(freshness_values) if freshness_values else None
        ev_type = "current_reference" if any(r.evidence_type == "current_reference" for r in items) else "design"
        combined_desc = " | ".join(dict.fromkeys(r.description for r in items))[:1200]
        key = identity(canonical(combined_desc), dom, top)[:20]
        criteria = tuple(Criterion(id=f"{key}:{kind}", kind=kind, description=description)
            for kind, description in (
                ("applicability", "Authoritative domain standard, framework, or reference applicable to this requirement."),
                ("capability", "Concrete technical methodology, measurable indicators, quantitative thresholds, or parameters for this requirement."),
                ("verification", "Objective measurement, calibration, or technical validation methodology for this requirement."),
            ))
        merged.append(Requirement(
            id=key, description=combined_desc, domain=dom, topic=top,
            priority=top_priority, weight=max_weight, criteria=criteria,
            constraints=all_constraints, freshness_days=freshness, evidence_type=ev_type,
        ))

    # Order critical requirements first so primary batch never loses critical items
    merged.sort(key=lambda r: (-_PRIORITY_RANK[r.priority], -r.weight, r.domain, r.topic, r.id))
    return merged, dedup_count, merged_count


def batch_requirements(
    records: list[Requirement],
    *,
    max_per_batch: int = MAX_REQUIREMENTS_PER_BATCH,
) -> list[tuple[Requirement, ...]]:
    """Split normalized requirements into ordered batches of at most max_per_batch items."""
    limit = max(1, int(max_per_batch))
    return [tuple(records[i:i + limit]) for i in range(0, len(records), limit)]


def freeze(
    requirement: Requirements,
    freshness_days: int,
    *,
    diagnostics_out: dict | None = None,
    events: list | None = None,
    correlation_id: str | None = None,
    open_domain_payload=None,
) -> Specification:
    """Trust the redacted brief for priority, anchor text and constraints.

    Supports open-domain semantic analysis (Learning Model or deterministic open-domain
    discovery) alongside legacy domain facets, automatically deduplicating, merging, and
    batching without losing critical items.
    """
    from agenttree.models import ExecutionEvent
    from backend.learning.open_domain import (
        deterministic_open_domain_analyse,
        slugify_domain,
        validate_and_repair_requirements,
        validate_domain_alignment,
    )

    corr = correlation_id or "rksa-freeze"
    objective = private_text(requirement.objective).strip()
    if not objective or objective == "[redacted]":
        diag = {
            "correlation_id": corr,
            "generated_count": 0,
            "allowed_limit": MAX_REQUIREMENTS_PER_BATCH,
            "repair_attempts": 0,
            "validation_errors": ["A meaningful objective is required"],
            "normalization_result": "failed",
        }
        if diagnostics_out is not None:
            diagnostics_out.update(diag)
        if events is not None:
            events.append(ExecutionEvent(
                task_id="learning", actor_id="rksa", event_type="context.requirements.validation_failed",
                message="Objective is empty or redacted", metadata=diag,
            ))
        raise RequirementsValidationError("A meaningful objective is required", diag)

    clauses_with_spans = split_clauses_with_spans(objective)
    constraints = tuple(clause for clause, _, _ in clauses_with_spans if MANDATORY.search(clause))
    domain_records: list[Requirement] = []
    non_domain_records: list[Requirement] = []

    def _make_criteria(key: str, custom_acceptance: tuple[str, ...] = (), *, domain_knowledge: bool = False) -> tuple[Criterion, ...]:
        if domain_knowledge:
            defaults = (
                ("applicability", custom_acceptance[0] if len(custom_acceptance) > 0 else "Authoritative domain standard, framework, or reference applicable to this requirement."),
                ("capability", custom_acceptance[1] if len(custom_acceptance) > 1 else "Concrete technical methodology, measurable indicators, quantitative thresholds, or parameters for this requirement."),
                ("verification", custom_acceptance[2] if len(custom_acceptance) > 2 else "Objective measurement, calibration, or technical validation methodology for this requirement."),
            )
        else:
            defaults = (
                ("applicability", custom_acceptance[0] if len(custom_acceptance) > 0 else "Applicable domain responsibility or design practice for this requirement."),
                ("capability", custom_acceptance[1] if len(custom_acceptance) > 1 else "Concrete specialist capability, role, dependency, or workflow."),
                ("verification", custom_acceptance[2] if len(custom_acceptance) > 2 else "A concrete review, validation, or test responsibility."),
            )
        return tuple(Criterion(id=f"{key}:{kind}", kind=kind, description=description) for kind, description in defaults)

    # Resolve open-domain analysis: use supplied Learning Model / user-overridden payload if given,
    # otherwise run deterministic open-domain analyzer and validate domain alignment!
    od_payload = open_domain_payload
    if od_payload is None:
        od_payload = deterministic_open_domain_analyse(objective, max_agents=requirement.max_agents)
    od_payload, domain_validation = validate_domain_alignment(objective, od_payload)
    od_payload, req_validation = validate_and_repair_requirements(objective, od_payload)

    intent_dict = od_payload.intent.model_dump(mode="json")
    primary_desc = od_payload.intent.primary_domain
    all_descriptors = (
        primary_desc.model_dump(mode="json"),
        *(d.model_dump(mode="json") for d in od_payload.intent.secondary_domains),
    )
    excluded_primary = tuple(primary_desc.excluded_contexts)
    cls_version = od_payload.intent.classification_version

    # If the brief is purely a legacy domain (network/translation/software/data/document/general)
    # AND no LLM open_domain_payload was explicitly passed, use the fine-grained legacy facet splitter
    # so existing facet-level tests (VLAN, Firewall, DHCP/DNS, Offline, Glossary, Retail CSV) keep exact fidelity!
    use_open_domain_drafts = (
        open_domain_payload is not None
        or primary_desc.domain_name not in {"network", "translation", "software", "data", "document", "general"}
    )

    if use_open_domain_drafts:
        for draft in od_payload.requirements:
            folded = canonical(draft.description)
            dom_slug = slugify_domain(draft.domain)
            sub_slug = slugify_domain(draft.subdomain) if draft.subdomain else dom_slug
            fresh = bool(FRESHNESS.search(draft.description))
            src_txt = draft.source_text or draft.description
            span_idx = objective.find(src_txt[:40]) if src_txt else -1
            span = (span_idx, span_idx + len(src_txt)) if span_idx >= 0 else None
            if draft.category == "DOMAIN_KNOWLEDGE":
                prio, wt, reason = _priority(src_txt, topic=sub_slug)
                if draft.critical or draft.importance == "critical":
                    if prio not in ("supplementary", "optional"):
                        prio, wt, reason = "critical", 5, draft.critical_reason or reason
                key = identity(folded, dom_slug, sub_slug, "DOMAIN_KNOWLEDGE")[:20]
                acc_tuple = tuple(draft.acceptance_criteria[:3])
                domain_records.append(Requirement(
                    id=key,
                    title=draft.title[:160],
                    description=draft.description,
                    domain=dom_slug,
                    topic=sub_slug,
                    subdomain=draft.subdomain or sub_slug,
                    importance=draft.importance,
                    priority=prio,
                    weight=wt,
                    criteria=_make_criteria(key, acc_tuple, domain_knowledge=True),
                    constraints=constraints,
                    freshness_days=freshness_days if fresh else None,
                    evidence_type="current_reference" if fresh else "design",
                    category="DOMAIN_KNOWLEDGE",
                    source_text=src_txt[:360],
                    source_span=span,
                    critical_reason=reason,
                    priority_rationale=reason or {
                        "critical": "Core design knowledge with a material validation requirement.",
                        "required": "Supports a capability or method requested in the brief.",
                        "supplementary": "The brief requested this as supporting knowledge.",
                        "optional": "The brief explicitly made this optional.",
                    }[prio],
                    required_knowledge=tuple(draft.required_knowledge[:8]),
                    acceptance_criteria=tuple(draft.acceptance_criteria[:6]),
                    search_concepts=tuple(draft.search_concepts[:10]),
                    excluded_contexts=excluded_primary,
                    classification_version=cls_version,
                ))
            else:
                nd_key = identity(folded, primary_desc.domain_name, draft.category.lower(), draft.category)[:20]
                non_domain_records.append(Requirement(
                    id=nd_key,
                    title=draft.title[:160],
                    description=draft.description,
                    domain=primary_desc.domain_name,
                    topic=draft.category.lower(),
                    subdomain=draft.category.lower(),
                    importance="medium",
                    priority="required",
                    weight=3.0,
                    criteria=_make_criteria(nd_key),
                    constraints=constraints,
                    category=draft.category,
                    source_text=src_txt[:360],
                    source_span=span,
                    classification_version=cls_version,
                ))
    else:
        for clause, span_start, span_end in clauses_with_spans:
            folded = canonical(clause)
            primary_cat, matched_domains, secondary_cats = classify_clause(clause, requirement.category)
            fresh = bool(FRESHNESS.search(clause))

            if primary_cat == "DOMAIN_KNOWLEDGE":
                dom_list = sorted(matched_domains) if matched_domains else [requirement.category]
                for name in dom_list:
                    matched_topics = sorted(facets(clause, name)) or [name]
                    for topic in matched_topics:
                        priority, weight, crit_reason = _priority(clause, category="DOMAIN_KNOWLEDGE", topic=topic)
                        facet_label = FACETS.get(name, {}).get(topic, (None, ()))[0]
                        atomic_desc = (
                            f"{facet_label}: {clause[:240]}"
                            if facet_label and len(matched_topics) > 1
                            else clause
                        )
                        key = identity(folded, name, topic, "DOMAIN_KNOWLEDGE")[:20]
                        search_c = (facet_label,) if facet_label else tuple(primary_desc.search_concepts[:4])
                        domain_records.append(Requirement(
                            id=key,
                            title=(facet_label or clause[:72])[:160],
                            description=atomic_desc,
                            domain=name,
                            topic=topic,
                            subdomain=topic,
                            importance="critical" if priority == "critical" else "low" if priority == "optional" else "high",
                            priority=priority,
                            weight=weight,
                            criteria=_make_criteria(key),
                            constraints=constraints,
                            freshness_days=freshness_days if fresh else None,
                            evidence_type="current_reference" if fresh else "design",
                            category="DOMAIN_KNOWLEDGE",
                            source_text=clause,
                            source_span=(span_start, span_end),
                            critical_reason=crit_reason,
                            required_knowledge=search_c,
                            acceptance_criteria=(
                                f"Applicable domain practice for {facet_label or topic}",
                                f"Specialist role & capability design for {facet_label or topic}",
                                f"Verification & review criteria for {facet_label or topic}",
                            ),
                            search_concepts=search_c,
                            excluded_contexts=excluded_primary,
                            classification_version=cls_version,
                        ))
                for sec_cat in sorted(secondary_cats):
                    nd_prio, nd_weight, _ = _priority(clause, category=sec_cat, topic=sec_cat.lower())
                    sec_key = identity(folded, requirement.category, sec_cat.lower(), sec_cat)[:20]
                    non_domain_records.append(Requirement(
                        id=sec_key,
                        title=clause[:72],
                        description=clause,
                        domain=requirement.category,
                        topic=sec_cat.lower(),
                        subdomain=sec_cat.lower(),
                        importance="medium",
                        priority=nd_prio,
                        weight=nd_weight,
                        criteria=_make_criteria(sec_key),
                        constraints=constraints,
                        category=sec_cat,  # type: ignore[arg-type]
                        source_text=clause,
                        source_span=(span_start, span_end),
                        classification_version=cls_version,
                    ))
            else:
                nd_prio, nd_weight, _ = _priority(clause, category=primary_cat, topic=primary_cat.lower())
                nd_key = identity(folded, requirement.category, primary_cat.lower(), primary_cat)[:20]
                non_domain_records.append(Requirement(
                    id=nd_key,
                    title=clause[:72],
                    description=clause,
                    domain=requirement.category,
                    topic=primary_cat.lower(),
                    subdomain=primary_cat.lower(),
                    importance="medium",
                    priority=nd_prio,
                    weight=nd_weight,
                    criteria=_make_criteria(nd_key),
                    constraints=constraints,
                    category=primary_cat,  # type: ignore[arg-type]
                    source_text=clause,
                    source_span=(span_start, span_end),
                    classification_version=cls_version,
                ))
                for sec_cat in sorted(secondary_cats):
                    if sec_cat == primary_cat:
                        continue
                    sec_prio, sec_weight, _ = _priority(clause, category=sec_cat, topic=sec_cat.lower())
                    sec_key = identity(folded, requirement.category, sec_cat.lower(), sec_cat)[:20]
                    non_domain_records.append(Requirement(
                        id=sec_key,
                        title=clause[:72],
                        description=clause,
                        domain=requirement.category,
                        topic=sec_cat.lower(),
                        subdomain=sec_cat.lower(),
                        importance="medium",
                        priority=sec_prio,
                        weight=sec_weight,
                        criteria=_make_criteria(sec_key),
                        constraints=constraints,
                        category=sec_cat,  # type: ignore[arg-type]
                        source_text=clause,
                        source_span=(span_start, span_end),
                        classification_version=cls_version,
                    ))

    if not domain_records and not non_domain_records:
        fb_dom = primary_desc.domain_name or requirement.category or "general"
        fb_key = identity(canonical(objective), fb_dom, "workflow", "WORKFLOW")[:20]
        non_domain_records.append(Requirement(
            id=fb_key,
            title=objective[:72],
            description=objective[:400],
            domain=fb_dom,
            topic="workflow",
            subdomain="workflow",
            importance="medium",
            priority="required",
            weight=3,
            criteria=_make_criteria(fb_key),
            constraints=constraints,
            category="WORKFLOW",
            source_text=objective[:400],
            source_span=(0, min(len(objective), 400)),
            classification_version=cls_version,
        ))

    dedup_nd: list[Requirement] = []
    seen_nd: set[tuple[str, str]] = set()
    nd_dedup_count = 0
    for rec in non_domain_records:
        sig = (rec.category, canonical(rec.description))
        if sig in seen_nd:
            nd_dedup_count += 1
            continue
        seen_nd.add(sig)
        dedup_nd.append(rec)

    raw_count = len(domain_records) + len(non_domain_records)
    normalized_domain, dom_dedup_count, merged_count = _merge_requirements(domain_records)

    domain_ids_by_domain: dict[str, list[str]] = {}
    for rec in normalized_domain:
        domain_ids_by_domain.setdefault(rec.domain, []).append(rec.id)

    linked_domain: list[Requirement] = []
    for rec in normalized_domain:
        peers = tuple(pid for pid in domain_ids_by_domain.get(rec.domain, ()) if pid != rec.id)[:6]
        linked_domain.append(rec.model_copy(update={"related_ids": peers}))

    linked_non_domain: list[Requirement] = []
    for rec in dedup_nd:
        peers = tuple(domain_ids_by_domain.get(rec.domain, ()))[:6]
        linked_non_domain.append(rec.model_copy(update={"related_ids": peers}))

    batches = batch_requirements(linked_domain, max_per_batch=MAX_REQUIREMENTS_PER_BATCH) if linked_domain else []
    primary_batch = batches[0] if batches else ()

    category_counts: dict[str, int] = {"DOMAIN_KNOWLEDGE": len(linked_domain)}
    for rec in linked_non_domain:
        category_counts[rec.category] = category_counts.get(rec.category, 0) + 1

    norm_diag = {
        "correlation_id": corr,
        "raw_count": raw_count,
        "normalized_count": len(linked_domain) + len(linked_non_domain),
        "domain_knowledge_count": len(linked_domain),
        "non_domain_count": len(linked_non_domain),
        "category_counts": category_counts,
        "deduplicated_count": dom_dedup_count + nd_dedup_count,
        "merged_count": merged_count,
        "batch_count": len(batches),
        "primary_batch_count": len(primary_batch),
        "allowed_limit": MAX_REQUIREMENTS_PER_BATCH,
        "batches": [[r.id for r in b] for b in batches],
        "domain_validation": domain_validation.model_dump(mode="json"),
        "requirement_validation": req_validation.model_dump(mode="json"),
        "classification_version": cls_version,
        "primary_domain": primary_desc.domain_name,
        "normalization_result": "not_required" if not linked_domain else "batched" if len(batches) > 1 else "merged" if merged_count else "deduplicated" if (dom_dedup_count + nd_dedup_count) else "clean",
    }
    if diagnostics_out is not None:
        diagnostics_out.update(norm_diag)
    if events is not None:
        events.append(ExecutionEvent(
            task_id="learning", actor_id="rksa", event_type="context.requirements.normalized",
            message=(
                f"Extracted {len(linked_domain)} DOMAIN_KNOWLEDGE and {len(linked_non_domain)} non-domain "
                f"atomic requirements from {raw_count} raw items ({len(batches)} batch(es))"
            ),
            metadata=norm_diag,
        ))

    spec_domains = tuple(sorted({row.domain for row in linked_domain})) or (
        (primary_desc.domain_name,) if primary_desc.domain_name else ((requirement.category,) if requirement.category else ("general",))
    )
    # Sync domain_knowledge_required flag inside intent_analysis with actual frozen domain requirements
    intent_dict["domain_knowledge_required"] = any(row.is_required for row in linked_domain)
    return Specification(
        objective=objective,
        version=2,
        extraction_revision=2,
        requirements=tuple(linked_domain),
        non_domain_requirements=tuple(linked_non_domain[:48]),
        max_agents=requirement.max_agents,
        domains=spec_domains,
        constraints=constraints,
        assumptions=tuple(private_text(value, 300) for value in [*requirement.assumptions, *requirement.unresolved]),
        intent_analysis=intent_dict,
        domain_descriptors=all_descriptors,
        classification_version=cls_version,
    )

