"""TenantProfile endpoints -- CRUD within the current organization."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.live_principal import get_live_member_db, get_live_writer_db
from app.services.person_source_access import require_person_prepare
from app.core.tenant import (
    AuthContext,
    get_current_user,
    require_write_dep,
)
from app.repositories.tenant_profile_repo import TenantProfileRepository
from app.models.tenant_profile import TenantProfile
from app.repositories.person_repo import person_name_order

router = APIRouter(prefix="/api/tenant-profiles", tags=["tenant-profiles"])


class TenantProfileOut(BaseModel):
    id: str
    person_id: str
    notes: str

    model_config = {"from_attributes": True}


class TenantProfileCreate(BaseModel):
    person_id: str
    notes: str = ""


@router.get("", response_model=list[TenantProfileOut])
async def list_tenant_profiles(
    person_id: uuid.UUID | None = None,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
):
    repo = TenantProfileRepository(db, auth.organization_id)
    # The pickers show the contact's name, so a company stands under it.
    items = await repo.list_all(person_name_order(TenantProfile.person_id, shows_company=False))
    if person_id:
        items = [i for i in items if i.person_id == person_id]
    return [_to_out(p) for p in items]


@router.post("", response_model=TenantProfileOut, status_code=201)
async def create_tenant_profile(
    body: TenantProfileCreate,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_live_writer_db),
):
    await require_person_prepare(db, auth.organization_id, uuid.UUID(body.person_id))
    repo = TenantProfileRepository(db, auth.organization_id)
    profile = TenantProfile(
        person_id=uuid.UUID(body.person_id),
        notes=body.notes,
    )
    profile = await repo.create(profile)
    return _to_out(profile)


def _to_out(p: TenantProfile) -> TenantProfileOut:
    return TenantProfileOut(
        id=str(p.id),
        person_id=str(p.person_id),
        notes=p.notes,
    )
