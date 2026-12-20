"""Bounded, read-only projections of Studio's existing operational telemetry."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from time import monotonic

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from backend.core.public_api import active_sse_connections
from backend.models.experience import ExperienceCase
from backend.models.knowledge import KnowledgeAudit, KnowledgeItem
from backend.models.tool import ToolConnection
from backend.services.operational_metrics import api_metrics, percentiles
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.run import Run, TraceEvent
from backend.models.tree import Tree
from backend.models.runtime_policy import ArchitectJob, QualificationJob, RuntimePolicy
from backend.services.architect_jobs import TERMINAL as ARCHITECT_TERMINAL
from backend.services.async_runs import run_worker_snapshot
from backend.services.runtime_policy import provider_policy, QUOTA_KEYS


EVENT_TYPES = (
    "provider.rate_limited", "provider.retry.scheduled", "provider.retry.stopped",
    "execution.recovery.started", "execution.recovery.completed", "execution.recovery.blocked",
    "execution.failed",
)
SAMPLE_LIMIT = 3000
CATALOGUE_LIMIT = 100


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _short(value):
    return value[:300] if isinstance(value, str) else None


def _metadata(event):
    return (event.payload_json or {}).get("metadata") or {}


HISTORY_BUCKET_HOURS = {1: 1 / 12, 24: 2, 168: 24, 720: 24}


def _run_history(db, now, hours):
    bucket_seconds = round(HISTORY_BUCKET_HOURS[hours] * 3600)
    terminal = ("completed", "failed", "cancelled")
    timestamp = func.coalesce(Run.finished_at, Run.created_at)
    rows = db.execute(select(timestamp, Run.status, Run.duration_ms).where(
        timestamp >= now - timedelta(hours=hours), Run.status.in_(terminal),
    ).order_by(timestamp.desc(), Run.id).limit(SAMPLE_LIMIT + 1)).all()
    buckets = defaultdict(Counter)
    durations = []
    totals = Counter()
    for at, state, duration in rows[:SAMPLE_LIMIT]:
        totals[state] += 1
        if duration is not None and duration >= 0:
            durations.append(duration)
        stamp = int(_utc(at).timestamp())
        start = datetime.fromtimestamp(stamp - stamp % bucket_seconds, tz=timezone.utc)
        buckets[start][state] += 1
    return {
        "hours": hours, "bucket_seconds": bucket_seconds, "limited": len(rows) > SAMPLE_LIMIT,
        "totals": {state: totals[state] for state in terminal},
        "duration_sample": len(durations), "duration_ms": percentiles(durations),
        "buckets": [{"at": start, "completed": counts["completed"], "failed": counts["failed"],
                     "cancelled": counts["cancelled"]} for start, counts in sorted(buckets.items())],
    }


def _activity_jobs(db, viewer_id):
    rows = db.execute(select(Run.id, Run.status, Run.started_at, Tree.name).join(Tree).where(
        Run.status.in_(("pending", "running", "cancellation_requested")),
    ).order_by(Run.created_at).limit(20))
    jobs = [{"id": job_id, "kind": "run", "state": state, "started_at": _utc(started),
             "title": name, "can_open": True} for job_id, state, started, name in rows]
    rows = db.execute(select(ArchitectJob.id, ArchitectJob.state, ArchitectJob.created_at,
                             ArchitectJob.provider, ArchitectJob.model, ArchitectJob.owner).where(
        ArchitectJob.state.not_in(tuple(state for state in ARCHITECT_TERMINAL if state != "paused")),
    ).order_by(ArchitectJob.created_at.desc()).limit(20))
    jobs.extend({"id": job_id, "kind": "research" if state in ("researching", "paused") else "architect",
                 "state": state, "started_at": _utc(started), "provider": _short(provider), "model": _short(model),
                 "can_open": owner == viewer_id} for job_id, state, started, provider, model, owner in rows)
    return jobs


TRAFFIC_EVENTS = (
    "provider.request.dispatched", "provider.request.completed", "provider.request.failed",
    "provider.rate_limited", "provider.retry.scheduled", "provider.usage.reconciled",
)
TOOL_EVENT_ROLES = ("root", "manager", "specialist")


def _provider_history(db, now, hours):
    cutoff = now - timedelta(hours=hours)
    events = list(db.scalars(select(TraceEvent).where(
        TraceEvent.created_at >= cutoff, TraceEvent.event_type.in_(TRAFFIC_EVENTS),
    ).order_by(TraceEvent.created_at.desc(), TraceEvent.id).limit(SAMPLE_LIMIT + 1)))
    families = {}
    dispatches = {}
    durations = defaultdict(list)
    for event in reversed(events[:SAMPLE_LIMIT]):
        data = _metadata(event)
        family = _short(data.get("provider"))
        if not family:
            continue
        entry = families.setdefault(family, {"family": family, "requests": 0, "completed": 0,
            "failed": 0, "rate_limits": 0, "retries": 0, "reported_tokens": None, "last_success": None})
        request_id, attempt = data.get("traffic_request_id"), data.get("attempt")
        key = (event.run_id, family, request_id, attempt) if isinstance(request_id, str) and type(attempt) is int else None
        kind = event.event_type
        at = _utc(event.created_at)
        if kind == "provider.request.dispatched":
            entry["requests"] += 1
            if key:
                dispatches[key] = at
        elif kind == "provider.retry.scheduled":
            entry["retries"] += 1
        elif kind == "provider.usage.reconciled":
            tokens = data.get("total_tokens")
            if type(tokens) is int and tokens >= 0:
                entry["reported_tokens"] = (entry["reported_tokens"] or 0) + tokens
        else:
            if kind == "provider.request.completed":
                entry["completed"] += 1
                entry["last_success"] = at
            else:
                entry["failed"] += 1
                entry["rate_limits"] += int(kind == "provider.rate_limited")
            started = dispatches.pop(key, None) if key else None
            if started is not None and at >= started:
                durations[family].append((at - started).total_seconds() * 1000)
    for family, entry in families.items():
        entry["duration_sample"] = len(durations[family])
        entry["duration_ms"] = percentiles(durations[family])
    return {"hours": hours, "limited": len(events) > SAMPLE_LIMIT, "families": sorted(families.values(),
            key=lambda row: (-row["requests"], row["family"]))[:CATALOGUE_LIMIT]}


def _infrastructure_metrics(db, now, hours):
    begin = monotonic()
    db.execute(text("SELECT 1"))
    probe_ms = round((monotonic() - begin) * 1000, 2)
    pool = getattr(db.get_bind(), "pool", None)
    connection_usage = ({
        "checked_out": pool.checkedout(), "pool_size": pool.size(),
    } if callable(getattr(pool, "checkedout", None)) and callable(getattr(pool, "size", None)) else None)
    counts = {name: db.scalar(select(func.count()).select_from(model)) for name, model in (
        ("teams", Tree), ("runs", Run), ("experiences", ExperienceCase), ("knowledge", KnowledgeItem),
    )}
    cutoff = now - timedelta(hours=hours)
    event_count, last_event = db.execute(select(func.count(), func.max(TraceEvent.created_at))
        .where(TraceEvent.created_at >= cutoff)).one()
    tools = dict(db.execute(select(ToolConnection.tool_type, func.count()).group_by(ToolConnection.tool_type)).all())
    tool_status = dict(db.execute(select(ToolConnection.status, func.count()).group_by(ToolConnection.status)).all())
    tool_activity = {}
    for states, metric in [(("started",), "invocations"), (("failed", "timeout", "uncertain"), "invocation_errors")]:
        kinds = [f"{role}.tool.{state}" for role in TOOL_EVENT_ROLES for state in states]
        tool_activity[metric] = db.scalar(select(func.count()).select_from(TraceEvent).where(
            TraceEvent.created_at >= cutoff, TraceEvent.event_type.in_(kinds),
        ))
    research_count = db.scalar(select(func.count()).select_from(KnowledgeAudit).where(KnowledgeAudit.created_at >= cutoff))
    counts_by_stage = dict(db.execute(select(ArchitectJob.state, func.count()).where(
        ArchitectJob.created_at >= cutoff,
    ).group_by(ArchitectJob.state)).all())
    return {"api": api_metrics(), "database": {"probe_ms": probe_ms, "pool": connection_usage, "records": counts},
            "streams": {"events": event_count, "last_activity": _utc(last_event) if last_event else None},
            "tools": {"connections": sum(tools.values()), "mcp": tools.get("mcp", 0), "connected": tool_status.get("connected", 0),
                      "errors": tool_status.get("error", 0), **tool_activity},
            "learning": {"audits": research_count},
            "architect": {"completed": counts_by_stage.get("completed", 0), "failed": counts_by_stage.get("failed", 0)}}


def operational_report(db: Session, viewer_id: str, hours: int = 24) -> dict:
    from agenttree.providers.traffic import shared_governor

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=1)
    run_counts = dict(db.execute(select(Run.status, func.count()).where(
        Run.status.in_(("pending", "running", "cancellation_requested"))).group_by(Run.status)).all())
    architect_counts = dict(db.execute(select(ArchitectJob.state, func.count()).group_by(ArchitectJob.state)).all())
    qualification_counts = dict(db.execute(select(QualificationJob.state, func.count()).group_by(QualificationJob.state)).all())
    live_jobs = db.execute(select(ArchitectJob.id, ArchitectJob.state, ArchitectJob.heartbeat, ArchitectJob.policy, ArchitectJob.owner).where(
        ArchitectJob.state.not_in(ARCHITECT_TERMINAL)).order_by(ArchitectJob.heartbeat).limit(20)).all()
    heartbeats = [{"id": identity, "state": state, "at": _utc(heartbeat),
                   "stale": (now - _utc(heartbeat)).total_seconds() >= policy.get("stale_seconds", 60),
                   "can_open": owner == viewer_id}
                  for identity, state, heartbeat, policy, owner in live_jobs]
    qualification_jobs = [{"id": identity, "provider_id": provider_id, "state": state,
                           "completed": completed, "total": len(models)}
        for identity, provider_id, state, completed, models in db.execute(
            select(QualificationJob.id, QualificationJob.provider_id, QualificationJob.state,
                   QualificationJob.completed, QualificationJob.models)
            .where(QualificationJob.state.in_(("queued", "connecting", "discovering", "running", "waiting", "pausing", "stopping", "paused")))
            .order_by(QualificationJob.started.desc()).limit(20))]
    observations = db.scalars(select(TraceEvent).where(
        TraceEvent.created_at >= cutoff,
        TraceEvent.event_type.in_(("provider.request.dispatched", "provider.retry.scheduled", "provider.usage.reconciled")),
    ).order_by(TraceEvent.created_at.desc(), TraceEvent.id).limit(SAMPLE_LIMIT + 1)).all()
    usage = {}
    for event in observations[:SAMPLE_LIMIT]:
        data = _metadata(event)
        provider, model = _short(data.get("provider")), _short(data.get("model"))
        if not provider:
            continue
        entry = usage.setdefault((provider, model), {"provider": provider, "model": model,
                                    "requests": 0, "retries": 0, "reported_tokens": None, "estimated_tokens": None})
        if event.event_type == "provider.request.dispatched":
            entry["requests"] += 1
            attempt = data.get("attempt")
            entry["retries"] += int(type(attempt) is int and attempt > 1)
        if event.event_type == "provider.usage.reconciled":
            for target, key in (("reported_tokens", "total_tokens"), ("estimated_tokens", "estimated_total_tokens")):
                value = data.get(key)
                if type(value) is int and value >= 0:
                    entry[target] = (entry[target] or 0) + value
    recent = db.execute(select(TraceEvent, Run.metrics_json, Run.error_code).join(Run).where(
        TraceEvent.event_type.in_(EVENT_TYPES)).order_by(TraceEvent.created_at.desc(), TraceEvent.id).limit(12))
    events = [{"id": event.id, "kind": event.event_type, "at": _utc(event.created_at), "run_id": event.run_id,
               "provider": _short(_metadata(event).get("provider")), "model": _short(_metadata(event).get("model")),
               "code": _short(error_code) if event.event_type == "execution.failed" else _short(_metadata(event).get("stop_reason")),
               "checkpoints": (metrics or {}).get("checkpoint_count")}
              for event, metrics, error_code in recent]
    interrupted = db.execute(select(ArchitectJob.id, ArchitectJob.heartbeat, ArchitectJob.owner)
                             .where(ArchitectJob.state == "interrupted").order_by(ArchitectJob.heartbeat.desc()).limit(6))
    events += [{"id": identity, "kind": "architect.interrupted", "at": _utc(heartbeat),
                "job_id": identity if owner == viewer_id else None}
               for identity, heartbeat, owner in interrupted]
    interrupted_qualification = db.execute(select(QualificationJob.id, QualificationJob.provider_id, QualificationJob.finished)
        .where(QualificationJob.state == "interrupted", QualificationJob.finished.is_not(None))
        .order_by(QualificationJob.finished.desc()).limit(6))
    events += [{"id": identity, "kind": "qualification.interrupted", "at": _utc(finished), "provider_id": provider}
               for identity, provider, finished in interrupted_qualification]
    paused_research = db.execute(select(ArchitectJob.id, ArchitectJob.heartbeat, ArchitectJob.owner)
        .where(ArchitectJob.state == "paused").order_by(ArchitectJob.heartbeat.desc()).limit(6))
    events += [{"id": identity, "kind": "research.paused", "at": _utc(heartbeat),
                "job_id": identity if owner == viewer_id else None}
               for identity, heartbeat, owner in paused_research]
    events.sort(key=lambda event: event["at"], reverse=True)

    status_counts = {}
    for connection, status, count in db.execute(select(ProviderModel.provider_connection_id,
            ProviderModel.qualification_status, func.count()).where(ProviderModel.is_available.is_(True)).group_by(
                ProviderModel.provider_connection_id, ProviderModel.qualification_status)):
        status_counts.setdefault(connection, {})[status] = count
    providers = db.execute(select(ProviderConnection.id, ProviderConnection.name, ProviderConnection.provider_type,
        ProviderConnection.status, ProviderConnection.last_checked_at).order_by(ProviderConnection.name, ProviderConnection.id)
        .limit(CATALOGUE_LIMIT + 1)).all()
    catalogue = []
    connection_ids = [item.id for item in providers[:CATALOGUE_LIMIT]]
    models = db.execute(select(ProviderModel.id, ProviderModel.provider_connection_id, ProviderModel.model_id,
        ProviderModel.qualification_status, ProviderModel.is_available, ProviderModel.qualification_checked_at)
        .where(ProviderModel.provider_connection_id.in_(connection_ids))
        .order_by(ProviderModel.qualification_checked_at.desc().nulls_last(), ProviderModel.model_id, ProviderModel.id)
        .limit(CATALOGUE_LIMIT + 1)).all()
    scopes = ["system", *(f"provider/{identity}" for identity in connection_ids),
              *(f"model/{item.id}" for item in models[:CATALOGUE_LIMIT])]
    policy_rows = {row.scope:row for row in db.scalars(select(RuntimePolicy).where(
        or_(RuntimePolicy.scope.in_(scopes), RuntimePolicy.scope.like("family/%"), RuntimePolicy.scope.like("quota/%"))))}
    models_by_connection = {}
    for item in models[:CATALOGUE_LIMIT]:
        model_overrides = policy_rows.get(f"model/{item.id}")
        models_by_connection.setdefault(item.provider_connection_id, []).append({
            "name": item.model_id, "qualification": item.qualification_status, "available": item.is_available,
            "checked_at": _utc(item.qualification_checked_at) if item.qualification_checked_at else None,
            "overrides": {key: value for key, value in (model_overrides.values.items() if model_overrides else ())
                          if key in QUOTA_KEYS | {"provider_retries", "queue_seconds"}},
        })
    for identity, name, family, status, checked in providers[:CATALOGUE_LIMIT]:
        policy = provider_policy(db, identity, None, family_name=family, policy_rows=policy_rows)
        local_limits = [{key: limit for key, limit in values.items() if key in QUOTA_KEYS and limit}
                        for _, values in policy["_traffic_layers"]]
        catalogue.append({"id": identity, "name": name, "family": family, "status": status,
                          "checked_at": _utc(checked) if checked else None,
                          "models": status_counts.get(identity, {}), "local_limits": local_limits,
                          "model_sample": models_by_connection.get(identity, [])})
    runtime = {"runs_active": run_counts.get("running", 0) + run_counts.get("cancellation_requested", 0),
               "runs_pending": run_counts.get("pending", 0),
               "architect_active": sum(count for state, count in architect_counts.items()
                                       if state not in (*ARCHITECT_TERMINAL, "queued")),
               "architect_queued": architect_counts.get("queued", 0),
               "architect_paused": architect_counts.get("paused", 0),
               "research_active": architect_counts.get("researching", 0),
               "research_paused": architect_counts.get("paused", 0),
               "architect_failed": architect_counts.get("failed", 0),
               "qualification_active": sum(qualification_counts.get(state, 0) for state in ("connecting", "discovering", "running", "waiting", "pausing", "stopping")),
               "qualification_queued": qualification_counts.get("queued", 0),
               "qualification_paused": qualification_counts.get("paused", 0),
               "interrupted_jobs": architect_counts.get("interrupted", 0) + qualification_counts.get("interrupted", 0)}
    learning_cases = dict(db.execute(select(ExperienceCase.archived, func.count())
                                     .group_by(ExperienceCase.archived)).all())
    learning_stage_counts = {state: architect_counts.get(state, 0)
                             for state in ("analysing", "retrieving", "evaluating", "researching", "synthesizing")}
    learning = {"active_cases": learning_cases.get(False, 0), "archived_cases": learning_cases.get(True, 0),
                "in_progress": sum(learning_stage_counts.values()), "stages": learning_stage_counts}
    monitor = getattr(shared_governor, "monitoring_snapshot", None)
    from agenttree.core.model_recovery import circuits
    return {"observed_at": now, "runtime": runtime, "worker": run_worker_snapshot(), "model_circuits":circuits.snapshot(),
            "event_streams": active_sse_connections(), "provider_queue": monitor() if monitor else None,
            "heartbeats": heartbeats, "qualification_jobs": qualification_jobs, "learning": learning,
            "providers": catalogue, "providers_truncated": len(providers) > CATALOGUE_LIMIT or len(models) > CATALOGUE_LIMIT,
            "usage": sorted(usage.values(), key=lambda item: item["requests"], reverse=True)[:20],
            "usage_truncated": len(observations) > SAMPLE_LIMIT or len(usage) > 20,
            "events": events[:12], "jobs": _activity_jobs(db, viewer_id),
            "history": _run_history(db, now, hours),
            "provider_history": _provider_history(db, now, hours),
            "components": _infrastructure_metrics(db, now, hours)}
