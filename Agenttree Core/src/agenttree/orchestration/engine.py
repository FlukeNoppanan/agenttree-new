"""Deterministic orchestration planning foundation."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
import re
from typing import Any, Callable


from agenttree.agents import ManagerAgent, RootAgent, SpecialistAgent
from agenttree.core import (
    BaseFinalReviewer,
    BaseManagerReviewer,
    BaseSpecialistExecutor,
    BaseTaskDecomposer,
    BaseTaskTriage,
)
from agenttree.exceptions import DecisionOutputError
from agenttree.core.routing import routine_request
from agenttree.models import (
    AgentResult,
    ExecutionEvent,
    ExecutionTrace,
    ReviewDecision,
    ReviewResult,
    Subtask,
    Task,
    TriageResult,
)
from agenttree.orchestration.models import (
    DelegationPlan,
    DelegationStatus,
    ExecutionStatus,
    FinalResult,
    FinalRevisionRecord,
    FinalStatus,
    ManagerDelegation,
    ManagerExecution,
    ManagerReviewResult,
    ManagerReviewStatus,
    OrchestrationEventType,
    OrchestrationPlan,
    OrchestrationStatus,
    SpecialistAssignment,
    SpecialistExecution,
    SubtaskReviewOutcome,
    TaskExecutionResult,
    TaskManagerReviewResult,
    RevisionRecord,
)
from agenttree.registry import CapabilityRegistry
from agenttree.core.candidates import (
    RECOVERABLE_QUALITY_ERRORS, choose_round, coverage, evidence_rank, fingerprint, result_fingerprint,
    selected_executions, selection_evidence, standalone_output, usable_executions,
)


def _journal_action(part: str, kind: str, identity: Any, action: Callable[[], Any],
                    agent_id: str | None = None) -> Any:
    from agenttree.core.operation_journal import current_journal
    from agenttree.core.artifacts import _active_artifact_producer, _active_artifact_operation
    role = ("specialist" if kind.startswith("specialist.") else
            "manager" if kind.startswith("manager.") else "root")
    producer_token = _active_artifact_producer.set((role, agent_id))
    operation_token = _active_artifact_operation.set(part)
    journal = current_journal()
    try:
        if journal is None:
            return action()
        return journal.run(journal.child_key(part), kind, identity, action,
                           agent_id=agent_id)
    finally:
        _active_artifact_operation.reset(operation_token)
        _active_artifact_producer.reset(producer_token)


class OrchestrationEngine:
    """Run triage and discover matching managers without executing agents.

    Dependencies are supplied by the host application. Manager discovery uses
    ANY-capability matching by default; ``manager_match_all=True`` requires each
    selected manager to advertise every required capability.
    """

    def __init__(
        self,
        *,
        triage: BaseTaskTriage,
        registry: CapabilityRegistry,
        manager_match_all: bool = False,
        routing_policy: str = "all",
        capability_dependencies: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        if not isinstance(triage, BaseTaskTriage):
            raise TypeError("triage must be a BaseTaskTriage")
        if not isinstance(registry, CapabilityRegistry):
            raise TypeError("registry must be a CapabilityRegistry")
        if not isinstance(manager_match_all, bool):
            raise TypeError("manager_match_all must be a bool")
        if routing_policy not in {"minimal", "all"}:
            raise ValueError("routing_policy must be minimal or all")
        from agenttree.core.dependencies import normalize_capability_dependencies
        self._routing_policy = routing_policy
        self._triage = triage
        self._registry = registry
        self._manager_match_all = manager_match_all
        self._capability_dependencies = normalize_capability_dependencies(
            capability_dependencies,
        )

    @property
    def triage(self) -> BaseTaskTriage:
        """Return the injected task triage implementation."""
        return self._triage

    @property
    def registry(self) -> CapabilityRegistry:
        """Return the injected capability registry."""
        return self._registry

    @property
    def manager_match_all(self) -> bool:
        """Return whether manager discovery requires all capabilities."""
        return self._manager_match_all

    @property
    def capability_dependencies(self) -> Mapping[str, tuple[str, ...]]:
        """Return immutable normalized capability-level dependency rules."""
        return self._capability_dependencies

    def _apply_capability_dependencies(
        self,
        delegations: tuple[ManagerDelegation, ...],
        task: Task,
        trace: ExecutionTrace,
    ) -> tuple[ManagerDelegation, ...]:
        if not self._capability_dependencies or not delegations:
            return delegations
        from agenttree.core.dependencies import (
            CapabilityDependencyError,
            enforce_capability_dependencies,
        )
        all_subtasks = tuple(
            subtask
            for manager_delegation in delegations
            for subtask in manager_delegation.subtasks
        )
        if not all_subtasks:
            return delegations
        completed = task.metadata.get("completed_capabilities", ())
        try:
            enforced, injections = enforce_capability_dependencies(
                all_subtasks,
                self._capability_dependencies,
                completed_capabilities=completed,
            )
        except CapabilityDependencyError as error:
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.CAPABILITY_DEPENDENCY_VIOLATED.value,
                task_id=task.id,
                message=str(error),
                metadata={
                    "capability_dependencies": {
                        key: list(values)
                        for key, values in self._capability_dependencies.items()
                    },
                },
            ))
            raise

        if not injections:
            return delegations

        by_id = {subtask.id: subtask for subtask in enforced}
        updated_delegations = tuple(
            replace(
                manager_delegation,
                subtasks=tuple(by_id[subtask.id] for subtask in manager_delegation.subtasks),
            )
            for manager_delegation in delegations
        )
        for record in injections:
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.CAPABILITY_DEPENDENCY_INJECTED.value,
                task_id=task.id,
                actor_id=record.manager_id,
                message=(
                    f"Auto-injected prerequisite dependency for capability "
                    f"'{record.downstream_capability}' <- '{record.required_capability}'"
                ),
                metadata={
                    "subtask_id": record.subtask_id,
                    "manager_id": record.manager_id,
                    "downstream_capability": record.downstream_capability,
                    "required_capability": record.required_capability,
                    "injected_dependency_ids": record.injected_dependency_ids,
                    "injected_dependency_indexes": record.injected_dependency_indexes,
                },
            ))
        return updated_delegations

    def orchestrate(self, task: Task) -> OrchestrationPlan:
        """Triage ``task``, discover managers, and return a traced plan."""
        if not isinstance(task, Task):
            raise TypeError("task must be a Task")

        trace = ExecutionTrace(task_id=task.id)
        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.STARTED.value,
            task_id=task.id,
            message="Orchestration planning started",
        ))

        available_manager_capabilities = self._available_capabilities(
            ManagerAgent,
        )
        triage_result = self._triage.triage_with_candidates(
            task, available_manager_capabilities,
            [{"id": agent.id, "name": agent.name, "description": agent.description,
              "capabilities": agent.capabilities} for agent in self._registry.agents if isinstance(agent, ManagerAgent)],
        )
        self._validate_triage_result(task, triage_result)
        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.TRIAGE_COMPLETED.value,
            task_id=task.id,
            message="Task triage completed",
            metadata={
                "available_manager_capabilities": available_manager_capabilities,
                "required_capabilities": triage_result.required_capabilities,
            },
        ))

        managers = self._registry.find_by_capabilities(
            triage_result.required_capabilities,
            match_all=self._manager_match_all,
            agent_type=ManagerAgent,
        )
        from agenttree.core.routing import select_cover
        preferred = triage_result.metadata.get("preferred_manager_ids", [])
        managers = sorted(managers, key=lambda agent: preferred.index(agent.id) if agent.id in preferred else len(preferred))
        managers = select_cover(managers, triage_result.required_capabilities, self._routing_policy)
        required_ids = set(triage_result.metadata.get("required_manager_ids", ()))
        if task.metadata.get("reviewed_delivery_route") is True and required_ids:
            selected = {agent.id for agent in managers}
            managers = (*managers, *(agent for agent in self._registry.agents if isinstance(agent, ManagerAgent)
                                     and agent.id in required_ids - selected))
        if (
            not managers
            and task.metadata.get("disable_manager_fallback") is not True
            and (
                task.metadata.get("reviewed_delivery_route") is True
                or bool(task.metadata.get("chat_session_id"))
            )
        ):
            candidates = (
                [agent for agent in self._registry.agents if isinstance(agent, ManagerAgent) and agent.specialists]
                or [agent for agent in self._registry.agents if isinstance(agent, ManagerAgent)]
            )
            fallback_manager = (
                self._fuzzy_fallback_agent(
                    candidates,
                    triage_result.required_capabilities,
                    task.objective,
                )
                or (candidates[0] if candidates else None)
            )
            if fallback_manager is not None:
                managers = (fallback_manager,)
                trace.append(ExecutionEvent(
                    event_type="orchestration.manager_fallback",
                    task_id=task.id,
                    actor_id=fallback_manager.id,
                    message="Fell back to closest registered manager for requested capabilities",
                    metadata={
                        "manager_id": fallback_manager.id,
                        "requested_capabilities": triage_result.required_capabilities,
                        "empty_triage_capabilities": not bool(triage_result.required_capabilities),
                    },
                ))
        if task.execution_mode.value == "deep" and routine_request(task.objective):
            eligible = [agent for agent in (managers or self._registry.agents)
                        if isinstance(agent, ManagerAgent) and agent.specialists]
            managers = eligible[:1]
        manager_ids = tuple(manager.id for manager in managers)
        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.MANAGER_DISCOVERY_COMPLETED.value,
            task_id=task.id,
            message="Manager discovery completed",
            metadata={"selected_manager_ids": manager_ids},
        ))

        status = (
            OrchestrationStatus.READY
            if manager_ids
            else OrchestrationStatus.NO_MANAGER
        )
        if status is OrchestrationStatus.NO_MANAGER:
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.NO_MANAGER.value,
                task_id=task.id,
                message="No matching manager was found",
                metadata={
                    "required_capabilities": triage_result.required_capabilities,
                },
            ))

        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.PLANNING_COMPLETED.value,
            task_id=task.id,
            message="Orchestration planning completed",
            metadata={"status": status.value},
        ))
        return OrchestrationPlan(
            task_id=task.id,
            objective=triage_result.objective,
            required_capabilities=triage_result.required_capabilities,
            selected_manager_ids=manager_ids,
            status=status,
            trace=trace,
            triage_result=triage_result,
        )

    def delegate(
        self,
        plan: OrchestrationPlan,
        task: Task,
        *,
        decomposer: BaseTaskDecomposer,
        specialist_match_all: bool = False,
    ) -> DelegationPlan:
        """Decompose selected-manager work and discover owned specialists.

        Specialist matching uses ANY required capability by default. Registry
        order is retained, then results are restricted to specialists registered
        under each manager. No agent or provider is executed.
        """
        self._validate_delegation_inputs(
            plan, task, decomposer, specialist_match_all,
        )
        triage_result = plan.triage_result or TriageResult(
            task_id=plan.task_id,
            objective=plan.objective,
            required_capabilities=plan.required_capabilities,
        )
        manager_delegations: list[ManagerDelegation] = []
        seen_subtask_ids: set[str] = set()

        for manager_id in dict.fromkeys(plan.selected_manager_ids):
            manager = self._get_selected_manager(manager_id)
            owned_specialist_ids = {
                specialist.id for specialist in manager.specialists
            }
            available_specialist_capabilities = self._available_capabilities(
                SpecialistAgent,
                eligible_ids=owned_specialist_ids,
            )
            plan.trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.MANAGER_DELEGATION_STARTED.value,
                task_id=task.id,
                actor_id=manager.id,
                message="Manager delegation started",
                metadata={
                    "manager_id": manager.id,
                    "available_specialist_capabilities": (
                        available_specialist_capabilities
                    ),
                },
            ))
            decompose_task = (
                replace(
                    task,
                    metadata={
                        **task.metadata,
                        "capability_dependencies": {
                            key: list(values)
                            for key, values in self._capability_dependencies.items()
                        },
                    },
                )
                if self._capability_dependencies
                else task
            )
            subtasks = _journal_action(
                f"manager:{manager.id}:decompose", "manager.decompose",
                (task.id, manager.id, triage_result, available_specialist_capabilities),
                lambda: decomposer.decompose_with_candidates(
                    decompose_task, manager, triage_result, available_specialist_capabilities,
                    [{"id": item.id, "name": item.name, "description": item.description,
                      "capabilities": item.capabilities} for item in manager.specialists]),
                manager.id)
            if task.execution_mode.value == "deep" and routine_request(task.objective) and manager.specialists:
                # Keep the Manager's planning call. A greeting needs one
                # meaningful contribution from the selected hierarchy.
                if not subtasks or not subtasks[0].required_capabilities:
                    specialist = manager.specialists[0]
                    subtasks = (Subtask(parent_task_id=task.id, manager_id=manager.id,
                                        objective=task.objective,
                                        required_capabilities=specialist.capabilities[:1],
                                        metadata={"preferred_specialist_id": specialist.id}),)
                else:
                    subtasks = (replace(subtasks[0], depends_on=()),)
            if (
                not subtasks
                and (
                    task.metadata.get("reviewed_delivery_route") is True
                    or bool(task.metadata.get("chat_session_id"))
                )
                and manager.specialists
            ):
                fallback_spec = self._fuzzy_fallback_agent(
                    manager.specialists,
                    triage_result.required_capabilities,
                    task.objective,
                ) or manager.specialists[0]
                fallback_caps = fallback_spec.capabilities[:1] or available_specialist_capabilities[:1]
                subtasks = (Subtask(
                    parent_task_id=task.id,
                    manager_id=manager.id,
                    objective=task.objective,
                    required_capabilities=fallback_caps,
                    metadata={"preferred_specialist_id": fallback_spec.id, "delegation_fallback": True},
                ),)
                plan.trace.append(ExecutionEvent(
                    event_type="orchestration.delegation_fallback",
                    task_id=task.id,
                    actor_id=manager.id,
                    message="Synthesized fallback subtask for manager with owned specialists",
                    metadata={"manager_id": manager.id, "specialist_id": fallback_spec.id},
                ))
            self._validate_subtasks(task, manager, subtasks, seen_subtask_ids)
            assignments: list[SpecialistAssignment] = []

            for subtask in subtasks:
                plan.trace.append(ExecutionEvent(
                    event_type=OrchestrationEventType.SUBTASK_CREATED.value,
                    task_id=task.id,
                    actor_id=manager.id,
                    message="Subtask created",
                    metadata={
                        "subtask_id": subtask.id,
                        "available_specialist_capabilities": (
                            available_specialist_capabilities
                        ),
                        "required_capabilities": subtask.required_capabilities,
                    },
                ))
                specialists = self._find_owned_specialists(
                    manager, subtask, specialist_match_all,
                )
                if (
                    not specialists
                    and (
                        task.metadata.get("reviewed_delivery_route") is True
                        or bool(task.metadata.get("chat_session_id"))
                    )
                    and manager.specialists
                ):
                    fallback_spec = self._fuzzy_fallback_agent(
                        manager.specialists,
                        subtask.required_capabilities,
                        subtask.objective,
                    ) or manager.specialists[0]
                    specialists = (fallback_spec,)
                    plan.trace.append(ExecutionEvent(
                        event_type="orchestration.specialist_fallback",
                        task_id=task.id,
                        actor_id=manager.id,
                        message="Matched closest owned specialist after exact capability lookup returned none",
                        metadata={
                            "subtask_id": subtask.id,
                            "specialist_id": fallback_spec.id,
                            "requested_capabilities": subtask.required_capabilities,
                        },
                    ))
                from agenttree.core.routing import select_cover
                target = subtask.metadata.get("preferred_specialist_id")
                if target is not None and target not in {item.id for item in specialists}:
                    raise ValueError("Preferred Specialist must be eligible and owned")
                specialists = sorted(specialists, key=lambda item: item.id != target)
                if task.execution_mode.value == "deep" and routine_request(task.objective):
                    specialists = specialists[:1] if specialists else tuple(manager.specialists[:1])
                else:
                    specialists = select_cover(specialists, subtask.required_capabilities, self._routing_policy)
                specialist_ids = tuple(item.id for item in specialists)
                assignment_status = (
                    DelegationStatus.READY
                    if specialist_ids
                    else DelegationStatus.NO_SPECIALIST
                )
                assignments.append(SpecialistAssignment(
                    subtask_id=subtask.id,
                    specialist_ids=specialist_ids,
                    status=assignment_status,
                ))
                plan.trace.append(ExecutionEvent(
                    event_type=(
                        OrchestrationEventType.SPECIALIST_DISCOVERY_COMPLETED.value
                    ),
                    task_id=task.id,
                    actor_id=manager.id,
                    message="Specialist discovery completed",
                    metadata={
                        "subtask_id": subtask.id,
                        "specialist_ids": specialist_ids,
                        "available_specialist_capabilities": (
                            available_specialist_capabilities
                        ),
                        "requested_capabilities": subtask.required_capabilities,
                    },
                ))
                if assignment_status is DelegationStatus.NO_SPECIALIST:
                    plan.trace.append(ExecutionEvent(
                        event_type=OrchestrationEventType.NO_SPECIALIST.value,
                        task_id=task.id,
                        actor_id=manager.id,
                        message="No eligible specialist was found",
                        metadata={"subtask_id": subtask.id},
                    ))

            manager_status = self._manager_delegation_status(assignments)
            delegation = ManagerDelegation(
                manager_id=manager.id,
                subtasks=subtasks,
                assignments=tuple(assignments),
                status=manager_status,
            )
            manager_delegations.append(delegation)
            plan.trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.MANAGER_DELEGATION_COMPLETED.value,
                task_id=task.id,
                actor_id=manager.id,
                message="Manager delegation completed",
                metadata={
                    "manager_id": manager.id,
                    "status": manager_status.value,
                },
            ))

        delegations = self._apply_capability_dependencies(
            tuple(manager_delegations), task, plan.trace,
        )
        return DelegationPlan(
            task_id=task.id,
            manager_delegations=delegations,
            status=self._overall_delegation_status(delegations),
            trace=plan.trace,
        )

    def execute(self, delegation, task, *, executor, reviewer=None, max_revisions=2, time_budget=None):
        self._validate_execution_inputs(delegation, task, executor)
        if self._capability_dependencies:
            trace = delegation.trace.clone()
            enforced = self._apply_capability_dependencies(
                delegation.manager_delegations, task, trace,
            )
            if enforced != delegation.manager_delegations:
                delegation = replace(delegation, manager_delegations=enforced, trace=trace)
        if time_budget or any(subtask.depends_on for manager in delegation.manager_delegations for subtask in manager.subtasks):
            from agenttree.core.dependencies import execute_dependencies
            return execute_dependencies(self, delegation, task, executor, reviewer, max_revisions, time_budget=time_budget)
        return self._execute_assignments(delegation, task, executor=executor)

    def _execute_assignments(
        self,
        delegation: DelegationPlan,
        task: Task,
        *,
        executor: BaseSpecialistExecutor,
    ) -> TaskExecutionResult:
        """Sequentially execute assigned specialists and aggregate outcomes."""
        self._validate_execution_inputs(delegation, task, executor)
        trace = delegation.trace.clone()
        root_round = task.metadata.get("final_revision", {}).get("revision_number", 0)
        scope = f"root-round:{root_round}:" if root_round else ""
        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.EXECUTION_STARTED.value,
            task_id=task.id,
            message="Specialist execution started",
        ))
        manager_executions: list[ManagerExecution] = []

        for manager_delegation in delegation.manager_delegations:
            manager = self._get_selected_manager(manager_delegation.manager_id)
            subtasks = self._validate_manager_execution_input(
                task, manager_delegation,
            )
            executions: list[SpecialistExecution] = []
            owned_ids = {specialist.id for specialist in manager.specialists}

            for assignment in manager_delegation.assignments:
                subtask = subtasks[assignment.subtask_id]
                if assignment.status is DelegationStatus.NO_SPECIALIST:
                    if assignment.specialist_ids:
                        raise ValueError(
                            "NO_SPECIALIST assignments cannot contain specialist IDs",
                        )
                    executions.append(SpecialistExecution(
                        subtask_id=subtask.id,
                        specialist_id=None,
                        status=ExecutionStatus.SKIPPED,
                    ))
                    trace.append(ExecutionEvent(
                        event_type=OrchestrationEventType.ASSIGNMENT_SKIPPED.value,
                        task_id=task.id,
                        actor_id=manager.id,
                        message="Assignment skipped because no specialist was selected",
                        metadata={"subtask_id": subtask.id},
                    ))
                    continue
                if not assignment.specialist_ids:
                    raise ValueError(
                        "Executable assignments must contain specialist IDs",
                    )

                for specialist_id in assignment.specialist_ids:
                    specialist = self._get_assigned_specialist(
                        specialist_id, owned_ids, manager.id,
                    )
                    trace.append(ExecutionEvent(
                        event_type=(
                            OrchestrationEventType.SPECIALIST_EXECUTION_STARTED.value
                        ),
                        task_id=task.id,
                        actor_id=specialist.id,
                        message="Specialist execution started",
                        metadata={
                            "manager_id": manager.id,
                            "subtask_id": subtask.id,
                        },
                    ))
                    agent_result = _journal_action(
                        f"{scope}manager:{manager.id}:subtask:{subtask.id}:specialist:{specialist.id}",
                        "specialist.generate", (task.id, subtask, specialist.id),
                        lambda: executor.execute(task, subtask, specialist), specialist.id)
                    self._validate_agent_result(specialist.id, agent_result)
                    execution_status = (
                        ExecutionStatus.COMPLETED
                        if agent_result.success
                        else ExecutionStatus.FAILED
                    )
                    executions.append(SpecialistExecution(
                        subtask_id=subtask.id,
                        specialist_id=specialist.id,
                        status=execution_status,
                        agent_result=agent_result,
                    ))
                    event_type = (
                        OrchestrationEventType.SPECIALIST_EXECUTION_COMPLETED
                        if agent_result.success
                        else OrchestrationEventType.SPECIALIST_EXECUTION_FAILED
                    )
                    trace.append(ExecutionEvent(
                        event_type=event_type.value,
                        task_id=task.id,
                        actor_id=specialist.id,
                        message=(
                            "Specialist execution completed"
                            if agent_result.success
                            else "Specialist execution failed"
                        ),
                        metadata={
                            "manager_id": manager.id,
                            "subtask_id": subtask.id,
                            "error": agent_result.error,
                        },
                    ))

            manager_executions.append(ManagerExecution(
                manager_id=manager.id,
                specialist_executions=tuple(executions),
                status=self._execution_status(executions),
            ))

        manager_results = tuple(manager_executions)
        overall_status = self._manager_execution_status(manager_results)
        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.EXECUTION_COMPLETED.value,
            task_id=task.id,
            message="Specialist execution phase completed",
            metadata={"status": overall_status.value},
        ))
        return TaskExecutionResult(
            task_id=task.id,
            manager_executions=manager_results,
            status=overall_status,
            trace=trace,
            delegation=delegation,
        )

    def review(
        self,
        execution: TaskExecutionResult,
        task: Task,
        *,
        reviewer: BaseManagerReviewer,
        executor: BaseSpecialistExecutor,
        max_revisions: int = 2,
    ) -> TaskManagerReviewResult:
        """Review specialist results and coordinate bounded revision rounds.

        The initial execution is revision zero. ``max_revisions`` is the number
        of feedback-driven re-execution rounds permitted for each subtask.
        """
        delegation = self._validate_review_inputs(
            execution, task, reviewer, executor, max_revisions,
        )
        if "dependency_reviews" in execution.metadata:
            from agenttree.core.dependencies import dependency_review_result
            return dependency_review_result(self, execution)
        if any(item.depends_on for manager in delegation.manager_delegations for item in manager.subtasks):
            # Root reconsideration recomputes predecessors and descendants in order.
            revision = task.metadata.get("final_revision", {}).get("revision_number", 0)
            fresh = _journal_action(f"dependency_reconsider:{revision}", "root.dependency_reconsider",
                (task.id, task.metadata, delegation),
                lambda: self.execute(delegation, task, executor=executor, reviewer=reviewer, max_revisions=max_revisions))
            from agenttree.core.dependencies import dependency_review_result
            trace = execution.trace.clone()
            for event in fresh.trace.events[delegation.trace.event_count:]:
                trace.append(event)
            return dependency_review_result(self, replace(fresh, trace=trace))
        trace = execution.trace.clone()
        delegations = {
            item.manager_id: item for item in delegation.manager_delegations
        }
        manager_results: list[ManagerReviewResult] = []

        for manager_execution in execution.manager_executions:
            manager = self._get_selected_manager(manager_execution.manager_id)
            try:
                manager_delegation = delegations[manager.id]
            except KeyError as error:
                raise ValueError(
                    f"No delegation for executed manager: {manager.id}",
                ) from error
            subtask_by_id = {
                subtask.id: subtask for subtask in manager_delegation.subtasks
            }
            assignment_by_id = {
                assignment.subtask_id: assignment
                for assignment in manager_delegation.assignments
            }
            initial_by_subtask: dict[str, list[SpecialistExecution]] = {
                subtask.id: [] for subtask in manager_delegation.subtasks
            }
            for specialist_execution in manager_execution.specialist_executions:
                try:
                    initial_by_subtask[specialist_execution.subtask_id].append(
                        specialist_execution,
                    )
                except KeyError as error:
                    raise ValueError(
                        "Execution contains an unknown Subtask id",
                    ) from error

            outcomes: list[SubtaskReviewOutcome] = []
            for subtask in manager_delegation.subtasks:
                assignment = assignment_by_id[subtask.id]
                initial_executions = tuple(initial_by_subtask[subtask.id])
                outcomes.append(self._review_subtask(
                    task=task,
                    subtask=subtask_by_id[subtask.id],
                    manager=manager,
                    initial_executions=initial_executions,
                    specialist_ids=assignment.specialist_ids,
                    reviewer=reviewer,
                    executor=executor,
                    max_revisions=max_revisions,
                    trace=trace,
                    peer_executions=tuple(
                        item for item in manager_execution.specialist_executions
                        if item.subtask_id != subtask.id and
                        set(subtask.required_capabilities) & set(subtask_by_id[item.subtask_id].required_capabilities)
                    ),
                ))

            outcome_tuple = tuple(outcomes)
            manager_status = self._review_aggregate_status(
                tuple(item.status for item in outcome_tuple),
            )
            manager_results.append(ManagerReviewResult(
                manager_id=manager.id,
                subtask_outcomes=outcome_tuple,
                status=manager_status,
            ))
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.MANAGER_REVIEW_COMPLETED.value,
                task_id=task.id,
                actor_id=manager.id,
                message="Manager review completed",
                metadata={"status": manager_status.value},
            ))

        results = tuple(manager_results)
        return TaskManagerReviewResult(
            task_id=task.id,
            manager_results=results,
            status=self._review_aggregate_status(
                tuple(item.status for item in results),
            ),
            trace=trace,
            execution=execution,
        )

    def finalize(
        self,
        manager_review_result: TaskManagerReviewResult,
        task: Task,
        *,
        root_agent: RootAgent,
        final_reviewer: BaseFinalReviewer,
        manager_reviewer: BaseManagerReviewer,
        executor: BaseSpecialistExecutor,
        max_manager_revisions: int = 2,
        max_final_revisions: int = 1,
        on_candidate: Callable[[FinalResult], None] | None = None,
    ) -> FinalResult:
        """Improve candidate work within budget and select from completed rounds."""
        self._validate_finalization_inputs(
            manager_review_result=manager_review_result,
            task=task,
            root_agent=root_agent,
            final_reviewer=final_reviewer,
            manager_reviewer=manager_reviewer,
            executor=executor,
            max_manager_revisions=max_manager_revisions,
            max_final_revisions=max_final_revisions,
        )
        trace = manager_review_result.trace.clone()
        current = manager_review_result
        final_reviews: list[ReviewResult] = []
        revisions: list[FinalRevisionRecord] = []
        revision_count = 0

        candidates = []
        previous_rounds = [current]
        seen = set()
        stop_reason = "quality_target"
        while True:
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.FINAL_REVIEW_STARTED.value,
                task_id=task.id,
                actor_id=root_agent.id,
                metadata={"review_number": len(final_reviews) + 1},
            ))
            preferred = choose_round(candidates)
            comparison = selection_evidence(preferred, [
                item.agent_result.output
                for manager in previous_rounds[preferred].manager_results
                for outcome in manager.subtask_outcomes
                for item in selected_executions(outcome)
            ]) if preferred is not None else None
            context = replace(current, metadata={**current.metadata, "comparison_candidate": comparison,
                                                 "current_revision": revision_count}) if comparison else current
            try:
                final_review = _journal_action(
                    f"root:final_review:{len(final_reviews) + 1}", "root.final_review",
                    (task.id, root_agent.id, current.manager_results, comparison) if comparison else
                    (task.id, root_agent.id, current.manager_results),
                    lambda: final_reviewer.review(task, root_agent, context), root_agent.id)
            except RECOVERABLE_QUALITY_ERRORS as error:
                if not candidates:
                    if standalone_output(current) is None or isinstance(error, DecisionOutputError):
                        raise
                    candidates.append((revision_count, (coverage(current), 1), None))
                stop_reason = type(error).__name__
                break
            self._validate_final_review_result(root_agent.id, final_review)
            final_reviews.append(final_review)
            identity = result_fingerprint(current)
            repeated = identity in seen and len(final_reviews) > 1 and (
                final_review.feedback.strip().casefold() == final_reviews[-2].feedback.strip().casefold()
            )
            seen.add(identity)
            if coverage(current) and final_review.metadata.get("deliverable_usable") is not False:
                candidates.append((revision_count, (coverage(current), evidence_rank(final_review)), final_review))
            selected_so_far = choose_round(candidates)
            if on_candidate is not None and selected_so_far is not None:
                best = previous_rounds[selected_so_far]
                on_candidate(FinalResult(
                    task_id=task.id, root_agent_id=root_agent.id, success=True,
                    content=self._aggregate_final_content(best), status=FinalStatus.COMPLETED,
                    manager_results=best.manager_results, final_review=final_review,
                    final_reviews=tuple(final_reviews), revision_count=revision_count,
                    revisions=tuple(revisions), trace=trace.clone(),
                    metadata={"candidate_selection": {"selected_round": selected_so_far},
                              "initial_manager_results": previous_rounds[0].manager_results},
                ))
            if final_review.decision is ReviewDecision.PASS:
                trace.append(ExecutionEvent(
                    event_type=OrchestrationEventType.FINAL_REVIEW_PASSED.value,
                    task_id=task.id,
                    actor_id=root_agent.id,
                    message="Root final review passed",
                    metadata={"manager_review_status": current.status.value},
                ))
                break

            if final_review.decision is ReviewDecision.FAIL:
                stop_reason = "review_ended"
                trace.append(ExecutionEvent(
                    event_type=OrchestrationEventType.FINAL_REVIEW_FAILED.value,
                    task_id=task.id,
                    actor_id=root_agent.id,
                    message="Root final review failed",
                    metadata={"feedback": final_review.feedback},
                ))
                break

            trace.append(ExecutionEvent(
                event_type=(
                    OrchestrationEventType.FINAL_REVIEW_REVISION_REQUESTED.value
                ),
                task_id=task.id,
                actor_id=root_agent.id,
                message="Root final review requested manager reconsideration",
                metadata={
                    "feedback": final_review.feedback,
                    "requested_revision_number": revision_count + 1,
                    "manager_ids": tuple(
                        item.manager_id for item in current.manager_results
                    ),
                },
            ))
            if repeated and revision_count < max_final_revisions:
                stop_reason = "no_progress"
                break
            if revision_count >= max_final_revisions:
                stop_reason = "revision_budget"
                trace.append(ExecutionEvent(
                    event_type=(
                        OrchestrationEventType.FINAL_REVISION_LIMIT_REACHED.value
                    ),
                    task_id=task.id,
                    actor_id=root_agent.id,
                    message="Final-review revision limit reached",
                    metadata={"max_final_revisions": max_final_revisions},
                ))
                break

            targets = self._revision_targets(current, final_review)
            if not targets:
                stop_reason = "no_targeted_work"
                break
            revision_count += 1
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.FINAL_REVISION_STARTED.value,
                task_id=task.id,
                actor_id=root_agent.id,
                message="Manager reconsideration started",
                metadata={
                    "revision_number": revision_count,
                    "feedback": final_review.feedback,
                },
            ))
            revision_task = self._final_revision_task(
                task=task,
                root_agent_id=root_agent.id,
                revision_number=revision_count,
                feedback=final_review.feedback,
            )
            revision_execution = self._execution_from_manager_review(current)
            revision_task.metadata["final_revision"]["targets"] = tuple(sorted(targets))
            try:
                revised = self._reconsider(current, revision_execution, revision_task, targets,
                                           final_review.feedback, manager_reviewer, executor,
                                           max_manager_revisions)
            except RECOVERABLE_QUALITY_ERRORS as error:
                if not candidates:
                    raise
                stop_reason = type(error).__name__
                break
            for event in revised.trace.events[len(revision_execution.trace.events):]:
                trace.append(event)
            current = revised
            previous_rounds.append(current)
            revisions.append(FinalRevisionRecord(
                revision_number=revision_count,
                feedback=final_review.feedback,
                manager_review_result=current,
            ))
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.FINAL_REVISION_COMPLETED.value,
                task_id=task.id,
                actor_id=root_agent.id,
                message="Manager reconsideration completed",
                metadata={
                    "revision_number": revision_count,
                    "manager_review_status": current.status.value,
                },
            ))

        selected = choose_round(candidates)
        success = selected is not None
        status = FinalStatus.COMPLETED if success else FinalStatus.FAILED
        if selected is not None:
            current = previous_rounds[selected]
        content = self._aggregate_final_content(current)
        selection = {"selected_round": selected, "available_rounds": [item[0] for item in candidates],
                     "stop_reason": stop_reason,
                     "basis": "usable_coverage_review_evidence_then_established_candidate"}
        trace.append(ExecutionEvent(
            task_id=task.id, actor_id=root_agent.id, event_type="candidate.final.selected",
            metadata=selection,
        ))
        trace.append(ExecutionEvent(
            event_type=OrchestrationEventType.FINAL_RESULT_CREATED.value,
            task_id=task.id,
            actor_id=root_agent.id,
            message="Final result created",
            metadata={"status": status.value, "success": success},
        ))
        return FinalResult(
            task_id=task.id,
            root_agent_id=root_agent.id,
            success=success,
            content=content,
            status=status,
            manager_results=current.manager_results,
            final_review=final_reviews[-1] if final_reviews else ReviewResult(ReviewDecision.FAIL, root_agent.id),
            final_reviews=tuple(final_reviews),
            revision_count=revision_count,
            revisions=tuple(revisions),
            trace=trace,
            metadata={"candidate_selection": selection,
                      "initial_manager_results": manager_review_result.manager_results} if revisions else
                     {"candidate_selection": selection},
        )

    @staticmethod
    def _revision_targets(current, review):
        outcomes = [outcome for manager in current.manager_results for outcome in manager.subtask_outcomes]
        ids = {item.subtask_id for item in outcomes}
        requested = review.metadata.get("target_subtask_ids")
        targets = ids.intersection(value for value in requested if isinstance(value, str)) if isinstance(requested, (tuple, list)) else set()
        return targets or {item.subtask_id for item in outcomes if item.decision is not ReviewDecision.PASS} or (ids if len(ids) == 1 else set())

    def _reconsider(self, previous, execution, task, targets, feedback, reviewer, executor, max_revisions, *,
                    invalidate_on_change=False, time_budget=None):
        delegation = execution.delegation
        if time_budget or any(subtask.depends_on for manager in delegation.manager_delegations for subtask in manager.subtasks):
            from agenttree.core.dependencies import dependency_review_result, execute_dependencies
            fresh = execute_dependencies(self, replace(delegation, trace=execution.trace), task, executor,
                                         reviewer, max_revisions, previous=previous, invalidate_on_change=invalidate_on_change,
                                         time_budget=time_budget)
            return dependency_review_result(self, fresh)
        trace = execution.trace.clone()
        by_id = {item.manager_id: item for item in delegation.manager_delegations}
        groups = []
        for group in previous.manager_results:
            manager = self._get_selected_manager(group.manager_id)
            plan = by_id[manager.id]
            subtasks = {item.id: item for item in plan.subtasks}
            assignments = {item.subtask_id: item for item in plan.assignments}
            outcomes = []
            for outcome in group.subtask_outcomes:
                if outcome.subtask_id not in targets:
                    outcomes.append(outcome)
                    continue
                subtask = subtasks[outcome.subtask_id]
                specialist_ids = assignments[subtask.id].specialist_ids
                if not specialist_ids:
                    outcomes.append(outcome)
                    continue
                revised = self._revision_subtask(subtask, manager.id, 0, feedback, selected_executions(outcome))
                attempts = self._execute_revision(task=task, subtask=revised, manager=manager,
                                                  specialist_ids=specialist_ids, executor=executor, trace=trace)
                outcomes.append(self._review_subtask(
                    task=task, subtask=subtask, manager=manager, initial_executions=attempts,
                    specialist_ids=specialist_ids, reviewer=reviewer, executor=executor,
                    max_revisions=max_revisions, trace=trace,
                ))
            groups.append(replace(group, subtask_outcomes=tuple(outcomes),
                                  status=self._review_aggregate_status(tuple(item.status for item in outcomes))))
        return replace(previous, manager_results=tuple(groups), trace=trace,
                       status=self._review_aggregate_status(tuple(item.status for item in groups)))

    @staticmethod
    def _final_revision_task(
        *,
        task: Task,
        root_agent_id: str,
        revision_number: int,
        feedback: str,
    ) -> Task:
        metadata = deepcopy(task.metadata)
        metadata["final_revision"] = {
            "root_agent_id": root_agent_id,
            "revision_number": revision_number,
            "feedback": feedback[:4000],
        }
        return replace(
            task,
            context=deepcopy(task.context),
            metadata=metadata,
        )

    def _execution_from_manager_review(
        self,
        result: TaskManagerReviewResult,
    ) -> TaskExecutionResult:
        if result.execution is None or result.execution.delegation is None:
            raise ValueError(
                "Manager review result cannot be revised without its execution context",
            )
        managers: list[ManagerExecution] = []
        for manager_result in result.manager_results:
            executions: list[SpecialistExecution] = []
            for outcome in manager_result.subtask_outcomes:
                latest = (
                    outcome.revisions[-1].executions
                    if outcome.revisions
                    else outcome.executions
                )
                executions.extend(latest)
            managers.append(ManagerExecution(
                manager_id=manager_result.manager_id,
                specialist_executions=tuple(executions),
                status=self._execution_status(executions),
            ))
        manager_tuple = tuple(managers)
        return TaskExecutionResult(
            task_id=result.task_id,
            manager_executions=manager_tuple,
            status=self._manager_execution_status(manager_tuple),
            trace=result.trace,
            delegation=result.execution.delegation,
        )

    @staticmethod
    def _aggregate_final_content(
        result: TaskManagerReviewResult,
    ) -> dict[str, object]:
        managers: list[dict[str, object]] = []
        for manager in result.manager_results:
            subtasks: list[dict[str, object]] = []
            for outcome in manager.subtask_outcomes:
                specialists: list[dict[str, object]] = []
                for execution in selected_executions(outcome):
                    agent_result = execution.agent_result
                    specialists.append({
                        "specialist_id": execution.specialist_id,
                        "success": True,
                        "output": deepcopy(agent_result.output),
                        "error": agent_result.error,
                        "metadata": deepcopy(agent_result.metadata),
                    })
                subtasks.append({
                    "subtask_id": outcome.subtask_id,
                    "status": outcome.status.value,
                    "decision": outcome.decision.value,
                    "feedback": outcome.feedback,
                    "manager_revision_count": outcome.revision_count,
                    "specialists": specialists,
                })
            managers.append({
                "manager_id": manager.manager_id,
                "status": manager.status.value,
                "subtasks": subtasks,
                **{key: manager.metadata[key] for key in ("manager_output", "synthesis_error") if key in manager.metadata},
            })
        return {"managers": managers}

    @staticmethod
    def _validate_finalization_inputs(
        *,
        manager_review_result: object,
        task: object,
        root_agent: object,
        final_reviewer: object,
        manager_reviewer: object,
        executor: object,
        max_manager_revisions: object,
        max_final_revisions: object,
    ) -> None:
        if not isinstance(manager_review_result, TaskManagerReviewResult):
            raise TypeError(
                "manager_review_result must be a TaskManagerReviewResult",
            )
        if not isinstance(task, Task):
            raise TypeError("task must be a Task")
        if (
            manager_review_result.task_id != task.id
            or manager_review_result.trace.task_id != task.id
        ):
            raise ValueError("Manager review and trace must match the input Task id")
        if not isinstance(root_agent, RootAgent):
            raise TypeError("root_agent must be a RootAgent")
        if not isinstance(final_reviewer, BaseFinalReviewer):
            raise TypeError("final_reviewer must be a BaseFinalReviewer")
        if not isinstance(manager_reviewer, BaseManagerReviewer):
            raise TypeError("manager_reviewer must be a BaseManagerReviewer")
        if not isinstance(executor, BaseSpecialistExecutor):
            raise TypeError("executor must be a BaseSpecialistExecutor")
        for name, value in (
            ("max_manager_revisions", max_manager_revisions),
            ("max_final_revisions", max_final_revisions),
        ):
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or value < 0
            ):
                raise ValueError(f"{name} must be a non-negative integer")

    @staticmethod
    def _validate_final_review_result(
        root_agent_id: str,
        result: object,
    ) -> None:
        if not isinstance(result, ReviewResult):
            raise TypeError("final_reviewer must return a ReviewResult")
        if result.reviewer_id != root_agent_id:
            raise ValueError("ReviewResult reviewer_id must match the RootAgent id")
        if not isinstance(result.decision, ReviewDecision):
            raise TypeError("ReviewResult decision must be a ReviewDecision")

    def _review_subtask(
        self,
        *,
        task: Task,
        subtask: Subtask,
        manager: ManagerAgent,
        initial_executions: tuple[SpecialistExecution, ...],
        specialist_ids: tuple[str, ...],
        reviewer: BaseManagerReviewer,
        executor: BaseSpecialistExecutor,
        max_revisions: int,
        trace: ExecutionTrace,
        peer_executions: tuple[SpecialistExecution, ...] = (),
    ) -> SubtaskReviewOutcome:
        current_executions = initial_executions
        all_executions = list(initial_executions)
        reviews: list[ReviewResult] = []
        revisions: list[RevisionRecord] = []
        revision_count = 0
        candidates = []
        seen = set()
        stop_reason = "quality_target"
        root_round = task.metadata.get("final_revision", {}).get("revision_number", 0)
        scope = f"root-round:{root_round}:" if root_round else ""
        status = ManagerReviewStatus.FAILED

        while True:
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.MANAGER_REVIEW_STARTED.value,
                task_id=task.id,
                actor_id=manager.id,
                message="Manager review started",
                metadata={
                    "subtask_id": subtask.id,
                    "review_number": len(reviews) + 1,
                },
            ))
            comparison = selection_evidence(0, [
                item.agent_result.output for item in usable_executions(initial_executions)
            ]) if revision_count else None
            review_task = replace(task, metadata={**task.metadata, "comparison_candidate": comparison}) if comparison else task
            try:
                review_result = _journal_action(
                    f"{scope}manager:{manager.id}:subtask:{subtask.id}:review:{len(reviews) + 1}",
                    "manager.review", (task.id, subtask, manager.id, current_executions, comparison)
                    if comparison else (task.id, subtask, manager.id, current_executions),
                    lambda: reviewer.review(review_task, subtask, manager, current_executions), manager.id)
            except RECOVERABLE_QUALITY_ERRORS as error:
                if not candidates:
                    raise
                stop_reason = type(error).__name__
                break
            self._validate_review_result(manager.id, review_result)
            reviews.append(review_result)
            usable = usable_executions(current_executions)
            current_fingerprint = fingerprint(current_executions)
            repeated = current_fingerprint in seen
            seen.add(current_fingerprint)
            if usable and review_result.metadata.get("deliverable_usable") is not False:
                candidates.append((revision_count, (evidence_rank(review_result),), review_result))


            if review_result.decision is ReviewDecision.PASS:
                successful = sum(
                    execution.agent_result is not None and execution.agent_result.success
                    for execution in current_executions
                )
                status = (ManagerReviewStatus.PASSED if successful == len(current_executions)
                          and successful > 0 else ManagerReviewStatus.PARTIAL if successful
                          else ManagerReviewStatus.FAILED)
                trace.append(ExecutionEvent(
                    event_type=OrchestrationEventType.MANAGER_REVIEW_PASSED.value,
                    task_id=task.id,
                    actor_id=manager.id,
                    message="Manager review passed",
                    metadata={"subtask_id": subtask.id},
                ))
                break
            if review_result.decision is ReviewDecision.FAIL:
                status = ManagerReviewStatus.FAILED
                trace.append(ExecutionEvent(
                    event_type=OrchestrationEventType.MANAGER_REVIEW_FAILED.value,
                    task_id=task.id,
                    actor_id=manager.id,
                    message="Manager review failed",
                    metadata={
                        "subtask_id": subtask.id,
                        "feedback": review_result.feedback,
                    },
                ))
                break

            trace.append(ExecutionEvent(
                event_type=(
                    OrchestrationEventType.MANAGER_REVIEW_REVISION_REQUESTED.value
                ),
                task_id=task.id,
                actor_id=manager.id,
                message="Manager requested a revision",
                metadata={
                    "subtask_id": subtask.id,
                    "feedback": review_result.feedback,
                    "requested_revision_number": revision_count + 1,
                },
            ))
            if repeated and revision_count < max_revisions:
                status = ManagerReviewStatus.REVISION_LIMIT_REACHED
                stop_reason = "no_progress"
                break
            if revision_count >= max_revisions:
                stop_reason = "revision_budget"
                status = ManagerReviewStatus.REVISION_LIMIT_REACHED
                trace.append(ExecutionEvent(
                    event_type=OrchestrationEventType.REVISION_LIMIT_REACHED.value,
                    task_id=task.id,
                    actor_id=manager.id,
                    message="Revision limit reached",
                    metadata={
                        "subtask_id": subtask.id,
                        "max_revisions": max_revisions,
                    },
                ))
                break

            revision_count += 1
            revision_subtask = self._revision_subtask(
                subtask, manager.id, revision_count, review_result.feedback,
                current_executions, peer_executions,
            )
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.REVISION_STARTED.value,
                task_id=task.id,
                actor_id=manager.id,
                message="Revision execution started",
                metadata={
                    "subtask_id": subtask.id,
                    "revision_number": revision_count,
                    "specialist_ids": specialist_ids,
                },
            ))
            revision_executions = self._execute_revision(
                task=task,
                subtask=revision_subtask,
                manager=manager,
                specialist_ids=specialist_ids,
                executor=executor,
                trace=trace,
            )
            revision_status = self._execution_status(list(revision_executions))
            revisions.append(RevisionRecord(
                subtask_id=subtask.id,
                manager_id=manager.id,
                revision_number=revision_count,
                feedback=review_result.feedback,
                specialist_ids=specialist_ids,
                executions=revision_executions,
                status=revision_status,
            ))
            all_executions.extend(revision_executions)
            current_executions = revision_executions
            trace.append(ExecutionEvent(
                event_type=(
                    OrchestrationEventType.REVISION_EXECUTION_COMPLETED.value
                ),
                task_id=task.id,
                actor_id=manager.id,
                message="Revision execution completed",
                metadata={
                    "subtask_id": subtask.id,
                    "revision_number": revision_count,
                    "status": revision_status.value,
                },
            ))

        selected = choose_round(candidates)
        trace.append(ExecutionEvent(
            task_id=task.id, actor_id=manager.id, event_type="candidate.subtask.selected",
            metadata={"subtask_id": subtask.id, "selected_round": selected,
                      "available_rounds": [item[0] for item in candidates], "stop_reason": stop_reason},
        ))
        return SubtaskReviewOutcome(
            subtask_id=subtask.id,
            manager_id=manager.id,
            decision=reviews[-1].decision if reviews else ReviewDecision.FAIL,
            feedback=reviews[-1].feedback if reviews else "",
            revision_count=revision_count,
            executions=tuple(all_executions),
            reviews=tuple(reviews),
            revisions=tuple(revisions),
            status=status,
            metadata={"selected_round": selected, "selection_stop": stop_reason, "root_round": root_round},
        )

    def _execute_revision(
        self,
        *,
        task: Task,
        subtask: Subtask,
        manager: ManagerAgent,
        specialist_ids: tuple[str, ...],
        executor: BaseSpecialistExecutor,
        trace: ExecutionTrace,
    ) -> tuple[SpecialistExecution, ...]:
        owned_ids = {specialist.id for specialist in manager.specialists}
        executions: list[SpecialistExecution] = []
        root_round = task.metadata.get("final_revision", {}).get("revision_number", 0)
        scope = f"root-round:{root_round}:" if root_round else ""
        for specialist_id in specialist_ids:
            specialist = self._get_assigned_specialist(
                specialist_id, owned_ids, manager.id,
            )
            trace.append(ExecutionEvent(
                event_type=OrchestrationEventType.SPECIALIST_EXECUTION_STARTED.value,
                task_id=task.id,
                actor_id=specialist.id,
                message="Revision specialist execution started",
                metadata={"subtask_id": subtask.id},
            ))
            agent_result = _journal_action(
                f"{scope}subtask:{subtask.id}:revision:{subtask.metadata['revision']['revision_number']}:specialist:{specialist.id}",
                "specialist.revision", (task.id, subtask, specialist.id),
                lambda: executor.execute(task, subtask, specialist), specialist.id)
            self._validate_agent_result(specialist.id, agent_result)
            execution_status = (
                ExecutionStatus.COMPLETED
                if agent_result.success
                else ExecutionStatus.FAILED
            )
            executions.append(SpecialistExecution(
                subtask_id=subtask.id,
                specialist_id=specialist.id,
                status=execution_status,
                agent_result=agent_result,
                metadata={
                    "revision_number": subtask.metadata["revision"][
                        "revision_number"
                    ],
                },
            ))
            trace.append(ExecutionEvent(
                event_type=(
                    OrchestrationEventType.SPECIALIST_EXECUTION_COMPLETED.value
                    if agent_result.success
                    else OrchestrationEventType.SPECIALIST_EXECUTION_FAILED.value
                ),
                task_id=task.id,
                actor_id=specialist.id,
                message=(
                    "Revision specialist execution completed"
                    if agent_result.success
                    else "Revision specialist execution failed"
                ),
                metadata={
                    "subtask_id": subtask.id,
                    "revision_number": subtask.metadata["revision"][
                        "revision_number"
                    ],
                    "error": agent_result.error,
                },
            ))
        return tuple(executions)

    @staticmethod
    def _revision_subtask(
        subtask: Subtask,
        manager_id: str,
        revision_number: int,
        feedback: str,
        previous: tuple[SpecialistExecution, ...] = (),
        peers: tuple[SpecialistExecution, ...] = (),
    ) -> Subtask:
        metadata = deepcopy(subtask.metadata)
        metadata["revision"] = {
            "manager_id": manager_id,
            "revision_number": revision_number,
            "feedback": feedback[:4000],
            "previous_work": selection_evidence(revision_number - 1, [
                item.agent_result.output for item in usable_executions(previous)[:3]
            ]),
            "related_findings": [
                {"subtask_id": item.subtask_id, "specialist_id": item.specialist_id,
                 "evidence": selection_evidence(0, [item.agent_result.output], 800)}
                for item in usable_executions(peers)[:3]
            ],
            "approach": "Correct the specific findings and preserve useful work. If the previous approach failed, use a different method.",
        }
        return replace(subtask, metadata=metadata)

    @staticmethod
    def _validate_review_inputs(
        execution: object,
        task: object,
        reviewer: object,
        executor: object,
        max_revisions: object,
    ) -> DelegationPlan:
        if not isinstance(execution, TaskExecutionResult):
            raise TypeError("execution must be a TaskExecutionResult")
        if not isinstance(task, Task):
            raise TypeError("task must be a Task")
        if execution.task_id != task.id or execution.trace.task_id != task.id:
            raise ValueError("Execution and trace must match the input Task id")
        if execution.delegation is None:
            raise ValueError("Execution result does not contain its DelegationPlan")
        delegation = execution.delegation
        if delegation.task_id != task.id or delegation.trace.task_id != task.id:
            raise ValueError("Delegation and trace must match the input Task id")
        if not isinstance(reviewer, BaseManagerReviewer):
            raise TypeError("reviewer must be a BaseManagerReviewer")
        if not isinstance(executor, BaseSpecialistExecutor):
            raise TypeError("executor must be a BaseSpecialistExecutor")
        if (
            not isinstance(max_revisions, int)
            or isinstance(max_revisions, bool)
            or max_revisions < 0
        ):
            raise ValueError("max_revisions must be a non-negative integer")
        manager_ids = tuple(item.manager_id for item in execution.manager_executions)
        delegation_ids = tuple(
            item.manager_id for item in delegation.manager_delegations
        )
        if len(set(manager_ids)) != len(manager_ids):
            raise ValueError("Execution contains duplicate manager results")
        if len(set(delegation_ids)) != len(delegation_ids):
            raise ValueError("Delegation contains duplicate managers")
        if manager_ids != delegation_ids:
            raise ValueError("Execution managers must match delegation order")
        return delegation

    @staticmethod
    def _validate_review_result(manager_id: str, result: object) -> None:
        if not isinstance(result, ReviewResult):
            raise TypeError("reviewer must return a ReviewResult")
        if result.reviewer_id != manager_id:
            raise ValueError("ReviewResult reviewer_id must match the ManagerAgent id")
        if not isinstance(result.decision, ReviewDecision):
            raise TypeError("ReviewResult decision must be a ReviewDecision")

    @staticmethod
    def _review_aggregate_status(
        statuses: tuple[ManagerReviewStatus, ...],
    ) -> ManagerReviewStatus:
        if not statuses:
            return ManagerReviewStatus.SKIPPED
        unique = set(statuses)
        if len(unique) == 1:
            return statuses[0]
        return ManagerReviewStatus.PARTIAL

    def _get_assigned_specialist(
        self,
        specialist_id: str,
        owned_ids: set[str],
        manager_id: str,
    ) -> SpecialistAgent:
        try:
            specialist = self._registry.get(specialist_id)
        except KeyError as error:
            raise ValueError(
                f"Assigned specialist is no longer registered: {specialist_id}",
            ) from error
        if not isinstance(specialist, SpecialistAgent):
            raise TypeError(f"Assigned agent is not a SpecialistAgent: {specialist_id}")
        if specialist.id not in owned_ids:
            raise ValueError(
                f"Specialist {specialist_id} is not owned by manager {manager_id}",
            )
        return specialist

    @staticmethod
    def _validate_execution_inputs(
        delegation: object,
        task: object,
        executor: object,
    ) -> None:
        if not isinstance(delegation, DelegationPlan):
            raise TypeError("delegation must be a DelegationPlan")
        if not isinstance(task, Task):
            raise TypeError("task must be a Task")
        if delegation.task_id != task.id or delegation.trace.task_id != task.id:
            raise ValueError(
                "Delegation and trace task IDs must match the input Task id",
            )
        if not isinstance(executor, BaseSpecialistExecutor):
            raise TypeError("executor must be a BaseSpecialistExecutor")

    @staticmethod
    def _validate_manager_execution_input(
        task: Task,
        delegation: ManagerDelegation,
    ) -> dict[str, Subtask]:
        subtasks = {subtask.id: subtask for subtask in delegation.subtasks}
        if len(subtasks) != len(delegation.subtasks):
            raise ValueError("Manager delegation contains duplicate Subtask IDs")
        if any(
            subtask.parent_task_id != task.id
            or subtask.manager_id != delegation.manager_id
            for subtask in delegation.subtasks
        ):
            raise ValueError("Manager delegation contains incorrectly linked Subtasks")
        assignment_ids = tuple(
            assignment.subtask_id for assignment in delegation.assignments
        )
        if len(set(assignment_ids)) != len(assignment_ids):
            raise ValueError("Manager delegation contains duplicate assignments")
        if set(assignment_ids) != set(subtasks):
            raise ValueError("Every Subtask must have exactly one assignment")
        return subtasks

    @staticmethod
    def _validate_agent_result(
        specialist_id: str,
        result: object,
    ) -> None:
        if not isinstance(result, AgentResult):
            raise TypeError("executor must return an AgentResult")
        if result.agent_id != specialist_id:
            raise ValueError("AgentResult agent_id must match the SpecialistAgent id")

    @staticmethod
    def _execution_status(
        executions: list[SpecialistExecution],
    ) -> ExecutionStatus:
        if not executions:
            return ExecutionStatus.SKIPPED
        statuses = {execution.status for execution in executions}
        if statuses == {ExecutionStatus.COMPLETED}:
            return ExecutionStatus.COMPLETED
        if statuses == {ExecutionStatus.FAILED}:
            return ExecutionStatus.FAILED
        if statuses == {ExecutionStatus.SKIPPED}:
            return ExecutionStatus.SKIPPED
        return ExecutionStatus.PARTIAL

    @staticmethod
    def _manager_execution_status(
        managers: tuple[ManagerExecution, ...],
    ) -> ExecutionStatus:
        if not managers:
            return ExecutionStatus.SKIPPED
        statuses = {manager.status for manager in managers}
        if statuses == {ExecutionStatus.COMPLETED}:
            return ExecutionStatus.COMPLETED
        if statuses == {ExecutionStatus.FAILED}:
            return ExecutionStatus.FAILED
        if statuses == {ExecutionStatus.SKIPPED}:
            return ExecutionStatus.SKIPPED
        return ExecutionStatus.PARTIAL

    def _get_selected_manager(self, manager_id: str) -> ManagerAgent:
        try:
            manager = self._registry.get(manager_id)
        except KeyError as error:
            raise ValueError(
                f"Selected manager is no longer registered: {manager_id}",
            ) from error
        if not isinstance(manager, ManagerAgent):
            raise TypeError(f"Selected agent is not a ManagerAgent: {manager_id}")
        return manager

    def _available_capabilities(
        self,
        agent_type: type[ManagerAgent] | type[SpecialistAgent],
        *,
        eligible_ids: set[str] | None = None,
    ) -> tuple[str, ...]:
        """Return normalized registry choices in first-registration order."""
        return tuple(
            capability
            for capability, agents in self._registry.capability_index.items()
            if any(
                isinstance(agent, agent_type)
                and (eligible_ids is None or agent.id in eligible_ids)
                for agent in agents
            )
        )

    def _find_owned_specialists(
        self,
        manager: ManagerAgent,
        subtask: Subtask,
        match_all: bool,
    ) -> tuple[SpecialistAgent, ...]:
        compatible = self._registry.find_by_capabilities(
            subtask.required_capabilities,
            match_all=match_all,
            agent_type=SpecialistAgent,
        )
        owned_ids = {specialist.id for specialist in manager.specialists}
        return tuple(
            specialist
            for specialist in compatible
            if specialist.id in owned_ids
        )

    @staticmethod
    def _validate_delegation_inputs(
        plan: object,
        task: object,
        decomposer: object,
        specialist_match_all: object,
    ) -> None:
        if not isinstance(plan, OrchestrationPlan):
            raise TypeError("plan must be an OrchestrationPlan")
        if not isinstance(task, Task):
            raise TypeError("task must be a Task")
        if plan.task_id != task.id or plan.trace.task_id != task.id:
            raise ValueError("Plan and trace task IDs must match the input Task id")
        if plan.triage_result is not None and plan.triage_result.task_id != task.id:
            raise ValueError("Plan triage result must match the input Task id")
        if not isinstance(decomposer, BaseTaskDecomposer):
            raise TypeError("decomposer must be a BaseTaskDecomposer")
        if not isinstance(specialist_match_all, bool):
            raise TypeError("specialist_match_all must be a bool")

    @staticmethod
    def _validate_subtasks(
        task: Task,
        manager: ManagerAgent,
        subtasks: object,
        seen_ids: set[str],
    ) -> None:
        if not isinstance(subtasks, tuple) or any(
            not isinstance(subtask, Subtask) for subtask in subtasks
        ):
            raise TypeError("decomposer must return a tuple of Subtask instances")
        for subtask in subtasks:
            if subtask.parent_task_id != task.id:
                raise ValueError("Subtask parent_task_id must match the Task id")
            if subtask.manager_id != manager.id:
                raise ValueError("Subtask manager_id must match the selected manager")
            if subtask.id in seen_ids:
                raise ValueError(f"Duplicate Subtask id: {subtask.id}")
            seen_ids.add(subtask.id)

    @staticmethod
    def _manager_delegation_status(
        assignments: list[SpecialistAssignment],
    ) -> DelegationStatus:
        if not assignments:
            return DelegationStatus.NO_SUBTASKS
        ready_count = sum(
            assignment.status is DelegationStatus.READY
            for assignment in assignments
        )
        if ready_count == len(assignments):
            return DelegationStatus.READY
        if ready_count:
            return DelegationStatus.PARTIAL
        return DelegationStatus.NO_SPECIALIST

    @staticmethod
    def _overall_delegation_status(
        delegations: tuple[ManagerDelegation, ...],
    ) -> DelegationStatus:
        if not delegations:
            return DelegationStatus.NO_MANAGER
        statuses = {delegation.status for delegation in delegations}
        if statuses == {DelegationStatus.READY}:
            return DelegationStatus.READY
        if statuses == {DelegationStatus.NO_SUBTASKS}:
            return DelegationStatus.NO_SUBTASKS
        if statuses == {DelegationStatus.NO_SPECIALIST}:
            return DelegationStatus.NO_SPECIALIST
        return DelegationStatus.PARTIAL

    @staticmethod
    def _fuzzy_fallback_agent(
        agents: Sequence[Any],
        requested_capabilities: Sequence[str],
        objective: str,
    ) -> Any | None:
        """Select the closest registered agent by capability/name/description token overlap.

        Used only on reviewed-delivery fallback paths when exact capability matching
        returns no eligible agent, so valid teams do not abort with NO_MATCHING_AGENT
        on minor capability phrasing mismatches.
        """
        candidates = list(agents)
        if not candidates:
            return None
        token_re = re.compile(r"[a-z0-9\u0E00-\u0E7F]{2,}")

        def _tokens(text: str) -> set[str]:
            return set(token_re.findall((text or "").casefold()))

        req_caps = [str(cap).strip().casefold() for cap in requested_capabilities if str(cap).strip()]
        req_cap_tokens: set[str] = set()
        for cap in req_caps:
            req_cap_tokens.update(_tokens(cap.replace("-", " ").replace("_", " ")))
        obj_tokens = _tokens(objective)

        best_agent = candidates[0]
        best_score = -1
        for agent in candidates:
            caps = [str(cap).strip().casefold() for cap in getattr(agent, "capabilities", ()) if str(cap).strip()]
            cap_tokens: set[str] = set()
            for cap in caps:
                cap_tokens.update(_tokens(cap.replace("-", " ").replace("_", " ")))
            desc_tokens = _tokens(f"{getattr(agent, 'name', '')} {getattr(agent, 'description', '')}")
            score = 0
            for req in req_caps:
                if any(req in cap or cap in req for cap in caps):
                    score += 5
            score += 3 * len(req_cap_tokens & cap_tokens)
            score += len(req_cap_tokens & desc_tokens)
            score += len(obj_tokens & (cap_tokens | desc_tokens))
            if score > best_score:
                best_score = score
                best_agent = agent
        return best_agent

    @staticmethod
    def _validate_triage_result(task: Task, result: object) -> None:
        if not isinstance(result, TriageResult):
            raise TypeError("triage must return a TriageResult")
        if result.task_id != task.id:
            raise ValueError("TriageResult task_id must match the input Task id")
