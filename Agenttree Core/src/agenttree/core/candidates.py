"""Selection policy for existing immutable execution rounds."""

import json
from hashlib import sha256
from math import isfinite

from agenttree.models import ReviewDecision
from agenttree.exceptions import DecisionOutputError
from agenttree.providers.exceptions import (
    MalformedProviderResponseError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from agenttree.providers.token_budget import TokenBudgetError


RECOVERABLE_QUALITY_ERRORS = (
    MalformedProviderResponseError, ProviderRateLimitError, ProviderTimeoutError,
    ProviderUnavailableError, TokenBudgetError, DecisionOutputError, TimeoutError,
)


def usable_output(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple)):
        return bool(value)
    return isfinite(value) if isinstance(value, float) else isinstance(value, (bool, int))


def usable_executions(executions):
    return tuple(item for item in executions if item.agent_result is not None
                 and item.agent_result.success and usable_output(item.agent_result.output))


def fingerprint(executions):
    values = [(item.specialist_id, item.agent_result.output) for item in usable_executions(executions)]
    try:
        encoded = json.dumps(values, sort_keys=True, default=str, ensure_ascii=False)
    except (ValueError, TypeError):
        encoded = str(values)
    return sha256(encoded.encode()).hexdigest()


def selected_executions(outcome):
    round_number = outcome.metadata.get("selected_round")
    if "selected_round" in outcome.metadata and round_number is None:
        return ()
    if type(round_number) is int:
        if round_number == 0:
            initial_count = len(outcome.executions) - sum(len(item.executions) for item in outcome.revisions)
            return usable_executions(outcome.executions[:initial_count])
        return usable_executions(outcome.revisions[round_number - 1].executions)
    # Earlier checkpoints retain their original accepted-round semantics.
    if outcome.decision is ReviewDecision.PASS:
        return usable_executions(outcome.revisions[-1].executions if outcome.revisions else outcome.executions)
    return ()


def evidence_rank(review):
    if review is None:
        return 1
    return {ReviewDecision.FAIL: 0, ReviewDecision.REVISE: 1, ReviewDecision.PASS: 2}[review.decision]


def choose_round(candidates):
    """Use actual review evidence; on a tie keep the established candidate."""
    if not candidates:
        return None
    rounds = {number: rank for number, rank, _ in candidates}
    strongest = max(candidates, key=lambda candidate: candidate[1])
    for _, _, review in reversed(candidates):
        preferred = review.metadata.get("preferred_revision") if review is not None else None
        if type(preferred) is int and preferred in rounds:
            if len(strongest[1]) == 1 or rounds[preferred][0] >= strongest[1][0]:
                return preferred
    return strongest[0]


def selection_evidence(candidate_id, outputs, limit=2500):
    """Keep the comparison prompt bounded; stored work remains unchanged."""
    if not outputs:
        return None
    text = json.dumps(outputs, ensure_ascii=False, default=str)
    return {"revision": candidate_id, "excerpt": text[:limit], "truncated": len(text) > limit}


def coverage(result):
    usable = {outcome.subtask_id for manager in result.manager_results
              for outcome in manager.subtask_outcomes if selected_executions(outcome)}
    if result.execution is not None and result.execution.delegation is not None:
        prerequisites = {parent for manager in result.execution.delegation.manager_delegations
                         for subtask in manager.subtasks for parent in subtask.depends_on}
        if not usable.difference(prerequisites):
            return 0
    return len(usable)


def result_fingerprint(result):
    return tuple((outcome.subtask_id, fingerprint(selected_executions(outcome)))
                 for manager in result.manager_results for outcome in manager.subtask_outcomes)


def standalone_output(result):
    """Only forward a single usable assignment, never concatenate fragments."""
    outcomes = [outcome for manager in result.manager_results for outcome in manager.subtask_outcomes]
    if len(outcomes) != 1:
        return None
    outputs = selected_executions(outcomes[0])
    if len(outputs) != 1:
        return None
    value = outputs[0].agent_result.output
    if isinstance(value, str):
        return value.strip()
    try:
        return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)
    except (ValueError, TypeError):
        return None
