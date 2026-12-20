"""Phase 6.3 Tests A-H for Intelligent Context Manager, >24 Requirements Reliability, and Trace Events."""

from __future__ import annotations

import pytest

from agenttree.core.context_manager import (
    ContextUnit,
    IntelligentContextManager,
    calculate_context_budget,
    estimate_tokens,
    scope_context_for_role,
)
from agenttree.models import ExecutionEvent
from backend.learning import rksa
from backend.learning.contracts import Requirements


def test_a_normal_context_no_chunking_required():
    """Test A: Small brief fits within budget without chunking."""
    events: list[ExecutionEvent] = []
    mgr = IntelligentContextManager()
    brief = "Design a 4-agent team for enterprise network monitoring with VLAN segmentation."
    plan = mgr.calculate_budget(
        model_context_window=32768,
        reserved_output_tokens=3072,
        user_input=brief,
        correlation_id="corr-test-a",
        events=events,
    )
    assert plan.is_overflow is False
    assert plan.overflow_tokens == 0
    assert plan.safety_margin_tokens == 3277  # MAX(2048, ceil(10% of 32768))
    assert plan.effective_input_budget == 32768 - 3072 - 3277

    state = mgr.process_with_recovery(
        brief=brief,
        units=[ContextUnit("u1", brief, ("req-1",), ("src-1",), "network")],
        budget_plan=plan,
        events=events,
    )
    assert state.status == "completed"
    assert state.chunks == []
    assert [e.event_type for e in events] == ["context.budget.calculated"]


def test_b_context_overflow_32k_34522_input_auto_recovers():
    """Test B: Simulate Model Context 32,768, Input ~34,522 tokens, Output Reserve 3,072."""
    events: list[ExecutionEvent] = []
    # Exact 1:1 token counter for deterministic 34,522-token simulation
    mgr = IntelligentContextManager(tokenizer=lambda text: len(text.split()), tokenizer_name="word_exact")

    # Build 34,522-token input across 20 semantic units preserving requirement IDs & source refs
    units = [
        ContextUnit(
            unit_id=f"ev-{i}",
            content=f"Requirement R{i} must enforce RTO 15 minutes and VLAN {100 + i}. " + ("detail " * 1715),
            requirement_ids=(f"R{i}",),
            source_references=(f"https://csrc.nist.gov/doc-{i}",),
            group="network" if i % 2 == 0 else "security",
        )
        for i in range(20)
    ]
    combined = " ".join(u.content for u in units)
    plan = mgr.calculate_budget(
        model_context_window=32768,
        provider_context_limit=65536,
        runtime_context_limit=32768,
        reserved_output_tokens=3072,
        user_input=combined,
        correlation_id="corr-test-b",
        events=events,
    )
    assert plan.effective_context_limit == 32768
    assert plan.estimated_input_tokens >= 34000
    assert plan.is_overflow is True
    assert plan.overflow_tokens > 0

    state = mgr.process_with_recovery(
        brief="Enterprise hospital architecture",
        units=units,
        budget_plan=plan,
        events=events,
    )
    assert state.status == "completed"
    assert len(state.chunks) >= 2
    assert state.token_usage["final_tokens"] <= plan.effective_input_budget

    event_types = [e.event_type for e in events]
    assert "context.budget.calculated" in event_types
    assert "context.overflow.detected" in event_types
    assert "context.recovery.started" in event_types
    assert "context.chunk.created" in event_types
    assert "context.chunk.started" in event_types
    assert "context.chunk.completed" in event_types
    assert "context.summary.created" in event_types
    assert "context.aggregation.completed" in event_types
    assert "context.recovery.completed" in event_types
    assert all(e.metadata.get("correlation_id") == "corr-test-b" for e in events)


def test_c_large_context_60000_tokens_hierarchical_aggregation():
    """Test C: 60,000-token payload processed across all batches and hierarchically summarized."""
    events: list[ExecutionEvent] = []
    mgr = IntelligentContextManager(tokenizer=lambda text: len(text.split()), tokenizer_name="word_exact")

    units = [
        ContextUnit(
            unit_id=f"big-{i}",
            content=f"Section {i} must preserve SLA 99.99% and capacity {1000 * (i + 1)} users. " + ("token " * 1988),
            requirement_ids=(f"REQ-{i}",),
            source_references=(f"ref-{i}",),
            group=f"domain-{i % 3}",
        )
        for i in range(30)  # ~60,000 tokens
    ]
    plan = mgr.calculate_budget(
        model_context_window=32768,
        reserved_output_tokens=3072,
        user_input=" ".join(u.content for u in units),
        correlation_id="corr-test-c",
        events=events,
    )
    assert plan.estimated_input_tokens >= 59000
    assert plan.is_overflow is True

    state = mgr.process_with_recovery(brief="Large 60k brief", units=units, budget_plan=plan, events=events)
    assert state.status == "completed"
    assert len(state.chunks) >= 4
    assert len(state.level1_summaries) == len(state.chunks)
    assert len(state.level2_summaries) == 3
    assert state.token_usage["final_tokens"] <= plan.effective_input_budget


def test_d_requirements_over_24_normalized_and_batched_without_losing_critical():
    """Test D: Brief generating >24 raw requirements normalizes/batches cleanly without LEARNING_REQUIREMENTS_INVALID."""
    clauses = [
        f"Clause {i}: must support VLAN routing, wireless Wi-Fi density, failover redundancy, disaster recovery RTO 15m, IAM SSO, and monitoring telemetry for {100 + i} employees."
        for i in range(1, 10)
    ]
    brief = "\n".join(clauses)
    req = Requirements(objective=brief, language="en", category="network", max_agents=6, budget="balanced")

    diag: dict = {}
    events: list[ExecutionEvent] = []
    spec = rksa.freeze(req, freshness_days=30, diagnostics_out=diag, events=events, correlation_id="corr-test-d")

    assert diag["raw_count"] > 24
    assert diag["normalized_count"] <= 24
    assert diag["merged_count"] > 0
    assert len(spec.requirements) <= 24
    assert any(r.priority == "critical" for r in spec.requirements)
    assert any(e.event_type == "context.requirements.normalized" for e in events)

    # Also test >24 distinct unmergeable requirements -> multi-batch without losing any
    many = [
        rksa.Requirement(
            id=f"r-{i}", description=f"Unique req {i}", domain=f"dom-{i}", topic=f"top-{i}",
            priority="critical" if i < 5 else "required", weight=5.0 if i < 5 else 3.0,
            criteria=(rksa.Criterion(id=f"r-{i}:app", kind="applicability", description="ok", mandatory=True),),
        )
        for i in range(30)
    ]
    batches = rksa.batch_requirements(many, max_per_batch=24)
    assert len(batches) == 2
    assert len(batches[0]) == 24 and len(batches[1]) == 6
    assert sum(len(b) for b in batches) == 30


def test_e_invalid_structured_output_repair_and_diagnostic_failure():
    """Test E: Malformed JSON is repaired automatically; unrecoverable JSON returns structured diagnostic."""
    fenced_with_trailing_comma = """```json
    {"requirements": [
      {"description": "Must enforce VLAN isolation", "domain": "network", "priority": "critical", "weight": 5,},
      {"description": "Provide disaster recovery failover", "domain": "network", "priority": "required", "weight": -1}
    ]}
    ```"""
    items, meta = rksa.extract_and_repair_structured_requirements(fenced_with_trailing_comma)
    assert meta["valid"] is True
    assert len(items) == 2
    assert items[1].weight == 3.0  # Invalid negative weight repaired safely

    # Unrecoverable output emits context.requirements.validation_failed with diagnostic details
    events: list[ExecutionEvent] = []
    with pytest.raises(rksa.RequirementsValidationError) as exc:
        rksa.extract_and_repair_structured_requirements(
            "not json at all",
            max_repairs=1,
            correlation_id="corr-test-e",
            events=events,
        )
    assert exc.value.diagnostic["repair_attempts"] == 1
    assert exc.value.diagnostic["allowed_limit"] == 24
    assert any(e.event_type == "context.requirements.validation_failed" for e in events)


def test_f_partial_failure_resumes_from_failed_batch():
    """Test F: Simulate Batch #2 failing, then resume without re-running Batch #1."""
    events: list[ExecutionEvent] = []
    mgr = IntelligentContextManager(tokenizer=lambda text: len(text.split()), tokenizer_name="word_exact")
    units = [
        ContextUnit(f"p-{i}", f"Batch unit {i} " + ("word " * 1200), (f"R{i}",), (f"S{i}",), f"grp-{i}")
        for i in range(3)
    ]
    plan = mgr.calculate_budget(
        model_context_window=6000,
        reserved_output_tokens=1000,
        user_input=" ".join(u.content for u in units),
        correlation_id="corr-test-f",
        events=events,
    )
    assert plan.is_overflow is True

    processed_calls: list[int] = []
    fail_once = {"failed": False}

    def processor(chunk):
        processed_calls.append(chunk.batch_index)
        if chunk.batch_index == 1 and not fail_once["failed"]:
            fail_once["failed"] = True
            raise RuntimeError("Transient provider timeout on batch 2")
        return {"summary": f"Summary for batch {chunk.batch_index}"}

    state1 = mgr.process_with_recovery(
        brief="Partial failure test", units=units, budget_plan=plan,
        chunk_processor=processor, events=events,
    )
    assert state1.status == "partial_failure"
    assert len(state1.failed_chunks) == 1
    assert processed_calls == [0, 1]
    assert any(e.event_type == "context.chunk.failed" for e in events)

    # Resume from saved state: Batch 0 MUST NOT re-run!
    state2 = mgr.process_with_recovery(
        brief="Partial failure test", units=units, budget_plan=plan,
        chunk_processor=processor, state=state1, events=events,
    )
    assert state2.status == "completed"
    assert not state2.failed_chunks
    assert processed_calls[0] == 0 and processed_calls.count(0) == 1  # Batch 0 executed only once!
    assert 1 in processed_calls[2:] and 2 in processed_calls[2:]


def test_g_multi_agent_task_scoped_context_projection():
    """Test G: Root, Manager, and Specialist receive only role-required context fields."""
    full = {
        "user_goal": "Build Smart Hospital IT",
        "overall_requirements": ["R1", "R2"],
        "team_structure": ["root", "mgr", "spec"],
        "manager_summary": "Mgr done",
        "final_specialist_results": ["Spec output"],
        "important_constraints": ["Offline only"],
        "task_brief": "Design VLANs",
        "relevant_requirements": ["R1"],
        "specialist_capabilities": ["network"],
        "dependencies": ["dep-1"],
        "relevant_knowledge": ["NIST SP 800-34"],
        "assigned_task": "Configure VLAN 10",
        "relevant_memory": ["Case 1"],
        "dependency_results": ["Dep output"],
        "required_tool_schemas": [{"name": "calculator"}],
        "global_tool_registry": [{"name": "unused_tool_1"}, {"name": "unused_tool_2"}],
        "full_conversation_history": ["turn 1", "turn 2", "turn 3"],
    }
    root_ctx = scope_context_for_role("root", full)
    mgr_ctx = scope_context_for_role("manager", full)
    spec_ctx = scope_context_for_role("specialist", full)

    assert "global_tool_registry" not in root_ctx and "full_conversation_history" not in root_ctx
    assert "global_tool_registry" not in mgr_ctx and "full_conversation_history" not in mgr_ctx
    assert "global_tool_registry" not in spec_ctx and "full_conversation_history" not in spec_ctx

    assert set(root_ctx) >= {"user_goal", "overall_requirements", "team_structure", "manager_summary", "final_specialist_results", "important_constraints"}
    assert set(mgr_ctx) >= {"task_brief", "relevant_requirements", "specialist_capabilities", "dependencies", "relevant_knowledge"}
    assert set(spec_ctx) >= {"assigned_task", "relevant_requirements", "relevant_memory", "dependency_results", "required_tool_schemas"}
