"""Stable dependency order; downstream work sees only accepted predecessor output."""
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import replace

from agenttree.models import ExecutionEvent, ReviewDecision
from agenttree.core.candidates import fingerprint, selected_executions
from agenttree.core.manager_output import accepted_outputs
from agenttree.providers.exceptions import ProviderTimeoutError
from agenttree.orchestration.models import (
    DelegationPlan, ManagerDelegation, ManagerExecution, SpecialistExecution,
    ExecutionStatus, TaskExecutionResult, SubtaskReviewOutcome, ManagerReviewStatus,
)


def ordered_subtasks(subtasks):
    by_id = {subtask.id: subtask for subtask in subtasks}
    if len(by_id) != len(subtasks):
        raise ValueError("Duplicate dependency task identity")
    for subtask in subtasks:
        if any(item not in by_id or item == subtask.id for item in subtask.depends_on):
            raise ValueError("Dependency must identify another task in this plan")
    pending = list(subtasks)
    ordered = []
    done = set()
    while pending:
        ready = next((item for item in pending if set(item.depends_on) <= done), None)
        if ready is None:
            raise ValueError("Task dependency cycle")
        pending.remove(ready)
        ordered.append(ready)
        done.add(ready.id)
    return tuple(ordered)


def _append_dependency_event(trace, task, manager_id, event_type, metadata):
    from agenttree.core.operation_journal import current_journal

    event = ExecutionEvent(task_id=task.id, actor_id=manager_id, event_type=event_type,
                           metadata={**metadata, "root_revision": task.metadata.get(
                               "final_revision", {}).get("revision_number", 0)})
    journal = current_journal()
    if journal is not None:
        event = journal.publish_dependency_event(event)
    trace.append(event)


def execute_dependencies(engine, delegation, task, executor, reviewer, max_revisions, *, previous=None,
                         invalidate_on_change=False, time_budget=None):
    from agenttree.core.review import BaseManagerReviewer
    if not isinstance(reviewer, BaseManagerReviewer):
        raise ValueError("Dependency execution requires a Manager reviewer")
    if isinstance(max_revisions, bool) or not isinstance(max_revisions, int) or max_revisions < 0:
        raise ValueError("max_revisions must be non-negative")
    subtasks = tuple(item for manager in delegation.manager_delegations for item in manager.subtasks)
    order = ordered_subtasks(subtasks)  # Validate the whole graph before side effects.
    trace = delegation.trace.clone()
    by_manager = {item.manager_id: item for item in delegation.manager_delegations}
    outcomes = {}
    prior = {outcome.subtask_id: outcome for group in previous.manager_results
             for outcome in group.subtask_outcomes} if previous is not None else {}
    targets = set(task.metadata.get("final_revision", {}).get("targets", ()))
    if previous is not None and not invalidate_on_change:
        for subtask in order:
            if targets.intersection(subtask.depends_on):
                targets.add(subtask.id)
    changed = set()
    executions = {item.manager_id: [] for item in delegation.manager_delegations}
    depths = {}
    for item in order:
        depths[item.id] = 1 + max((depths[parent] for parent in item.depends_on), default=0)

    def deferred(subtask, manager):
        item = SpecialistExecution(subtask.id, None, ExecutionStatus.SKIPPED,
                                   metadata={"reason": "execution_budget_exhausted"})
        executions[manager.id].append(item)
        outcomes[subtask.id] = SubtaskReviewOutcome(
            subtask.id, manager.id, ReviewDecision.FAIL, "Deadline reserve reached before work could be accepted",
            0, (item,), (), (), ManagerReviewStatus.SKIPPED, metadata={"execution_budget_exhausted": True},
        )
        if subtask.id in prior and accepted_outputs(prior[subtask.id]):
            changed.add(subtask.id)
        _append_dependency_event(trace, task, manager.id, "subtask.dependency.deferred",
                                 {"subtask_id": subtask.id, "reason": "execution_budget_exhausted"})

    for index, subtask in enumerate(order):
        from agenttree.core.execution_control import check_execution
        check_execution()
        manager = engine._get_selected_manager(subtask.manager_id)
        if subtask.id in prior and subtask.id not in targets and not changed.intersection(subtask.depends_on):
            outcomes[subtask.id] = prior[subtask.id]
            executions[manager.id].extend(selected_executions(prior[subtask.id]))
            continue
        parent_results = []
        blocked = []
        for parent_id in subtask.depends_on:
            parent = outcomes[parent_id]
            selected = selected_executions(parent)
            selected_round = parent.metadata.get("selected_round", parent.revision_count)
            if (not selected or type(selected_round) is not int or selected_round >= len(parent.reviews)
                    or parent.reviews[selected_round].decision is not ReviewDecision.PASS):
                blocked.append(parent_id)
                continue
            latest = selected
            parent_results.append({"subtask_id": parent_id,
                "outputs": [deepcopy(item.agent_result.output) for item in latest
                            if item.agent_result is not None and item.agent_result.success]})
        if blocked:
            skipped = SpecialistExecution(subtask.id, None, ExecutionStatus.SKIPPED,
                metadata={"reason": "dependency_not_accepted", "dependencies": tuple(blocked)})
            executions[manager.id].append(skipped)
            outcomes[subtask.id] = SubtaskReviewOutcome(subtask.id, manager.id,
                ReviewDecision.FAIL, "Required predecessor was not accepted", 0,
                (skipped,), (), (), ManagerReviewStatus.SKIPPED,
                metadata={"blocked_dependencies": tuple(blocked)})
            if subtask.id in prior and accepted_outputs(prior[subtask.id]):
                changed.add(subtask.id)
            _append_dependency_event(trace, task, manager.id, "subtask.dependency.blocked",
                                     {"subtask_id": subtask.id, "dependencies": tuple(blocked)})
            continue
        if time_budget:
            trace.append(ExecutionEvent(task_id=task.id, actor_id=manager.id, event_type="execution.budget.work",
                metadata={"subtask_id": subtask.id, **time_budget.metrics(len(order)-index, max(depths.values(), default=0))}))
            if time_budget.work_remaining() <= 0:
                deferred(subtask, manager)
                continue
        metadata = deepcopy(subtask.metadata)
        metadata["dependency_outputs"] = parent_results
        resolved = replace(subtask, metadata=metadata)
        if subtask.id in prior:
            resolved = engine._revision_subtask(
                resolved, manager.id, 0, task.metadata["final_revision"]["feedback"],
                selected_executions(prior[subtask.id]),
            )
        source = by_manager[manager.id]
        assignment = next(item for item in source.assignments if item.subtask_id == subtask.id)
        single = DelegationPlan(task.id, (replace(source, subtasks=(resolved,), assignments=(assignment,)),),
                                source.status, trace)
        try:
            with time_budget.work_slot() if time_budget else nullcontext():
                result = engine._execute_assignments(single, task, executor=executor)
                trace = result.trace.clone()
                initial = result.manager_executions[0].specialist_executions
                outcome = engine._review_subtask(task=task, subtask=resolved, manager=manager,
                    initial_executions=initial, specialist_ids=assignment.specialist_ids,
                    reviewer=reviewer, executor=executor, max_revisions=max_revisions, trace=trace)
        except ProviderTimeoutError:
            check_execution()
            if not time_budget or time_budget.work_remaining() > 0:
                raise
            deferred(subtask, manager)
            continue
        outcomes[subtask.id] = outcome
        if subtask.id in prior:
            old = prior[subtask.id]
            was_accepted, is_accepted = bool(accepted_outputs(old)), bool(accepted_outputs(outcome))
            if was_accepted != is_accepted or (is_accepted and
                    fingerprint(selected_executions(old)) != fingerprint(selected_executions(outcome))):
                changed.add(subtask.id)
        executions[manager.id].extend(selected_executions(outcome) or initial)
        _append_dependency_event(trace, task, manager.id, "subtask.dependency.completed",
                                 {"subtask_id": subtask.id, "dependencies": subtask.depends_on,
                                  "accepted": outcome.status is ManagerReviewStatus.PASSED})
    managers = tuple(ManagerExecution(item.manager_id, tuple(executions[item.manager_id]),
                        engine._execution_status(executions[item.manager_id]))
                     for item in delegation.manager_delegations)
    return TaskExecutionResult(task.id, managers, engine._manager_execution_status(managers),trace,
        metadata={"dependency_reviews": tuple(outcomes[item.id] for item in order)}, delegation=delegation)


def dependency_review_result(engine, execution):
    from agenttree.orchestration.models import ManagerReviewResult, TaskManagerReviewResult
    grouped = []
    for manager in execution.delegation.manager_delegations:
        outcomes = tuple(item for item in execution.metadata["dependency_reviews"] if item.manager_id == manager.manager_id)
        grouped.append(ManagerReviewResult(manager.manager_id,outcomes,
            engine._review_aggregate_status(tuple(item.status for item in outcomes))))
    return TaskManagerReviewResult(execution.task_id, tuple(grouped),
        engine._review_aggregate_status(tuple(item.status for item in grouped)), execution.trace,
        execution=execution)
