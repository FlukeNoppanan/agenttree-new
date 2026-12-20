"""Framework-level Intelligent Context Manager shared across Architect, Learning, Root, Manager, and Specialist."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import logging
import math
import re
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4

from agenttree.models import ExecutionEvent

logger = logging.getLogger(__name__)


CONTEXT_EVENT_TYPES = (
    "context.budget.calculated",
    "context.overflow.detected",
    "context.chunk.created",
    "context.chunk.started",
    "context.chunk.completed",
    "context.chunk.failed",
    "context.summary.created",
    "context.aggregation.completed",
    "context.requirements.normalized",
    "context.requirements.validation_failed",
    "context.recovery.started",
    "context.recovery.completed",
)

_THAI_OR_CJK = re.compile(r"[\u0E00-\u0E7F\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。\n])\s+")


# ---------------------------------------------------------------------------
# 1. Conservative Multilingual Token Estimator (with optional real tokenizer)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TokenEstimate:
    tokens: int
    method: str
    source: str
    utf8_bytes: int


def estimate_tokens(
    value: Any,
    *,
    tokenizer: Callable[[str], int] | None = None,
    tokenizer_name: str | None = None,
) -> TokenEstimate:
    """Estimate tokens using a real tokenizer if provided, else conservative script-aware estimation."""
    if value is None or value == "" or value == {} or value == []:
        return TokenEstimate(0, "empty", tokenizer_name or "conservative_multilingual", 0)
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)
    raw_bytes = len(text.encode("utf-8"))
    if tokenizer is not None:
        try:
            count = int(tokenizer(text))
            if count >= 0:
                return TokenEstimate(count, "model_tokenizer", tokenizer_name or "custom_tokenizer", raw_bytes)
        except Exception as error:
            logger.debug(
                "Custom tokenizer %s failed (%s); falling back to script-aware estimation",
                tokenizer_name or "custom_tokenizer",
                type(error).__name__,
            )

    # Script-aware conservative heuristic (never raw UTF-8 1-byte = 1-token):
    # - Thai / CJK characters encode roughly ~1.4-1.8 chars/token -> use 1.35 chars/token (conservative)
    # - Latin / ASCII text encodes ~3.5-4 chars/token -> use 3.2 chars/token (conservative)
    # - Apply 1.15x safety factor for JSON/framing punctuation overhead.
    non_latin = len(_THAI_OR_CJK.findall(text))
    other = max(0, len(text) - non_latin)
    base = (non_latin / 1.35) + (other / 3.2)
    estimated = max(1, int(math.ceil(base * 1.15)))
    return TokenEstimate(estimated, "conservative_multilingual", "script_aware_1.15x_margin", raw_bytes)


# ---------------------------------------------------------------------------
# 2. Context Budget Calculator
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextBudgetPlan:
    correlation_id: str
    model_context_window: int | None
    provider_context_limit: int | None
    runtime_context_limit: int | None
    effective_context_limit: int
    reserved_output_tokens: int
    safety_margin_tokens: int
    effective_input_budget: int
    system_prompt_tokens: int
    user_input_tokens: int
    retrieved_memory_tokens: int
    tool_schema_tokens: int
    conversation_history_tokens: int
    estimated_input_tokens: int
    required_total_tokens: int
    overflow_tokens: int
    is_overflow: bool
    estimate_method: str
    estimate_source: str
    dominant_component: str

    def to_diagnostic(self) -> dict[str, Any]:
        return {
            "correlation_id": self.correlation_id,
            "model_context_window": self.model_context_window,
            "provider_context_limit": self.provider_context_limit,
            "runtime_context_limit": self.runtime_context_limit,
            "effective_context_limit": self.effective_context_limit,
            "reserved_output_tokens": self.reserved_output_tokens,
            "safety_margin_tokens": self.safety_margin_tokens,
            "effective_input_budget": self.effective_input_budget,
            "system_prompt_tokens": self.system_prompt_tokens,
            "user_input_tokens": self.user_input_tokens,
            "retrieved_memory_tokens": self.retrieved_memory_tokens,
            "tool_schema_tokens": self.tool_schema_tokens,
            "conversation_history_tokens": self.conversation_history_tokens,
            "estimated_input_tokens": self.estimated_input_tokens,
            "required_total_tokens": self.required_total_tokens,
            "overflow_tokens": self.overflow_tokens,
            "is_overflow": self.is_overflow,
            "estimate_method": self.estimate_method,
            "estimate_source": self.estimate_source,
            "dominant_component": self.dominant_component,
        }


def calculate_context_budget(
    *,
    model_context_window: int | None = None,
    provider_context_limit: int | None = None,
    runtime_context_limit: int | None = None,
    reserved_output_tokens: int = 3072,
    system_prompt: Any = "",
    user_input: Any = "",
    retrieved_memory: Any = "",
    tool_schemas: Any = None,
    conversation_history: Any = None,
    tokenizer: Callable[[str], int] | None = None,
    tokenizer_name: str | None = None,
    correlation_id: str | None = None,
    events: list[ExecutionEvent] | None = None,
    task_id: str = "context",
    actor_id: str | None = None,
) -> ContextBudgetPlan:
    """Compute effective input budget using the lowest applicable limit and adaptive safety margin."""
    corr = correlation_id or f"ctx-{uuid4().hex[:12]}"
    candidates = [v for v in (model_context_window, provider_context_limit, runtime_context_limit)
                  if isinstance(v, int) and not isinstance(v, bool) and v > 0]
    if not candidates:
        raise ValueError("At least one positive context limit (model, provider, or runtime) is required")
    effective_limit = min(candidates)
    reserved_out = max(0, int(reserved_output_tokens))

    # Adaptive Safety Margin: MAX(2048, 10% of Context Limit), bounded safely for tiny test windows.
    raw_margin = max(2048, int(math.ceil(effective_limit * 0.10)))
    safety_margin = min(raw_margin, max(256, int(effective_limit * 0.25))) if effective_limit < 8192 else raw_margin
    effective_input_budget = max(0, effective_limit - reserved_out - safety_margin)

    sys_est = estimate_tokens(system_prompt, tokenizer=tokenizer, tokenizer_name=tokenizer_name)
    usr_est = estimate_tokens(user_input, tokenizer=tokenizer, tokenizer_name=tokenizer_name)
    mem_est = estimate_tokens(retrieved_memory, tokenizer=tokenizer, tokenizer_name=tokenizer_name)
    tool_est = estimate_tokens(tool_schemas, tokenizer=tokenizer, tokenizer_name=tokenizer_name)
    hist_est = estimate_tokens(conversation_history, tokenizer=tokenizer, tokenizer_name=tokenizer_name)

    total_input = sys_est.tokens + usr_est.tokens + mem_est.tokens + tool_est.tokens + hist_est.tokens
    required_total = total_input + reserved_out
    overflow = max(0, total_input - effective_input_budget)
    is_overflow = overflow > 0 or required_total > effective_limit
    if not overflow and required_total > effective_limit:
        overflow = required_total - effective_limit

    components = {
        "system_prompt": sys_est.tokens,
        "user_input": usr_est.tokens,
        "retrieved_memory": mem_est.tokens,
        "tool_schemas": tool_est.tokens,
        "conversation_history": hist_est.tokens,
    }
    dominant = max(components, key=components.get)
    method = next((e.method for e in (usr_est, mem_est, sys_est, hist_est, tool_est) if e.method != "empty"),
                  "conservative_multilingual")
    source = next((e.source for e in (usr_est, mem_est, sys_est, hist_est, tool_est) if e.method != "empty"),
                  tokenizer_name or "script_aware_1.15x_margin")

    plan = ContextBudgetPlan(
        correlation_id=corr,
        model_context_window=model_context_window,
        provider_context_limit=provider_context_limit,
        runtime_context_limit=runtime_context_limit,
        effective_context_limit=effective_limit,
        reserved_output_tokens=reserved_out,
        safety_margin_tokens=safety_margin,
        effective_input_budget=effective_input_budget,
        system_prompt_tokens=sys_est.tokens,
        user_input_tokens=usr_est.tokens,
        retrieved_memory_tokens=mem_est.tokens,
        tool_schema_tokens=tool_est.tokens,
        conversation_history_tokens=hist_est.tokens,
        estimated_input_tokens=total_input,
        required_total_tokens=required_total,
        overflow_tokens=overflow,
        is_overflow=is_overflow,
        estimate_method=method,
        estimate_source=source,
        dominant_component=dominant,
    )
    if events is not None:
        events.append(ExecutionEvent(
            task_id=task_id, actor_id=actor_id, event_type="context.budget.calculated",
            message="Context budget calculated", metadata=plan.to_diagnostic(),
        ))
        if plan.is_overflow:
            events.append(ExecutionEvent(
                task_id=task_id, actor_id=actor_id, event_type="context.overflow.detected",
                message=f"Context overflow detected ({plan.overflow_tokens} tokens over budget)",
                metadata=plan.to_diagnostic(),
            ))
    return plan


# ---------------------------------------------------------------------------
# 3. Semantic Chunking, Hierarchical Summarization & Resumable State Store
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextUnit:
    """One atomic semantic unit (requirement, evidence item, paragraph, or record)."""
    unit_id: str
    content: str
    requirement_ids: tuple[str, ...] = ()
    source_references: tuple[str, ...] = ()
    group: str = "general"
    priority: int = 1


@dataclass(frozen=True)
class ContextChunk:
    chunk_id: str
    batch_index: int
    group: str
    units: tuple[ContextUnit, ...]
    requirement_ids: tuple[str, ...]
    source_references: tuple[str, ...]
    estimated_tokens: int

    def render_text(self) -> str:
        return "\n\n".join(u.content for u in self.units)


@dataclass
class ContextProcessingState:
    correlation_id: str
    original_brief: str
    normalized_requirements: list[dict[str, Any]] = field(default_factory=list)
    chunks: list[dict[str, Any]] = field(default_factory=list)
    chunk_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    level1_summaries: dict[str, str] = field(default_factory=dict)
    level2_summaries: dict[str, str] = field(default_factory=dict)
    final_summary: str = ""
    evidence_references: list[str] = field(default_factory=list)
    token_usage: dict[str, int] = field(default_factory=lambda: {"input_estimated": 0, "chunks_total": 0, "final_tokens": 0})
    status: str = "initialized"
    retry_counts: dict[str, int] = field(default_factory=dict)
    failed_chunks: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return deepcopy({
            "correlation_id": self.correlation_id,
            "original_brief": self.original_brief,
            "normalized_requirements": self.normalized_requirements,
            "chunks": self.chunks,
            "chunk_results": self.chunk_results,
            "level1_summaries": self.level1_summaries,
            "level2_summaries": self.level2_summaries,
            "final_summary": self.final_summary,
            "evidence_references": self.evidence_references,
            "token_usage": self.token_usage,
            "status": self.status,
            "retry_counts": self.retry_counts,
            "failed_chunks": self.failed_chunks,
        })


def split_semantic_units(
    text: str,
    *,
    max_unit_tokens: int,
    requirement_ids: tuple[str, ...] = (),
    source_references: tuple[str, ...] = (),
    group: str = "general",
    prefix: str = "u",
    tokenizer: Callable[[str], int] | None = None,
) -> list[ContextUnit]:
    """Split text along paragraph and sentence boundaries without cutting mid-sentence."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text.strip()) if p.strip()]
    units: list[ContextUnit] = []
    idx = 0
    for para in paragraphs:
        if estimate_tokens(para, tokenizer=tokenizer).tokens <= max_unit_tokens:
            idx += 1
            units.append(ContextUnit(f"{prefix}-{idx}", para, requirement_ids, source_references, group))
            continue
        # Split along sentence boundaries
        sentences = [s.strip() for s in _SENTENCE_SPLIT.split(para) if s.strip()]
        buf: list[str] = []
        buf_tokens = 0
        for sentence in sentences:
            s_tok = estimate_tokens(sentence, tokenizer=tokenizer).tokens
            if buf and buf_tokens + s_tok > max_unit_tokens:
                idx += 1
                units.append(ContextUnit(f"{prefix}-{idx}", " ".join(buf), requirement_ids, source_references, group))
                buf = [sentence]
                buf_tokens = s_tok
            else:
                buf.append(sentence)
                buf_tokens += s_tok
        if buf:
            idx += 1
            units.append(ContextUnit(f"{prefix}-{idx}", " ".join(buf), requirement_ids, source_references, group))
    return units


def chunk_units(
    units: Iterable[ContextUnit],
    *,
    max_chunk_tokens: int,
    correlation_id: str,
    tokenizer: Callable[[str], int] | None = None,
    events: list[ExecutionEvent] | None = None,
    task_id: str = "context",
    actor_id: str | None = None,
) -> list[ContextChunk]:
    """Pack semantic units into budget-bounded chunks preserving requirement IDs and source references."""
    budget = max(128, int(max_chunk_tokens))
    chunks: list[ContextChunk] = []
    current: list[ContextUnit] = []
    current_tokens = 0

    def flush() -> None:
        nonlocal current, current_tokens
        if not current:
            return
        idx = len(chunks)
        req_ids = tuple(dict.fromkeys(r for u in current for r in u.requirement_ids))
        src_refs = tuple(dict.fromkeys(s for u in current for s in u.source_references))
        group = current[0].group
        chunk = ContextChunk(
            chunk_id=f"{correlation_id}:chunk-{idx + 1}",
            batch_index=idx,
            group=group,
            units=tuple(current),
            requirement_ids=req_ids,
            source_references=src_refs,
            estimated_tokens=current_tokens,
        )
        chunks.append(chunk)
        if events is not None:
            events.append(ExecutionEvent(
                task_id=task_id, actor_id=actor_id, event_type="context.chunk.created",
                message=f"Created chunk {idx + 1} ({current_tokens} tokens)",
                metadata={
                    "correlation_id": correlation_id,
                    "chunk_id": chunk.chunk_id,
                    "batch_index": idx,
                    "group": group,
                    "estimated_tokens": current_tokens,
                    "requirement_ids": list(req_ids),
                    "source_references": list(src_refs),
                },
            ))
        current = []
        current_tokens = 0

    for unit in units:
        u_tok = estimate_tokens(unit.content, tokenizer=tokenizer).tokens
        if current and (current_tokens + u_tok > budget or current[0].group != unit.group):
            flush()
        current.append(unit)
        current_tokens += u_tok
    flush()
    return chunks


def _extractive_summarize(text: str, target_tokens: int, *, requirement_ids: tuple[str, ...] = (),
                          source_references: tuple[str, ...] = (), tokenizer=None) -> str:
    """Deterministic fact-preserving extractive summarizer keeping numbers, constraints, IDs, and refs."""
    if estimate_tokens(text, tokenizer=tokenizer).tokens <= target_tokens:
        return text
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]
    if not sentences:
        return text[: max(64, target_tokens * 2)]

    def score(sentence: str, position: int) -> tuple[int, int, int]:
        has_constraint = int(bool(re.search(r"\b(must|required|never|only|offline|critical|rto|rpo|limit|max|min)\b|ต้อง|ห้าม|สำคัญ", sentence, re.I)))
        has_number = int(bool(re.search(r"\d+", sentence)))
        return (has_constraint, has_number, -position)

    ranked = sorted(enumerate(sentences), key=lambda item: score(item[1], item[0]), reverse=True)
    header_parts = []
    if requirement_ids:
        header_parts.append(f"[Reqs: {', '.join(requirement_ids[:6])}]")
    if source_references:
        header_parts.append(f"[Refs: {', '.join(source_references[:4])}]")
    header = " ".join(header_parts)
    used = estimate_tokens(header, tokenizer=tokenizer).tokens if header else 0
    chosen: list[tuple[int, str]] = []
    for pos, sentence in ranked:
        tok = estimate_tokens(sentence, tokenizer=tokenizer).tokens
        if used + tok <= target_tokens:
            chosen.append((pos, sentence))
            used += tok
    if not chosen:
        first = sentences[0]
        chosen.append((0, first[: max(64, target_tokens * 2)]))
    chosen.sort(key=lambda item: item[0])
    body = " ".join(s for _, s in chosen)
    return f"{header} {body}".strip() if header else body


class IntelligentContextManager:
    """Shared context budget, chunking, hierarchical summarization, recovery, and state manager."""

    def __init__(
        self,
        *,
        tokenizer: Callable[[str], int] | None = None,
        tokenizer_name: str | None = None,
        summarizer: Callable[[str, int, str], str] | None = None,
    ) -> None:
        self._tokenizer = tokenizer
        self._tokenizer_name = tokenizer_name
        self._summarizer = summarizer

    def calculate_budget(self, **kwargs) -> ContextBudgetPlan:
        return calculate_context_budget(
            tokenizer=self._tokenizer, tokenizer_name=self._tokenizer_name, **kwargs,
        )

    def _summarize_level(self, text: str, target_tokens: int, level: str,
                         *, requirement_ids: tuple[str, ...] = (),
                         source_references: tuple[str, ...] = ()) -> str:
        if self._summarizer is not None:
            try:
                summary = self._summarizer(text, target_tokens, level)
                if isinstance(summary, str) and summary.strip():
                    return summary.strip()
            except Exception as error:
                logger.debug(
                    "Custom summarizer failed at level %s (%s); falling back to extractive summarization",
                    level,
                    type(error).__name__,
                )
        return _extractive_summarize(
            text, target_tokens,
            requirement_ids=requirement_ids, source_references=source_references,
            tokenizer=self._tokenizer,
        )

    def process_with_recovery(
        self,
        *,
        brief: str,
        units: list[ContextUnit],
        budget_plan: ContextBudgetPlan,
        chunk_processor: Callable[[ContextChunk], dict[str, Any]] | None = None,
        state: ContextProcessingState | None = None,
        events: list[ExecutionEvent] | None = None,
        task_id: str = "context",
        actor_id: str | None = None,
    ) -> ContextProcessingState:
        """Process context within budget, automatically chunking & hierarchically summarizing on overflow."""
        corr = budget_plan.correlation_id
        st = state or ContextProcessingState(correlation_id=corr, original_brief=brief)
        st.token_usage["input_estimated"] = budget_plan.estimated_input_tokens
        st.evidence_references = list(dict.fromkeys(
            [*st.evidence_references, *(ref for u in units for ref in u.source_references)]
        ))

        if not budget_plan.is_overflow and not st.chunks:
            st.final_summary = "\n\n".join(u.content for u in units) if units else brief
            st.token_usage["final_tokens"] = estimate_tokens(st.final_summary, tokenizer=self._tokenizer).tokens
            st.status = "completed"
            return st

        if events is not None:
            events.append(ExecutionEvent(
                task_id=task_id, actor_id=actor_id, event_type="context.recovery.started",
                message=f"Starting automatic context recovery (overflow={budget_plan.overflow_tokens} tokens)",
                metadata={
                    "correlation_id": corr,
                    "overflow_tokens": budget_plan.overflow_tokens,
                    "dominant_component": budget_plan.dominant_component,
                    "effective_input_budget": budget_plan.effective_input_budget,
                },
            ))

        # Target each chunk at <= 45% of effective input budget so prompt + summary + framing fit cleanly.
        chunk_target = max(256, int(budget_plan.effective_input_budget * 0.45))
        expanded_units: list[ContextUnit] = []
        for unit in units:
            if estimate_tokens(unit.content, tokenizer=self._tokenizer).tokens > chunk_target:
                expanded_units.extend(split_semantic_units(
                    unit.content, max_unit_tokens=chunk_target,
                    requirement_ids=unit.requirement_ids, source_references=unit.source_references,
                    group=unit.group, prefix=unit.unit_id, tokenizer=self._tokenizer,
                ))
            else:
                expanded_units.append(unit)

        chunks = chunk_units(
            expanded_units, max_chunk_tokens=chunk_target, correlation_id=corr,
            tokenizer=self._tokenizer, events=events, task_id=task_id, actor_id=actor_id,
        )
        st.chunks = [
            {
                "chunk_id": c.chunk_id, "batch_index": c.batch_index, "group": c.group,
                "estimated_tokens": c.estimated_tokens,
                "requirement_ids": list(c.requirement_ids),
                "source_references": list(c.source_references),
            }
            for c in chunks
        ]
        st.token_usage["chunks_total"] = len(chunks)
        st.status = "processing_chunks"

        # Level 1: Process each chunk (skip already-completed chunks on resume!)
        l1_target = max(128, int(budget_plan.effective_input_budget / max(2, len(chunks))))
        for chunk in chunks:
            if chunk.chunk_id in st.chunk_results and chunk.chunk_id not in st.failed_chunks:
                continue
            if events is not None:
                events.append(ExecutionEvent(
                    task_id=task_id, actor_id=actor_id, event_type="context.chunk.started",
                    message=f"Processing chunk {chunk.batch_index + 1}/{len(chunks)}",
                    metadata={"correlation_id": corr, "chunk_id": chunk.chunk_id,
                              "batch_index": chunk.batch_index, "estimated_tokens": chunk.estimated_tokens},
                ))
            try:
                if chunk_processor is not None:
                    result = chunk_processor(chunk)
                    summary_text = str(result.get("summary") or result.get("output") or chunk.render_text())
                else:
                    summary_text = self._summarize_level(
                        chunk.render_text(), l1_target, "level1_chunk",
                        requirement_ids=chunk.requirement_ids, source_references=chunk.source_references,
                    )
                    result = {"summary": summary_text, "requirement_ids": list(chunk.requirement_ids),
                              "source_references": list(chunk.source_references)}
                st.chunk_results[chunk.chunk_id] = result
                st.level1_summaries[chunk.chunk_id] = summary_text
                st.failed_chunks.pop(chunk.chunk_id, None)
                if events is not None:
                    events.append(ExecutionEvent(
                        task_id=task_id, actor_id=actor_id, event_type="context.chunk.completed",
                        message=f"Completed chunk {chunk.batch_index + 1}/{len(chunks)}",
                        metadata={"correlation_id": corr, "chunk_id": chunk.chunk_id,
                                  "batch_index": chunk.batch_index,
                                  "summary_tokens": estimate_tokens(summary_text, tokenizer=self._tokenizer).tokens},
                    ))
                    events.append(ExecutionEvent(
                        task_id=task_id, actor_id=actor_id, event_type="context.summary.created",
                        message=f"Created Level 1 summary for {chunk.chunk_id}",
                        metadata={"correlation_id": corr, "level": 1, "chunk_id": chunk.chunk_id,
                                  "tokens": estimate_tokens(summary_text, tokenizer=self._tokenizer).tokens},
                    ))
            except Exception as error:
                st.retry_counts[chunk.chunk_id] = st.retry_counts.get(chunk.chunk_id, 0) + 1
                st.failed_chunks[chunk.chunk_id] = str(error)[:240]
                st.status = "partial_failure"
                if events is not None:
                    events.append(ExecutionEvent(
                        task_id=task_id, actor_id=actor_id, event_type="context.chunk.failed",
                        message=f"Chunk {chunk.batch_index + 1} failed",
                        metadata={"correlation_id": corr, "chunk_id": chunk.chunk_id,
                                  "batch_index": chunk.batch_index, "retry_count": st.retry_counts[chunk.chunk_id],
                                  "error": str(error)[:240]},
                    ))
                return st

        # Level 2: Group Summary (merge related chunks by group)
        groups: dict[str, list[ContextChunk]] = {}
        for chunk in chunks:
            groups.setdefault(chunk.group, []).append(chunk)
        l2_target = max(256, int(budget_plan.effective_input_budget / max(1, len(groups))))
        for group_name, group_chunks in groups.items():
            combined = "\n".join(st.level1_summaries[c.chunk_id] for c in group_chunks)
            g_reqs = tuple(dict.fromkeys(r for c in group_chunks for r in c.requirement_ids))
            g_refs = tuple(dict.fromkeys(s for c in group_chunks for s in c.source_references))
            g_summary = self._summarize_level(
                combined, l2_target, "level2_group", requirement_ids=g_reqs, source_references=g_refs,
            )
            st.level2_summaries[group_name] = g_summary
            if events is not None:
                events.append(ExecutionEvent(
                    task_id=task_id, actor_id=actor_id, event_type="context.summary.created",
                    message=f"Created Level 2 group summary for {group_name}",
                    metadata={"correlation_id": corr, "level": 2, "group": group_name,
                              "tokens": estimate_tokens(g_summary, tokenizer=self._tokenizer).tokens},
                ))

        # Level 3: Final Context Summary (iteratively compress if still above effective_input_budget)
        final_text = "\n\n".join(f"[{grp}]\n{txt}" for grp, txt in st.level2_summaries.items())
        final_budget = max(256, int(budget_plan.effective_input_budget * 0.85))
        all_reqs = tuple(dict.fromkeys(r for c in chunks for r in c.requirement_ids))
        all_refs = tuple(dict.fromkeys(s for c in chunks for s in c.source_references))
        for _ in range(3):
            if estimate_tokens(final_text, tokenizer=self._tokenizer).tokens <= final_budget:
                break
            final_text = self._summarize_level(
                final_text, final_budget, "level3_final",
                requirement_ids=all_reqs, source_references=all_refs,
            )

        st.final_summary = final_text
        final_tokens = estimate_tokens(final_text, tokenizer=self._tokenizer).tokens
        st.token_usage["final_tokens"] = final_tokens
        st.status = "completed"
        if events is not None:
            events.append(ExecutionEvent(
                task_id=task_id, actor_id=actor_id, event_type="context.summary.created",
                message="Created Level 3 final context summary",
                metadata={"correlation_id": corr, "level": 3, "tokens": final_tokens},
            ))
            events.append(ExecutionEvent(
                task_id=task_id, actor_id=actor_id, event_type="context.aggregation.completed",
                message=f"Aggregated {len(chunks)} chunks into {final_tokens} tokens",
                metadata={"correlation_id": corr, "chunks_total": len(chunks),
                          "chunks_succeeded": len(st.chunk_results), "chunks_failed": len(st.failed_chunks),
                          "final_tokens": final_tokens},
            ))
            events.append(ExecutionEvent(
                task_id=task_id, actor_id=actor_id, event_type="context.recovery.completed",
                message="Automatic context recovery completed",
                metadata={"correlation_id": corr, "final_tokens": final_tokens,
                          "effective_input_budget": budget_plan.effective_input_budget},
            ))
        return st


# ---------------------------------------------------------------------------
# 4. Task-Scoped Multi-Agent Context Projection (PART 5)
# ---------------------------------------------------------------------------

def scope_context_for_role(role: str, full_context: Mapping[str, Any]) -> dict[str, Any]:
    """Project only the fields required by each hierarchical role to save tokens safely."""
    if role == "root":
        allowed = (
            "user_goal", "objective", "overall_requirements", "team_structure",
            "manager_summary", "final_specialist_results", "important_constraints",
            "constraints", "task", "manager_review_result",
        )
    elif role == "manager":
        allowed = (
            "task_brief", "objective", "relevant_requirements", "specialist_capabilities",
            "available_capabilities", "dependencies", "relevant_knowledge",
            "subtask", "task", "specialist_executions",
        )
    elif role == "specialist":
        allowed = (
            "assigned_task", "subtask", "relevant_requirements", "relevant_memory",
            "dependency_results", "required_tool_schemas", "task", "prior_work",
        )
    else:
        return dict(full_context)
    return {key: deepcopy(full_context[key]) for key in allowed if key in full_context}
