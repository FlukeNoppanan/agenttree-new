"""Bounded process-local scheduling with durable, owner-scoped multi-stage results and checkpoints."""
from collections import OrderedDict
from datetime import timedelta, timezone
from hashlib import sha256
from threading import Condition, Event, Lock, Thread
from time import monotonic, sleep

from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from backend.core.sanitization import sanitize_value
from backend.learning.contracts import WORKSPACE_EVIDENCE_LIMIT
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.runtime_policy import ArchitectJob
from backend.schemas.architect import ArchitectRequest
from backend.services.architect_catalog import available_catalog
from backend.services.architect_multistage import CANONICAL_STAGE_IDS, init_pipeline_state
from backend.services.auth_service import AuthService
from backend.services.errors import ResourceNotFoundError, RunRequestError
from backend.services.runtime_policy import provider_policy
from backend.services.team_architect import TeamArchitect

TERMINAL = ("completed", "cancelled", "failed", "timed_out", "interrupted", "blocked", "paused", "stopped")
RESUMABLE = ("failed", "timed_out", "interrupted", "blocked", "paused", "stopped")
MAX_CONTINUE_RESEARCH_ROUNDS = 5  # Default fallback; actual ceiling comes from LearningPolicy.max_budget_extensions
_condition = Condition()
_db_write_lock = Lock()
_pending = OrderedDict()
_active = {}
_pause_events: dict[str, Event] = {}
_stop_events: dict[str, Event] = {}


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def recover(db, *, startup: bool = False):
    # On single-worker startup, no in-flight local worker survives a crash/SIGKILL, so
    # immediately interrupt all non-terminal jobs instead of waiting for heartbeat expiry.
    if startup:
        db.execute(
            update(ArchitectJob)
            .where(ArchitectJob.state.not_in(TERMINAL))
            .values(state="interrupted", error="Worker stopped. Resume or start a new generation request."),
            execution_options={"synchronize_session": False},
        )
        db.commit()
        return
    # Recheck the persisted lease in the UPDATE to avoid racing a fresh heartbeat.
    candidates = db.scalars(select(ArchitectJob).where(
        ArchitectJob.state.not_in(TERMINAL),
        ArchitectJob.heartbeat <= utc_now() - timedelta(seconds=30),
    ))
    for job in candidates:
        cutoff = utc_now() - timedelta(seconds=job.policy.get("stale_seconds", 60))
        if utc(job.heartbeat) <= cutoff:
            db.execute(
                update(ArchitectJob)
                .where(
                    ArchitectJob.id == job.id,
                    ArchitectJob.state.not_in(TERMINAL),
                    ArchitectJob.heartbeat <= cutoff,
                )
                .values(state="interrupted", error="Worker stopped. Resume or start a new generation request."),
                execution_options={"synchronize_session": False},
            )
    db.commit()


def owned(db, user, identity):
    job = db.scalar(select(ArchitectJob).where(ArchitectJob.id == identity, ArchitectJob.owner == user.id))
    if job is None:
        raise ResourceNotFoundError("Generation job not found")
    if job.state not in TERMINAL and (utc_now() - utc(job.heartbeat)).total_seconds() >= job.policy.get("stale_seconds", 60):
        recover(db)
        db.refresh(job)
    return job


_TERMINATION_LABELS = {
    "internal_sufficient": "Internal knowledge memory satisfied all requirements.",
    "not_required": "No external domain knowledge is required for team design.",
    "sufficient_after_research": "External research filled the remaining knowledge gaps.",
    "research_budget": "Stopped after reaching the configured research iteration/query/page budget.",
    "research_deadline": "Stopped after reaching the per-job research time budget.",
    "research_unavailable": "External search service was unavailable or timed out.",
    "no_progress": "Stopped because consecutive search queries yielded no new verified evidence (stagnation detected).",
    "no_more_topics": "All targeted refined search queries for missing requirements were exhausted.",
    "strategy_exhausted": "Distinct validated search strategies were exhausted for the remaining required knowledge.",
    "no_safe_topic": "No safe external search query could be generated for the remaining gaps.",
    "user_disabled": "External web research was disabled in the request options.",
    "admin_disabled": "External web research is disabled in administrator learning policy.",
    "unconfigured": "External search provider (SearXNG) is not configured.",
    "not_authorized": "User does not have permission to run external research.",
    "incomplete": "Research round finished with unresolved critical requirements remaining.",
    "paused": "Research paused by user request; checkpoint and prior findings preserved.",
    "stopped": "Research stopped by user request; no additional searches dispatched.",
}


def _deduplicated_evidence_library(pkg: dict, akaa: dict) -> list[dict]:
    """Build deduplicated human-readable Evidence Library cards with multi-requirement mappings (Part 11.6)."""
    raw_evals = pkg.get("evidence_evaluation")
    if not isinstance(raw_evals, list) or not raw_evals:
        raw_evals = []
        for bucket_key in ("accepted_evidence", "rejected_evidence", "pending_candidates"):
            rows = pkg.get(bucket_key)
            if isinstance(rows, list):
                raw_evals.extend(r for r in rows if isinstance(r, dict))
    # Map requirement ID -> human-readable title
    req_titles: dict[str, str] = {}
    for req in (pkg.get("knowledge_requirements") or (akaa.get("specification") or {}).get("requirements") or []):
        if isinstance(req, dict) and req.get("id"):
            req_titles[str(req["id"])] = str(req.get("title") or req.get("description") or req["id"])[:100]

    grouped: dict[str, dict] = {}
    status_rank = {
        "accepted": 1, "pending_evaluation": 2, "insufficient_evidence": 3,
        "expired": 4, "rejected": 5, "ineligible": 6, "evaluation_error": 7, "unmapped": 8,
    }
    for ev in raw_evals:
        if not isinstance(ev, dict):
            continue
        url = ev.get("source_url")
        ukey = str(url or ev.get("unique_key") or ev.get("evidence_id") or "")
        if not ukey:
            continue
        rid = str(ev.get("requirement_id") or "")
        st = str(ev.get("status") or "unmapped")
        reasons = list(ev.get("reasons") or [])
        mapping_entry = {
            "requirement_id": rid,
            "requirement_title": req_titles.get(rid, rid) if rid else "",
            "status": st,
            "reasons": reasons,
            "requirement_relevance": ev.get("requirement_relevance", (ev.get("scores") or {}).get("relevance", 0.0)),
            "requirement_support": ev.get("requirement_support", (ev.get("scores") or {}).get("coverage", 0.0)),
        }
        existing = grouped.get(ukey)
        if existing is None:
            grouped[ukey] = {
                "evidence_id": str(ev.get("evidence_id") or ev.get("source_id") or ""),
                "source_id": str(ev.get("source_id") or ""),
                "title": str(ev.get("title") or ev.get("source_id") or "Untitled source"),
                "kind": str(ev.get("kind") or "unknown"),
                "domain": str(ev.get("domain") or "general"),
                "source_url": url,
                "status": st,
                "evaluation_label": str(ev.get("evaluation_label") or ""),
                "source_quality": ev.get("source_quality", (ev.get("scores") or {}).get("reliability", 0.0)),
                "domain_compatibility": ev.get("domain_compatibility", 0.0),
                "requirement_relevance": ev.get("requirement_relevance", (ev.get("scores") or {}).get("relevance", 0.0)),
                "requirement_support": ev.get("requirement_support", (ev.get("scores") or {}).get("coverage", 0.0)),
                "confidence": ev.get("confidence", 0.0),
                "excerpt": str(ev.get("excerpt") or ""),
                "reasons": list(reasons),
                "requirement_mappings": [mapping_entry] if rid else [],
            }
        else:
            if rid and not any(m["requirement_id"] == rid for m in existing["requirement_mappings"]):
                existing["requirement_mappings"].append(mapping_entry)
            if status_rank.get(st, 99) < status_rank.get(existing["status"], 99):
                existing["status"] = st
                existing["evaluation_label"] = str(ev.get("evaluation_label") or existing["evaluation_label"])
                existing["reasons"] = list(reasons)
            if not existing["excerpt"] and ev.get("excerpt"):
                existing["excerpt"] = str(ev["excerpt"])
    return sorted(grouped.values(), key=lambda x: (status_rank.get(x["status"], 99), -float(x.get("confidence") or 0)))


def _build_learning_gate_diagnostics(state, job) -> dict | None:
    live = getattr(state, "live_learning", None)
    if isinstance(live, dict) and live.get("is_live") is True and job.state != "completed":
        # Job state also contains canonical stage IDs and provider/research phases.
        # A persisted snapshot belongs to the same job throughout those transitions.
        if job.state not in TERMINAL and job.state != "queued":
            return sanitize_value(live)
        if job.state in {"failed", "timed_out", "interrupted"}:
            return sanitize_value({
                **live,
                "is_live": False,
                "current_query": None,
                "active_phase": None,
                "active_message": None,
                "requirement_sufficiency": [
                    {**row, "status": "PENDING"} if row.get("status") == "RESEARCHING" else row
                    for row in live.get("requirement_sufficiency", [])
                ],
                "research": {**(live.get("research") or {}), "stop_reason": job.error},
            })
    ev = state.evidence if isinstance(state.evidence, dict) else None
    akaa = (ev or {}).get("akaa") if isinstance((ev or {}).get("akaa"), dict) else None
    if not ev and not akaa and state.knowledge_sufficiency == "DISABLED":
        return None
    akaa = akaa or {}
    pkg = akaa.get("knowledge_package") if isinstance(akaa.get("knowledge_package"), dict) else {}
    ev_sum = akaa.get("evidence_summary") if isinstance(akaa.get("evidence_summary"), dict) else {}
    sc = pkg.get("status_counts") if isinstance(pkg.get("status_counts"), dict) else ev_sum
    spec = akaa.get("specification") if isinstance(akaa.get("specification"), dict) else {}
    iterations = akaa.get("iterations") if isinstance(akaa.get("iterations"), list) else []
    research_trace = (ev or {}).get("research_trace") if isinstance((ev or {}).get("research_trace"), dict) else {}
    termination = str(akaa.get("termination") or "")
    policy_snap = akaa.get("policy") if isinstance(akaa.get("policy"), dict) else {}
    research_budget = (
        akaa.get("research_budget")
        if isinstance(akaa.get("research_budget"), dict)
        else state.research_budget if isinstance(state.research_budget, dict)
        else {}
    )

    evidence_library = _deduplicated_evidence_library(pkg, akaa)
    discovered: list[dict] = []
    for item in evidence_library[:24]:
        discovered.append({
            "evidence_id": item["evidence_id"],
            "requirement_id": item["requirement_mappings"][0]["requirement_id"] if item["requirement_mappings"] else "",
            "title": item["title"],
            "kind": item["kind"],
            "domain": item["domain"],
            "status": item["status"],
            "evaluation_label": item["evaluation_label"],
            "reasons": item["reasons"],
            "source_url": item["source_url"],
            "confidence": item["confidence"],
            "source_quality": item["source_quality"],
            "domain_compatibility": item["domain_compatibility"],
            "requirement_relevance": item["requirement_relevance"],
            "requirement_support": item["requirement_support"],
            "excerpt": item["excerpt"],
            "requirement_mappings": item["requirement_mappings"],
        })

    req_payload = (
        (job.policy or {}).get("_request_payload")
        if isinstance(job.policy, dict) else None
    ) or state.request_payload or {}
    learning_opts = req_payload.get("learning") if isinstance(req_payload, dict) else None
    external_research_on = bool(isinstance(learning_opts, dict) and learning_opts.get("external_research", True))
    rounds_used = int(getattr(state, "continue_research_rounds", 0) or 0)
    max_ext_rounds = int(
        research_budget.get("max_budget_extensions")
        or policy_snap.get("max_budget_extensions")
        or MAX_CONTINUE_RESEARCH_ROUNDS
    )
    non_continuable_terms = {"admin_disabled", "user_disabled", "unconfigured", "not_authorized"}
    continue_blocked_reason = None
    if job.state not in {"blocked", "paused", "stopped"}:
        continue_blocked_reason = "not_blocked"
    elif not external_research_on:
        continue_blocked_reason = "External research is disabled in this request."
    elif termination in non_continuable_terms:
        continue_blocked_reason = _TERMINATION_LABELS.get(termination, f"Cannot continue research ({termination}).")
    elif termination == "strategy_exhausted":
        continue_blocked_reason = "Refine the brief or search concepts to make additional searches possible."
    elif research_budget.get("mode") == "continuous" and termination in {"research_budget", "research_deadline"}:
        continue_blocked_reason = "Extend the total research budget to resume this checkpoint."
    elif research_budget.get("mode") != "continuous" and rounds_used >= max_ext_rounds:
        continue_blocked_reason = f"Maximum checkpoint research extension rounds reached ({rounds_used}/{max_ext_rounds})."
    can_continue = continue_blocked_reason is None

    queries = [str(it.get("query")) for it in iterations if isinstance(it, dict) and it.get("query")]
    if not queries and isinstance(research_trace.get("queries"), list):
        queries = [str(q.get("query")) for q in research_trace["queries"] if isinstance(q, dict) and q.get("query")]

    missing_reqs = list(pkg.get("missing_requirements") or state.missing_requirements or [])
    req_suff = list(pkg.get("requirement_sufficiency") or [])
    breakdown = akaa.get("sufficiency_breakdown") or pkg.get("sufficiency_breakdown") or {}
    gate_block_reason = (
        str(pkg.get("gate_block_reason") or akaa.get("gate_block_reason") or getattr(state, "gate_block_reason", "") or "")
    )
    evidence_counts = {
        "retrieved": int(sc.get("retrieved", 0) or 0),
        "evaluated": int(sc.get("evaluated", 0) or 0),
        "accepted": int(sc.get("accepted", 0) or 0),
        "rejected": int(sc.get("rejected", 0) or 0),
        "pending": int(sc.get("pending", 0) or 0),
        "insufficient": int(sc.get("insufficient", 0) or 0),
        "expired": int(sc.get("expired", 0) or 0),
        "ineligible": int(sc.get("ineligible", 0) or 0),
        "unmapped": int(sc.get("unmapped", 0) or 0),
        "evaluation_error": int(sc.get("evaluation_error", 0) or 0),
        "missing_requirements": int(sc.get("missing_requirements_count", sc.get("missing_requirements", len(missing_reqs))) or len(missing_reqs)),
    }
    total_dom_reqs = len(spec.get("requirements") or [])
    completed_dom_reqs = int(breakdown.get("completed_requirements", sum(1 for r in req_suff if float(r.get("score", 0)) >= 1)))
    effective_sufficiency = akaa.get("sufficiency_status") or state.knowledge_sufficiency
    return {
        "sufficiency_status": effective_sufficiency,
        "sufficiency_detail_status": akaa.get("sufficiency_detail_status") or pkg.get("sufficiency_detail_status"),
        "gate_block_reason": gate_block_reason,
        "coverage": pkg.get("coverage", (akaa.get("decision") or {}).get("coverage", 0.0)),
        "coverage_computed": "coverage" in pkg or "coverage" in (akaa.get("decision") or {}),
        "threshold": policy_snap.get("sufficiency_threshold", 90),
        "domain_requirements_count": total_dom_reqs,
        "completed_requirements_count": completed_dom_reqs,
        "remaining_requirements_count": max(0, total_dom_reqs - completed_dom_reqs),
        "non_domain_requirements_count": len(spec.get("non_domain_requirements") or []),
        "contradictions_detected": int(breakdown.get("contradictions_detected", 0) or 0),
        "intent_analysis": akaa.get("intent_analysis") or pkg.get("intent_analysis") or spec.get("intent_analysis"),
        "domain_descriptors": akaa.get("domain_descriptors") or pkg.get("domain_descriptors") or spec.get("domain_descriptors") or [],
        "classification_version": int(akaa.get("classification_version") or spec.get("classification_version") or getattr(state, "classification_version", 1) or 1),
        "requirement_sufficiency": req_suff,
        "non_domain_requirements": pkg.get("non_domain_requirements") or [],
        "evidence_counts": evidence_counts,
        "missing_requirements": missing_reqs,
        "critical_missing_ids": list(state.critical_missing_ids or []),
        "discovered_evidence": discovered[:24],
        "evidence_library": evidence_library[:WORKSPACE_EVIDENCE_LIMIT],
        "research": {
            "mode": research_budget.get("mode") or policy_snap.get("research_mode") or "standard",
            "iterations_count": len(iterations),
            "iterations": iterations[-20:],
            "queries": queries,
            "rejected_queries": akaa.get("rejected_queries") or [],
            "strategy_changes": akaa.get("strategy_changes") or [],
            "coverage_history": akaa.get("coverage_history") or [],
            "stagnation": akaa.get("stagnation"),
            "budget": research_budget,
            "sources_found": len((ev or {}).get("sources") or []),
            "termination": termination or None,
            "stop_reason": _TERMINATION_LABELS.get(termination, termination or "Not run"),
            "limits_reached": list(research_trace.get("limits_reached") or []),
            "provider": research_trace.get("provider"),
            "continue_research_rounds": rounds_used,
            "max_continue_research_rounds": max_ext_rounds,
            "can_continue_research": can_continue,
            "continue_research_blocked_reason": continue_blocked_reason,
        },
        "learning_events": (akaa.get("learning_events") or [])[-40:],
        "verifier_diagnostics": akaa.get("verifier_diagnostics"),
        "limitations": list(pkg.get("limitations") or (ev or {}).get("limitations") or []),
    }


def _extract_pipeline_view(job) -> dict:
    ckpt = job.learning_checkpoint if isinstance(job.learning_checkpoint, dict) else None
    state = init_pipeline_state(job.id, restored_blob=ckpt)
    ordered = [st.model_dump(mode="json") for st in state.ordered_stages()]
    failed_stage = next((st["stage_id"] for st in ordered if st["status"] in ("failed", "blocked")), None)
    gate_diag = _build_learning_gate_diagnostics(state, job)
    return {
        "stages": sanitize_value(ordered),
        "current_stage": state.current_stage,
        "failed_stage": failed_stage,
        "context_budget": state.context_budget or None,
        "brief_consolidation": state.brief_consolidation,
        "provider_failovers": [f.model_dump(mode="json") for f in state.provider_failovers],
        "backend_confirmed": bool(state.backend_confirmed and job.state == "completed" and job.result is not None),
        "knowledge_sufficiency": state.knowledge_sufficiency,
        "missing_requirements": state.missing_requirements,
        "critical_missing_ids": state.critical_missing_ids,
        "gate_block_reason": getattr(state, "gate_block_reason", "") or (gate_diag or {}).get("gate_block_reason", ""),
        "learning_gate_override": state.learning_gate_override,
        "draft_status": state.draft_status,
        "learning_gate_diagnostics": sanitize_value(gate_diag),
        "can_continue_research": bool((gate_diag or {}).get("research", {}).get("can_continue_research")),
    }


def build_architect_failure_payload(
    error_code: str | None,
    raw_error: str | None = None,
    *,
    stage: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    base_failure: dict | None = None,
) -> dict:
    """Return a structured, user-actionable failure payload for failed Architect jobs."""
    base = dict(base_failure or {})
    code = str(error_code or base.get("error_code") or "ARCHITECT_FAILED")
    raw_msg = str(raw_error or base.get("message") or "").strip()
    effective_stage = stage or base.get("stage")
    effective_provider = provider or base.get("provider")
    effective_model = model or base.get("model")

    reason_map = {
        "ARCHITECT_REPAIR_EXHAUSTED": "The selected model could not produce a valid multi-agent blueprint after automatic repair attempts.",
        "ARCHITECT_TOKEN_BUDGET": "The prompt or knowledge context exceeded the selected model's effective context or output budget.",
        "ARCHITECT_TIMEOUT": "The Architect job exceeded its configured time limit before completing all stages.",
        "ARCHITECT_TIMED_OUT": "The Architect job exceeded its configured time limit before completing all stages.",
        "ARCHITECT_INTERRUPTED": "The Architect background worker stopped before completing this job.",
        "PROVIDER_RATE_LIMIT": "The AI provider temporarily rate-limited requests during team design.",
        "PROVIDER_AUTH_ERROR": "Authentication with the selected AI provider failed.",
        "PROVIDER_UNAVAILABLE": "The selected AI provider was temporarily unreachable.",
        "LIFECYCLE_KNOWLEDGE_GATE": "Knowledge sufficiency gate paused team design because required domain evidence is still incomplete.",
    }
    reason = str(base.get("reason") or reason_map.get(code) or (
        f"Team Architect failed during stage '{effective_stage}'."
        if effective_stage
        else "Team Architect could not complete team design."
    ))
    message = raw_msg or reason

    suggested_actions: list[dict[str, str]] = [
        {
            "action": "retry",
            "label": "Retry team design",
            "description": "Re-run the Architect job from the latest checkpoint.",
        },
        {
            "action": "switch_model",
            "label": "Switch Architect model",
            "description": "Select a model with stronger structured-JSON output or larger context window.",
        },
        {
            "action": "refine_brief",
            "label": "Refine brief or constraints",
            "description": "Clarify the objective, roles, or team size constraints (at least 3 agents: Root, Manager, Specialist) and try again.",
        },
    ]
    if code == "PROVIDER_RATE_LIMIT":
        suggested_actions.insert(0, {
            "action": "wait_and_retry",
            "label": "Wait for rate-limit cooldown and retry",
            "description": "Wait briefly for provider quota recovery or switch to another provider.",
        })
    elif code == "ARCHITECT_TOKEN_BUDGET":
        suggested_actions.insert(0, {
            "action": "adjust_context_budget",
            "label": "Increase context limit or shorten brief",
            "description": "Raise the model context limit in Runtime Settings, shorten the brief, or pick a larger-context model.",
        })

    return sanitize_value({
        **base,
        "error_code": code,
        "message": message,
        "reason": reason,
        **({"stage": effective_stage} if effective_stage else {}),
        **({"provider": effective_provider} if effective_provider else {}),
        **({"model": effective_model} if effective_model else {}),
        "suggested_actions": suggested_actions,
    })


def status(job):
    terminal = job.state in TERMINAL
    raw_failure = next((entry.get("failure") for entry in reversed(job.history) if entry.get("failure")), None)
    pipeline_view = _extract_pipeline_view(job)
    failed_stage_obj = next(
        (st for st in pipeline_view["stages"] if st.get("stage_id") == pipeline_view["failed_stage"]),
        None,
    )
    stage_err = (failed_stage_obj or {}).get("error_details") or {}
    failure = None
    if raw_failure or stage_err or job.state in {"failed", "timed_out", "interrupted"}:
        merged_failure = {
            **(raw_failure or {}),
            **({"stage": pipeline_view["failed_stage"]} if pipeline_view["failed_stage"] else {}),
            **({"provider": stage_err.get("provider") or (failed_stage_obj or {}).get("provider") or job.provider}
               if (stage_err.get("provider") or (failed_stage_obj or {}).get("provider") or job.provider) else {}),
            **({"model": stage_err.get("model") or (failed_stage_obj or {}).get("model") or job.model}
               if (stage_err.get("model") or (failed_stage_obj or {}).get("model") or job.model) else {}),
            **{k: v for k, v in stage_err.items() if v is not None},
        }
        if job.state == "blocked":
            failure = merged_failure
        else:
            inferred_code = (
                merged_failure.get("error_code")
                or merged_failure.get("code")
                or (f"ARCHITECT_{job.state.upper()}" if job.state in {"failed", "timed_out", "interrupted"} else "ARCHITECT_FAILED")
            )
            failure = build_architect_failure_payload(
                inferred_code,
                job.error or merged_failure.get("message"),
                stage=merged_failure.get("stage"),
                provider=merged_failure.get("provider"),
                model=merged_failure.get("model"),
                base_failure=merged_failure,
            )
    ks = pipeline_view["knowledge_sufficiency"]
    override = pipeline_view["learning_gate_override"]
    if ks == "BLOCKED" and isinstance(override, dict) and override.get("approved"):
        suff_detail = "OVERRIDDEN_WITH_GAPS"
    elif ks == "NOT_REQUIRED":
        suff_detail = "NOT_REQUIRED"
    elif ks == "READY":
        suff_detail = "SUFFICIENT"
    elif ks == "BLOCKED":
        suff_detail = "BLOCKED"
    elif ks == "READY_WITH_GAPS":
        suff_detail = "INSUFFICIENT"
    else:
        suff_detail = "DISABLED"
    has_resumable_ckpt = bool(job.learning_checkpoint or job.policy.get("_request_payload"))
    return {
        "id": job.id,
        "state": job.state,
        "provider": job.provider,
        "model": job.model,
        "created_at": utc(job.created_at),
        "deadline": utc(job.deadline),
        "attempt": job.attempt,
        "refresh_ms": job.policy.get("refresh_ms", 800),
        "history": sanitize_value(job.history),
        "result": job.result,
        "error": job.error,
        "finished_at": utc(job.heartbeat) if terminal else None,
        "failure": failure,
        "learning_enabled": job.policy.get("_learning_enabled"),
        "can_resume": bool(has_resumable_ckpt and job.state in RESUMABLE),
        "can_pause": bool(not terminal and job.policy.get("_learning_enabled")),
        "can_stop": bool(not terminal),
        "can_extend_budget": bool(job.state in {"blocked", "paused", "stopped"} and job.policy.get("_learning_enabled")),
        "can_override_gate": bool(job.state in {"blocked", "paused", "stopped"} and pipeline_view["knowledge_sufficiency"] == "BLOCKED"),
        "can_continue_research": pipeline_view["can_continue_research"],
        "stages": pipeline_view["stages"],
        "current_stage": pipeline_view["current_stage"],
        "failed_stage": pipeline_view["failed_stage"],
        "context_budget": pipeline_view["context_budget"],
        "brief_consolidation": pipeline_view["brief_consolidation"],
        "provider_failovers": pipeline_view["provider_failovers"],
        "backend_confirmed": pipeline_view["backend_confirmed"],
        "knowledge_sufficiency": pipeline_view["knowledge_sufficiency"],
        "sufficiency_detail_status": suff_detail,
        "gate_block_reason": pipeline_view["gate_block_reason"],
        "missing_requirements": pipeline_view["missing_requirements"],
        "critical_missing_ids": pipeline_view["critical_missing_ids"],
        "learning_gate_override": pipeline_view["learning_gate_override"],
        "learning_gate_diagnostics": pipeline_view["learning_gate_diagnostics"],
        "draft_status": pipeline_view["draft_status"],
    }


def stages_progress(job) -> dict:
    view = _extract_pipeline_view(job)
    return {
        "job_id": job.id,
        "state": job.state,
        "current_stage": view["current_stage"],
        "failed_stage": view["failed_stage"],
        "backend_confirmed": view["backend_confirmed"],
        "knowledge_sufficiency": view["knowledge_sufficiency"],
        "gate_block_reason": view["gate_block_reason"],
        "missing_requirements": view["missing_requirements"],
        "critical_missing_ids": view["critical_missing_ids"],
        "learning_gate_override": view["learning_gate_override"],
        "learning_gate_diagnostics": view["learning_gate_diagnostics"],
        "can_continue_research": view["can_continue_research"],
        "draft_status": view["draft_status"],
        "context_budget": view["context_budget"],
        "brief_consolidation": view["brief_consolidation"],
        "provider_failovers": view["provider_failovers"],
        "stages": view["stages"],
    }


def stage_detail(job, stage_id: str) -> dict:
    if stage_id not in CANONICAL_STAGE_IDS:
        raise ResourceNotFoundError(f"Unknown stage '{stage_id}'")
    view = _extract_pipeline_view(job)
    found = next((st for st in view["stages"] if st["stage_id"] == stage_id), None)
    if found is None:
        raise ResourceNotFoundError(f"Stage '{stage_id}' not found")
    return {
        "job_id": job.id,
        "job_state": job.state,
        "stage": found,
        "provider_failovers": [f for f in view["provider_failovers"] if f.get("stage_id") == stage_id],
    }


def final_proposal(job) -> dict:
    if job.state != "completed" or job.result is None:
        raise RunRequestError(
            "ARCHITECT_PROPOSAL_NOT_READY",
            f"Proposal is not ready (job state: {job.state}).",
            status_code=409,
        )
    view = _extract_pipeline_view(job)
    if not view["backend_confirmed"] and not (job.result.get("proposal") or {}).get("backend_confirmed", True):
        raise RunRequestError(
            "ARCHITECT_NOT_CONFIRMED",
            "Team Definition has not passed backend validation.",
            status_code=409,
        )
    return job.result


def _close_learning_audit(db, job, state):
    from backend.models.knowledge import KnowledgeAudit

    identifier = next(
        (event["diagnostics"]["akaa_audit_id"] for event in reversed(job.history)
         if "akaa_audit_id" in event.get("diagnostics", {})),
        None,
    )
    if not identifier:
        return
    audit = db.get(KnowledgeAudit, identifier)
    if audit and audit.owner_id == job.owner and audit.result.get("team_validation") == "pending":
        audit.result = {**audit.result, "team_validation": state}
        if audit.result.get("termination") == "in_progress":
            audit.result = {**audit.result, "termination": state}


def cancel(db, job):
    changed = db.execute(
        update(ArchitectJob)
        .where(ArchitectJob.id == job.id, ArchitectJob.state.not_in(TERMINAL))
        .values(state="cancelled", result=None)
    )
    if changed.rowcount:
        _close_learning_audit(db, job, "cancelled")
    db.commit()
    with _condition:
        event = _pending.get(job.id) or _active.get(job.id)
        if event is not None:
            event.set()
        _condition.notify_all()
    db.refresh(job)
    return status(job)


def _learning_digest(payload):
    return sha256(payload.model_dump_json(exclude={"architect_model_id", "preferred_model_id"}).encode()).hexdigest()


def submit(db, user, payload, submission, resume_from=None):
    digest = sha256(payload.model_dump_json(exclude={"learning"} if payload.learning is None else None).encode()).hexdigest()
    checkpoint = None
    if resume_from:
        source = owned(db, user, resume_from)
        compatible = source.digest == digest or source.policy.get("_learning_digest") == _learning_digest(payload)
        if not compatible or not status(source)["can_resume"]:
            raise RunRequestError("LEARNING_RESUME_CONFLICT", "Use the original inputs to resume this job.", status_code=409)
        checkpoint = source.learning_checkpoint
        if isinstance(checkpoint, dict):
            checkpoint = {key: val for key, val in checkpoint.items() if key != "live_learning"}
    with _condition:
        prior = db.scalar(select(ArchitectJob).where(ArchitectJob.owner == user.id, ArchitectJob.submission == submission))
        if prior:
            if prior.digest != digest:
                raise RunRequestError("SUBMISSION_CONFLICT", "Submission key already used for another request.", status_code=409)
            return status(prior)
        catalog = available_catalog(db, user)
        model = next((m for m in catalog.models if m.id == payload.architect_model_id and m.architect_eligible), None)
        if model is None:
            raise RunRequestError("ARCHITECT_MODEL_REQUIRED", "Select an authorized qualified Architect model.")
        policy = {
            **provider_policy(db, model.provider_connection_id, model.id),
            "_learning_enabled": payload.learning is not None,
            "_learning_digest": _learning_digest(payload),
            "_request_payload": payload.model_dump(mode="json"),
        }
        if len(_pending) + len(_active) >= policy["job_workers"] + policy["job_queue"]:
            raise RunRequestError("ARCHITECT_BUSY", "The generation queue is full. Try again later.", status_code=503)
        now = utc_now()
        job = ArchitectJob(
            owner=user.id,
            submission=submission,
            digest=digest,
            state="queued",
            provider=model.provider_name,
            model=model.model_id,
            policy=policy,
            deadline=now + timedelta(seconds=policy["architect_seconds"]),
            learning_checkpoint=checkpoint,
            history=[{"state": "queued", "at": now.isoformat(), "attempt": 0}],
        )
        db.add(job)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            duplicate = db.scalar(select(ArchitectJob).where(
                ArchitectJob.owner == user.id, ArchitectJob.submission == submission,
            ))
            if duplicate and duplicate.digest == digest:
                return status(duplicate)
            raise RunRequestError("SUBMISSION_CONFLICT", "Conflicting generation submission.", status_code=409) from None
        identity = job.id
        event = Event()
        _pending[identity] = event
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        Thread(
            target=_run,
            args=(factory, identity, payload, event, policy, None),
            daemon=True,
            name="architect-generation",
        ).start()
        return status(job)


def _restart_job_from_checkpoint(
    db,
    user,
    job,
    *,
    retry_stage: str | None = None,
    architect_model_id: str | None = None,
    preferred_model_id: str | None = None,
    learning_gate_override=None,
    continue_research: bool = False,
):
    """Resume or retry a failed/interrupted/blocked job in-place from its latest valid stage checkpoint."""
    if retry_stage is not None and retry_stage not in CANONICAL_STAGE_IDS:
        raise ResourceNotFoundError(f"Unknown stage '{retry_stage}'")
    if job.state not in RESUMABLE:
        raise RunRequestError(
            "ARCHITECT_JOB_NOT_RESUMABLE",
            f"Job cannot be resumed or retried in state '{job.state}'.",
            status_code=409,
        )
    if job.state == "blocked" and retry_stage is None and learning_gate_override is None and not continue_research:
        raise RunRequestError(
            "LEARNING_GATE_OVERRIDE_REQUIRED",
            "Knowledge Sufficiency is BLOCKED. Continue research from checkpoint (continue_research=true) or provide an explicit learning_gate_override (approved=true and reason) to proceed as a Draft With Unresolved Gaps.",
            status_code=409,
        )
    raw_req = job.policy.get("_request_payload")
    if not raw_req and isinstance(job.learning_checkpoint, dict):
        raw_req = job.learning_checkpoint.get("request_payload")
    if not raw_req:
        raise RunRequestError(
            "ARCHITECT_CHECKPOINT_MISSING",
            "No saved request snapshot is available for this job. Submit a new request.",
            status_code=409,
        )
    updated_req = dict(raw_req)
    if architect_model_id:
        updated_req["architect_model_id"] = architect_model_id
    if preferred_model_id is not None:
        updated_req["preferred_model_id"] = preferred_model_id
    if learning_gate_override is not None:
        updated_req["learning_gate_override"] = (
            learning_gate_override.model_dump(mode="json")
            if hasattr(learning_gate_override, "model_dump")
            else learning_gate_override
        )
    payload = ArchitectRequest.model_validate(updated_req)

    with _condition:
        if job.id in _pending or job.id in _active:
            raise RunRequestError("ARCHITECT_JOB_ACTIVE", "This job is already running.", status_code=409)
        catalog = available_catalog(db, user)
        model = next((m for m in catalog.models if m.id == payload.architect_model_id and m.architect_eligible), None)
        if model is None:
            raise RunRequestError("ARCHITECT_MODEL_REQUIRED", "Select an authorized qualified Architect model.")
        new_policy = {
            **provider_policy(db, model.provider_connection_id, model.id),
            "_learning_enabled": payload.learning is not None,
            "_learning_digest": _learning_digest(payload),
            "_request_payload": payload.model_dump(mode="json"),
        }
        if len(_pending) + len(_active) >= new_policy["job_workers"] + new_policy["job_queue"]:
            raise RunRequestError("ARCHITECT_BUSY", "The generation queue is full. Try again later.", status_code=503)

        # Preserve completed upstream stage checkpoints; invalidate only from retry_stage if requested
        ckpt_state = init_pipeline_state(
            job.id,
            request_payload=payload.model_dump(mode="json"),
            restored_blob=job.learning_checkpoint if isinstance(job.learning_checkpoint, dict) else None,
        )
        if continue_research:
            if payload.learning is None or not payload.learning.external_research:
                raise RunRequestError(
                    "RESEARCH_CONTINUATION_UNAVAILABLE",
                    "External research is disabled for this job; enable external research or provide an explicit override.",
                    status_code=409,
                )
            from backend.learning.store import policy as learning_policy_fn
            max_ext = int(getattr(learning_policy_fn(db), "max_budget_extensions", MAX_CONTINUE_RESEARCH_ROUNDS) or MAX_CONTINUE_RESEARCH_ROUNDS)
            gate_diag = _build_learning_gate_diagnostics(ckpt_state, job) or {}
            res_info = gate_diag.get("research") or {}
            mode = payload.learning.research_mode or learning_policy_fn(db).research_mode
            continuous = mode == "continuous"
            adding_budget = bool(ckpt_state.budget_extension)
            if ckpt_state.continue_research_rounds >= max_ext and (not continuous or adding_budget):
                raise RunRequestError(
                    "RESEARCH_BUDGET_EXHAUSTED",
                    f"Checkpoint research extension limit reached ({ckpt_state.continue_research_rounds}/{max_ext} rounds).",
                    status_code=409,
                )
            if continuous and res_info.get("termination") in {"research_budget", "research_deadline"} and not adding_budget:
                raise RunRequestError(
                    "RESEARCH_BUDGET_EXHAUSTED",
                    "Extend the total research budget to resume this checkpoint.",
                    status_code=409,
                )
            if not res_info.get("can_continue_research") and job.state not in {"paused", "stopped"} and not (
                continuous and ckpt_state.research_checkpoint and job.state in {"interrupted", "timed_out", "failed"}
            ) and not (continuous and adding_budget):
                raise RunRequestError(
                    "RESEARCH_CONTINUATION_UNAVAILABLE",
                    str(res_info.get("continue_research_blocked_reason") or "Additional research cannot be continued from this checkpoint."),
                    status_code=409,
                )
            if not continuous or adding_budget:
                ckpt_state.continue_research_rounds += 1
            ckpt_state.continue_research_requested = True
            ckpt_state.invalidate_from("learning_retrieval")
        elif retry_stage:
            ckpt_state.invalidate_from(retry_stage)

        now = utc_now()
        action_label = (
            f"continue_research_round_{ckpt_state.continue_research_rounds}"
            if continue_research
            else f"retrying:{retry_stage}"
            if retry_stage
            else "learning_gate_override_resumed"
            if learning_gate_override is not None
            else "resumed"
        )
        history = [
            *job.history[-63:],
            {"state": "queued", "at": now.isoformat(), "attempt": job.attempt, "diagnostics": {"action": action_label}},
        ]
        changed = db.execute(
            update(ArchitectJob)
            .where(ArchitectJob.id == job.id, ArchitectJob.state.in_(RESUMABLE))
            .values(
                state="queued",
                provider=model.provider_name,
                model=model.model_id,
                policy=new_policy,
                deadline=now + timedelta(seconds=new_policy["architect_seconds"]),
                heartbeat=now,
                error=None,
                result=None,
                learning_checkpoint=ckpt_state.model_dump(mode="json"),
                history=history,
            )
        )
        if not changed.rowcount:
            raise RunRequestError("ARCHITECT_JOB_NOT_RESUMABLE", "Job state changed concurrently.", status_code=409)
        db.commit()
        db.refresh(job)

        event = Event()
        _pending[job.id] = event
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        Thread(
            target=_run,
            args=(factory, job.id, payload, event, new_policy, retry_stage),
            daemon=True,
            name="architect-generation",
        ).start()
        return status(job)


def pause_job(db, job):
    """Request graceful pause of an active research job, preserving all prior findings (Part 10)."""
    if job.state in TERMINAL:
        return status(job)
    with _condition:
        pause_ev = _pause_events.get(job.id)
        if pause_ev is not None:
            pause_ev.set()
        if job.id in _pending:
            # Queued job not started yet -> transition immediately to paused
            queued_event = _pending.pop(job.id, None)
            if queued_event is not None:
                queued_event.set()
            now = utc_now()
            db.execute(
                update(ArchitectJob)
                .where(ArchitectJob.id == job.id, ArchitectJob.state.not_in(TERMINAL))
                .values(
                    state="paused",
                    error="Research paused by user before start. Click Resume Research to continue.",
                    heartbeat=now,
                    history=[*job.history[-63:], {"state": "paused", "at": now.isoformat(), "attempt": job.attempt, "diagnostics": {"action": "paused_by_user"}}],
                )
            )
            db.commit()
            _condition.notify_all()
    db.refresh(job)
    return status(job)


def stop_job(db, job):
    """Stop active research without dispatching new queries, preserving checkpoint & evidence (Part 10)."""
    if job.state in TERMINAL:
        return status(job)
    with _condition:
        stop_ev = _stop_events.get(job.id)
        if stop_ev is not None:
            stop_ev.set()
        if job.id in _pending:
            queued_event = _pending.pop(job.id, None)
            if queued_event is not None:
                queued_event.set()
            now = utc_now()
            db.execute(
                update(ArchitectJob)
                .where(ArchitectJob.id == job.id, ArchitectJob.state.not_in(TERMINAL))
                .values(
                    state="stopped",
                    error="Research stopped by user. Preserved checkpoint remains inspectable.",
                    heartbeat=now,
                    history=[*job.history[-63:], {"state": "stopped", "at": now.isoformat(), "attempt": job.attempt, "diagnostics": {"action": "stopped_by_user"}}],
                )
            )
            db.commit()
            _condition.notify_all()
    db.refresh(job)
    return status(job)


def extend_research_budget(
    db,
    user,
    job,
    *,
    extra_iterations: int = 3,
    extra_queries: int = 4,
    extra_documents: int = 6,
    extra_seconds: int = 45,
    research_mode: str | None = None,
    resume_now: bool = True,
):
    """Extend research budget within system safety caps and optionally resume from checkpoint (Part 6.3 & 10)."""
    from backend.learning.store import policy as learning_policy_fn

    if job.state not in RESUMABLE:
        raise RunRequestError(
            "ARCHITECT_JOB_NOT_RESUMABLE",
            f"Budget can only be extended when job is paused, stopped, or blocked (current: '{job.state}').",
            status_code=409,
        )
    max_ext = int(getattr(learning_policy_fn(db), "max_budget_extensions", MAX_CONTINUE_RESEARCH_ROUNDS) or MAX_CONTINUE_RESEARCH_ROUNDS)
    ckpt_state = init_pipeline_state(
        job.id,
        restored_blob=job.learning_checkpoint if isinstance(job.learning_checkpoint, dict) else None,
    )
    if ckpt_state.continue_research_rounds >= max_ext:
        raise RunRequestError(
            "RESEARCH_BUDGET_EXHAUSTED",
            f"Maximum budget extensions reached ({ckpt_state.continue_research_rounds}/{max_ext}).",
            status_code=409,
        )
    ckpt_state.budget_extension = {
        "extra_iterations": max(1, min(12, int(extra_iterations))),
        "extra_queries": max(1, min(16, int(extra_queries))),
        "extra_documents": max(1, min(24, int(extra_documents))),
        "extra_seconds": max(5, min(240, int(extra_seconds))),
    }
    raw_req = dict(job.policy.get("_request_payload") or ckpt_state.request_payload or {})
    if research_mode and isinstance(raw_req.get("learning"), dict):
        raw_req["learning"] = {**raw_req["learning"], "research_mode": research_mode}
    new_policy = {**(job.policy or {}), "_request_payload": raw_req}
    ckpt_state.request_payload = raw_req
    db.execute(
        update(ArchitectJob)
        .where(ArchitectJob.id == job.id)
        .values(
            policy=new_policy,
            learning_checkpoint=ckpt_state.model_dump(mode="json"),
            history=[
                *job.history[-63:],
                {"state": job.state, "at": utc_now().isoformat(), "attempt": job.attempt,
                 "diagnostics": {"action": "extend_research_budget", **ckpt_state.budget_extension}},
            ],
        )
    )
    db.commit()
    db.refresh(job)
    if resume_now:
        return _restart_job_from_checkpoint(db, user, job, continue_research=True)
    return status(job)


def reclassify_job_domain(
    db,
    user,
    job,
    *,
    primary_domain: str,
    display_name: str | None = None,
    subdomains: list[str] | None = None,
    search_concepts: list[str] | None = None,
    excluded_contexts: list[str] | None = None,
    reason: str = "User corrected domain classification",
    resume_research: bool = True,
):
    """Correct domain classification, invalidate stale evidence mappings, and optionally restart research (Parts 2.3, 10, 11.2)."""
    from backend.learning.open_domain import (
        OpenDomainAnalysisPayload,
        apply_user_domain_override,
        deterministic_open_domain_analyse,
    )

    if job.state not in RESUMABLE:
        raise RunRequestError(
            "ARCHITECT_JOB_NOT_RESUMABLE",
            f"Pause or wait for the job to halt before reclassifying domain (current: '{job.state}').",
            status_code=409,
        )
    ckpt_state = init_pipeline_state(
        job.id,
        restored_blob=job.learning_checkpoint if isinstance(job.learning_checkpoint, dict) else None,
    )
    raw_req = dict(job.policy.get("_request_payload") or ckpt_state.request_payload or {})
    brief = str(raw_req.get("requirements") or "")
    base_payload = None
    if isinstance(ckpt_state.open_domain_override, dict):
        try:
            base_payload = OpenDomainAnalysisPayload.model_validate(ckpt_state.open_domain_override)
        except Exception:
            base_payload = None
    if base_payload is None:
        base_payload = deterministic_open_domain_analyse(brief, max_agents=int(raw_req.get("max_agents") or 6))

    updated_payload = apply_user_domain_override(
        base_payload,
        primary_domain=primary_domain,
        display_name=display_name,
        subdomains=subdomains,
        search_concepts=search_concepts,
        excluded_contexts=excluded_contexts,
        reason=reason,
    )
    # Scoped invalidation: clear stale evidence/mappings from the previous wrong domain while preserving original brief & request!
    ckpt_state.research_checkpoint = None
    ckpt_state.open_domain_override = updated_payload.model_dump(mode="json")
    ckpt_state.classification_version = updated_payload.intent.classification_version
    ckpt_state.evidence = None
    ckpt_state.missing_requirements = []
    ckpt_state.critical_missing_ids = []
    ckpt_state.gate_block_reason = ""
    ckpt_state.continue_research_rounds = 0
    ckpt_state.invalidate_from("learning_retrieval")

    db.execute(
        update(ArchitectJob)
        .where(ArchitectJob.id == job.id)
        .values(
            learning_checkpoint=ckpt_state.model_dump(mode="json"),
            history=[
                *job.history[-63:],
                {"state": job.state, "at": utc_now().isoformat(), "attempt": job.attempt,
                 "diagnostics": {
                     "action": "domain_reclassified",
                     "primary_domain": updated_payload.intent.primary_domain.domain_name,
                     "classification_version": updated_payload.intent.classification_version,
                     "reason": reason[:200],
                 }},
            ],
        )
    )
    db.commit()
    db.refresh(job)
    if resume_research:
        return _restart_job_from_checkpoint(db, user, job, retry_stage="learning_retrieval")
    return status(job)


def resume_job(
    db,
    user,
    job,
    *,
    architect_model_id: str | None = None,
    preferred_model_id: str | None = None,
    learning_gate_override=None,
    continue_research: bool = False,
):
    checkpoint = job.learning_checkpoint or {}
    auto_continue = continue_research or (
        learning_gate_override is None
        and bool((job.policy or {}).get("_learning_enabled"))
        and (
            job.state in {"paused", "stopped"}
            or (job.state in {"interrupted", "timed_out", "failed"} and checkpoint.get("research_checkpoint")
                and checkpoint.get("current_stage") in CANONICAL_STAGE_IDS[:3])
        )
    )
    return _restart_job_from_checkpoint(
        db,
        user,
        job,
        retry_stage=None,
        architect_model_id=architect_model_id,
        preferred_model_id=preferred_model_id,
        learning_gate_override=learning_gate_override,
        continue_research=auto_continue,
    )


def retry_failed_stage(db, user, job, stage_id: str, *, architect_model_id: str | None = None):
    return _restart_job_from_checkpoint(
        db, user, job, retry_stage=stage_id, architect_model_id=architect_model_id,
    )


def _run(factory, identity, payload, cancelled, policy, retry_stage=None):
    stopped = Event()
    pause_ev = Event()
    stop_ev = Event()
    with _condition:
        _pause_events[identity] = pause_ev
        _stop_events[identity] = stop_ev

    def _write_tx(fn):
        for attempt_idx in range(8):
            try:
                with _db_write_lock:
                    with factory.begin() as db:
                        return fn(db)
            except (OperationalError, DBAPIError):
                if attempt_idx >= 7:
                    raise
                sleep(0.02 * (attempt_idx + 1))

    def heartbeat():
        while not stopped.wait(policy["beat_seconds"]):
            def _beat(db):
                updated = db.execute(
                    update(ArchitectJob)
                    .where(ArchitectJob.id == identity, ArchitectJob.state.not_in(TERMINAL))
                    .values(heartbeat=utc_now())
                )
                return bool(updated.rowcount)

            try:
                alive = _write_tx(_beat)
            except OperationalError:
                continue
            if not alive:
                cancelled.set()
                with _condition:
                    _condition.notify_all()
                return

    def finish(state, result=None, error=None, code=None):
        def _do_finish(db):
            job = db.get(ArchitectJob, identity)
            if job is None or job.state in TERMINAL:
                return
            if state != "completed":
                _close_learning_audit(db, job, state)
            at = utc_now()
            entry = {"state": state, "at": at.isoformat(), "attempt": job.attempt}
            if code:
                recent = [row.get("diagnostics", {}) for row in job.history if row["attempt"] == job.attempt]
                data = {key: value for row in recent for key, value in row.items()}
                fields = {
                    "provider_category": "category",
                    "provider_http_status": "http_status",
                    "provider_retryable": "retryable",
                }
                entry["failure"] = {
                    "code": code,
                    "operation": data.get("operation", job.state),
                    **{output: data[key] for key, output in fields.items() if data.get(key) is not None},
                }
            db.execute(
                update(ArchitectJob)
                .where(ArchitectJob.id == identity, ArchitectJob.state.not_in(TERMINAL))
                .values(state=state, result=result, error=error, heartbeat=at, history=[*job.history[-63:], entry])
            )

        _write_tx(_do_finish)

    def phase(state, attempt, wait):
        def _do_phase(db):
            job = db.get(ArchitectJob, identity)
            if job is None or job.state in TERMINAL:
                cancelled.set()
                return
            safe_state = str(state)[:24]
            if (job.state, job.attempt) != (safe_state, attempt):
                entry = {"state": safe_state, "at": utc_now().isoformat(), "attempt": attempt}
                if wait is not None:
                    entry["wait_seconds"] = wait
                db.execute(
                    update(ArchitectJob)
                    .where(ArchitectJob.id == identity, ArchitectJob.state.not_in(TERMINAL))
                    .values(state=safe_state, attempt=attempt, history=[*job.history[-63:], entry], heartbeat=utc_now())
                )

        _write_tx(_do_phase)

    def detail(attempt, values, *, append=False):
        def _do_detail(db):
            job = db.get(ArchitectJob, identity)
            if job is None or job.state in TERMINAL:
                return
            entry = {"state": job.state, "at": utc_now().isoformat(), "attempt": attempt}
            if not append and job.history and job.history[-1].get("attempt") == attempt and job.history[-1]["state"] == job.state:
                entry = job.history[-1]
                history = job.history[:-1]
            else:
                history = job.history[-63:]
            entry = {**entry, "diagnostics": {**entry.get("diagnostics", {}), **values}}
            db.execute(
                update(ArchitectJob)
                .where(ArchitectJob.id == identity, ArchitectJob.state.not_in(TERMINAL))
                .values(history=[*history, entry], heartbeat=utc_now())
            )

        _write_tx(_do_detail)
        if values.get("learning_event") in {"learning.research.started", "learning.evidence.evaluated"}:
            from backend.services.conversation_events import research_event

            _write_tx(lambda db: research_event(db, identity, values["learning_event"]))

    def checkpoint(values):
        evidence = values.get("evidence") if isinstance(values, dict) else None
        if isinstance(evidence, dict) and "decision" in evidence:
            akaa = evidence.get("akaa") or {}
            detail(0, {
                "learning_decision": evidence["decision"],
                "learning_research": evidence.get("research"),
                "learning_matches": len(evidence.get("matches", [])),
                "learning_sources": len(evidence.get("sources", [])),
                "learning_candidates": evidence.get("candidate_count", 0),
                "learning_rejected": evidence.get("rejected_count", 0),
                "learning_selected": len(evidence.get("selected_case_ids", [])),
                "learning_queries": evidence.get("queries_attempted", 0),
                "learning_elapsed_ms": evidence.get("elapsed_ms", 0),
                "learning_retained": len(akaa.get("retained_ids", ())),
                **({"akaa_audit_id": akaa["audit_id"]} if "audit_id" in akaa else {}),
            })

        def _do_checkpoint(db):
            db.execute(
                update(ArchitectJob)
                .where(ArchitectJob.id == identity, ArchitectJob.state.not_in(TERMINAL))
                .values(learning_checkpoint=values, heartbeat=utc_now())
            )

        _write_tx(_do_checkpoint)

    phase.detail = detail
    phase.event = lambda attempt, values: detail(attempt, values, append=True)
    phase.checkpoint = checkpoint

    try:
        with factory() as db:
            job = db.get(ArchitectJob, identity)
            owner = job.owner
            saved_checkpoint = job.learning_checkpoint
            end = monotonic() + (utc(job.deadline) - utc_now()).total_seconds()
        Thread(target=heartbeat, daemon=True, name="architect-heartbeat").start()
        with _condition:
            while not cancelled.is_set() and monotonic() < end:
                if next(iter(_pending), None) == identity and len(_active) < policy["job_workers"]:
                    _active[identity] = _pending.pop(identity)
                    _condition.notify_all()
                    break
                _condition.wait(max(0, end - monotonic()))
        if monotonic() >= end:
            finish("timed_out", error="Generation deadline expired while queued.")
            return
        if cancelled.is_set():
            return
        phase("running", 0, None)
        with factory() as db:
            user = db.get(User, owner)
            if not user or not user.is_active or not AuthService.has_permission(user, "manage_trees_agents"):
                finish("failed", error="Generation permission is no longer available.")
                return
            from backend.services.team_lifecycle import check_architect
            check_architect(db, db.get(ArchitectJob, identity), payload)
            result = TeamArchitect(db, user).generate_multistage(
                payload,
                cancelled,
                job_id=identity,
                policy=policy,
                deadline=end,
                progress=phase,
                pipeline_checkpoint=saved_checkpoint,
                retry_stage=retry_stage,
                pause_requested=pause_ev,
                stop_requested=stop_ev,
            )
        if monotonic() >= end:
            finish("timed_out", error="Generation deadline expired.")
        elif not cancelled.is_set():
            finish("completed", result=result.model_dump(mode="json"))
    except RunRequestError as exc:
        state = {
            "ARCHITECT_TIMEOUT": "timed_out",
            "ARCHITECT_CANCELLED": "cancelled",
            "LEARNING_GATE_BLOCKED": "blocked",
            "RESEARCH_PAUSED": "paused",
            "RESEARCH_STOPPED": "stopped",
        }.get(exc.error_code, "failed")
        finish(state, error=str(exc), code=exc.error_code)
    except Exception:
        finish("failed", error="Generation stopped unexpectedly. Check the model connection and retry.", code="ARCHITECT_INTERNAL")
    finally:
        stopped.set()
        with _condition:
            _pending.pop(identity, None)
            _active.pop(identity, None)
            _pause_events.pop(identity, None)
            _stop_events.pop(identity, None)
            _condition.notify_all()
