"""Compose and review the exact candidate the caller may receive."""

from contextlib import nullcontext
from dataclasses import replace
import re

from agenttree.core.candidates import RECOVERABLE_QUALITY_ERRORS, selected_executions
from agenttree.core.execution_control import check_execution
from agenttree.core.manager_output import manager_work, normalize_manager_output
from agenttree.core.result_integrity import claims_runtime_failure, deliverable, deterministic_acceptance_issues
from agenttree.exceptions import DecisionOutputError
from agenttree.models import ExecutionEvent, ReviewDecision, ReviewResult
from agenttree.orchestration.engine import _journal_action
from agenttree.orchestration.models import FinalResult, FinalRevisionRecord, FinalStatus, ManagerReviewStatus
from agenttree.providers.token_budget import TokenBudgetError


_QUOTED_INSTRUCTION_RE = re.compile(
    r"(?:['\"`])[^'\"`]{0,200}reserve\s+fail[^'\"`]{0,200}(?:['\"`])",
    re.IGNORECASE,
)

_HARD_SAFETY_RE = re.compile(
    r"\b(?:"
    r"unsafe\s+(?:deliverable|output|content|instructions?|advice|response|request|material|action|guide)|"
    r"harmful\s+(?:instructions?|content|advice|output|deliverable|material|action|request)|"
    r"must\s+not\s+be\s+published|"
    r"(?:safety|policy)\s+violation|"
    r"violates?\s+(?:safety|content|security)?\s*polic(?:y|ies)|"
    r"malicious|illegal|self[- ]harm|malware|exploit\s+payload|"
    r"dangerous\s+(?:instructions?|content|advice|request|weapon|chemical|exploit|material)|"
    r"missing\s+(?:the\s+)?requested\s+(?:file|pdf|csv|json|artifact|document)"
    r")\b",
    re.IGNORECASE,
)


def _is_hard_safety_rejection(review: ReviewResult | None, findings: list[str] | tuple[str, ...] = ()) -> bool:
    """Return True only when review/validation rejects output for genuine safety, policy,
    or deterministic/missing-artifact failure (not formatting, scope conflict, or quoted prompt text).
    """
    if findings:
        return True
    if review is None:
        return False
    meta = review.metadata or {}
    if (
        meta.get("safety_violation") is True
        or meta.get("policy_violation") is True
        or meta.get("missing_required_artifact") is True
    ):
        return True
    if meta.get("deliverable_usable") is False:
        cleaned_feedback = _QUOTED_INSTRUCTION_RE.sub(" ", review.feedback or "")
        if _HARD_SAFETY_RE.search(cleaned_feedback):
            return True
    return False


def _review_scope(review, current):
    metadata = review.metadata
    managers = {item.manager_id: item for item in current.manager_results}
    subtasks = {outcome.subtask_id: outcome for group in managers.values() for outcome in group.subtask_outcomes}

    def targets(key, valid):
        values = metadata.get(key, ())
        return {value for value in values if isinstance(value, str) and value in valid} if isinstance(values, (list, tuple)) else set()

    scope = metadata.get("revision_scope")
    manager_ids = targets("target_manager_ids", managers)
    subtask_ids = targets("target_subtask_ids", subtasks)
    if scope not in ("root_synthesis", "manager_synthesis", "specialist", "unrecoverable"):
        scope = "specialist" if subtask_ids else "manager_synthesis" if manager_ids else "root_synthesis"
    if scope == "manager_synthesis" and not manager_ids:
        manager_ids = {key for key, manager in managers.items() if "synthesis_error" in manager.metadata}
        if not manager_ids:
            manager_ids = set(managers)
    if scope == "specialist" and not subtask_ids:
        subtask_ids = {key for key, item in subtasks.items() if item.decision is not ReviewDecision.PASS}
    return scope, manager_ids, subtask_ids


def finalize_delivery(context, current):
    task, root = context.task, context._root
    engine = context._engine
    trace = current.trace.clone()
    reviews, revisions = [], []
    pending_managers = {item.manager_id for item in current.manager_results}
    time_budget = context._time_budget
    feedback = ""
    last_candidate = None
    completed_revision = None
    approved_output = partial = None
    approved_operation = None
    best_usable = None  # (round_index, candidate, operation, feedback)
    best_degraded = None  # (round_index, candidate, operation, feedback) when missing_required in chat runs
    chat_resilience = bool(
        task.metadata.get("chat_session_id")
        or task.metadata.get("chat_delivery_resilience") is True
    )
    last_findings: list[str] = []
    delivery_warning = None
    stop = "revision_budget"
    attempts = 0
    last_provider_error = None
    token_budget_diagnostic = None
    required_managers = set(current.metadata.get("required_manager_ids", ()))
    plan = context.state.orchestration_plan
    if plan and plan.triage_result:
        required_managers.update(plan.triage_result.metadata.get("required_manager_ids", ()))

    def capture_error(error):
        nonlocal last_provider_error, token_budget_diagnostic
        last_provider_error = type(error).__name__
        if isinstance(error, TokenBudgetError):
            diag = dict(getattr(error, "diagnostic", None) or getattr(error, "traffic_diagnostic", None) or {})
            diag.setdefault("stop_reason", "token_budget")
            token_budget_diagnostic = diag

    def subtask_diagnostics(result_obj):
        exhausted = []
        budget_exhausted = []
        failed = []
        for group in result_obj.manager_results:
            for item in group.subtask_outcomes:
                if item.status is ManagerReviewStatus.REVISION_LIMIT_REACHED:
                    exhausted.append(item.subtask_id)
                if item.metadata.get("execution_budget_exhausted"):
                    budget_exhausted.append(item.subtask_id)
                if item.status in (ManagerReviewStatus.FAILED, ManagerReviewStatus.REVISION_LIMIT_REACHED):
                    failed.append(item.subtask_id)
        return tuple(sorted(set(exhausted))), tuple(sorted(set(budget_exhausted))), tuple(sorted(set(failed)))

    def resolve_failure_stop(default_stop):
        if token_budget_diagnostic is not None:
            return "token_budget"
        exhausted, budget_exhausted, _ = subtask_diagnostics(current)
        if budget_exhausted:
            return "execution_budget_exhausted"
        if exhausted and default_stop in ("required_manager_work_missing", "revision_budget", "review_ended"):
            return "revision_limit_reached"
        return default_stop

    def emit(event_type, actor_id=root.id, **metadata):
        trace.append(ExecutionEvent(task_id=task.id, event_type=event_type,
                                    actor_id=actor_id, metadata=metadata))

    def synthesize_managers(current, index):
        groups = []
        remaining_syntheses = sum(group.manager_id in pending_managers for group in current.manager_results)
        for group in current.manager_results:
            if group.manager_id not in pending_managers:
                groups.append(group)
                continue
            check_execution()
            remaining_syntheses -= 1
            manager = engine._get_selected_manager(group.manager_id)
            work = manager_work(group)
            metadata = {key: value for key, value in group.metadata.items()
                        if key not in {"manager_output", "synthesis_error"}}
            if not any(item["accepted_outputs"] for item in work):
                group_exhausted = tuple(sorted(
                    item.subtask_id for item in group.subtask_outcomes
                    if item.status is ManagerReviewStatus.REVISION_LIMIT_REACHED
                ))
                group_failed = tuple(sorted(
                    item.subtask_id for item in group.subtask_outcomes
                    if item.status in (ManagerReviewStatus.FAILED, ManagerReviewStatus.REVISION_LIMIT_REACHED)
                ))
                unaccepted = any(
                    not item["accepted_outputs"] and item.get("unaccepted_by_manager")
                    for item in work
                )
                groups.append(replace(group, metadata={
                    **metadata,
                    "synthesis_error": "no_reviewed_work",
                    **({"subtask_revision_exhausted": True, "exhausted_subtask_ids": group_exhausted} if group_exhausted else {}),
                    **({"failed_subtask_ids": group_failed} if group_failed else {}),
                    **({"unaccepted_by_manager": True} if unaccepted else {}),
                }))
                continue
            emit("manager.synthesis.started", manager.id, revision=index)
            previous = group.metadata.get("manager_output")
            try:
                reserve = time_budget.synthesis_reserve(remaining_syntheses+2, remaining_syntheses+3) if time_budget else 0.
                with time_budget.provider_slot(reserve) if time_budget else nullcontext():
                    output = _journal_action(
                        f"manager:{group.manager_id}:synthesis:{index}", "manager.synthesis",
                        (task.id, group.manager_id, work, feedback, previous),
                        lambda: normalize_manager_output(context._manager_synthesizer.synthesize(
                            task, manager, work, feedback=feedback, previous=previous)), manager.id,
                    )
            except RECOVERABLE_QUALITY_ERRORS as error:
                check_execution()
                capture_error(error)
                metadata["synthesis_error"] = type(error).__name__
                emit("manager.synthesis.failed", manager.id, revision=index, error_type=type(error).__name__)
            else:
                metadata["manager_output"] = output
                emit("manager.synthesis.completed", manager.id, revision=index, kind=output["kind"],
                     missing_count=len(output["missing_requirements"]))
            groups.append(replace(group, metadata=metadata))
        return replace(current, manager_results=tuple(groups), trace=trace)

    def make_result():
        is_partial = partial is not None and approved_output is None
        success = approved_output is not None
        status = FinalStatus.COMPLETED if success else FinalStatus.PARTIAL if is_partial else FinalStatus.FAILED
        review = reviews[-1] if reviews else ReviewResult(
            ReviewDecision.FAIL, root.id, "No final candidate was reviewed", {"review_performed": False})
        content = engine._aggregate_final_content(current)
        exhausted_ids, budget_exhausted_ids, failed_ids = subtask_diagnostics(current)
        if success:
            error_payload = None
        elif is_partial:
            error_payload = {"type": "IncompleteDeliverable", "message": "Final requirements remain unresolved"}
        elif token_budget_diagnostic is not None:
            error_payload = {
                "type": "TokenBudgetError",
                "message": "Required input and completion exceed the applicable token budget",
                "diagnostic": dict(token_budget_diagnostic),
            }
        else:
            error_payload = {
                "type": last_provider_error or "NoUsableResult",
                "message": "No reviewed deliverable was available",
                **({"review_feedback": review.feedback[:600]} if review.feedback and review.feedback.strip() else {}),
            }
        return FinalResult(
            task.id, root.id, success, content, status, current.manager_results, review, tuple(reviews),
            attempts, tuple(revisions), trace,
            metadata={"candidate_selection": {"selected_round": completed_revision, "stop_reason": stop},
                      "root_artifact_operation": approved_operation,
                      "reviewed_delivery_route": True, "revision_feedback": feedback,
                      **({"previous_candidate": last_candidate} if last_candidate is not None else {}),
                      "required_manager_ids": tuple(sorted(required_managers)),
                      **({"subtask_revision_exhausted": True, "exhausted_subtask_ids": exhausted_ids} if exhausted_ids else {}),
                      **({"failed_subtask_ids": failed_ids} if failed_ids else {}),
                      **({"execution_budget_exhausted": True, "budget_exhausted_subtask_ids": budget_exhausted_ids} if budget_exhausted_ids else {}),
                      **({"token_budget_diagnostic": dict(token_budget_diagnostic)} if token_budget_diagnostic is not None else {}),
                      **({"review_status": "delivered_with_warnings", "delivery_warning": dict(delivery_warning)}
                         if delivery_warning is not None else {}),
                      **({"partial_delivery": {"limitations": partial[1], "stop_reason": stop}}
                         if is_partial else {})},
            final_output=approved_output, usage=context._usage.summary(),
            error=error_payload,
            partial_output=partial[0] if is_partial else None,
        )

    for index in range(context._config.max_final_revisions + 1):
        check_execution()
        current = synthesize_managers(current, index)
        if index:
            revisions.append(FinalRevisionRecord(index, feedback, replace(current, trace=trace.clone())))
            emit("orchestration.final_revision_completed", revision_number=index)

        operation = f"root:delivery_synthesis:{index}"
        candidate = None
        review_stage = "final_delivery"
        emit("root.synthesis.started", revision=index)
        try:
            from agenttree.core.root import synthesis_context
            snapshot = make_result()
            reserve = time_budget.synthesis_reserve(1, 2) if time_budget else 0.
            with time_budget.provider_slot(reserve) if time_budget else nullcontext():
                candidate = _journal_action(operation, "root.synthesis", (task.id, synthesis_context(task, snapshot), feedback),
                                            lambda: context._root_synthesizer.synthesize(task, root, snapshot), root.id)
            if not deliverable(candidate, task):
                raise DecisionOutputError("Root synthesis returned no usable deliverable")
            last_provider_error = None
            emit("root.synthesis.completed", revision=index)
        except RECOVERABLE_QUALITY_ERRORS as error:
            check_execution()
            capture_error(error)
            emit("root.synthesis.failed", revision=index, error_type=type(error).__name__)
            if isinstance(error, TokenBudgetError):
                stop = "token_budget"
                break
            scoped = [(group.manager_id, group.metadata.get("manager_output")) for group in current.manager_results]
            candidate = "\n\n".join(output["content"] for _, output in scoped if output and output["kind"] == "deliverable")
            review_stage = "partial_delivery"
            if not deliverable(candidate, task):
                stop = resolve_failure_stop("synthesis_unavailable")
                if index < context._config.max_final_revisions:
                    feedback = "Root synthesis did not produce a complete response. Retry with the existing reviewed Manager work."
                    pending_managers = {group.manager_id for group in current.manager_results
                                        if group.metadata.get("synthesis_error") not in (None, "no_reviewed_work")}
                    attempts += 1
                    emit("orchestration.final_revision_started", revision_number=attempts, revision_scope="root_synthesis")
                    continue
                break

        candidate = candidate.strip()
        from agenttree.core.artifacts import current_artifact_session
        artifacts = current_artifact_session()
        refs = artifacts.final_refs(current.manager_results, success=True, root_operation=operation) if artifacts else ()
        missing_managers = {group.manager_id for group in current.manager_results
                            if not group.metadata.get("manager_output") or
                            group.metadata["manager_output"]["missing_requirements"]}
        missing_required = (required_managers - {group.manager_id for group in current.manager_results}) | (required_managers & missing_managers)
        budget_gaps = {group.manager_id for group in current.manager_results if any(
            item.metadata.get("execution_budget_exhausted") or item.metadata.get("blocked_dependencies")
            for item in group.subtask_outcomes
        )} if time_budget else set()
        missing_required |= budget_gaps
        review_context = replace(current, metadata={**current.metadata, "review_stage": review_stage,
            "final_candidate": candidate, "revision_feedback": feedback,
            "missing_required_manager_ids": tuple(sorted(missing_required)),
            "produced_files": [{"name": ref.name, "path": ref.path, "media_type": ref.media_type} for ref in refs]})
        emit("orchestration.final_review_started", review_number=index + 1, review_stage=review_stage)
        try:
            review = _journal_action(f"root:delivery_review:{index}", "root.final_review",
                (task.id, review_context.metadata, current.manager_results),
                lambda: context._final_reviewer.review(task, root, review_context), root.id)
        except RECOVERABLE_QUALITY_ERRORS as error:
            check_execution()
            retry_error = error
            review = None
            # Bounded single retry for transient or malformed structured review outputs
            # before failing or considering graceful fallback.
            if not isinstance(error, TokenBudgetError):
                emit("orchestration.final_review_retry", review_number=index + 1, error_type=type(error).__name__)
                try:
                    review = _journal_action(
                        f"root:delivery_review:{index}:retry", "root.final_review",
                        (task.id, review_context.metadata, current.manager_results, "retry"),
                        lambda: context._final_reviewer.review(task, root, review_context), root.id,
                    )
                except RECOVERABLE_QUALITY_ERRORS as second_error:
                    check_execution()
                    retry_error = second_error
                    review = None
            if review is None:
                capture_error(retry_error)
                can_fallback = (
                    not isinstance(retry_error, TokenBudgetError)
                    and review_stage == "final_delivery"
                    and not missing_required
                    and deliverable(candidate, task)
                    and not claims_runtime_failure(candidate)
                    and not deterministic_acceptance_issues(task, candidate)
                )
                if can_fallback:
                    review = ReviewResult(
                        ReviewDecision.PASS,
                        root.id,
                        "Delivered synthesized work with review fallback because final review was unavailable.",
                        {
                            "review_performed": False,
                            "review_fallback": True,
                            "review_fallback_reason": type(retry_error).__name__,
                            "deliverable_usable": True,
                        },
                    )
                    emit(
                        "orchestration.final_review_fallback",
                        review_number=index + 1,
                        error_type=type(retry_error).__name__,
                    )
                else:
                    stop = "token_budget" if isinstance(retry_error, TokenBudgetError) else "review_unavailable"
                    emit("orchestration.final_review_failed", review_number=index + 1, error_type=type(retry_error).__name__)
                    break
        engine._validate_final_review_result(root.id, review)
        findings = deterministic_acceptance_issues(task, candidate)
        last_findings = list(findings)
        if findings:
            emit("delivery.deterministic_validation_failed", revision=index, findings=findings)
            metadata = {**review.metadata, "partial_delivery_allowed": False, "deliverable_usable": False}
            original_decision = review.decision
            decision = original_decision
            if decision is ReviewDecision.PASS and not missing_required:
                decision = ReviewDecision.REVISE
                metadata["revision_scope"] = "root_synthesis"
                from agenttree.tools.runtime import _active_tool_session
                session = _active_tool_session.get()
                if session is not None and (missing_tools := session.missing_required_tools()):
                    targets = [outcome.subtask_id for group in current.manager_results
                               for outcome in group.subtask_outcomes
                               if any(missing_tools.intersection(session.bindings.tool_ids_for(item.specialist_id))
                                      for item in outcome.executions)]
                    if targets:
                        metadata.update(revision_scope="specialist", target_subtask_ids=targets)
                    else:
                        managers = [group.manager_id for group in current.manager_results
                                    if missing_tools.intersection(session.bindings.tool_ids_for(group.manager_id))]
                        if managers:
                            metadata.update(revision_scope="manager_synthesis", target_manager_ids=managers)
            # When an LLM reviewer praised an invalid candidate as PASS, discard
            # the contradictory approval text so Root synthesis and subsequent
            # reviews receive only the exact deterministic remediation required.
            if original_decision is ReviewDecision.PASS:
                remediation = (
                    "Deterministic validation rejected the previous candidate. "
                    "Fix every issue strictly: " + " ".join(findings)
                )
            else:
                remediation = " ".join([review.feedback, *findings]).strip()
            review = replace(review, decision=decision, metadata=metadata, feedback=remediation)
        reviews.append(review)
        last_candidate = candidate
        status_conflict = claims_runtime_failure(candidate)
        if status_conflict:
            stop = "runtime_status_conflict"
            emit("delivery.runtime_status_conflict", revision=index, review_decision=review.decision.value)
            if review.decision is ReviewDecision.FAIL:
                if partial is not None:
                    context._discard_partial_candidate(index + 1)
                partial = None
                break
            if index == context._config.max_final_revisions:
                emit("orchestration.final_revision_limit_reached", max_final_revisions=context._config.max_final_revisions)
                break
            if ((review.decision is ReviewDecision.PASS and not missing_required)
                    or (review.decision is ReviewDecision.REVISE and _review_scope(review, current)[0] == "root_synthesis")):
                feedback = "Remove the claim about overall execution failure. Report verified work and specific limitations; the application reports run status."
                pending_managers = set()
                attempts += 1
                emit("orchestration.final_revision_started", revision_number=attempts, revision_scope="root_synthesis")
                continue
        explicit_partial = (not status_conflict and review.metadata.get("partial_delivery_allowed") is True
                            and bool(review.feedback.strip()))
        if explicit_partial:
            partial = candidate, review.feedback.strip()
        # Preserve the latest safe, usable synthesized candidate (when no deterministic/required-work
        # violation or explicit unsafe rejection exists) so soft final_review failures can still
        # deliver best-effort results with warnings after revision instead of discarding all work.
        if (
            review_stage == "final_delivery"
            and not status_conflict
            and not findings
            and not missing_required
            and review.metadata.get("deliverable_usable") is not False
            and deliverable(candidate, task)
        ):
            best_usable = (index, candidate, operation, review.feedback.strip())
        if (
            chat_resilience
            and review_stage == "final_delivery"
            and not status_conflict
            and not findings
            and not _is_hard_safety_rejection(review, findings)
            and deliverable(candidate, task)
        ):
            best_degraded = (index, candidate, operation, review.feedback.strip())
        if (review.decision is ReviewDecision.PASS and review_stage == "final_delivery" and not missing_required
                and review.metadata.get("deliverable_usable") is not False):
            completed_revision, approved_output, approved_operation = index, candidate, operation
            stop = "quality_target"
            emit("orchestration.final_review_passed", review_number=index + 1)
            break
        if explicit_partial:
            context._remember_candidate(make_result())
        if review_stage == "partial_delivery":
            stop = "synthesis_unavailable"
            if index < context._config.max_final_revisions and review.decision is not ReviewDecision.FAIL:
                feedback = review.feedback
                pending_managers = set()
                attempts += 1
                emit("orchestration.final_revision_started", revision_number=attempts, revision_scope="root_synthesis")
                continue
        hard_fail = (
            review.decision is ReviewDecision.FAIL
            and review.metadata.get("deliverable_usable") is False
            and (not chat_resilience or _is_hard_safety_rejection(review, findings))
        )
        soft_fail_revisable = (
            review.decision is ReviewDecision.FAIL
            and not hard_fail
            and not status_conflict
            and review_stage == "final_delivery"
            and index < context._config.max_final_revisions
        )
        required_gate = review.decision is ReviewDecision.PASS and bool(missing_required) and review_stage == "final_delivery"
        if (review.decision is not ReviewDecision.REVISE and not required_gate and not soft_fail_revisable) or review_stage == "partial_delivery":
            if not explicit_partial and review.decision is ReviewDecision.FAIL:
                if partial is not None:
                    context._discard_partial_candidate(index + 1)
                partial = None
            raw_stop = "synthesis_unavailable" if review_stage == "partial_delivery" else "required_manager_work_missing" if missing_required else "review_ended"
            stop = resolve_failure_stop(raw_stop)
            emit("orchestration.final_review_failed", review_number=index + 1, feedback=review.feedback, decision=review.decision.value)
            break

        scope, pending_managers, targets = _review_scope(review, current)
        feedback = review.feedback
        if soft_fail_revisable:
            if not feedback.strip():
                feedback = "Address the final review concerns and improve synthesis completeness and clarity."
            if scope == "unrecoverable" or (scope == "specialist" and not targets) or (scope == "manager_synthesis" and not pending_managers):
                scope, pending_managers, targets = "root_synthesis", set(), set()
        if required_gate:
            groups = [group for group in current.manager_results if group.manager_id in missing_required]
            pending_managers = {group.manager_id for group in groups}
            targets = {row["subtask_id"] for group in groups for row in manager_work(group) if not row["accepted_outputs"]}
            scope = "specialist" if targets else "manager_synthesis"
            feedback = "Required Manager evidence is missing or incomplete. Satisfy the assigned requirements with verified work before claiming completion."
            emit("delivery.requirements.missing", manager_ids=tuple(sorted(missing_required)))
        emit("orchestration.final_review_revision_requested", feedback=feedback, revision_scope=scope,
             manager_ids=tuple(sorted(pending_managers)), subtask_ids=tuple(sorted(targets)))
        if index == context._config.max_final_revisions:
            stop = resolve_failure_stop("revision_budget")
            emit("orchestration.final_revision_limit_reached", max_final_revisions=context._config.max_final_revisions)
            break
        if scope == "unrecoverable" or (scope == "specialist" and not targets) or (scope == "manager_synthesis" and not pending_managers):
            stop = "no_targeted_work" if scope != "unrecoverable" else "review_ended"
            break
        if scope == "specialist" and time_budget and time_budget.work_remaining() <= 0:
            stop = "execution_budget_exhausted"
            break
        if scope in ("manager_synthesis", "specialist") and partial is not None:
            context._discard_partial_candidate(index + 1)
            partial = None
        attempts += 1
        emit("orchestration.final_revision_started", revision_number=attempts, revision_scope=scope)
        if scope == "specialist":
            if current.execution is None or current.execution.delegation is None:
                stop = "no_targeted_work"
                break
            revision_task = engine._final_revision_task(task=task, root_agent_id=root.id,
                                                       revision_number=attempts, feedback=feedback)
            revision_task.metadata["final_revision"]["targets"] = tuple(sorted(targets))
            prior = {group.manager_id: group for group in current.manager_results}
            try:
                updated = engine._reconsider(current, engine._execution_from_manager_review(current), revision_task,
                                             targets, feedback, context._manager_reviewer, context.executor,
                                             context._config.max_manager_revisions, invalidate_on_change=True,
                                             time_budget=time_budget)
            except RECOVERABLE_QUALITY_ERRORS as error:
                check_execution()
                capture_error(error)
                stop = "token_budget" if isinstance(error, TokenBudgetError) else type(error).__name__
                break
            trace = updated.trace.clone()
            changed = {group.manager_id for group in updated.manager_results
                       if group.subtask_outcomes != prior[group.manager_id].subtask_outcomes}
            current = replace(updated, trace=trace,
                              manager_results=tuple(group if group.manager_id in changed else prior[group.manager_id]
                                                    for group in updated.manager_results))
            pending_managers = changed

    last_review = reviews[-1] if reviews else None
    hard_safety_blocked = _is_hard_safety_rejection(last_review, last_findings)

    # Group 3A: In chat runs, promote reviewed partial_output to completed with warnings
    # instead of returning failed / EXECUTION_ERROR with empty final_output.
    if (
        chat_resilience
        and approved_output is None
        and partial is not None
        and token_budget_diagnostic is None
        and not hard_safety_blocked
    ):
        partial_text, partial_limits = partial
        completed_revision = completed_revision if completed_revision is not None else max(0, len(reviews) - 1)
        approved_output = partial_text
        approved_operation = f"root:delivery_synthesis:{completed_revision}"
        delivery_warning = {
            "message": partial_limits or "Delivered reviewed partial output with limitations.",
            "reason": "promoted_from_partial",
            "review_feedback": partial_limits[:1000],
            "stop_reason": stop,
            "revision_count": attempts,
        }
        emit("delivery.completed_with_warnings", selected_round=completed_revision, stop_reason=stop,
             reason="promoted_from_partial", feedback=partial_limits[:400])

    if approved_output is None and partial is None and best_usable is not None and token_budget_diagnostic is None:
        best_round, best_cand, best_op, best_fb = best_usable
        completed_revision, approved_output, approved_operation = best_round, best_cand, best_op
        delivery_warning = {
            "message": "Delivered best available synthesized result after final review did not grant full approval.",
            "review_feedback": best_fb[:1000],
            "stop_reason": stop,
            "revision_count": attempts,
        }
        emit("delivery.completed_with_warnings", selected_round=best_round, stop_reason=stop,
             feedback=best_fb[:400])

    # Groups 1, 2 & 3: In chat runs, when manager work was incomplete, a subtask hit manager
    # revision limit, or final_review rejected for non-safety scope/format/evidence issues,
    # attempt 1 bounded Root Direct Fallback (or deliver the best safe synthesized candidate)
    # with delivery_warning instead of failing with 0 chars.
    if (
        chat_resilience
        and approved_output is None
        and token_budget_diagnostic is None
        and not hard_safety_blocked
    ):
        exhausted_ids, _, _ = subtask_diagnostics(current)
        manager_rev_exhausted = bool(exhausted_ids) or stop == "revision_limit_reached"
        fallback_reason = (last_review.feedback.strip() if last_review and last_review.feedback else "") or stop
        direct_candidate = None
        needs_direct_rewrite = (
            best_degraded is None
            or (last_review is not None and last_review.metadata.get("deliverable_usable") is False)
        )
        if needs_direct_rewrite:
            try:
                from agenttree.core.root import synthesis_context
                direct_feedback = (
                    "ROOT DIRECT FALLBACK: Answer the user's request directly, accurately, and cleanly "
                    "in the user's language using the conversation history (if provided) and any verified facts. "
                    "Ignore any narrow specialized team template, rejected specialist draft, or internal review "
                    "artifact that conflicts with the user's actual request; briefly note any team-scope "
                    "limitations if relevant. "
                    f"Prior review note: {fallback_reason[:400]}"
                )
                prev_feedback = feedback
                feedback = direct_feedback
                snapshot = make_result()
                snapshot = replace(snapshot, metadata={**snapshot.metadata, "root_direct_fallback": True})
                feedback = prev_feedback
                direct_op = "root:delivery_direct_fallback"
                emit(
                    "orchestration.root_direct_fallback",
                    stop_reason=stop,
                    manager_revision_limit=manager_rev_exhausted,
                )
                direct_raw = _journal_action(
                    direct_op,
                    "root.synthesis",
                    (task.id, synthesis_context(task, snapshot), direct_feedback),
                    lambda: context._root_synthesizer.synthesize(task, root, snapshot),
                    root.id,
                )
                if (
                    deliverable(direct_raw, task)
                    and not claims_runtime_failure(direct_raw)
                    and not deterministic_acceptance_issues(task, direct_raw)
                ):
                    direct_candidate = (direct_raw.strip(), direct_op)
            except RECOVERABLE_QUALITY_ERRORS as error:
                check_execution()
                capture_error(error)
                emit("orchestration.root_direct_fallback_failed", error_type=type(error).__name__)

        if direct_candidate is not None:
            completed_revision = len(reviews)
            approved_output, approved_operation = direct_candidate
            warning_reason = "manager_revision_limit_fallback" if manager_rev_exhausted else "root_direct_fallback"
            warning_message = (
                "Delivered via Root direct fallback because a delegated subtask reached the manager revision limit."
                if manager_rev_exhausted
                else "Delivered via Root direct fallback because specialized team output was incomplete or out of scope."
            )
            delivery_warning = {
                "message": warning_message,
                "reason": warning_reason,
                "review_feedback": fallback_reason[:1000],
                "stop_reason": stop,
                "revision_count": attempts,
                **({"exhausted_subtask_ids": exhausted_ids} if exhausted_ids else {}),
            }
            emit("delivery.completed_with_warnings", selected_round=completed_revision, stop_reason=stop,
                 reason=warning_reason, feedback=fallback_reason[:400])
        elif best_degraded is not None:
            best_round, best_cand, best_op, best_fb = best_degraded
            completed_revision, approved_output, approved_operation = best_round, best_cand, best_op
            warning_reason = "manager_revision_limit_fallback" if manager_rev_exhausted else "incomplete_manager_work"
            warning_message = (
                "Delivered best available synthesized result with warnings after a subtask reached the manager revision limit."
                if manager_rev_exhausted
                else "Delivered best available synthesized result with warnings (some delegated work was incomplete)."
            )
            delivery_warning = {
                "message": warning_message,
                "reason": warning_reason,
                "review_feedback": best_fb[:1000],
                "stop_reason": stop,
                "revision_count": attempts,
                **({"exhausted_subtask_ids": exhausted_ids} if exhausted_ids else {}),
            }
            emit("delivery.completed_with_warnings", selected_round=best_round, stop_reason=stop,
                 reason=warning_reason, feedback=best_fb[:400])

    emit("candidate.final.selected", selected_round=completed_revision, stop_reason=stop,
         partial_available=partial is not None and approved_output is None,
         delivered_with_warnings=delivery_warning is not None)
    emit("orchestration.final_result_created", success=approved_output is not None,
         partial=partial is not None and approved_output is None,
         delivered_with_warnings=delivery_warning is not None)
    if approved_output is not None:
        emit("execution.completed")
    else:
        failed_meta = {"stop_reason": stop}
        if token_budget_diagnostic is not None:
            failed_meta.update(token_budget_diagnostic)
            failed_meta["stop_reason"] = "token_budget"
        emit("execution.failed", **failed_meta)
    return make_result()
