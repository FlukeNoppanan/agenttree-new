"""Validated Primary Assistant decisions and private service inputs."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from backend.schemas.architect import ApprovedToolCreation

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1800)]
Items = Annotated[list[Text], Field(max_length=12)]
RequirementField = Literal[
    "objective", "deliverables", "input_documents", "constraints", "capabilities", "output_format",
    "language", "tools", "verification", "preferences", "other",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RequirementSpecification(Contract):
    objective: Detail | None = None
    deliverables: Items = Field(default_factory=list)
    constraints: Items | None = None
    capabilities: Items = Field(default_factory=list)
    output_format: Text | None = None
    language: Text | None = None
    tools: Items = Field(default_factory=list)
    verification: Items = Field(default_factory=list)
    preferences: Items = Field(default_factory=list)
    missing_information: list[RequirementField] = Field(default_factory=list, max_length=11)
    unresolved_assumptions: Items = Field(default_factory=list)
    conflicts: Items = Field(default_factory=list)


class Question(Contract):
    field: RequirementField
    prompt: Text
    kind: Literal["single_choice", "multiple_choice", "free_text"] = "free_text"
    options: list[Text] = Field(default_factory=list, max_length=8)
    optional: bool = False

    @model_validator(mode="after")
    def valid_options(self):
        if self.kind != "free_text" and (len(self.options) < 2 or len(set(self.options)) != len(self.options)):
            raise ValueError("Choice questions need at least two distinct options")
        if self.kind == "free_text" and self.options:
            raise ValueError("Text questions must not specify choices")
        return self


class RoutingDecision(Contract):
    route: Literal["DIRECT_RESPONSE", "CLARIFICATION_REQUIRED", "TEAM_REQUIRED"]
    reason: Literal["general_conversation", "missing_user_input", "conflicting_constraints",
                    "multiple_capabilities", "independent_verification", "coordinated_work"]
    requirements: RequirementSpecification | None = None
    questions: list[Question] = Field(default_factory=list, max_length=5)
    new_requirements: bool = False
    direct_answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)] | None = None

    @model_validator(mode="after")
    def aligned(self):
        reasons = {
            "DIRECT_RESPONSE": {"general_conversation"},
            "CLARIFICATION_REQUIRED": {"missing_user_input", "conflicting_constraints"},
            "TEAM_REQUIRED": {"multiple_capabilities", "independent_verification", "coordinated_work"},
        }
        if self.reason not in reasons[self.route]:
            raise ValueError("Route and reason do not match")
        if self.route == "DIRECT_RESPONSE" and (self.requirements is not None or self.questions or self.new_requirements):
            raise ValueError("A direct response cannot request a handoff or clarification")
        if self.route != "DIRECT_RESPONSE" and self.direct_answer is not None:
            raise ValueError("Only a direct response can include answer text")
        if self.route != "DIRECT_RESPONSE" and self.requirements is None:
            raise ValueError("A task route requires a specification")
        if len({question.field for question in self.questions}) != len(self.questions):
            raise ValueError("Clarifications must identify different fields")
        return self


class ModelSelection(Contract):
    model_id: UUID | None


class ClarificationAnswer(Contract):
    field: RequirementField
    value: Text | None = None
    choices: list[Text] = Field(default_factory=list, max_length=8)
    delegate: bool = False


class ClarificationSubmission(Contract):
    request_id: UUID
    requirement_version: int = Field(ge=1)
    answers: list[ClarificationAnswer] = Field(min_length=1, max_length=5)


class CancelAssistantTurn(Contract):
    turn_id: UUID


class ArchitectHandoff(Contract):
    requirement_version: int = Field(ge=1)
    architect_model_id: UUID
    request_id: UUID
    knowledge: Literal["off", "reuse", "research"] = "off"


class LifecycleAuthorization(Contract):
    request_id: UUID
    requirement_version: int = Field(ge=1)
    action: Literal["create_team", "use_bound_team"] = "create_team"
    mode: Literal["manual", "automatic"] = "manual"
    execute: bool = False
    architect_model_id: UUID | None = None
    knowledge: Literal["off", "reuse", "research"] = "off"
    retain_knowledge: bool = False
    allow_external_models: bool = False
    allow_external_files: bool = False
    execution_mode: Literal["fast", "deep"] = "fast"
    max_agents: int = Field(default=4, ge=3, le=8)
    max_run_seconds: int = Field(default=900, ge=30, le=3600)
    approved_tool_ids: list[UUID] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.retain_knowledge and self.knowledge == "off":
            raise ValueError("Retention requires an enabled learning policy")
        if self.action == "use_bound_team" and (self.architect_model_id or self.knowledge != "off"):
            raise ValueError("Team reuse uses the current Team Version without Architect")
        if self.allow_external_files and not self.allow_external_models:
            raise ValueError("External file transfer requires consent for external models")
        if len(set(self.approved_tool_ids)) != len(self.approved_tool_ids):
            raise ValueError("Tool approvals must be distinct")
        return self


class LifecycleApproval(Contract):
    proposal_id: UUID
    execute: bool = False
    approved_tool_creations: list[ApprovedToolCreation] = Field(default_factory=list, max_length=48)
    approved_tool_bindings: list[str] = Field(default_factory=list, max_length=48)


class SwitchBoundTeam(Contract):
    tree_id: UUID | None
    conversation_version: int = Field(ge=0)
