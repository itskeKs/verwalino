"""Session organization, quota summary and audited portable exports."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant import AuthContext, get_current_user, get_db, require_admin_dep
from app.repositories.organization_repo import OrganizationRepository
from app.core.live_principal import get_live_member_db
from app.services.quota_service import quota_summary
from app.core.live_principal import require_live_principal
from app.core.db import get_session_factory, set_tenant_context
from app.core.locking import bound_lock_waits
from app.services.organization_export_service import create_export, download_export
from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from app.core.storage import attachment_content_disposition

router = APIRouter(prefix="/api/organizations", tags=["organizations"])
logger = logging.getLogger(__name__)
EXPORT_FAILED = ("Der Export konnte nicht erstellt werden. Bitte versuchen Sie es später erneut. "
                 "Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.")


async def get_export_db(auth: AuthContext = Depends(require_admin_dep)):
    # Commit the successful audit and artifact before the response discloses
    # bytes. A failure rolls back and removes the unpublished artifact.
    async with get_session_factory()() as db:
        try:
            async with db.begin():
                await set_tenant_context(db, auth.organization_id)
                from sqlalchemy import text
                await db.execute(text("SELECT set_config('app.current_user_id',:actor,true)"), {"actor": str(auth.user_id)})
                await require_live_principal(db, auth, writer=False, administrator=True)
                yield db
        except BaseException:
            for stream in db.info.pop("export_response_streams", []):
                stream.close()
            raise


def _import_statement(exceeded):
    """What the import capacity of this installation says about the archive (#1332), on both export responses: the archive
    is delivered whichever it is. `X-Export-Exceeded` lists the limits it exceeds as JSON, each with name, figure and limit."""
    if not exceeded:
        return {"X-Export-Importable": "true"}
    return {"X-Export-Importable": "false", "X-Export-Exceeded": json.dumps([asdict(e) for e in exceeded], separators=(",", ":"))}


def _export_response(db, path, export_id, exceeded):
    # Open before releasing the transaction. Replacing an old artifact can then
    # unlink its pathname without interrupting an already authorized download.
    stream = path.open("rb")
    db.info.setdefault("export_response_streams", []).append(stream)
    def chunks():
        try:
            while chunk := stream.read(64 * 1024):
                yield chunk
        finally:
            stream.close()
    return StreamingResponse(chunks(), media_type="application/gzip", background=BackgroundTask(stream.close),
        headers={"X-Export-ID": str(export_id), "Cache-Control": "private, no-store",
                 "Content-Disposition": attachment_content_disposition(f"verwalino-{export_id}.tar.gz"),
                 "X-Content-Type-Options": "nosniff", **_import_statement(exceeded)})


@router.post("/export")
async def export_organization(request: Request,
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(get_export_db, scope="function"),
):
    try:
        export_id, path, exceeded = await create_export(db, auth, app_version=request.app.version)
    except HTTPException:
        raise
    except Exception as exc:
        # The request ID of the answer finds this line, which keeps the cause (#1107).
        logger.exception("Organization export failed")
        raise HTTPException(500, EXPORT_FAILED) from exc
    return _export_response(db, path, export_id, exceeded)


@router.get("/export/{export_id}")
async def get_organization_export(export_id: uuid.UUID,
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(get_export_db, scope="function"),
):
    path, exceeded = await download_export(db, auth, export_id)
    return _export_response(db, path, export_id, exceeded)


class QuotaUsage(BaseModel):
    storage_bytes: int
    properties: int
    units: int
    ai_budget_usd: str


class QuotaLimits(BaseModel):
    storage_bytes: int | None
    upload_bytes: int | None
    properties: int | None
    units: int | None
    ai_budget_usd: str | None


class QuotaOut(BaseModel):
    plan: str
    usage: QuotaUsage
    limits: QuotaLimits


@router.get("/quota", response_model=QuotaOut)
async def get_organization_quota(
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
):
    return await quota_summary(db, auth.organization_id)


class OrgOut(BaseModel):
    id: str
    name: str
    import_available: bool = False
    deletion: dict | None = None

    model_config = {"from_attributes": True}


@router.get("/me", response_model=OrgOut)
async def get_my_org(
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the current user's organization."""
    repo = OrganizationRepository(db)
    org = await repo.get_by_id(auth.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation nicht gefunden.")
    from app.services.organization_deletion_service import deletion_status
    # Availability describes the action, not admission. Only an actual import
    # acquires the ACL lock and checks whether domain tables are empty.
    state = await deletion_status(db, auth.organization_id)
    available = auth.role == 'OWNER_ADMIN' and (not state or state['status'] not in {'cooling_off', 'deleted_pending_retention'})
    return OrgOut(id=str(org.id), name=org.name, import_available=available, deletion=state)


class LegalAssentOut(BaseModel):
    document: str
    version: str
    assented_at: datetime
    admin_name: str


@router.get("/legal-assents", response_model=list[LegalAssentOut])
async def get_legal_assents(
    auth: AuthContext = Depends(require_admin_dep),
    db: AsyncSession = Depends(get_live_member_db),
):
    """The document versions this organization agreed to, when and by whom (administrators only)."""
    rows = (await db.execute(text(
        'SELECT DISTINCT ON (a.document) a.document, a.version, a.assented_at,'
        ' u.display_name AS admin_name'
        ' FROM legal_document_assent a JOIN "user" u ON u.id=a.user_id AND u.organization_id=a.organization_id'
        ' WHERE a.organization_id=:org ORDER BY a.document, a.assented_at DESC, a.id'),
        {'org': str(auth.organization_id)})).mappings().all()
    return [LegalAssentOut(**row) for row in rows]


async def get_import_db(auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    await require_live_principal(db, auth, writer=True, exclusive=True, administrator=True)
    return db


@router.post("/import")
async def import_archive(file: UploadFile = File(...), auth: AuthContext = Depends(require_admin_dep),
                         db: AsyncSession = Depends(get_import_db)):
    from app.services.organization_import_service import import_organization
    return await import_organization(db, auth, file.file)


class DeletionConfirmation(BaseModel):
    organization_name: str


async def get_deletion_db(auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    # Lifecycle admission must bound the ACL acquisition before the service runs.
    await bound_lock_waits(db)
    await require_live_principal(db, auth, writer=True, exclusive=True, administrator=True)
    return db


@router.post("/deletion")
async def request_organization_deletion(auth: AuthContext = Depends(require_admin_dep),
                                      db: AsyncSession = Depends(get_deletion_db)):
    from app.services.organization_deletion_service import request_deletion
    return await request_deletion(db, auth)


@router.post("/deletion/confirm")
async def confirm_organization_deletion(body: DeletionConfirmation, auth: AuthContext = Depends(require_admin_dep),
                                      db: AsyncSession = Depends(get_deletion_db)):
    from app.services.organization_deletion_service import confirm_deletion
    return await confirm_deletion(db, auth, body.organization_name)


@router.post("/deletion/cancel")
async def cancel_organization_deletion(auth: AuthContext = Depends(require_admin_dep),
                                     db: AsyncSession = Depends(get_deletion_db)):
    from app.services.organization_deletion_service import cancel_deletion
    return await cancel_deletion(db, auth)
