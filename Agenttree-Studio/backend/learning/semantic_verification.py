"""Structured learning verdicts and a scoped, bounded verifier cache."""

from bisect import bisect_right
from collections import OrderedDict
import re
from threading import Lock
from time import monotonic
from typing import Literal

from pydantic import Field, model_validator

from backend.learning.contracts import Contract
from backend.learning.rksa import canonical, identity

POLICY_VERSION = "akaa-hybrid/4.1"
VERIFIER_PASSAGE_CHARS = 3200
DOMAIN_CAPABILITY_RUBRIC = (
    "For DOMAIN_KNOWLEDGE criteria (applicability, capability, or verification), evaluate substantive technical "
    "entailment rather than requiring self-referential meta-words like 'authoritative standard' or AI agent role names. "
    "An applicability criterion is supported when the passage states domain scope, definitions, design principles, "
    "or regulatory/technical guidance for the requested topic. "
    "A capability criterion is supported when the passage describes concrete technical methods, design parameters, "
    "sizing/calculation rules, measurable indicators, measurement procedure, or operational procedures for the requested topic. "
    "A verification criterion is supported when the passage describes measurement, testing, inspection, maintenance, "
    "quality limits, or performance evaluation methods for the requested topic. "
    "Publisher reputation and generic topic mentions without concrete technical substance are NOT evidence; "
    "require an exact supporting passage and preserve any specific numerical or scope conditions in the criterion."
)
_PASSAGE_BOUNDARY = re.compile(r"(?<=[.!?。！？])\s+|\n+")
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
        fields["verdict"] = {"supported": "SUPPORTS", "partial": "PARTIALLY_SUPPORTS", "contradiction": "CONTRADICTS"}.get(previous, previous)
        fields["reason"] = fields.pop("rationale", "")
        return fields

    @property
    def disposition(self):
        return {"SUPPORTS": "supported", "PARTIALLY_SUPPORTS": "partial", "CONTRADICTS": "contradiction"}.get(self.verdict, "rejected")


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
                                **({"category": req["category"], "criterion_kind": criterion["kind"]}
                                   if "category" in req and "kind" in criterion else {}),
                                "check": ["relation", *critical_facets],
                                "passage_spans": {str(index): span for index, span in enumerate(spans, 1)}})
                mapping.append((req["id"], criterion["id"], row["id"], frozenset(["relation", *critical_facets]), spans))
    return {"targets": targets}, mapping


def compact_atomic_payload(targets: list[dict], *, direct: bool = False) -> dict:
    """Deduplicate identical passage_spans into a top-level shared `passages` map.

    When one 3,200-char source is evaluated against 6-21 requirement criteria,
    repeating passage_spans per target inflates the prompt from ~5 KB to 48-67 KB
    and triggers context/token-budget rejection on local models.
    """
    passages: dict[str, dict[str, str]] = {}
    key_to_pid: dict[tuple[tuple[str, str], ...], str] = {}
    compact_targets: list[dict] = []
    for row in targets:
        spans = row.get("passage_spans")
        item = {k: v for k, v in row.items() if k != "passage_spans" and (not direct or k != "check")}
        if isinstance(spans, dict):
            sig = tuple((str(k), str(v)) for k, v in spans.items())
            pid = key_to_pid.get(sig)
            if pid is None:
                pid = f"P{len(passages) + 1}"
                key_to_pid[sig] = pid
                passages[pid] = spans
            item["passage"] = pid
        compact_targets.append(item)
    return {"passages": passages, "targets": compact_targets}


def quote_spans(passage):
    spans = []
    # Split on chunk seams ("\n\n") first so a verbatim span never bridges
    # across two non-adjacent query-focused excerpts from a long document.
    for block in re.split(r"\n{2,}", passage.strip()):
        segment = block.strip()
        while len(segment) > 280:
            # Join neighboring short sentences into a verbatim span. With at
            # least 200 characters per full span, 16 span IDs cover the excerpt.
            endings = [m.start() for m in _PASSAGE_BOUNDARY.finditer(segment[:281]) if m.start() >= 200]
            split = endings[-1] if endings else segment.rfind(" ", 200, 281)
            split = split if split >= 200 else 280
            spans.append(segment[:split].strip())
            segment = segment[split:].lstrip()
        if segment:
            spans.append(segment)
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
        if not quote and verdict in {"SUPPORTS", "PARTIALLY_SUPPORTS", "CONTRADICTS"}:
            verdict = "UNVERIFIED"
            diagnostics["invalid_span_reference"] = diagnostics.get("invalid_span_reference", 0) + 1
        claims.append(SemanticClaim(requirement_id=req_id, criterion_id=criterion_id, evidence_id=evidence_id,
                                    verdict=verdict, quote=quote, reason=assessment.reason))
    if not claims and not diagnostics.get("errors"):
        diagnostics["errors"] = ["empty_assessments"]
    return SemanticVerification(claims=claims, diagnostics=diagnostics)


_PASSAGE_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "into", "over",
    "under", "must", "can", "use", "using", "all", "any", "not", "our", "your", "their", "its",
    "have", "has", "had", "will", "should", "may", "such", "also", "been", "being", "than",
    "authoritative", "standards", "standard", "guidelines", "guideline", "framework", "frameworks",
    "requirement", "requirements", "criteria", "criterion", "methodology", "objective", "defining",
})

_TOC_LEADER_RE = re.compile(r"\.{4,}|(?:^|\n)\s*(?:table\s+of\s+contents|contents|acknowledgements?|preface|bibliography|references|copyright|all\s+rights\s+reserved|isbn\b)", re.I)
_REF_LINE_RE = re.compile(r"\bet\s+al\.|\(\s*(?:19|20)\d{2}[a-z]?\s*\)|doi:\s*10\.", re.I)


def _split_chunks(text: str, target_chars: int = 720, max_chars: int = 860) -> list[str]:
    """Split extracted HTML/PDF text into verbatim contiguous chunks (~600-860 chars)."""
    raw_blocks = [blk.strip() for blk in re.split(r"\n{2,}", text.strip()) if blk.strip()]
    if len(raw_blocks) == 1 and "\n" in raw_blocks[0]:
        raw_blocks = [ln.strip() for ln in raw_blocks[0].splitlines() if ln.strip()]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush():
        nonlocal current, current_len
        if current:
            chunks.append("\n".join(current).strip())
            current = []
            current_len = 0

    for blk in raw_blocks:
        if len(blk) > max_chars:
            flush()
            rest = blk
            while len(rest) > max_chars:
                endings = [m.start() for m in _PASSAGE_BOUNDARY.finditer(rest[:max_chars + 1]) if m.start() >= target_chars // 2]
                cut = endings[-1] if endings else rest.rfind(" ", target_chars // 2, max_chars + 1)
                cut = cut if cut >= target_chars // 2 else max_chars
                part = rest[:cut].strip()
                if part:
                    chunks.append(part)
                rest = rest[cut:].lstrip()
            if rest:
                chunks.append(rest)
            continue
        if current and current_len + len(blk) + 1 > max_chars:
            flush()
        current.append(blk)
        current_len += len(blk) + 1
        if current_len >= target_chars:
            flush()
    flush()
    return chunks


def _is_boilerplate_chunk(chunk: str) -> bool:
    if _TOC_LEADER_RE.search(chunk):
        return True
    lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
    if len(lines) >= 4:
        page_num_lines = sum(1 for ln in lines if re.search(r"\b\d{1,4}\s*$", ln) and len(ln) < 90)
        if page_num_lines / len(lines) >= 0.45:
            return True
    if len(_REF_LINE_RE.findall(chunk)) >= 4:
        return True
    return False


def _term_coverage(text: str, terms: set[str], term_stems: set[str]) -> tuple[int, int]:
    words = re.findall(r"[^\W_]{3,}", canonical(text))
    word_set = set(words)
    distinct_exact = len(terms & word_set)
    distinct_stem = len(term_stems & {w[:5] for w in word_set})
    return distinct_exact, distinct_stem


def _chunk_score(chunk: str, terms: set[str], term_stems: set[str]) -> float:
    words = re.findall(r"[^\W_]{3,}", canonical(chunk))
    if len(words) < 8:
        return -5.0
    word_set = set(words)
    distinct_exact = len(terms & word_set)
    distinct_stem = len(term_stems & {w[:5] for w in word_set})
    tf = sum(min(3, words.count(tok)) for tok in (terms & word_set))
    score = distinct_exact * 3.0 + distinct_stem * 1.2 + tf * 0.6

    # Strongly penalize cover pages, TOCs, copyright boilerplate, and reference lists so
    # actual technical guideline sections in the body of a PDF/HTML win.
    toc_hits = len(_TOC_LEADER_RE.findall(chunk))
    if toc_hits:
        score -= 14.0 + 4.5 * min(3, toc_hits)
    lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
    if len(lines) >= 4:
        page_num_lines = sum(1 for ln in lines if re.search(r"\b\d{1,4}\s*$", ln) and len(ln) < 90)
        if page_num_lines / len(lines) >= 0.45:
            score -= 18.0
    ref_hits = len(_REF_LINE_RE.findall(chunk))
    if ref_hits >= 4:
        score -= 14.0
    # Slight bonus for substantive prose sentences
    sentences = len(re.findall(r"[.!?。！？](?:\s|$)", chunk))
    if sentences >= 2 and not _is_boilerplate_chunk(chunk):
        score += min(2.0, sentences * 0.4)
    return score


def _best_contiguous_window(text: str, terms: set[str], term_stems: set[str], limit: int) -> str:
    boundaries = list(_PASSAGE_BOUNDARY.finditer(text))
    endings = [match.start() for match in boundaries] + [len(text)]
    starts = [0, *(match.end() for match in boundaries)]
    stride = max(1, limit // 2)
    interior = []
    for start, end in zip(starts, endings):
        if end - start > limit:
            for offset in range(start + stride, end, stride):
                space = text.rfind(" ", max(start, offset - 80), offset + 1)
                interior.append(space + 1 if space >= 0 else offset)

    def window(start: int) -> str:
        cap = min(start + limit, len(text))
        end = endings[bisect_right(endings, cap) - 1]
        if end - start < limit * 0.8 and cap < len(text):
            space = text.rfind(" ", start + int(limit * 0.8), cap + 1)
            end = space if space >= 0 else cap
        return text[start:end].strip()

    return max(
        (window(start) for start in (*starts, *interior)),
        key=lambda passage: (_chunk_score(passage, terms, term_stems), len(passage)),
    )


def select_passage(text, criterion_text, limit=VERIFIER_PASSAGE_CHARS):
    """Select query-focused verbatim window or stitched top chunks (up to `limit` chars) from HTML or PDF text."""
    if not text:
        return ""
    if len(text) <= limit:
        return text
    stripped = text.strip()
    if len(stripped) <= limit:
        return text
    raw_terms = set(re.findall(r"[^\W_]{3,}", canonical(criterion_text)))
    terms = raw_terms - _PASSAGE_STOPWORDS or raw_terms
    term_stems = {tok[:5] for tok in terms if len(tok) >= 4}

    best_contiguous = _best_contiguous_window(stripped, terms, term_stems, limit)
    chunks = _split_chunks(stripped)
    if len(chunks) <= 1:
        return best_contiguous

    scored = [
        (idx, _chunk_score(chunk, terms, term_stems), _is_boilerplate_chunk(chunk), chunk)
        for idx, chunk in enumerate(chunks)
    ]
    substantive = [row for row in scored if not row[2] and row[1] > 0.0]
    if not substantive:
        return best_contiguous

    substantive.sort(key=lambda row: (-row[1], row[0]))
    top_score = substantive[0][1]
    min_keep = max(2.5, top_score * 0.30) if top_score >= 6.0 else 0.5
    picked: list[tuple[int, str]] = []
    used = 0
    for idx, score, _bp, chunk in substantive:
        if picked and score < min_keep:
            continue
        sep = 2 if picked else 0
        if used + sep + len(chunk) <= limit:
            picked.append((idx, chunk))
            used += sep + len(chunk)
        elif not picked:
            picked.append((idx, chunk[:limit].strip()))
            used = len(picked[0][1])
            break

    picked.sort(key=lambda row: row[0])
    stitched = "\n\n".join(chunk for _, chunk in picked)

    # Prefer stitched multi-chunk selection when a multi-section document ("\n\n" breaks) has
    # dispersed matching sections (recovering >= 2 additional distinct query terms over any single
    # contiguous window) OR when the best contiguous window still touches boilerplate (TOC/cover/refs).
    cont_exact, cont_stem = _term_coverage(best_contiguous, terms, term_stems)
    stitch_exact, stitch_stem = _term_coverage(stitched, terms, term_stems)
    has_sections = "\n\n" in stripped
    if _is_boilerplate_chunk(best_contiguous) or (
        has_sections and (stitch_exact >= cont_exact + 2 or stitch_stem >= cont_stem + 2)
    ):
        return stitched
    return best_contiguous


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
