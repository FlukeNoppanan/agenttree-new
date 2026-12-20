"""Structured learning verdicts and a scoped, bounded verifier cache."""

from collections import OrderedDict
import re
from threading import Lock
from time import monotonic
from typing import Literal

from pydantic import Field, model_validator

from backend.learning.contracts import Contract
from backend.learning.rksa import canonical, identity

POLICY_VERSION = "akaa-hybrid/4.1"
Verdict = Literal["SUPPORTS", "PARTIALLY_SUPPORTS", "CONTRADICTS", "IRRELEVANT", "INSUFFICIENT", "UNVERIFIED"]
Focus = Literal["relation", "direction", "quantity", "negation", "condition", "scope", "time", "exception"]
_FACETS = {
    "direction": re.compile(r"\b(order(?:ed|ing)?|sequence|direction|upstream|downstream)\b|ลำดับ|ทิศทาง", re.I),
    "quantity": re.compile(r"\d|\b(two|three|minimum|maximum|average|percent)\b|สอง|สาม|ร้อยละ|ค่าเฉลี่ย", re.I),
    "negation": re.compile(r"\b(never|cannot|must not|does not|prohibited)\b|ห้าม|ไม่ได้|ต้องไม่", re.I),
    "condition": re.compile(r"\b(only if|only after|provided that|precondition|even when)\b|เฉพาะเมื่อ|ก็ต่อเมื่อ|แม้เมื่อ", re.I),
    "exception": re.compile(r"\b(except|unless|exception)\b|ยกเว้น|เว้นแต่", re.I),
}
_CONDITION_BOUNDARY = re.compile(r"\b(?:if|when|provided|after|before|while|unless|except)\b|เฉพาะเมื่อ|ก่อน|หลัง|เมื่อ|ยกเว้น", re.I)
_COMPOUND = re.compile(r"\b(?:and|or|both|each|either)\b|และ|พร้อมทั้ง|หรือ", re.I)
_SCOPE = re.compile(r"\b(?:exact|independent|unchanged|only|until|current|every|without|despite)\b|เท่านั้น|ฉบับเดียวกัน|อิสระ|ปัจจุบัน", re.I)


class SemanticClaim(Contract):
    requirement_id: str = Field(max_length=50)
    criterion_id: str = Field(max_length=80)
    evidence_id: str = Field(max_length=100)
    verdict: Verdict
    quote: str = Field(default="", max_length=280)
    reason: str = Field(max_length=220)
    missing_information: list[str] = Field(default_factory=list, max_length=4)

    @model_validator(mode="before")
    @classmethod
    def read_previous_verdict(cls, value):
        if not isinstance(value, dict) or "verdict" in value or "disposition" not in value:
            return value
        fields = dict(value)
        previous = fields.pop("disposition")
        fields["verdict"] = {"supported": "SUPPORTS", "contradiction": "CONTRADICTS"}.get(previous, previous)
        fields["reason"] = fields.pop("rationale", "")
        return fields

    @property
    def disposition(self):
        return {"SUPPORTS": "supported", "CONTRADICTS": "contradiction"}.get(self.verdict, "rejected")


class SemanticVerification(Contract):
    claims: list[SemanticClaim] = Field(default_factory=list, max_length=48)
    diagnostics: dict = Field(default_factory=dict, exclude=True)


class AtomicFinding(Contract):
    focus: Focus
    claim: str = Field(min_length=4, max_length=150)
    relation: Literal["entails", "contradicts", "unknown"]


class DirectCriterionAssessment(Contract):
    ref: int = Field(ge=1, le=48, strict=True)
    verdict: Verdict
    span: int | None = Field(ge=1, le=16, strict=True)
    reason: str = Field(min_length=1, max_length=160)


class CriterionAssessment(DirectCriterionAssessment):
    checks: list[AtomicFinding] = Field(max_length=8)


class AtomicVerification(Contract):
    assessments: list[CriterionAssessment] = Field(max_length=48)


class DirectVerification(Contract):
    assessments: list[DirectCriterionAssessment] = Field(max_length=48)


def verification_route(criterion, passage, *, critical=False):
    """Use phrasing only to route verification. Approval remains semantic."""
    facets = {name for name, pattern in _FACETS.items() if pattern.search(criterion)}
    conditions = len(_CONDITION_BOUNDARY.findall(criterion))
    compound = bool(_COMPOUND.search(criterion))
    qualifiers = len(_SCOPE.findall(criterion))
    evidence_scope = bool(_SCOPE.search(passage) or _FACETS["exception"].search(passage))
    complex_claim = (conditions >= 2 or len(facets) >= 2 or
                     (compound and (conditions or qualifiers)) or qualifiers >= 2 or
                     (critical and ("exception" in facets or (qualifiers and evidence_scope))))
    return "claim" if complex_claim else "direct"


def atomic_request(dataset):
    # Long IDs go only to the backend. The model receives one short reference
    # per allowed criterion/evidence pair and cannot invent a new mapping.
    evidence = [(row, quote_spans(row["excerpt"])) for row in dataset["evidence"]]
    targets = []
    mapping = []
    for req in dataset["requirements"]:
        for criterion in req["criteria"]:
            critical_facets = [facet for facet, pattern in _FACETS.items() if pattern.search(criterion["test"])]
            for row, spans in evidence:
                if req["id"] not in row["requirement_ids"]:
                    continue
                if len(mapping) >= 48:
                    return {"targets": targets}, mapping
                targets.append({"ref": len(mapping) + 1, "claim_to_check": criterion["test"],
                                **({"context": req["context"]} if req["context"] != criterion["test"] else {}),
                                "check": ["relation", *critical_facets],
                                "passage_spans": {str(index): span for index, span in enumerate(spans, 1)}})
                mapping.append((req["id"], criterion["id"], row["id"], frozenset(["relation", *critical_facets]), spans))
    return {"targets": targets}, mapping


def quote_spans(passage):
    spans = [passage.strip()] if len(passage.strip()) <= 280 and passage.strip() else []
    for section in re.split(r"(?<=[.!?])\s+|\n", passage):
        while len(section) > 280:
            split = max(section.rfind(" ", 200, 281), 220)
            spans.append(section[:split].strip())
            section = section[split:].lstrip()
        if section.strip():
            spans.append(section.strip())
    return list(dict.fromkeys(spans))[:16]


def grounded_assessments(result, mapping, diagnostics):
    claims = []
    by_ref = {}
    repeats = set()
    for assessment in result.assessments if result else ():
        if not 1 <= assessment.ref <= len(mapping):
            diagnostics["unknown_references"] = diagnostics.get("unknown_references", 0) + 1
        elif assessment.ref in by_ref:
            repeats.add(assessment.ref)
        else:
            by_ref[assessment.ref] = assessment
    diagnostics["missing_assessments"] = len(mapping) - len(by_ref)
    diagnostics["duplicate_assessments"] = len(repeats)
    for ref, assessment in by_ref.items():
        if ref in repeats:
            continue
        req_id, criterion_id, evidence_id, required, spans = mapping[ref-1]
        verdict = assessment.verdict
        if isinstance(assessment, CriterionAssessment):
            checks = assessment.checks
            entailed = {row.focus for row in checks if row.relation == "entails" and row.claim.strip()}
            conflicting = any(row.relation == "contradicts" and row.claim.strip() for row in checks)
            if (verdict == "CONTRADICTS" and not conflicting) or (verdict == "SUPPORTS" and (
                    not required <= entailed or any(row.relation != "entails" for row in checks))):
                verdict = "UNVERIFIED"
                diagnostics["incomplete_atomic_checks"] = diagnostics.get("incomplete_atomic_checks", 0) + 1
        quote = spans[assessment.span-1] if assessment.span is not None and 1 <= assessment.span <= len(spans) else ""
        if not quote and verdict in {"SUPPORTS", "CONTRADICTS"}:
            verdict = "UNVERIFIED"
            diagnostics["invalid_span_reference"] = diagnostics.get("invalid_span_reference", 0) + 1
        claims.append(SemanticClaim(requirement_id=req_id, criterion_id=criterion_id, evidence_id=evidence_id,
                                    verdict=verdict, quote=quote, reason=assessment.reason))
    if not claims and not diagnostics.get("errors"):
        diagnostics["errors"] = ["empty_assessments"]
    return SemanticVerification(claims=claims, diagnostics=diagnostics)


def select_passage(text, criterion_text, limit=650):
    if len(text) <= limit:
        return text
    # Score contiguous windows. Preserve neighboring context and never
    # manufacture a quote by joining independently selected sentences.
    terms = set(re.findall(r"[^\W_]{3,}", canonical(criterion_text)))
    anchors = {0, *range(0, max(1, len(text) - limit + 1), limit // 2)}
    anchors.add(max(0, len(text) - limit))
    return max((text[start:start + limit] for start in sorted(anchors)),
               key=lambda window: len(terms & set(re.findall(r"[^\W_]{3,}", canonical(window)))))


_cache = OrderedDict()
_lock = Lock()
_LIMIT = 128
_TTL = 120.0


def cache_key(scope, model_generation, specification, policy, payload, evidence_digests):
    if not scope or not model_generation:
        return None
    return identity(POLICY_VERSION, scope, model_generation, specification, policy, payload, evidence_digests)


def cached_verdict(key):
    if key is None:
        return None
    with _lock:
        entry = _cache.pop(key, None)
        if entry and entry[0] > monotonic():
            _cache[key] = entry
            return entry[1].model_copy(deep=True)
    return None


def remember_verdict(key, verdict):
    # A timeout or abstention must be allowed another fresh attempt.
    if key is None or not verdict or not verdict.claims or all(row.verdict == "UNVERIFIED" for row in verdict.claims):
        return
    with _lock:
        _cache[key] = (monotonic() + _TTL, verdict.model_copy(deep=True))
        _cache.move_to_end(key)
        while len(_cache) > _LIMIT:
            _cache.popitem(last=False)
