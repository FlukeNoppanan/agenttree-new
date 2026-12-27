"""Adaptive Open-Domain External Research Planner, Query Validator, Reformulator & Budget Controller.

Implements Parts 5 & 6:
  - Per-requirement ResearchPlan grounded in DomainDescriptor & requirement concepts
  - Pre-dispatch Search Query Validation (Brief <-> Domain <-> Requirement <-> Query alignment)
  - Multi-strategy Query Reformulation on empty/off-domain/stagnant results
  - Stagnation Detection (duplicate sources/queries, off-domain drift, rejections, contradictions)
  - Configurable Research Modes (standard / extended / continuous) & bounded Budget Extensions
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

from pydantic import Field

from backend.learning.contracts import Contract, LearningPolicy
from backend.learning.requirements import FACETS, TOPICS, private_text
from backend.learning.retrieval import tokens

ResearchMode = Literal["standard", "extended", "continuous"]

# System-level safety ceilings that even extended/continuous mode cannot exceed
SYSTEM_MAX_ITERATIONS = 30
SYSTEM_MAX_QUERIES = 40
SYSTEM_MAX_DOCUMENTS = 60
SYSTEM_MAX_DURATION_SECONDS = 600
SYSTEM_MAX_BUDGET_EXTENSIONS = 20

# Preset profiles (recommended defaults per mode; admin policy overrides apply within safety caps)
RESEARCH_MODE_PRESETS: dict[str, dict[str, Any]] = {
    "standard": {
        "research_iterations": 3,
        "search_queries": 4,
        "fetched_documents": 6,
        "research_seconds": 45,
        "per_requirement_budget": 2,
        "stagnation_threshold": 2,
    },
    "extended": {
        "research_iterations": 6,
        "search_queries": 10,
        "fetched_documents": 14,
        "research_seconds": 120,
        "per_requirement_budget": 4,
        "stagnation_threshold": 3,
    },
    "continuous": {
        "research_iterations": 12,
        "search_queries": 20,
        "fetched_documents": 28,
        "research_seconds": 300,
        "per_requirement_budget": 6,
        "stagnation_threshold": 4,
    },
}

_OFF_DOMAIN_IT_QUERY_RE = re.compile(
    r"\b(?:network\s+and\s+server\s+infrastructure|azure\s+networking|cisco|juniper|fortinet|"
    r"vlan\s+segmentation|ip\s+addressing|subnetting|dhcp|dns|bgp|ospf|firewall\s+acl|kubernetes|microservices)\b",
    re.I,
)

_QUERY_STOPWORDS = frozenset({
    "and", "the", "for", "with", "from", "into", "that", "this", "official", "guidelines",
    "best", "practices", "reference", "architecture", "validation", "review", "criteria",
    "design", "responsibilities", "methodology", "standards", "research", "study", "technical",
    "guide", "framework", "system", "team", "teams", "agent", "agents", "using",
    "required", "requirement", "requirements", "must", "should", "include", "including", "provide", "ensure",
    "deliver", "build", "create", "test", "tests", "evidence", "please", "need", "general", "unknown",
    "workflow", "roles", "role", "monitoring", "protocol", "scientific", "quality", "assessment", "documentation",
    "verify", "verifies", "confirm", "show", "explain",
    "are", "was", "will", "can", "which", "when", "where", "have", "has", "each", "all",
    "root", "manager", "specialist", "specialists", "architect", "agenttree", "ollama", "local", "cloud",
    "model", "models", "orchestration", "multi-agent", "multiagent", "cto", "ctos", "define", "defined",
    "specify", "consists", "composition", "structure", "three", "exactly", "name", "named", "public",
    "sources", "runtime", "execution", "deliverable", "format", "constraints", "operational", "contract",
    "capability", "capabilities", "team_structure", "runtime_requirement", "output_contract", "domain_knowledge",
    "dot-sleep", "dot_sleep", "dot-long", "dot_long", "fix-verify", "fix_verify", "final-fix", "final_fix", "e2e-fix", "e2e_fix",
    "three-role", "four-role", "five-role", "recommendations", "recommendation", "implementation", "actual",
    "public-reference", "evidence-based", "checklist", "academic", "expert",
})

_QUERY_BRACKET_TAG_RE = re.compile(r"\[[A-Za-z0-9][A-Za-z0-9_\- ]{1,40}\]")
_QUERY_TEST_CODE_RE = re.compile(r"\b(?:QA|TEST|RUN|CASE|BENCH|CHK|E2E)[-_]\d+(?:[-_][A-Za-z0-9]+)*\b", re.I)
_QUERY_META_LEAK_RE = re.compile(
    r"(?:\[[A-Za-z0-9_\- ]{2,40}\]|"
    r"\b(?:QA|TEST|RUN|CASE|BENCH|CHK|E2E)[-_]\d+(?:[-_][A-Za-z0-9]+)*\b|"
    r"\b(?:agenttree|dot[-_ ]?sleep|dot[-_ ]?long|fix[-_ ]?verify|final[-_ ]?fix|e2e[-_ ]?fix|"
    r"team_structure|runtime_requirement|output_contract|domain_knowledge|"
    r"multi[- ]?agent\s+orchestration|ai\s+team\s+(?:design|evaluation)|"
    r"team\s+evaluation|for\s+ctos?|\bctos?\b|root\s+manager\s+specialist|root\s+management\s+app|"
    r"three[- ]role|four[- ]role|five[- ]role|general\s+recommendations?\s+only|recommendations?\s+only|"
    r"no\s+actual\s+implementation|local\s+ollama(?:\s+models?)?|ollama\s+models?)\b|"
    r"ออกแบบทีม|จัดทำเช็กลิสต์จากหลักฐานสาธารณะ|อ้างอิงแหล่งวิชาการหรือหน่วยงานรัฐ|เน้นคำแนะนำทั่วไป|ไม่ลงมือปฏิบัติจริง)",
    re.I,
)
_QUERY_STRIP_META_PHRASES_RE = re.compile(
    r"(?:\[[A-Za-z0-9_\- ]{2,40}\]|"
    r"\b(?:QA|TEST|RUN|CASE|BENCH|CHK|E2E)[-_]\d+(?:[-_][A-Za-z0-9]+)*\b|"
    r"design\s+an?\s+(?:(?:three|four|five|six|\d+)[- ]role\s+)?(?:expert\s+)?team(?:\s+of\s+\d+\s*\w*)?\s+to\s+(?:produce|create|build|develop|prepare)\s+(?:an?\s+)?(?:evidence[- ]based\s+)?(?:public[- ]reference\s+)?(?:checklist|guide|report|framework|plan)\s+(?:for|on|about)\s*|"
    r"ออกแบบทีมผู้เชี่ยวชาญ(?:\s*\d+\s*(?:คน|ตัว|บทบาท))?(?:\s*เพื่อ(?:จัดทำ|สร้าง|วางแผน)(?:เช็กลิสต์|คู่มือ|รายงาน|แนวทาง)(?:จากหลักฐานสาธารณะ)?(?:\s*(?:เรื่อง|เกี่ยวกับ|สำหรับ))?)?|"
    r"จัดทำเช็กลิสต์จากหลักฐานสาธารณะ(?:\s*(?:เรื่อง|เกี่ยวกับ|สำหรับ))?|"
    r"use\s+official\s+or\s+academic\s+sources?(?:\s*,?\s*general\s+recommendations?\s+only)?|"
    r"general\s+recommendations?\s+only|recommendations?\s+only|no\s+actual\s+implementation|"
    r"อ้างอิงแหล่ง(?:วิชาการ|ข้อมูล)(?:หรือหน่วยงานรัฐ)?|เน้นคำแนะนำทั่วไป|ไม่ลงมือปฏิบัติจริง|"
    r"\b(?:agenttree|dot[-_ ]?sleep|dot[-_ ]?long|fix[-_ ]?verify|final[-_ ]?fix|e2e[-_ ]?fix|"
    r"team_structure|runtime_requirement|output_contract|domain_knowledge|multi[- ]?agent|orchestration|"
    r"ai\s+team|team\s+evaluation|for\s+ctos?|ctos?|local\s+ollama|ollama|root\s+manager\s+specialist|"
    r"three[- ]role|four[- ]role|five[- ]role)\b|"
    r"\b(?:architect)\s*\d*\b)",
    re.I,
)
# Standalone internal role tokens that should be stripped unless part of a legitimate domain phrase
# (e.g., "password manager", "plant root", "root canal", "root cause").
_PROTECTED_ROLE_PHRASE_RE = re.compile(
    r"\b(?:password\s+manager|package\s+manager|window\s+manager|plant\s+root|tree\s+root|"
    r"root\s+cause|root\s+canal|root\s+zone|root\s+system|square\s+root)\b",
    re.I,
)
_STANDALONE_ROLE_RE = re.compile(r"\b(?:root|manager|specialist|specialists)\b", re.I)


def sanitize_search_query(value: str, limit: int = 160) -> str:
    """Deterministically strip AgentTree orchestration/meta terms and test tags from outbound search queries."""
    text = _QUERY_BRACKET_TAG_RE.sub(" ", value or "")
    text = _QUERY_STRIP_META_PHRASES_RE.sub(" ", text)
    # Protect legitimate domain phrases containing 'root' or 'manager' before stripping AgentTree role words
    placeholders: list[tuple[str, str]] = []

    def _stash(match: re.Match[str]) -> str:
        token = f"__DOMPHRASE{len(placeholders)}__"
        placeholders.append((token, match.group(0)))
        return token

    text = _PROTECTED_ROLE_PHRASE_RE.sub(_stash, text)
    text = _STANDALONE_ROLE_RE.sub(" ", text)
    for token, original in placeholders:
        text = text.replace(token, original)
    cleaned = " ".join(text.split()).strip()
    return private_text(cleaned, limit).strip()


class ResearchPlan(Contract):
    requirement_id: str
    target_title: str
    missing_knowledge: list[str] = Field(default_factory=list)
    search_objective: str
    primary_query: str
    alternative_queries: list[str] = Field(default_factory=list)
    preferred_source_types: list[str] = Field(default_factory=list)
    excluded_domains: list[str] = Field(default_factory=list)
    expected_evidence: list[str] = Field(default_factory=list)
    strategy: str = "initial_targeted"
    strategy_reason: str = ""


class QueryValidationDecision(Contract):
    valid: bool
    query: str
    reason: str = ""
    rejection_code: str | None = None
    aligned_concepts: list[str] = Field(default_factory=list)


@dataclass
class ResearchBatch:
    number: int
    round_limit: int
    query_limit: int
    document_limit: int
    deadline: float

    def exhausted(self, *, rounds: int, queries: int, documents: int, now: float) -> bool:
        return (
            rounds >= self.round_limit or queries >= self.query_limit
            or documents >= self.document_limit or now >= self.deadline
        )


@dataclass
class ResearchBudgetState:
    mode: ResearchMode
    max_iterations: int
    max_queries: int
    max_documents: int
    max_duration_seconds: int
    per_requirement_budget: int
    stagnation_threshold: int
    max_token_budget: int
    max_cost_budget_usd: float
    max_budget_extensions: int
    auto_query_reformulation: bool = True
    extensions_used: int = 0
    iterations_used: int = 0
    queries_used: int = 0
    documents_used: int = 0
    tokens_used: int = 0
    per_requirement_queries: dict[str, int] = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    batch_iterations: int = 2
    batch_queries: int = 2
    batch_documents: int = 8
    batch_seconds: int = 45
    batch_number: int = 0
    effective_attempt_seconds: float | None = None

    def renew_batch(self, *, now: float, deadline: float) -> ResearchBatch:
        self.batch_number += 1
        return ResearchBatch(
            number=self.batch_number,
            round_limit=min(self.max_iterations, self.iterations_used + self.batch_iterations),
            query_limit=min(self.max_queries, self.queries_used + self.batch_queries),
            document_limit=min(self.max_documents, self.documents_used + self.batch_documents),
            deadline=min(deadline, now + self.batch_seconds),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "max_iterations": self.max_iterations,
            "max_queries": self.max_queries,
            "max_documents": self.max_documents,
            "max_duration_seconds": self.max_duration_seconds,
            "per_requirement_budget": self.per_requirement_budget,
            "stagnation_threshold": self.stagnation_threshold,
            "max_token_budget": self.max_token_budget,
            "max_cost_budget_usd": self.max_cost_budget_usd,
            "max_budget_extensions": self.max_budget_extensions,
            "extensions_used": self.extensions_used,
            "iterations_used": self.iterations_used,
            "queries_used": self.queries_used,
            "documents_used": self.documents_used,
            "tokens_used": self.tokens_used,
            "remaining_iterations": max(0, self.max_iterations - self.iterations_used),
            "remaining_queries": max(0, self.max_queries - self.queries_used),
            "remaining_documents": max(0, self.max_documents - self.documents_used),
            "per_requirement_queries": dict(self.per_requirement_queries),
            **({
                "batch": {
                    "number": self.batch_number,
                    "iterations": self.batch_iterations,
                    "queries": self.batch_queries,
                    "documents": self.batch_documents,
                    "seconds": self.batch_seconds,
                },
                "elapsed_seconds": round(self.elapsed_seconds, 2),
                "remaining_seconds": round(max(0, self.max_duration_seconds - self.elapsed_seconds), 2),
                "effective_attempt_seconds": self.effective_attempt_seconds,
            } if self.mode == "continuous" else {}),
        }


def resolve_research_budget(
    policy: LearningPolicy,
    *,
    mode_override: str | None = None,
    prior_iterations: int = 0,
    prior_queries: int = 0,
    extensions_used: int = 0,
    extra_iterations: int = 0,
    extra_queries: int = 0,
    extra_documents: int = 0,
    extra_seconds: int = 0,
    prior_budget: dict[str, Any] | None = None,
    continuous_limits: Any = None,
) -> ResearchBudgetState:
    """Compute bounded research budget from LearningPolicy + mode + explicit extension."""
    mode: ResearchMode = (
        mode_override  # type: ignore[assignment]
        if mode_override in RESEARCH_MODE_PRESETS
        else getattr(policy, "research_mode", "standard")
    )
    if mode not in RESEARCH_MODE_PRESETS:
        mode = "standard"
    preset = RESEARCH_MODE_PRESETS[mode]

    # When mode is explicitly extended/continuous, scale up at least to preset while respecting admin caps & system ceilings
    base_iters = max(policy.research_iterations, preset["research_iterations"]) if mode != "standard" else policy.research_iterations
    base_queries = max(policy.search_queries, preset["search_queries"]) if mode != "standard" else policy.search_queries
    base_docs = max(policy.fetched_documents, preset["fetched_documents"]) if mode != "standard" else policy.fetched_documents
    base_secs = max(policy.research_seconds, preset["research_seconds"]) if mode != "standard" else policy.research_seconds

    previous = prior_budget if mode == "continuous" and (prior_budget or {}).get("mode") == "continuous" else {}
    requested = continuous_limits.model_dump(exclude_none=True) if mode == "continuous" and continuous_limits else {}
    if mode == "continuous":
        base_iters = int(previous.get("max_iterations") or min(base_iters, requested.get("iterations", base_iters)))
        base_queries = int(previous.get("max_queries") or min(base_queries, requested.get("queries", base_queries)))
        base_docs = int(previous.get("max_documents") or min(base_docs, requested.get("documents", base_docs)))
        base_secs = int(previous.get("max_duration_seconds") or min(base_secs, requested.get("duration_seconds", base_secs)))

    max_iters = min(SYSTEM_MAX_ITERATIONS, base_iters + extra_iterations if mode == "continuous" else max(base_iters, prior_iterations + max(extra_iterations, 0)))
    max_queries = min(SYSTEM_MAX_QUERIES, base_queries + extra_queries if mode == "continuous" else max(base_queries, prior_queries + max(extra_queries, 0)))
    max_docs = min(SYSTEM_MAX_DOCUMENTS, base_docs + max(extra_documents, 0))
    max_secs = min(SYSTEM_MAX_DURATION_SECONDS, base_secs + max(extra_seconds, 0))

    if mode != "continuous" and extra_iterations > 0 and max_iters <= prior_iterations:
        max_iters = min(SYSTEM_MAX_ITERATIONS, prior_iterations + extra_iterations)
    if mode != "continuous" and extra_queries > 0 and max_queries <= prior_queries:
        max_queries = min(SYSTEM_MAX_QUERIES, prior_queries + extra_queries)

    return ResearchBudgetState(
        mode=mode,
        max_iterations=max(1, max_iters),
        max_queries=max(1, max_queries),
        max_documents=max(1, max_docs),
        max_duration_seconds=max(3, max_secs),
        per_requirement_budget=max(1, min(12, getattr(policy, "per_requirement_budget", preset["per_requirement_budget"]))),
        stagnation_threshold=max(1, min(10, getattr(policy, "stagnation_threshold", preset["stagnation_threshold"]))),
        max_token_budget=max(2000, getattr(policy, "max_token_budget", 32000)),
        max_cost_budget_usd=max(0.0, float(getattr(policy, "max_cost_budget_usd", 0.50))),
        max_budget_extensions=max(1, min(SYSTEM_MAX_BUDGET_EXTENSIONS, getattr(policy, "max_budget_extensions", 5))),
        auto_query_reformulation=bool(getattr(policy, "auto_query_reformulation", True)),
        extensions_used=extensions_used,
        iterations_used=prior_iterations,
        queries_used=prior_queries,
        documents_used=int(previous.get("documents_used") or 0),
        elapsed_seconds=float(previous.get("elapsed_seconds") or 0),
        batch_iterations=policy.continuous_batch_iterations,
        batch_queries=policy.continuous_batch_queries,
        batch_documents=policy.continuous_batch_documents,
        batch_seconds=policy.continuous_batch_seconds,
        batch_number=int((previous.get("batch") or {}).get("number") or 0),
        per_requirement_queries=dict(previous.get("per_requirement_queries") or {}),

    )


def _clean_phrase(value: str, limit: int = 120) -> str:
    base = sanitize_search_query(value or "", limit=limit + 40)
    cleaned = re.sub(r"[^\w\s\-\u0e00-\u0e7f]", " ", base)
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit].strip()


def _topic_terms(value: str) -> set[str]:
    return {term for term in tokens(value) if len(term) >= 3 and not term.isdecimal() and term not in _QUERY_STOPWORDS}


def _concept_seeds(req: Any, intent: dict[str, Any] | None) -> list[str]:
    """Gather clean, domain-authentic search concept phrases for a requirement."""
    seeds: list[str] = []
    # 1. Requirement-level search_concepts (from Learning Model or open-domain discovery)
    for term in getattr(req, "search_concepts", ()) or ():
        c = _clean_phrase(str(term), 80)
        if c and len(c) >= 3:
            seeds.append(c)
    # 2. Requirement-level required_knowledge
    for term in getattr(req, "required_knowledge", ()) or ():
        c = _clean_phrase(str(term), 80)
        if c and len(c) >= 3 and re.search(r"[A-Za-z]", c):
            seeds.append(c)
    # 3. DomainDescriptor search_concepts matching req.domain
    if isinstance(intent, dict):
        all_descs = []
        if isinstance(intent.get("primary_domain"), dict):
            all_descs.append(intent["primary_domain"])
        all_descs.extend(d for d in (intent.get("secondary_domains") or []) if isinstance(d, dict))
        for desc in all_descs:
            if desc.get("domain_name") == req.domain:
                for term in desc.get("search_concepts") or ():
                    c = _clean_phrase(str(term), 80)
                    if c and len(c) >= 3:
                        seeds.append(c)
        if not seeds and isinstance(intent.get("primary_domain"), dict):
            for term in intent["primary_domain"].get("search_concepts") or ():
                c = _clean_phrase(str(term), 80)
                if c and len(c) >= 3:
                    seeds.append(c)
    # 4. Legacy FACETS / TOPICS ONLY if req.domain genuinely exists in FACETS/TOPICS
    facet_entry = FACETS.get(req.domain, {}).get(req.topic)
    if facet_entry:
        seeds.append(_clean_phrase(facet_entry[0], 90))
    elif req.domain in TOPICS:
        seeds.append(_clean_phrase(TOPICS[req.domain][0], 90))
    # 5. Dynamic fallback from req.title / req.domain / req.subdomain (for unseen domains!)
    if not seeds:
        ascii_from_title = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", f"{getattr(req, 'title', '')} {req.description}")
        if ascii_from_title:
            seeds.append(" ".join(dict.fromkeys(ascii_from_title[:6])))
        dom_label = req.domain.replace("_", " ").strip()
        sub_label = (getattr(req, "subdomain", "") or req.topic or "").replace("_", " ").strip()
        if dom_label and dom_label not in {"general", "unknown", "needs classification"}:
            seeds.append(f"{dom_label} {sub_label}".strip() if sub_label and sub_label != dom_label else dom_label)
    # Model-generated concepts can consist solely of words such as "required".
    # Prefer phrases grounded in the requirement's actual wording, with its
    # meaningful words as a fallback for a sparse or low-quality descriptor.
    anchor = _clean_phrase(req.description, 500)
    relevant = _topic_terms(anchor)
    ordered = list(dict.fromkeys(word for word in anchor.split() if _topic_terms(word)))
    fallback = " ".join(ordered[:6])[:92]
    seeds = list(dict.fromkeys(" ".join(word for word in seed.split() if _topic_terms(word)) for seed in seeds))
    grounded = [seed for seed in seeds if len(_topic_terms(seed) & relevant) >= min(2, len(relevant))]
    if fallback:
        grounded.append(fallback)
    grounded.sort(key=lambda seed: -len(_topic_terms(seed) & relevant))
    references = re.findall(r"\b(?:IETF|NIST|ISO|RFC\s*\d+|IEEE|NASA)\b", anchor)
    has_non_ascii_desc = bool(re.search(r"[^\x00-\x7f]", anchor))
    raw_english_sources: list[str] = list(getattr(req, "search_concepts", ()) or ())
    if isinstance(intent, dict):
        pd = intent.get("primary_domain")
        if isinstance(pd, dict):
            raw_english_sources.extend(str(t) for t in (pd.get("search_concepts") or ()))
        for sd in (intent.get("secondary_domains") or ()):
            if isinstance(sd, dict) and sd.get("domain_name") == req.domain:
                raw_english_sources.extend(str(t) for t in (sd.get("search_concepts") or ()))
    english_concepts = [
        _clean_phrase(term, 80)
        for term in raw_english_sources
        if re.search(r"[A-Za-z]", str(term)) and not re.search(r"[\u0e00-\u0e7f]", str(term))
    ]
    english_concepts = list(dict.fromkeys(phrase for phrase in english_concepts if len(_topic_terms(phrase)) >= 2))
    if english_concepts and (
        (intent and intent.get("classification_source") == "learning_model" and not references)
        or (has_non_ascii_desc and not references)
    ):
        # Prefer authoritative English technical search concepts over raw Thai brief fragments
        # or translated copies. The dispatch validator still checks domain alignment and privacy.
        clean_non_thai_seeds = [s for s in seeds if s and not re.search(r"[\u0e00-\u0e7f]", s)]
        return list(dict.fromkeys([*english_concepts, *clean_non_thai_seeds, *grounded, *seeds]))
    if references and grounded:
        grounded.insert(0, " ".join(dict.fromkeys([*grounded[0].split(), *references]))[:120])
    return list(dict.fromkeys(seed for seed in [*grounded, *seeds] if seed))


def _preferred_sources_for_domain(domain_name: str) -> list[str]:
    low = (domain_name or "").casefold()
    if any(k in low for k in ("ecology", "environment", "bioacoustic", "ocean", "marine", "wildlife", "climate", "remote_sensing", "geospatial")):
        return ["academic_research", "government_publications", "university_publications", "international_organizations"]
    if any(k in low for k in ("astronomy", "archaeology", "agriculture", "food", "clinical", "medical", "biology")):
        return ["academic_research", "university_publications", "government_publications", "scientific_standards"]
    if any(k in low for k in ("network", "software", "security", "industrial")):
        return ["official_documentation", "industry_standards", "technical_publications", "academic_research"]
    return ["academic_research", "official_documentation", "industry_standards", "government_publications"]


def build_research_plan(
    req: Any,
    *,
    unsupported_criteria: tuple[str, ...] = (),
    intent: dict[str, Any] | None = None,
    tried_queries: set[str] | None = None,
    strategy_index: int = 0,
) -> ResearchPlan:
    """Create a domain-authentic ResearchPlan for a single missing requirement (Part 5.1 & 5.4)."""
    tried = tried_queries or set()
    seeds = _concept_seeds(req, intent)
    primary_seed = seeds[0] if seeds else _clean_phrase(req.domain.replace("_", " "), 80)
    secondary_seed = seeds[1] if len(seeds) > 1 else (
        _clean_phrase((getattr(req, "subdomain", "") or req.topic).replace("_", " "), 60) or primary_seed
    )
    extra_seed = next((seed for seed in seeds[2:] if len(_topic_terms(seed)) >= 2), primary_seed)
    specialist_seed = f"{primary_seed} {secondary_seed}"
    if intent and intent.get("classification_source") == "learning_model":
        primary_terms = _topic_terms(primary_seed)
        distinct = [seed for seed in seeds[1:] if len(_topic_terms(seed) - primary_terms) >= 2]
        if distinct:
            secondary_seed = specialist_seed = distinct[0]
            extra_seed = distinct[1] if len(distinct) > 1 else extra_seed

    needs_verif = any(c.endswith(":verification") for c in unsupported_criteria)
    needs_cap = any(c.endswith(":capability") for c in unsupported_criteria)
    tail_focus = (
        "validation criteria quality assessment"
        if needs_verif
        else "methodology roles workflow"
        if needs_cap
        else "standards guidelines"
    )
    named_reference = re.search(r"\b(IETF|RFC\s*\d+|NIST|IEEE|NASA)\b", req.description, re.I)
    publisher_sites = {"ietf": "rfc-editor.org", "rfc": "rfc-editor.org", "nist": "nist.gov",
                       "ieee": "ieee.org", "nasa": "nasa.gov"}
    subject = _clean_phrase(req.domain.replace("_", " "), 54)
    abbreviations = re.findall(r"\b[A-Z][A-Z0-9]{1,5}\b", primary_seed)
    if any(token.casefold() not in {*publisher_sites, "iso"} for token in abbreviations):
        domain_words = _topic_terms(subject)
        if domain_words and subject not in {"general", "unknown", "needs classification"} and not domain_words <= _topic_terms(primary_seed):
            primary_seed = f"{primary_seed} {subject}"
    source_seed = primary_seed
    if named_reference and re.search(r"[\u0e00-\u0e7f]", primary_seed):
        latin = list(dict.fromkeys(re.findall(r"\b[A-Za-z][A-Za-z0-9-]{2,}\b", req.description)))
        if len(latin) >= 3:
            source_seed = " ".join(latin[:7])

    # Distinct progressive strategies (Part 5.4 Query Reformulation)
    # Never append English "documentation" to a raw Thai/non-ASCII fragment; prefer clean technical suffix.
    initial_suffix = "guidelines standards" if re.search(r"[\u0e00-\u0e7f]", primary_seed) else "documentation"
    strategies: list[tuple[str, str, str]] = [
        (
            "initial_targeted",
            f"{primary_seed} {initial_suffix}".strip(),
            f"Targeted initial search for '{getattr(req, 'title', req.topic)}' using core domain concepts.",
        ),
        (
            "specialist_terminology",
            f"{specialist_seed} {tail_focus}".strip(),
            f"Refining search with specialist terminology ({secondary_seed}) to cover missing criteria.",
        ),
        (
            "academic_and_gov_sources",
            f"{primary_seed} scientific research monitoring protocol review",
            f"Switching to academic and government scientific publications for '{getattr(req, 'title', req.topic)}'.",
        ),
        (
            "subquestion_decomposition",
            f"{(extra_seed or secondary_seed)} {tail_focus} best practices".strip(),
            f"Decomposing requirement into a focused sub-question on '{extra_seed or secondary_seed}'.",
        ),
        (
            "broadened_discipline",
            f"{req.domain.replace('_', ' ')} {primary_seed} framework evaluation",
            f"Broadening query across parent discipline '{req.domain.replace('_', ' ')}' to escape stagnation.",
        ),
        (
            "evaluation_examples",
            f"{primary_seed} case examples false positives review",
            "Looking for worked examples and validation failures relevant to the requirement.",
        ),
        (
            "professional_references",
            f"{primary_seed} handbook systematic review reference",
            "Looking for summaries from professional or research sources.",
        ),
    ]
    if named_reference:
        publisher = publisher_sites[named_reference[1].casefold().split()[0].rstrip("0123456789")]
        strategies.insert(0, ("requested_publisher", f"{source_seed} site:{publisher}",
                              "Search the named publisher first, then reformulate if coverage is incomplete."))

    # Pick the first strategy starting from strategy_index whose query hasn't been tried yet
    chosen_idx = strategy_index % len(strategies)
    candidates: list[tuple[str, str, str]] = []
    for offset in range(len(strategies)):
        idx = (chosen_idx + offset) % len(strategies)
        sname, raw_q, sreason = strategies[idx]
        q_clean = sanitize_search_query(" ".join(raw_q.split()), 160)
        if q_clean and q_clean not in tried:
            candidates.append((sname, q_clean, sreason))
    if not candidates:
        sname, raw_q, sreason = strategies[chosen_idx]
        candidates.append((sname, sanitize_search_query(" ".join(raw_q.split()), 160), sreason))

    best_strategy, best_query, best_reason = candidates[0]
    alternatives = [q for _, q, _ in candidates[1:4]]

    excluded: list[str] = list(getattr(req, "excluded_contexts", ()) or ())
    if isinstance(intent, dict) and isinstance(intent.get("primary_domain"), dict):
        for ex in intent["primary_domain"].get("excluded_contexts") or ():
            if ex not in excluded:
                excluded.append(str(ex))

    missing_items = list(getattr(req, "required_knowledge", ()) or ()) or [getattr(req, "title", req.description[:120])]
    expected = list(getattr(req, "acceptance_criteria", ()) or ()) or [
        "Authoritative methodology or standard applicable to this requirement",
        "Concrete technical metrics, thresholds, or analytical methodology",
        "Verification, calibration, or quality assurance criteria",
    ]
    return ResearchPlan(
        requirement_id=req.id,
        target_title=getattr(req, "title", "") or req.description[:100],
        missing_knowledge=missing_items[:6],
        search_objective=f"Find verified authoritative evidence for {getattr(req, 'title', req.topic)} ({req.domain})",
        primary_query=best_query,
        alternative_queries=alternatives,
        preferred_source_types=_preferred_sources_for_domain(req.domain),
        excluded_domains=excluded[:10],
        expected_evidence=expected[:5],
        strategy=best_strategy,
        strategy_reason=best_reason,
    )


def validate_search_query(
    query: str,
    *,
    req: Any,
    brief: str,
    intent: dict[str, Any] | None = None,
    already_queried: set[str] | None = None,
) -> QueryValidationDecision:
    """Validate search query BEFORE dispatch (Part 5.2).

    Prevents off-domain queries (such as 'network and server infrastructure' on a mangrove brief)
    and near-duplicate queries from ever being sent to SearXNG.
    """
    q = " ".join((query or "").split()).strip()
    if len(q) < 4:
        return QueryValidationDecision(valid=False, query=q, reason="Query is empty or too short.", rejection_code="empty_query")
    if private_text(q, 160) != q or "[redacted]" in q.casefold():
        return QueryValidationDecision(valid=False, query="[redacted]", reason="Search terms contain private data.", rejection_code="private_query")

    if _QUERY_META_LEAK_RE.search(q):
        return QueryValidationDecision(
            valid=False,
            query=q,
            reason=f"Query '{q}' contains internal team-orchestration or harness meta terms.",
            rejection_code="meta_team_leak",
        )
    q_without_protected = _PROTECTED_ROLE_PHRASE_RE.sub(" ", q)
    if _STANDALONE_ROLE_RE.search(q_without_protected):
        return QueryValidationDecision(
            valid=False,
            query=q,
            reason=f"Query '{q}' leaks internal AgentTree role terms (root/manager/specialist).",
            rejection_code="meta_team_leak",
        )

    tried = already_queried or set()
    if q in tried:
        return QueryValidationDecision(valid=False, query=q, reason="Exact query was already executed.", rejection_code="duplicate_query")

    q_toks = _topic_terms(q)
    if not q_toks:
        return QueryValidationDecision(valid=False, query=q, reason="Query lacks meaningful domain terms.", rejection_code="generic_query")

    # Check near-duplicate (>85% overlap with prior query)
    for prev in sorted(tried):
        p_toks = _topic_terms(prev)
        if p_toks and (len(q_toks & p_toks) / max(1, len(q_toks | p_toks))) >= 0.85:
            return QueryValidationDecision(
                valid=False,
                query=q,
                reason=f"Query is nearly identical to previously executed query '{prev}'.",
                rejection_code="near_duplicate_query",
            )

    # Check excluded contexts & IT network drift on non-IT domains!
    req_domain = (getattr(req, "domain", "") or "").casefold()
    primary_domain = ""
    excluded_contexts: list[str] = list(getattr(req, "excluded_contexts", ()) or ())
    if isinstance(intent, dict) and isinstance(intent.get("primary_domain"), dict):
        primary_domain = str(intent["primary_domain"].get("domain_name") or "").casefold()
        excluded_contexts.extend(str(e) for e in (intent["primary_domain"].get("excluded_contexts") or ()))

    is_it_domain = req_domain in {"network", "enterprise_network", "software", "cybersecurity"} or primary_domain in {"network", "enterprise_network"}
    if not is_it_domain and _OFF_DOMAIN_IT_QUERY_RE.search(q):
        return QueryValidationDecision(
            valid=False,
            query=q,
            reason=f"Query '{q}' targets IT/network infrastructure which contradicts domain '{req_domain or primary_domain}'.",
            rejection_code="off_domain_query",
        )

    for ex in excluded_contexts:
        ex_toks = {t for t in tokens(ex.replace("_", " ")) if len(t) >= 4 and t not in _QUERY_STOPWORDS}
        if len(ex_toks) >= 2 and ex_toks <= q_toks:
            return QueryValidationDecision(
                valid=False,
                query=q,
                reason=f"Query collides with excluded context '{ex}'.",
                rejection_code="excluded_context_collision",
            )

    # Verify alignment with target requirement / domain concepts / brief
    anchor_text_parts = [
        req.domain.replace("_", " "),
        (getattr(req, "subdomain", "") or req.topic or "").replace("_", " "),
        getattr(req, "title", "") or "",
        req.description or "",
        " ".join(getattr(req, "search_concepts", ()) or ()),
        " ".join(getattr(req, "required_knowledge", ()) or ()),
        brief[:600],
    ]
    if isinstance(intent, dict) and isinstance(intent.get("primary_domain"), dict):
        pd = intent["primary_domain"]
        anchor_text_parts.extend([
            str(pd.get("display_name") or ""),
            " ".join(str(c) for c in (pd.get("search_concepts") or ())),
            " ".join(str(c) for c in (pd.get("relevant_concepts") or ())),
        ])
    facet_entry = FACETS.get(req.domain, {}).get(req.topic)
    if facet_entry:
        anchor_text_parts.append(facet_entry[0])
    elif req.domain in TOPICS:
        anchor_text_parts.append(TOPICS[req.domain][0])

    anchor_toks = _topic_terms(" ".join(anchor_text_parts))
    aligned = sorted(q_toks & anchor_toks)
    if not aligned:
        return QueryValidationDecision(
            valid=False,
            query=q,
            reason="Query shares zero concepts with the target requirement, domain descriptor, or user brief.",
            rejection_code="unaligned_query",
        )

    return QueryValidationDecision(
        valid=True,
        query=q,
        reason=f"Query aligned with domain '{req_domain}' via concepts: {', '.join(aligned[:6])}.",
        aligned_concepts=aligned[:10],
    )


def evaluate_stagnation(
    *,
    stagnant_rounds: int,
    stagnation_threshold: int,
    iterations: list[dict[str, Any]],
    off_domain_rejections: int = 0,
    duplicate_sources: int = 0,
    contradictions_count: int = 0,
    verifier_errors: int = 0,
    remaining_requirements: int = 0,
) -> dict[str, Any]:
    """Structured Stagnation Detection (Part 6.4) recommending strategy switch vs pause."""
    causes: list[str] = []
    if duplicate_sources >= 2:
        causes.append("duplicate_sources")
    if off_domain_rejections >= 2:
        causes.append("off_domain_results")
    if contradictions_count > 0:
        causes.append("unresolved_contradictions")
    if verifier_errors >= 2:
        causes.append("verifier_failure")
    recent_empty = sum(1 for it in iterations[-3:] if not it.get("source_ids"))
    if recent_empty >= 2:
        causes.append("poor_search_results")
    if not causes and stagnant_rounds > 0:
        causes.append("zero_coverage_gain")

    effective_threshold = max(stagnation_threshold, max(0, int(remaining_requirements)) * 2)
    stagnant = stagnant_rounds >= effective_threshold
    if stagnant and "off_domain_results" in causes:
        action = "reclassify_or_pause"
    elif stagnant:
        action = "pause_stagnant"
    elif stagnant_rounds >= 1:
        action = "switch_strategy"
    else:
        action = "continue"

    return {
        "stagnant": stagnant,
        "stagnant_rounds": stagnant_rounds,
        "threshold": effective_threshold,
        "base_threshold": stagnation_threshold,
        "remaining_requirements": max(0, int(remaining_requirements)),
        "causes": causes,
        "recommended_action": action,
    }
