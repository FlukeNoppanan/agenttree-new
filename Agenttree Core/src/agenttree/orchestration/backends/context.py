"""Backend-neutral phase context extracted from the Step 17 SDK."""

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from typing import Any, Callable

from agenttree.agents import ManagerAgent, RootAgent
from agenttree.config import AgentTreeConfig
from agenttree.core import (
    BaseFinalReviewer, BaseManagerReviewer, BaseSpecialistExecutor,
    BaseTaskDecomposer, ProviderSpecialistExecutor, WorkflowStateManager,
    BaseRootPlanner, BaseRootSynthesizer,
)
from agenttree.models import (
    ExecutionEvent, ExecutionMode, ReviewDecision, ReviewResult, Task, WorkflowPhase, WorkflowState,
)
from agenttree.orchestration.engine import OrchestrationEngine
from agenttree.exceptions import DecisionOutputError
from agenttree.core.candidates import (
    RECOVERABLE_QUALITY_ERRORS, choose_round, evidence_rank, standalone_output,
)
from agenttree.orchestration.models import FinalResult, FinalStatus
from agenttree.core.usage import UsageCollector
from agenttree.core.result_integrity import claims_runtime_failure, deliverable, deterministic_acceptance_issues
from agenttree.core.manager_output import BaseManagerSynthesizer
from agenttree.core.routing import execution_route, hierarchy_policy
from agenttree.core.time_budget import ExecutionTimeBudget
from agenttree.registry import CapabilityRegistry
from agenttree.tracing import ExecutionEventType


class OrchestrationContext:
    """One run's phase operations and AgentTree state for backend implementers.

    Backends call the five phase methods in order and stop when result is set.
    This context owns no framework registry mutations or backend-specific types.
    Engine methods remain responsible for business decisions and revision loops.
    Instances are per-run and must not be reused after a terminal result.
    """

    def __init__(
        self, *, task: Task, state: WorkflowState, engine: OrchestrationEngine,
        root_agent: RootAgent, config: AgentTreeConfig, agents: CapabilityRegistry,
        decomposer: BaseTaskDecomposer, executor: BaseSpecialistExecutor,
        manager_reviewer: BaseManagerReviewer, final_reviewer: BaseFinalReviewer,
        root_planner: BaseRootPlanner | None = None,
        root_synthesizer: BaseRootSynthesizer | None = None,
        manager_synthesizer: BaseManagerSynthesizer | None = None,
        usage: UsageCollector | None = None,
        on_phase_completed: Callable[[WorkflowState], None] | None = None,
        on_phase_started: Callable[[str], None] | None = None,
        resume_phase: WorkflowPhase | None = None,
    ) -> None:
        self.task = task
        self._last_state = state
        self._states = WorkflowStateManager()
        self._engine = engine
        self._root = root_agent
        self._config = config
        self._agents = agents
        self._decomposer = decomposer
        self.executor = executor
        self._manager_reviewer = manager_reviewer
        self._final_reviewer = final_reviewer
        self._root_planner = root_planner
        self._root_synthesizer = root_synthesizer
        self._manager_synthesizer = manager_synthesizer
        self._usage = usage if usage is not None else UsageCollector()
        self._on_phase_completed = on_phase_completed
        self._on_phase_started = on_phase_started
        self._resume_phase = resume_phase
        self._time_budget = None

    def run_phase(self, name: str) -> None:
        """Run one existing phase, or skip a durably completed phase on recovery."""
        from agenttree.core.execution_control import check_execution
        order = ("planning", "delegation", "execution", "manager_review", "final_review")
        completed = {
            WorkflowPhase.PLANNING: 0, WorkflowPhase.DELEGATION: 1,
            WorkflowPhase.EXECUTION: 2, WorkflowPhase.MANAGER_REVIEW: 3,
            WorkflowPhase.FINAL_REVIEW: 4,
        }
        if name not in order:
            raise ValueError("Unknown orchestration phase")
        if self._resume_phase in completed and order.index(name) <= completed[self._resume_phase]:
            return
        check_execution()
        if self._on_phase_started is not None:
            self._on_phase_started(name)
        getattr(self, name)()
        from agenttree.core.artifacts import current_artifact_session
        artifact_session = current_artifact_session()
        if artifact_session is not None:
            artifact_session.refs()
            fresh = artifact_session.unrecorded_events()
            if fresh:
                trace = self._last_state.trace.clone()
                for event in fresh:
                    trace.append(event)
                self._record(trace=trace)
                if self._last_state.final_result is not None:
                    self._record(final_result=replace(self._last_state.final_result, trace=trace))
            if self._last_state.final_result is not None:
                self._record(final_result=replace(self._last_state.final_result,
                                                  artifacts=artifact_session.final_refs(
                                                      self._last_state.final_result.manager_results,
                                                      success=self._last_state.final_result.success,
                                                      root_operation=self._last_state.final_result.metadata.get("root_artifact_operation"))))
        check_execution()
        if self._on_phase_completed is not None:
            self._on_phase_completed(self.state)

    def _event(self, event_type: ExecutionEventType, trace=None, **metadata) -> None:
        target = trace if trace is not None else self._last_state.trace.clone()
        target.append(ExecutionEvent(task_id=self.task.id, event_type=event_type.value,
                                     actor_id=self._root.id,
                                     metadata={"execution_mode": self.task.execution_mode.value, **metadata}))
        if trace is None:
            self._record(trace=target)

    @property
    def state(self) -> WorkflowState:
        """Return an isolated public state snapshot of current phase progress."""
        return replace(self._last_state)

    @property
    def result(self) -> FinalResult | None:
        """Return the terminal result, or None while phase coordination continues."""
        return self._last_state.final_result

    def _enter(self, phase: WorkflowPhase, **values: Any) -> None:
        assert self._last_state is not None
        self._last_state = self._states.transition(self._last_state, phase, **values)

    def _record(self, **values: Any) -> None:
        assert self._last_state is not None
        self._last_state = replace(self._last_state, **values)

    def _early_failure(self, reason: str) -> FinalResult:
        assert self._last_state is not None
        state = self._last_state
        trace = state.trace.clone()
        metadata = {"source": "framework", "review_performed": False, "reason": reason}
        review = ReviewResult(
            decision=ReviewDecision.FAIL, reviewer_id=self._root.id,
            feedback=reason, metadata=deepcopy(metadata),
        )
        trace.append(ExecutionEvent(
            task_id=state.task_id,
            event_type=ExecutionEventType.FINAL_RESULT_CREATED.value,
            message=reason, metadata=deepcopy(metadata),
        ))
        self._event(ExecutionEventType.RUN_FAILED, trace)
        result = FinalResult(
            task_id=state.task_id, root_agent_id=self._root.id, success=False,
            content={"managers": []}, status=FinalStatus.FAILED, manager_results=(),
            final_review=review, final_reviews=(), revision_count=0, revisions=(),
            trace=trace, metadata=metadata, usage=self._usage.summary(),
            error={"type": "NoWork", "message": reason},
        )
        self._record(final_result=result, trace=trace)
        self._last_state = self._states.fail(self._last_state, reason=reason, status=result.status)
        return result

    def planning(self) -> None:
        """Run combined triage/planning and preserve the no-manager outcome."""
        from agenttree.tools.runtime import _active_tool_session
        session = _active_tool_session.get()

        def agent_summary(agent):
            tools = session.definitions(agent.id) if session is not None else ()
            return {"role": type(agent).__name__, "name": agent.name,
                    "capabilities": list(agent.capabilities),
                    "assigned_tools": [tool["name"] for tool in tools]}

        hierarchy = [agent for agent in self._agents.agents
                     if isinstance(agent, ManagerAgent) and agent.specialists]
        # The Root already receives its own instructions. Include Managers and
        # their Specialists once, with the capabilities and authorized tool names.
        team = []
        for manager in hierarchy:
            summary = agent_summary(manager)
            summary["specialists"] = [agent_summary(specialist) for specialist in manager.specialists]
            team.append(summary)
        working = replace(self.task, metadata={**self.task.metadata, "registered_team": team})
        if self._manager_synthesizer is not None:
            working = replace(working, metadata={**working.metadata, "reviewed_delivery_route": True,
                                                  "root_delivery_instructions": self._root.description})
        self._enter(WorkflowPhase.TRIAGE)
        policy = hierarchy_policy(working)
        self._time_budget = ExecutionTimeBudget.for_team(working, len(hierarchy))
        if policy and not hierarchy:
            if self._attempt_no_manager_direct_fallback(working, base_trace=None):
                return
            self._event(ExecutionEventType.RUN_STARTED)
            self._event(ExecutionEventType.ROOT_PLANNING_COMPLETED,
                        requested_mode=working.execution_mode.value, effective_mode=working.execution_mode.value,
                        selected_path="unavailable", policy="hierarchy_required", decision_source=policy,
                        decision_reason="hierarchy_missing", delegation_eligible=False)
            label = "Deep execution" if policy == "deep_policy" else "Reviewed team execution"
            self._early_failure(f"{label} requires a Manager with a Specialist")
            return
        if self._root_planner is not None:
            self._event(ExecutionEventType.RUN_STARTED)
            self._event(ExecutionEventType.ROOT_PLANNING_STARTED)
            from agenttree.core.operation_journal import current_journal
            journal = current_journal()
            from agenttree.orchestration.engine import _journal_action
            from agenttree.core.root import ProviderRootPlanner, RootPlan
            # Authorization already determines routing in Fast Team mode.
            # Root triage will still select the managers and interpret the work.
            authorized_route = (working.execution_mode is ExecutionMode.FAST and policy == "team_policy"
                                and type(self._root_planner) is ProviderRootPlanner)
            plan_choice = _journal_action("root:plan", "root.plan",
                (working.id, working.objective, working.context.data),
                lambda: RootPlan(delegate=True) if authorized_route else self._root_planner.plan(working, self._root),
                self._root.id)
            if not isinstance(plan_choice, RootPlan):
                raise TypeError("Root planner must return RootPlan")
            proposed = plan_choice.delegate if plan_choice.proposed_delegate is None else plan_choice.proposed_delegate
            path, reason, source = execution_route(
                working, proposed, plan_choice.decision_reason, bool(hierarchy),
                deliverable(plan_choice.direct_output, working),
            )
            self._event(ExecutionEventType.ROOT_PLANNING_COMPLETED,
                        requested_mode=working.execution_mode.value, effective_mode=working.execution_mode.value,
                        proposed_path="delegate" if proposed else "direct", selected_path=path,
                        policy="hierarchy_required" if policy else "planner_choice",
                        decision_reason=reason, decision_source=source, delegation_eligible=bool(hierarchy),
                        planning_provider_call=not authorized_route,
                        policy_override=path != ("delegate" if proposed else "direct"))
            if path == "unavailable":
                self._early_failure("Root returned no usable answer or eligible delegation")
                return
            if policy and not proposed:
                trace = self._last_state.trace.clone()
                trace.append(ExecutionEvent(
                    task_id=working.id, actor_id=self._root.id, event_type="root.delegation.required",
                    metadata={"execution_mode": working.execution_mode.value, "reason": "hierarchy_required"},
                ))
                self._record(trace=trace)
            if path == "direct":
                if journal is not None:
                    journal.run(journal.child_key("root:direct_response"), "root.direct_response",
                                (working.id, plan_choice.direct_output),
                                lambda: plan_choice.direct_output, agent_id=self._root.id)
                if not isinstance(plan_choice.direct_output, str) or not plan_choice.direct_output.strip():
                    raise ValueError("Direct Root response requires nonempty output")
                self._enter(WorkflowPhase.PLANNING)
                trace = self._last_state.trace.clone()
                self._event(ExecutionEventType.ROOT_DIRECT_RESPONSE, trace)
                result = self._direct_result(working, plan_choice, trace)
                self._record(final_result=result, trace=trace)
                if result.success:
                    self._enter(WorkflowPhase.COMPLETED, result=result)
                else:
                    self._last_state = self._states.fail(self._last_state, reason="No usable direct answer", status=result.status)
                return
        with self._time_budget.work_slot() if self._time_budget else nullcontext():
            plan = self._engine.orchestrate(working)
        if self._root_planner is not None:
            from agenttree.models import ExecutionTrace
            trace = ExecutionTrace(task_id=working.id)
            for event in self._last_state.trace.events:
                trace.append(event)
            for event in plan.trace.events:
                trace.append(event)
            from dataclasses import replace as replace_plan
            plan = replace_plan(plan, trace=trace)
        # Annotate the existing start event, including planner-less backends.
        for event in plan.trace.events:
            if event.event_type == ExecutionEventType.RUN_STARTED.value:
                event.metadata["execution_mode"] = working.execution_mode.value
        self._record(triage_result=plan.triage_result, trace=plan.trace)
        self._enter(WorkflowPhase.PLANNING, result=plan)
        from agenttree.core.collaboration import _active_collaboration_session
        collaboration_session = _active_collaboration_session.get()
        if collaboration_session is not None:
            collaboration_session.activate(plan.selected_manager_ids)
        if not plan.selected_manager_ids:
            if self._attempt_no_manager_direct_fallback(working, base_trace=plan.trace):
                return
            self._early_failure("No matching manager found")
            return

    def _attempt_no_manager_direct_fallback(self, working, *, base_trace) -> bool:
        if (
            working.metadata.get("disable_manager_fallback") is True
            or not (
                bool(working.metadata.get("chat_session_id"))
                or working.metadata.get("allow_root_direct_fallback") is True
            )
            or self._root_planner is None
        ):
            return False
        from agenttree.orchestration.engine import _journal_action
        if base_trace is None:
            self._event(ExecutionEventType.RUN_STARTED)
            self._enter(WorkflowPhase.PLANNING)
        fallback_task = replace(working, context=replace(working.context, data={
            **working.context.data,
            "direct_fallback_reason": (
                "No matching manager was available in this team. "
                "Answer the user's request directly, accurately, and cleanly in the user's language."
            ),
        }))
        try:
            fallback_plan = _journal_action(
                "root:no_manager_direct_fallback",
                "root.direct_fallback",
                (working.id, fallback_task.objective),
                lambda: self._root_planner.plan(fallback_task, self._root),
                self._root.id,
            )
        except RECOVERABLE_QUALITY_ERRORS:
            fallback_plan = None
        if fallback_plan is None or not deliverable(fallback_plan.direct_output, working):
            return False
        trace = (base_trace or self._last_state.trace).clone()
        trace.append(ExecutionEvent(
            event_type="orchestration.root_direct_fallback",
            task_id=working.id,
            actor_id=self._root.id,
            message="Root answered directly because no matching manager was available",
            metadata={"reason": "no_matching_manager"},
        ))
        self._event(ExecutionEventType.RUN_COMPLETED, trace)
        direct_result = FinalResult(
            task_id=working.id,
            root_agent_id=self._root.id,
            success=True,
            content={"managers": []},
            status=FinalStatus.COMPLETED,
            manager_results=(),
            final_review=ReviewResult(
                ReviewDecision.PASS,
                self._root.id,
                "Delivered via Root direct fallback because no matching manager was available.",
                {"review_performed": False, "root_direct_fallback": True},
            ),
            final_reviews=(),
            revision_count=0,
            revisions=(),
            trace=trace,
            final_output=fallback_plan.direct_output.strip(),
            usage=self._usage.summary(),
            metadata={
                "direct_response": True,
                "review_status": "delivered_with_warnings",
                "delivery_warning": {
                    "message": "No matching specialized manager was available; Root answered directly.",
                    "reason": "no_matching_manager",
                    "stop_reason": "no_manager_fallback",
                },
                "candidate_selection": {"selected_round": 0, "stop_reason": "no_manager_fallback"},
            },
            error=None,
        )
        self._remember_candidate(direct_result)
        self._record(final_result=direct_result, trace=trace, status=FinalStatus.COMPLETED)
        self._enter(WorkflowPhase.COMPLETED, result=direct_result)
        return True

    def _direct_result(self, task, plan, trace):
        initial = plan.direct_output.strip()
        outputs = [initial]
        reviews = []
        candidates = []
        stop_reason = "quality_target"

        def inspect(index, output):
            from agenttree.orchestration.engine import _journal_action
            part = "root:direct_review" if index == 0 else f"root:corrected_review:{index}"
            return _journal_action(part, "root.direct_review",
                                   (task.id, output), lambda: self._final_reviewer.review_direct(
                                       task, self._root, output), self._root.id)

        def result_for(selected):
            has_output = selected is not None
            return FinalResult(
                task_id=task.id, root_agent_id=self._root.id, success=has_output,
                content={"managers": []}, status=FinalStatus.COMPLETED if has_output else FinalStatus.FAILED,
                manager_results=(), final_review=reviews[-1] if reviews else ReviewResult(
                    ReviewDecision.PASS if task.execution_mode is ExecutionMode.FAST else ReviewDecision.FAIL,
                    self._root.id, metadata={"review_performed": False}),
                final_reviews=tuple(reviews), revision_count=len(outputs)-1, revisions=(),
                trace=trace, final_output=outputs[selected] if has_output else None,
                usage=self._usage.summary(),
                metadata={"direct_response": True, "review_performed": bool(reviews),
                          "direct_candidates": tuple(outputs),
                          "root_artifact_operation": ("root:plan" if selected == 0 else f"root:direct_correction:{selected}")
                          if has_output and (task.execution_mode is ExecutionMode.FAST or
                              (selected < len(reviews) and reviews[selected].decision is ReviewDecision.PASS)) else None,
                          "candidate_selection": {"selected_round": selected, "stop_reason": stop_reason}},
                error=None if has_output else {"type": "NoUsableResult", "message": "No usable direct answer"},
            )

        initial_findings = deterministic_acceptance_issues(task, initial)
        if task.execution_mode is ExecutionMode.FAST and (not initial_findings or task.metadata.get("allow_direct_correction") is not True):
            selected = None if claims_runtime_failure(initial) else 0
            if selected is None:
                stop_reason = "runtime_status_conflict"
            if initial_findings:
                selected = None
                stop_reason = "deterministic_validation_failed"
                reviews.append(ReviewResult(ReviewDecision.FAIL, self._root.id, " ".join(initial_findings),
                                            {"deterministic_validation": True, "deliverable_usable": False}))
                trace.append(ExecutionEvent(task_id=task.id, actor_id=self._root.id,
                    event_type="delivery.deterministic_validation_failed", metadata={"findings": initial_findings}))
        else:
            self._event(ExecutionEventType.FINAL_REVIEW_STARTED, trace)
            for index in range(self._config.max_final_revisions + 1):
                output = outputs[index]
                status_conflict = claims_runtime_failure(output)
                findings = deterministic_acceptance_issues(task, output)
                try:
                    review = inspect(index, output)
                except RECOVERABLE_QUALITY_ERRORS as error:
                    if not candidates and index == 0 and not status_conflict and not findings:
                        candidates.append((0, (1,), None))
                    stop_reason = type(error).__name__
                    break
                self._engine._validate_final_review_result(self._root.id, review)
                if findings:
                    trace.append(ExecutionEvent(task_id=task.id, actor_id=self._root.id,
                        event_type="delivery.deterministic_validation_failed", metadata={"findings": findings}))
                    review = replace(review,
                                     decision=ReviewDecision.REVISE if review.decision is ReviewDecision.PASS else review.decision,
                                     feedback=" ".join([review.feedback, *findings]).strip(),
                                     metadata={**review.metadata, "deliverable_usable": False})
                reviews.append(review)
                if not status_conflict and review.metadata.get("deliverable_usable") is not False:
                    candidates.append((index, (evidence_rank(review),), review))
                if status_conflict:
                    trace.append(ExecutionEvent(task_id=task.id, actor_id=self._root.id,
                        event_type="delivery.runtime_status_conflict",
                        metadata={"review_number": index + 1, "review_decision": review.decision.value}))
                else:
                    self._event(ExecutionEventType.FINAL_REVIEW_PASSED if review.decision is ReviewDecision.PASS else
                                ExecutionEventType.FINAL_REVIEW_FAILED if review.decision is ReviewDecision.FAIL else
                                ExecutionEventType.FINAL_REVIEW_REVISION_REQUESTED, trace,
                                feedback=review.feedback, review_number=index+1)
                selected = choose_round(candidates)
                if selected is not None:
                    self._remember_candidate(result_for(selected))
                if status_conflict and review.decision is ReviewDecision.FAIL:
                    stop_reason = "runtime_status_conflict"
                    break
                if not status_conflict and review.decision is not ReviewDecision.REVISE:
                    stop_reason = "quality_target" if review.decision is ReviewDecision.PASS else "review_ended"
                    break
                if index == self._config.max_final_revisions or task.metadata.get("allow_direct_correction") is not True:
                    stop_reason = "runtime_status_conflict" if status_conflict else "revision_budget"
                    break
                correction = replace(task, context=replace(task.context, data={
                    **task.context.data, "direct_revision": {"prior_answer": output[:4000],
                        "feedback": ("Report the verified work without claiming overall execution failure."
                                     if status_conflict else review.feedback[:4000]),
                        "approach": "Correct the reported issues and preserve useful work."},
                }))
                from agenttree.orchestration.engine import _journal_action
                try:
                    revised = _journal_action(f"root:direct_correction:{index+1}", "root.direct_correction",
                        (task.id, correction.context.data), lambda: self._root_planner.plan(correction, self._root),
                        self._root.id)
                except RECOVERABLE_QUALITY_ERRORS as error:
                    if not candidates:
                        raise
                    stop_reason = type(error).__name__
                    break
                trace.append(ExecutionEvent(task_id=task.id, actor_id=self._root.id,
                    event_type="root.direct_correction",
                    metadata={"attempt": index + 1,
                              "changed": not revised.delegate and revised.direct_output != output}))
                if revised.delegate or not deliverable(revised.direct_output, task):
                    stop_reason = "no_coherent_revision"
                    break
                if revised.direct_output.strip() in outputs:
                    stop_reason = "no_progress"
                    break
                outputs.append(revised.direct_output.strip())
            selected = choose_round(candidates)
            if reviews:
                trace.append(ExecutionEvent(task_id=task.id, actor_id=self._root.id,
                    event_type="root.direct_review.completed",
                    metadata={"decision": reviews[-1].decision.value, "reviews": len(reviews),
                              "execution_mode": task.execution_mode.value}))
        trace.append(ExecutionEvent(task_id=task.id, actor_id=self._root.id,
            event_type="candidate.final.selected", metadata={"selected_round": selected, "stop_reason": stop_reason}))
        self._event(ExecutionEventType.RUN_COMPLETED if selected is not None else ExecutionEventType.RUN_FAILED, trace)
        return result_for(selected)

    @staticmethod
    def _remember_candidate(result) -> None:
        from agenttree.core.execution_control import _active_execution_control
        control = _active_execution_control.get()
        output = result.final_output if result.success else result.partial_output
        if control is not None and output:
            from agenttree.core.artifacts import current_artifact_session
            artifacts = current_artifact_session()
            if artifacts is not None and result.success:
                result = replace(result, artifacts=artifacts.final_refs(
                    result.manager_results, success=True,
                    root_operation=result.metadata.get("root_artifact_operation")))
            snapshot = replace(result, trace=result.trace.clone())
            from agenttree.core.operation_journal import current_journal
            journal = current_journal()
            if journal is not None:
                from hashlib import sha256
                identity = (result.revision_count, len(result.final_reviews),
                            sha256(output.encode()).hexdigest(),
                            result.metadata.get("root_artifact_operation"),
                            result.metadata.get("candidate_selection", {}).get("stop_reason"))
                if not result.success:
                    identity += (result.status.value,)
                suffix = "final" if any(event.event_type == "execution.completed"
                                        for event in result.trace.events) else "working"
                digest = sha256(repr(identity).encode()).hexdigest()[:24]
                snapshot = journal.run(journal.child_key(f"delivery_candidate:{suffix}:{digest}"),
                    "result.delivery_candidate", identity, lambda: snapshot, policy="pure")
            control.remember(snapshot)

    def _discard_partial_candidate(self, review_number: int) -> None:
        from agenttree.core.execution_control import _active_execution_control
        from agenttree.core.operation_journal import current_journal
        control = _active_execution_control.get()
        if control is None:
            return
        if journal := current_journal():
            journal.run(journal.child_key(f"delivery_candidate:revoked:{review_number}"),
                        "result.delivery_candidate_revoked", (review_number,), lambda: True, policy="pure")
        control.discard_partial()

    def delegation(self) -> None:
        """Delegate using the existing engine and preserve no-assignment failure."""
        working = self.task
        if self._manager_synthesizer is not None:
            working = replace(working, metadata={**working.metadata, "reviewed_delivery_route": True})
        plan = self._last_state.orchestration_plan
        assert plan is not None
        self._enter(WorkflowPhase.DELEGATION)
        with self._time_budget.work_slot() if self._time_budget else nullcontext():
            delegation = self._engine.delegate(
                plan, working, decomposer=self._decomposer,
                specialist_match_all=self._config.specialist_match_all,
            )
        self._record(delegation_result=delegation, trace=delegation.trace, status=delegation.status)
        if not any(
            assignment.specialist_ids
            for manager in delegation.manager_delegations
            for assignment in manager.assignments
        ):
            self._early_failure("No specialist assignments produced")
            return

    def execution(self) -> None:
        """Resolve bindings and execute existing specialist assignments."""
        working = self.task
        executor = self.executor
        delegation = self._last_state.delegation_result
        assert delegation is not None
        if self._time_budget is None:
            self._time_budget = ExecutionTimeBudget.for_team(working, len(delegation.manager_delegations))
        if self._time_budget:
            self._time_budget.managers = max(1, len(delegation.manager_delegations))
        self._enter(WorkflowPhase.EXECUTION)
        if isinstance(executor, ProviderSpecialistExecutor):
            for manager in delegation.manager_delegations:
                for assignment in manager.assignments:
                    for specialist_id in assignment.specialist_ids:
                        executor.resolve_provider(self._agents.get(specialist_id))
        execution = self._engine.execute(delegation, working, executor=executor,
            reviewer=self._manager_reviewer, max_revisions=self._config.max_manager_revisions,
            time_budget=self._time_budget)
        self._record(execution_result=execution, trace=execution.trace, status=execution.status)

    def manager_review(self) -> None:
        """Call the existing manager review and bounded revision loop."""
        working = self.task
        executor = self.executor
        execution = self._last_state.execution_result
        assert execution is not None
        self._enter(WorkflowPhase.MANAGER_REVIEW)
        reviewed = self._engine.review(
            execution, working, reviewer=self._manager_reviewer, executor=executor,
            max_revisions=self._config.max_manager_revisions,
        )
        self._record(manager_review_result=reviewed, trace=reviewed.trace, status=reviewed.status)

    def _standalone_candidate(self, result):
        output = standalone_output(result)
        if not deliverable(output, self.task):
            output = None
        from agenttree.core.artifacts import current_artifact_session
        artifacts = current_artifact_session()
        if artifacts is not None and artifacts.refs() and not artifacts.final_refs(result.manager_results, success=True):
            output = None
        return replace(result, final_output=output)

    def final_review(self) -> None:
        """Call existing finalization and retain terminal state semantics."""
        working = self.task
        executor = self.executor
        reviewed = self._last_state.manager_review_result
        assert reviewed is not None
        self._enter(WorkflowPhase.FINAL_REVIEW)
        if self._manager_synthesizer is not None:
            from agenttree.orchestration.delivery import finalize_delivery
            result = finalize_delivery(self, reviewed)
            if result.success:
                self._remember_candidate(result)
            self._record(final_result=result, trace=result.trace, status=result.status)
            if result.success:
                self._enter(WorkflowPhase.COMPLETED, result=result)
            else:
                self._last_state = self._states.fail(self._last_state, reason=result.error["message"], status=result.status)
            return
        result = self._engine.finalize(
            reviewed, working, root_agent=self._root,
            final_reviewer=self._final_reviewer,
            manager_reviewer=self._manager_reviewer, executor=executor,
            max_manager_revisions=self._config.max_manager_revisions,
            max_final_revisions=self._config.max_final_revisions,
            on_candidate=lambda candidate: self._remember_candidate(self._standalone_candidate(candidate)),
        )
        if result.success:
            result = self._standalone_candidate(result)
            self._remember_candidate(result)
        stop_reason = result.metadata.get("candidate_selection", {}).get("stop_reason")
        sufficient = result.final_output is not None and stop_reason != "quality_target"
        from agenttree.core.root import ExtractiveRootSynthesizer
        from agenttree.core.artifacts import current_artifact_session
        artifacts = current_artifact_session()
        only_rejected_artifacts = (result.final_output is None and artifacts is not None and artifacts.refs()
                                   and not artifacts.final_refs(result.manager_results, success=True)
                                   and isinstance(self._root_synthesizer, ExtractiveRootSynthesizer))
        if result.success and not sufficient and not only_rejected_artifacts and self._root_synthesizer is not None:
            trace = result.trace.clone()
            self._event(ExecutionEventType.ROOT_SYNTHESIS_STARTED, trace)
            try:
                from agenttree.core.operation_journal import current_journal
                journal = current_journal()
                if journal is not None:
                    from agenttree.core.root import synthesis_context
                    output = journal.run(journal.child_key("root:synthesis"), "root.synthesis",
                                         (working.id, synthesis_context(working, result)),
                                         lambda: self._root_synthesizer.synthesize(working, self._root, result),
                                         agent_id=self._root.id)
                else:
                    from agenttree.orchestration.engine import _journal_action
                    output = _journal_action("root:synthesis", "root.synthesis", (working.id,),
                        lambda: self._root_synthesizer.synthesize(working, self._root, result), self._root.id)
                if not deliverable(output, working):
                    raise DecisionOutputError("Root synthesis returned no usable deliverable")
            except RECOVERABLE_QUALITY_ERRORS as error:
                from agenttree.core.execution_control import check_execution
                check_execution()
                self._event(ExecutionEventType.ROOT_SYNTHESIS_FAILED, trace, error_type=type(error).__name__)
                if result.final_output is None:
                    self._event(ExecutionEventType.RUN_FAILED, trace)
                    result = replace(result, success=False, status=FinalStatus.FAILED,
                                     trace=trace, usage=self._usage.summary(),
                                     error={"type": type(error).__name__, "message": "Root synthesis failed"})
                else:
                    self._event(ExecutionEventType.RUN_COMPLETED, trace)
                    result = replace(result, trace=trace, usage=self._usage.summary(),
                                     metadata={**result.metadata, "synthesis_fallback": type(error).__name__})
            else:
                self._event(ExecutionEventType.ROOT_SYNTHESIS_COMPLETED, trace)
                self._event(ExecutionEventType.RUN_COMPLETED, trace)
                result = replace(result, final_output=output.strip(), trace=trace,
                                 usage=self._usage.summary(),
                                 metadata={**result.metadata, "root_artifact_operation": "root:synthesis"})
        elif result.success:
            if only_rejected_artifacts:
                result = replace(result, success=False, status=FinalStatus.FAILED,
                                 error={"type": "NoUsableResult", "message": "No deliverable artifact is available"})
            trace = result.trace.clone()
            self._event(ExecutionEventType.RUN_COMPLETED if result.success else ExecutionEventType.RUN_FAILED, trace)
            result = replace(result, trace=trace, usage=self._usage.summary())
        else:
            trace = result.trace.clone()
            self._event(ExecutionEventType.RUN_FAILED, trace)
            result = replace(result, trace=trace, usage=self._usage.summary(),
                             error={"type": "NoUsableResult",
                                    "message": "No coherent result is available for delivery"})
        if result.success:
            self._remember_candidate(result)
        self._record(final_result=result, trace=result.trace, status=result.status)
        if result.success:
            self._enter(WorkflowPhase.COMPLETED, result=result)
        else:
            self._last_state = self._states.fail(
                self._last_state, reason=(result.error or {}).get("message") or
                result.final_review.feedback or result.status.value,
                status=result.status,
            )
