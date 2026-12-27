"""Phase 6.3.1 — Intelligent Context Budget Manager, Multi-Stage Team Generation,
Truncation Recovery, Stage Checkpointing & Provider Failover.

Reuses:
  - AgentTree Core `IntelligentContextManager` & `estimate_tokens`
  - Pre-Phase 6.3.1 `evidence_integrity.KnowledgePackage` & `team_pipeline`
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import re
from typing import Any, Callable, Literal
from uuid import uuid4

from agenttree.core.context_manager import (
    ContextUnit,
    IntelligentContextManager,
    estimate_tokens,
)
from agenttree.core.structured_output import incomplete_response_code, normalize_decision_output
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.core.capabilities import normalize_capability
from backend.core.sanitization import sanitize_value
from backend.learning.evidence_integrity import KnowledgePackage, SufficiencyGateStatus
from backend.schemas.architect import (
    ArchitectExecution,
    ExternalToolNeed,
    MAX_AGENTS,
    ProposedAgent,
    ProposedTool,
    ShortLine,
    TeamDesign,
)
from backend.schemas.tree import AgentType
from backend.services.team_pipeline import (
    AgentDefinition,
    AgentResourceAssignment,
    AssembledTeamDefinition,
    BlueprintAgentSlot,
    DependencyDAG,
    MissingCapability,
    ModelRegistryEntry,
    PipelineTraceStage,
    PipelineValidationResult,
    SkillRegistryEntry,
    TaskNode,
    TeamBlueprint,
    ToolRegistryEntry,
    assemble_team_definition,
    assign_capabilities_skills_tools,
    build_dependency_dag,
    validate_team_pipeline,
)

# ---------------------------------------------------------------------------
# Constants: Canonical 9 Execution Trace Stages & Allowed Stage Statuses
# ---------------------------------------------------------------------------

CANONICAL_STAGE_IDS: tuple[str, ...] = (
    "learning_retrieval",
    "evidence_evaluation",
    "knowledge_sufficiency",
    "team_blueprint",
    "agent_definition",
    "capability_assignment",
    "dependency_mapping",
    "team_validation",
    "team_assembly",
)

StageStatus = Literal[
    "pending",
    "running",
    "completed",
    "completed_with_gaps",
    "blocked",
    "paused",
    "failed",
    "retrying",
    "waiting_for_provider",
    "skipped",
]

_TRUNCATION_FINISH_REASONS = frozenset({"length", "max_tokens", "MAX_TOKENS", "max_output_tokens"})
_REASONING_PREFIX = re.compile(r"\A\s*<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_SECTION_BOUNDARY = re.compile(
    r"\n(?=(?:#{1,4}\s|\d+[\.\)]\s+[A-Z\u0E00-\u0E7F]|(?:REQ|Requirement|Constraint|Objective|Section|Part|หัวข้อ|ข้อกำหนด)[\s:#-]))",
    re.IGNORECASE,
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?。\n])\s+")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MultiStageContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# PART A — Intelligent Context Budget Manager (Per-Model Discovery & Chunking)
# ---------------------------------------------------------------------------

class ModelContextProfile(MultiStageContract):
    model_id: str
    provider_type: str
    max_context_window: int
    effective_context_limit: int
    max_output_tokens: int
    discovery_source: str
    supports_structured_output: bool = True
    supports_tools: bool = False


class StageTokenBudget(MultiStageContract):
    stage_id: str
    model_id: str
    provider_type: str
    max_context_window: int
    effective_context_limit: int
    system_prompt_tokens: int
    instructions_tokens: int
    schema_tokens: int
    conversation_context_tokens: int
    reserved_output_tokens: int
    safety_margin_tokens: int
    available_input_budget: int
    input_tokens: int
    required_total_tokens: int
    overflow_tokens: int
    is_overflow: bool
    estimate_method: str
    discovery_source: str


def _extract_int(mapping: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return val
    return None


def discover_model_context(
    *,
    model_id: str,
    provider_type: str,
    metadata_json: str | dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
    supports_structured_output: bool = True,
    supports_tools: bool = False,
) -> ModelContextProfile:
    """Discover per-model context window from model metadata, Ollama info, registry, and runtime policy.

    Never applies a single hardcoded context limit across all models.
    """
    policy = policy or {}
    meta: dict[str, Any] = {}
    if isinstance(metadata_json, dict):
        meta = metadata_json
    elif isinstance(metadata_json, str) and metadata_json.strip():
        try:
            parsed = json.loads(metadata_json)
            if isinstance(parsed, dict):
                meta = parsed
        except ValueError:
            meta = {}

    candidates: list[tuple[int, str]] = []
    output_candidates: list[int] = []

    # 1. Direct provider metadata (Gemini inputTokenLimit / outputTokenLimit, OpenAI, Anthropic, etc.)
    direct_ctx = _extract_int(meta, "context_window", "context_length", "inputTokenLimit", "max_context_tokens")
    if direct_ctx:
        candidates.append((direct_ctx, "provider_metadata"))
    direct_out = _extract_int(meta, "outputTokenLimit", "max_output_tokens", "max_completion_tokens")
    if direct_out:
        output_candidates.append(direct_out)

    # 2. Ollama details / model_info / parameters (num_ctx)
    details = meta.get("details")
    if isinstance(details, dict):
        ollama_ctx = _extract_int(details, "context_length", "num_ctx")
        if ollama_ctx:
            candidates.append((ollama_ctx, "ollama_model_details"))
    model_info = meta.get("model_info")
    if isinstance(model_info, dict):
        for k, v in model_info.items():
            if k.endswith(".context_length") and isinstance(v, int) and v > 0:
                candidates.append((v, f"ollama_model_info:{k}"))
    params = meta.get("parameters")
    if isinstance(params, str):
        m = re.search(r"\bnum_ctx\s+(\d+)\b", params)
        if m:
            num_ctx = int(m.group(1))
            if num_ctx > 0:
                candidates.append((num_ctx, "ollama_parameters:num_ctx"))

    # 3. Runtime policy model metadata presets & discovered metadata
    effective_meta = (policy.get("_model_metadata") or {}).get("effective") or {}
    if isinstance(effective_meta, dict):
        preset_ctx = _extract_int(effective_meta, "context", "input_limit")
        if preset_ctx:
            candidates.append((preset_ctx, "model_registry_effective"))
        preset_out = _extract_int(effective_meta, "completion")
        if preset_out:
            output_candidates.append(preset_out)

    # 3b. Ollama custom Modelfile tag hint (e.g. qwen3-fast-32k:latest) bounds effective runtime ctx vs theoretical base window
    if provider_type == "ollama":
        tag_m = re.search(r"[-_](\d{1,3})k(?:[:\-_]|$)", model_id, re.IGNORECASE)
        if tag_m:
            tag_ctx = int(tag_m.group(1)) * 1024
            if 2048 <= tag_ctx <= 1048576:
                candidates.append((tag_ctx, "ollama_modelfile_tag"))

    # 4. Determine raw max_context_window vs effective_context_limit
    if candidates:
        max_ctx, _ = max(candidates, key=lambda pair: pair[0])
        discovered_min, min_source = min(candidates, key=lambda pair: pair[0])
        effective_ctx = discovered_min
        discovery_source = min_source
    else:
        fallback = int(policy.get("unknown_context_tokens") or 32768)
        max_ctx = fallback
        effective_ctx = fallback
        discovery_source = "runtime_unknown_fallback"

    # 5. Apply explicit administrator runtime context ceiling if configured and lower
    ceiling = policy.get("context_ceiling_tokens")
    if isinstance(ceiling, int) and ceiling > 0 and ceiling < effective_ctx:
        effective_ctx = ceiling
        discovery_source = f"{discovery_source}+runtime_ceiling"

    # 6. Output token cap
    policy_out_ceiling = int(policy.get("architect_output_ceiling") or policy.get("output_tokens") or 4096)
    output_candidates.append(policy_out_ceiling)
    max_out = max(256, min(output_candidates))
    # Ensure output tokens never exceed half the effective context window
    max_out = min(max_out, max(256, effective_ctx // 2))

    return ModelContextProfile(
        model_id=model_id,
        provider_type=provider_type,
        max_context_window=max_ctx,
        effective_context_limit=effective_ctx,
        max_output_tokens=max_out,
        discovery_source=discovery_source,
        supports_structured_output=supports_structured_output,
        supports_tools=supports_tools,
    )


def calculate_stage_budget(
    profile: ModelContextProfile,
    *,
    stage_id: str,
    system_prompt: str,
    instructions: str = "",
    schema: Any = None,
    conversation_context: Any = None,
    input_payload: Any = None,
    requested_output_tokens: int | None = None,
    tokenizer: Callable[[str], int] | None = None,
) -> StageTokenBudget:
    """Compute exact Available Input Budget before dispatching any stage request."""
    sys_est = estimate_tokens(system_prompt, tokenizer=tokenizer)
    inst_est = estimate_tokens(instructions, tokenizer=tokenizer)
    schema_est = estimate_tokens(schema, tokenizer=tokenizer) if schema else estimate_tokens("")
    conv_est = estimate_tokens(conversation_context, tokenizer=tokenizer) if conversation_context else estimate_tokens("")
    in_est = estimate_tokens(input_payload, tokenizer=tokenizer) if input_payload is not None else estimate_tokens("")

    eff_limit = profile.effective_context_limit
    # Adaptive safety margin: MAX(2048, 10%) for standard windows (>= 8192), proportionally scaled for small local models
    if eff_limit >= 8192:
        safety_margin = max(2048, int(math.ceil(eff_limit * 0.10)))
    else:
        safety_margin = max(256, min(1024, int(math.ceil(eff_limit * 0.12))))

    desired_output = requested_output_tokens if requested_output_tokens is not None else min(profile.max_output_tokens, 2048)
    reserved_output = max(256, min(desired_output, profile.max_output_tokens))
    # Guarantee reserved_output + safety_margin leaves at least 25% of context for input
    max_reserved_out = max(256, int(eff_limit * 0.40))
    if reserved_output > max_reserved_out:
        reserved_output = max_reserved_out

    overhead = sys_est.tokens + inst_est.tokens + schema_est.tokens + conv_est.tokens
    available_input = max(0, eff_limit - overhead - reserved_output - safety_margin)
    required_total = overhead + in_est.tokens + reserved_output + safety_margin
    overflow = max(0, in_est.tokens - available_input)

    return StageTokenBudget(
        stage_id=stage_id,
        model_id=profile.model_id,
        provider_type=profile.provider_type,
        max_context_window=profile.max_context_window,
        effective_context_limit=eff_limit,
        system_prompt_tokens=sys_est.tokens,
        instructions_tokens=inst_est.tokens,
        schema_tokens=schema_est.tokens,
        conversation_context_tokens=conv_est.tokens,
        reserved_output_tokens=reserved_output,
        safety_margin_tokens=safety_margin,
        available_input_budget=available_input,
        input_tokens=in_est.tokens,
        required_total_tokens=required_total,
        overflow_tokens=overflow,
        is_overflow=overflow > 0,
        estimate_method=in_est.method if in_est.tokens > 0 else sys_est.method,
        discovery_source=profile.discovery_source,
    )


class BriefChunk(MultiStageContract):
    chunk_id: str
    heading: str
    text: str
    source_reference: str
    start_offset: int
    end_offset: int
    token_count: int


class ConsolidatedBrief(MultiStageContract):
    was_chunked: bool
    original_tokens: int
    consolidated_tokens: int
    chunk_count: int
    chunks: list[BriefChunk] = Field(default_factory=list)
    consolidated_text: str
    extracted_requirements: list[str] = Field(default_factory=list)
    extracted_constraints: list[str] = Field(default_factory=list)
    deduplicated_count: int = 0
    preservation_verified: bool = True
    preserved_anchors: list[str] = Field(default_factory=list)


def _split_semantic_sections(text: str) -> list[tuple[str, int, int, str]]:
    """Split text by requirement/heading first, preserving exact offsets."""
    matches = [m.start() for m in _SECTION_BOUNDARY.finditer(text)]
    points = [0, *matches, len(text)]
    sections: list[tuple[str, int, int, str]] = []
    for i in range(len(points) - 1):
        start, end = points[i], points[i + 1]
        raw = text[start:end]
        stripped = raw.strip()
        if not stripped:
            continue
        lead_ws = len(raw) - len(raw.lstrip())
        real_start = start + lead_ws
        real_end = real_start + len(stripped)
        first_line = stripped.splitlines()[0].strip()[:80]
        sections.append((first_line, real_start, real_end, stripped))
    return sections or [("Brief", 0, len(text), text.strip())]


def _split_by_paragraphs_and_sentences(text: str, base_offset: int, max_tokens: int) -> list[tuple[int, int, str]]:
    """Split oversized section by paragraph, then sentence boundary (never mid-sentence unless unavoidable)."""
    if estimate_tokens(text).tokens <= max_tokens:
        return [(base_offset, base_offset + len(text), text)]

    pieces: list[tuple[int, int, str]] = []
    cursor = 0
    paragraphs = re.split(r"(\n\s*\n)", text)
    current = ""
    current_start = base_offset

    def flush() -> None:
        nonlocal current, current_start
        if current.strip():
            pieces.append((current_start, current_start + len(current.strip()), current.strip()))
        current = ""

    for part in paragraphs:
        if not part:
            continue
        if not part.strip():
            cursor += len(part)
            continue
        part_start = base_offset + cursor
        cursor += len(part)
        if estimate_tokens(part).tokens <= max_tokens:
            candidate = f"{current}\n\n{part}" if current else part
            if estimate_tokens(candidate).tokens <= max_tokens:
                if not current:
                    current_start = part_start
                current = candidate
            else:
                flush()
                current_start = part_start
                current = part
        else:
            flush()
            # Split long paragraph by sentence boundary
            sentences = _SENTENCE_BOUNDARY.split(part)
            sent_buf = ""
            sent_start = part_start
            sent_cursor = 0
            for sent in sentences:
                if not sent:
                    continue
                if estimate_tokens(sent).tokens > max_tokens:
                    if sent_buf:
                        pieces.append((sent_start, sent_start + len(sent_buf), sent_buf))
                        sent_buf = ""
                    # Last resort: word boundary split
                    words = sent.split()
                    wbuf = ""
                    for w in words:
                        cand_w = f"{wbuf} {w}".strip()
                        if estimate_tokens(cand_w).tokens <= max_tokens:
                            wbuf = cand_w
                        else:
                            if wbuf:
                                pieces.append((part_start + sent_cursor, part_start + sent_cursor + len(wbuf), wbuf))
                            wbuf = w
                    if wbuf:
                        pieces.append((part_start + sent_cursor, part_start + sent_cursor + len(wbuf), wbuf))
                else:
                    cand_s = f"{sent_buf} {sent}".strip()
                    if estimate_tokens(cand_s).tokens <= max_tokens:
                        if not sent_buf:
                            sent_start = part_start + sent_cursor
                        sent_buf = cand_s
                    else:
                        if sent_buf:
                            pieces.append((sent_start, sent_start + len(sent_buf), sent_buf))
                        sent_start = part_start + sent_cursor
                        sent_buf = sent
                sent_cursor += len(sent) + 1
            if sent_buf:
                pieces.append((sent_start, sent_start + len(sent_buf), sent_buf))
    flush()
    return pieces


def chunk_and_consolidate_brief(
    brief: str,
    *,
    available_input_budget: int,
    preserve_ratio: float = 0.65,
) -> ConsolidatedBrief:
    """Chunk an oversized brief semantically, consolidate & deduplicate, and verify no key facts are lost."""
    clean = brief.strip()
    orig_tokens = estimate_tokens(clean).tokens
    target_budget = max(256, int(available_input_budget * preserve_ratio))

    if orig_tokens <= target_budget:
        return ConsolidatedBrief(
            was_chunked=False,
            original_tokens=orig_tokens,
            consolidated_tokens=orig_tokens,
            chunk_count=1,
            chunks=[
                BriefChunk(
                    chunk_id="chunk-001",
                    heading="Full Brief",
                    text=clean,
                    source_reference=f"brief:chars[0:{len(clean)}]",
                    start_offset=0,
                    end_offset=len(clean),
                    token_count=orig_tokens,
                )
            ],
            consolidated_text=clean,
            preservation_verified=True,
        )

    # Chunk budget per slice
    chunk_max = max(180, min(target_budget // 2, 1200))
    sections = _split_semantic_sections(clean)
    chunks: list[BriefChunk] = []
    idx = 0
    for heading, start, end, body in sections:
        sub_pieces = _split_by_paragraphs_and_sentences(body, start, chunk_max)
        for sub_start, sub_end, sub_text in sub_pieces:
            idx += 1
            chunks.append(
                BriefChunk(
                    chunk_id=f"chunk-{idx:03d}",
                    heading=heading,
                    text=sub_text,
                    source_reference=f"brief:chars[{sub_start}:{sub_end}]",
                    start_offset=sub_start,
                    end_offset=sub_end,
                    token_count=estimate_tokens(sub_text).tokens,
                )
            )

    # Extract & deduplicate key requirements/constraints across chunks while keeping source refs
    seen_norm: set[str] = set()
    extracted_reqs: list[str] = []
    extracted_constraints: list[str] = []
    dedup_count = 0
    anchors: list[str] = []
    constraint_rx = re.compile(
        r"\b(must|never|cannot|without|offline|compliance|security|budget|sla|limit|max|zero|failover|isolation|encrypt|gdpr|hipaa|pci|iso)\b|ต้อง|ห้าม|ข้อจำกัด|ความปลอดภัย",
        re.IGNORECASE,
    )

    consolidated_lines: list[str] = []
    for ch in chunks:
        chunk_points: list[str] = []
        for raw_line in ch.text.splitlines():
            line = re.sub(r"^\s*[-*•]\s*", "", raw_line).strip()
            if len(line) < 8:
                continue
            norm = " ".join(line.casefold().split())
            if norm in seen_norm:
                dedup_count += 1
                continue
            seen_norm.add(norm)
            if constraint_rx.search(line):
                extracted_constraints.append(f"[{ch.chunk_id}] {line[:220]}")
                anchors.append(norm[:40])
            else:
                extracted_reqs.append(f"[{ch.chunk_id}] {line[:220]}")
            chunk_points.append(line[:240])
        if chunk_points:
            # Take representative top lines from each chunk so every chunk contributes
            summary = " | ".join(chunk_points[:3])
            consolidated_lines.append(f"[{ch.chunk_id} · {ch.source_reference}] {summary}")

    # Use Core IntelligentContextManager hierarchical rollup if consolidated lines still exceed budget
    consolidated_text = "\n".join(consolidated_lines)
    if estimate_tokens(consolidated_text).tokens > target_budget:
        cm = IntelligentContextManager()
        units = [
            ContextUnit(
                unit_id=ch.chunk_id,
                content=ch.text,
                source_references=(ch.source_reference,),
                group=ch.heading,
            )
            for ch in chunks
        ]
        plan = cm.calculate_budget(
            runtime_context_limit=max(4096, available_input_budget + 2048),
            reserved_output_tokens=512,
            user_input=consolidated_text,
        )
        state = cm.process_with_recovery(brief=chunks[0].heading, units=units, budget_plan=plan)
        if state.final_summary:
            consolidated_text = state.final_summary
        # Hard-bound to target_budget while preserving top constraints
        if estimate_tokens(consolidated_text).tokens > target_budget:
            must_block = "\n".join(extracted_constraints[:10])
            head_lines = []
            running = estimate_tokens(must_block).tokens
            for line in consolidated_lines:
                t = estimate_tokens(line).tokens
                if running + t + 16 > target_budget:
                    break
                head_lines.append(line)
                running += t
            consolidated_text = "\n".join([*head_lines, "KEY CONSTRAINTS:", must_block]).strip()

    # Verify preservation: check that key constraints/chunk IDs are represented
    cons_lower = consolidated_text.casefold()
    preserved = [a for a in anchors[:12] if a[:20] in cons_lower]
    verified = (len(preserved) > 0 or not anchors) and len(consolidated_text) > 0

    return ConsolidatedBrief(
        was_chunked=True,
        original_tokens=orig_tokens,
        consolidated_tokens=estimate_tokens(consolidated_text).tokens,
        chunk_count=len(chunks),
        chunks=chunks,
        consolidated_text=consolidated_text,
        extracted_requirements=extracted_reqs[:32],
        extracted_constraints=extracted_constraints[:24],
        deduplicated_count=dedup_count,
        preservation_verified=verified,
        preserved_anchors=preserved,
    )


def rank_tools_for_context(
    tools: list[dict[str, Any]],
    query_text: str,
) -> list[dict[str, Any]]:
    """Rank available tools by relevance to the brief/agent context (replaces alphabetical slicing)."""
    if not tools:
        return []
    query_tokens = set(re.findall(r"[a-z0-9\u0E00-\u0E7F]{2,}", (query_text or "").casefold()))
    if not query_tokens:
        return list(tools)

    scored: list[tuple[int, str, str, dict[str, Any]]] = []
    for item in tools:
        name = str(item.get("name") or "")
        desc = str(item.get("description") or "")
        caps = " ".join(str(c) for c in (item.get("capabilities") or []))
        schema_sum = str(item.get("input_schema_summary") or "")
        pkg = str(item.get("catalog_package_id") or "")
        ttype = str(item.get("type") or "")
        name_toks = set(re.findall(r"[a-z0-9\u0E00-\u0E7F]{2,}", f"{name} {caps} {pkg}".casefold()))
        body_toks = set(re.findall(r"[a-z0-9\u0E00-\u0E7F]{2,}", f"{desc} {schema_sum} {ttype}".casefold()))
        score = len(query_tokens & name_toks) * 3 + len(query_tokens & (body_toks - name_toks))
        # Direct substring boost for multi-char Thai/domain keywords
        haystack = f"{name} {desc} {caps}".casefold()
        for tok in query_tokens:
            if len(tok) >= 4 and tok in haystack:
                score += 1
        scored.append((score, name.casefold(), str(item.get("id") or ""), item))

    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    return [row[3] for row in scored]


def assemble_progressive_agent_context(
    *,
    global_objective: str,
    target_slots: list[BlueprintAgentSlot],
    all_slots: list[BlueprintAgentSlot],
    knowledge_package: KnowledgePackage | None,
    consolidated_brief: ConsolidatedBrief,
    available_tools: list[dict[str, Any]],
    available_input_budget: int,
    installable_packages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build focused per-agent/batch context without dumping unrelated agents or full raw briefs."""
    target_tokens = set(
        re.findall(
            r"[a-z0-9\u0E00-\u0E7F]{3,}",
            " ".join(
                f"{s.name} {s.task_summary} {' '.join(s.responsibilities)}"
                for s in target_slots
            ).casefold(),
        )
    )

    # Filter relevant constraints & brief chunks for these target agents
    relevant_constraints = [
        c for c in consolidated_brief.extracted_constraints
        if not target_tokens or any(tok in c.casefold() for tok in target_tokens)
    ][:8] or consolidated_brief.extracted_constraints[:5]

    relevant_chunks: list[dict[str, str]] = []
    for ch in consolidated_brief.chunks:
        ch_lower = ch.text.casefold()
        score = sum(1 for tok in target_tokens if tok in ch_lower)
        if score > 0 or len(consolidated_brief.chunks) <= 2:
            relevant_chunks.append({
                "chunk_id": ch.chunk_id,
                "source_reference": ch.source_reference,
                "excerpt": ch.text[:800],
                "_score": str(score),
            })
    relevant_chunks.sort(key=lambda item: int(item["_score"]), reverse=True)
    relevant_chunks_clean = [
        {"chunk_id": c["chunk_id"], "source_reference": c["source_reference"], "excerpt": c["excerpt"]}
        for c in relevant_chunks[:3]
    ]

    # Filter confirmed facts from KnowledgePackage relevant to target agents
    confirmed_facts: list[str] = []
    if knowledge_package is not None:
        for ev in knowledge_package.accepted_evidence:
            if isinstance(ev, dict):
                label = ev.get("topic") or ev.get("domain") or ev.get("kind") or "evidence"
                quotes = ev.get("quotes") or []
                body = (
                    str(quotes[0])
                    if quotes
                    else str(ev.get("statement") or ev.get("text") or ev.get("title") or ev.get("source_id") or "")
                )
            else:
                label = getattr(ev, "topic", None) or getattr(ev, "domain", None) or "evidence"
                quotes = getattr(ev, "quotes", None) or []
                body = (
                    str(quotes[0])
                    if quotes
                    else str(getattr(ev, "statement", None) or getattr(ev, "text", None) or "")
                )
            if not body:
                continue
            text = f"{label}: {body[:180]}"
            if not target_tokens or any(tok in text.casefold() for tok in target_tokens):
                if text[:220] not in confirmed_facts:
                    confirmed_facts.append(text[:220])
        confirmed_facts = confirmed_facts[:6]

    team_outline = [
        {"key": s.agent_id, "role": s.role, "parent": s.parent_id, "name": s.name}
        for s in all_slots
    ]

    ranking_query = " ".join([
        global_objective,
        *(f"{s.name} {s.task_summary} {' '.join(s.responsibilities)}" for s in target_slots),
        *relevant_constraints,
    ])
    ranked_tools = rank_tools_for_context(available_tools, ranking_query)
    compact_packages = [
        {
            "id": pkg.get("id"),
            "name": pkg.get("name"),
            "tool_type": pkg.get("tool_type"),
            "one_click": bool(pkg.get("one_click", False)),
            "operations": (pkg.get("operations") or [])[:4],
        }
        for pkg in (installable_packages or [])[:8]
    ]

    payload: dict[str, Any] = {
        "global_objective": global_objective[:1000],
        "team_hierarchy": team_outline,
        "agents_to_define": [
            {
                "key": s.agent_id,
                "role": s.role,
                "parent": s.parent_id,
                "name": s.name,
                "responsibilities": s.responsibilities,
                "task_summary": s.task_summary,
            }
            for s in target_slots
        ],
        "relevant_constraints": relevant_constraints,
        "relevant_brief_excerpts": relevant_chunks_clean,
        "confirmed_knowledge_facts": confirmed_facts,
        "available_tools": ranked_tools[:20],
        **({"installable_catalog_packages": compact_packages} if compact_packages else {}),
    }

    # Trim progressively if tight local model budget is still exceeded
    if estimate_tokens(payload).tokens > available_input_budget and payload["relevant_brief_excerpts"]:
        payload["relevant_brief_excerpts"] = [
            {**item, "excerpt": item["excerpt"][:300]} for item in payload["relevant_brief_excerpts"][:2]
        ]
    if estimate_tokens(payload).tokens > available_input_budget:
        payload["relevant_brief_excerpts"] = payload["relevant_brief_excerpts"][:1]
        payload["confirmed_knowledge_facts"] = payload["confirmed_knowledge_facts"][:3]
    if estimate_tokens(payload).tokens > available_input_budget:
        payload["available_tools"] = payload["available_tools"][:8]
        payload.pop("installable_catalog_packages", None)
    return payload


# ---------------------------------------------------------------------------
# PART B & C — Compact Stage Schemas, Truncation Detection & Targeted Recovery
# ---------------------------------------------------------------------------

class Stage1BlueprintSlot(MultiStageContract):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    role: AgentType
    parent: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    name: str = Field(min_length=1, max_length=160)
    description: ShortLine
    responsibilities: list[ShortLine] = Field(min_length=1, max_length=6)
    task_summary: str = Field(default="", max_length=320)


class Stage1BlueprintOutput(MultiStageContract):
    name: str = Field(min_length=1, max_length=160)
    description: ShortLine
    objectives: list[ShortLine] = Field(min_length=1, max_length=8)
    assumptions: list[ShortLine] = Field(default_factory=list, max_length=8)
    clarifications: list[ShortLine] = Field(default_factory=list, max_length=8)
    agents: list[Stage1BlueprintSlot] = Field(min_length=3, max_length=MAX_AGENTS)
    execution: ArchitectExecution = Field(default_factory=ArchitectExecution)


class Stage2AgentContract(MultiStageContract):
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    instructions: str = Field(min_length=1, max_length=2400)
    review: ShortLine
    capabilities: list[str] = Field(min_length=1, max_length=8)
    input_contract: dict[str, Any] = Field(default_factory=lambda: {"task": "string"})
    output_contract: dict[str, Any] = Field(default_factory=lambda: {"result": "string"})
    model_requirement: ShortLine = "Qualified for assigned role"
    model_ref: str | None = None
    tool_need: ExternalToolNeed | None = None
    streaming_excerpt: ShortLine | None = None
    tools: list[ProposedTool] = Field(default_factory=list, max_length=4)


class Stage2AgentBatchOutput(MultiStageContract):
    agents: list[Stage2AgentContract] = Field(min_length=1, max_length=MAX_AGENTS)


class TruncationAnalysis(MultiStageContract):
    is_truncated: bool = False
    is_valid_json: bool = False
    reason: str = "ok"
    finish_reason: str | None = None
    missing_closing: bool = False
    unterminated_string: bool = False
    syntax_error: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    duplicate_ids: list[str] = Field(default_factory=list)
    invalid_references: list[str] = Field(default_factory=list)
    raw_length: int = 0


def _strip_markdown_fences(text: str) -> str:
    cleaned = _REASONING_PREFIX.sub("", text, count=1).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3].strip()
    return cleaned


def _check_json_balance(text: str) -> tuple[bool, bool]:
    """Return (missing_closing, unterminated_string) for JSON text."""
    depth_obj = 0
    depth_arr = 0
    in_string = False
    escaped = False
    seen_open = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth_obj += 1
            seen_open = True
        elif ch == "}":
            depth_obj -= 1
        elif ch == "[":
            depth_arr += 1
            seen_open = True
        elif ch == "]":
            depth_arr -= 1
    missing_closing = (not seen_open) or depth_obj > 0 or depth_arr > 0
    return missing_closing, in_string


def detect_truncation(
    raw_content: Any,
    *,
    finish_reason: str | None = None,
    required_fields: tuple[str, ...] = (),
) -> TruncationAnalysis:
    """Detect output truncation, incomplete JSON, missing closing structures, or missing required fields."""
    if finish_reason in _TRUNCATION_FINISH_REASONS or incomplete_response_code(finish_reason) == "output_truncated":
        raw_str = raw_content if isinstance(raw_content, str) else json.dumps(raw_content or "", ensure_ascii=False)
        missing_closing, unterm = _check_json_balance(_strip_markdown_fences(raw_str))
        return TruncationAnalysis(
            is_truncated=True,
            is_valid_json=False,
            reason="provider_finish_reason_truncated",
            finish_reason=finish_reason,
            missing_closing=missing_closing,
            unterminated_string=unterm,
            raw_length=len(raw_str),
        )

    if isinstance(raw_content, dict):
        missing = [f for f in required_fields if f not in raw_content or raw_content[f] is None]
        return TruncationAnalysis(
            is_truncated=bool(missing),
            is_valid_json=True,
            reason="missing_required_fields" if missing else "ok",
            finish_reason=finish_reason,
            missing_fields=missing,
            raw_length=len(json.dumps(raw_content, ensure_ascii=False)),
        )

    raw_str = str(raw_content or "")
    cleaned = _strip_markdown_fences(raw_str)
    if not cleaned:
        return TruncationAnalysis(
            is_truncated=True,
            is_valid_json=False,
            reason="empty_response",
            finish_reason=finish_reason,
            missing_closing=True,
            raw_length=len(raw_str),
        )

    missing_closing, unterm = _check_json_balance(cleaned)
    try:
        parsed, _ = normalize_decision_output(cleaned, unwrap_wrappers=False)
        if not isinstance(parsed, dict):
            return TruncationAnalysis(
                is_truncated=True,
                is_valid_json=False,
                reason="non_object_json",
                finish_reason=finish_reason,
                raw_length=len(raw_str),
            )
        missing = [f for f in required_fields if f not in parsed or parsed[f] is None]
        return TruncationAnalysis(
            is_truncated=False,
            is_valid_json=True,
            reason="missing_required_fields" if missing else "ok",
            finish_reason=finish_reason,
            missing_fields=missing,
            raw_length=len(raw_str),
        )
    except Exception as exc:
        is_trunc = missing_closing or unterm or cleaned.rstrip().endswith((",", ":", "\\"))
        return TruncationAnalysis(
            is_truncated=is_trunc,
            is_valid_json=False,
            reason="incomplete_json_truncated" if is_trunc else "json_syntax_error",
            finish_reason=finish_reason,
            missing_closing=missing_closing,
            unterminated_string=unterm,
            syntax_error=str(exc)[:200],
            raw_length=len(raw_str),
        )


def extract_complete_agent_objects(
    raw_text: str,
    expected_keys: list[str],
    *,
    contract: type[BaseModel] = Stage2AgentContract,
    redact: tuple[str, ...] = (),
) -> tuple[dict[str, BaseModel], list[str]]:
    """Salvage ONLY 100% schema-valid complete agent objects from a truncated batch response.

    Incomplete / partial fragments are strictly discarded and reported in `missing_keys`
    for targeted continuation.
    """
    cleaned = _strip_markdown_fences(raw_text)
    expected_set = set(expected_keys)
    salvaged: dict[str, BaseModel] = {}

    # Locate the `"agents"` array start if present, otherwise scan top-level objects
    arr_match = re.search(r'"agents"\s*:\s*\[', cleaned)
    start_idx = arr_match.end() if arr_match else 0

    in_str = False
    escaped = False
    depth = 0
    obj_start: int | None = None
    for idx in range(start_idx, len(cleaned)):
        ch = cleaned[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                obj_start = idx
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and obj_start is not None:
                snippet = cleaned[obj_start : idx + 1]
                obj_start = None
                try:
                    raw_obj = json.loads(snippet)
                    if isinstance(raw_obj, dict) and raw_obj.get("key") in expected_set:
                        validated = contract.model_validate(sanitize_value(raw_obj, redact))
                        salvaged[getattr(validated, "key")] = validated
                except Exception:
                    # Strictly discard partial or invalid fragments
                    continue
        elif ch == "]" and depth == 0:
            break

    missing = [k for k in expected_keys if k not in salvaged]
    return salvaged, missing


def build_targeted_recovery_prompt(
    *,
    stage_id: str,
    truncation: TruncationAnalysis,
    completed_keys: list[str],
    missing_keys: list[str],
    missing_fields: list[str],
) -> dict[str, Any]:
    """Construct minimal targeted continuation guidance without re-sending already-valid items."""
    return {
        "recovery_mode": "targeted_continuation",
        "stage_id": stage_id,
        "failure_reason": truncation.reason,
        "already_completed_keys": completed_keys,
        "missing_keys_to_generate": missing_keys,
        "missing_fields": missing_fields,
        "instruction": (
            "Return ONLY valid, complete JSON for the missing items/fields listed above. "
            "Do not repeat already_completed_keys. Keep instructions concise so the JSON finishes cleanly."
        ),
    }


# ---------------------------------------------------------------------------
# PART D — Stage Checkpoint & Resume Store
# ---------------------------------------------------------------------------

class StageRetryRecord(MultiStageContract):
    attempt: int
    at: str
    reason: str
    provider: str | None = None
    model: str | None = None
    failover_from: str | None = None
    truncated: bool = False


class StageCheckpoint(MultiStageContract):
    job_id: str
    stage_id: str
    status: StageStatus = "pending"
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    output_snapshot: dict[str, Any] = Field(default_factory=dict)
    validation_result: dict[str, Any] = Field(default_factory=dict)
    retry_count: int = 0
    retry_history: list[StageRetryRecord] = Field(default_factory=list)
    provider: str | None = None
    model: str | None = None
    token_usage: dict[str, Any] = Field(default_factory=dict)
    items_processed: int = 0
    summary: str = ""
    error_details: dict[str, Any] | None = None
    started_at: str | None = None
    completed_at: str | None = None


class ProviderFailoverRecord(MultiStageContract):
    at: str
    stage_id: str
    from_model_id: str
    from_provider: str
    to_model_id: str
    to_provider: str
    error_category: str
    reason: str
    new_effective_context: int


class PipelineCheckpointState(MultiStageContract):
    schema_version: Literal[2] = 2
    job_id: str
    request_payload: dict[str, Any] = Field(default_factory=dict)
    current_stage: str = "learning_retrieval"
    stages: dict[str, StageCheckpoint] = Field(default_factory=dict)
    brief_consolidation: dict[str, Any] | None = None
    blueprint: dict[str, Any] | None = None
    agent_contracts: dict[str, dict[str, Any]] = Field(default_factory=dict)
    resource_assignments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    dependency_dag: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    provider_failovers: list[ProviderFailoverRecord] = Field(default_factory=list)
    backend_confirmed: bool = False
    context_budget: dict[str, Any] = Field(default_factory=dict)
    knowledge_sufficiency: str = "DISABLED"
    missing_requirements: list[dict[str, Any]] = Field(default_factory=list)
    critical_missing_ids: list[str] = Field(default_factory=list)
    learning_gate_override: dict[str, Any] | None = None
    draft_status: str = "validated"
    gate_block_reason: str = ""
    classification_version: int = 1
    open_domain_override: dict[str, Any] | None = None
    budget_extension: dict[str, Any] | None = None
    research_budget: dict[str, Any] | None = None
    continue_research_rounds: int = 0
    continue_research_requested: bool = False
    # Preserve backwards-compatible learning evidence checkpoint under the same persisted blob
    evidence: dict[str, Any] | None = None
    live_learning: dict[str, Any] | None = None
    research_checkpoint: dict[str, Any] | None = None
    vector: list[float] | None = None

    def ordered_stages(self) -> list[StageCheckpoint]:
        return [
            self.stages.get(sid) or StageCheckpoint(job_id=self.job_id, stage_id=sid)
            for sid in CANONICAL_STAGE_IDS
        ]

    def can_reuse_stage(self, stage_id: str) -> bool:
        st = self.stages.get(stage_id)
        return st is not None and st.status in ("completed", "completed_with_gaps")

    def invalidate_from(self, stage_id: str) -> None:
        """Reset stage_id and all downstream stages while preserving completed upstream checkpoints."""
        if stage_id not in CANONICAL_STAGE_IDS:
            return
        idx = CANONICAL_STAGE_IDS.index(stage_id)
        for sid in CANONICAL_STAGE_IDS[idx:]:
            existing = self.stages.get(sid)
            retries = existing.retry_count if existing else 0
            history = list(existing.retry_history) if existing else []
            self.stages[sid] = StageCheckpoint(
                job_id=self.job_id,
                stage_id=sid,
                status="pending",
                retry_count=retries,
                retry_history=history,
            )
            if sid == "learning_retrieval":
                self.live_learning = None
            elif sid == "team_blueprint":
                self.blueprint = None
                self.agent_contracts = {}
            elif sid == "agent_definition":
                # Preserve any already-validated agents only on resume; explicit stage retry clears invalid ones
                pass
            elif sid == "capability_assignment":
                self.resource_assignments = {}
            elif sid == "dependency_mapping":
                self.dependency_dag = None
            elif sid == "team_validation":
                self.validation = None
            elif sid == "team_assembly":
                self.backend_confirmed = False


def init_pipeline_state(
    job_id: str,
    *,
    request_payload: dict[str, Any] | None = None,
    restored_blob: dict[str, Any] | None = None,
) -> PipelineCheckpointState:
    """Create or rehydrate a PipelineCheckpointState from a persisted ArchitectJob checkpoint."""
    if isinstance(restored_blob, dict) and restored_blob.get("schema_version") == 2 and "stages" in restored_blob:
        try:
            state = PipelineCheckpointState.model_validate({**restored_blob, "job_id": job_id})
            for sid in CANONICAL_STAGE_IDS:
                if sid not in state.stages:
                    state.stages[sid] = StageCheckpoint(job_id=job_id, stage_id=sid)
                else:
                    state.stages[sid].job_id = job_id
            if request_payload and not state.request_payload:
                state.request_payload = request_payload
            return state
        except ValidationError:
            pass

    stages = {sid: StageCheckpoint(job_id=job_id, stage_id=sid) for sid in CANONICAL_STAGE_IDS}
    state = PipelineCheckpointState(
        job_id=job_id,
        request_payload=request_payload or {},
        stages=stages,
    )
    # Backwards-compat: import legacy learning_checkpoint (`evidence`) if present
    if isinstance(restored_blob, dict) and "evidence" in restored_blob:
        state.evidence = restored_blob.get("evidence")
        state.vector = restored_blob.get("vector")
    return state


# ---------------------------------------------------------------------------
# PART E — Provider Resilience & Failover Selection
# ---------------------------------------------------------------------------

FAILOVER_ELIGIBLE_CATEGORIES = frozenset({
    "rate_limit",
    "quota_exhausted",
    "timeout",
    "network",
    "capacity",
    "context_overflow",
    "truncation_ceiling",
    "model_unavailable",
    "empty_response",
    "truncated_response",
    "invalid_json",
    "stream_interrupted",
    "invalid_response",
    "malformed_response",
    "provider_error",
})


class FailoverDecision(MultiStageContract):
    should_failover: bool
    error_category: str
    retryable: bool
    selected_model_id: str | None = None
    selected_provider_connection_id: str | None = None
    selected_provider_type: str | None = None
    selected_effective_context: int | None = None
    reason: str


def select_failover_candidate(
    *,
    error_category: str,
    current_model_id: str,
    tried_model_ids: set[str],
    candidates: list[dict[str, Any]],
    required_context_tokens: int,
    require_tools: bool = False,
) -> FailoverDecision:
    """Choose a compatible backup model verifying context window and capabilities before switching.

    Each candidate dict contains:
      id, model_id, provider_connection_id, provider_type, architect_eligible,
      effective_context_limit, supports_tools, supports_structured_output
    """
    if error_category not in FAILOVER_ELIGIBLE_CATEGORIES:
        return FailoverDecision(
            should_failover=False,
            error_category=error_category,
            retryable=False,
            reason=f"Error category '{error_category}' is not eligible for provider failover.",
        )

    viable: list[dict[str, Any]] = []
    for cand in candidates:
        cid = cand.get("id")
        if not cid or cid == current_model_id or cid in tried_model_ids:
            continue
        if not cand.get("architect_eligible"):
            continue
        ctx = int(cand.get("effective_context_limit") or 0)
        if ctx < required_context_tokens:
            continue
        if require_tools and not cand.get("supports_tools"):
            continue
        viable.append(cand)

    if not viable:
        return FailoverDecision(
            should_failover=False,
            error_category=error_category,
            retryable=True,
            reason="No alternative qualified model meets the required context window and capabilities.",
        )

    # Prefer models with larger context window (especially after context_overflow/truncation_ceiling)
    viable.sort(key=lambda c: (-int(c.get("effective_context_limit") or 0), str(c.get("id"))))
    chosen = viable[0]
    return FailoverDecision(
        should_failover=True,
        error_category=error_category,
        retryable=True,
        selected_model_id=str(chosen["id"]),
        selected_provider_connection_id=str(chosen["provider_connection_id"]),
        selected_provider_type=str(chosen["provider_type"]),
        selected_effective_context=int(chosen["effective_context_limit"]),
        reason=f"Failing over to {chosen.get('provider_type')}/{chosen.get('model_id')} "
               f"(effective_context={chosen['effective_context_limit']}) after {error_category}.",
    )


# ---------------------------------------------------------------------------
# Helpers: Adaptive Batch Size & Blueprint -> Pipeline Conversion
# ---------------------------------------------------------------------------

def choose_agent_batch_size(profile: ModelContextProfile, total_agents: int) -> int:
    """Choose Stage 2 batch size dynamically per model context & output capacity."""
    if profile.effective_context_limit < 8192 or profile.max_output_tokens <= 1536:
        return 1
    if profile.effective_context_limit < 32768:
        return 1
    if profile.provider_type == "ollama" and profile.max_output_tokens < 3072:
        return 1
    if total_agents >= 6:
        return 2
    return min(2, max(1, total_agents))


def blueprint_to_pipeline_blueprint(bp: Stage1BlueprintOutput) -> TeamBlueprint:
    return TeamBlueprint(
        team_objective=" ".join(bp.objectives) or bp.description,
        agent_count=len(bp.agents),
        agents=[
            BlueprintAgentSlot(
                agent_id=a.key,
                role=a.role.value if hasattr(a.role, "value") else str(a.role),
                parent_id=a.parent,
                name=a.name,
                responsibilities=list(a.responsibilities),
                task_summary=a.task_summary or a.description,
            )
            for a in bp.agents
        ],
        task_breakdown=[
            {"agent_id": a.key, "role": a.role.value if hasattr(a.role, "value") else str(a.role), "summary": a.task_summary or a.description}
            for a in bp.agents
        ],
    )


def derive_task_nodes_from_blueprint(bp: TeamBlueprint) -> list[TaskNode]:
    """Derive a verifiable hierarchical + parallel DAG from Blueprint slots with explicit review gates."""
    by_role_specialists = [a for a in bp.agents if a.role == "specialist"]
    by_role_managers = [a for a in bp.agents if a.role == "manager"]
    roots = [a for a in bp.agents if a.role == "root"]
    root_id = roots[0].agent_id if roots else None
    nodes: list[TaskNode] = []

    spec_tasks_by_manager: dict[str, list[str]] = {}
    for sp in by_role_specialists:
        tid = f"task_{sp.agent_id}"
        nodes.append(
            TaskNode(
                task_id=tid,
                owner_agent_id=sp.agent_id,
                reviewer_agent_id=sp.parent_id,
                description=sp.task_summary or sp.responsibilities[0],
                depends_on=[],
            )
        )
        if sp.parent_id:
            spec_tasks_by_manager.setdefault(sp.parent_id, []).append(tid)

    mgr_task_ids: list[str] = []
    for mgr in by_role_managers:
        tid = f"task_{mgr.agent_id}"
        deps = spec_tasks_by_manager.get(mgr.agent_id, [])
        nodes.append(
            TaskNode(
                task_id=tid,
                owner_agent_id=mgr.agent_id,
                reviewer_agent_id=root_id,
                description=f"Review and integrate: {mgr.task_summary or mgr.responsibilities[0]}",
                depends_on=deps,
            )
        )
        mgr_task_ids.append(tid)

    for root in roots:
        nodes.append(
            TaskNode(
                task_id=f"task_{root.agent_id}",
                owner_agent_id=root.agent_id,
                reviewer_agent_id=None,
                description=f"Final synthesis and approval: {root.task_summary or bp.team_objective[:120]}",
                depends_on=mgr_task_ids,
            )
        )
    return nodes


def build_agent_definitions(
    bp: Stage1BlueprintOutput,
    contracts: dict[str, Stage2AgentContract],
    model_entries: dict[str, ModelRegistryEntry | None],
) -> dict[str, AgentDefinition]:
    defs: dict[str, AgentDefinition] = {}
    for slot in bp.agents:
        detail = contracts[slot.key]
        defs[slot.key] = AgentDefinition(
            agent_id=slot.key,
            role=slot.role.value if hasattr(slot.role, "value") else str(slot.role),
            parent_id=slot.parent,
            name=slot.name,
            system_instructions=detail.instructions if len(detail.instructions) >= 10 else f"{detail.instructions} Follow assigned scope.",
            responsibilities=list(slot.responsibilities),
            input_contract=detail.input_contract or {"task": "string"},
            output_contract=detail.output_contract or {"result": "string"},
            capabilities=list(detail.capabilities),
            model_selection=model_entries.get(slot.key),
            execution_constraints={
                "max_manager_revisions": bp.execution.max_manager_revisions,
                "max_final_revisions": bp.execution.max_final_revisions,
            },
        )
    return defs


def assemble_team_design(
    bp: Stage1BlueprintOutput,
    contracts: dict[str, Stage2AgentContract],
) -> TeamDesign:
    """Combine validated Stage 1 Blueprint + Stage 2 Agent Contracts into Studio's TeamDesign."""
    agents: list[ProposedAgent] = []
    for slot in bp.agents:
        detail = contracts[slot.key]
        agents.append(
            ProposedAgent(
                key=slot.key,
                role=slot.role,
                parent=slot.parent,
                name=slot.name,
                description=slot.description,
                responsibilities=list(slot.responsibilities),
                review=detail.review,
                instructions=detail.instructions,
                capabilities=list(detail.capabilities),
                model_requirement=detail.model_requirement,
                model_ref=detail.model_ref,
                requires_tools=detail.tool_need is not None,
                requires_streaming=detail.streaming_excerpt is not None,
                tool_need=detail.tool_need,
                streaming_excerpt=detail.streaming_excerpt,
                tools=list(detail.tools),
            )
        )
    return TeamDesign(
        name=bp.name,
        description=bp.description,
        objectives=list(bp.objectives),
        assumptions=list(bp.assumptions),
        clarifications=list(bp.clarifications),
        agents=agents,
        execution=bp.execution,
    )


def validate_blueprint_structure(bp: Stage1BlueprintOutput, max_agents: int, *, exact_agents: int | None = None) -> list[str]:
    """Validate Stage 1 Blueprint invariants before saving checkpoint."""
    errors: list[str] = []
    if len(bp.agents) > max_agents:
        errors.append(f"Blueprint has {len(bp.agents)} agents, exceeding max_agents={max_agents}.")
    if exact_agents is not None and len(bp.agents) != exact_agents:
        errors.append(f"Blueprint must contain exactly {exact_agents} agents; found {len(bp.agents)}.")
    by_key = {a.key: a for a in bp.agents}
    if len(by_key) != len(bp.agents):
        errors.append("Duplicate agent keys in blueprint.")
    roots = [a for a in bp.agents if a.role == AgentType.ROOT]
    if len(roots) != 1 or roots[0].parent is not None:
        errors.append("Blueprint must define exactly one Root with parent=null.")
    managed = {a.parent for a in bp.agents if a.role == AgentType.SPECIALIST}
    for a in bp.agents:
        if a.role == AgentType.MANAGER:
            parent = by_key.get(a.parent)
            if parent is None or parent.role != AgentType.ROOT:
                errors.append(f"Manager '{a.key}' must have Root as parent.")
            if a.key not in managed:
                errors.append(f"Manager '{a.key}' must manage at least one Specialist.")
        elif a.role == AgentType.SPECIALIST:
            parent = by_key.get(a.parent)
            if parent is None or parent.role != AgentType.MANAGER:
                errors.append(f"Specialist '{a.key}' must have a Manager as parent.")
    return errors


def normalize_stage1_blueprint_output(raw_dict: Any) -> Any:
    """Clamp verbose local-model Stage 1 string fields before Pydantic validation.

    Preserves agent topology and user intent while preventing avoidable
    ``string_too_long`` / whitespace failures from small local models.
    """
    if not isinstance(raw_dict, dict):
        return raw_dict
    cleaned = deepcopy(raw_dict)

    def _clamp_str(val: Any, limit: int, fallback: str = "") -> str:
        text = " ".join(str(val or "").split()).strip()
        if not text:
            return fallback
        return text[:limit]

    if "name" in cleaned:
        cleaned["name"] = _clamp_str(cleaned.get("name"), 120, "Multi-Agent Team")
    if "description" in cleaned:
        cleaned["description"] = _clamp_str(cleaned.get("description"), 400, "Structured multi-agent team.")
    for list_field, item_limit, max_items in (
        ("objectives", 240, 8),
        ("assumptions", 380, 12),
        ("clarifications", 380, 12),
    ):
        raw_list = cleaned.get(list_field)
        if isinstance(raw_list, list):
            cleaned[list_field] = [
                _clamp_str(item, item_limit)
                for item in raw_list[:max_items]
                if _clamp_str(item, item_limit)
            ]
    raw_agents = cleaned.get("agents")
    if isinstance(raw_agents, list):
        seen_keys: set[str] = set()
        norm_agents = []
        for idx, item in enumerate(raw_agents):
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            raw_key = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(entry.get("key") or f"agent_{idx + 1}").strip()).strip("_")[:48] or f"agent_{idx + 1}"
            if raw_key in seen_keys:
                raw_key = f"{raw_key[:42]}_{idx + 1}"
            seen_keys.add(raw_key)
            entry["key"] = raw_key
            if "name" in entry:
                entry["name"] = _clamp_str(entry.get("name"), 120, raw_key)
            if "description" in entry:
                entry["description"] = _clamp_str(entry.get("description"), 400, entry.get("name") or raw_key)
            if "task_summary" in entry and entry["task_summary"] is not None:
                entry["task_summary"] = _clamp_str(entry.get("task_summary"), 240)
            resps = entry.get("responsibilities")
            if isinstance(resps, str) and resps.strip():
                resps = [resps.strip()]
            if isinstance(resps, list):
                norm_resps = [_clamp_str(r, 240) for r in resps[:6] if _clamp_str(r, 240)]
                entry["responsibilities"] = norm_resps or [_clamp_str(entry.get("description") or entry.get("name"), 240, "Execute assigned responsibilities.")]
            norm_agents.append(entry)
        cleaned["agents"] = norm_agents
    return cleaned


def repair_stage1_blueprint_topology(
    bp: Stage1BlueprintOutput,
    *,
    max_agents: int,
    exact_agents: int | None = None,
) -> Stage1BlueprintOutput:
    """Deterministically repair Stage 1 hierarchy wiring defects (e.g. orphan Managers).

    Preserves total agent count, keys, names, and responsibilities so exact team
    sizing and warm/cold local-Ollama drafts never fail on ``Manager '...' must
    manage at least one Specialist`` or parent-key mismatches.
    """
    agents = list(bp.agents)
    if len(agents) < 3:
        return bp
    # 1. Ensure exactly one Root with parent=None
    roots = [i for i, a in enumerate(agents) if a.role == AgentType.ROOT]
    if not roots:
        agents[0] = agents[0].model_copy(update={"role": AgentType.ROOT, "parent": None})
        root_idx = 0
    else:
        root_idx = roots[0]
        agents[root_idx] = agents[root_idx].model_copy(update={"parent": None})
        for extra_idx in roots[1:]:
            agents[extra_idx] = agents[extra_idx].model_copy(update={"role": AgentType.MANAGER, "parent": agents[root_idx].key})
    root_key = agents[root_idx].key

    # 2. Ensure at least one Manager exists
    mgr_indices = [i for i, a in enumerate(agents) if a.role == AgentType.MANAGER]
    if not mgr_indices:
        candidate_idx = next((i for i in range(len(agents)) if i != root_idx), None)
        if candidate_idx is not None:
            agents[candidate_idx] = agents[candidate_idx].model_copy(update={"role": AgentType.MANAGER, "parent": root_key})
            mgr_indices = [candidate_idx]

    # Ensure every Manager reports to Root
    for idx in mgr_indices:
        if agents[idx].parent != root_key:
            agents[idx] = agents[idx].model_copy(update={"parent": root_key})

    # 3. Ensure every Specialist reports to an existing Manager
    mgr_keys = [agents[i].key for i in mgr_indices]
    mgr_key_set = set(mgr_keys)
    spec_counts = {k: 0 for k in mgr_keys}
    for i, a in enumerate(agents):
        if a.role == AgentType.SPECIALIST:
            if a.parent not in mgr_key_set:
                target_mgr = min(mgr_keys, key=lambda k: spec_counts[k])
                agents[i] = a.model_copy(update={"parent": target_mgr})
                spec_counts[target_mgr] += 1
            else:
                spec_counts[a.parent] += 1

    # 4. Repair orphan Managers (Managers with 0 Specialists) without altering agent count
    orphan_indices = [i for i in mgr_indices if spec_counts.get(agents[i].key, 0) == 0]
    if orphan_indices:
        active_mgr_keys = [k for k in mgr_keys if spec_counts.get(k, 0) > 0]
        if active_mgr_keys:
            # First redistribute a specialist from any manager owning >= 2 specialists,
            # otherwise demote the orphan manager into a specialist under the primary manager.
            for o_idx in orphan_indices:
                donor_mgr = next((k for k in active_mgr_keys if spec_counts.get(k, 0) >= 2), None)
                if donor_mgr is not None:
                    moved = False
                    for s_idx, sa in enumerate(agents):
                        if sa.role == AgentType.SPECIALIST and sa.parent == donor_mgr:
                            agents[s_idx] = sa.model_copy(update={"parent": agents[o_idx].key})
                            spec_counts[donor_mgr] -= 1
                            spec_counts[agents[o_idx].key] += 1
                            active_mgr_keys.append(agents[o_idx].key)
                            moved = True
                            break
                    if moved:
                        continue
                target_mgr = min(active_mgr_keys, key=lambda k: spec_counts[k])
                agents[o_idx] = agents[o_idx].model_copy(update={"role": AgentType.SPECIALIST, "parent": target_mgr})
                spec_counts[target_mgr] += 1
        elif len(mgr_indices) >= 2:
            # All managers are orphans (e.g. 1 Root + 2 Managers, 0 Specialists):
            # keep the first Manager and turn the remaining orphan Managers into Specialists under it.
            primary_mgr_key = agents[mgr_indices[0]].key
            for o_idx in mgr_indices[1:]:
                agents[o_idx] = agents[o_idx].model_copy(update={"role": AgentType.SPECIALIST, "parent": primary_mgr_key})

    repaired = bp.model_copy(update={"agents": agents})
    if not validate_blueprint_structure(repaired, max_agents, exact_agents=exact_agents):
        return repaired
    return bp


def blueprint_repair_feedback(bp: Stage1BlueprintOutput, errors: list[str], max_agents: int,
                              exact_agents: int | None = None) -> str:
    """Supply the actual rejected topology and preserve unaffected responsibilities."""
    return json.dumps({
        "validation_errors": errors,
        "previous_agents": [
            {"key": agent.key, "role": agent.role.value, "parent": agent.parent,
             "name": agent.name, "responsibilities": agent.responsibilities}
            for agent in bp.agents
        ],
        "max_agents": max_agents,
        "exact_agents": exact_agents,
        "repair": (
            "Return a complete valid blueprint. Keep unaffected roles, keys and responsibilities. "
            "Correct only the listed topology/count errors; redistribute overlapping duties if a "
            "manager has no specialist and the allowed team size cannot cover another manager. "
            "Each manager must own at least one specialist. Recheck all parent keys and the total."
        ),
    }, ensure_ascii=False)


_OFF_DOMAIN_CAPABILITY_RULES: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = (
    (
        frozenset({
            "network-design",
            "network-architecture",
            "network-engineering",
            "network-configuration",
            "firewall-configuration",
            "router-configuration",
            "vlan-design",
            "bgp-routing",
        }),
        re.compile(
            r"\b(?:network|networking|router|switch|firewall|vlan|subnet|bgp|ospf|tcp|udp|dns|dhcp|vpn|wan|lan|cisco|mikrotik|infrastructure|server|datacenter|ipsec)\b"
            r"|เครือข่าย|เราเตอร์|สวิตช์|ไฟร์วอลล์|เซิร์ฟเวอร์|โครงสร้างพื้นฐานเครือข่าย",
            re.I,
        ),
    ),
)


def off_domain_capabilities(capabilities: list[str] | tuple[str, ...], brief: str) -> list[str]:
    """Return any known boilerplate domain capabilities that have no grounding in the brief."""
    if not brief or not capabilities:
        return []
    flagged: list[str] = []
    for raw_cap in capabilities:
        try:
            norm = normalize_capability(raw_cap)
        except ValueError:
            continue
        for slugs, domain_pattern in _OFF_DOMAIN_CAPABILITY_RULES:
            if norm in slugs and not domain_pattern.search(brief):
                if norm not in flagged:
                    flagged.append(norm)
    return flagged


def validate_agent_contract(
    contract: Stage2AgentContract,
    *,
    allowed_tool_ids: set[str],
    normalized_brief: str,
) -> list[str]:
    """Validate one Stage 2 Agent Contract before saving to checkpoint."""
    errors: list[str] = []
    for cap in contract.capabilities:
        if any(ord(ch) > 127 for ch in cap):
            errors.append(
                f"Agent '{contract.key}' has non-ASCII capability '{cap}'. "
                "Translate it into English ASCII lowercase kebab-case (e.g. 'analyze-data', 'verify-records'); "
                "never use Thai or non-ASCII characters in capabilities."
            )
            continue
        try:
            normalize_capability(cap)
        except ValueError:
            errors.append(
                f"Agent '{contract.key}' has invalid capability '{cap}'. "
                "Use English ASCII lowercase kebab-case (e.g. 'analyze-data', 'verify-records')."
            )
    for bad_cap in off_domain_capabilities(contract.capabilities, normalized_brief):
        errors.append(
            f"Agent '{contract.key}' has off-domain boilerplate capability '{bad_cap}' unrelated to the brief. "
            "Use lowercase ASCII capability IDs derived strictly from the brief's actual domain and role."
        )
    tool_ids = [t.tool_id for t in contract.tools]
    if len(set(tool_ids)) != len(tool_ids) or any(tid not in allowed_tool_ids for tid in tool_ids):
        errors.append(f"Agent '{contract.key}' references unknown or duplicate tool_id.")
    if contract.tool_need is not None:
        excerpt = " ".join(contract.tool_need.brief_excerpt.casefold().split())
        if len(excerpt) < 8 or excerpt not in normalized_brief:
            errors.append(
                f"Agent '{contract.key}' tool_need requires an exact brief_excerpt (>=8 chars) from the brief."
            )
    if contract.streaming_excerpt is not None:
        excerpt = " ".join(contract.streaming_excerpt.casefold().split())
        if len(excerpt) < 8 or excerpt not in normalized_brief:
            errors.append(f"Agent '{contract.key}' streaming_excerpt must appear verbatim in the brief.")
    return errors


_THAI_CAPABILITY_MAP: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"คำนวณ|คิดเลข|สูตร|ตัวเลข|ต้นทุน|เปอร์เซ็นต์", re.I), "perform-calculations"),
    (re.compile(r"สร้างไฟล์|ส่งออกไฟล์|บันทึกไฟล์|รายงาน|เอกสารสรุป", re.I), "generate-file-artifacts"),
    (re.compile(r"ตรวจสอบ|ทบทวน|พิสูจน์|ยืนยัน|ประเมินคุณภาพ", re.I), "verify-outputs"),
    (re.compile(r"วิเคราะห์|สำรวจ|วิจัย|ประเมิน", re.I), "analyze-domain-data"),
    (re.compile(r"วางแผน|ประสานงาน|มอบหมาย|กำกับดูแล|จัดการทีม", re.I), "coordinate-workflow"),
    (re.compile(r"สรุป|สังเคราะห์|จัดทำตาราง|จัดรูปแบบ", re.I), "synthesize-report"),
    (re.compile(r"ค้นหา|สืบค้น|อ้างอิง", re.I), "research-references"),
)
_ROLE_DEFAULT_CAPABILITY = {
    "root": "coordinate-team-strategy",
    "manager": "manage-review-workflow",
    "specialist": "execute-domain-analysis",
}
_STAGE2_ALLOWED_KEYS = frozenset(Stage2AgentContract.model_fields)


def _normalize_capability_list(
    raw_caps: Any,
    *,
    role: str,
    slot_key: str,
    slot_summary: str,
    normalized_brief: str,
) -> list[str]:
    items = [raw_caps] if isinstance(raw_caps, str) else (list(raw_caps) if isinstance(raw_caps, list) else [])
    clean: list[str] = []
    seen: set[str] = set()
    off_domain = set(off_domain_capabilities([str(c) for c in items if isinstance(c, str)], normalized_brief))

    def _add(slug: str) -> None:
        try:
            norm = normalize_capability(slug)
        except ValueError:
            return
        if norm and norm not in seen and norm not in off_domain:
            seen.add(norm)
            clean.append(norm)

    for raw in items:
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if not text:
            continue
        if any(ord(ch) > 127 for ch in text):
            for pat, mapped in _THAI_CAPABILITY_MAP:
                if pat.search(text):
                    _add(mapped)
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:48]
        if slug:
            _add(slug)

    if not clean:
        for pat, mapped in _THAI_CAPABILITY_MAP:
            if pat.search(slot_summary or ""):
                _add(mapped)
        fallback = _ROLE_DEFAULT_CAPABILITY.get(role, "execute-domain-task")
        _add(fallback)
        if not clean:
            key_slug = re.sub(r"[^a-z0-9]+", "-", (slot_key or "agent").casefold()).strip("-")[:32] or "agent"
            clean.append(f"handle-{key_slug}")
    return clean[:8]


def _key_stem(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def normalize_stage2_batch_output(
    raw_dict: dict[str, Any],
    expected_keys: list[str],
    slot_by_key: dict[str, Any],
    *,
    normalized_brief: str,
    allowed_tool_ids: set[str],
    catalog_tools: dict[str, Any] | None = None,
    backfill_missing_fields: bool = True,
) -> dict[str, Any]:
    """Deterministically normalize & repair local-model Stage 2 batch JSON before Pydantic validation.

    Reconciles minor key renames (e.g. 'specialist_1' -> 'spec'), strips disallowed extra fields,
    backfills missing/empty instructions, review, or non-ASCII capabilities from the validated
    Stage-1 blueprint slot without weakening role hierarchy or tool safety rules.
    """
    if not isinstance(raw_dict, dict):
        return raw_dict
    raw_agents: Any = raw_dict.get("agents")
    if raw_agents is None:
        for alt in ("agent_contracts", "definitions", "members"):
            if isinstance(raw_dict.get(alt), list):
                raw_agents = raw_dict[alt]
                break
        if raw_agents is None and any(k in raw_dict for k in ("key", "agent_id", "instructions")):
            raw_agents = [raw_dict]
    if not isinstance(raw_agents, list):
        return raw_dict

    agent_dicts = [dict(item) for item in raw_agents if isinstance(item, dict)]
    if not agent_dicts:
        return {"agents": []}

    # Step 1: Reconcile returned agent keys against expected_keys from Stage-1 Blueprint
    assigned: dict[str, dict[str, Any]] = {}
    unmatched_items: list[dict[str, Any]] = []
    expected_set = set(expected_keys)
    by_stem = {_key_stem(k): k for k in expected_keys}

    for item in agent_dicts:
        raw_key = str(item.get("key") or item.get("agent_id") or item.get("id") or "").strip()
        if raw_key in expected_set and raw_key not in assigned:
            assigned[raw_key] = item
        elif (mapped := by_stem.get(_key_stem(raw_key))) and mapped not in assigned:
            assigned[mapped] = item
        else:
            unmatched_items.append(item)

    unmatched_keys = [k for k in expected_keys if k not in assigned]
    if unmatched_items and unmatched_keys:
        # Match by role cue in key/role field (e.g. 'specialist_1' -> 'spec', 'manager_1' -> 'mgr')
        role_cues = {
            "root": ("root", "lead", "orchestrator"),
            "manager": ("manager", "mgr", "supervisor", "reviewer"),
            "specialist": ("specialist", "spec", "worker", "analyst", "calc", "writer"),
        }
        still_unmatched: list[dict[str, Any]] = []
        for item in unmatched_items:
            hint = f"{item.get('key', '')} {item.get('agent_id', '')} {item.get('role', '')}".casefold()
            matched_k = None
            for k in list(unmatched_keys):
                slot = slot_by_key.get(k)
                slot_role = str(getattr(slot, "role", "") or "").casefold()
                if slot_role and any(cue in hint for cue in role_cues.get(slot_role, (slot_role,))):
                    matched_k = k
                    break
            if matched_k is not None:
                assigned[matched_k] = item
                unmatched_keys.remove(matched_k)
            else:
                still_unmatched.append(item)
        # Final 1-to-1 positional match when counts align (e.g. single-agent batch ['spec'])
        if still_unmatched and len(still_unmatched) == len(unmatched_keys):
            for k, item in zip(unmatched_keys, still_unmatched):
                assigned[k] = item
            unmatched_keys = []
            still_unmatched = []

    # Step 2: Normalize each matched contract into strict Stage2AgentContract fields
    normalized_agents: list[dict[str, Any]] = []
    for k in expected_keys:
        if k not in assigned:
            continue
        raw = assigned[k]
        slot = slot_by_key.get(k)
        slot_role = str(getattr(slot, "role", "specialist") or "specialist")
        slot_name = str(getattr(slot, "name", k) or k)
        slot_summary = str(getattr(slot, "task_summary", "") or "")
        slot_resps = list(getattr(slot, "responsibilities", ()) or ())

        instr = raw.get("instructions") or raw.get("system_instructions") or raw.get("prompt") or ""
        if isinstance(instr, list):
            instr = "\n".join(str(x).strip() for x in instr if str(x).strip())
        instr = str(instr).strip()
        if len(instr) < 10 and backfill_missing_fields:
            resp_text = "; ".join(str(r) for r in slot_resps[:3])
            instr = f"Act as {slot_name} ({slot_role}). {slot_summary} {resp_text}".strip()[:2400] or f"Execute {slot_role} responsibilities for {k}."

        review_present = "review" in raw and isinstance(raw.get("review"), str) and len(raw.get("review", "").strip()) >= 3
        review = str(raw.get("review") or "").strip()
        if not review_present and backfill_missing_fields:
            review = f"Verify {slot_name} deliverables against explicit brief requirements and handoff contracts."
        review = review[:240]

        caps = _normalize_capability_list(
            raw.get("capabilities"),
            role=slot_role,
            slot_key=k,
            slot_summary=f"{slot_name} {slot_summary} {' '.join(str(r) for r in slot_resps)}",
            normalized_brief=normalized_brief,
        )

        in_contract = raw.get("input_contract")
        if not isinstance(in_contract, dict) or not in_contract:
            in_contract = {"task": "string"}
        out_contract = raw.get("output_contract")
        if not isinstance(out_contract, dict) or not out_contract:
            out_contract = {"result": "string"}

        model_req = str(raw.get("model_requirement") or "Qualified for assigned role").strip()[:240] or "Qualified for assigned role"
        model_ref = raw.get("model_ref") if isinstance(raw.get("model_ref"), str) and raw.get("model_ref").strip() else None

        # Sanitize tool_need & streaming_excerpt so malformed LLM objects don't trigger schema crash
        tool_need = raw.get("tool_need")
        if isinstance(tool_need, dict):
            ex = " ".join(str(tool_need.get("brief_excerpt") or "").casefold().split())
            if len(ex) < 8 or ex not in normalized_brief or tool_need.get("kind") not in {"http_api", "mcp", "artifact", "builtin"}:
                tool_need = None
        else:
            tool_need = None

        streaming_excerpt = raw.get("streaming_excerpt")
        if isinstance(streaming_excerpt, str):
            ex = " ".join(streaming_excerpt.casefold().split())
            if len(ex) < 8 or ex not in normalized_brief:
                streaming_excerpt = None
        else:
            streaming_excerpt = None

        # Build deterministic alias -> real tool_id lookup strictly within allowed_tool_ids
        alias_to_tool_id: dict[str, str] = {}
        if catalog_tools:
            candidates_by_alias: dict[str, set[str]] = {}
            for tid, tool_obj in catalog_tools.items():
                if tid not in allowed_tool_ids:
                    continue
                aliases = [
                    str(getattr(tool_obj, "name", "") or ""),
                    str(getattr(tool_obj, "catalog_package_id", "") or ""),
                    str(getattr(tool_obj, "type", "") or ""),
                    *(str(c) for c in (getattr(tool_obj, "capabilities", None) or ())),
                ]
                for alias in aliases:
                    norm_alias = re.sub(r"[^a-z0-9]+", "_", alias.casefold()).strip("_")
                    if norm_alias:
                        candidates_by_alias.setdefault(norm_alias, set()).add(tid)
            for alias_key, matched_ids in candidates_by_alias.items():
                if len(matched_ids) == 1:
                    alias_to_tool_id[alias_key] = next(iter(matched_ids))

        clean_tools: list[dict[str, Any]] = []
        seen_tids: set[str] = set()
        raw_tools = raw.get("tools")
        if isinstance(raw_tools, list):
            for t in raw_tools:
                if isinstance(t, dict):
                    raw_tid = str(t.get("tool_id") or t.get("id") or t.get("name") or "").strip()
                    tid = raw_tid if raw_tid in allowed_tool_ids else ""
                    if not tid and raw_tid and alias_to_tool_id:
                        norm_raw = re.sub(r"[^a-z0-9]+", "_", raw_tid.casefold()).strip("_")
                        tid = alias_to_tool_id.get(norm_raw, "")
                    if tid in allowed_tool_ids and tid not in seen_tids:
                        seen_tids.add(tid)
                        clean_tools.append({
                            "tool_id": tid,
                            "reason": str(t.get("reason") or "Assigned tool from catalog").strip()[:240] or "Assigned tool from catalog",
                        })

        cleaned_entry = {
            "key": k,
            "instructions": instr[:2400],
            "review": review,
            "capabilities": caps,
            "input_contract": in_contract,
            "output_contract": out_contract,
            "model_requirement": model_req,
            "model_ref": model_ref,
            "tool_need": tool_need,
            "streaming_excerpt": streaming_excerpt,
            "tools": clean_tools[:4],
        }
        normalized_agents.append({fk: fv for fk, fv in cleaned_entry.items() if fk in _STAGE2_ALLOWED_KEYS})

    return {"agents": normalized_agents}
