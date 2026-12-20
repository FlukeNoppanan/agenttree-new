"""Provider connection and discovered-model endpoints."""

from fastapi import APIRouter, Depends, Query, Response, Request, status
from sqlalchemy.orm import Session

from backend.db.session import get_db
from backend.api.auth import current_user
from backend.schemas.provider import (
    ModelDiscoveryResponse,
    ProviderCreate,
    ProviderModelRead,
    ProviderModelVerificationResponse,
    ProviderRead,
    ProviderUpdate,
    VerifyProviderModelRequest,
)
from backend.services.model_discovery_service import ModelDiscoveryService
from backend.services.provider_service import ProviderService
from backend.schemas.dependency import ResourceDependencies
from backend.services.dependency_service import DependencyService

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("/{provider_id}/dependencies", response_model=ResourceDependencies)
def provider_dependencies(provider_id: str, request: Request, database: Session = Depends(get_db)) -> ResourceDependencies:
    return DependencyService(database, current_user(request, database)).provider(provider_id)


@router.get("", response_model=list[ProviderRead])
def list_providers(database: Session = Depends(get_db)) -> list[ProviderRead]:
    return ProviderService(database).list()


@router.post("", response_model=ProviderRead, status_code=status.HTTP_201_CREATED)
def create_provider(
    payload: ProviderCreate,
    database: Session = Depends(get_db),
) -> ProviderRead:
    return ProviderService(database).create(payload)


@router.get("/{provider_id}", response_model=ProviderRead)
def get_provider(
    provider_id: str,
    database: Session = Depends(get_db),
) -> ProviderRead:
    return ProviderService(database).get(provider_id)


@router.put("/{provider_id}", response_model=ProviderRead)
def update_provider(
    provider_id: str,
    payload: ProviderUpdate,
    database: Session = Depends(get_db),
) -> ProviderRead:
    return ProviderService(database).update(provider_id, payload)


@router.delete("/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider(
    provider_id: str,
    database: Session = Depends(get_db),
) -> Response:
    ProviderService(database).delete(provider_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{provider_id}/test", response_model=ProviderRead)
def test_provider(
    provider_id: str,
    database: Session = Depends(get_db),
) -> ProviderRead:
    return ModelDiscoveryService(database).test_connection(provider_id)


@router.post("/{provider_id}/discover-models", response_model=ModelDiscoveryResponse)
def discover_provider_models(
    provider_id: str,
    database: Session = Depends(get_db),
) -> ModelDiscoveryResponse:
    return ModelDiscoveryService(database).discover_models(provider_id)


@router.post("/{provider_id}/discover-catalog", response_model=ModelDiscoveryResponse)
def discover_provider_catalog(
    provider_id: str,
    database: Session = Depends(get_db),
) -> ModelDiscoveryResponse:
    return ModelDiscoveryService(database).discover_catalog(provider_id)


@router.post(
    "/{provider_id}/verify-model",
    response_model=ProviderModelVerificationResponse,
)
def verify_provider_model(
    provider_id: str,
    payload: VerifyProviderModelRequest,
    database: Session = Depends(get_db),
    force: bool = Query(default=True),
) -> ProviderModelVerificationResponse:
    return ModelDiscoveryService(database).verify_model(provider_id, payload.model_id, force=force)


@router.get("/{provider_id}/models", response_model=list[ProviderModelRead])
def list_provider_models(
    provider_id: str,
    include_unusable: bool = Query(default=False),
    database: Session = Depends(get_db),
) -> list[ProviderModelRead]:
    return ProviderService(database).models(provider_id, include_unusable=include_unusable)


@router.post("/{provider_id}/qualification/start", status_code=status.HTTP_204_NO_CONTENT)
def start_provider_qualification(provider_id: str, database: Session = Depends(get_db)):
    from backend.services.qualification_control import start_qualification
    ProviderService(database).require_operational(provider_id)
    start_qualification(provider_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{provider_id}/qualification/stop", status_code=status.HTTP_204_NO_CONTENT)
def stop_provider_qualification(provider_id: str, database: Session = Depends(get_db)):
    from backend.services.qualification_jobs import cancel
    ProviderService(database).get_model(provider_id)
    cancel(database, provider_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{provider_id}/qualification/jobs", status_code=202)
def background_verify(provider_id: str, payload: VerifyProviderModelRequest, request: Request,
                      batch: bool = False, database: Session = Depends(get_db)):
    from backend.services.qualification_jobs import submit
    return submit(database, provider_id, current_user(request, database), payload.model_id, batch)


@router.get("/{provider_id}/qualification/job")
def qualification_progress(provider_id: str, database: Session = Depends(get_db)):
    from backend.services.qualification_jobs import progress
    return progress(database, provider_id)


@router.post("/{provider_id}/qualification/onboard", status_code=202)
def onboard(provider_id: str, request: Request, validate_connection: bool = True, database: Session = Depends(get_db)):
    from backend.services.qualification_jobs import submit
    return submit(database, provider_id, current_user(request, database), inventory_refresh=True,
                  validate_connection=validate_connection)


@router.post("/{provider_id}/qualification/pause", status_code=204)
def pause(provider_id: str, database: Session = Depends(get_db)):
    from backend.services.qualification_jobs import control
    ProviderService(database).get_model(provider_id)
    control(database, provider_id, pause=True)
    return Response(status_code=204)


@router.post("/{provider_id}/qualification/resume", status_code=202)
def resume(provider_id: str, request: Request, database: Session = Depends(get_db)):
    from backend.services.qualification_jobs import submit
    return submit(database, provider_id, current_user(request, database), resume=True)
