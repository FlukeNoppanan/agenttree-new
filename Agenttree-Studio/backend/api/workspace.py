"""Consumer workspace: visible apps, granted Trees and private chat Runs."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.api.auth import current_user
from backend.api.studio_runs import router as run_router
from backend.db.session import get_db
from backend.models.run import Run
from backend.services.auth_service import AuthService

router = APIRouter(prefix="/workspace", tags=["User workspace"])
CLI_PACKAGE = Path(__file__).resolve().parents[1] / "downloads" / "agenttree-cli-0.1.0.zip"


def private_chat_run(request: Request, database: Session = Depends(get_db)) -> None:
    user = current_user(request, database)
    run_id = request.path_params.get("run_id")
    if run_id:
        run = database.get(Run, run_id)
        if (run is None or run.submitted_by_user_id != user.id
                or not AuthService(database).can_use_tree(user, run.tree_id)):
            raise HTTPException(404, "Chat is not available")


@router.get("/catalog")
def catalog(request: Request, database: Session = Depends(get_db)) -> dict:
    user = current_user(request, database)
    service = AuthService(database)
    trees = service.my_trees(user)
    from backend.services.runtime_builder import RuntimeBuilder
    builder = RuntimeBuilder(database)
    readiness = {tree.id: (tree.status == "ready" and tree.current_version is not None
                 and tree.current_version.status == "ready"
                 and builder.validate_tree(tree).valid) for tree in trees}
    access_status = "ready"
    if not service.has_permission(user, "use_trees"):
        access_status = "use_permission_required"
    elif not trees:
        access_status = "no_tree_grants"
    elif not any(readiness.values()):
        access_status = "trees_not_ready"
    can_manage = service.has_permission(user, "manage_trees_agents")
    visible = (trees or service.accessible_trees(user)) if (
        can_manage or service.has_permission(user, "view_executions")
    ) else trees
    visible_teams = [
        {"id": tree.id, "name": tree.name, "description": tree.description, "status": tree.status,
         "ready": readiness.get(tree.id, False), "can_manage": can_manage,
         "agent_count": len(tree.current_version.agents) if tree.current_version else None}
        for tree in visible
    ]
    return {
        "access_status": access_status,
        "visible_teams": visible_teams,
        "trees": [{"id": tree.id, "name": tree.name, "description": tree.description,
                   "ready": readiness[tree.id]} for tree in trees],
        "cli_download": "/api/workspace/downloads/cli" if CLI_PACKAGE.is_file() else None,
        "cli_version": "0.1.0",
    }


@router.get("/downloads/cli")
def download_cli():
    if not CLI_PACKAGE.is_file():
        raise HTTPException(404, "Download is not ready")
    return FileResponse(CLI_PACKAGE, media_type="application/zip", filename=CLI_PACKAGE.name)


# Reuse the existing coordinator, cancellation, SSE and artifact services.
# The dependency additionally limits every chat read/cancel to its author.
router.include_router(run_router, dependencies=[Depends(private_chat_run)])
