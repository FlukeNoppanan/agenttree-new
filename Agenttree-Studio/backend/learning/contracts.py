"""Typed boundaries for the Studio learning subsystem."""

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
WORKSPACE_EVIDENCE_LIMIT = 100


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContinuousResearchLimits(Contract):
    duration_seconds: int | None = Field(default=None, ge=3, le=600)
    queries: int | None = Field(default=None, ge=1, le=40)
    documents: int | None = Field(default=None, ge=1, le=60)
    iterations: int | None = Field(default=None, ge=1, le=30)


class LearningOptions(Contract):
    knowledge_mode: Literal["legacy", "akaa"] = Field(default="legacy", exclude_if=lambda value: value == "legacy")
    external_research: bool = False
    retain: bool = True
    use_memory: bool = Field(default=True, exclude_if=lambda value: value is True)
    analysis_mode: Literal["automatic", "deterministic"] = Field(default="automatic", exclude_if=lambda value: value == "automatic")
    model_id: Annotated[str, StringConstraints(min_length=1, max_length=80)] | None = None
    research_mode: Literal["standard", "extended", "continuous"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    continuous_limits: ContinuousResearchLimits | None = Field(default=None, exclude_if=lambda value: value is None)


class RequirementAnalysis(Contract):
    objectives: list[Line] = Field(default_factory=list, max_length=8)
    deliverables: list[Line] = Field(default_factory=list, max_length=8)
    capabilities: list[Line] = Field(default_factory=list, max_length=8)
    functional_requirements: list[Line] = Field(default_factory=list, max_length=8)
    nonfunctional_requirements: list[Line] = Field(default_factory=list, max_length=8)
    technical_constraints: list[Line] = Field(default_factory=list, max_length=8)
    security_constraints: list[Line] = Field(default_factory=list, max_length=8)
    resources: list[Line] = Field(default_factory=list, max_length=8)
    review_strategy: Line | None = None
    preferences: list[Line] = Field(default_factory=list, max_length=8)
    assumptions: list[Line] = Field(default_factory=list, max_length=8)
    unresolved: list[Line] = Field(default_factory=list, max_length=8)
    optional_recommendations: list[Line] = Field(default_factory=list, max_length=8)


class Requirements(RequirementAnalysis):
    objective: Annotated[str, StringConstraints(max_length=6000)]
    language: Literal["en", "th"]
    category: str
    max_agents: int = Field(ge=3, le=12)
    budget: Literal["balanced", "low_cost"] = "balanced"
    explicit_constraints: list[str] = Field(default_factory=list)


class CaseMatch(Contract):
    id: str
    title: str
    score: float
    evidence: str
    reasons: list[str]
    score_kind: Literal["hybrid_relevance", "preliminary_relevance", "semantic_similarity", "lexical_overlap"] | None = None
    domain: str | None = None
    matched_facets: list[str] | None = None


class SourceEvidence(Contract):
    title: str
    url: str
    query: str
    content_hash: str
    retrieved_at: str
    reliability: Literal["primary", "public"]
    excerpt: str
    license: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ResearchPage(Contract):
    title: str
    domain: str
    query: str
    outcome: Literal["attempting", "dns_failure", "request_timeout", "fetch_failed", "unusable_text", "duplicate", "off_topic", "extracted"]
    source_hash: str | None = None
    fetch_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    extraction_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    request_budget_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    error: str | None = Field(default=None, exclude_if=lambda value: value is None)


class DiscoveredResearchPage(Contract):
    title: str
    domain: str


class ResearchQuery(Contract):
    query: str
    outcome: Literal["attempting", "completed", "failed"]
    discoveries: int | None = None
    results: list[DiscoveredResearchPage] = Field(default_factory=list, max_length=15)
    latency_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    request_budget_ms: int | None = Field(default=None, exclude_if=lambda value: value is None)
    error: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ResearchEvidence(Contract):
    provider: str | None = None
    queries: list[ResearchQuery] = Field(default_factory=list, max_length=40)
    pages: list[ResearchPage] = Field(default_factory=list, max_length=60)
    discovered: int = 0
    extracted: int = 0
    limits_reached: list[Literal["time", "queries", "pages", "iterations", "tokens", "stagnation"]] = Field(default_factory=list)
    service_error: Literal["busy", "search_failed", "unreachable"] | None = None


class RetrievalThresholds(Contract):
    sufficient: float
    partial: float
    partial_with_facets: float
    candidate_limit: int


class LearningEvidence(Contract):
    akaa: dict | None = Field(default=None, exclude_if=lambda value: value is None)
    schema_version: Literal[1, 2, 3] = 1
    recommendation_id: str | None = None
    candidate_count: int = 0
    rejected_count: int = 0
    rejected: list[CaseMatch] = Field(default_factory=list, max_length=5)
    selected_case_ids: list[str] = Field(default_factory=list, max_length=2)
    included_source_hashes: list[str] = Field(default_factory=list, max_length=12)
    gaps: list[str] = Field(default_factory=list, max_length=24)
    queries_attempted: int = 0
    documents_attempted: int = 0
    retained: bool = False
    analysis: Literal["structured_model", "deterministic"] = "deterministic"
    retrieval: Literal["semantic_hybrid", "lexical_metadata", "native_rrf"]
    decision: Literal["sufficient", "partial", "insufficient"]
    research: Literal["not_needed", "not_authorized", "unconfigured", "cache_hit", "completed", "unavailable", "no_safe_topic",
                      "admin_disabled", "user_disabled", "dns_failure", "budget_exhausted", "no_useful_sources",
                      "paused", "stopped"]
    matches: list[CaseMatch] = Field(default_factory=list, max_length=5)
    sources: list[SourceEvidence] = Field(default_factory=list, max_length=24)
    adaptation: list[Line] = Field(default_factory=list, max_length=8)
    limitations: list[Line] = Field(default_factory=list, max_length=8)
    elapsed_ms: int = 0
    thresholds: RetrievalThresholds | None = None
    selected_cases: list[CaseMatch] | None = None
    research_trace: ResearchEvidence | None = None
    retention_outcome: Literal["saved", "not_requested", "not_saved"] | None = None


class LearningRecommendation(Contract):
    requirements: Requirements
    evidence: LearningEvidence
    blueprints: list[dict] = Field(default_factory=list, max_length=3)


class ExperienceFeedback(Contract):
    expected_revision: int = Field(ge=1)
    rating: int | None = Field(default=None, ge=1, le=5)
    feedback: Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)] | None = None
    archived: bool | None = None


class LearningPolicy(Contract):
    retrieval_profile: Literal["legacy", "native"] = "legacy"
    native_model: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9._:/-]*$")
    native_digest: str = Field(default="", max_length=100, pattern=r"^[A-Za-z0-9._:-]*$")

    @model_validator(mode="after")
    def pinned_generation(self):
        if bool(self.native_model) != bool(self.native_digest):
            raise ValueError("Select both embedding model and build digest")
        return self

    native_candidates: int = Field(default=50, ge=20, le=100)
    native_exact_limit: int = Field(default=5000, ge=100, le=10000)
    native_ann_enabled: bool = False
    native_ef_search: int = Field(default=80, ge=40, le=320)
    native_ivf_probes: int = Field(default=16, ge=1, le=96)
    native_search_ms: int = Field(default=800, ge=100, le=3000)
    native_rank_mode: Literal["adaptive", "rrf", "weighted_rrf", "dense", "lexical"] = "adaptive"
    evidence_items: int = Field(default=40, ge=8, le=96)
    active_knowledge_quota: int = Field(default=1000, ge=1, le=1000000)
    memory_enabled: bool = True
    research_enabled: bool = False
    search_provider: Literal["searxng", "brave"] = "searxng"
    search_fallback_enabled: bool = True
    research_mode: Literal["standard", "extended", "continuous"] = "standard"
    sufficiency_threshold: float = Field(default=90, gt=0, le=100, allow_inf_nan=False)
    research_iterations: int = Field(default=3, ge=1, le=30)
    knowledge_retention: bool = True
    reuse_threshold: float = Field(default=.66, ge=.25, le=.95)
    candidate_limit: int = Field(default=240, ge=20, le=1000)
    search_queries: int = Field(default=2, ge=1, le=40)
    fetched_documents: int = Field(default=4, ge=1, le=60)
    research_seconds: int = Field(default=25, ge=3, le=600)
    request_seconds: int = Field(default=7, ge=1, le=30)
    response_bytes: int = Field(default=262144, ge=16384, le=2097152)
    freshness_days: int = Field(default=30, ge=1, le=90)
    max_token_budget: int = Field(default=32000, ge=2000, le=500000)
    max_cost_budget_usd: float = Field(default=0.50, ge=0.0, le=50.0, allow_inf_nan=False)
    continuous_batch_iterations: int = Field(default=2, ge=1, le=12)
    continuous_batch_queries: int = Field(default=2, ge=1, le=16)
    continuous_batch_documents: int = Field(default=8, ge=1, le=24)
    continuous_batch_seconds: int = Field(default=45, ge=3, le=240)
    per_requirement_budget: int = Field(default=3, ge=1, le=12)
    max_concurrent_research_tasks: int = Field(default=2, ge=1, le=6)
    stagnation_threshold: int = Field(default=3, ge=1, le=10)
    auto_query_reformulation: bool = True
    auto_checkpoint: bool = True
    auto_resume: bool = False
    max_budget_extensions: int = Field(default=5, ge=1, le=20)
