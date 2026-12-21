"""Stable dependency order; downstream work sees only accepted predecessor output."""
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import dataclass, replace
from types import MappingProxyType

from agenttree.models import ExecutionEvent, ReviewDecision, Subtask
from agenttree.core.candidates import fingerprint, selected_executions
from agenttree.core.manager_output import accepted_outputs
from agenttree.providers.exceptions import ProviderTimeoutError


class CapabilityDependencyError(ValueError):
    """Raised when declared capability dependencies are invalid or unsatisfied."""


@dataclass(frozen=True)
class CapabilityDependencyInjection:
    """Audit record for one auto-injected prerequisite subtask dependency."""

    subtask_id: str
    manager_id: str
    downstream_capability: str
    required_capability: str
    injected_dependency_ids: tuple[str, ...]
    injected_dependency_indexes: tuple[int, ...]


def _normalize_capability_name(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    normalized = value.strip().casefold()
    if not normalized:
        raise ValueError(f"{label} must be a non-empty string")
    return normalized


def normalize_capability_dependencies(
    dependencies: Mapping[str, Sequence[str]] | None,
) -> Mapping[str, tuple[str, ...]]:
    """Validate, normalize, and check acyclicity of capability dependency rules.

    Keys represent downstream capabilities and values represent prerequisite
    capabilities that must succeed before the downstream capability runs.
    """
    if dependencies is None:
        return MappingProxyType({})
    if not isinstance(dependencies, Mapping):
        raise TypeError("capability_dependencies must be a mapping")

    normalized: dict[str, tuple[str, ...]] = {}
    for raw_downstream, raw_prereqs in dependencies.items():
        downstream = _normalize_capability_name(raw_downstream, "capability_dependencies key")
        if downstream in normalized:
            raise ValueError(f"Duplicate capability_dependencies key after normalization: {downstream}")
        if isinstance(raw_prereqs, (str, bytes)) or not isinstance(raw_prereqs, Iterable):
            raise TypeError(
                f"capability_dependencies['{raw_downstream}'] must be a sequence of capability names",
            )
        prereqs = tuple(dict.fromkeys(
            _normalize_capability_name(item, f"capability_dependencies['{raw_downstream}'] item")
            for item in raw_prereqs
        ))
        if downstream in prereqs:
            raise ValueError(f"Circular capability dependency detected: {downstream} -> {downstream}")
        normalized[downstream] = prereqs

    # Detect transitive cycles with 3-state DFS (0=unvisited, 1=visiting, 2=visited).
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for prereq in normalized.get(node, ()):
            prereq_state = state.get(prereq, 0)
            if prereq_state == 1:
                cycle_start = stack.index(prereq)
                cycle = " -> ".join((*stack[cycle_start:], prereq))
                raise ValueError(f"Circular capability dependency detected: {cycle}")
            if prereq_state == 0 and prereq in normalized:
                visit(prereq)
        stack.pop()
        state[node] = 2

    for capability in normalized:
        if state.get(capability, 0) == 0:
            visit(capability)

    return MappingProxyType(normalized)


def enforce_capability_dependencies(
    subtasks: Sequence[Subtask],
    capability_dependencies: Mapping[str, Sequence[str]] | None,
    *,
    completed_capabilities: Iterable[str] = (),
) -> tuple[tuple[Subtask, ...], tuple[CapabilityDependencyInjection, ...]]:
    """Enforce capability-level dependencies across a decomposed subtask plan.

    - Auto-injects missing ``depends_on`` links when an upstream subtask in the
      plan provides a required prerequisite capability.
    - Fails closed with ``CapabilityDependencyError`` when a required
      prerequisite capability is neither present in the plan nor already in
      ``completed_capabilities``, or when dependency links form a cycle.
    """
    normalized_deps = normalize_capability_dependencies(capability_dependencies)
    if not normalized_deps or not subtasks:
        return tuple(subtasks), ()

    if isinstance(completed_capabilities, (str, bytes)) or not isinstance(completed_capabilities, Iterable):
        raise TypeError("completed_capabilities must be an iterable of capability names")
    completed = {
        _normalize_capability_name(item, "completed_capabilities item")
        for item in completed_capabilities
    }

    subtask_list = list(subtasks)
    by_id: dict[str, Subtask] = {}
    normalized_caps_by_id: dict[str, tuple[str, ...]] = {}
    providers_by_capability: dict[str, list[tuple[int, Subtask]]] = {}

    for index, subtask in enumerate(subtask_list):
        if subtask.id in by_id:
            raise CapabilityDependencyError("Duplicate dependency task identity")
        by_id[subtask.id] = subtask
        caps = tuple(dict.fromkeys(
            _normalize_capability_name(cap, "subtask required_capability")
            for cap in subtask.required_capabilities
        ))
        normalized_caps_by_id[subtask.id] = caps
        for cap in caps:
            providers_by_capability.setdefault(cap, []).append((index, subtask))

    updated: list[Subtask] = []
    injections: list[CapabilityDependencyInjection] = []

    for subtask in subtask_list:
        subtask_caps = normalized_caps_by_id[subtask.id]
        subtask_cap_set = set(subtask_caps)
        dep_ids = list(subtask.depends_on)
        dep_set = set(dep_ids)
        subtask_injections: list[CapabilityDependencyInjection] = []

        for down_cap in subtask_caps:
            prereqs = normalized_deps.get(down_cap, ())
            for req_cap in prereqs:
                if req_cap in completed or req_cap in subtask_cap_set:
                    continue
                if any(
                    dep_id in normalized_caps_by_id and req_cap in normalized_caps_by_id[dep_id]
                    for dep_id in dep_set
                ):
                    continue
                upstream = [
                    (u_index, u_subtask)
                    for u_index, u_subtask in providers_by_capability.get(req_cap, ())
                    if u_subtask.id != subtask.id
                ]
                if not upstream:
                    raise CapabilityDependencyError(
                        f"Plan rejected (fail-closed): subtask '{subtask.id}' requires capability "
                        f"'{down_cap}', which depends on prerequisite capability '{req_cap}', "
                        f"but no upstream subtask or prior completed output provides '{req_cap}'.",
                    )
                added_ids: list[str] = []
                added_indexes: list[int] = []
                for u_index, u_subtask in upstream:
                    if u_subtask.id not in dep_set:
                        dep_ids.append(u_subtask.id)
                        dep_set.add(u_subtask.id)
                        added_ids.append(u_subtask.id)
                        added_indexes.append(u_index)
                if added_ids:
                    record = CapabilityDependencyInjection(
                        subtask_id=subtask.id,
                        manager_id=subtask.manager_id,
                        downstream_capability=down_cap,
                        required_capability=req_cap,
                        injected_dependency_ids=tuple(added_ids),
                        injected_dependency_indexes=tuple(added_indexes),
                    )
                    subtask_injections.append(record)
                    injections.append(record)

        if subtask_injections:
            metadata = deepcopy(subtask.metadata)
            existing = list(metadata.get("auto_injected_dependencies", ()))
            existing.extend(
                {
                    "downstream_capability": item.downstream_capability,
                    "required_capability": item.required_capability,
                    "injected_dependency_ids": list(item.injected_dependency_ids),
                    "injected_dependency_indexes": list(item.injected_dependency_indexes),
                }
                for item in subtask_injections
            )
            metadata["auto_injected_dependencies"] = existing
            updated.append(replace(subtask, depends_on=tuple(dep_ids), metadata=metadata))
        else:
            updated.append(subtask)

    try:
        ordered_subtasks(tuple(updated))
    except ValueError as error:
        raise CapabilityDependencyError(
            f"Plan rejected (fail-closed) after enforcing capability dependencies: {error}",
        ) from None

    return tuple(updated), tuple(injections)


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
    from agenttree.orchestration.models import (
        DelegationPlan, ManagerExecution, SpecialistExecution,
        ExecutionStatus, TaskExecutionResult, SubtaskReviewOutcome, ManagerReviewStatus,
    )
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
            if subtask.id in targets:
                resolved = engine._revision_subtask(
                    resolved, manager.id, 0, task.metadata["final_revision"]["feedback"],
                    selected_executions(prior[subtask.id]),
                )
            else:
                changed_parents = sorted(changed.intersection(subtask.depends_on))
                recompute_feedback = (
                    f"Upstream dependency output changed ({', '.join(changed_parents)}). "
                    "Recompute this subtask cleanly from the updated dependency_outputs."
                )
                resolved = engine._revision_subtask(
                    resolved, manager.id, 0, recompute_feedback,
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
