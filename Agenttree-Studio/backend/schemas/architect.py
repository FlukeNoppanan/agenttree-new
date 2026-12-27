"""Typed contracts for proposing a team and explicitly saving it as a Draft."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
import re

from backend.learning.contracts import LearningEvidence, LearningOptions
from backend.schemas.tree import AgentType, TreeDraftPayload, TreeValidationRead

MAX_AGENTS = 12
ShortLine = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
AgentKey = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]
ResourceKey = Annotated[str, StringConstraints(min_length=1, max_length=80)]
ToolKind = Literal["http_api", "mcp", "artifact", "builtin"]
ToolRisk = Literal["read_only", "write", "external_network"]
ProposedToolAction = Literal[
    "bind_existing",
    "install_catalog_package",
    "create_builtin",
    "create_artifact",
    "create_http_api",
    "create_streamable_http_mcp",
]

_PLACEHOLDER_OVERRIDES = frozenset({
    "test", "testing", "asdf", "asdfg", "asdfgh", "qwerty", "qwert", "zxcvb",
    "override", "skip", "bypass", "ok", "okay", "yes", "none", "n/a", "na",
    "todo", "tbd", "placeholder", "dummy", "aaa", "aaaa", "aaaaa", "sssss",
    "xxxxx", "12345", "123456", "12345678", "00000", "ทดสอบ", "ข้าม", "ผ่าน",
})


def validate_meaningful_override_reason(value: str) -> str:
    """Reject meaningless placeholder strings (e.g. 'sssss', '12345', keyboard mash) on gate overrides."""
    cleaned = " ".join((value or "").strip().split())
    if len(cleaned) < 10:
        raise ValueError(
            "Override reason must be a meaningful explanation of at least 10 characters "
            "(placeholders such as 'sssss' or 'test' are rejected)."
        )
    folded = cleaned.casefold()
    if folded in _PLACEHOLDER_OVERRIDES:
        raise ValueError("Override reason cannot be a placeholder word; explain why proceeding with gaps is acceptable.")
    letters = re.findall(r"[A-Za-zก-๙]", cleaned)
    if len(letters) < 6:
        raise ValueError("Override reason must contain meaningful text, not just numbers or symbols.")
    unique_letters = {ch.casefold() for ch in letters}
    if len(unique_letters) < 4:
        raise ValueError("Override reason appears to repeat characters (e.g. 'sssss'); provide a real justification.")
    if re.search(r"(.)\1{4,}", folded):
        raise ValueError("Override reason contains repeated character padding; provide a genuine justification.")
    tokens = [tok for tok in re.findall(r"[A-Za-z0-9ก-๙]+", cleaned) if len(tok) >= 2]
    # Thai prose may omit spaces, so require either >=2 words OR >=12 Thai characters with >=6 unique chars
    has_thai_phrase = len(re.findall(r"[ก-๙]", cleaned)) >= 12 and len(unique_letters) >= 6
    if len(tokens) < 2 and not has_thai_phrase:
        raise ValueError("Override reason must include a concrete justification (at least two words or a full Thai phrase).")
    return cleaned


class ArchitectContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LearningGateOverride(ArchitectContract):
    approved: Literal[True]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        return validate_meaningful_override_reason(value)


class ArchitectConfiguration(ArchitectContract):
    model_mode: Literal["automatic", "manual"] = "automatic"
    count_mode: Literal["automatic", "manual"] = "automatic"
    strategy: Literal["automatic", "economy", "balanced", "quality"] = "automatic"
    team_provider_id: ResourceKey | None = None
    role_model_ids: dict[AgentType, ResourceKey] = Field(default_factory=dict)


class EffectiveArchitectConfiguration(ArchitectContract):
    model_mode: Literal["automatic", "manual"]
    count_mode: Literal["automatic", "manual"]
    requested_strategy: Literal["automatic", "economy", "balanced", "quality"]
    strategy: Literal["economy", "balanced", "quality"]
    agent_limit: int
    suggested_agents: int | None
    scope_topics: int
    team_provider_id: str
    selected_agents: int
    model_decisions: dict[str, Literal["manual_role", "preferred", "qualified_fit", "missing"]]


class ArchitectRequest(ArchitectContract):
    requirements: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=100000)]
    architect_model_id: ResourceKey
    preferred_model_id: ResourceKey | None = None
    max_agents: int = Field(default=6, ge=3, le=MAX_AGENTS, strict=True)
    budget: Literal["balanced", "low_cost"] = "balanced"
    learning: LearningOptions | None = None
    learning_gate_override: LearningGateOverride | None = None
    configuration: ArchitectConfiguration | None = Field(default=None, exclude_if=lambda value: value is None)


class ArchitectModel(ArchitectContract):
    id: str
    provider_connection_id: str
    provider_name: str
    provider_type: str
    local_endpoint: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    model_id: str
    label: str
    qualification_status: str
    roles: list[AgentType]
    default_team: int = 6
    team_limit: int = 12
    architect_eligible: bool
    learning_eligible: bool = False
    architect_observations: dict[str, int] = Field(default_factory=dict)
    architect_status: Literal["unverified", "verified", "failed"] = "unverified"
    tools: Literal["supported", "unsupported", "unknown"]
    streaming: Literal["supported", "unsupported", "unknown"]


class ArchitectTool(ArchitectContract):
    id: str
    name: str
    type: str
    capabilities: list[str]
    description: str = ""
    input_schema_summary: str = ""
    catalog_package_id: str | None = None
    risk_level: ToolRisk = "external_network"


class ArchitectCatalogPackage(ArchitectContract):
    id: str
    name: str
    description: str = ""
    tool_type: str
    transport_type: str | None = None
    status: str
    one_click: bool = False
    operations: list[str] = Field(default_factory=list)
    required_secrets: list[str] = Field(default_factory=list)
    risk_level: ToolRisk = "external_network"


class ArchitectCatalog(ArchitectContract):
    models: list[ArchitectModel]
    tools: list[ArchitectTool]
    can_view_models: bool
    can_view_tools: bool
    installable_packages: list[ArchitectCatalogPackage] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
    )


class ProposedToolCreation(ArchitectContract):
    proposal_tool_id: str = Field(min_length=1, max_length=120)
    action: ProposedToolAction
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    tool_type: ToolKind
    description: str = Field(default="", max_length=1000)
    reason: ShortLine
    risk_level: ToolRisk = "external_network"
    target_agent_ids: list[str] = Field(default_factory=list, max_length=MAX_AGENTS)
    existing_tool_id: str | None = None
    catalog_package_id: str | None = None
    draft_config: dict[str, Any] = Field(default_factory=dict)
    requires_secret: bool = False
    secret_hint: str | None = None
    needs_setup: bool = False
    source_url: str | None = None


class ApprovedToolCreation(ArchitectContract):
    proposal_tool_id: str = Field(min_length=1, max_length=120)
    secret_id: str | None = None
    config_overrides: dict[str, Any] | None = None
    enabled: bool = True


class ProposedTool(ArchitectContract):
    tool_id: ResourceKey
    reason: ShortLine


class ExternalToolNeed(ArchitectContract):
    kind: ToolKind
    operation: ShortLine
    brief_excerpt: ShortLine


class ProposedAgent(ArchitectContract):
    key: AgentKey
    role: AgentType
    parent: AgentKey | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: ShortLine
    responsibilities: list[ShortLine] = Field(min_length=1, max_length=6)
    review: ShortLine
    instructions: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2400)]
    capabilities: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]] = Field(
        min_length=1, max_length=8,
    )
    model_requirement: ShortLine
    model_ref: ResourceKey | None = None
    requires_tools: bool = False
    requires_streaming: bool = False
    tool_need: ExternalToolNeed | None = None
    streaming_excerpt: ShortLine | None = None
    tools: list[ProposedTool] = Field(default_factory=list, max_length=4)


class ArchitectExecution(ArchitectContract):
    max_manager_revisions: int = Field(default=2, ge=0, le=3, strict=True)
    max_final_revisions: int = Field(default=1, ge=0, le=2, strict=True)
    constraints: list[ShortLine] = Field(default_factory=list, max_length=8)


class TeamDesign(ArchitectContract):
    """The complete untrusted model output, before identifiers are resolved."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: ShortLine
    objectives: list[ShortLine] = Field(min_length=1, max_length=8)
    assumptions: list[ShortLine] = Field(default_factory=list, max_length=8)
    clarifications: list[ShortLine] = Field(default_factory=list, max_length=8)
    agents: list[ProposedAgent] = Field(min_length=3, max_length=MAX_AGENTS)
    execution: ArchitectExecution = Field(default_factory=ArchitectExecution)


class AgentInstructions(ArchitectContract):
    key: AgentKey
    instructions: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2400)]


class TeamInstructions(ArchitectContract):
    agents: list[AgentInstructions] = Field(min_length=3, max_length=MAX_AGENTS)


class ToolSuggestion(ProposedTool):
    name: str
    can_bind: bool


class AgentProposal(ArchitectContract):
    agent_id: str
    responsibilities: list[ShortLine]
    review: ShortLine
    model_requirement: ShortLine
    model: ArchitectModel | None
    requires_tools: bool
    requires_streaming: bool
    tool_need: ExternalToolNeed | None = None
    tools: list[ToolSuggestion]


class GenerationProvenance(ArchitectContract):
    schema_version: Literal[1] = 1
    provider_connection_id: str
    provider_type: str
    model_id: str
    generated_at: datetime
    attempts: int = Field(ge=1, le=64)
    format: Literal["native_json", "prompt_json"]


class TeamProposal(ArchitectContract):
    id: UUID
    requirements: Annotated[str, StringConstraints(max_length=100000)]
    objectives: list[ShortLine]
    assumptions: list[ShortLine]
    clarifications: list[ShortLine]
    agents: list[AgentProposal]
    execution: ArchitectExecution
    draft: TreeDraftPayload
    validation: TreeValidationRead
    provenance: GenerationProvenance
    learning: LearningEvidence | None = None
    pipeline_trace: list[dict] | None = None
    dependency_dag: dict | None = None
    resource_assignments: dict | None = None
    proposed_tools: list[ProposedToolCreation] = Field(default_factory=list)
    backend_confirmed: bool = True
    draft_status: Literal["validated", "draft_with_gaps", "draft_with_unresolved_gaps"] = "validated"
    knowledge_sufficiency: Literal["READY", "READY_WITH_GAPS", "NOT_REQUIRED", "BLOCKED", "DISABLED"] = "DISABLED"
    learning_gate_override: dict | None = None
    effective_configuration: EffectiveArchitectConfiguration | None = Field(default=None, exclude_if=lambda value: value is None)


class SignedProposal(ArchitectContract):
    proposal: TeamProposal
    receipt: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ApprovedTool(ArchitectContract):
    agent_id: str
    tool_id: str


class SaveArchitectDraft(SignedProposal):
    approved_tools: list[ApprovedTool] = Field(default_factory=list, max_length=MAX_AGENTS * 4)
    approved_tool_creations: list[ApprovedToolCreation] = Field(default_factory=list, max_length=MAX_AGENTS * 4)
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] | None = None


class ArchitectApproval(ArchitectContract):
    expected_version_id: UUID
    expected_updated_at: datetime
    reviewed: Literal[True]


class ArchitectRepair(ArchitectContract):
    expected_version_id: UUID
    expected_updated_at: datetime
    resolve_missing_models: bool = True
    waive_tool_requirements: list[ResourceKey] = Field(default_factory=list, max_length=MAX_AGENTS)
    waive_streaming_requirements: list[ResourceKey] = Field(default_factory=list, max_length=MAX_AGENTS)


class ResumeJobRequest(ArchitectContract):
    architect_model_id: ResourceKey | None = None
    preferred_model_id: ResourceKey | None = None
    learning_gate_override: LearningGateOverride | None = None
    continue_research: bool = False


class RetryStageRequest(ArchitectContract):
    architect_model_id: ResourceKey | None = None


class ExtendBudgetRequest(ArchitectContract):
    extra_iterations: int = Field(default=3, ge=1, le=12)
    extra_queries: int = Field(default=4, ge=1, le=16)
    extra_documents: int = Field(default=6, ge=1, le=24)
    extra_seconds: int = Field(default=45, ge=5, le=240)
    research_mode: Literal["standard", "extended", "continuous"] | None = None
    resume_now: bool = True


class ReclassifyDomainRequest(ArchitectContract):
    primary_domain: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=96)]
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=160)] | None = None
    subdomains: list[ShortLine] | None = Field(default=None, max_length=12)
    search_concepts: list[ShortLine] | None = Field(default=None, max_length=16)
    excluded_contexts: list[ShortLine] | None = Field(default=None, max_length=16)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=320)] = "User corrected domain classification"
    resume_research: bool = True
