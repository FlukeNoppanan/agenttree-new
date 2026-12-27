"""AKAA inside the existing Studio Architect job and research budget."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import inspect
import re
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from agenttree.core.external_calls import ExternalCallCapacityError
from math import sqrt
from sqlalchemy import func, select

from backend.learning import knowledge, local_reranker, native_retrieval
from backend.learning.contracts import LearningEvidence, LearningRecommendation, ResearchEvidence, RetrievalThresholds, WORKSPACE_EVIDENCE_LIMIT
from backend.learning.requirements import FACETS, TOPICS, facets, private_text
from backend.learning.research import (
    ResearchDiagnostics, SearXNG, public_url, search_provider_display_name, useful_source_text,
)
from backend.learning.adaptive_research import _QUERY_STOPWORDS
from backend.learning.retrieval import PARTIAL_FACET_THRESHOLD, PARTIAL_THRESHOLD, assess_cases, embedding_input, tokens
from backend.learning.store import policy as learning_policy, visible_cases
from backend.models.auth import User
from backend.services.auth_service import AuthService
from backend.learning.rksa import ALGORITHM, Mapping, Specification, canonical, evaluate, freeze, identity
from backend.learning.semantic_verification import (
    POLICY_VERSION, SemanticClaim, SemanticVerification, cache_key, cached_verdict, remember_verdict,
)
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase
from backend.models.knowledge import KnowledgeAudit, KnowledgeItem, KnowledgePattern
from backend.services.errors import RunRequestError

_ROLE = re.compile(r"\b(agent|analyst|specialist|editor|translator|architect|engineer|role|workflow|manager|assign|responsibilit\w*)\b|ผู้เชี่ยวชาญ|บทบาท|หน้าที่|มอบหมาย", re.I)
_REVIEW = re.compile(r"\b(review\w*|validat\w*|test\w*|audit\w*|verif\w*|check\w*|assess\w*)\b|ตรวจ|ทดสอบ|ประเมิน|ทบทวน", re.I)
_OFFLINE = re.compile(r"\boffline\b|without internet|no external|ออฟไลน์|ไม่มีอินเทอร์เน็ต|ห้าม.*ภายนอก", re.I)
_REQUIRES_ONLINE = re.compile(r"(?:requires?|must use|depends on) (?:an? )?(?:the )?(?:internet|cloud|online|external)", re.I)
_VERSION = re.compile(r"\b(?:version\s+|v)(\d+(?:\.\d+){0,3})\b", re.I)
_CAPACITY = re.compile(r"\b([0-9]{2,7})\s*(?:users|employees|students|devices)\b|([0-9]{2,7})\s*(?:คน|เครื่อง)", re.I)
_EVIDENCE_LIMIT = 24
_MAX_VERIFIER_CALLS = 16
_VERIFIER_GENERIC_TERMS = frozenset({
    "standard", "standards", "criteria", "criterion", "method", "methods", "methodology",
    "level", "levels", "risk", "risks", "validation", "measurement", "measurements",
    "assessment", "context", "definition", "compliance", "integration", "calculation",
    "threshold", "thresholds", "guideline", "guidelines", "indicator", "indicators",
    "specific", "historical", "based", "model", "models", "algorithm", "algorithms",
    "sensor", "sensors", "network", "safety", "quality", "health", "impact", "impacts",
    "report", "check", "monitor", "control", "warning", "alert", "urban", "area", "areas",
    "general", "public", "national", "international", "global", "local", "regional",
    "practice", "practices", "procedure", "procedures", "parameter", "parameters",
    "requirement", "requirements", "index", "indices", "category", "categories",
    "limit", "limits", "range", "ranges", "factor", "factors", "value", "values",
})


@dataclass(frozen=True)
class Evidence:
    id: str
    kind: str
    domain: str
    topic: str
    text: str
    verified_at: datetime | str
    source: object = None
    reason: str | None = None
    statement: str = ""
    version: str | None = None
    semantic_by_requirement: dict[str, float] = field(default_factory=dict)
    compatible_domains: frozenset[str] = frozenset()


_CONCEPT_STOPWORDS = frozenset({
    "and", "the", "for", "with", "from", "that", "this", "are", "was", "were", "into", "over",
    "under", "must", "can", "use", "using", "all", "any", "not", "our", "your", "their",
    "design", "system", "team", "plan", "planning", "review", "quality", "guide", "guidelines",
    "best", "practices", "official", "enterprise", "architecture", "management", "assurance",
    "service", "services", "process", "improvement", "reference", "application", "data",
    "analysis", "monitoring", "monitoring", "system", "research", "study", "framework",
})

_IT_INFRA_CONTAMINATION_RE = re.compile(
    r"\b(?:azure\s+(?:firewall|networking|monitor|expressroute|bastion|virtual\s+network)|"
    r"hub-and-spoke\s+topology|network\s+watcher|bgp\s+routing|inter-?vlan|cisco\s+ios|"
    r"juniper\s+junos|fortigate|palo\s+alto\s+firewall|kubernetes\s+cluster|vpc\s+peering|"
    r"subnet\s+mask|dhcp\s+scope|dns\s+zone|active\s+directory|server\s+infrastructure)\b",
    re.I,
)


_RPG_DESIGN_SIGNAL = re.compile(
    r"\b(?:rpg|role[- ]playing games?|open[- ]world|game design|game development|"
    r"gameplay|quest(?:s|lines?)?|world[- ]building|player progression|game mechanics)\b|"
    r"เกมอาร์พีจี|ออกแบบเกม|พัฒนาเกม|ระบบภารกิจ|กลไกเกม",
    re.I,
)


def _requires_rpg_design(req) -> bool:
    return (getattr(req, "domain", "") == "rpg_open"
            or bool(re.search(r"\b(?:role[- ]playing|open[- ]world)\b", getattr(req, "domain", "").replace("_", "-"))))


def _requirement_concept_tokens(req) -> set[str]:
    """Expand requirement tokens across open-domain concepts, required knowledge, and bilingual domain aliases."""
    out = set(tokens(req.description))
    title = getattr(req, "title", "")
    if title:
        out.update(tokens(title))
    if req.domain:
        out.update(tokens(req.domain.replace("_", " ")))
    subdomain = getattr(req, "subdomain", "") or req.topic
    if subdomain:
        out.update(tokens(subdomain.replace("_", " ")))
    for phrase in getattr(req, "search_concepts", ()) or ():
        out.update(tokens(str(phrase)))
    for phrase in getattr(req, "required_knowledge", ()) or ():
        out.update(tokens(str(phrase)))
    topic_info = TOPICS.get(req.domain)
    if topic_info:
        out.update(tokens(topic_info[0]))
        for term in topic_info[1]:
            out.update(tokens(term))
    facet_info = FACETS.get(req.domain, {}).get(req.topic)
    if facet_info:
        out.update(tokens(facet_info[0]))
        for term in facet_info[1]:
            out.update(tokens(term))
    return {tok for tok in out if tok not in _CONCEPT_STOPWORDS and tok not in _QUERY_STOPWORDS and len(tok) >= 2}


def _off_domain_reason(req, item) -> str | None:
    """Detect cross-domain contamination (e.g., Azure Networking docs evaluated against Mangrove Ecology)."""
    req_dom = (getattr(req, "domain", "") or "").casefold()
    item_dom = (getattr(item, "domain", "") or "").casefold()
    excluded = [str(e).casefold() for e in (getattr(req, "excluded_contexts", ()) or ())]
    if item_dom and item_dom in excluded:
        return f"excluded_domain:{item_dom}"
    if item.kind == "knowledge":
        labels = tokens(f"{item_dom} {item.topic}")
        for context in excluded:
            if (terms := tokens(context)) and terms <= labels:
                return f"excluded_context_match:{context}"

    text = str(getattr(item, "text", "") or "")
    title = ""
    url = ""
    src = getattr(item, "source", None)
    if item.kind == "source" and src is not None:
        title = str(getattr(src, "title", "") or "")
        url = str(getattr(src, "url", "") or "")
    elif item.kind == "knowledge" and isinstance(src, list) and src and isinstance(src[0], dict):
        title = str(src[0].get("title") or "")
        url = str(src[0].get("url") or "")
    combined = f"{title} {url} {text}"

    if item.kind in {"source", "knowledge"} and _requires_rpg_design(req) and not _RPG_DESIGN_SIGNAL.search(text):
        return "off_domain_missing_rpg_context"

    is_it_req = req_dom in {"network", "enterprise_network", "software", "cybersecurity"}
    if not is_it_req and _IT_INFRA_CONTAMINATION_RE.search(combined):
        return "off_domain_it_network_source"

    # Check explicit excluded_context phrase hits ONLY when the document's primary title/URL
    # clearly targets the excluded context AND it lacks positive alignment with the target domain
    # (or when body hits the excluded context with zero positive domain overlap). Never reject
    # authoritative target-domain standards (e.g. EPA Effluent Guidelines or ASHRAE 62.1) merely
    # because a sibling topic appears in body prose, navigation, or footer text.
    req_specific = _requirement_concept_tokens(req) - _VERIFIER_GENERIC_TERMS
    if not req_specific:
        req_specific = _requirement_concept_tokens(req)
    title_url_toks = tokens(f"{title} {url}")
    body_toks = tokens(text)
    title_url_domain_hits = len(req_specific & title_url_toks)
    body_domain_hits = len(req_specific & body_toks)
    has_positive_domain_alignment = (title_url_domain_hits >= 1) or (body_domain_hits >= 2)
    all_toks = title_url_toks | body_toks
    for ex in excluded:
        ex_toks = {t for t in tokens(ex.replace("_", " ")) if len(t) >= 4 and t not in _CONCEPT_STOPWORDS}
        if len(ex_toks) < 2:
            continue
        if (ex_toks <= title_url_toks and title_url_domain_hits == 0) or (
            not has_positive_domain_alignment and ex_toks <= all_toks
        ):
            return f"excluded_context_match:{ex}"
    return None


def _knowledge_compatibility(req, item):
    if _off_domain_reason(req, item):
        return 0.0
    content_hits = len(_requirement_concept_tokens(req) & tokens(item.text))
    cosine = item.semantic_by_requirement.get(req.id, 0.0)
    if req.domain == item.domain and content_hits:
        return 1.0
    req_labels = tokens(f"{req.domain} {req.topic} {req.subdomain}") - _CONCEPT_STOPWORDS - _QUERY_STOPWORDS
    stored_labels = tokens(f"{item.domain} {item.topic}") - _CONCEPT_STOPWORDS - _QUERY_STOPWORDS
    labels_overlap = len(req_labels & stored_labels)
    close_labels = labels_overlap >= 2 and labels_overlap / max(1, min(len(req_labels), len(stored_labels))) >= .66
    if (close_labels or req.id in item.compatible_domains) and (content_hits or cosine >= .70):
        return .90
    if content_hits >= 3 or cosine >= .86 or (content_hits >= 2 and cosine >= .70):
        return .82
    return 0.0


def _knowledge_verifier_relevant(req, item) -> bool:
    """Pre-filter internal knowledge:* items before consuming LLM Verifier budget."""
    if _off_domain_reason(req, item) is not None:
        return False
    req_toks = _requirement_concept_tokens(req)
    item_toks = tokens(item.text)
    shared = req_toks & item_toks
    specific_req = req_toks - _VERIFIER_GENERIC_TERMS
    specific_hits = len(specific_req & item_toks) if specific_req else len(shared)
    cosine = float(item.semantic_by_requirement.get(req.id, 0.0) or 0.0)

    req_labels = tokens(f"{req.domain} {req.topic} {req.subdomain}") - _CONCEPT_STOPWORDS - _QUERY_STOPWORDS
    stored_labels = tokens(f"{item.domain} {item.topic}") - _CONCEPT_STOPWORDS - _QUERY_STOPWORDS
    labels_overlap = len(req_labels & stored_labels)
    close_labels = labels_overlap >= 2 and labels_overlap / max(1, min(len(req_labels), len(stored_labels))) >= .66
    same_or_compatible = (req.domain == item.domain) or close_labels or (req.id in item.compatible_domains)

    if same_or_compatible:
        if cosine > 0.0:
            return cosine >= 0.55 or specific_hits >= 1
        return specific_hits >= 1 or len(shared) >= 2

    # Cross-domain stored knowledge must clear a strict semantic or domain-specific lexical bar
    if cosine > 0.0:
        return (cosine >= 0.72 and specific_hits >= 2) or (cosine >= 0.84 and specific_hits >= 1)
    if specific_req:
        min_hits = min(3, max(2, len(specific_req)))
        return specific_hits >= min_hits and (specific_hits / len(specific_req)) >= 0.15
    return len(shared) >= 3


def _is_related(req, item):
    if item.kind == "knowledge":
        if req.domain == item.domain and req.topic != req.domain and req.topic in FACETS.get(req.domain, {}):
            if req.topic != item.topic and req.topic not in facets(item.text, req.domain):
                return False
        return _knowledge_compatibility(req, item) > 0
    if _off_domain_reason(req, item) is not None:
        return False
    if req.domain != item.domain:
        if item.kind == "pattern":
            shared = _requirement_concept_tokens(req) & tokens(item.text)
            if len(shared) >= 3:
                return True
        return False
    if item.kind == "source":
        # External web pages inherit (req.domain, req.topic) from the search query,
        # so verify real concept overlap before accepting as related;
        # off-topic pages fall through to explicit INELIGIBLE/REJECTED accounting.
        if not (_requirement_concept_tokens(req) & tokens(item.text)):
            return False
    has_legacy_facet = req.domain in FACETS and req.topic in FACETS.get(req.domain, {})
    if has_legacy_facet and req.topic != req.domain:
        return req.topic == item.topic or req.topic in facets(item.text, req.domain)
    if item.kind != "experience":
        if not (_requirement_concept_tokens(req) & tokens(item.text)):
            return False
    return True


def _applicable(req, item):
    if item.reason:
        return item.reason
    off_reason = _off_domain_reason(req, item)
    if off_reason:
        return off_reason
    text, notes = item.statement or item.text, " ".join((req.description, *req.constraints))
    version = set(_VERSION.findall(notes))
    supported = set(_VERSION.findall(text))
    if _OFFLINE.search(notes) and _REQUIRES_ONLINE.search(text):
        return "incompatible_offline"
    if version and not version <= supported:
        return "incompatible_version"
    sizes = {int(a or b) for a, b in _CAPACITY.findall(req.description) if (a or b).isdigit()}
    sizes_from = {int(a or b) for a, b in _CAPACITY.findall(text) if (a or b).isdigit()}
    if sizes and sizes_from and item.kind != "pattern":
        # General technical guidelines without a hardcoded headcount apply across scales.
        # Only reject when the evidence explicitly targets a materially different capacity (>2x).
        max_req, max_ev = max(sizes), max(sizes_from)
        if max(max_req, max_ev) / max(1, min(max_req, max_ev)) > 2.0:
            return "incompatible_scale"
    if req.freshness_days is not None:
        if item.kind in {"experience", "pattern"} or utc_now() - knowledge.timestamp(item.verified_at) > timedelta(days=req.freshness_days):
            return "stale_or_no_current_reference"
    return None


def _criteria_signal(criterion, excerpt):
    if criterion.kind == "capability":
        return bool(_ROLE.search(excerpt))
    if criterion.kind == "verification":
        return bool(_REVIEW.search(excerpt))
    return len(tokens(excerpt)) >= 3


def _normalized_quote(text, quote):
    return len(quote.strip()) >= 16 and canonical(quote) in canonical(text)


def _quote_relevant(req, quote):
    if _requires_rpg_design(req) and not _RPG_DESIGN_SIGNAL.search(quote):
        return False
    if req.domain not in {"network", "enterprise_network", "software", "cybersecurity"} and _IT_INFRA_CONTAMINATION_RE.search(quote):
        return False
    has_legacy_facet = req.domain in FACETS and req.topic in FACETS.get(req.domain, {})
    if has_legacy_facet and req.topic != req.domain:
        return req.topic in facets(quote, req.domain)
    generic = {"team", "design", "verify", "review", "สร้าง", "ทีม", "ออกแบบ", "official", "guidelines"}
    overlap = (_requirement_concept_tokens(req) & tokens(quote)) - generic
    # Open-domain scientific/technical requirements with explicit search_concepts require >=2 concept tokens (or >=1 rare concept >=5 chars)
    if len(overlap) >= 2:
        return True
    if getattr(req, "search_concepts", ()) and any(len(tok) >= 5 for tok in overlap):
        return True
    return False


_STRICT_ISOLATION_RE = re.compile(
    r"\b(default[- ]deny|zero[- ]trust|must\s+(?:deny|block|prohibit|isolate|segment|restrict)|"
    r"never\s+allow|do\s+not\s+allow|forbid\w*|prohibit\w*|strict\s+isolation|block\s+all\s+inter[- ]vlan)\b|"
    r"ห้ามเชื่อมต่อโดยตรง|ปิดกั้นโดยค่าเริ่มต้น|ต้องแยกเครือข่าย",
    re.I,
)
_PERMISSIVE_OPEN_RE = re.compile(
    r"\b(allow\s+all\s+(?:inter[- ]vlan|traffic|access)|permit\s+(?:any\s+any|all\s+traffic)|"
    r"disable\s+(?:firewall|acl|segmentation)|no\s+firewall\s+needed|flat\s+unsegmented\s+network|"
    r"unrestricted\s+inter[- ]vlan)\b|"
    r"อนุญาตทุกทราฟฟิก|ปิดไฟร์วอลล์|ไม่ต้องแยก\s*vlan",
    re.I,
)


def _is_primary_reference(item) -> bool:
    if item.kind == "source":
        return getattr(item.source, "reliability", None) == "primary"
    if item.kind == "knowledge" and isinstance(item.source, list):
        return any(isinstance(src, dict) and src.get("reliability") == "primary" for src in item.source)
    return False


def _matching_quote(req, item, criterion):
    sentences = [
        " ".join(seg.split()).strip()[:280]
        for seg in re.split(r"(?<=[.!?])\s+|\n", item.statement or item.text)
        if seg.strip()
    ]
    for text in sentences:
        if not _normalized_quote(item.text, text) or not _criteria_signal(criterion, text):
            continue
        if _quote_relevant(req, text):
            return text
    # For authoritative primary technical/scientific reference sources (both live fetched & warm retained KnowledgeItems),
    # a relevant domain sentence with concrete technical/scientific methodology can substantiate criteria
    # when the semantic verifier is unavailable or times out.
    if _is_primary_reference(item):
        for text in sentences:
            if not _normalized_quote(item.text, text) or not _quote_relevant(req, text):
                continue
            if criterion.kind == "applicability":
                return text
            if criterion.kind == "capability" and (
                _ROLE.search(text)
                or re.search(
                    r"\b(configure|implement|design|segment|route|assign|policy|subnet|vlan|firewall|acl|dhcp|dns|architecture|protocol|rule|"
                    r"measure|analyz\w*|analys\w*|classif\w*|detect\w*|sensor|acoustic|imagery|remote\s+sensing|map\w*|fuse|fusion|model\w*|"
                    r"survey|sampl\w*|collect\w*|process\w*|monitor\w*|observ\w*|extract\w*|estimat\w*|index|indices|algorithm|pipeline)\b",
                    text,
                    re.I,
                )
            ):
                return text
            if criterion.kind == "verification" and (
                _REVIEW.search(text)
                or re.search(
                    r"\b(best practice|guideline|standard|compliance|security|prevent|restrict|isolate|monitor|troubleshoot|enforce|control|"
                    r"validat\w*|calibrat\w*|accuracy|precision|ground[- ]truth|benchmark|threshold|indicator|baseline|corroborat\w*|"
                    r"quality|evaluat\w*|assess\w*|uncertainty|confidence|reproduc\w*|peer[- ]review|seasonal|anomal\w*)\b",
                    text,
                    re.I,
                )
            ):
                return text
    return None


def _evidence_origin_key(item) -> str:
    if item.kind == "source" and item.source is not None:
        return urlsplit(getattr(item.source, "url", "") or "").hostname or item.id
    if item.kind == "knowledge" and isinstance(item.source, list) and item.source and isinstance(item.source[0], dict):
        return urlsplit(str(item.source[0].get("url") or "")).hostname or item.id
    return item.id


_NON_DIRECT_CONFLICT_RE = re.compile(
    r"\b(?:does\s+not\s+(?:mention|cover|address|specify|include|discuss|provide|cite|define)|"
    r"not\s+(?:mentioned|covered|addressed|specified|included|discussed|cited|defined)|"
    r"omits?|lacks?|no\s+(?:mention|information|guidance|reference)|"
    r"different\s+(?:topic|subject|pollutants?|scope|substances?|chemicals?)|"
    r"this\s+book\s+presents|for\s+each\s+substance,\s+the\s+chapter\s+covers|"
    r"selected\s+pollutants|outside\s+the\s+scope)\b",
    re.I,
)
_EXPLICIT_CONFLICT_CLAIM_RE = re.compile(
    r"\b(?:instead\s+of|rather\s+than|contrary\s+to|prohibits?|forbids?|cannot|must\s+not|"
    r"conflicts?\s+with|contradicts?|not\s+\d|specifies?\s+\d|requires?\s+\d|permits?\s+\d|"
    r"sets?\s+.*\d|limit\s+is\s+\d)\b",
    re.I,
)


def _is_direct_criterion_contradiction(req, criterion, quote: str, reason_text: str) -> bool:
    """Verify a CONTRADICTS verdict is a direct factual conflict on the SAME criterion
    rather than an off-topic overview or a document covering a different pollutant/subject."""
    q = (quote or "").strip()
    r = (reason_text or "").strip()
    if not q or not r:
        return False
    # Reject absence-of-coverage or generic book-overview quotes unless an explicit opposing factual claim exists
    if (_NON_DIRECT_CONFLICT_RE.search(r) or _NON_DIRECT_CONFLICT_RE.search(q)) and not _EXPLICIT_CONFLICT_CLAIM_RE.search(r):
        return False
    # Require direct lexical alignment with the specific criterion being tested (not just broad domain words)
    crit_specific = (
        tokens(criterion.description)
        - _CONCEPT_STOPWORDS
        - _QUERY_STOPWORDS
        - _VERIFIER_GENERIC_TERMS
    )
    if crit_specific:
        quote_toks = tokens(q)
        quote_stems = {t[:5] for t in quote_toks if len(t) >= 4}
        crit_stems = {t[:5] for t in crit_specific if len(t) >= 4}
        if not ((crit_specific & quote_toks) or (crit_stems & quote_stems)):
            return False
    return True


def _contradiction_grounded_in_brief(spec, req, criterion) -> bool:
    """Return True if the criterion reflects an explicit user-brief constraint/value rather than an LLM guess."""
    from backend.learning.open_domain import _has_ungrounded_guessed_numbers

    brief = getattr(spec, "objective", "") or ""
    if _has_ungrounded_guessed_numbers(criterion.description, brief):
        return False
    if getattr(spec, "version", 1) < 2:
        return True
    # Explicit user-stated numbers, versions, or strict prohibition/offline constraints in brief
    brief_nums = set(re.findall(r"\d+(?:\.\d+)?", brief))
    crit_nums = set(re.findall(r"\d+(?:\.\d+)?", criterion.description))
    if crit_nums and (crit_nums <= brief_nums):
        return True
    if _OFFLINE.search(brief) or _STRICT_ISOLATION_RE.search(brief):
        return True
    if _VERSION.search(brief) and _VERSION.search(criterion.description):
        return True
    if any(canonical(c) in canonical(criterion.description) for c in getattr(req, "constraints", ()) if len(c.strip()) >= 12):
        return True
    return False


def verify(spec, evidence, semantic=(), *, reviewed=(), require_semantic=False) -> list[Mapping]:
    """Validate claims against authorized rows, exact quotes and applicable conditions."""
    index = {item.id: item for item in evidence}
    claims = {}
    rejected = []
    owner = {criterion.id: req.id for req in spec.requirements for criterion in req.criteria}
    for row in semantic:
        req_id = row.requirement_id
        # Small local models (e.g. ollama/qwen3-fast-instruct) sometimes echo criterion_id ("<req_id>:<kind>")
        # into requirement_id; normalize deterministically ONLY when criterion_id matches its exact owner.
        if req_id == row.criterion_id and owner.get(row.criterion_id):
            req_id = owner[row.criterion_id]
        if row.evidence_id not in index or owner.get(row.criterion_id) != req_id:
            rejected.append(Mapping(requirement_id=row.requirement_id, criterion_id=row.criterion_id,
                evidence_id=row.evidence_id, disposition="rejected", reason="invalid_reference"))
            continue
        claims.setdefault((req_id, row.criterion_id, row.evidence_id), []).append(row)
    mappings = rejected
    for req in spec.requirements:
        for item in index.values():
            if not _is_related(req, item):
                continue
            base_reason = _applicable(req, item)
            if base_reason and not (base_reason == "incompatible_offline" and item.kind in {"source", "knowledge"}):
                for criterion in req.criteria:
                    for candidate in claims.get((req.id, criterion.id, item.id), ()):
                        if not _normalized_quote(item.text, candidate.quote):
                            mappings.append(Mapping(requirement_id=req.id, criterion_id=criterion.id,
                                evidence_id=item.id, disposition="rejected", reason="invalid_quote"))
                # Item-level rejection (e.g. provisional_experience, stale, archived, incompatible_scale)
                # applies once per (requirement, evidence) rather than repeating across all 3 criteria.
                first_criterion = req.criteria[0]
                mappings.append(Mapping(requirement_id=req.id, criterion_id=first_criterion.id,
                    evidence_id=item.id, disposition="rejected", reason=base_reason, quote=""))
                continue
            for criterion in req.criteria:
                reason = base_reason
                disposition = None
                quote = ""
                proposed = claims.get((req.id, criterion.id, item.id), ())
                for candidate in proposed:
                    if (candidate.quote or candidate.disposition != "rejected") and not _normalized_quote(item.text, candidate.quote):
                        mappings.append(Mapping(requirement_id=req.id, criterion_id=criterion.id,
                            evidence_id=item.id, disposition="rejected", reason="invalid_quote"))
                proposed = [row for row in proposed if _normalized_quote(item.text, row.quote)
                            or (row.disposition == "rejected" and not row.quote)]
                if reason == "incompatible_offline" and criterion.kind == "applicability" and item.kind in {"source", "knowledge"}:
                    disposition = "contradiction"
                elif reason:
                    disposition = "rejected"
                elif contradiction := next(
                    (
                        row for row in proposed
                        if row.disposition == "contradiction"
                        and _quote_relevant(req, row.quote)
                        and row.reason.strip()
                    ),
                    None,
                ):
                    # First confirm this is a direct factual conflict on the same criterion
                    # (not a book overview or a document about a different pollutant/topic).
                    if not _is_direct_criterion_contradiction(req, criterion, contradiction.quote, contradiction.reason):
                        disposition, quote, reason = "rejected", contradiction.quote, "non_direct_topic_conflict"
                    else:
                        this_origin = _evidence_origin_key(item)
                        other_verified_origins = set()
                        primary_support_origins = set()
                        for (other_rid, other_cid, other_eid), other_rows in claims.items():
                            if other_rid != req.id or other_cid != criterion.id or other_eid == item.id or other_eid not in index:
                                continue
                            other_item = index[other_eid]
                            other_origin = _evidence_origin_key(other_item)
                            if other_origin == this_origin:
                                continue
                            has_valid_support = any(
                                r.disposition == "supported"
                                and not r.missing_information
                                and r.reason.strip()
                                and _normalized_quote(other_item.text, r.quote)
                                and _quote_relevant(req, r.quote)
                                for r in other_rows
                            )
                            has_valid_conflict = any(
                                r.disposition == "contradiction"
                                and r.reason.strip()
                                and _normalized_quote(other_item.text, r.quote)
                                and _quote_relevant(req, r.quote)
                                and _is_direct_criterion_contradiction(req, criterion, r.quote, r.reason)
                                for r in other_rows
                            )
                            if has_valid_support or has_valid_conflict:
                                other_verified_origins.add(other_origin)
                            if has_valid_support and _is_primary_reference(other_item):
                                primary_support_origins.add(other_origin)
                        brief_grounded = _contradiction_grounded_in_brief(spec, req, criterion)
                        if primary_support_origins:
                            # When a primary source already supports this criterion, a single contradicting
                            # source must NOT zero out the requirement or block retention — only escalate
                            # when 2+ independent primary sources directly conflict on a user-brief constraint.
                            if brief_grounded and _is_primary_reference(item):
                                disposition, quote, reason = "contradiction", contradiction.quote, "verified_source_conflict"
                            else:
                                disposition, quote, reason = "rejected", contradiction.quote, "conflict_note_primary_supported"
                        elif brief_grounded or bool(other_verified_origins):
                            disposition, quote, reason = "contradiction", contradiction.quote, "verified_source_conflict"
                        else:
                            disposition, quote, reason = "rejected", contradiction.quote, "ungrounded_single_source_conflict"
                else:
                    # Evidence from validated Experience, prior Knowledge, or primary authoritative docs
                    # with an exact anchored quote can pass verification; unverified non-primary public
                    # sources still require structured semantic verification AND multi-origin corroboration.
                    support = next((row for row in proposed if row.disposition == "supported"
                                    and not row.missing_information and row.reason.strip()
                                    and _quote_relevant(req, row.quote)), None)
                    partial = next((row for row in proposed if row.disposition == "partial"
                                    and row.quote.strip() and row.reason.strip()
                                    and _quote_relevant(req, row.quote)), None)
                    if require_semantic and not support and not partial:
                        reason = "semantic_support_absent" if (req.id, item.id) in reviewed else "semantic_review_pending"
                        if proposed and proposed[0].disposition == "rejected":
                            reason = f"semantic_{proposed[0].verdict.lower()}"
                        mappings.append(Mapping(requirement_id=req.id, criterion_id=criterion.id, evidence_id=item.id,
                                                disposition="rejected", reason=reason))
                        continue
                    if not support and partial:
                        disposition = "partial"
                        quote = partial.quote
                        reason = "anchored_semantic_partial"
                    else:
                        allow_deterministic = item.kind != "source" or getattr(item.source, "reliability", None) in {"primary", "academic"}
                        quote = support.quote if support else (_matching_quote(req, item, criterion) if allow_deterministic else "")
                        if quote:
                            disposition = "supported"
                            reason = (
                                "anchored_semantic" if support
                                else "anchored_verified_source" if item.kind == "source"
                                else "anchored_fact"
                            )
                if disposition:
                    mappings.append(Mapping(requirement_id=req.id, criterion_id=criterion.id, evidence_id=item.id,
                        disposition=disposition, reason=reason or "no_support", quote=quote or ""))
                reason = _applicable(req, item)

        # Deterministic contradiction detection across opposing evidence polarity on the same requirement
        related_applicable = [
            item for item in index.values()
            if _is_related(req, item) and not _applicable(req, item) and item.kind in {"source", "knowledge", "experience"}
        ]
        strict_items = [item for item in related_applicable if _STRICT_ISOLATION_RE.search(item.statement or item.text)]
        open_items = [item for item in related_applicable if _PERMISSIVE_OPEN_RE.search(item.statement or item.text)]
        if strict_items and open_items:
            first_mandatory = next((c for c in req.criteria if c.mandatory), req.criteria[0])
            for conflicting in open_items:
                mappings.append(Mapping(
                    requirement_id=req.id,
                    criterion_id=first_mandatory.id,
                    evidence_id=conflicting.id,
                    disposition="contradiction",
                    reason="conflicting_evidence_polarity",
                    quote=" ".join((conflicting.statement or conflicting.text).split())[:220],
                ))

    public_origins = {}
    material = {(row.requirement_id, row.criterion_id) for row in mappings if row.disposition == "contradiction"}
    for row in mappings:
        item = index.get(row.evidence_id)
        if item and item.kind == "source" and row.disposition in {"supported", "partial"}:
            key = row.requirement_id, row.criterion_id
            public_origins.setdefault(key, {})[urlsplit(item.source.url).hostname] = item.source.content_hash
    return list(dict.fromkeys(
        Mapping(requirement_id=row.requirement_id, criterion_id=row.criterion_id, evidence_id=row.evidence_id,
                disposition="rejected", reason="uncorroborated_public_source")
        if row.disposition in {"supported", "partial"} and row.evidence_id in index and index[row.evidence_id].kind == "source"
        and index[row.evidence_id].source.reliability not in {"primary", "academic"}
        and len(set(public_origins[(row.requirement_id, row.criterion_id)].values())) < 2
        and (row.requirement_id, row.criterion_id) not in material else row
        for row in mappings))


def _experience_evidence(retrieval, requested_domain):
    records = []
    for match, row, _ in retrieval.matches:
        agents = row.blueprint.get("agents", [])
        # The title, summary and objectives describe intended work. Only the
        # validated team's actual role assignments can substantiate its design.
        facts = [
            f"{agent['role']} " + " ".join([
                *agent.get("capabilities", ()), *agent.get("responsibilities", ()), agent.get("review", ""),
            ])
            for agent in agents
        ]
        category = match.domain or requested_domain
        records.append(Evidence(f"experience:{row.id}:{category}", "experience", category, category, "\n".join(facts)[:1850],
            row.updated_at, reason=None if match.evidence == "validated" else "provisional_experience"))
    return records


def _pattern_evidence(patterns):
    return [Evidence("pattern:"+row.id, "pattern", row.domain, row.domain,
        "\n".join(f"{role} " + " ".join(capabilities) for role, capabilities in row.facts["roles"]), utc_now())
        for row in patterns]


def _knowledge_evidence(rows, sources, *, aliases=None, similarities=None):
    now = utc_now()
    result = []
    for row in rows:
        attributions = sources.get(row.id, [])
        # The text visible to the verifier comes from one source, never a
        # concatenation that could manufacture quotes across documents.
        passages = [(knowledge.retained_passage(source), index) for index, source in enumerate(attributions)]
        passage, index = max(passages, key=lambda value: len(value[0]), default=("", 0))
        if passage and index:
            attributions = [attributions[index], *attributions[:index], *attributions[index + 1:]]
        labels = {frozenset(tokens(value)) for value in (row.domain, row.topic)}
        compatible = frozenset(req_id for req_id, names in (aliases or {}).items() if names & labels)
        result.append(Evidence("knowledge:" + row.id, "knowledge", row.domain, row.topic, passage or row.statement,
            row.verified_at, source=attributions, statement=row.statement, version=row.fingerprint,
            reason="archived" if row.status != "active" else
                   "stale" if row.expires_at is not None and knowledge.timestamp(row.expires_at) < now else
                   "provenance_missing" if not attributions else None,
            semantic_by_requirement=dict((similarities or {}).get(row.id, {})), compatible_domains=compatible))
    return result


def _knowledge_aliases(spec):
    intent = spec.intent_analysis or {}
    descriptors = (*spec.domain_descriptors, intent.get("primary_domain"), *(intent.get("secondary_domains") or ()))
    result = {}
    for req in spec.requirements:
        labels = {frozenset(tokens(value)) for value in (req.domain, req.topic, req.subdomain) if value}
        aliases = set()
        for desc in descriptors:
            if not isinstance(desc, dict):
                continue
            names = [desc.get("domain_name"), desc.get("display_name"), *(desc.get("subdomains") or ())]
            if labels.intersection(frozenset(tokens(name)) for name in names if isinstance(name, str) and name):
                aliases.update(frozenset(tokens(name)) for name in (*names, *(desc.get("related_disciplines") or ()))
                               if isinstance(name, str) and name)
        result[req.id] = aliases
    return result


def _criterion_scope(spec, req, criterion):
    # Ignore generated labels and IDs. Keep the original brief and exact
    # criterion, requirement wording and material constraints in scope.
    def normalized(text):
        return " ".join(text.split())

    return identity("criterion-scope/1", normalized(spec.objective), sorted(map(normalized, spec.constraints)),
                    sorted(map(normalized, spec.assumptions)), normalized(req.description), req.category,
                    req.evidence_type, req.freshness_days, sorted(map(normalized, req.constraints)),
                    criterion.kind, normalized(criterion.description), criterion.mandatory)


def _retained_claims(spec, evidence, owner_id, model_generation):
    if not model_generation:
        return []
    criteria = {criterion.id: (req, criterion) for req in spec.requirements for criterion in req.criteria}
    by_scope = defaultdict(list)
    for req, criterion in criteria.values():
        by_scope[_criterion_scope(spec, req, criterion)].append((req, criterion))
    spec_digest = spec.fingerprint
    claims = []
    for item in evidence:
        if item.kind != "knowledge" or item.reason or not item.version:
            continue
        for source in item.source:
            if not isinstance(source, dict):
                continue
            quote = source.get("supporting_quote", "")
            if not isinstance(quote, str) or not _normalized_quote(item.text, quote):
                continue
            records = source.get("verification")
            for record in records if isinstance(records, list) else ():
                if not isinstance(record, dict):
                    continue
                passage = knowledge.retained_passage(source)
                if "passage_digest" in record and (not passage or record["passage_digest"] != identity(passage)):
                    continue
                pair = criteria.get(record.get("criterion_id")) if record.get("specification") == spec_digest else None
                if record.get("criterion_scope"):
                    matches = by_scope.get(record["criterion_scope"], ())
                    pair = pair if pair in matches else matches[0] if len(matches) == 1 and record.get("passage_digest") else None
                if pair is None:
                    continue
                req, criterion = pair
                if (not _is_related(req, item) or _applicable(req, item)
                        or record.get("policy") != POLICY_VERSION or record.get("model") != model_generation
                        or record.get("owner_id") != owner_id
                        or record.get("knowledge_version") != item.version or record.get("source_digest") != source.get("content_hash")
                        or record.get("quote_digest") != identity(canonical(quote))
                        or record.get("evidence_digest") != identity(source.get("content_hash"), source.get("url"), canonical(quote))
                        or record.get("status") != "accepted" or record.get("verdict") != "SUPPORTS"
                        or record.get("contradiction") is not False):
                    continue
                claims.append(SemanticClaim(requirement_id=req.id, criterion_id=criterion.id,
                                            evidence_id=item.id, verdict="SUPPORTS", quote=quote,
                                            reason="Previously verified for this exact requirement and model generation"))
    return claims


def _targeted_queries(
    spec,
    decision,
    *,
    queried: set[str] | None = None,
    strategy_by_req: dict[str, int] | None = None,
    per_req_queries: dict[str, int] | None = None,
    per_req_budget: int = 4,
    continuous: bool = False,
    rejected_out: list[dict] | None = None,
    plans_out: list[dict] | None = None,
):
    """Build validated open-domain research queries per missing requirement (Part 5.1 & 5.2)."""
    from backend.learning.adaptive_research import build_research_plan, validate_search_query

    by_id = {row.id: row for row in spec.requirements}
    intent = getattr(spec, "intent_analysis", None)
    tried = queried or set()
    strat_map = strategy_by_req or {}
    req_counts = per_req_queries or {}
    options: dict[str, tuple[list[str], dict]] = {}
    targets = sorted(
        decision.requirements,
        key=lambda row: (
            req_counts.get(row.requirement_id, 0),
            by_id[row.requirement_id].priority != "critical",
            -by_id[row.requirement_id].weight,
            row.requirement_id,
        ),
    )
    for row in targets:
        req = by_id[row.requirement_id]
        if row.score == 1 or (spec.version >= 2 and not req.is_required):
            continue
        if not continuous and req_counts.get(req.id, 0) >= per_req_budget:
            continue
        plan = build_research_plan(
            req,
            unsupported_criteria=row.unsupported,
            intent=intent,
            tried_queries=tried,
            strategy_index=strat_map.get(req.id, 0),
        )
        if plans_out is not None:
            plans_out.append(plan.model_dump(mode="json"))
        candidate_queries = [plan.primary_query, *plan.alternative_queries]
        for query in candidate_queries:
            if not query or query in tried:
                continue
            validation = validate_search_query(
                query,
                req=req,
                brief=spec.objective,
                intent=intent,
                already_queried=tried,
            )
            if not validation.valid:
                if rejected_out is not None:
                    rejected_out.append({
                        "requirement_id": req.id,
                        "query": query,
                        "rejection_code": validation.rejection_code,
                        "reason": validation.reason,
                    })
                continue
            entry = options.setdefault(query, ([], plan.model_dump(mode="json")))
            if req.id not in entry[0]:
                entry[0].append(req.id)
    return options


def _source_evidence(source, req, ttl):
    try:
        public_url(source.url)
        recent = timedelta(0) <= utc_now() - knowledge.timestamp(source.retrieved_at) <= timedelta(days=ttl)
    except ValueError:
        return None
    if not recent or not useful_source_text(source.excerpt):
        return None
    # The researched topic only routes candidates. The semantic verifier must
    # map an actual supporting quote to each criterion.
    return Evidence("source:" + identity(source.content_hash, source.url, req.domain, req.topic)[:28],
        "source", req.domain, req.topic, source.excerpt, source.retrieved_at, source=source)


def _semantic(verifier, spec, evidence, check, diagnostics_out: dict | None = None, *, reviewed=None,
              scope=None, model_generation=None, verification_policy=None, batch_size=4, targets=None, claim_level=False):
    if not verifier:
        return []
    eligibility = {}
    pending = None if targets is None else set(targets)
    requirements = [req for req in spec.requirements if pending is None or req.id in pending]
    by_id = {row.id: row for row in evidence}
    for req in requirements:
        for item in by_id.values():
            if _is_related(req, item) and not _applicable(req, item):
                if item.kind == "knowledge" and not _knowledge_verifier_relevant(req, item):
                    if diagnostics_out is not None:
                        diagnostics_out["knowledge_prefiltered"] = diagnostics_out.get("knowledge_prefiltered", 0) + 1
                    continue
                eligibility.setdefault(item.id, set()).add(req.id)
    # Give each outstanding requirement a slot before filling the batch by source priority and semantic relevance.
    # The retrieval order supplies the final tie-break for already-ranked internal material.
    def _verifier_priority(key: str):
        item = by_id[key]
        best_sim = max((float(item.semantic_by_requirement.get(rid, 0.0) or 0.0) for rid in eligibility[key]), default=0.0)
        return (not _is_primary_reference(item), -round(best_sim, 3))

    order = sorted(eligibility, key=_verifier_priority)
    from backend.learning.semantic_verification import VERIFIER_PASSAGE_CHARS, select_passage

    def visible_passage(item):
        relevant = [req for req in requirements if req.id in eligibility[item.id]]
        context = " ".join(
            str(part)
            for req in relevant
            for part in (
                getattr(req, "title", ""),
                req.description,
                *(getattr(req, "required_knowledge", ()) or ()),
                *(getattr(req, "search_concepts", ()) or ()),
                *(c.description for c in req.criteria),
            )
            if part
        )
        return select_passage(item.text, context, limit=VERIFIER_PASSAGE_CHARS)

    batch = []
    selected = set()
    remaining = {req.id for req in requirements}
    seen_excerpts = {}
    excerpts = {}
    while order and len(batch) < batch_size:
        key = next((candidate for candidate in order if remaining & eligibility[candidate]), order[0])
        order.remove(key)
        item = by_id[key]
        excerpt = visible_passage(item)
        source_key = (canonical(excerpt), getattr(item.source, "url", None), frozenset(eligibility[key]))
        if source_key in seen_excerpts:
            continue
        seen_excerpts[source_key] = key
        selected.add(key)
        batch.append(item)
        excerpts[key] = excerpt
        remaining -= eligibility[key]
    if not batch:
        return []
    eligible_pairs = {(req_id, key) for key in selected for req_id in eligibility[key]}
    applicable = [req for req in requirements if any((req.id, key) in eligible_pairs for key in selected)]
    payload = {
        **({"claim_level": True} if claim_level else {}),
        "requirements": [{"id": req.id, "context": req.description[:480], "topic": req.topic, "category": req.category,
                          "criteria": [{"id": c.id, "kind": c.kind, "test": c.description[:200]} for c in req.criteria]}
                         for req in applicable],
        "evidence": [{"id": row.id, "kind": row.kind, "excerpt": excerpts[row.id],
                      "requirement_ids": sorted(eligibility[row.id])} for row in batch],
    }
    key = cache_key(scope, model_generation, spec.fingerprint, verification_policy, payload,
                    [(row.id, str(row.verified_at), getattr(row.source, "content_hash", None)) for row in batch])
    check()
    result = cached_verdict(key)
    started = monotonic()
    try:
        if result is None:
            if diagnostics_out is not None:
                if diagnostics_out.get("invoked", 0) >= _MAX_VERIFIER_CALLS:
                    diagnostics_out["call_budget_exhausted"] = True
                    return []
                diagnostics_out["invoked"] = diagnostics_out.get("invoked", 0) + 1
            result = verifier(payload)
        elif diagnostics_out is not None:
            diagnostics_out["cache_hits"] = diagnostics_out.get("cache_hits", 0) + 1
    except (TimeoutError, ExternalCallCapacityError) as exc:
        if diagnostics_out is not None:
            diagnostics_out.setdefault("errors", []).append(type(exc).__name__)
        result = None
    check()
    validation_started = monotonic()
    claims = result.claims if result else []
    details = result.diagnostics if result is not None else {}
    criteria = {c.id: req.id for req in applicable for c in req.criteria}
    anchored = []
    missing = outside = 0
    for row in claims:
        req_id = criteria.get(row.criterion_id)
        if req_id is None or row.requirement_id not in {req_id, row.criterion_id} or (req_id, row.evidence_id) not in eligible_pairs:
            missing += 1
        elif (row.disposition == "rejected" and not row.quote) or _normalized_quote(excerpts[row.evidence_id], row.quote):
            anchored.append(row)
        else:
            outside += 1
    if result is not None and reviewed is not None:
        if claim_level:
            anchored_criteria = {(criteria[row.criterion_id], row.criterion_id, row.evidence_id) for row in anchored}
            for req in applicable:
                reviewed.update((req.id, evidence_id) for evidence_id in selected if (req.id, evidence_id) in eligible_pairs
                                and all((req.id, criterion.id, evidence_id) in anchored_criteria for criterion in req.criteria))
        else:
            reviewed.update(eligible_pairs)
    if not any(details.get(field) for field in ("errors", "missing_assessments", "duplicate_assessments", "unknown_references")) and not (missing or outside):
        remember_verdict(key, SemanticVerification(claims=anchored))
    if diagnostics_out is not None:
        diagnostics_out["claims_returned"] = diagnostics_out.get("claims_returned", 0) + len(claims)
        diagnostics_out["claims_outside_excerpt"] = diagnostics_out.get("claims_outside_excerpt", 0) + outside
        diagnostics_out["claims_unknown_evidence"] = diagnostics_out.get("claims_unknown_evidence", 0) + missing
        diagnostics_out["provider_wall_ms"] = diagnostics_out.get("provider_wall_ms", 0) + round((validation_started - started) * 1000)
        diagnostics_out["validation_ms"] = diagnostics_out.get("validation_ms", 0) + round((monotonic() - validation_started) * 1000)
        diagnostics_out["verdicts"] = dict(Counter(diagnostics_out.get("verdicts", {})) + Counter(row.verdict for row in anchored))
        errors = [*details.get("errors", ())]
        if result is None and not errors:
            errors.append("verifier_no_response")
        if outside or details.get("invalid_span_reference"):
            errors.append("invalid_supporting_quote")
        if missing or details.get("unknown_references") or details.get("missing_assessments"):
            errors.append("missing_or_unknown_evidence_ids")
        diagnostics_out.setdefault("errors", []).extend(errors)
        if details:
            batches = diagnostics_out.setdefault("batches", [])
            batches.append({"evidence_ids": sorted(selected), "requirement_ids": sorted(req.id for req in applicable),
                            "passage_lengths": [len(excerpts[row.id]) for row in batch],
                            "elapsed_ms": round((validation_started - started) * 1000), **details})
    return anchored


def _selected_evidence(decision):
    return {key for row in decision.requirements for key in row.evidence_ids}


def _progress_marker(decision):
    return (
        {key for row in decision.requirements for key in row.supported},
        {key for row in decision.requirements for key in row.contradictions},
        {row.requirement_id: row.score for row in decision.requirements},
    )


def _operation(stage, name, outcome, **metrics):
    record = getattr(stage, "event", None)
    if record:
        record(0, {"completed_operation": name, "operation_outcome": outcome, **metrics})


def _decision_metrics(decision):
    return {"akaa_coverage": decision.coverage, "akaa_critical_met": decision.critical_met,
            "akaa_critical_total": decision.critical_total,
            "learning_missing": sum(row.score < 1 for row in decision.requirements)}


def _requirement_diagnostics(spec, evidence, mappings):
    reasons = {}
    for req in spec.requirements:
        candidates = [item for item in evidence if _is_related(req, item)]
        rows = [row for row in mappings if row.requirement_id == req.id]
        eligible = sum(not _applicable(req, item) for item in candidates)
        if not candidates:
            reasons[req.id] = ["no_related_evidence"]
        elif not eligible:
            reasons[req.id] = sorted({_applicable(req, item) for item in candidates})
        else:
            rejected = {row.reason for row in rows if row.disposition not in {"supported", "partial"}}
            reasons[req.id] = sorted(rejected) or ["no_verified_mapping"]
    return reasons


def _checkpoint_evidence_available(db, user, saved, freshness_days):
    audit = db.get(KnowledgeAudit, saved.get("audit_id")) if saved.get("audit_id") else None
    now = utc_now()
    if audit is None or audit.owner_id != user.id or now - knowledge.timestamp(audit.created_at) > timedelta(days=freshness_days):
        return False
    used = set(saved.get("used_evidence_ids", ()))
    knowledge_ids = {key.split(":")[1] for key in used if key.startswith("knowledge:")}
    experience_ids = {key.split(":")[1] for key in used if key.startswith("experience:")}
    pattern_ids = {key.split(":")[1] for key in used if key.startswith("pattern:")}
    if knowledge_ids != set(db.scalars(select(KnowledgeItem.id).where(
            KnowledgeItem.id.in_(knowledge_ids), KnowledgeItem.owner_id == user.id,
            KnowledgeItem.status == "active", KnowledgeItem.expires_at > now))):
        return False
    if experience_ids != set(db.scalars(visible_cases(user).with_only_columns(ExperienceCase.id).where(
            ExperienceCase.id.in_(experience_ids), ExperienceCase.archived.is_(False)))):
        return False
    return pattern_ids == set(db.scalars(select(KnowledgePattern.id).where(
        KnowledgePattern.id.in_(pattern_ids), KnowledgePattern.owner_id == user.id)))


def _semantic_similarity(query_vector, stored):
    if not query_vector or not stored or stored.get("model") != query_vector.model or stored.get("digest") != query_vector.digest:
        return 0.
    values = stored.get("values", [])
    if len(values) != len(query_vector.values):
        return 0.
    denominator = sqrt(sum(a*a for a in values)*sum(b*b for b in query_vector.values))
    return sum(a*b for a,b in zip(values, query_vector.values)) / denominator if denominator else 0.


def prepare(db, user, requirement, analysis, options, effective, deadline, check, stage, *,
            embed, call_io, search_config, research, verifier=None, restored=None, continue_research: bool = False,
            open_domain_payload=None, pause_requested=None, stop_requested=None,
            budget_extension: dict | None = None, job_id: str | None = None, on_live_update=None,
            research_checkpoint=None, on_research_checkpoint=None, bounded_verifier=None,
            verification_generation=None):
    from backend.learning.adaptive_research import evaluate_stagnation, resolve_research_budget

    started = monotonic()
    learning_events: list[dict[str, Any]] = []

    def _emit_learning(event_type: str, message: str, *, requirement_id: str | None = None, **meta) -> None:
        entry = {
            "event_type": event_type,
            "job_id": job_id,
            "requirement_id": requirement_id,
            "at": utc_now().isoformat(),
            "message": message[:300],
            "metadata": meta,
        }
        learning_events.append(entry)
        detail_cb = getattr(stage, "detail", None)
        if detail_cb:
            detail_cb(0, {"learning_event": event_type, "requirement_id": requirement_id, **meta})

    def _emit_live_snapshot(
        *,
        spec_obj,
        active_phase: str,
        active_message: str,
        decision_obj=None,
        evidence_list: list | None = None,
        mappings_list: list | None = None,
        iterations_list: list[dict[str, Any]] | None = None,
        found_sources: list | None = None,
        budget_obj=None,
        active_req_ids: list[str] | None = None,
        current_query: str | None = None,
        current_requirement_id: str | None = None,
        current_requirement_title: str | None = None,
        strategy_changes: list[dict[str, Any]] | None = None,
        rejected_queries: list[dict[str, Any]] | None = None,
        coverage_hist: list[dict[str, Any]] | None = None,
    ) -> None:
        if not callable(on_live_update) or spec_obj is None:
            return
        try:
            ev_items = list(evidence_list or [])
            maps = list(mappings_list or [])
            iters = list(iterations_list or [])
            active_set = set(active_req_ids or [])
            selected_ev = _selected_evidence(decision_obj) if decision_obj is not None else set()
            dec_rows = {r.requirement_id: r for r in getattr(decision_obj, "requirements", ())} if decision_obj is not None else {}

            # Group search queries by requirement
            queries_by_req: dict[str, list[str]] = {}
            all_queries: list[str] = []
            for it in iters:
                if isinstance(it, dict) and it.get("query"):
                    q_str = str(it["query"])
                    all_queries.append(q_str)
                    for rid in it.get("requirement_ids") or ():
                        queries_by_req.setdefault(str(rid), []).append(q_str)
            if current_query and current_query not in all_queries:
                all_queries.append(current_query)
                for rid in active_set:
                    queries_by_req.setdefault(rid, []).append(current_query)

            # Group mappings by (req_id, ev_id)
            accepted_by_req: dict[str, set[str]] = {}
            pending_by_req: dict[str, set[str]] = {}
            rejected_by_req: dict[str, list[dict[str, Any]]] = {}
            ev_by_id = {item.id: item for item in ev_items}
            req_titles = {req.id: req.title or req.description for req in spec_obj.requirements}
            ev_status_map: dict[str, str] = {}
            ev_req_map: dict[str, list[dict[str, Any]]] = {}
            for m in maps:
                disp = getattr(m, "disposition", "")
                rid = getattr(m, "requirement_id", "")
                eid = getattr(m, "evidence_id", "")
                if disp == "supported" and (eid in selected_ev or decision_obj is None):
                    accepted_by_req.setdefault(rid, set()).add(eid)
                    ev_status_map[eid] = "ACCEPTED"
                    ev_req_map.setdefault(eid, []).append({
                        "requirement_id": rid, "requirement_title": req_titles.get(rid),
                        "status": "accepted", "reasons": [getattr(m, "reason", "supported")]
                    })
                elif disp in {"contradiction", "rejected"}:
                    item_obj = ev_by_id.get(eid)
                    ev_title = (
                        getattr(item_obj.source, "title", "") if item_obj and item_obj.kind == "source" and item_obj.source
                        else (getattr(item_obj, "topic", "") if item_obj else eid)
                    )
                    ev_url = getattr(item_obj.source, "url", None) if item_obj and item_obj.kind == "source" and item_obj.source else None
                    rejected_by_req.setdefault(rid, []).append({
                        "evidence_id": eid,
                        "title": ev_title or eid,
                        "source_url": ev_url,
                        "reasons": [getattr(m, "reason", disp)],
                    })
                    if ev_status_map.get(eid) != "ACCEPTED":
                        ev_status_map[eid] = "REJECTED"
                    ev_req_map.setdefault(eid, []).append({
                        "requirement_id": rid, "requirement_title": req_titles.get(rid),
                        "status": "rejected", "reasons": [getattr(m, "reason", disp)]
                    })
                else:
                    pending_by_req.setdefault(rid, set()).add(eid)
                    ev_status_map.setdefault(eid, "UNMAPPED")

            req_suff: list[dict[str, Any]] = []
            missing_reqs: list[dict[str, Any]] = []
            critical_missing: list[str] = []
            completed_count = 0
            for req in spec_obj.requirements:
                row = dec_rows.get(req.id)
                score = float(row.score) if row is not None else 0.0
                cov_pct = round(score * 100.0, 1) if row is not None else None
                crit_map = {c.id: c.description for c in req.criteria}
                supported_desc = [crit_map.get(cid, cid) for cid in (row.supported if row is not None else ())]
                unsupported_ids = list(row.unsupported) if row is not None else [c.id for c in req.criteria]
                missing_desc = [crit_map.get(cid, cid) for cid in unsupported_ids]
                contradictions = list(row.contradictions) if row is not None else []
                acc_ids = sorted(accepted_by_req.get(req.id, set()))
                pend_ids = sorted(pending_by_req.get(req.id, set()) - set(acc_ids))
                rej_list = rejected_by_req.get(req.id, [])[:6]

                if contradictions:
                    req_status = "BLOCKED"
                    reason = "Material contradiction detected in supporting evidence."
                elif row is not None and score >= 1.0:
                    req_status = "SUFFICIENT"
                    reason = "All mandatory criteria supported by verified evidence."
                    completed_count += 1
                elif req.id in active_set:
                    req_status = "RESEARCHING"
                    reason = f"Actively researching supporting evidence ({current_query or req.title})."
                elif row is None:
                    req_status = "PENDING"
                    reason = "Queued for internal knowledge lookup and verification."
                elif score > 0.0:
                    req_status = "PARTIAL"
                    reason = "Some supporting evidence found; additional verified evidence needed."
                else:
                    req_status = "INSUFFICIENT"
                    reason = "No verified evidence satisfies mandatory criteria yet."

                if req_status != "SUFFICIENT":
                    if req.priority == "critical":
                        critical_missing.append(req.id)
                    missing_reqs.append({
                        "requirement_id": req.id,
                        "title": getattr(req, "title", "") or req.description[:80],
                        "description": req.description,
                        "category": getattr(req, "category", "DOMAIN_KNOWLEDGE"),
                        "domain": req.domain,
                        "topic": req.topic,
                        "priority": req.priority,
                        "is_critical": req.priority == "critical",
                        "critical_reason": getattr(req, "critical_reason", ""),
                        "unsupported_criteria": unsupported_ids,
                        "score": score,
                    })

                req_suff.append({
                    "requirement_id": req.id,
                    "title": getattr(req, "title", "") or req.description[:80],
                    "description": req.description,
                    "category": getattr(req, "category", "DOMAIN_KNOWLEDGE"),
                    "domain": req.domain,
                    "subdomain": getattr(req, "subdomain", "") or req.topic,
                    "topic": req.topic,
                    "importance": getattr(req, "importance", "critical" if req.priority == "critical" else "high"),
                    "priority": req.priority,
                    "priority_rationale": req.priority_rationale,
                    "is_critical": req.priority == "critical",
                    "critical_reason": getattr(req, "critical_reason", ""),
                    "required_knowledge": list(getattr(req, "required_knowledge", ()) or ()),
                    "acceptance_criteria": list(getattr(req, "acceptance_criteria", ()) or [c.description for c in req.criteria]),
                    "supported_criteria": supported_desc,
                    "missing_criteria": missing_desc,
                    "score": score,
                    "coverage_pct": cov_pct if cov_pct is not None else 0.0,
                    "coverage_computed": row is not None,
                    "reliability_assessment": "high" if acc_ids else "unverified",
                    "status": req_status,
                    "reason": reason,
                    "accepted_evidence_ids": acc_ids,
                    "rejected_evidence": rej_list,
                    "pending_evidence_ids": pend_ids,
                    "unsupported_criteria": unsupported_ids,
                    "contradictions": contradictions,
                    "search_history": queries_by_req.get(req.id, [])[:10],
                    "missing_information": missing_desc if req_status != "SUFFICIENT" else [],
                    "recommended_search": None,
                })

            # Lightweight live evidence library (deduplicated by evidence id)
            live_library: list[dict[str, Any]] = []
            counts = {"accepted": 0, "rejected": 0, "pending_evaluation": 0, "unmapped": 0}
            # Newly found sources can arrive before a verification decision.
            evaluated_ids = {m.evidence_id for m in maps}
            for item in ev_by_id.values():
                default = "UNMAPPED" if decision_obj is not None and active_phase != "verifying" else "PENDING_EVALUATION"
                st = ev_status_map.get(item.id, default).lower()
                counts[st] += 1
                src_url = None
                title = item.topic or item.domain or item.id
                if item.kind == "source" and item.source is not None:
                    src_url = getattr(item.source, "url", None)
                    title = getattr(item.source, "title", "") or title
                elif item.kind == "knowledge" and isinstance(item.source, list) and item.source:
                    first = item.source[0]
                    if isinstance(first, dict):
                        src_url = first.get("url")
                        title = str(first.get("title") or title)
                live_library.append({
                    "evidence_id": item.id,
                    "title": title,
                    "kind": item.kind,
                    "domain": item.domain or "general",
                    "status": st,
                    "evaluation_label": st,
                    "reasons": sorted({reason for mapping in ev_req_map.get(item.id, []) for reason in mapping["reasons"]}),
                    "source_url": src_url,
                    "excerpt": " ".join(str(item.text or "").split())[:240],
                    "requirement_mappings": ev_req_map.get(item.id, []),
                })

            total_reqs = len(spec_obj.requirements)
            suff_status = "NOT_REQUIRED" if total_reqs == 0 else ("READY" if decision_obj is not None and decision_obj.sufficient else "IN_PROGRESS")
            budget_dict = budget_obj.to_dict() if budget_obj is not None else {
                "mode": getattr(options, "research_mode", None) or getattr(effective, "research_mode", "standard"),
                "iterations_used": len(iters),
                "max_iterations": getattr(effective, "max_research_iterations", 4),
                "queries_used": len(all_queries),
                "max_queries": getattr(effective, "search_queries", 4),
                "documents_used": len(found_sources or ()),
                "max_documents": getattr(effective, "fetched_documents", 8),
            }
            snapshot = {
                "is_live": True,
                "active_phase": active_phase,
                "active_message": active_message,
                "current_query": current_query,
                "current_requirement_id": current_requirement_id,
                "current_requirement_title": current_requirement_title,
                "current_round": len(iters) + (1 if current_query else 0),
                "elapsed_seconds": round(monotonic() - started, 1),
                "sufficiency_status": suff_status,
                "sufficiency_detail_status": "NOT_REQUIRED" if total_reqs == 0 else ("SUFFICIENT" if suff_status == "READY" else "IN_PROGRESS"),
                "gate_block_reason": "",
                "coverage": round(float(decision_obj.coverage), 1) if decision_obj is not None else 0.0,
                "coverage_computed": decision_obj is not None,
                "threshold": getattr(effective, "sufficiency_threshold", 90),
                "domain_requirements_count": total_reqs,
                "completed_requirements_count": completed_count,
                "remaining_requirements_count": max(0, total_reqs - completed_count),
                "non_domain_requirements_count": len(spec_obj.non_domain_requirements),
                "contradictions_detected": sum(len(r.contradictions) for r in getattr(decision_obj, "requirements", ())) if decision_obj is not None else 0,
                "intent_analysis": spec_obj.intent_analysis,
                "domain_descriptors": list(spec_obj.domain_descriptors),
                "classification_version": spec_obj.classification_version,
                "requirement_sufficiency": req_suff,
                "non_domain_requirements": [
                    r.model_dump(mode="json") if hasattr(r, "model_dump") else dict(r)
                    for r in spec_obj.non_domain_requirements
                ],
                "evidence_counts": {
                    "retrieved": len(ev_by_id),
                    "evaluated": len(evaluated_ids) + counts["unmapped"] - sum(
                        ev_status_map.get(eid) == "UNMAPPED" for eid in evaluated_ids
                    ),
                    "accepted": counts["accepted"],
                    "rejected": counts["rejected"],
                    "pending": counts["pending_evaluation"],
                    "insufficient": 0,
                    "expired": 0,
                    "ineligible": 0,
                    "unmapped": counts["unmapped"],
                    "evaluation_error": 0,
                    "missing_requirements": len(missing_reqs),
                },
                "missing_requirements": missing_reqs,
                "critical_missing_ids": critical_missing,
                "discovered_evidence": live_library[:24],
                "evidence_library": live_library[:WORKSPACE_EVIDENCE_LIMIT],
                "research": {
                    "mode": budget_dict.get("mode", "standard"),
                    "iterations_count": len(iters),
                    "iterations": iters[-20:],
                    "queries": all_queries,
                    "rejected_queries": (rejected_queries or [])[-20:],
                    "strategy_changes": (strategy_changes or [])[-20:],
                    "coverage_history": (coverage_hist or [])[-20:],
                    "stagnation": None,
                    "budget": budget_dict,
                    "sources_found": len(found_sources or ()),
                    "termination": None,
                    "stop_reason": "In progress",
                    "limits_reached": [],
                    "provider": None,
                    "continue_research_rounds": 0,
                    "max_continue_research_rounds": int(budget_dict.get("max_budget_extensions") or 4),
                    "can_continue_research": False,
                    "continue_research_blocked_reason": "in_progress",
                },
                "learning_events": learning_events[-40:],
                "verifier_diagnostics": None,
                "limitations": [],
            }
            on_live_update(snapshot)
        except Exception:
            # Snapshot failures are observable without logging source text or credentials.
            import logging
            logging.getLogger(__name__).warning("Could not publish Architect learning progress (%s)", active_phase)

    def _is_paused() -> bool:
        if pause_requested is None:
            return False
        return bool(pause_requested.is_set() if hasattr(pause_requested, "is_set") else pause_requested())

    def _is_stopped() -> bool:
        if stop_requested is None:
            return False
        return bool(stop_requested.is_set() if hasattr(stop_requested, "is_set") else stop_requested())

    from backend.learning.contracts import SourceEvidence

    research_mode = options.research_mode or effective.research_mode
    continuous = research_mode == "continuous"
    previous_trace = (restored.evidence.akaa or {}) if restored else {}
    prior = (research_checkpoint or previous_trace) if continue_research and continuous else {}
    if open_domain_payload is not None and prior and (
        open_domain_payload.intent.classification_version != (prior.get("specification") or {}).get("classification_version", 1)
    ):
        prior = {}

    prior_queried: set[str] = set()
    prior_iterations: list[dict] = []
    prior_found: list = []
    prior_cls_version = 1
    prior_extensions_used = 0
    verification_policy = {"policy": POLICY_VERSION, "mode": "hybrid" if verifier else "deterministic",
                           "model": verification_generation}
    if restored and restored.evidence.akaa:
        saved = restored.evidence.akaa
        prior_cls_version = int((saved.get("specification") or {}).get("classification_version", 1) or 1)
        prior_extensions_used = int((saved.get("research_budget") or {}).get("extensions_used", 0) or 0)
        reclassified_request = (
            open_domain_payload is not None
            and getattr(getattr(open_domain_payload, "intent", None), "classification_version", 1) != prior_cls_version
        )
        if continue_research and not reclassified_request:
            prior_iterations = list(saved.get("iterations") or [])
            prior_queried = {str(it.get("query")) for it in prior_iterations if it.get("query")}
            prior_found = list(restored.evidence.sources or [])
        elif not continue_research and not reclassified_request:
            try:
                specification = Specification.model_validate(saved["specification"])
            except ValueError:
                restored = None
            else:
                if (specification.fingerprint == saved.get("specification_fingerprint")
                        and saved.get("policy") == effective.model_dump(mode="json")
                        and (not verifier or (saved.get("verification_policy") == verification_policy
                             and (verification_generation or not saved.get("decision", {}).get("sufficient"))))
                        and _checkpoint_evidence_available(db, user, saved, effective.freshness_days)):
                    _operation(stage, "synthesizing", "completed", learning_checkpoint_reused=True)
                    return restored, None
    if prior:
        prior_iterations = list(prior.get("iterations") or [])
        prior_queried = set(prior.get("queried") or (r["query"] for r in prior_iterations if r.get("query")))
        prior_extensions_used = int((prior.get("research_budget") or {}).get("extensions_used") or 0)
        if "sources" in prior:
            prior_found = [SourceEvidence.model_validate(source) for source in prior["sources"]]

    req_norm_diag: dict = {}
    context_events: list = []
    audit_id = str(uuid4())
    _emit_learning("learning.intent.analysis_started", "Starting open-domain intent and requirement analysis.")
    try:
        spec = Specification.model_validate(prior["specification"]) if prior.get("specification") else freeze(
            requirement,
            effective.freshness_days,
            diagnostics_out=req_norm_diag,
            events=context_events,
            correlation_id=audit_id,
            open_domain_payload=open_domain_payload,
        )
    except ValueError as error:
        diag = getattr(error, "diagnostic", None) or req_norm_diag
        detail_msg = str(error)
        if diag:
            detail_msg = f"{detail_msg} (generated={diag.get('generated_count', 0)}, allowed={diag.get('allowed_limit', 24)}, repairs={diag.get('repair_attempts', 0)})"
        raise RunRequestError("LEARNING_REQUIREMENTS_INVALID", detail_msg, status_code=422) from None
    owner_id = user.id
    check()
    primary_dom_name = ((spec.intent_analysis or {}).get("primary_domain") or {}).get("domain_name") or (spec.domains[0] if spec.domains else "general")
    _emit_learning(
        "learning.intent.analysis_completed",
        f"Identified primary domain '{primary_dom_name}' with {len(spec.requirements)} domain requirement(s).",
        primary_domain=primary_dom_name,
        classification_version=spec.classification_version,
        domain_requirements=len(spec.requirements),
        non_domain_requirements=len(spec.non_domain_requirements),
    )
    _emit_learning(
        "learning.domain.discovered",
        f"Discovered domains: {', '.join(spec.domains)}.",
        domains=list(spec.domains),
        classification_version=spec.classification_version,
    )
    dom_val = req_norm_diag.get("domain_validation") or {}
    if dom_val.get("reclassified"):
        _emit_learning(
            "learning.domain.reclassified",
            str(dom_val.get("reason") or "Reclassified domain to align with user brief."),
            classification_version=spec.classification_version,
            issues=dom_val.get("issues") or [],
        )
    else:
        _emit_learning(
            "learning.domain.validated",
            str(dom_val.get("reason") or "Domain descriptor validated against user brief."),
            domains=list(spec.domains),
        )
    _emit_learning(
        "learning.requirements.created",
        f"Created {len(spec.requirements)} DOMAIN_KNOWLEDGE and {len(spec.non_domain_requirements)} non-domain requirement(s).",
        domain_knowledge_count=len(spec.requirements),
        non_domain_count=len(spec.non_domain_requirements),
    )
    _emit_learning(
        "learning.requirement.validation_completed",
        "Pre-search requirement validation completed.",
        **(req_norm_diag.get("requirement_validation") or {}),
    )
    _operation(stage, "analysing", "completed",
               learning_raw_requirements=req_norm_diag.get("raw_count"),
               learning_normalized_requirements=req_norm_diag.get("normalized_count"),
               learning_requirement_batches=req_norm_diag.get("batch_count"),
               learning_primary_domain=primary_dom_name)
    _emit_live_snapshot(
        spec_obj=spec,
        active_phase="requirements_ready",
        active_message=(
            "งานนี้สามารถออกแบบทีมได้จากข้อมูลที่มีอยู่ โดยไม่จำเป็นต้องค้นความรู้เพิ่มเติม"
            if not spec.requirements
            else f"วิเคราะห์โจทย์แล้ว พบหัวข้อความรู้ที่ต้องตรวจสอบ {len(spec.requirements)} หัวข้อ กำลังค้นหาความรู้เดิมในระบบ..."
        ),
        iterations_list=prior_iterations if continue_research else [],
        found_sources=prior_found if continue_research else [],
    )
    stage("retrieving", 0, None)
    if options.use_memory:
        _emit_learning("learning.retrieval.started", f"Searching internal memory across domains: {', '.join(spec.domains)}.")
    milliseconds = {}
    start = monotonic()
    diagnostics = ResearchDiagnostics()
    vector = None
    allowance = min(12, (deadline - monotonic()) / 5)
    native_requested = effective.retrieval_profile == "native"
    postgres = native_requested and db.get_bind().dialect.name == "postgresql"
    native = native_requested and native_retrieval.available(db)
    use_internal = options.use_memory and (bool(spec.requirements) or not native_requested)
    if native and use_internal and effective.native_model and effective.native_digest and callable(embed):
        try:
            knowledge.drain_pending_index_jobs(
                db,
                owner_id=owner_id,
                generation=(effective.native_model, effective.native_digest),
                embed=embed,
                call_io=call_io,
                limit=12,
                timeout_per_item=5.0,
                deadline=min(deadline - 5.0, monotonic() + 8.0),
            )
        except Exception:
            pass
    route_diagnostics = []
    if native_requested and not native:
        route_diagnostics.append({"degraded": ["schema_pending" if postgres else "postgresql_unavailable"], "route": "legacy"})
    has_memory = True
    if verifier and use_internal:
        has_memory = (db.scalar(select(KnowledgeItem.id).where(KnowledgeItem.owner_id == owner_id,
                       KnowledgeItem.status == "active", KnowledgeItem.expires_at > utc_now()).limit(1)) is not None
                      or db.scalar(visible_cases(user).where(ExperienceCase.archived.is_(False)).limit(1)) is not None)
    embedding_status = "skipped_empty_memory" if use_internal and not has_memory else "skipped"
    if use_internal and has_memory and allowance > 0:
        try:
            vector = call_io(lambda: embed(embedding_input(requirement), allowance), timeout=allowance)
            embedding_status = "ready" if vector else "unavailable_or_timeout"
        except TimeoutError:
            embedding_status = "timeout"
        except ExternalCallCapacityError:
            embedding_status = "capacity"
    milliseconds["embedding"] = round((monotonic()-start)*1000)
    start = monotonic()
    blocked_domains = {str(name).casefold() for desc in (spec.domain_descriptors or ())
                       if isinstance(desc, dict) for name in (desc.get("excluded_contexts") or ())}
    native_ids = {"knowledge": [], "experience": []}
    knowledge_aliases = _knowledge_aliases(spec)
    knowledge_similarities = defaultdict(dict)
    query_vectors = {}
    def query_memory(req, kind, *, expand=False):
        check()
        query = " ".join([req.description, *(req.search_concepts or ())])
        if expand:
            query = " ".join([req.topic, *req.required_knowledge, *(c.description for c in req.criteria)])
        query = " ".join(query.split())[:3500]
        cache_key = (owner_id,effective.native_model,effective.native_digest,query)
        cache_hit = cache_key in query_vectors
        embed_ms = 0.
        if monotonic() >= deadline:
            route_diagnostics.append({"kind":kind,"requirement_id":req.id,"degraded":["deadline"]})
            return []
        if not cache_hit:
            embed_started = monotonic()
            seconds = min(4., (deadline-monotonic())/8)
            result_vector = None
            if seconds > 0:
                try:
                    result_vector = call_io(lambda: embed(query, seconds), timeout=seconds)
                except (TimeoutError, ExternalCallCapacityError):
                    pass
            query_vectors[cache_key] = result_vector
            embed_ms = round((monotonic()-embed_started)*1000,2)
            milliseconds["requirement_embedding"] = milliseconds.get("requirement_embedding",0.)+embed_ms
        result = native_retrieval.search(db,user,kind,query,query_vectors[cache_key],effective,deadline,
                    excluded=blocked_domains, limit=min(100,2*effective.native_candidates) if expand else effective.native_candidates,
                    priority=req.priority, expanded=expand)
        result.diagnostics.update(requirement_id=req.id, expanded=expand, embedding_cache_hit=cache_hit, embedding_ms=embed_ms)
        route_diagnostics.append(result.diagnostics)
        if kind == "knowledge":
            for identity, score in result.semantic_scores.items():
                scores = knowledge_similarities[identity]
                scores[req.id] = max(score, scores.get(req.id, 0.0))
        return result.ids

    if native and use_internal:
        for req in sorted(spec.requirements,key=lambda r: (not r.is_required,-r.weight,r.id)):
            for kind in native_ids:
                native_ids[kind].append(query_memory(req,kind))
        native_ids = {k:native_retrieval.reciprocal_ranks(v,effective.candidate_limit) for k,v in native_ids.items()}
    selected = {}
    matches = {}
    rejected = {}
    candidate_total = rejected_total = 0
    method = "lexical_metadata"
    evidence = []
    for domain_name in spec.domains if use_internal else ():
        projected = requirement.model_copy(update={"category": domain_name})
        retrieval = assess_cases(db, user, projected, vector, effective, category_override=domain_name,
                                **({"candidate_ids": native_ids["experience"]} if native else {}))
        method = retrieval.method if retrieval.method != "lexical_metadata" else method
        candidate_total += retrieval.candidates
        rejected_total += retrieval.rejected_count
        selected.update({match.id: (match, row) for match, row in retrieval.selected})
        matches.update({match.id: match for match, _, _ in retrieval.matches})
        rejected.update({match.id: match for match in retrieval.rejected})
        evidence.extend(_experience_evidence(retrieval, domain_name))
    if native and use_internal:
        method = "native_rrf"

    def native_memories(ids):
        if not ids:
            return []
        from sqlalchemy.orm import defer
        stmt = native_retrieval.eligible_knowledge(owner_id, blocked_domains).where(
            KnowledgeItem.id.in_(ids)).options(defer(KnowledgeItem.embedding))
        by_id = {row.id:row for row in db.scalars(stmt)}
        return [by_id[key] for key in ids if key in by_id]
    if native and use_internal:
        memories = native_memories(native_ids["knowledge"])
    else:
        memories = knowledge.retrieve(db, owner_id, spec, effective.candidate_limit) if use_internal else []
        brief_tokens = tokens(spec.objective)
        memories.sort(key=lambda row: (row.status != "active", -len(brief_tokens & tokens(row.statement)),
                                       -_semantic_similarity(vector, row.embedding), row.id))
    sources_by_id = knowledge.sources_for(db, [row.id for row in memories], include_passage=True) if memories else {}
    patterns = knowledge.refresh_patterns(db, user, spec.domains) if use_internal else []
    from backend.learning.evidence_integrity import deduplicate_evidence_items as _dedup_ev
    prior_source_evidence = []
    if continue_research and prior_found and spec.requirements:
        for src in prior_found:
            for req in spec.requirements:
                entry = _source_evidence(src, req, effective.freshness_days)
                if entry and _off_domain_reason(req, entry) is None:
                    prior_source_evidence.append(entry)
    evidence, _early_dups = _dedup_ev([
        *_knowledge_evidence(memories, sources_by_id, aliases=knowledge_aliases, similarities=knowledge_similarities),
        *_pattern_evidence(patterns),
        *prior_source_evidence,
        *evidence,
    ])
    if native:
        evidence = native_retrieval.allocate_evidence(evidence, spec.requirements, _is_related, _applicable,
                    tokens, effective.evidence_items, min(effective.max_token_budget,16000))
        if use_internal:
            _emit_learning("learning.retrieval.native", "PostgreSQL dense and lexical retrieval completed",
                           retrieved=len(memories), selected=len(evidence), searches=len(route_diagnostics),
                           degraded=sum(bool(r.get("degraded")) for r in route_diagnostics))
    else:
        evidence = evidence[:_EVIDENCE_LIMIT]
    db.commit()
    milliseconds["retrieval"] = round((monotonic() - start) * 1000)

    from agenttree.core.context_manager import ContextUnit, IntelligentContextManager
    ctx_manager = IntelligentContextManager()
    ctx_budget = ctx_manager.calculate_budget(
        runtime_context_limit=getattr(effective, "context_limit", None) or 32768,
        reserved_output_tokens=3072,
        user_input=spec.objective,
        retrieved_memory=[{"id": row.id, "domain": row.domain, "topic": row.topic, "text": row.text} for row in evidence],
        correlation_id=audit_id,
        events=context_events,
        task_id=audit_id,
        actor_id="akaa",
    )
    ctx_state = None
    if ctx_budget.is_overflow:
        units = [
            ContextUnit(
                unit_id=row.id,
                content=row.text,
                requirement_ids=tuple(r.id for r in spec.requirements if _is_related(r, row)),
                source_references=(row.id,),
                group=row.domain,
            )
            for row in evidence
        ]
        ctx_state = ctx_manager.process_with_recovery(
            brief=spec.objective,
            units=units,
            budget_plan=ctx_budget,
            events=context_events,
            task_id=audit_id,
            actor_id="akaa",
        )

    clauses = {row.id: row for row in spec.requirements}
    eligible_count = sum(any(_is_related(req, row) and not _applicable(req, row)
                             for req in spec.requirements) for row in evidence)
    _operation(stage, "retrieving", "completed", learning_retrieved=len(evidence), learning_eligible=eligible_count)
    stage("verifying", 0, None)
    check()
    start = monotonic()
    verifier_diag: dict[str, Any] = {
        "invoked": 0,
        "claims_returned": 0,
        "claims_accepted": 0,
        "claims_rejected_invalid_quote": 0,
        "errors": [],
    }
    reviewed = set()
    verification_options = {"reviewed": reviewed, "scope": owner_id, "model_generation": verification_generation,
                            "verification_policy": verification_policy, "claim_level": True}

    def run_verifier(rows, until, targets=None):
        if not verifier or not rows:
            return []
        remaining_seconds = until - monotonic()
        elapsed = [item["elapsed_ms"] / 1000 for item in verifier_diag.get("batches", ()) if not item.get("errors")]
        typical = min(25., sum(elapsed) / len(elapsed)) if elapsed else 16.
        minimum = max(5., typical * .55) if bounded_verifier else 1.
        if remaining_seconds < minimum:
            verifier_diag["time_budget_exhausted"] = True
            verifier_diag.setdefault("budget", []).append({"status":"deferred", "remaining_seconds":round(remaining_seconds, 3),
                                                            "min_verification_seconds":round(minimum, 3)})
            return []
        call = (lambda payload: bounded_verifier(payload, until)) if bounded_verifier else verifier
        batch_size = 1
        verifier_diag.setdefault("budget", []).append({"status":"admitted", "remaining_seconds":round(remaining_seconds, 3),
                                                        "typical_seconds":round(typical, 3), "batch_size":batch_size})
        return _semantic(call, spec, rows, check, diagnostics_out=verifier_diag, targets=targets,
                         batch_size=batch_size, **verification_options)

    semantic = _retained_claims(spec, evidence, owner_id, verification_generation) if verifier else []
    retained_keys = {(row.criterion_id, row.evidence_id, row.quote) for row in semantic}
    verifier_diag["retained_claims_reused"] = len(semantic)
    reviewed_items = {row.evidence_id for row in semantic}
    mappings = verify(spec, evidence, semantic, reviewed=reviewed, require_semantic=bool(verifier))
    cached_decision = evaluate(spec, mappings, effective.sufficiency_threshold)
    if not cached_decision.sufficient:
        # Submitting partially certified rows again lets the model check their
        # remaining criteria rather than treating a prior approval as complete.
        missing = {row.requirement_id for row in cached_decision.requirements if row.score < 1}
        remaining_evidence = [item for item in evidence if item.id not in reviewed_items
                              or any(_is_related(req, item) for req in spec.requirements if req.id in missing)]
        semantic.extend(run_verifier(remaining_evidence, min(deadline - 3, monotonic() + 24), missing))
    mappings = verify(spec, evidence, semantic, reviewed=reviewed, require_semantic=bool(verifier))
    _operation(stage, "verifying", "completed" if evidence else "skipped")
    stage("evaluating", 0, None)
    decision = evaluate(spec, mappings, effective.sufficiency_threshold)
    if native and use_internal and not decision.sufficient:
        incomplete = {row.requirement_id for row in decision.requirements if row.score < 1}
        expanded = [query_memory(req,"knowledge",expand=True) for req in spec.requirements
                    if req.is_required and req.id in incomplete and monotonic()<deadline]
        ranked_extra = []
        for req, ids in zip([r for r in spec.requirements if r.is_required and r.id in incomplete],expanded):
            rows = native_memories(ids)
            rows, rerank_state = local_reranker.rerank(req.description,rows,deadline)
            if rows:
                route_diagnostics.append({"kind":"reranker","requirement_id":req.id,"route":rerank_state})
            ranked_extra.append([row.id for row in rows])
        extra = native_memories(native_retrieval.reciprocal_ranks(ranked_extra,effective.candidate_limit))
        extra_sources = knowledge.sources_for(db,[row.id for row in extra], include_passage=True) if extra else {}
        if extra:
            refreshed = [replace(item, semantic_by_requirement=dict(knowledge_similarities.get(item.id.removeprefix("knowledge:"), {})))
                         if item.kind == "knowledge" else item for item in evidence]
            combined,_ = _dedup_ev([*refreshed, *_knowledge_evidence(extra, extra_sources, aliases=knowledge_aliases,
                                                                  similarities=knowledge_similarities)])
            protected = {m.evidence_id for m in mappings if m.disposition in {"supported", "partial", "contradiction"}}
            evidence = native_retrieval.allocate_evidence(combined,spec.requirements,_is_related,_applicable,
                        tokens,effective.evidence_items,min(effective.max_token_budget,16000),verified_ids=protected)
            reviewed_ids = {evidence_id for _, evidence_id in reviewed}
            reused = [row for row in _retained_claims(spec, evidence, owner_id, verification_generation)
                      if (row.criterion_id, row.evidence_id, row.quote) not in retained_keys] if verifier else []
            semantic.extend(reused)
            verifier_diag["retained_claims_reused"] += len(reused)
            mappings = verify(spec, evidence, semantic, reviewed=reviewed, require_semantic=bool(verifier))
            incomplete = {row.requirement_id for row in evaluate(spec, mappings, effective.sufficiency_threshold).requirements
                          if row.score < 1}
            if incomplete:
                semantic.extend(run_verifier([item for item in evidence if item.id not in reviewed_ids],
                                             min(deadline - 3, monotonic() + 20), incomplete))
            mappings = verify(spec, evidence, semantic, reviewed=reviewed, require_semantic=bool(verifier))
            decision = evaluate(spec,mappings,effective.sufficiency_threshold)
    _emit_learning(
        "learning.sufficiency.evaluated",
        f"Initial internal evaluation: coverage={decision.coverage:.1f}%, sufficient={decision.sufficient}.",
        coverage=decision.coverage,
        sufficient=decision.sufficient,
        critical_met=decision.critical_met,
        critical_total=decision.critical_total,
    )
    _operation(stage, "evaluating", "completed" if decision.sufficient else "gaps", **_decision_metrics(decision))
    milliseconds["internal_verification"] = round((monotonic() - start) * 1000)
    initial = decision.model_dump(mode="json")

    # Resolve configurable research budget (Standard / Extended / Continuous + optional explicit extension)
    ext = budget_extension or {}
    legacy_extension = continue_research and not continuous
    extra_iters = int(ext.get("extra_iterations", 2 if legacy_extension else 0) or 0)
    extra_queries = int(ext.get("extra_queries", 3 if legacy_extension else 0) or 0)
    extra_docs = int(ext.get("extra_documents", 4 if legacy_extension else 0) or 0)
    extra_secs = int(ext.get("extra_seconds", 30 if legacy_extension else 0) or 0)
    budget_state = resolve_research_budget(
        effective,
        mode_override=getattr(options, "research_mode", None),
        prior_iterations=len(prior_iterations) if continue_research else 0,
        prior_queries=len(prior_queried) if continue_research else 0,
        extensions_used=prior_extensions_used + int(legacy_extension or bool(budget_extension)),
        extra_iterations=extra_iters,
        extra_queries=extra_queries,
        extra_documents=extra_docs,
        extra_seconds=extra_secs,
        prior_budget=prior.get("research_budget") if prior else None,
        continuous_limits=getattr(options, "continuous_limits", None),
    )
    _emit_live_snapshot(
        spec_obj=spec,
        active_phase="internal_evaluated",
        active_message=(
            "งานนี้สามารถออกแบบทีมได้จากข้อมูลที่มีอยู่ โดยไม่จำเป็นต้องค้นความรู้เพิ่มเติม"
            if not spec.requirements
            else "ความรู้เดิมในระบบเพียงพอแล้ว กำลังเตรียมข้อมูลสำหรับออกแบบทีม..."
            if decision.sufficient
            else f"ตรวจความรู้เดิมแล้ว ผ่าน {sum(1 for r in decision.requirements if r.score >= 1)} จาก {len(spec.requirements)} หัวข้อ กำลังวางแผนค้นคว้าเพิ่มเติม..."
        ),
        decision_obj=decision,
        evidence_list=evidence,
        mappings_list=mappings,
        iterations_list=prior_iterations if continue_research else [],
        found_sources=prior_found if continue_research else [],
        budget_obj=budget_state,
    )

    audit_base = {
        "algorithm": ALGORITHM if spec.version >= 2 else "akaa-rksa/1",
        "audit_id": audit_id,
        "specification": spec.model_dump(mode="json"),
        "specification_fingerprint": spec.fingerprint,
        "intent_analysis": spec.intent_analysis,
        "domain_descriptors": list(spec.domain_descriptors),
        "classification_version": spec.classification_version,
        "policy": effective.model_dump(mode="json"),
        "verification_policy": verification_policy,
        "research_budget": budget_state.to_dict(),
        "initial": initial,
        "decision": initial,
        "iterations": [],
        "retained_ids": [],
        "mappings": [],
        "evidence": [],
        "requirements_normalization": req_norm_diag,
        "context_budget": ctx_budget.to_diagnostic(),
        "context_recovery": ctx_state.to_dict() if ctx_state is not None else None,
        "context_events": [
            {"event_type": e.event_type, "message": e.message, "metadata": e.metadata}
            for e in context_events
        ],
        "continue_research": bool(continue_research),
        "termination": "in_progress",
        "team_validation": "pending",
    }
    knowledge.save_audit(db, owner_id, audit_id, audit_base)
    detail = getattr(stage, "detail", None)
    if detail:
        detail(0, {"akaa_audit_id": audit_id, **_decision_metrics(decision)})

    iterations = list(prior_iterations) if continue_research else []
    completed_query_counts = Counter(req_id for iteration in iterations for req_id in iteration.get("requirement_ids", ()))
    for req_id, count in completed_query_counts.items():
        budget_state.per_requirement_queries[req_id] = max(count, budget_state.per_requirement_queries.get(req_id, 0))
    retained: list[str] = []
    found = list(prior_found) if continue_research else []
    indexed_new_items = 0
    embedding_stats: dict[str, int] = {}
    queried = set(prior_queried) if continue_research else set()
    strategy_by_req: dict[str, int] = dict(prior.get("strategy_by_req") or {})
    if prior and not strategy_by_req:
        for row in prior.get("strategy_changes") or ():
            if row.get("requirement_id"):
                strategy_by_req[row["requirement_id"]] = int(row.get("next_strategy_index") or 0)
    diagnostics.documents_attempted = budget_state.documents_used
    diagnostics.queries_attempted = budget_state.queries_used
    coverage_history: list[dict[str, Any]] = [{"round": len(iterations), "coverage": decision.coverage}]
    research_plans_log: list[dict[str, Any]] = []
    rejected_queries_log: list[dict[str, Any]] = []
    strategy_changes_log: list[dict[str, Any]] = []
    off_domain_rejections = 0
    duplicate_sources_seen = 0

    max_iters = budget_state.max_iterations
    max_queries = budget_state.max_queries
    max_docs = budget_state.max_documents
    research_started = monotonic()
    prior_seconds = budget_state.elapsed_seconds
    job_seconds_left = max(0, deadline - research_started)
    if continuous:
        # Reserve time for committing the checkpoint and publishing the terminal state.
        available = max(0, job_seconds_left - min(15, job_seconds_left / 5))
        duration = min(max(0, budget_state.max_duration_seconds - prior_seconds), available)
        budget_state.effective_attempt_seconds = round(duration, 2)
    else:
        deadline_share = 0.70 if verifier else 0.65 if budget_state.mode == "extended" else 1.0 / 3.0
        duration = min(budget_state.max_duration_seconds, job_seconds_left * deadline_share)
    research_deadline = research_started + duration
    batch = None
    search = None
    stagnant = int(prior.get("stagnant_rounds") or 0)
    seen_source_urls = {source.url for source in found}

    def refresh_budget():
        budget_state.iterations_used = len(iterations)
        budget_state.queries_used = len(queried)
        budget_state.documents_used = diagnostics.documents_attempted
        if continuous:
            budget_state.elapsed_seconds = prior_seconds + max(0, monotonic() - research_started)

    def persist_research(*, reserved_documents=0, reserved_seconds=0.0):
        if not continuous or not callable(on_research_checkpoint):
            return
        refresh_budget()
        snapshot_budget = budget_state.to_dict()
        # On interruption, charge the in-flight reservation rather than dispatch
        # the same query again or give the replacement worker a fresh budget.
        snapshot_budget["documents_used"] += reserved_documents
        snapshot_budget["elapsed_seconds"] = round(snapshot_budget["elapsed_seconds"] + reserved_seconds, 2)
        on_research_checkpoint({
            "specification": spec.model_dump(mode="json"),
            "iterations": list(iterations),
            "queried": sorted(queried),
            "sources": [source.model_dump(mode="json") for source in found],
            "research_budget": snapshot_budget,
            "strategy_by_req": dict(strategy_by_req),
            "stagnant_rounds": stagnant,
        })

    class ResearchControl(Exception):
        pass

    def check_search():
        check()
        if _is_paused() or _is_stopped():
            raise ResearchControl

    seen_evidence = {row.id for row in evidence}
    termination = "not_required" if not spec.requirements else "internal_sufficient"
    if continue_research:
        _emit_learning("learning.research.resumed", f"Resumed adaptive research from checkpoint (mode={budget_state.mode}).")

    while not decision.sufficient:
        check()
        if _is_stopped():
            termination = "stopped"
            _emit_learning("learning.research.stopped", "Research stopped by user request; prior findings preserved.")
            break
        if _is_paused():
            termination = "paused"
            _emit_learning("learning.research.paused", "Research paused by user request; checkpoint saved for resume.")
            break
        db.expire_all()
        actor = db.get(User, owner_id)
        if actor is None or not actor.is_active or not AuthService.has_permission(actor, "manage_trees_agents"):
            termination = "not_authorized"
            break
        current_policy = learning_policy(db)
        if not current_policy.memory_enabled or not current_policy.research_enabled or not options.external_research:
            termination = "admin_disabled" if not current_policy.memory_enabled or not current_policy.research_enabled else "user_disabled"
            break
        if len(iterations) >= max_iters or len(queried) >= max_queries:
            termination = "research_budget"
            break
        if monotonic() >= research_deadline:
            termination = "research_deadline"
            diagnostics.time_limit_reached = True
            break
        if diagnostics.documents_attempted >= max_docs:
            termination = "research_budget"
            break
        remaining_req_count = sum(
            1 for row in decision.requirements
            if row.score < 1 and (spec.version < 2 or clauses[row.requirement_id].is_required)
        )
        stagnation_info = evaluate_stagnation(
            stagnant_rounds=stagnant,
            stagnation_threshold=budget_state.stagnation_threshold,
            iterations=iterations,
            off_domain_rejections=off_domain_rejections,
            duplicate_sources=duplicate_sources_seen,
            contradictions_count=sum(len(r.contradictions) for r in decision.requirements),
            verifier_errors=len(verifier_diag.get("errors") or ()),
            remaining_requirements=remaining_req_count,
        )
        round_rejected: list[dict] = []
        round_plans: list[dict] = []
        planning_started = monotonic()
        queries = _targeted_queries(
            spec,
            decision,
            queried=queried,
            strategy_by_req=strategy_by_req,
            per_req_queries=budget_state.per_requirement_queries,
            per_req_budget=budget_state.per_requirement_budget,
            continuous=continuous and budget_state.auto_query_reformulation,
            rejected_out=round_rejected,
            plans_out=round_plans,
        )
        milliseconds["query_planning"] = milliseconds.get("query_planning", 0) + round((monotonic() - planning_started) * 1000)
        for rq in round_rejected:
            rejected_queries_log.append(rq)
            _emit_learning(
                "learning.research.query_rejected",
                f"Rejected query '{rq['query']}' ({rq['rejection_code']}): {rq['reason']}",
                **rq,
            )
        pending = next((query for query in queries if query not in queried), None)
        uncovered_targets = any(not budget_state.per_requirement_queries.get(req_id)
                                for targets, _ in queries.values() for req_id in targets)
        if stagnation_info["stagnant"] and not uncovered_targets and (not continuous or not budget_state.auto_query_reformulation):
            termination = "no_progress"
            _emit_learning(
                "learning.research.stagnation_detected",
                f"Stagnation detected after {stagnant} zero-progress round(s): {', '.join(stagnation_info['causes'])}.",
                **stagnation_info,
            )
            break
        if not pending:
            termination = "no_safe_topic" if not queried else ("strategy_exhausted" if continuous else "no_more_topics")
            if termination == "strategy_exhausted":
                _emit_learning(
                    "learning.research.stagnation_detected",
                    "All distinct, validated searches for the remaining required topics were used.",
                    **stagnation_info,
                )
            break
        target_req_ids, active_plan = queries[pending]
        primary_target_id = target_req_ids[0] if target_req_ids else None
        research_plans_log.append(active_plan)
        _emit_learning(
            "learning.research.plan_created",
            f"Planned search for '{active_plan.get('target_title', primary_target_id)}' using strategy '{active_plan.get('strategy')}'.",
            requirement_id=primary_target_id,
            query=pending,
            strategy=active_plan.get("strategy"),
        )
        _emit_learning(
            "learning.research.query_validated",
            f"Validated search query: '{pending}'.",
            requirement_id=primary_target_id,
            query=pending,
        )
        search = search or search_config()
        if search is None:
            termination = "unconfigured"
            break

        if continuous and (batch is None or batch.exhausted(
            rounds=len(iterations), queries=len(queried), documents=diagnostics.documents_attempted, now=monotonic(),
        )):
            refresh_budget()
            batch = budget_state.renew_batch(now=monotonic(), deadline=research_deadline)
            _emit_learning(
                "learning.research.batch_started", f"Started research batch {batch.number}.",
                batch=batch.number,
                remaining_queries=max_queries - len(queried),
            )

        stage("researching", 0, None)
        _emit_learning(
            "learning.research.started",
            f"Round {len(iterations) + 1}: searching '{pending}' for {len(target_req_ids)} requirement(s).",
            requirement_id=primary_target_id,
            iteration=len(iterations) + 1,
            query=pending,
            strategy=active_plan.get("strategy"),
            strategy_reason=active_plan.get("strategy_reason"),
        )
        detail = getattr(stage, "detail", None)
        if detail:
            detail(0, {
                "akaa_iteration": len(iterations) + 1,
                "akaa_coverage": decision.coverage,
                "akaa_critical_met": decision.critical_met,
                "akaa_critical_total": decision.critical_total,
                "active_query": pending,
                "active_requirement_id": primary_target_id,
                "active_strategy": active_plan.get("strategy"),
            })
        primary_req_obj = clauses.get(primary_target_id) if primary_target_id else None
        primary_req_title = (
            getattr(primary_req_obj, "title", "") or getattr(primary_req_obj, "topic", "")
            if primary_req_obj is not None
            else str(active_plan.get("target_title") or primary_target_id or "")
        )
        _emit_live_snapshot(
            spec_obj=spec,
            active_phase="researching",
            active_message=f"กำลังค้นคว้าเรื่อง \"{primary_req_title}\" (รอบที่ {len(iterations) + 1})",
            decision_obj=decision,
            evidence_list=evidence,
            mappings_list=mappings,
            iterations_list=iterations,
            found_sources=found,
            budget_obj=budget_state,
            active_req_ids=list(target_req_ids),
            current_query=pending,
            current_requirement_id=primary_target_id,
            current_requirement_title=primary_req_title,
            strategy_changes=strategy_changes_log,
            rejected_queries=rejected_queries_log,
            coverage_hist=coverage_history,
        )
        queried.add(pending)
        for rid in target_req_ids:
            budget_state.per_requirement_queries[rid] = budget_state.per_requirement_queries.get(rid, 0) + 1
        round_deadline = batch.deadline if batch else research_deadline
        round_limit = batch.round_limit if batch else max_iters
        doc_limit = batch.document_limit if batch else max_docs
        remaining_iters = max(1, round_limit - len(iterations))
        remaining_docs = doc_limit - diagnostics.documents_attempted
        if remaining_docs <= 0:
            termination = "research_budget"
            break
        per_iter_docs = min(remaining_docs, max(1, (remaining_docs + remaining_iters - 1) // remaining_iters))
        seconds_left = max(0, round_deadline - monotonic())
        # Keep a share of document attempts and time available for reformulated queries.
        # Extraction and verification share the approved window, but a slow
        # source must leave a working verifier slot and time to record the gate.
        verification_reserve = min(24.0, seconds_left * .54) if verifier else 0.
        query_slice = max(0., seconds_left - verification_reserve)
        if verifier and seconds_left < 3:
            verifier_diag["time_budget_exhausted"] = True
            termination = "research_deadline"
            break
        query_deadline = min(round_deadline, monotonic() + query_slice / (min(2, remaining_iters) if verifier else remaining_iters))
        reserved_doc_limit = diagnostics.documents_attempted + per_iter_docs
        began = monotonic()
        coverage_before = decision.coverage
        call_policy = effective.model_copy(update={
            "search_queries": 1,
            "fetched_documents": doc_limit,
            "research_seconds": budget_state.max_duration_seconds,
        })
        persist_research(reserved_documents=per_iter_docs, reserved_seconds=max(0, query_deadline - began))

        call_diagnostics = ResearchDiagnostics(documents_attempted=diagnostics.documents_attempted)

        def _invoke_research():
            try:
                sig = inspect.signature(research)
                accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                kwargs = {}
                if "max_docs_this_call" in sig.parameters or accepts_kwargs:
                    kwargs["max_docs_this_call"] = per_iter_docs
                if "max_attempts_this_call" in sig.parameters or accepts_kwargs:
                    kwargs["max_attempts_this_call"] = per_iter_docs
                if "known_urls" in sig.parameters or accepts_kwargs:
                    kwargs["known_urls"] = frozenset(seen_source_urls | diagnostics.attempted_urls)
                if verifier and ("minimum_topic_overlap" in sig.parameters or accepts_kwargs):
                    kwargs["minimum_topic_overlap"] = 2
            except (TypeError, ValueError):
                kwargs = {}
            return research(search, [pending], call_policy, query_deadline, check_search, call_diagnostics, **kwargs)

        def merge_diagnostics(*, charge_reservation=False):
            diagnostics.documents_attempted = reserved_doc_limit if charge_reservation else call_diagnostics.documents_attempted
            diagnostics.queries_attempted += call_diagnostics.queries_attempted
            diagnostics.search_succeeded += call_diagnostics.search_succeeded
            diagnostics.dns_failures += call_diagnostics.dns_failures
            diagnostics.discovered += call_diagnostics.discovered
            diagnostics.queries.extend(call_diagnostics.queries)
            diagnostics.pages.extend(call_diagnostics.pages)
            diagnostics.attempted_urls.update(call_diagnostics.attempted_urls)
            diagnostics.service_error = call_diagnostics.service_error
            diagnostics.time_limit_reached |= call_diagnostics.time_limit_reached and query_deadline >= research_deadline
            diagnostics.page_limit_reached |= call_diagnostics.page_limit_reached and doc_limit >= max_docs

        search_succeeded_before = diagnostics.search_succeeded
        diagnostics.service_error = None
        try:
            new_sources = call_io(_invoke_research, timeout=max(.001, query_deadline - monotonic()))
        except ResearchControl:
            merge_diagnostics()
            termination = "stopped" if _is_stopped() else "paused"
            break
        except (TimeoutError, ExternalCallCapacityError):
            merge_diagnostics(charge_reservation=True)
            if query_deadline < research_deadline and monotonic() >= query_deadline:
                new_sources = []
            else:
                termination = "research_deadline" if monotonic() >= research_deadline else "research_unavailable"
                break
        else:
            merge_diagnostics()
        check()
        if _is_paused() or _is_stopped():
            termination = "stopped" if _is_stopped() else "paused"
            break
        if not new_sources and diagnostics.search_succeeded == search_succeeded_before and diagnostics.service_error:
            termination = "research_unavailable"
            _operation(stage, "researching", "unavailable", learning_research="unavailable")
            iterations.append({
                "iteration": len(iterations) + 1, "query": pending, "requirement_ids": target_req_ids,
                "strategy": active_plan.get("strategy"), "strategy_reason": active_plan.get("strategy_reason"),
                "source_ids": [], "coverage_before": coverage_before, "coverage": decision.coverage,
                "progress": False, "elapsed_ms": round((monotonic() - began) * 1000),
            })
            if verifier and sum(query.outcome == "failed" for query in diagnostics.queries) == 1 and len(queried) < max_queries:
                # One alternate formulation may still reach another search engine.
                persist_research()
                continue
            break

        _operation(stage, "researching", "completed" if new_sources else "gaps",
                   learning_research="completed" if new_sources else "no_useful_sources")
        existing_hashes = {old.content_hash for old in found}
        for source in new_sources:
            if source.content_hash in existing_hashes:
                duplicate_sources_seen += 1
            else:
                found.append(source)
                seen_source_urls.add(source.url)
                existing_hashes.add(source.content_hash)

        new_records_by_id = {}
        for source in new_sources:
            for target in target_req_ids:
                entry = _source_evidence(source, clauses[target], effective.freshness_days)
                if not entry or entry.id in seen_evidence:
                    continue
                off_r = _off_domain_reason(clauses[target], entry)
                if off_r:
                    off_domain_rejections += 1
                    _emit_learning(
                        "learning.evidence.rejected",
                        f"Rejected off-domain source '{source.title[:90]}' ({off_r}).",
                        requirement_id=target,
                        evidence_id=entry.id,
                        reason=off_r,
                    )
                new_records_by_id[entry.id] = entry
        seen_evidence.update(new_records_by_id)
        new_records = list(new_records_by_id.values())
        before_supported, before_conflicts, before_scores = _progress_marker(decision)
        if new_records:
            _emit_live_snapshot(
                spec_obj=spec,
                active_phase="verifying",
                active_message=f"พบแหล่งข้อมูลที่เกี่ยวข้อง {len(new_sources)} แหล่งสำหรับ \"{primary_req_title}\" กำลังตรวจสอบความเหมาะสม...",
                decision_obj=decision,
                evidence_list=[*evidence, *new_records],
                mappings_list=mappings,
                iterations_list=iterations,
                found_sources=found,
                budget_obj=budget_state,
                active_req_ids=list(target_req_ids),
                current_query=pending,
                current_requirement_id=primary_target_id,
                current_requirement_title=primary_req_title,
                strategy_changes=strategy_changes_log,
                rejected_queries=rejected_queries_log,
                coverage_hist=coverage_history,
            )
            stage("verifying", 0, None)
            unavailable = {row.requirement_id for row in decision.requirements if row.score < 1}
            verify_until = min(round_deadline - 1, deadline - 3)
            # Verify up to 2 newly fetched unreviewed sources per round while requirements
            # remain incomplete and time budget permits, rather than abandoning 2nd/3rd sources.
            pending_verify = list(new_records)
            for _vpass in range(min(2, len(pending_verify))):
                if not unavailable or monotonic() >= verify_until - 4:
                    break
                batch_claims = run_verifier(pending_verify, verify_until, unavailable)
                if not batch_claims:
                    break
                semantic.extend(batch_claims)
                verified_eids = {c.evidence_id for c in batch_claims} | {eid for _, eid in reviewed}
                pending_verify = [item for item in pending_verify if item.id not in verified_eids]
                probe_mappings = verify(spec, [*evidence, *new_records], semantic, reviewed=reviewed, require_semantic=bool(verifier))
                probe_dec = evaluate(spec, probe_mappings, effective.sufficiency_threshold)
                unavailable = {row.requirement_id for row in probe_dec.requirements if row.score < 1}
            evidence.extend(new_records)
            mappings = verify(spec, evidence, semantic, reviewed=reviewed, require_semantic=bool(verifier))
            _emit_learning(
                "learning.evidence.evaluated",
                f"Evaluated {len(new_records)} newly fetched evidence item(s).",
                requirement_id=primary_target_id,
                evaluated_count=len(new_records),
            )
            _operation(stage, "verifying", "completed")
            stage("evaluating", 0, None)
            evaluation_started = monotonic()
            decision = evaluate(spec, mappings, effective.sufficiency_threshold)
            milliseconds["research_rksa"] = milliseconds.get("research_rksa", 0) + round((monotonic() - evaluation_started) * 1000)
            _emit_learning(
                "learning.requirement.coverage_updated",
                f"Coverage updated from {coverage_before:.1f}% to {decision.coverage:.1f}%.",
                requirement_id=primary_target_id,
                coverage_before=coverage_before,
                coverage_after=decision.coverage,
            )
            _operation(stage, "evaluating", "completed" if decision.sufficient else "gaps", **_decision_metrics(decision))
            if options.retain and effective.knowledge_retention and current_policy.knowledge_retention:
                stage("retaining", 0, None)
                previous_retained = len(set(retained))
                new_index = {row.id: row for row in new_records}
                if native:
                    db.execute(select(User.id).where(User.id == owner_id).with_for_update())
                count = db.scalar(select(func.count()).select_from(KnowledgeItem)
                                  .where(KnowledgeItem.owner_id == owner_id, KnowledgeItem.status == "active"))
                generation = ((effective.native_model,effective.native_digest)
                              if native and effective.native_model else None)
                embed_cache: dict[str, tuple[Any, str]] = {}
                approved_pairs = {(req.requirement_id, item_id) for req in decision.requirements
                                  if not req.contradictions for item_id in req.evidence_ids}
                for row in mappings:
                    item = new_index.get(row.evidence_id)
                    if (
                        item
                        and row.disposition == "supported"
                        and row.reason in {"anchored_semantic", "anchored_verified_source"}
                        and (row.requirement_id, row.evidence_id) in approved_pairs
                        and _off_domain_reason(clauses[row.requirement_id], item) is None
                    ):
                        indexed = None
                        emb_status = "skipped_unlicensed"
                        if item.source.license in knowledge.LICENSES:
                            if row.quote in embed_cache:
                                indexed, emb_status = embed_cache[row.quote]
                            elif not callable(embed):
                                emb_status = "queued" if generation else "skipped_unavailable"
                            elif indexed_new_items >= 12:
                                emb_status = "queued" if generation else "skipped_quota"
                            else:
                                allowance = min(10.0, (round_deadline if continuous else deadline) - monotonic())
                                if allowance <= 0:
                                    emb_status = "queued" if generation else "skipped_deadline"
                                else:
                                    indexed_new_items += 1
                                    try:
                                        indexed = call_io(lambda value=row.quote: embed(value, allowance), timeout=allowance)
                                        if indexed is not None and generation and (
                                            getattr(indexed, "model", None) != generation[0]
                                            or getattr(indexed, "digest", None) != generation[1]
                                        ):
                                            indexed = None
                                            emb_status = "queued"
                                        elif indexed is not None:
                                            emb_status = "generated"
                                        else:
                                            emb_status = "queued" if generation else "skipped_unavailable"
                                    except TimeoutError:
                                        emb_status = "queued" if generation else "failed_timeout"
                                    except ExternalCallCapacityError:
                                        emb_status = "queued" if generation else "failed_capacity"
                                    except Exception:
                                        emb_status = "queued" if generation else "failed_error"
                                    embed_cache[row.quote] = (indexed, emb_status)
                        target = clauses[row.requirement_id]
                        criterion = next(criterion for criterion in target.criteria if criterion.id == row.criterion_id)
                        result = knowledge.persist(
                            db, owner_id, clauses[row.requirement_id], item.source, row.quote,
                            effective.freshness_days, count=count, vector=indexed,
                            tags=[clauses[row.requirement_id].domain, clauses[row.requirement_id].topic],
                            related_case_ids=list(selected.keys())[:5],
                            embedding_status=emb_status, quota=effective.active_knowledge_quota, generation=generation,
                            verification={"policy": POLICY_VERSION if verifier else "akaa-deterministic/2",
                                          "model": verification_generation, "specification": spec.fingerprint,
                                          "criterion_scope": _criterion_scope(spec, target, criterion),
                                          "criterion_id": row.criterion_id, "verdict": "SUPPORTS",
                                          "status": "accepted", "contradiction": False},
                        )
                        if result:
                            count += result[1]
                            retained.append(result[0])
                            embedding_stats[emb_status] = embedding_stats.get(emb_status, 0) + 1
                            _emit_learning(
                                "learning.knowledge.retained",
                                f"Retained verified knowledge item {result[0]} ({emb_status}).",
                                requirement_id=row.requirement_id,
                                knowledge_id=result[0],
                                embedding_status=emb_status, quota=effective.active_knowledge_quota, generation=generation,
                            )
                db.commit()
                _operation(stage, "retaining", "completed" if len(set(retained)) > previous_retained else "skipped",
                           learning_retained=len(set(retained)), embedding_stats=dict(embedding_stats))

        after_supported, after_conflicts, after_scores = _progress_marker(decision)
        score_gained = any(after_scores.get(rid, 0) > before_scores.get(rid, 0) for rid in after_scores)
        progress = bool(after_supported - before_supported or before_conflicts - after_conflicts or score_gained)
        stagnant = 0 if progress else stagnant + 1
        if not progress and budget_state.auto_query_reformulation:
            for rid in target_req_ids:
                next_strat = strategy_by_req.get(rid, 0) + 1
                strategy_by_req[rid] = next_strat
                req_obj = clauses[rid]
                change_msg = (
                    f"Previous round for '{getattr(req_obj, 'title', req_obj.topic)}' did not increase coverage; "
                    f"switching search strategy (step {next_strat + 1}) with reformulated concepts."
                )
                strategy_changes_log.append({
                    "round": len(iterations) + 1,
                    "requirement_id": rid,
                    "previous_query": pending,
                    "next_strategy_index": next_strat,
                    "reason": change_msg,
                })
                _emit_learning(
                    "learning.research.strategy_changed",
                    change_msg,
                    requirement_id=rid,
                    previous_query=pending,
                    next_strategy_index=next_strat,
                )

        iter_record = {
            "iteration": len(iterations) + 1,
            **({"batch": batch.number} if batch else {}),
            "query": pending,
            "requirement_ids": target_req_ids,
            "strategy": active_plan.get("strategy"),
            "strategy_reason": active_plan.get("strategy_reason"),
            "source_ids": [row.id for row in new_records],
            "sources_found": len(new_sources),
            "coverage_before": coverage_before,
            "coverage": decision.coverage,
            "progress": progress,
            "elapsed_ms": round((monotonic() - began) * 1000),
        }
        iterations.append(iter_record)
        coverage_history.append({"round": len(iterations), "coverage": decision.coverage})
        refresh_budget()
        persist_research()
        _emit_learning(
            "learning.research.completed",
            f"Completed round {len(iterations)}: coverage {coverage_before:.1f}% -> {decision.coverage:.1f}%.",
            requirement_id=primary_target_id,
            iteration=len(iterations),
            progress=progress,
            coverage=decision.coverage,
        )
        termination = "sufficient_after_research" if decision.sufficient else "incomplete"
        knowledge.save_audit(db, owner_id, audit_id, {
            **audit_base,
            "decision": decision.model_dump(mode="json"),
            "iterations": list(iterations),
            "coverage_history": list(coverage_history),
            "research_budget": budget_state.to_dict(),
            "research_plans": research_plans_log[-20:],
            "rejected_queries": rejected_queries_log[-20:],
            "strategy_changes": strategy_changes_log[-20:],
            "retained_ids": sorted(set(retained)),
            "embedding_summary": dict(embedding_stats),
            "mappings": [row.model_dump(mode="json") for row in mappings],
            "learning_events": learning_events[-80:],
        })
        met_after = sum(1 for r in decision.requirements if r.score >= 1)
        _emit_live_snapshot(
            spec_obj=spec,
            active_phase="round_completed",
            active_message=(
                f"ค้นคว้ารอบที่ {len(iterations)} เสร็จแล้ว — ครบแล้ว {met_after} จาก {len(spec.requirements)} หัวข้อ"
                + (" (ความรู้เพียงพอแล้ว!)" if decision.sufficient else " กำลังค้นคว้าหัวข้อที่เหลือต่อ...")
            ),
            decision_obj=decision,
            evidence_list=evidence,
            mappings_list=mappings,
            iterations_list=iterations,
            found_sources=found,
            budget_obj=budget_state,
            active_req_ids=[],
            current_query=None,
            current_requirement_id=primary_target_id,
            current_requirement_title=primary_req_title,
            strategy_changes=strategy_changes_log,
            rejected_queries=rejected_queries_log,
            coverage_hist=coverage_history,
        )

    refresh_budget()
    persist_research()
    if not iterations:
        _operation(stage, "researching", "skipped")
    if not retained:
        _operation(stage, "retaining", "skipped")
    stage("synthesizing", 0, None)
    check()
    from backend.learning.evidence_integrity import (
        EvidenceEvaluationPolicy,
        KnowledgeStatus,
        build_knowledge_package,
        deduplicate_evidence_items,
        evaluate_evidence_5d,
        evaluate_unmapped_evidence_item,
    )
    verifier_diag["claims_accepted"] = sum(1 for m in mappings if m.disposition == "supported" and m.reason == "anchored_semantic")
    verifier_diag["claims_partial"] = sum(1 for m in mappings if m.disposition == "partial" and m.reason == "anchored_semantic_partial")
    verifier_diag["claims_rejected_invalid_quote"] = verifier_diag.get("claims_outside_excerpt", 0) + sum(
        1 for m in mappings if m.disposition == "rejected" and m.reason == "invalid_quote"
    )
    evidence, duplicates_removed = deduplicate_evidence_items(evidence)
    eval_policy = EvidenceEvaluationPolicy(sufficiency_threshold=effective.sufficiency_threshold)
    evaluations_5d = []
    supported_by_req_ev: dict[tuple[str, str], set[str]] = {}
    partial_by_req_ev: dict[tuple[str, str], set[str]] = {}
    contradiction_by_req_ev: set[tuple[str, str]] = set()
    for m in mappings:
        if m.disposition == "supported":
            supported_by_req_ev.setdefault((m.requirement_id, m.evidence_id), set()).add(m.criterion_id)
        elif m.disposition == "partial":
            partial_by_req_ev.setdefault((m.requirement_id, m.evidence_id), set()).add(m.criterion_id)
        elif m.disposition == "contradiction":
            contradiction_by_req_ev.add((m.requirement_id, m.evidence_id))
    families_by_requirement = {}
    evidence_index = {item.id:item for item in evidence}
    corroborating_per_req: dict[str, int] = {}
    for (rid, eid) in set(supported_by_req_ev) | set(partial_by_req_ev):
        crits = supported_by_req_ev.get((rid, eid), set()) | partial_by_req_ev.get((rid, eid), set())
        if crits:
            item = evidence_index.get(eid)
            if item is None:
                continue
            origins = []
            if item.kind == "knowledge" and isinstance(item.source,list):
                origins = [src.get("url","") for src in item.source if isinstance(src,dict)]
            elif item.kind == "source":
                origins = [getattr(item.source,"url","")]
            families = {urlsplit(url).hostname for url in origins if url}
            families.discard(None)
            seen = families_by_requirement.setdefault(rid,set())
            seen.update(families or {eid})
            corroborating_per_req[rid] = len(seen)
    case_titles = {row.id: row.blueprint.get("title", "") for _, row in selected.values()}
    evaluated_ids: set[str] = set()
    for req in spec.requirements:
        req_toks = _requirement_concept_tokens(req)
        mandatory_count = sum(1 for c in req.criteria if c.mandatory)
        for item in evidence:
            off_reason = _off_domain_reason(req, item)
            if off_reason is not None and item.domain == req.domain:
                # Explicitly evaluate off-domain fetched sources as REJECTED (never silently accepted!)
                evaluated_ids.add(item.id)
                ev_title = getattr(item.source, "title", "") if item.kind == "source" and item.source is not None else item.id
                evaluations_5d.append(evaluate_evidence_5d(
                    requirement=req,
                    item=item,
                    supported_criteria_count=0,
                    total_mandatory_criteria=mandatory_count,
                    corroborating_sources=0,
                    lexical_overlap=0.0,
                    freshness_days=effective.freshness_days,
                    policy=eval_policy,
                    has_contradiction=False,
                    title=ev_title,
                    domain_compatibility=0.0,
                    off_domain_reason=off_reason,
                ))
                continue
            if not _is_related(req, item):
                continue
            evaluated_ids.add(item.id)
            item_toks = tokens(item.text)
            shared_toks = req_toks & item_toks
            overlap = len(shared_toks) / max(1, len(req_toks | item_toks))
            supp_set = supported_by_req_ev.get((req.id, item.id), set())
            part_set = partial_by_req_ev.get((req.id, item.id), set()) - supp_set
            supp_count = len(supp_set) + 0.5 * len(part_set)
            ev_title = ""
            if item.kind == "experience" and item.id.startswith("experience:"):
                cid = item.id.split(":")[1] if len(item.id.split(":")) >= 2 else ""
                ev_title = case_titles.get(cid, cid)
            elif item.kind == "source" and item.source is not None:
                ev_title = getattr(item.source, "title", "")
            elif item.kind == "knowledge" and isinstance(item.source, list) and item.source and isinstance(item.source[0], dict):
                ev_title = str(item.source[0].get("title") or "")
            dom_compat = 1.0 if (item.domain == req.domain and (len(shared_toks) >= 2 or item.kind == "experience" or supp_count > 0)) else (
                0.75 if len(shared_toks) >= 3 else 0.5 if len(shared_toks) >= 1 else 0.0
            )
            if item.kind == "knowledge":
                dom_compat = _knowledge_compatibility(req, item)
            evaluations_5d.append(evaluate_evidence_5d(
                requirement=req,
                item=item,
                supported_criteria_count=supp_count,
                total_mandatory_criteria=mandatory_count,
                corroborating_sources=corroborating_per_req.get(req.id, 0),
                lexical_overlap=overlap,
                freshness_days=effective.freshness_days,
                policy=eval_policy,
                has_contradiction=(req.id, item.id) in contradiction_by_req_ev,
                title=ev_title,
                domain_compatibility=dom_compat,
                off_domain_reason=None,
            ))

    # Guarantee ZERO silently unclassified evidence items (Part 7.3 accounting invariant)
    for item in evidence:
        if item.id in evaluated_ids:
            continue
        ev_title = ""
        if item.kind == "experience" and item.id.startswith("experience:"):
            cid = item.id.split(":")[1] if len(item.id.split(":")) >= 2 else ""
            ev_title = case_titles.get(cid, cid)
        elif item.kind == "source" and item.source is not None:
            ev_title = getattr(item.source, "title", "")
        elif item.kind == "knowledge" and isinstance(item.source, list) and item.source and isinstance(item.source[0], dict):
            ev_title = str(item.source[0].get("title") or "")
        if item.reason in {"stale", "archived", "stale_or_no_current_reference"}:
            unmapped_status = KnowledgeStatus.EXPIRED
            unmapped_reason = item.reason
        elif not spec.requirements:
            unmapped_status = KnowledgeStatus.PENDING_EVALUATION if item.kind == "experience" else KnowledgeStatus.INELIGIBLE
            unmapped_reason = "advisory_experience_not_required_for_gate" if item.kind == "experience" else "domain_knowledge_not_required"
        else:
            unmapped_status = KnowledgeStatus.INELIGIBLE
            unmapped_reason = item.reason or "off_topic_or_unrelated_domain"
        evaluations_5d.append(evaluate_unmapped_evidence_item(
            item=item,
            reason=unmapped_reason,
            status=unmapped_status,
            title=ev_title,
        ))
    knowledge_package = build_knowledge_package(
        spec=spec,
        decision=decision,
        evidence=evidence,
        mappings=mappings,
        evaluations=evaluations_5d,
        iterations=iterations,
        termination=termination,
    )
    if decision.sufficient:
        _emit_learning(
            "learning.sufficiency.passed",
            f"Knowledge Sufficiency PASSED ({knowledge_package.sufficiency_status.value}, coverage={decision.coverage:.1f}%).",
            sufficiency_status=knowledge_package.sufficiency_status.value,
            coverage=decision.coverage,
        )
    used = _selected_evidence(decision)
    sc = knowledge_package.status_counts
    eval_parts = [f"{sc[k]} {k}" for k in (
        "accepted", "rejected", "pending", "insufficient", "expired", "ineligible", "unmapped", "evaluation_error"
    ) if sc.get(k, 0) > 0 or k in ("accepted", "rejected")]
    learning_sequence = [
        {"step": 1, "id": "analyze_requirements", "status": "completed",
         "detail": f"{len(spec.requirements)} domain + {len(spec.non_domain_requirements)} non-domain atomic requirements"},
        {"step": 2, "id": "search_experience_memory", "status": "completed",
         "detail": f"{candidate_total} experience candidate(s), {len(memories)} knowledge item(s), {len(patterns)} pattern(s)"},
        {"step": 3, "id": "evaluate_internal_evidence", "status": "completed" if evidence else "skipped",
         "detail": "no domain knowledge required" if not spec.requirements else f"initial coverage {initial['coverage']:.1f}%"},
        {"step": 4, "id": "identify_knowledge_gaps", "status": "completed",
         "detail": f"{sum(r['score'] < 1 for r in initial['requirements'])} gap(s) identified"},
        {"step": 5, "id": "search_external_sources", "status": "completed" if iterations else "skipped",
         "detail": f"{len(iterations)} iteration(s), {len(found)} external source(s)" if iterations else f"skipped ({termination})"},
        {"step": 6, "id": "evaluate_new_evidence", "status": "completed" if (found or evidence) else "skipped",
         "detail": ", ".join(eval_parts)},
        {"step": 7, "id": "persist_verified_knowledge", "status": "completed" if retained else "skipped",
         "detail": f"{len(set(retained))} verified knowledge item(s) retained"},
        {"step": 8, "id": "reevaluate_knowledge_sufficiency", "status": "completed",
         "detail": f"{knowledge_package.sufficiency_status.value} ({knowledge_package.sufficiency_detail_status.value}, {decision.coverage:.1f}%)"},
        {"step": 9, "id": "deliver_knowledge_package", "status": "completed",
         "detail": f"Delivered KnowledgePackage with {len(knowledge_package.accepted_evidence)} accepted item(s) and {len(knowledge_package.missing_requirements)} gap(s)"},
    ]
    final_remaining_req_count = sum(
        1 for row in decision.requirements
        if row.score < 1 and (spec.version < 2 or clauses[row.requirement_id].is_required)
    )
    final_stagnation = evaluate_stagnation(
        stagnant_rounds=stagnant,
        stagnation_threshold=budget_state.stagnation_threshold,
        iterations=iterations,
        off_domain_rejections=off_domain_rejections,
        duplicate_sources=duplicate_sources_seen,
        contradictions_count=sum(len(r.contradictions) for r in decision.requirements),
        verifier_errors=len(verifier_diag.get("errors") or ()),
        remaining_requirements=final_remaining_req_count,
    )
    audit = {
        **audit_base,
        "decision": decision.model_dump(mode="json"),
        "evidence": [{"id": row.id, "kind": row.kind, "topic": row.topic, "domain": row.domain,
                      "provenance": row.source.model_dump(mode="json", exclude={"excerpt", "query"})
                          if row.kind == "source" else row.source,
                      "reason": row.reason} for row in {r.id: r for r in evidence}.values()],
        "mappings": [row.model_dump(mode="json") for row in mappings],
        "iterations": iterations,
        **({"queried": sorted(queried), "strategy_by_req": strategy_by_req, "stagnant_rounds": stagnant} if continuous else {}),
        "coverage_history": coverage_history,
        "research_budget": budget_state.to_dict(),
        "research_attempts": {"queries_attempted": diagnostics.queries_attempted, "search_succeeded": diagnostics.search_succeeded,
                              "documents_attempted": diagnostics.documents_attempted, "unique_sources": len(found),
                              "page_outcomes": dict(Counter(page.outcome for page in diagnostics.pages)),
                              "queries": [query.model_dump(mode="json", exclude_none=True) for query in diagnostics.queries],
                              "pages": [page.model_dump(mode="json", exclude_none=True) for page in diagnostics.pages],
                              "seconds_allowed": round(duration, 3)},
        "research_plans": research_plans_log[-20:],
        "rejected_queries": rejected_queries_log[-20:],
        "strategy_changes": strategy_changes_log[-20:],
        "stagnation": final_stagnation,
        "termination": termination,
        "retained_ids": sorted(set(retained)),
        "embedding_summary": dict(embedding_stats),
        "verifier_diagnostics": verifier_diag,
        "query_embedding_status": embedding_status,
        "requirement_diagnostics": _requirement_diagnostics(spec, evidence, mappings),
        "learning_sequence": learning_sequence,
        "learning_events": learning_events[-100:],
        "evidence_summary": {
            "retrieved": sc["retrieved"],
            "evaluated": sc["evaluated"],
            "unmapped": sc["unmapped"],
            "eligible": sc["accepted"] + sc["pending"] + sc["insufficient"],
            **sc,
            "duplicates_removed": duplicates_removed,
        },
        "sufficiency_status": knowledge_package.sufficiency_status.value,
        "sufficiency_detail_status": knowledge_package.sufficiency_detail_status.value,
        "gate_block_reason": knowledge_package.gate_block_reason,
        "sufficiency_breakdown": knowledge_package.sufficiency_breakdown,
        "knowledge_package": knowledge_package.model_dump(mode="json"),
        "timing_ms": {**milliseconds, "total": round((monotonic() - started) * 1000)},
        "retrieval": method,
        "retrieval_diagnostics": {"profile": effective.retrieval_profile, "queries": route_diagnostics},
        "used_evidence_ids": sorted(used),
        "team_validation": "pending",
    }
    knowledge.save_audit(db, owner_id, audit_id, audit, [key.split(":", 1)[1] for key in used if key.startswith("knowledge:")])
    shortlist = sorted(selected.values(), key=lambda row: (-row[0].score, row[0].id))[:2]
    research_state = {
        "internal_sufficient": "not_needed", "not_required": "not_needed",
        "sufficient_after_research": "completed",
        "research_deadline": "budget_exhausted", "research_budget": "budget_exhausted",
        "research_unavailable": "unavailable",
        "no_progress": "no_useful_sources", "no_more_topics": "no_useful_sources", "strategy_exhausted": "no_useful_sources",
        "paused": "paused", "stopped": "stopped",
    }.get(termination, termination)
    limits = [label for label, active in (
        ("time", termination == "research_deadline" if continuous else diagnostics.time_limit_reached),
        ("pages", diagnostics.documents_attempted >= max_docs if continuous else diagnostics.page_limit_reached),
        ("queries", len(queried) >= max_queries),
        ("iterations", len(iterations) >= max_iters and not decision.sufficient),
        ("stagnation", termination == "no_progress"),
    ) if active]
    recommendation = LearningEvidence(
        schema_version=3,
        akaa=audit,
        recommendation_id=audit_id,
        retrieval=method,
        analysis=analysis,
        decision="sufficient" if decision.sufficient else "partial" if decision.coverage else "insufficient",
        research=research_state,
        candidate_count=candidate_total,
        rejected_count=rejected_total,
        rejected=list(rejected.values())[:5],
        matches=sorted(matches.values(), key=lambda row: (-row.score, row.id))[:5],
        selected_case_ids=[match.id for match, _ in shortlist],
        selected_cases=[match for match, _ in shortlist],
        sources=found[:24],
        included_source_hashes=[row.source.content_hash for row in evidence
                                if row.kind == "source" and row.id in used][:12],
        gaps=[row.requirement_id for row in decision.requirements if row.score < 1][:24],
        limitations=knowledge_package.limitations,
        queries_attempted=diagnostics.queries_attempted,
        documents_attempted=diagnostics.documents_attempted,
        elapsed_ms=audit["timing_ms"]["total"],
        thresholds=RetrievalThresholds(
            sufficient=effective.reuse_threshold,
            partial=PARTIAL_THRESHOLD,
            partial_with_facets=PARTIAL_FACET_THRESHOLD,
            candidate_limit=effective.candidate_limit,
        ),
        research_trace=ResearchEvidence(
            provider=search_provider_display_name(search),
            queries=diagnostics.queries[:40],
            pages=diagnostics.pages[:60],
            discovered=diagnostics.discovered,
            extracted=sum(item.outcome in {"extracted", "duplicate", "off_topic"} for item in diagnostics.pages),
            limits_reached=limits,
            service_error=diagnostics.service_error,
        ),
    )
    return LearningRecommendation(
        requirements=requirement,
        evidence=recommendation,
        blueprints=[{"case": match.id, **case.blueprint} for match, case in shortlist],
    ), vector
