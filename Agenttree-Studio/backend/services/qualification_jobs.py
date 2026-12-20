"""Durable onboarding and bounded qualification in the local Studio worker."""
from datetime import datetime, timedelta, timezone
import json
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import QualificationJob
from backend.services.auth_service import AuthService
from backend.services.errors import ResourceNotFoundError, RunRequestError
from backend.services.model_discovery_service import (
    ATTEMPT_KEY, ModelDiscoveryService, _qualification_failure, failure_policy, provider_qualification_retry_at,
    qualification_due, qualification_pending,
)
from backend.services.qualification_control import start_qualification, stop_qualification
from backend.services.provider_service import ProviderService
from backend.services.runtime_policy import resolve

_slots = BoundedSemaphore(4)
_guard = Lock()
_workers = {}
ACTIVE = ("queued", "connecting", "discovering", "running", "waiting", "pausing", "stopping")


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _time(value):
    return _aware(datetime.fromisoformat(value)) if value else None


def _attempt(model):
    return json.loads(model.metadata_json or "{}").get(ATTEMPT_KEY, {}) if model else {}


def progress(db, provider_id):
    job = db.get(QualificationJob, provider_id)
    if job is None:
        return None
    check = job.checkpoint or {}
    outcomes, deferred = check.get("outcomes", {}), check.get("deferred", {})
    model = db.scalar(select(ProviderModel).where(ProviderModel.provider_connection_id == provider_id,
                                                      ProviderModel.model_id == job.current)) if job.current else None
    attempt = _attempt(model)
    evidence = json.loads(model.metadata_json or "{}").get("agenttree_qualification", {}) if model else {}
    checks = attempt.get("checkpoint", evidence).get("checks", {})
    return {"id":job.id, "state":job.state, "current":job.current, "completed":job.completed,
            "total":len(job.models), "started":_aware(job.started), "finished":_aware(job.finished) if job.finished else None,
            "phase":check.get("phase"), "reason":check.get("reason") or attempt.get("reason_code"),
            "probe":attempt.get("current_probe") or (next((k for k,v in checks.items() if v.get("status") == "interrupted"), None)),
            "passed":[k for k,v in checks.items() if v.get("status") == "passed"],
            "retry_at":check.get("retry_at") or attempt.get("retry_at"),
            "retry_attempt":check.get("attempts", {}).get(job.current, check.get("stage_retries", 0)),
            "deadline":check.get("deadline"), "inventory":check.get("inventory"),
            "eligible":check.get("eligible"), "skipped":check.get("skipped"),
            "deferred":len(deferred), "remaining":max(0, len(job.models)-job.completed),
            "outcomes":{key:sum(value == key for value in outcomes.values())
                        for key in ("qualified", "limited", "unavailable", "unresolved")},
            "recent":[{"model":model,"outcome":outcome} for model,outcome in list(outcomes.items())[-8:]]}


def _schedule_models(provider, batch, model_id):
    candidates = sorted((m for m in provider.models if m.is_available and m.generation_candidate), key=lambda m: m.model_id)
    if not batch:
        return [m.model_id for m in candidates if m.model_id == model_id]
    return [m.model_id for m in candidates if qualification_due(m) or qualification_pending(m)]


def _inventory(job, provider, check):
    available = [m for m in provider.models if m.is_available]
    eligible = sum(m.generation_candidate for m in available)
    check.update(inventory=len(available), eligible=eligible, skipped=len(available)-eligible)
    if len(job.models) > 1000:
        raise RunRequestError("QUALIFICATION_BATCH_LIMIT", "Catalogue exceeds 1000 scheduled candidates.")


def _launch(db, job):
    wake = Event()
    _workers[job.provider_id] = wake
    start_qualification(job.provider_id)
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    Thread(target=_work, args=(factory, job.provider_id, job.id, wake),
           daemon=True, name="model-qualification").start()


def submit(db, provider_id, user, model_id=None, batch=True, *, inventory_refresh=False, validate_connection=False, resume=False):
    with _guard:
        provider = ProviderService(db).require_operational(provider_id)
        job = db.get(QualificationJob, provider_id)
        if job and job.state in ACTIVE:
            if not batch and model_id not in job.models:
                raise RunRequestError("QUALIFICATION_BUSY", "Another qualification is running.", status_code=409)
            return progress(db, provider_id)
        # A worker may still be releasing its admission slot.
        if provider_id in _workers:
            raise RunRequestError("QUALIFICATION_BUSY", "Qualification is releasing its worker.", status_code=409)
        if not _slots.acquire(False):
            raise RunRequestError("QUALIFICATION_BUSY", "Qualification workers are busy.", status_code=503)
        try:
            if resume:
                if not job or job.state != "paused" or not job.checkpoint:
                    raise RunRequestError("QUALIFICATION_NOT_PAUSED", "No paused job can be resumed.", status_code=409)
                if _time(job.checkpoint["deadline"]) <= utc_now():
                    raise RunRequestError("QUALIFICATION_DEADLINE", "The saved deadline has expired. Start a new session.", status_code=409)
                job.state, job.finished = "queued", None
            else:
                policy = resolve(db, provider_id)[0]
                selected = [] if inventory_refresh else _schedule_models(provider, batch, model_id)
                if not batch and not selected:
                    raise RunRequestError("MODEL_NOT_AVAILABLE", "Model is unavailable for verification.")
                if job is None:
                    job = QualificationJob(provider_id=provider_id)
                    db.add(job)
                job.id, job.owner, job.started = str(uuid4()), user.id, utc_now()
                job.state, job.models, job.current, job.completed, job.finished = "queued", selected, None, 0, None
                check = {"phase":"connecting" if validate_connection else "discovering" if inventory_refresh else "qualifying",
                         "outcomes":{}, "deferred":{}, "attempts":{}, "force":not batch,
                         "qualify":not validate_connection or bool(policy["qualification_onboard"]),
                         "automatic":bool(policy["qualification_auto_resume"]), "retries":policy["qualification_deferred_retries"],
                         "cooldown":policy["qualification_cooldown"],
                         "deadline":(job.started+timedelta(seconds=policy["batch_seconds"] if batch else policy["qualification_seconds"])).isoformat()}
                _inventory(job, provider, check)
                job.checkpoint = check
            db.commit()
            result = progress(db, provider_id)
            _launch(db, job)
            return result
        except BaseException:
            _workers.pop(provider_id, None)
            _slots.release()
            raise


def _save(db, job, check, state=None):
    job.checkpoint = dict(check)
    if state:
        job.state = state
    db.commit()


def _finish(db, job, check, state, reason=None):
    check.update(reason=reason, retry_at=None)
    job.finished = utc_now()
    _save(db, job, check, state)


def _interruption(db, job, check):
    if job.state in ("pausing", "stopping"):
        _finish(db, job, check, "paused" if job.state == "pausing" else "cancelled")
        return True
    actor = db.get(User, job.owner)
    if not actor or not actor.is_active or not AuthService.has_permission(actor,"manage_providers_models"):
        _finish(db, job, check, "cancelled", "permission_revoked")
        return True
    provider = db.get(ProviderConnection, job.provider_id)
    if provider and provider.status == "disabled":
        _finish(db, job, check, "paused", "provider_disabled")
        return True
    return False


def _work(factory, provider_id, identity, wake):
    try:
        with factory() as db:
            job = db.get(QualificationJob, provider_id)
            if job is None or job.id != identity:
                return
            while True:
                db.expire_all()
                check = dict(job.checkpoint)
                if _interruption(db, job, check):
                    return
                remaining = (_time(check["deadline"])-utc_now()).total_seconds()
                if remaining <= 0:
                    _finish(db, job, check, "deadline_exceeded", "batch_deadline")
                    return
                if check["phase"] in {"connecting", "discovering"}:
                    phase = check["phase"]
                    stage_retry = _time(check.get("stage_retry_at"))
                    if stage_retry and stage_retry > utc_now():
                        check["retry_at"] = stage_retry.isoformat()
                        _save(db, job, check, "waiting")
                        wake.wait(min(60, remaining, max(0, (stage_retry-utc_now()).total_seconds())))
                        wake.clear()
                        continue
                    _save(db, job, check, phase)
                    try:
                        service = ModelDiscoveryService(db)
                        if phase == "connecting":
                            service.test_connection(provider_id)
                        else:
                            service.discover_catalog(provider_id)
                    except Exception as error:
                        db.refresh(job)
                        if _interruption(db, job, check):
                            return
                        status, reason, _ = getattr(error, "qualification_failure", None) or _qualification_failure(error)
                        _, upstream_delay, fatal = getattr(error, "qualification_retry", None) or failure_policy(error)
                        count = check.get("stage_retries", 0)
                        if (check["automatic"] and status == "transient_error" and not fatal
                                and count < check["retries"]):
                            delay = max(check["cooldown"] * 2**min(count, 3), upstream_delay or 0)
                            when = utc_now()+timedelta(seconds=delay)
                            check.update(stage_retries=count+1, stage_retry_at=when.isoformat(),
                                         retry_at=when.isoformat(), reason=reason)
                            _save(db, job, check, "waiting")
                            continue
                        _finish(db, job, check, "failed", "connection_failed" if phase == "connecting" else "discovery_failed")
                        return
                    db.refresh(job)
                    check["phase"] = "discovering" if phase == "connecting" else "qualifying"
                    check.update(stage_retry_at=None, stage_retries=0, retry_at=None, reason=None)
                    if phase == "discovering":
                        provider = ProviderService(db).get_model(provider_id)
                        job.models = _schedule_models(provider, True, None) if check["qualify"] else []
                        _inventory(job, provider, check)
                    _save(db, job, check)
                    continue
                outcomes, deferred = dict(check.get("outcomes", {})), dict(check.get("deferred", {}))
                pending = [model for model in job.models if model not in outcomes]
                if not pending:
                    _finish(db, job, check, "completed_unresolved" if "unresolved" in outcomes.values() else "completed")
                    return
                provider = ProviderService(db).get_model(provider_id)
                shared_wait = max((moment for moment in (provider_qualification_retry_at(provider.models),
                                                          _time(check.get("shared_retry_at"))) if moment), default=None)
                now = utc_now()
                if shared_wait and shared_wait <= now:
                    shared_wait = None
                ready = [model for model in pending if model not in deferred or _time(deferred[model]) <= now]
                if shared_wait or not ready:
                    when = shared_wait or min(_time(deferred[model]) for model in pending)
                    if not check["automatic"]:
                        _finish(db, job, check, "paused", check.get("reason"))
                        return
                    check["retry_at"] = when.isoformat()
                    if not shared_wait:
                        job.current = min(pending, key=lambda model: _time(deferred[model]))
                    _save(db, job, check, "waiting")
                    wake.wait(min(60, remaining, max(0, (when-now).total_seconds())))
                    wake.clear()
                    continue
                model = ready[0]
                job.current = model
                check.update(retry_at=None, reason=None)
                _save(db, job, check, "running")
                try:
                    result = ModelDiscoveryService(db).verify_model(provider_id, model, force=check["force"],
                                                                     batch_end=monotonic()+remaining)
                except ResourceNotFoundError:
                    outcomes[model] = "unavailable"
                    deferred.pop(model, None)
                    job.completed += 1
                    check.update(outcomes=outcomes, deferred=deferred)
                    _save(db, job, check)
                    continue
                attempt = (result.model.metadata or {}).get(ATTEMPT_KEY, {})
                db.refresh(job)
                if _interruption(db, job, check):
                    return
                if attempt.get("status") == "pending":
                    reason = attempt.get("reason_code")
                    if reason == "provider_auth_failed":
                        _finish(db, job, check, "failed", reason)
                        return
                    attempts = dict(check["attempts"])
                    count = attempts.get(model, 0)
                    authoritative = _time(attempt.get("retry_at"))
                    when = max(utc_now()+timedelta(seconds=check["cooldown"] * 2**min(count, 3)), authoritative or utc_now())
                    if attempt.get("scope") != "model":
                        check["shared_retry_at"] = when.isoformat()
                    if not check["automatic"]:
                        _finish(db, job, check, "paused", reason)
                        return
                    if count < check["retries"] and not attempt.get("fatal"):
                        deferred[model], attempts[model] = when.isoformat(), count+1
                        check.update(attempts=attempts, reason=reason)
                    else:
                        outcomes[model] = "unresolved"
                else:
                    state = result.model.qualification_status
                    outcomes[model] = state if state in {"qualified", "limited", "unavailable"} else "unresolved"
                if model in outcomes:
                    deferred.pop(model, None)
                job.completed = sum(outcome != "unresolved" for outcome in outcomes.values())
                check.update(outcomes=outcomes, deferred=deferred)
                _save(db, job, check)
    except Exception:
        with factory.begin() as db:
            job = db.get(QualificationJob, provider_id)
            if job and job.id == identity:
                job.state, job.finished = "interrupted", utc_now()
    finally:
        with _guard:
            _workers.pop(provider_id, None)
            _slots.release()


def control(db, provider_id, *, pause=False):
    job = db.get(QualificationJob, provider_id)
    if job and job.state in ACTIVE:
        job.state = "pausing" if pause else "stopping"
        db.commit()
    elif job and job.state == "paused" and not pause:
        job.state, job.finished = "cancelled", utc_now()
        db.commit()
    stop_qualification(provider_id)
    with _guard:
        if wake := _workers.get(provider_id):
            wake.set()


def cancel(db, provider_id):
    control(db, provider_id)


def recover(db):
    # Startup recovery assumes the supported single-worker Studio deployment.
    active = list(db.scalars(select(QualificationJob).where(QualificationJob.state.in_(ACTIVE))))
    for model in db.scalars(select(ProviderModel).where(ProviderModel.qualification_status == "verifying")):
        meta = json.loads(model.metadata_json or "{}")
        attempt = meta.get(ATTEMPT_KEY, {})
        old = attempt.get("previous_status")
        model.qualification_status = old if old in ("qualified","limited") else "transient_error"
        attempt.update(status="pending", reason_code="verification_interrupted",scope="model")
        meta[ATTEMPT_KEY] = attempt
        model.metadata_json = json.dumps(meta)
    for job in active:
        check = job.checkpoint or {}
        if job.state in ("pausing", "stopping"):
            job.state, job.finished = ("paused" if job.state == "pausing" else "cancelled"), utc_now()
        elif check.get("automatic") and _time(check["deadline"]) <= utc_now():
            job.state, job.finished = "deadline_exceeded", utc_now()
            job.checkpoint = {**check, "reason":"batch_deadline", "retry_at":None}
        elif not check.get("automatic"):
            job.state, job.finished = "interrupted", utc_now()
    db.commit()
    for job in active:
        if job.state in ACTIVE and job.provider_id not in _workers:
            with _guard:
                if _slots.acquire(False):
                    _launch(db, job)
                else:
                    job.state, job.finished = "interrupted", utc_now()
                    db.commit()
