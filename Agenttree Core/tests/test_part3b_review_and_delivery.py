"""Part 3B offline regression tests for RC-1 through RC-6 (Review, Delivery, Dependencies)."""
from __future__ import annotations

import json
import re
from typing import Any

import pytest

from agenttree import AgentTree, AgentTreeConfig, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.core import (
    ProviderFinalReviewer,
    ProviderManagerReviewer,
    ProviderRootSynthesizer,
    ProviderTaskDecomposer,
    ProviderTaskTriage,
    WorkflowStateManager,
)
from agenttree.core.execution_runtime import ExecutionFailed, ExecutionRuntime
from agenttree.core.manager_output import ProviderManagerSynthesizer
from agenttree.core.structured_output import REVIEW_PROMPT
from agenttree.models import ExecutionMode, ExecutionTrace, ReviewDecision, ReviewResult, Subtask
from agenttree.orchestration.models import (
    ExecutionStatus,
    FinalResult,
    FinalStatus,
    ManagerReviewResult,
    ManagerReviewStatus,
    SpecialistExecution,
    SubtaskReviewOutcome,
    TaskManagerReviewResult,
)
from agenttree.providers import BaseProvider, ProviderConfig, ProviderResponse
from agenttree.providers.token_budget import TokenBudgetError


INVOICE_OBJECTIVE = (
    "ตรวจสอบใบแจ้งหนี้: รายการที่ 1 จำนวน 2 ชิ้น ราคาชิ้นละ 100 บาท, "
    "รายการที่ 2 จำนวน 1 ชิ้น ราคาชิ้นละ 50 บาท, ไม่มีภาษีมูลค่าเพิ่ม, "
    "ยอดรวมที่พิมพ์บนใบแจ้งหนี้คือ 260 บาท กรุณาคำนวณยอดรวมที่แท้จริง "
    "เปรียบเทียบกับยอดที่พิมพ์ ระบุผลต่างและทิศทางว่ายอดที่พิมพ์สูงเกินหรือต่ำกว่ายอดจริงเท่าใด"
)


def _invoice_oracle_ok(text: str | None) -> bool:
    if not text:
        return False
    has_250 = bool(re.search(r"(?<!\d)250(?!\d)", text))
    has_260 = bool(re.search(r"(?<!\d)260(?!\d)", text))
    has_10 = bool(re.search(r"(?<!\d)10(?!\d)", text))
    has_over = bool(re.search(r"(?:สูงเกิน|สูงกว่า|over)", text, re.I))
    has_wrong_under = bool(re.search(r"ต่ำกว่ายอดจริง", text))
    has_tax = bool(re.search(r"(?:267\.5|17\.5)", text))
    return has_250 and has_260 and has_10 and has_over and not has_wrong_under and not has_tax


class _CapturingProvider(BaseProvider):
    def __init__(self, payload: Any) -> None:
        super().__init__(ProviderConfig("capture-prompt", model="capture"))
        self.payload = payload
        self.requests: list[Any] = []

    def generate(self, request):
        self.requests.append(request)
        content = self.payload if isinstance(self.payload, str) else json.dumps(self.payload, ensure_ascii=False)
        return ProviderResponse(content=content, provider=self.name, model="capture")


# ---------------------------------------------------------------------------
# RC-1, RC-2, RC-4: Prompt Contract Tests
# ---------------------------------------------------------------------------

def test_rc1_review_prompt_has_explicit_pass_threshold_and_forbids_style_nitpicks():
    assert 'Return "pass" as soon as factual accuracy, arithmetic, comparison direction' in REVIEW_PROMPT
    assert 'do NOT return "revise" for stylistic phrasing' in REVIEW_PROMPT


def test_rc1_rc4_manager_and_final_reviewer_prompts_enforce_rubric_and_scope():
    mgr_provider = _CapturingProvider({"decision": "pass", "feedback": "Verified.", "metadata": {}})
    reviewer = ProviderManagerReviewer(mgr_provider)
    task = Task(id="t1", objective=INVOICE_OBJECTIVE)
    manager = ManagerAgent(id="mgr1", name="Mgr", description="Invoice mgr", capabilities=["calc"])
    subtask = Subtask(id="st1", parent_task_id="t1", manager_id="mgr1", objective="Calculate total", required_capabilities=["calc"])
    reviewer.review(task, subtask, manager, ())
    mgr_prompt = mgr_provider.requests[0].prompt
    assert "Evaluate ONLY against this subtask's own objective and scope" in mgr_prompt
    assert "arithmetic and numeric calculations" in mgr_prompt
    assert "comparison sign/direction" in mgr_prompt
    assert "do not request revisions for stylistic wording" in mgr_prompt

    final_provider = _CapturingProvider({"decision": "pass", "feedback": "Verified.", "metadata": {}})
    final_reviewer = ProviderFinalReviewer(final_provider)
    root = RootAgent(id="root1", name="Root", description="Oversee audit")
    mrr = TaskManagerReviewResult(
        task_id="t1",
        manager_results=(),
        status=ManagerReviewStatus.PASSED,
        trace=ExecutionTrace(task_id="t1"),
        metadata={"review_stage": "final_delivery", "final_candidate": "ยอดจริง 250 บาท"},
    )
    final_reviewer.review(task, root, mrr)
    final_prompt = final_provider.requests[0].prompt
    assert "cross-check metadata.final_candidate against the Manager and Specialist evidence" in final_prompt
    assert "NOT omitted by over-compression" in final_prompt
    assert "comparison sign/direction" in final_prompt
    assert "metadata.revision_scope='root_synthesis'" in final_prompt


def test_rc2_root_synthesizer_prompt_requires_natural_prose_and_preserves_figures():
    provider = _CapturingProvider("ยอดรวมจริง 250 บาท ยอดพิมพ์ 260 บาท สูงเกิน 10 บาท")
    synth = ProviderRootSynthesizer(provider)
    task = Task(id="t1", objective=INVOICE_OBJECTIVE)
    root = RootAgent(id="root1", name="Root", description="Audit root")
    snapshot = FinalResult(
        task_id="t1",
        root_agent_id="root1",
        success=False,
        content={"managers": []},
        status=FinalStatus.FAILED,
        manager_results=(),
        final_review=ReviewResult(ReviewDecision.FAIL, "root1"),
        final_reviews=(),
        revision_count=0,
        revisions=(),
        trace=ExecutionTrace(task_id="t1"),
    )
    synth.synthesize(task, root, snapshot)
    sys_prompt = provider.requests[0].system_prompt
    assert "Respond in clear, natural prose matching the user's language" in sys_prompt
    assert "Do NOT output raw JSON" in sys_prompt
    assert "never over-compress or omit required values" in sys_prompt


def test_rc7_manager_synthesizer_prompt_forbids_spurious_missing_requirements():
    provider = _CapturingProvider({"kind": "deliverable", "content": "ยอดรวมจริง 550 บาท ยอดพิมพ์ 535 บาท ต่ำกว่า 15 บาท", "missing_requirements": []})
    synth = ProviderManagerSynthesizer(provider)
    task = Task(id="t-rc7", objective=INVOICE_OBJECTIVE)
    manager = ManagerAgent(id="mgr1", name="Mgr", description="Audit manager", capabilities=["audit"])
    work = [{"subtask_id": "st1", "status": "passed", "review_feedback": "ok", "accepted_outputs": ["550"]}]
    synth.synthesize(task, manager, work)
    req = provider.requests[0]
    assert "Return missing_requirements: []" in req.system_prompt
    assert "NEVER add stylistic phrasing, template formatting, or meta-decomposition preferences to missing_requirements" in req.system_prompt
    assert "Return missing_requirements: []" in req.prompt
    assert "never stylistic, template, or meta-formatting complaints" in req.prompt


# ---------------------------------------------------------------------------
# RC-3 & Fault 1-4 + RC-5 TokenBudget / Budget Exhaustion Tests
# ---------------------------------------------------------------------------

class _FaultProvider(BaseProvider):
    def __init__(self, scenario: str) -> None:
        super().__init__(ProviderConfig(f"part3b-{scenario}", model="mock"))
        self.scenario = scenario
        self.counts: dict[str, int] = {}
        self.captured_subtasks: list[dict[str, Any]] = []

    def _bump(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def generate(self, request):
        strategy = request.metadata.get("strategy", "specialist")
        context = request.context or {}

        if strategy == "root_planning":
            return ProviderResponse(json.dumps({"delegate": True, "decision_reason": "independent_verification"}), self.name, "mock")

        if strategy == "triage":
            if self.scenario == "rc6_multi_mgr_omitted_targets":
                return ProviderResponse(json.dumps({
                    "objective": INVOICE_OBJECTIVE,
                    "required_capabilities": ["dept-a", "dept-b"],
                    "required_manager_ids": ["mgr_a", "mgr_b"],
                }), self.name, "mock")
            return ProviderResponse(json.dumps({
                "objective": INVOICE_OBJECTIVE,
                "required_capabilities": ["invoice-audit"],
                "required_manager_ids": ["mgr_invoice"],
            }), self.name, "mock")

        if strategy == "decomposition":
            mgr_id = (context.get("manager") or {}).get("id")
            if self.scenario == "rc6_multi_mgr_omitted_targets":
                cap = "work-a" if mgr_id == "mgr_a" else "work-b"
                return ProviderResponse(json.dumps({
                    "subtasks": [{"objective": f"Execute {cap}", "required_capabilities": [cap], "depends_on": []}]
                }), self.name, "mock")
            return ProviderResponse(json.dumps({
                "subtasks": [
                    {"objective": "คำนวณยอดรวมจริง (2x100 + 1x50, ไม่มีภาษี)", "required_capabilities": ["calculate-total"], "depends_on": []},
                    {"objective": "เปรียบเทียบกับยอดพิมพ์ 260 บาท ระบุผลต่างและทิศทาง", "required_capabilities": ["compare-verdict"], "depends_on": [0]},
                ]
            }, ensure_ascii=False), self.name, "mock")

        if strategy in ("specialist", "specialist_execution"):
            subtask_ctx = context.get("subtask") or {}
            req_caps = subtask_ctx.get("required_capabilities") or []
            self.captured_subtasks.append({"req_caps": req_caps, "metadata": subtask_ctx.get("metadata") or {}})

            if self.scenario == "rc6_multi_mgr_omitted_targets":
                cap = req_caps[0] if req_caps else "work"
                self._bump(f"spec_{cap}")
                return ProviderResponse(f"Completed {cap}: ยอดจริง 250 บาท ยอดพิมพ์ 260 บาท สูงเกิน 10 บาท", self.name, "mock")

            if "calculate-total" in req_caps:
                n = self._bump("spec_calc")
                if self.scenario == "fault1_wrong_number":
                    text = "ยอดรวมจริง 240 บาท" if n == 1 else "ยอดรวมจริง 250 บาท (ไม่มีภาษี)"
                elif self.scenario == "fault4_exhausted":
                    text = f"ยอดรวมจริง {239 + n} บาท"
                elif self.scenario == "rc6_downstream_recompute":
                    text = "ยอดรวมจริง 240 บาท" if n == 1 else "ยอดรวมจริง 250 บาท (ไม่มีภาษี)"
                else:
                    text = "ยอดรวมจริง 250 บาท (ไม่มีภาษี)"
                return ProviderResponse(text, self.name, "mock")

            n = self._bump("spec_verify")
            deps = (subtask_ctx.get("metadata") or {}).get("dependency_outputs") or []
            dep_str = json.dumps(deps, ensure_ascii=False)
            if self.scenario == "fault2a_inverted_caught" and n == 1:
                return ProviderResponse("ยอดจริง 250 บาท ยอดพิมพ์ 260 บาท ต่ำกว่ายอดจริง 10 บาท", self.name, "mock")
            if "250" in dep_str:
                return ProviderResponse("ยอดจริง 250 บาท ยอดพิมพ์ 260 บาท สูงเกินยอดจริง 10 บาท (ไม่มีภาษี)", self.name, "mock")
            return ProviderResponse("ยอดจริง 240 บาท ยอดพิมพ์ 260 บาท สูงเกินยอดจริง 20 บาท", self.name, "mock")

        if strategy == "manager_review":
            subtask_ctx = context.get("subtask") or {}
            req_caps = subtask_ctx.get("required_capabilities") or []
            execs = context.get("specialist_executions") or []
            out = str((execs[-1].get("agent_result") or {}).get("output") or "") if execs else ""

            if self.scenario == "fault4_exhausted" and "calculate-total" in req_caps:
                self._bump("mgr_rev_calc")
                return ProviderResponse(json.dumps({"decision": "revise", "feedback": f"Wrong total: {out}", "metadata": {}}), self.name, "mock")
            if self.scenario == "fault1_wrong_number" and "calculate-total" in req_caps and "250" not in out:
                return ProviderResponse(json.dumps({"decision": "revise", "feedback": "Expected 250", "metadata": {}}), self.name, "mock")
            if self.scenario == "fault2a_inverted_caught" and "ต่ำกว่า" in out:
                return ProviderResponse(json.dumps({"decision": "revise", "feedback": "Direction inverted; 260 > 250 is สูงเกิน", "metadata": {}}), self.name, "mock")
            return ProviderResponse(json.dumps({"decision": "pass", "feedback": "Verified.", "metadata": {}}), self.name, "mock")

        if strategy == "manager_synthesis":
            mgr_id = (context.get("manager") or {}).get("id", "mgr")
            n = self._bump(f"mgr_syn_{mgr_id}")
            if self.scenario == "rc5_token_budget_in_manager_synthesis":
                raise TokenBudgetError({"stop_reason": "token_budget", "limiting_factor": "context_window", "effective_context_limit": 4096})
            if self.scenario == "fault3_manager_synthesis_corrupt" and n == 1:
                body = "ยอดรวมจริง 245 บาท ยอดพิมพ์ 260 บาท สูงเกิน 15 บาท"
            elif self.scenario == "rc6_multi_mgr_omitted_targets" and n == 1:
                body = f"Draft from {mgr_id} (incomplete)"
            else:
                body = "สรุปการตรวจใบแจ้งหนี้: ยอดรวมจริง 250 บาท ยอดพิมพ์ 260 บาท ยอดที่พิมพ์สูงเกินยอดจริง 10 บาท (ไม่มีภาษี)"
            return ProviderResponse(json.dumps({"kind": "deliverable", "content": body, "missing_requirements": []}, ensure_ascii=False), self.name, "mock")

        if strategy == "root_synthesis":
            self._bump("root_syn")
            if self.scenario == "rc5_token_budget_in_root_synthesis":
                raise TokenBudgetError({"stop_reason": "token_budget", "limiting_factor": "context_window", "effective_context_limit": 8192})
            managers = context.get("managers") or []
            parts = [((m.get("manager_output") or {}).get("content") or "") for m in managers]
            joined = "\n".join(p for p in parts if p).strip()
            return ProviderResponse(joined or "ไม่มีผลตรวจรับจากผู้จัดการ", self.name, "mock")

        if strategy == "final_review":
            n = self._bump("final_rev")
            if self.scenario == "rc5_token_budget_in_final_review":
                raise TokenBudgetError({"stop_reason": "token_budget", "limiting_factor": "quota", "effective_context_limit": 8192})
            meta = (context.get("manager_review_result") or {}).get("metadata") or {}
            if meta.get("missing_required_manager_ids"):
                return ProviderResponse(json.dumps({"decision": "fail", "feedback": "Missing required manager work", "metadata": {"deliverable_usable": False}}), self.name, "mock")
            if self.scenario == "fault3_manager_synthesis_corrupt" and n == 1:
                return ProviderResponse(json.dumps({
                    "decision": "revise",
                    "feedback": "Manager synthesis corrupted 250/10 to 245/15.",
                    "metadata": {"revision_scope": "manager_synthesis", "target_manager_ids": ["mgr_invoice"]},
                }), self.name, "mock")
            if self.scenario == "rc6_multi_mgr_omitted_targets" and n == 1:
                # Explicitly omit target_manager_ids in a 2-manager team!
                return ProviderResponse(json.dumps({
                    "decision": "revise",
                    "feedback": "Manager summaries are incomplete; re-synthesize manager deliverables.",
                    "metadata": {"revision_scope": "manager_synthesis"},
                }), self.name, "mock")
            if self.scenario == "rc6_downstream_recompute" and n == 1:
                # Target ONLY upstream subtask_calc via specialist scope
                subtasks = [
                    st["subtask_id"]
                    for m in (context.get("manager_review_result") or {}).get("manager_results", [])
                    for st in m.get("subtask_outcomes", [])
                ]
                return ProviderResponse(json.dumps({
                    "decision": "revise",
                    "feedback": "Upstream calculation 240 is wrong; recompute 2*100+1*50=250.",
                    "metadata": {"revision_scope": "specialist", "target_subtask_ids": [subtasks[0]]},
                }), self.name, "mock")
            return ProviderResponse(json.dumps({"decision": "pass", "feedback": "Verified.", "metadata": {}}), self.name, "mock")

        raise RuntimeError(f"Unexpected strategy: {strategy}")


def _build_invoice_tree(scenario: str) -> tuple[AgentTree, _FaultProvider]:
    provider = _FaultProvider(scenario)
    root = RootAgent(id="root_invoice", name="Invoice Root", description="Oversee invoice audit")
    tree = AgentTree(
        root_agent=root,
        triage=ProviderTaskTriage(provider),
        decomposer=ProviderTaskDecomposer(provider),
        manager_reviewer=ProviderManagerReviewer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        config=AgentTreeConfig(max_manager_revisions=2, max_final_revisions=1),
    )
    tree.register_provider(provider)
    tree.bind_provider(root, provider)

    if scenario == "rc6_multi_mgr_omitted_targets":
        for suffix, cap_mgr, cap_spec in (("a", "dept-a", "work-a"), ("b", "dept-b", "work-b")):
            mgr = ManagerAgent(id=f"mgr_{suffix}", name=f"Mgr {suffix}", description=f"Manager {suffix}", capabilities=[cap_mgr])
            spec = SpecialistAgent(id=f"spec_{suffix}", name=f"Spec {suffix}", description=f"Spec {suffix}", capabilities=[cap_spec])
            mgr.register_specialist(spec)
            tree.register_manager(mgr)
            tree.bind_provider(mgr, provider)
            tree.bind_provider(spec, provider)
    else:
        mgr = ManagerAgent(id="mgr_invoice", name="Invoice Manager", description="Coordinate audit", capabilities=["invoice-audit"])
        spec_calc = SpecialistAgent(id="spec_calc", name="Calc Spec", description="Calculate total", capabilities=["calculate-total"])
        spec_verify = SpecialistAgent(id="spec_verify", name="Verify Spec", description="Compare total", capabilities=["compare-verdict"])
        mgr.register_specialist(spec_calc)
        mgr.register_specialist(spec_verify)
        tree.register_manager(mgr)
        tree.bind_provider(mgr, provider)
        tree.bind_provider(spec_calc, provider)
        tree.bind_provider(spec_verify, provider)

    return tree, provider


def test_fault1_wrong_number_revises_only_upstream_and_passes_oracle():
    tree, provider = _build_invoice_tree("fault1_wrong_number")
    result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
    assert result.success and result.status is FinalStatus.COMPLETED
    assert _invoice_oracle_ok(result.final_output)
    assert provider.counts["spec_calc"] == 2
    assert provider.counts["spec_verify"] == 1


def test_fault2a_inverted_direction_caught_and_corrected():
    tree, provider = _build_invoice_tree("fault2a_inverted_caught")
    result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
    assert result.success and result.status is FinalStatus.COMPLETED
    assert _invoice_oracle_ok(result.final_output)
    assert provider.counts["spec_calc"] == 1
    assert provider.counts["spec_verify"] == 2


def test_fault3_manager_synthesis_corrupt_repairs_without_rerunning_specialists():
    tree, provider = _build_invoice_tree("fault3_manager_synthesis_corrupt")
    result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
    assert result.success and result.status is FinalStatus.COMPLETED
    assert _invoice_oracle_ok(result.final_output)
    assert provider.counts["spec_calc"] == 1
    assert provider.counts["spec_verify"] == 1
    assert provider.counts["mgr_syn_mgr_invoice"] == 2
    assert provider.counts["final_rev"] == 2


def test_rc3_fault4_revision_exhausted_stays_fail_closed_with_explicit_metadata():
    tree, provider = _build_invoice_tree("fault4_exhausted")
    result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
    assert not result.success
    assert result.status is FinalStatus.FAILED
    assert result.final_output is None
    assert provider.counts["spec_calc"] == 3  # initial + max_manager_revisions(2)
    assert provider.counts.get("spec_verify", 0) == 0
    # RC-3 & RC-5: stop_reason is revision_limit_reached (not masked as required_manager_work_missing)
    assert result.metadata["candidate_selection"]["stop_reason"] == "revision_limit_reached"
    assert result.metadata.get("subtask_revision_exhausted") is True
    assert len(result.metadata.get("exhausted_subtask_ids") or ()) == 1
    assert len(result.metadata.get("failed_subtask_ids") or ()) >= 1
    mgr_meta = result.manager_results[0].metadata
    assert mgr_meta.get("synthesis_error") == "no_reviewed_work"
    assert mgr_meta.get("subtask_revision_exhausted") is True
    assert mgr_meta.get("unaccepted_by_manager") is True


def test_rc5_token_budget_error_in_delivery_preserves_stop_reason_and_diagnostic():
    for scenario in (
        "rc5_token_budget_in_root_synthesis",
        "rc5_token_budget_in_final_review",
        "rc5_token_budget_in_manager_synthesis",
    ):
        tree, _ = _build_invoice_tree(scenario)
        result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
        assert not result.success
        assert result.status is FinalStatus.FAILED
        assert result.metadata["candidate_selection"]["stop_reason"] == "token_budget"
        assert result.error is not None and result.error["type"] == "TokenBudgetError"
        assert result.metadata["token_budget_diagnostic"]["stop_reason"] == "token_budget"
        failed_events = result.trace.events_by_type("execution.failed")
        assert failed_events and failed_events[-1].metadata.get("stop_reason") == "token_budget"


def test_rc5_token_budget_error_propagates_to_execution_runtime_durable_failed_event():
    tree, _ = _build_invoice_tree("rc5_token_budget_in_root_synthesis")
    runtime = ExecutionRuntime(max_workers=1)
    try:
        handle = runtime.submit(tree, Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
        with pytest.raises(ExecutionFailed, match="TokenBudgetError"):
            handle.result(timeout=10)
        durable_failed = [e.event for e in handle.events(limit=500) if e.event.event_type == "execution.failed"]
        assert durable_failed and durable_failed[-1].metadata.get("stop_reason") == "token_budget"
    finally:
        runtime.shutdown()


def test_rc5_execution_budget_exhausted_not_masked_by_missing_required():
    from agenttree.orchestration.delivery import finalize_delivery
    from agenttree.orchestration.backends.context import OrchestrationContext
    from agenttree.registry import CapabilityRegistry

    provider = _FaultProvider("fault1_wrong_number")
    root = RootAgent(id="root_invoice", name="Root", description="Root")
    mgr = ManagerAgent(id="mgr_invoice", name="Mgr", description="Mgr", capabilities=["invoice-audit"])
    reg = CapabilityRegistry()
    reg.register(mgr)
    task = Task(id="t-budget", objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP)

    from agenttree.orchestration.engine import OrchestrationEngine
    engine = OrchestrationEngine(triage=ProviderTaskTriage(provider), registry=reg)
    state = WorkflowStateManager().create_initial(task)

    # Simulate a deferred subtask with execution_budget_exhausted=True
    deferred_exec = SpecialistExecution("st1", None, ExecutionStatus.SKIPPED, metadata={"reason": "execution_budget_exhausted"})
    deferred_outcome = SubtaskReviewOutcome(
        "st1", "mgr_invoice", ReviewDecision.FAIL, "Deadline reserve reached",
        0, (deferred_exec,), (), (), ManagerReviewStatus.SKIPPED,
        metadata={"execution_budget_exhausted": True},
    )
    mgr_res = ManagerReviewResult("mgr_invoice", (deferred_outcome,), ManagerReviewStatus.SKIPPED)
    mrr = TaskManagerReviewResult(
        "t-budget", (mgr_res,), ManagerReviewStatus.SKIPPED, ExecutionTrace(task_id="t-budget"),
        metadata={"required_manager_ids": ("mgr_invoice",)},
    )
    ctx = OrchestrationContext(
        task=task, state=state, engine=engine, root_agent=root,
        config=AgentTreeConfig(max_final_revisions=0), agents=reg,
        decomposer=ProviderTaskDecomposer(provider),
        executor=None,  # type: ignore[arg-type]
        manager_reviewer=ProviderManagerReviewer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
    )
    result = finalize_delivery(ctx, mrr)
    assert not result.success
    assert result.metadata["candidate_selection"]["stop_reason"] == "execution_budget_exhausted"
    assert result.metadata.get("execution_budget_exhausted") is True


def test_rc6_multi_manager_synthesis_revision_without_target_ids_does_not_abort():
    tree, provider = _build_invoice_tree("rc6_multi_mgr_omitted_targets")
    result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
    assert result.success and result.status is FinalStatus.COMPLETED
    assert result.metadata["candidate_selection"]["stop_reason"] == "quality_target"
    # Both managers re-synthesized without re-running specialists!
    assert provider.counts["mgr_syn_mgr_a"] == 2
    assert provider.counts["mgr_syn_mgr_b"] == 2
    assert provider.counts["spec_work-a"] == 1
    assert provider.counts["spec_work-b"] == 1


def test_rc6_invalidated_downstream_subtask_gets_clean_recompute_feedback():
    tree, provider = _build_invoice_tree("rc6_downstream_recompute")
    result = tree.run(Task(objective=INVOICE_OBJECTIVE, execution_mode=ExecutionMode.DEEP, metadata={"require_team_execution": True}))
    assert result.success and result.status is FinalStatus.COMPLETED
    assert _invoice_oracle_ok(result.final_output)
    assert provider.counts["spec_calc"] == 2
    assert provider.counts["spec_verify"] == 2
    # Check the second call to spec_verify received clean recompute feedback, NOT upstream feedback or stale previous_work
    verify_calls = [item for item in provider.captured_subtasks if "compare-verdict" in item["req_caps"]]
    assert len(verify_calls) == 2
    recompute_rev = (verify_calls[1]["metadata"] or {}).get("revision") or {}
    assert "Upstream dependency output changed" in recompute_rev.get("feedback", "")
    assert "240 is wrong" not in recompute_rev.get("feedback", "")
    assert recompute_rev.get("previous_work") is None
