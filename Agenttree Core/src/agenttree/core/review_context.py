"""Review evidence projections; complete history stays in the local journal."""
from copy import deepcopy
import json
from agenttree.core.candidates import selected_executions


def compact_review_evidence(context):
    """Keep a full copy of every distinct output and preserve its provenance."""
    result = deepcopy(context)
    references = {}
    known = {}
    manager_results = result.get("manager_review_result", {}).get("manager_results", [])
    execution_groups = [("/specialist_executions", result.get("specialist_executions", []))]
    for manager_pos, manager in enumerate(manager_results):
        for task_pos, outcome in enumerate(manager["subtask_outcomes"]):
            path = f"/manager_review_result/manager_results/{manager_pos}/subtask_outcomes/{task_pos}/executions"
            execution_groups.append((path, outcome["executions"]))
    for path, executions in execution_groups:
        for pos, execution in enumerate(executions):
            agent_result = execution.get("agent_result")
            if not agent_result or not agent_result.get("success"):
                continue
            try:
                identity = json.dumps(agent_result["output"], ensure_ascii=False, sort_keys=True, allow_nan=False)
            except (ValueError, TypeError, RecursionError):
                continue
            if len(identity) < 512:
                continue
            pointer = f"{path}/{pos}/agent_result/output"
            if identity in known:
                references[pointer] = known[identity]
                agent_result["output"] = None
            else:
                known[identity] = pointer
    # The same Manager feedback, accepted findings, task text, and synthesis
    # can be present more than once. Deduplicate exact strings without
    # truncating distinct evidence or replacing the final candidate.
    canonical_strings = {}
    protected = set(references.values())
    for key in ("final_candidate", "direct_output"):
        protected.add(f"/manager_review_result/metadata/{key}")

    def escaped(key):
        return str(key).replace("~", "~0").replace("/", "~1")

    def walk(value, path):
        if isinstance(value, dict):
            for key in sorted(value, key=lambda item: f"{path}/{escaped(item)}" not in protected):
                pointer = f"{path}/{escaped(key)}"
                value[key] = walk(value[key], pointer)
        elif isinstance(value, list):
            for pos, item in enumerate(value):
                value[pos] = walk(item, f"{path}/{pos}")
        elif isinstance(value, str) and len(value.encode()) >= 128:
            prior = canonical_strings.get(value)
            # Avoid adding pointer metadata that is larger than the saving.
            if (prior is not None and not any(path == target or path.startswith(target + "/") for target in protected)
                    and len(value.encode()) > len(path) + len(prior) + 32):
                references[path] = prior
                return None
            canonical_strings.setdefault(value, path)
        return value

    walk(result, "")
    if not references:
        return context
    result["agenttree_review_evidence"] = {"identical_output_at": references}
    return result

def _compact_text_preserving_facts(text: str, limit: int) -> tuple[str, bool]:
    """Bound oversized prose while preserving headings, numeric facts, and head/tail."""
    if not isinstance(text, str) or len(text) <= limit or limit < 240:
        return text, False
    lines = text.splitlines()
    fact_lines: list[str] = []
    fact_budget = max(120, limit // 3)
    fact_used = 0
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        is_heading = stripped.startswith("#")
        has_number = any(ch.isdigit() for ch in stripped)
        if is_heading or has_number:
            if fact_used + len(stripped) + 1 <= fact_budget:
                fact_lines.append(stripped)
                fact_used += len(stripped) + 1
    head_budget = max(100, (limit - fact_used - 80) * 2 // 3)
    tail_budget = max(80, (limit - fact_used - 80) // 3)
    head = text[:head_budget].rstrip()
    tail = text[-tail_budget:].lstrip()
    marker = f"\n...[compacted {len(text)} chars -> bounded review excerpt]...\n"
    if fact_lines:
        facts_block = "\n[Key headings/figures]\n" + "\n".join(fact_lines) + "\n"
        combined = f"{head}{marker}{facts_block}{tail}"
    else:
        combined = f"{head}{marker}{tail}"
    return combined[:limit], True


def compact_final_review_evidence(
    context: dict,
    *,
    max_evidence_chars: int = 12_000,
    max_item_chars: int = 2_400,
    max_candidate_chars: int | None = None,
) -> dict:
    """Compact redundant specialist/manager prose for final_review without dropping key facts."""
    result = deepcopy(compact_review_evidence(context))
    compacted_paths: list[str] = []

    manager_review = result.get("manager_review_result")
    if isinstance(manager_review, dict):
        manager_results = manager_review.get("manager_results")
        if isinstance(manager_results, list):
            try:
                raw_len = len(json.dumps(manager_results, ensure_ascii=False, allow_nan=False))
            except (ValueError, TypeError, RecursionError):
                raw_len = max_evidence_chars + 1
            if raw_len > max_evidence_chars:
                item_count = max(1, sum(
                    1 + len(m.get("subtask_outcomes", []))
                    for m in manager_results if isinstance(m, dict)
                ))
                per_item = max(320, min(max_item_chars, max_evidence_chars // item_count))
                for m_idx, manager in enumerate(manager_results):
                    if not isinstance(manager, dict):
                        continue
                    m_out = manager.get("manager_output")
                    if isinstance(m_out, dict) and isinstance(m_out.get("content"), str):
                        bounded, changed = _compact_text_preserving_facts(m_out["content"], per_item)
                        if changed:
                            m_out["content"] = bounded
                            compacted_paths.append(f"/manager_review_result/manager_results/{m_idx}/manager_output/content")
                    for o_idx, outcome in enumerate(manager.get("subtask_outcomes") or ()):
                        if not isinstance(outcome, dict):
                            continue
                        for e_idx, execution in enumerate(outcome.get("executions") or ()):
                            if not isinstance(execution, dict):
                                continue
                            agent_res = execution.get("agent_result")
                            if not isinstance(agent_res, dict):
                                continue
                            out_val = agent_res.get("output")
                            if isinstance(out_val, str):
                                bounded, changed = _compact_text_preserving_facts(out_val, per_item)
                                if changed:
                                    agent_res["output"] = bounded
                                    compacted_paths.append(
                                        f"/manager_review_result/manager_results/{m_idx}/subtask_outcomes/{o_idx}/executions/{e_idx}/agent_result/output"
                                    )
        if max_candidate_chars is not None:
            meta = manager_review.get("metadata")
            if isinstance(meta, dict):
                for key in ("final_candidate", "direct_output"):
                    val = meta.get(key)
                    if isinstance(val, str) and len(val) > max_candidate_chars:
                        bounded, changed = _compact_text_preserving_facts(val, max_candidate_chars)
                        if changed:
                            meta[key] = bounded
                            compacted_paths.append(f"/manager_review_result/metadata/{key}")

    if compacted_paths:
        ev = dict(result.get("agenttree_review_evidence") or {})
        ev["compacted"] = True
        ev["compacted_paths"] = compacted_paths
        result["agenttree_review_evidence"] = ev
    return result


def execution_evidence(execution):
    result = execution.agent_result
    return {"subtask_id": execution.subtask_id, "specialist_id": execution.specialist_id,
            "status": execution.status.value, "agent_result": None if result is None else {
                "agent_id": result.agent_id, "success": result.success,
                "output": deepcopy(result.output), "error": result.error}}

def manager_evidence(manager):
    outcomes = []
    for outcome in manager.subtask_outcomes:
        latest = selected_executions(outcome)
        outcomes.append({"subtask_id": outcome.subtask_id, "manager_id": outcome.manager_id,
            "status": outcome.status.value, "decision": outcome.decision.value,
            "feedback": outcome.feedback, "revision_count": outcome.revision_count,
            "executions": [execution_evidence(item) for item in latest],
            "reviews": [{"decision": item.decision.value, "feedback": item.feedback,
                         "reviewer_id": item.reviewer_id} for item in outcome.reviews[-1:]]})
    return {"manager_id": manager.manager_id, "status": manager.status.value,
            "subtask_outcomes": outcomes,
            **{key: manager.metadata[key] for key in ("manager_output", "synthesis_error") if key in manager.metadata}}
