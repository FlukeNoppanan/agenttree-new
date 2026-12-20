"""Cookie-authenticated Team Architect, separate from Run orchestration."""

import asyncio
import json
from threading import Event
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.api.auth import current_user
from backend.db.session import SessionLocal, get_db
from backend.schemas.architect import (
    ArchitectApproval,
    ArchitectCatalog,
    ArchitectRepair,
    ArchitectRequest,
    ExtendBudgetRequest,
    ReclassifyDomainRequest,
    ResumeJobRequest,
    RetryStageRequest,
    SaveArchitectDraft,
    SignedProposal,
)
from backend.schemas.tree import TreeDetailRead, TreeValidationRead
from backend.services.architect_catalog import available_catalog
from backend.services.auth_service import AuthService
from backend.services.team_architect import TeamArchitect
from backend.services.tree_service import TreeService

router = APIRouter(prefix="/architect", tags=["team architect"])


@router.get("/catalog", response_model=ArchitectCatalog)
def catalogue(request: Request, database: Session = Depends(get_db)) -> ArchitectCatalog:
    return available_catalog(database, current_user(request, database))


@router.post("/proposals", response_model=SignedProposal)
async def generate_proposal(payload: ArchitectRequest, request: Request,
                            database: Session = Depends(get_db)) -> SignedProposal:
    cancelled = Event()

    async def watch_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancelled.set()

    def generate() -> SignedProposal:
        return TeamArchitect(database, current_user(request, database)).generate_multistage(payload, cancelled)

    # Keep the dependency Session alive until its worker has returned. A
    # physically blocked SDK call stays bounded by the shared external pool.
    result, error = None, None
    async with anyio.create_task_group() as group:
        group.start_soon(watch_disconnect)
        try:
            result = await anyio.to_thread.run_sync(generate)
        except Exception as caught:
            error = caught
        finally:
            group.cancel_scope.cancel()
    if error is not None:
        raise error
    assert result is not None
    return result


@router.post("/drafts", response_model=TreeDetailRead, status_code=201)
def save_proposal(payload: SaveArchitectDraft, request: Request,
                  database: Session = Depends(get_db)) -> TreeDetailRead:
    return TeamArchitect(database, current_user(request, database)).save(payload)


@router.post("/drafts/{tree_id}/approve", response_model=TreeValidationRead)
def approve_draft(tree_id: UUID, payload: ArchitectApproval, request: Request,
                  database: Session = Depends(get_db)) -> TreeValidationRead:
    user = current_user(request, database)
    AuthService(database).require_tree_permission(user, str(tree_id), "manage_trees_agents")
    return TreeService(database).validate(
        str(tree_id), mark_ready=True, user=user, require_architect=True,
        expected_version_id=str(payload.expected_version_id), expected_updated_at=payload.expected_updated_at,
    )


@router.get("/drafts/{tree_id}/review", response_model=TreeValidationRead)
def review_draft(tree_id: UUID, request: Request, database: Session = Depends(get_db)) -> TreeValidationRead:
    user = current_user(request, database)
    AuthService(database).require_tree_permission(user, str(tree_id), "manage_trees_agents")
    return TreeService(database).review_architect_draft(str(tree_id), user)


@router.patch("/drafts/{tree_id}", response_model=TreeDetailRead)
def repair_draft(tree_id: UUID, payload: ArchitectRepair, request: Request,
                 database: Session = Depends(get_db)) -> TreeDetailRead:
    user = current_user(request, database)
    AuthService(database).require_tree_permission(user, str(tree_id), "manage_trees_agents")
    return TreeService(database).repair_architect_draft(str(tree_id), payload, user)


# ---------------------------------------------------------------------------
# PART F — Interactive Multi-Stage Job API
# ---------------------------------------------------------------------------

@router.post("/jobs", status_code=202)
def submit_job(payload: ArchitectRequest, submission: UUID, request: Request,
               database: Session = Depends(get_db), resume_from: UUID | None = None):
    from backend.services import architect_jobs
    return architect_jobs.submit(
        database, current_user(request, database), payload, str(submission),
        str(resume_from) if resume_from else None,
    )


@router.get("/jobs/{job_id}")
def generation_status(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.status(architect_jobs.owned(database, current_user(request, database), str(job_id)))


@router.get("/jobs/{job_id}/stages")
def generation_stages(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.stages_progress(architect_jobs.owned(database, current_user(request, database), str(job_id)))


@router.get("/jobs/{job_id}/stages/{stage_id}")
def generation_stage_detail(job_id: UUID, stage_id: str, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.stage_detail(architect_jobs.owned(database, current_user(request, database), str(job_id)), stage_id)


@router.post("/jobs/{job_id}/stages/{stage_id}/retry", status_code=202)
def retry_generation_stage(
    job_id: UUID,
    stage_id: str,
    request: Request,
    payload: RetryStageRequest | None = None,
    database: Session = Depends(get_db),
):
    from backend.services import architect_jobs
    user = current_user(request, database)
    job = architect_jobs.owned(database, user, str(job_id))
    return architect_jobs.retry_failed_stage(
        database, user, job, stage_id,
        architect_model_id=payload.architect_model_id if payload else None,
    )


@router.post("/jobs/{job_id}/resume", status_code=202)
def resume_generation_job(
    job_id: UUID,
    request: Request,
    payload: ResumeJobRequest | None = None,
    database: Session = Depends(get_db),
):
    from backend.services import architect_jobs
    user = current_user(request, database)
    job = architect_jobs.owned(database, user, str(job_id))
    return architect_jobs.resume_job(
        database, user, job,
        architect_model_id=payload.architect_model_id if payload else None,
        preferred_model_id=payload.preferred_model_id if payload else None,
        learning_gate_override=payload.learning_gate_override if payload else None,
        continue_research=bool(payload.continue_research) if payload else False,
    )


@router.post("/jobs/{job_id}/cancel")
def cancel_generation(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.cancel(database, architect_jobs.owned(database, current_user(request, database), str(job_id)))


@router.post("/jobs/{job_id}/pause")
def pause_generation(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.pause_job(database, architect_jobs.owned(database, current_user(request, database), str(job_id)))


@router.post("/jobs/{job_id}/stop")
def stop_generation(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.stop_job(database, architect_jobs.owned(database, current_user(request, database), str(job_id)))


@router.post("/jobs/{job_id}/extend-budget", status_code=202)
def extend_generation_budget(
    job_id: UUID,
    request: Request,
    payload: ExtendBudgetRequest | None = None,
    database: Session = Depends(get_db),
):
    from backend.services import architect_jobs
    user = current_user(request, database)
    job = architect_jobs.owned(database, user, str(job_id))
    body = payload or ExtendBudgetRequest()
    return architect_jobs.extend_research_budget(
        database, user, job,
        extra_iterations=body.extra_iterations,
        extra_queries=body.extra_queries,
        extra_documents=body.extra_documents,
        extra_seconds=body.extra_seconds,
        research_mode=body.research_mode,
        resume_now=body.resume_now,
    )


@router.post("/jobs/{job_id}/reclassify", status_code=202)
def reclassify_generation_domain(
    job_id: UUID,
    payload: ReclassifyDomainRequest,
    request: Request,
    database: Session = Depends(get_db),
):
    from backend.services import architect_jobs
    user = current_user(request, database)
    job = architect_jobs.owned(database, user, str(job_id))
    return architect_jobs.reclassify_job_domain(
        database, user, job,
        primary_domain=payload.primary_domain,
        display_name=payload.display_name,
        subdomains=payload.subdomains,
        search_concepts=payload.search_concepts,
        excluded_contexts=payload.excluded_contexts,
        reason=payload.reason,
        resume_research=payload.resume_research,
    )


@router.get("/jobs/{job_id}/proposal")
def generation_proposal(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    from backend.services import architect_jobs
    return architect_jobs.final_proposal(architect_jobs.owned(database, current_user(request, database), str(job_id)))


@router.get("/jobs/{job_id}/events")
async def generation_events(job_id: UUID, request: Request, database: Session = Depends(get_db)):
    """Server-Sent Events stream of real-time 9-stage Architect progress."""
    from backend.services import architect_jobs

    user = current_user(request, database)
    # Verify ownership upfront before opening the stream
    architect_jobs.owned(database, user, str(job_id))
    bind = database.get_bind()
    user_id = user.id
    job_id_str = str(job_id)

    async def event_stream():
        last_signature = ""
        from sqlalchemy.orm import sessionmaker
        factory = sessionmaker(bind=bind, expire_on_commit=False)
        from backend.models.auth import User as UserModel
        while True:
            if await request.is_disconnected():
                break
            with factory() as db:
                u = db.get(UserModel, user_id)
                if u is None:
                    break
                job = architect_jobs.owned(db, u, job_id_str)
                snap = architect_jobs.status(job)
            encoded = json.dumps(snap, default=str, ensure_ascii=False)
            if encoded != last_signature:
                last_signature = encoded
                yield f"event: progress\ndata: {encoded}\n\n"
            if snap["state"] in architect_jobs.TERMINAL:
                yield f"event: done\ndata: {encoded}\n\n"
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
