"""AgentTree Studio API application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
import logging
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException as FastAPIHTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.runtime_settings import router as runtime_settings_router
from backend.api.health import router as health_router
from backend.api.dashboard import router as dashboard_router
from backend.api.capabilities import router as capabilities_router
from backend.api.providers import router as providers_router
from backend.api.runs import router as runs_router
from backend.api.runtime import router as runtime_router
from backend.api.destinations import router as destinations_router
from backend.api.secrets import router as secrets_router
from backend.api.tools import router as tools_router
from backend.api.trees import router as trees_router
from backend.api.architect import router as architect_router
from backend.api.learning import knowledge_memory, memory as learning_memory_router, settings as learning_settings_router
from backend.api.templates import router as templates_router
from backend.api.tool_catalog import router as tool_catalog_router
from backend.api.auth import router as auth_router
from backend.api.public_v1 import router as public_v1_router
from backend.api.public_v2 import router as public_v2_router
from backend.api.public_v3 import router as public_v3_router
from backend.api.studio_runs import router as studio_runs_router
from backend.api.workspace import router as workspace_router
from backend.api.chats import router as chats_router
from backend.api.studio_help import router as help_router
from backend.api.webhooks import router as webhooks_router
from backend.core.config import settings
from backend.services.operational_metrics import MeasureApi
from backend.db.session import SessionLocal, initialize_database
from backend.core.authz import AuthMiddleware
from backend.services.auth_service import AuthService
import os
from backend.services.errors import ServiceError
from backend.core.public_api import PublicAPIError
from backend.core.public_cors import PublicCORSMiddleware

startup_logger = logging.getLogger("uvicorn.error")


@contextmanager
def startup_step(name: str):
    """Log stage and duration without including configuration or credentials."""
    started = monotonic()
    startup_logger.info("startup.%s.begin", name)
    outcome = "ok"
    try:
        yield
    except BaseException:
        outcome = "failed"
        raise
    finally:
        startup_logger.info("startup.%s.%s duration_ms=%.1f", name, outcome,
                            (monotonic() - started) * 1000)


def public_error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {
        "code": code, "message": message, "request_id": getattr(request.state, "request_id", "req_" + __import__("uuid").uuid4().hex),
    }})


_PRODUCTION_DEPLOYMENTS = frozenset({"production", "prod", "railway"})
_DISALLOWED_PROD_PASSWORDS = frozenset({"admin", "password", "agenttree", "agenttree_dev_only"})


def _deployment_mode() -> str:
    return (os.getenv("AGENTTREE_STUDIO_DEPLOYMENT") or "").strip().lower()


def validate_production_configuration() -> None:
    """Fail fast on insecure defaults whenever deployed in any production mode."""
    mode = _deployment_mode()
    if mode not in _PRODUCTION_DEPLOYMENTS:
        return
    label = "Railway" if mode == "railway" else "Production"
    required = (
        "AGENTTREE_STUDIO_ENCRYPTION_KEY",
        "AGENTTREE_STUDIO_ADMIN_USERNAME",
        "AGENTTREE_STUDIO_ADMIN_PASSWORD",
        "AGENTTREE_STUDIO_ARTIFACT_ROOT",
        "AGENTTREE_STUDIO_PUBLIC_ORIGIN",
    )
    missing = [name for name in required if not os.getenv(name)]
    if missing or not (os.getenv("AGENTTREE_STUDIO_DATABASE_URL") or os.getenv("DATABASE_URL")):
        raise RuntimeError(f"{label} deployment configuration is incomplete")
    if os.getenv("AGENTTREE_STUDIO_SECURE_COOKIES", "").strip().lower() != "true":
        raise RuntimeError(f"{label} deployment requires secure cookies")
    admin_password = os.getenv("AGENTTREE_STUDIO_ADMIN_PASSWORD", "")
    if admin_password.strip().lower() in _DISALLOWED_PROD_PASSWORDS:
        raise RuntimeError(f"{label} deployment requires a unique bootstrap password")
    if len(admin_password) < 12:
        raise RuntimeError(f"{label} bootstrap password must contain at least 12 characters")
    if not settings.database_url.startswith("postgresql+psycopg://"):
        raise RuntimeError(f"{label} deployment requires PostgreSQL")
    if "agenttree_dev_only" in settings.database_url:
        raise RuntimeError(f"{label} deployment cannot use the default development database password")
    from cryptography.fernet import Fernet
    try:
        key = settings.encryption_key
        if not key:
            raise ValueError("Missing encryption key")
        Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise RuntimeError(f"{label} encryption key is not a valid Fernet key") from exc
    if not settings.public_origin:
        raise RuntimeError(f"{label} deployment requires an HTTPS public origin")


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize local infrastructure before accepting requests."""
    validate_production_configuration()
    if _deployment_mode() == "railway":
        startup_logger.info("startup.migration.skipped reason=entrypoint")
    else:
        with startup_step("migration"):
            initialize_database()
    with startup_step("session"):
        with SessionLocal() as database:
            with startup_step("bootstrap"):
                AuthService(database).bootstrap(
                    os.getenv("AGENTTREE_STUDIO_ADMIN_USERNAME", "admin"),
                    os.getenv("AGENTTREE_STUDIO_ADMIN_PASSWORD", "admin"),
                )
            with startup_step("reconcile"):
                from backend.services.async_runs import configure_run_workers, reconcile_interrupted_runs
                configure_run_workers(database)
                reconcile_interrupted_runs(database, factory=SessionLocal)
                from backend.services.architect_jobs import recover
                recover(database, startup=True)
                from backend.services.qualification_jobs import recover as recover_qualification
                recover_qualification(database)
    from backend.services.team_lifecycle import start_worker
    lifecycle_stop, lifecycle_worker = start_worker(SessionLocal)
    import threading
    def _drain_learning_index_queue() -> None:
        try:
            from backend.learning.knowledge import drain_pending_index_jobs
            with SessionLocal() as drain_db:
                stats = drain_pending_index_jobs(drain_db, limit=50, timeout_per_item=8.0)
                if stats.get("drained") or stats.get("failed"):
                    startup_logger.info("startup.learning_index_drain.completed stats=%s", stats)
        except Exception as exc:
            startup_logger.warning("startup.learning_index_drain.failed error=%s", exc)
    threading.Thread(target=_drain_learning_index_queue, name="learning-index-drain", daemon=True).start()
    try:
        yield
    finally:
        lifecycle_stop.set()
        lifecycle_worker.join(timeout=5)
        from backend.services.async_runs import shutdown_async_run_coordinator
        from backend.services.core_runtime import shutdown_studio_runtime
        # Keep the closed singleton until dispatch workers have drained; a late
        # worker must not create a fresh runtime during application shutdown.
        shutdown_studio_runtime(clear=False)
        try:
            shutdown_async_run_coordinator()
        finally:
            shutdown_studio_runtime()


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    from contextlib import nullcontext
    from backend.core.local_instance import local_instance_lock
    guard = (nullcontext() if os.getenv("AGENTTREE_STUDIO_DEPLOYMENT") == "railway"
             else local_instance_lock(settings.execution_store_path.with_suffix(".lock")))
    with guard:
        async with _lifespan(application):
            yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)


@app.exception_handler(ServiceError)
async def handle_service_error(request: Request, exc: ServiceError) -> JSONResponse:
    if request.url.path.startswith(("/api/v1/", "/api/v2/", "/api/public/v3/")):
        return public_error(request, exc.status_code, getattr(exc, "error_code", "request_failed").lower(), str(exc))
    content: dict = {"detail": str(exc)}
    if hasattr(exc, "error_code"):
        content["error"] = {"code": exc.error_code, "message": str(exc)}
    return JSONResponse(status_code=exc.status_code, content=content)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Return useful validation errors without echoing submitted credentials."""
    safe_errors = [
        {key: value for key, value in error.items() if key not in ("input", "ctx")}
        for error in exc.errors()
    ]
    if request is not None and request.url.path.startswith(("/api/v1/", "/api/v2/", "/api/public/v3/")):
        return public_error(request, 422, "validation_error", "Request validation failed.")
    return JSONResponse(status_code=422, content={"detail": safe_errors})


@app.exception_handler(PublicAPIError)
async def handle_public_error(request: Request, exc: PublicAPIError) -> JSONResponse:
    response = public_error(request, exc.status_code, exc.code, exc.message)
    if exc.status_code == 429 and request.url.path.startswith("/api/public/v3/"):
        response.headers["Retry-After"] = "5"
    return response


@app.exception_handler(FastAPIHTTPException)
async def handle_http_error(request: Request, exc: FastAPIHTTPException) -> JSONResponse:
    if request.url.path.startswith("/api/public/v3/"):
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        codes = {404: "resource_not_found", 409: "state_conflict", 413: "payload_too_large", 422: "invalid_request"}
        return public_error(request, exc.status_code, detail.get("code", codes.get(exc.status_code, "request_failed")).lower(),
                            "The conversation request could not be completed.")
    if request.url.path.startswith(("/api/v1/", "/api/v2/", "/api/public/v3/")):
        return public_error(request, exc.status_code, "resource_not_found" if exc.status_code == 404 else "request_failed", "Resource not found." if exc.status_code == 404 else "Request failed.")
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    startup_logger.exception("Unhandled exception on %s %s", request.method, request.url.path, exc_info=exc)
    if request.url.path.startswith(("/api/v1/", "/api/v2/", "/api/public/v3/")):
        return public_error(request, 500, "internal_error", "An internal error occurred.")
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(AuthMiddleware)
app.add_middleware(PublicCORSMiddleware)
app.add_middleware(MeasureApi)

app.include_router(runtime_settings_router, prefix="/api")
app.include_router(learning_settings_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(public_v1_router)
app.include_router(public_v2_router)
app.include_router(public_v3_router)
app.include_router(studio_runs_router, prefix="/api")
app.include_router(workspace_router, prefix="/api")
app.include_router(chats_router, prefix="/api")
app.include_router(help_router, prefix="/api")
app.include_router(webhooks_router, prefix="/api")
app.include_router(health_router, prefix="/api")
app.include_router(dashboard_router, prefix="/api")
app.include_router(secrets_router, prefix="/api")
app.include_router(providers_router, prefix="/api")
app.include_router(trees_router, prefix="/api")
app.include_router(architect_router, prefix="/api")
app.include_router(learning_memory_router, prefix="/api")
app.include_router(knowledge_memory, prefix="/api")
app.include_router(templates_router, prefix="/api")
app.include_router(tool_catalog_router, prefix="/api")
app.include_router(tools_router, prefix="/api")
app.include_router(capabilities_router, prefix="/api")
app.include_router(runs_router, prefix="/api")
app.include_router(runtime_router, prefix="/api")
app.include_router(destinations_router, prefix="/api")
