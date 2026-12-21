"""Pre-Phase 6.3.1 Intelligent 6-Stage Team Generation Pipeline + 9-Stage Execution Trace.

Stages:
  1. Team Blueprint
  2. Agent Definition (per-agent isolated records)
  3. Intelligent Capability, Skill & Tool Assignment (strictly from real registries, never fake tools)
  4. Dependency Mapping (DAG with cycle detection & parallel waves)
  5. Team Validation (with targeted stage error attribution)
  6. Team Assembly (with backend-confirmed status and 9-stage trace)
"""

from __future__ import annotations

from collections import deque
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.learning.evidence_integrity import KnowledgePackage, SufficiencyGateStatus


class PipelineContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Registry Snapshots (sourced strictly from real Studio/Core registries)
# ---------------------------------------------------------------------------

class SkillRegistryEntry(PipelineContract):
    id: str
    name: str
    version: str = "1.0"
    domain: str = "general"
    tags: list[str] = Field(default_factory=list)
    instructions: str


class ToolRegistryEntry(PipelineContract):
    id: str
    name: str
    tool_type: Literal["http_api", "mcp", "artifact", "builtin"]
    description: str = ""
    capabilities: list[str] = Field(default_factory=list)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    connected: bool = True
    requires_credentials: bool = False
    has_credentials: bool = True
    authorized: bool = True


class ModelRegistryEntry(PipelineContract):
    provider_connection_id: str
    model_id: str
    roles: list[Literal["root", "manager", "specialist"]] = Field(default_factory=list)
    supports_tools: bool = False


# ---------------------------------------------------------------------------
# Stage 1: Team Blueprint
# ---------------------------------------------------------------------------

class BlueprintAgentSlot(PipelineContract):
    agent_id: str
    role: Literal["root", "manager", "specialist"]
    parent_id: str | None = None
    name: str
    responsibilities: list[str] = Field(min_length=1)
    task_summary: str


class TeamBlueprint(PipelineContract):
    team_objective: str
    agent_count: int = Field(ge=3, le=12)
    agents: list[BlueprintAgentSlot] = Field(min_length=3)
    task_breakdown: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Stage 2: Agent Definition (per-agent isolated contracts)
# ---------------------------------------------------------------------------

class AgentDefinition(PipelineContract):
    agent_id: str
    role: Literal["root", "manager", "specialist"]
    parent_id: str | None = None
    name: str
    system_instructions: str = Field(min_length=10)
    responsibilities: list[str] = Field(min_length=1)
    input_contract: dict[str, Any]
    output_contract: dict[str, Any]
    capabilities: list[str] = Field(min_length=1)
    model_selection: ModelRegistryEntry | None = None
    execution_constraints: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Stage 3: Intelligent Capability, Skill & Tool Assignment
# ---------------------------------------------------------------------------

class MissingCapability(PipelineContract):
    agent_id: str
    requested_capability: str
    kind: Literal["tool", "skill", "permission", "credentials", "model_compatibility"]
    reason: str
    recommended_action: str


class AgentResourceAssignment(PipelineContract):
    agent_id: str
    agent_name: str
    role: str
    skills_assigned: list[dict[str, Any]] = Field(default_factory=list)
    tools_required: bool = False
    tools_assigned: list[dict[str, Any]] = Field(default_factory=list)
    tool_decision_reason: str
    missing_capabilities: list[MissingCapability] = Field(default_factory=list)


# Intent keywords that genuinely require an executable Tool vs pure reasoning
_TOOL_NEED_PATTERNS: list[tuple[str, re.Pattern[str], tuple[str, ...]]] = [
    ("pdf_generation", re.compile(r"\b(pdf|export pdf|generate pdf|create pdf)\b|สร้างไฟล์\s*pdf|เอกสาร\s*pdf", re.I), ("pdf", "document_export", "file_export")),
    ("file_artifact", re.compile(r"\b(create file|write file|export file|generate report file|artifact)\b|สร้างไฟล์|บันทึกไฟล์", re.I), ("artifact", "file", "filesystem", "pdf")),
    ("calculation", re.compile(r"\b(calculat\w*|arithmetic|formula\w*|compute math|sizing calculation)\b|คำนวณ", re.I), ("calculator", "math", "arithmetic")),
    ("data_lookup", re.compile(r"\b(lookup|inventory|database query|fetch record|external api|http api)\b|ค้นข้อมูลจากระบบ|ดึงข้อมูล\s*api", re.I), ("local_data_lookup", "lookup", "http_api", "search_nodes", "read_graph")),
    ("knowledge_graph", re.compile(r"\b(knowledge graph|graph memory|mcp memory|entity graph)\b|กราฟความรู้", re.I), ("knowledge_graph", "knowledge graph", "read_graph", "create_entities", "search_nodes", "server-memory")),
    ("data_formatting", re.compile(r"\b(format table|markdown table|json format|data formatter)\b|จัดรูปแบบตาราง", re.I), ("data_formatter", "formatter", "text_stats")),
]


def _text_tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+|[ก-๙]+", (text or "").casefold()))


def _tool_matches_need(tool: ToolRegistryEntry, need_name: str, hints: tuple[str, ...]) -> bool:
    haystack = " ".join([tool.name, tool.description, tool.tool_type, *tool.capabilities]).casefold()
    if need_name == "pdf_generation":
        return "pdf" in haystack
    return any(hint.casefold() in haystack for hint in hints)


_NO_EXTERNAL_TOOLS_PATTERN = re.compile(
    r"ไม่ต้องใช้เครื่องมือภายนอก|ไม่ใช้เครื่องมือภายนอก|ห้ามใช้เครื่องมือภายนอก|ไม่ต้องการเครื่องมือภายนอก|"
    r"\b(?:no\s+external\s+tools?|without\s+external\s+tools?|do\s+not\s+use\s+external\s+tools?|no\s+tools?\s+(?:required|needed|allowed))\b",
    re.I,
)


def brief_forbids_external_tools(brief: str | None) -> bool:
    """Return True when the user brief/constraints explicitly disallow external tools."""
    return bool(brief and _NO_EXTERNAL_TOOLS_PATTERN.search(brief))


def assign_capabilities_skills_tools(
    *,
    agent_definitions: dict[str, AgentDefinition],
    tool_registry: list[ToolRegistryEntry],
    skill_registry: list[SkillRegistryEntry],
    knowledge_package: Any = None,
    no_external_tools: bool = False,
) -> tuple[dict[str, AgentResourceAssignment], list[MissingCapability]]:
    """Stage 3: Assign only necessary real Skills and verified Tools per agent with explicit reasoning."""
    assignments: dict[str, AgentResourceAssignment] = {}
    all_missing: list[MissingCapability] = []

    for agent_id, agent in agent_definitions.items():
        primary_text = " ".join([agent.name, *agent.responsibilities, *agent.capabilities])
        combined_text = " ".join([primary_text, agent.system_instructions])
        primary_toks = _text_tokens(primary_text)
        instr_toks = _text_tokens(agent.system_instructions)

        # 1. Rank & assign only necessary Skills (advisory knowledge/procedures — never grants Tool permissions)
        scored_skills: list[tuple[int, SkillRegistryEntry, set[str]]] = []
        for skill in skill_registry:
            skill_toks = _text_tokens(" ".join([skill.name, skill.domain, *skill.tags]))
            primary_overlap = primary_toks & skill_toks
            instr_overlap = (instr_toks & skill_toks) - primary_overlap
            domain_in_primary = skill.domain.casefold() in primary_text.casefold()
            score = len(primary_overlap) * 3 + len(instr_overlap) + (2 if domain_in_primary else 0)
            # Require meaningful direct relevance (avoid assigning every generic skill to every agent)
            if score >= 3 and (primary_overlap or domain_in_primary):
                scored_skills.append((score, skill, primary_overlap | instr_overlap))
        scored_skills.sort(key=lambda item: (-item[0], item[1].id))
        matched_skills: list[dict[str, Any]] = [
            {
                "id": skill.id,
                "name": skill.name,
                "version": skill.version,
                "domain": skill.domain,
                "instructions": skill.instructions,
                "origin": "registry",
                "relevance_score": score,
                "reason": f"Matched skill domain/tags ({', '.join(sorted(ov or {skill.domain}))}; score={score})",
            }
            for score, skill, ov in scored_skills[:3]
        ]

        # If no registered Skill covers this specialist's primary work, synthesize one grounded
        # advisory Skill ONLY from verified KnowledgePackage sources (never fabricate ungrounded skills).
        if not matched_skills and knowledge_package is not None and getattr(knowledge_package, "accepted_evidence", None):
            best_ev = None
            best_ev_score = 0
            for ev in knowledge_package.accepted_evidence:
                if not isinstance(ev, dict):
                    continue
                ev_url = ev.get("source_url") or ""
                quotes = ev.get("quotes") or []
                if not ev_url or not quotes:
                    continue
                ev_toks = _text_tokens(f"{ev.get('domain', '')} {' '.join(str(q) for q in quotes)}")
                ov_cnt = len(primary_toks & ev_toks)
                if ov_cnt > best_ev_score:
                    best_ev_score = ov_cnt
                    best_ev = ev
            if best_ev is not None and best_ev_score >= 1:
                ev_domain = str(best_ev.get("domain") or "domain")
                matched_skills.append({
                    "id": f"skill:verified-{ev_domain}-{agent.agent_id[:16]}",
                    "name": f"Verified {ev_domain.title()} Practice ({agent.name})",
                    "version": "1.0-grounded",
                    "domain": ev_domain,
                    "origin": "verified_knowledge",
                    "source_url": best_ev.get("source_url"),
                    "instructions": str((best_ev.get("quotes") or [""])[0])[:260],
                    "reason": f"Synthesized grounded advisory skill from verified source {best_ev.get('source_url')}",
                })

        # 2. Detect genuine Tool needs (Root/Manager planning/review rarely need execution tools unless explicitly required)
        detected_needs: list[tuple[str, tuple[str, ...]]] = []
        if not no_external_tools:
            for need_name, pattern, hints in _TOOL_NEED_PATTERNS:
                if pattern.search(combined_text):
                    detected_needs.append((need_name, hints))

        if not detected_needs:
            assignments[agent_id] = AgentResourceAssignment(
                agent_id=agent_id,
                agent_name=agent.name,
                role=agent.role,
                skills_assigned=matched_skills,
                tools_required=False,
                tools_assigned=[],
                tool_decision_reason=(
                    "External tools are disabled by explicit user constraints."
                    if no_external_tools
                    else "No executable Tool required for this Agent's responsibilities."
                ),
                missing_capabilities=[],
            )
            continue

        assigned_tools: list[dict[str, Any]] = []
        seen_tool_ids: set[str] = set()
        agent_missing: list[MissingCapability] = []
        model_supports_tools = bool(agent.model_selection and agent.model_selection.supports_tools)

        for need_name, hints in detected_needs:
            candidates = [t for t in tool_registry if _tool_matches_need(t, need_name, hints)]
            if not candidates:
                mc = MissingCapability(
                    agent_id=agent_id,
                    requested_capability=need_name,
                    kind="tool",
                    reason=f"No registered Tool in Tool/MCP Registry matches '{need_name}'.",
                    recommended_action=f"Install or register a compatible Tool/MCP server for '{need_name}' in Tools Management before approval.",
                )
                agent_missing.append(mc)
                all_missing.append(mc)
                continue

            # Pick best usable candidate checking enabled, connected, permission, credentials, schema, model
            chosen: ToolRegistryEntry | None = None
            block_kind: Literal["permission", "credentials", "model_compatibility", "tool"] = "tool"
            block_reason = ""
            for tool in candidates:
                if not tool.enabled or not tool.connected:
                    block_kind, block_reason = "tool", f"Tool '{tool.name}' is disabled or not connected."
                    continue
                if not tool.authorized:
                    block_kind, block_reason = "permission", f"User/Agent lacks permission to assign Tool '{tool.name}'."
                    continue
                if tool.requires_credentials and not tool.has_credentials:
                    block_kind, block_reason = "credentials", f"Tool '{tool.name}' requires configured credentials/Secret."
                    continue
                if not isinstance(tool.input_schema, dict):
                    block_kind, block_reason = "tool", f"Tool '{tool.name}' lacks a valid input schema."
                    continue
                if not model_supports_tools:
                    block_kind, block_reason = "model_compatibility", f"Selected model for '{agent.name}' does not support native Tool calling."
                    continue
                chosen = tool
                break

            if chosen is None:
                mc = MissingCapability(
                    agent_id=agent_id,
                    requested_capability=need_name,
                    kind=block_kind,
                    reason=block_reason or f"Matched tool for '{need_name}' is not eligible.",
                    recommended_action="Configure credentials/permissions or select a Tool-qualified model.",
                )
                agent_missing.append(mc)
                all_missing.append(mc)
            elif chosen.id not in seen_tool_ids:
                seen_tool_ids.add(chosen.id)
                assigned_tools.append({
                    "id": chosen.id,
                    "name": chosen.name,
                    "tool_type": chosen.tool_type,
                    "need": need_name,
                    "reason": f"Matched verified {chosen.tool_type} Tool '{chosen.name}' for '{need_name}'.",
                })

        reason_summary = (
            f"Assigned {len(assigned_tools)} verified Tool(s) for {', '.join(n for n, _ in detected_needs)}."
            if assigned_tools and not agent_missing
            else f"Assigned {len(assigned_tools)} Tool(s); {len(agent_missing)} capability gap(s) require resolution."
        )
        assignments[agent_id] = AgentResourceAssignment(
            agent_id=agent_id,
            agent_name=agent.name,
            role=agent.role,
            skills_assigned=matched_skills,
            tools_required=True,
            tools_assigned=assigned_tools,
            tool_decision_reason=reason_summary,
            missing_capabilities=agent_missing,
        )

    return assignments, all_missing


# ---------------------------------------------------------------------------
# Stage 4: Dependency Mapping (Verifiable DAG)
# ---------------------------------------------------------------------------

class DependencyEdge(PipelineContract):
    from_task_id: str
    to_task_id: str
    handoff_output: str


class TaskNode(PipelineContract):
    task_id: str
    owner_agent_id: str
    reviewer_agent_id: str | None = None
    description: str
    depends_on: list[str] = Field(default_factory=list)


class DependencyDAG(PipelineContract):
    nodes: list[TaskNode]
    edges: list[DependencyEdge]
    parallel_groups: list[list[str]] = Field(default_factory=list)
    has_cycle: bool = False
    cycle_nodes: list[str] = Field(default_factory=list)
    review_gates: list[dict[str, str]] = Field(default_factory=list)


def build_dependency_dag(nodes: list[TaskNode]) -> DependencyDAG:
    """Validate task dependency graph as a DAG and compute parallel execution waves."""
    by_id = {n.task_id: n for n in nodes}
    edges: list[DependencyEdge] = []
    indegree = {n.task_id: 0 for n in nodes}
    adj: dict[str, list[str]] = {n.task_id: [] for n in nodes}

    for node in nodes:
        for dep in node.depends_on:
            if dep in by_id:
                edges.append(DependencyEdge(
                    from_task_id=dep, to_task_id=node.task_id,
                    handoff_output=f"output_of:{dep}",
                ))
                adj[dep].append(node.task_id)
                indegree[node.task_id] += 1

    # Kahn's topological sort grouped by parallel wave
    waves: list[list[str]] = []
    queue = deque(sorted(tid for tid, deg in indegree.items() if deg == 0))
    visited = 0
    while queue:
        wave = list(queue)
        queue.clear()
        waves.append(wave)
        visited += len(wave)
        next_ready: list[str] = []
        for tid in wave:
            for nxt in adj[tid]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    next_ready.append(nxt)
        for tid in sorted(next_ready):
            queue.append(tid)

    has_cycle = visited != len(nodes)
    cycle_nodes = sorted(tid for tid, deg in indegree.items() if deg > 0) if has_cycle else []
    review_gates = [
        {"task_id": n.task_id, "owner": n.owner_agent_id, "reviewer": n.reviewer_agent_id}
        for n in nodes if n.reviewer_agent_id
    ]
    return DependencyDAG(
        nodes=nodes,
        edges=edges,
        parallel_groups=[] if has_cycle else waves,
        has_cycle=has_cycle,
        cycle_nodes=cycle_nodes,
        review_gates=review_gates,
    )


# ---------------------------------------------------------------------------
# Stage 5: Team Validation (with targeted stage error attribution)
# ---------------------------------------------------------------------------

class PipelineValidationIssue(PipelineContract):
    stage: Literal["stage_1_blueprint", "stage_2_agents", "stage_3_capabilities", "stage_4_dependencies"]
    code: str
    message: str
    agent_id: str | None = None


class PipelineValidationResult(PipelineContract):
    valid: bool
    issues: list[PipelineValidationIssue] = Field(default_factory=list)
    stages_to_repair: list[str] = Field(default_factory=list)

    def only_unbound(self, allowed: set[str]) -> bool:
        return bool(self.issues) and all(
            issue.code == "MODEL_INCOMPATIBLE" and issue.agent_id in allowed for issue in self.issues
        )


_DELIVERABLE_CAPABILITY_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("pricing", ("pricing", "price tier", "pricing tier", "โครงสร้างราคา", "แพ็กเกจราคา"), "design-pricing-tiers"),
    ("gtm", ("go-to-market", "gtm", "launch plan", "90-day", "แผนการตลาด", "90 วัน"), "plan-go-to-market"),
    ("positioning", ("positioning", "value proposition", "messaging", "จุดขาย"), "craft-product-positioning"),
    ("security", ("security audit", "owasp", "rbac", "jwt", "cors", "rate limit", "ตรวจสอบสิทธิ์", "ความปลอดภัย"), "audit-application-security"),
    ("webhook", ("webhook", "notification", "dlq", "dead-letter", "idempotency", "hmac", "ระบบส่งแจ้งเตือน"), "design-notification-delivery"),
    ("database", ("database schema", "postgresql", "migration", "index", "ฐานข้อมูล", "สกีมา"), "design-database-schema"),
    ("incident", ("incident response", "runbook", "backup", "restore", "rpo", "rto", "สำรองข้อมูล", "กู้คืนระบบ"), "author-incident-runbooks"),
    ("llm_ops", ("llm routing", "semantic caching", "fallback policy", "benchmark", "evaluation", "กลยุทธ์การจัดการ llm"), "optimize-llm-routing"),
    ("tech_spec", ("technical design", "design document", "specification", "tdd", "mcp", "เอกสารออกแบบระบบ"), "author-technical-specification"),
)


def missing_brief_deliverable_capabilities(
    brief: str,
    agent_definitions: dict[str, AgentDefinition],
) -> list[tuple[str, str]]:
    """Return (topic_key, canonical_capability) pairs demanded by brief but absent from all specialists."""
    folded_brief = " ".join((brief or "").casefold().split())
    if not folded_brief:
        return []
    specialists = [a for a in agent_definitions.values() if a.role == "specialist"]
    if not specialists:
        return []
    spec_corpus = " ".join(
        " ".join([sp.name, sp.system_instructions, *sp.capabilities, *sp.responsibilities]).casefold()
        for sp in specialists
    )
    missing: list[tuple[str, str]] = []
    for topic_key, keywords, canonical_cap in _DELIVERABLE_CAPABILITY_RULES:
        if not any(kw in folded_brief for kw in keywords):
            continue
        cap_words = [w for w in canonical_cap.split("-") if len(w) >= 4]
        covered = any(kw in spec_corpus for kw in keywords) or (
            cap_words and all(w in spec_corpus for w in cap_words[-1:])
            and any(canonical_cap in sp.capabilities for sp in specialists)
        )
        if not covered:
            missing.append((topic_key, canonical_cap))
    return missing


def ensure_specialist_deliverable_coverage(
    brief: str,
    agent_definitions: dict[str, AgentDefinition],
) -> list[tuple[str, str]]:
    """Augment narrow specialist capabilities so explicit brief deliverables never hit NO_MATCHING_AGENT."""
    missing = missing_brief_deliverable_capabilities(brief, agent_definitions)
    if not missing:
        return []
    specialists = [a for a in agent_definitions.values() if a.role == "specialist"]
    if not specialists:
        return []
    added: list[tuple[str, str]] = []
    # Distribute missing deliverable capabilities onto the specialist with fewest capabilities
    for _, canonical_cap in missing:
        target = min(specialists, key=lambda sp: len(sp.capabilities))
        if canonical_cap not in target.capabilities and len(target.capabilities) < 8:
            target.capabilities.append(canonical_cap)
            added.append((target.agent_id, canonical_cap))
    return added


def validate_team_pipeline(
    *,
    blueprint: TeamBlueprint,
    agent_definitions: dict[str, AgentDefinition],
    assignments: dict[str, AgentResourceAssignment],
    dag: DependencyDAG,
    tool_registry: list[ToolRegistryEntry],
    brief: str = "",
) -> PipelineValidationResult:
    issues: list[PipelineValidationIssue] = []
    known_tool_ids = {t.id for t in tool_registry if t.enabled and t.connected and t.authorized}

    # Stage 1 checks
    roots = [a for a in agent_definitions.values() if a.role == "root"]
    managers = [a for a in agent_definitions.values() if a.role == "manager"]
    specialists = [a for a in agent_definitions.values() if a.role == "specialist"]
    if len(roots) != 1:
        issues.append(PipelineValidationIssue(stage="stage_1_blueprint", code="ROOT_COUNT", message="Team must have exactly one Root Agent."))
    if not managers:
        issues.append(PipelineValidationIssue(stage="stage_1_blueprint", code="MANAGER_REQUIRED", message="Team must have at least one Manager Agent."))
    if not specialists:
        issues.append(PipelineValidationIssue(stage="stage_1_blueprint", code="SPECIALIST_REQUIRED", message="Team must have at least one Specialist Agent."))

    # Check every manager has at least one specialist and detect redundant duplicate specialists
    manager_ids = {m.agent_id for m in managers}
    specs_by_manager: dict[str, list[AgentDefinition]] = {mid: [] for mid in manager_ids}
    for sp in specialists:
        if sp.parent_id in specs_by_manager:
            specs_by_manager[sp.parent_id].append(sp)
    for m in managers:
        if not specs_by_manager.get(m.agent_id):
            issues.append(PipelineValidationIssue(
                stage="stage_1_blueprint", code="MANAGER_WITHOUT_SPECIALIST",
                message=f"Manager '{m.name}' has no assigned Specialist.", agent_id=m.agent_id,
            ))

    seen_spec_names: dict[str, str] = {}
    for idx, sp in enumerate(specialists):
        norm_name = " ".join(sp.name.casefold().split())
        if norm_name in seen_spec_names:
            issues.append(PipelineValidationIssue(
                stage="stage_1_blueprint", code="DUPLICATE_SPECIALIST",
                message=f"Duplicate specialist '{sp.name}' duplicates '{seen_spec_names[norm_name]}'.",
                agent_id=sp.agent_id,
            ))
        else:
            seen_spec_names[norm_name] = sp.name
        sp_toks = _text_tokens(" ".join([sp.name, *sp.responsibilities]))
        sp_resp_toks = _text_tokens(" ".join(sp.responsibilities))
        for other in specialists[idx + 1:]:
            if other.name.casefold() == sp.name.casefold():
                continue
            other_toks = _text_tokens(" ".join([other.name, *other.responsibilities]))
            other_resp_toks = _text_tokens(" ".join(other.responsibilities))
            union = sp_toks | other_toks
            resp_union = sp_resp_toks | other_resp_toks
            comb_j = (len(sp_toks & other_toks) / len(union)) if len(union) >= 4 else 0.0
            resp_j = (len(sp_resp_toks & other_resp_toks) / len(resp_union)) if len(resp_union) >= 4 else 0.0
            jaccard = max(comb_j, resp_j)
            if jaccard >= 0.85:
                issues.append(PipelineValidationIssue(
                    stage="stage_1_blueprint", code="DUPLICATE_SPECIALIST",
                    message=f"Specialist '{other.name}' has near-identical responsibilities to '{sp.name}' (overlap={jaccard:.0%}).",
                    agent_id=other.agent_id,
                ))
            elif jaccard >= 0.72 and other.parent_id == sp.parent_id:
                issues.append(PipelineValidationIssue(
                    stage="stage_1_blueprint", code="RESPONSIBILITY_OVERLAP",
                    message=f"Specialist '{other.name}' heavily overlaps responsibilities with sibling '{sp.name}' (overlap={jaccard:.0%}).",
                    agent_id=other.agent_id,
                ))

    # Stage 2 checks
    from backend.services.architect_multistage import off_domain_capabilities
    for aid, agent in agent_definitions.items():
        if not agent.system_instructions.strip():
            issues.append(PipelineValidationIssue(stage="stage_2_agents", code="MISSING_INSTRUCTIONS", message="Agent lacks system instructions.", agent_id=aid))
        for bad_cap in off_domain_capabilities(agent.capabilities, brief):
            issues.append(PipelineValidationIssue(
                stage="stage_2_agents",
                code="OFF_DOMAIN_CAPABILITY",
                message=f"Agent '{agent.name}' has off-domain boilerplate capability '{bad_cap}' unrelated to the brief.",
                agent_id=aid,
            ))
        if agent.model_selection is None or agent.role not in agent.model_selection.roles:
            issues.append(PipelineValidationIssue(stage="stage_2_agents", code="MODEL_INCOMPATIBLE", message=f"Model for '{agent.name}' is not qualified for role '{agent.role}'.", agent_id=aid))

    # Stage 2/7 deliverable coverage check (prevents NO_MATCHING_AGENT on explicit brief deliverables)
    uncovered = missing_brief_deliverable_capabilities(brief, agent_definitions)
    if uncovered and specialists:
        missing_caps_str = ", ".join(cap for _, cap in uncovered)
        issues.append(PipelineValidationIssue(
            stage="stage_2_agents",
            code="NARROW_SPECIALIST_CAPABILITIES",
            message=f"Specialist capabilities do not cover explicit brief deliverable(s): {missing_caps_str}.",
            agent_id=specialists[0].agent_id,
        ))

    # Stage 3 checks (strictly forbid fake/nonexistent tools)
    for aid, res in assignments.items():
        for assigned_tool in res.tools_assigned:
            if assigned_tool["id"] not in known_tool_ids:
                issues.append(PipelineValidationIssue(
                    stage="stage_3_capabilities", code="UNREGISTERED_TOOL",
                    message=f"Tool '{assigned_tool['name']}' is not an enabled, authorized registry Tool.", agent_id=aid,
                ))

    # Stage 4 checks (DAG acyclicity & valid agent references)
    if dag.has_cycle:
        issues.append(PipelineValidationIssue(
            stage="stage_4_dependencies", code="DEPENDENCY_CYCLE",
            message=f"Task dependency graph contains a cycle involving: {', '.join(dag.cycle_nodes)}",
        ))
    for node in dag.nodes:
        if node.owner_agent_id not in agent_definitions:
            issues.append(PipelineValidationIssue(
                stage="stage_4_dependencies", code="UNKNOWN_TASK_OWNER",
                message=f"Task '{node.task_id}' references unknown agent '{node.owner_agent_id}'.",
            ))

    repair_stages = sorted({i.stage for i in issues})
    return PipelineValidationResult(valid=not issues, issues=issues, stages_to_repair=repair_stages)


# ---------------------------------------------------------------------------
# Stage 6: Team Assembly + 9-Stage Execution Trace
# ---------------------------------------------------------------------------

class PipelineTraceStage(PipelineContract):
    stage: Literal[
        "learning_retrieval",
        "evidence_evaluation",
        "knowledge_sufficiency",
        "team_blueprint",
        "agent_definition",
        "capability_assignment",
        "dependency_mapping",
        "team_validation",
        "team_assembly",
    ]
    status: Literal["completed", "completed_with_gaps", "blocked", "failed", "skipped"]
    summary: str
    metrics: dict[str, Any] = Field(default_factory=dict)


class AssembledTeamDefinition(PipelineContract):
    backend_confirmed: bool
    knowledge_package: KnowledgePackage
    blueprint: TeamBlueprint
    agents: list[AgentDefinition]
    resource_assignments: dict[str, AgentResourceAssignment]
    missing_capabilities: list[MissingCapability]
    dependency_dag: DependencyDAG
    validation: PipelineValidationResult
    execution_trace: list[PipelineTraceStage]


def assemble_team_definition(
    *,
    knowledge_package: KnowledgePackage,
    blueprint: TeamBlueprint,
    agent_definitions: dict[str, AgentDefinition],
    tool_registry: list[ToolRegistryEntry],
    skill_registry: list[SkillRegistryEntry],
    task_nodes: list[TaskNode],
    reviewable_unbound_ids: set[str] | None = None,
) -> AssembledTeamDefinition:
    """Run Stages 3-6 deterministically and emit the full 9-stage Execution Trace."""
    assignments, missing = assign_capabilities_skills_tools(
        agent_definitions=agent_definitions,
        tool_registry=tool_registry,
        skill_registry=skill_registry,
    )
    dag = build_dependency_dag(task_nodes)
    validation = validate_team_pipeline(
        blueprint=blueprint,
        agent_definitions=agent_definitions,
        assignments=assignments,
        dag=dag,
        tool_registry=tool_registry,
    )
    unbound = {key for key in reviewable_unbound_ids or ()
               if key in agent_definitions and agent_definitions[key].model_selection is None}
    reviewable_draft = validation.only_unbound(unbound)
    assembly_confirmed = validation.valid or reviewable_draft
    counts = knowledge_package.status_counts
    suff = knowledge_package.sufficiency_status
    suff_stage_status: Literal["completed", "completed_with_gaps", "blocked"] = (
        "completed" if suff in (SufficiencyGateStatus.READY, SufficiencyGateStatus.NOT_REQUIRED)
        else "completed_with_gaps" if suff == SufficiencyGateStatus.READY_WITH_GAPS
        else "blocked"
    )

    trace = [
        PipelineTraceStage(
            stage="learning_retrieval",
            status="completed",
            summary=f"Retrieved {counts.get('retrieved', 0)} unique evidence item(s).",
            metrics={"retrieved": counts.get("retrieved", 0), "pending": counts.get("pending", 0)},
        ),
        PipelineTraceStage(
            stage="evidence_evaluation",
            status="completed",
            summary=f"Evaluated evidence: {counts.get('accepted', 0)} accepted, {counts.get('rejected', 0)} rejected, {counts.get('pending', 0)} pending.",
            metrics=counts,
        ),
        PipelineTraceStage(
            stage="knowledge_sufficiency",
            status=suff_stage_status,
            summary=f"Knowledge Sufficiency Gate: {suff.value} ({knowledge_package.coverage:.1f}% coverage, {counts.get('missing_evidence', 0)} missing).",
            metrics={
                "sufficiency_status": suff.value,
                "coverage": knowledge_package.coverage,
                "critical_missing": len(knowledge_package.critical_missing_ids),
                "missing_evidence": counts.get("missing_evidence", 0),
            },
        ),
        PipelineTraceStage(
            stage="team_blueprint",
            status="completed",
            summary=f"Blueprinted {len(blueprint.agents)} agents for objective.",
            metrics={"agent_count": len(blueprint.agents)},
        ),
        PipelineTraceStage(
            stage="agent_definition",
            status="completed",
            summary=f"Defined {len(agent_definitions)} isolated Agent contracts.",
            metrics={"defined_agents": len(agent_definitions)},
        ),
        PipelineTraceStage(
            stage="capability_assignment",
            status="completed_with_gaps" if missing else "completed",
            summary=f"Assigned Skills/Tools across {len(assignments)} agents ({len(missing)} missing capability gap(s)).",
            metrics={
                "agents_with_tools": sum(1 for a in assignments.values() if a.tools_assigned),
                "agents_without_tools_needed": sum(1 for a in assignments.values() if not a.tools_required),
                "agents_with_skills": sum(1 for a in assignments.values() if a.skills_assigned),
                "missing_capabilities": len(missing),
            },
        ),
        PipelineTraceStage(
            stage="dependency_mapping",
            status="failed" if dag.has_cycle else "completed",
            summary=f"Mapped {len(dag.nodes)} tasks, {len(dag.edges)} edges across {len(dag.parallel_groups)} parallel wave(s).",
            metrics={"nodes": len(dag.nodes), "edges": len(dag.edges), "parallel_waves": len(dag.parallel_groups), "has_cycle": dag.has_cycle},
        ),
        PipelineTraceStage(
            stage="team_validation",
            status="completed" if validation.valid else "completed_with_gaps" if reviewable_draft else "failed",
            summary="Team validation passed." if validation.valid else f"Validation failed with {len(validation.issues)} issue(s).",
            metrics={"valid": validation.valid, "issues_count": len(validation.issues), "stages_to_repair": validation.stages_to_repair},
        ),
        PipelineTraceStage(
            stage="team_assembly",
            status="completed" if validation.valid else "completed_with_gaps" if reviewable_draft else "failed",
            summary=("Assembled a reviewable Draft with unresolved model assignments." if reviewable_draft
                     else "Assembled backend-confirmed Team Definition." if validation.valid
                     else "Team assembly blocked pending validation fixes."),
            metrics={"backend_confirmed": assembly_confirmed},
        ),
    ]

    return AssembledTeamDefinition(
        backend_confirmed=assembly_confirmed,
        knowledge_package=knowledge_package,
        blueprint=blueprint,
        agents=list(agent_definitions.values()),
        resource_assignments=assignments,
        missing_capabilities=missing,
        dependency_dag=dag,
        validation=validation,
        execution_trace=trace,
    )
