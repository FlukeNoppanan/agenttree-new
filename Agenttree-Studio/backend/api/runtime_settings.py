"""Admin-only configuration with atomic lost-update protection."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError
from backend.api.auth import current_user
from backend.db.session import get_db
from backend.models.provider import ProviderConnection, ProviderModel
from backend.schemas.provider import ProviderType
from backend.models.runtime_policy import PolicyChange, RuntimePolicy
from backend.services.runtime_policy import CONTROLS, describe

router = APIRouter(prefix="/runtime-settings", tags=["system settings"])


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    values: dict[str, StrictInt] = Field(max_length=64)


@router.get("/scopes")
def scopes(db: Session = Depends(get_db)):
    groups = sorted({row.values["quota_group"] for row in db.scalars(select(RuntimePolicy).where(
        RuntimePolicy.scope.like("provider/%"))) if row.values.get("quota_group")})
    return [{"id":"system","name":"System"}] + [{"id":f"family/{kind.value}", "name":kind.value} for kind in ProviderType] + [{"id":f"quota/{n}", "name":f"Quota group {n}"} for n in groups] + [
        {"id":"provider/"+p.id,"name":p.name} for p in db.scalars(select(ProviderConnection))
    ] + [{"id":"model/"+m.id,"name":p.name+" · "+m.model_id}
         for m,p in db.execute(select(ProviderModel,ProviderConnection).join(ProviderConnection))]


@router.get("")
def read(scope: str = "system", db: Session = Depends(get_db)):
    return describe(db, scope)


def validate(payload, prior):
    if prior["revision"] != payload.revision:
        raise HTTPException(409, "Settings changed. Reload before saving.")
    for key,value in payload.values.items():
        if key not in prior["controls"] or not CONTROLS[key].low <= value <= CONTROLS[key].high:
            raise HTTPException(422, "Invalid setting, scope or range.")


@router.post("/preview")
def preview(payload: Change, scope: str = "system", db: Session = Depends(get_db)):
    validate(payload, describe(db, scope))
    return describe(db, scope, overrides=payload.values)


@router.put("")
def save(payload: Change, request: Request, scope: str = "system", db: Session = Depends(get_db)):
    actor = current_user(request, db)
    prior = describe(db, scope)
    validate(payload, prior)
    old = prior["overrides"]
    changes = {k:[old.get(k), payload.values.get(k)] for k in set(old) | set(payload.values)
               if old.get(k) != payload.values.get(k)}
    if changes:
        row = db.get(RuntimePolicy, scope)
        if row is None:
            row = RuntimePolicy(scope=scope)
            db.add(row)
        elif row.revision != payload.revision:
            raise HTTPException(409, "Settings changed. Reload before saving.")
        row.values = payload.values
        db.add(PolicyChange(actor=actor.id, scope=scope, changes=changes))
        try:
            db.commit()
        except (StaleDataError, IntegrityError):
            db.rollback()
            raise HTTPException(409, "Settings changed. Reload before saving.") from None
    return describe(db, scope)
