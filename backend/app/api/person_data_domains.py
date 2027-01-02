"""Preparation of shared-data audiences; does not activate source restrictions."""
import uuid
from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.live_principal import get_live_member_db
from app.core.tenant import AuthContext, get_current_user, get_db, require_admin_dep
from app.models.person_data_domain import PersonDataDomain, PersonDataGrant
from app.models.user import User
from app.repositories.pagination import Page, PageQuery, page_query, page_rows
from app.repositories.person_repo import NAME_CURSOR, person_name_key
from app.schemas.person_data_domain import DomainCreate, DomainOut, DataGrantCreate, DataGrantOut, DataGrantListOut
from app.services.person_data_domain_service import CONTACT_LABEL, PersonDataDomainService

router = APIRouter(prefix='/api/person-data-domains',tags=['person_data_domains'])


@router.get('/page',response_model=Page[DomainOut])
async def page_domains(person_id: uuid.UUID | None = None, query: PageQuery = Depends(page_query),
                       auth: AuthContext = Depends(get_current_user), db: AsyncSession = Depends(get_live_member_db)):
    # In the order of the list of people. A contact the reader may not read has no key either: its domain comes first, by the
    # domain's own id, so the order says nothing about the hidden name.
    rows, cursor = await page_rows(db,auth,PersonDataDomain,person_name_key(PersonDataDomain.person_id),[CONTACT_LABEL],query,
        filters=(PersonDataDomain.person_id == person_id,) if person_id else (),context=f'{NAME_CURSOR}:{person_id or ""}')
    return Page(items=await PersonDataDomainService(db,auth).shown(rows),next_cursor=cursor)


@router.post('',response_model=DomainOut,status_code=201)
async def create_domain(body: DomainCreate,idempotency_key: uuid.UUID = Header(),
                        auth: AuthContext = Depends(require_admin_dep),db: AsyncSession = Depends(get_db, scope="function")):
    service = PersonDataDomainService(db,auth)
    return (await service.shown([await service.create(body,idempotency_key)]))[0]


@router.get('/{domain_id}',response_model=DomainOut)
async def domain_detail(domain_id: uuid.UUID,auth: AuthContext = Depends(get_current_user),db: AsyncSession = Depends(get_live_member_db)):
    service = PersonDataDomainService(db,auth)
    return (await service.shown([await service.get(domain_id)]))[0]


@router.get('/{domain_id}/grants/page',response_model=Page[DataGrantListOut])
async def page_grants(domain_id: uuid.UUID,query: PageQuery = Depends(page_query),
                      auth: AuthContext = Depends(require_admin_dep),db: AsyncSession = Depends(get_db)):
    service = PersonDataDomainService(db,auth)
    await service._require_administration()
    await service.get(domain_id)
    rows,cursor = await page_rows(db,auth,PersonDataGrant,PersonDataGrant.reason_code,[PersonDataGrant.reason_code],query,
                                  filters=(PersonDataGrant.domain_id == domain_id,),context=str(domain_id))
    users = (await db.scalars(select(User).where(User.organization_id == auth.organization_id,
        User.id.in_([row.user_id for row in rows])))).all() if rows else []
    names = {user.id:user.display_name or user.email for user in users}
    return Page(items=[DataGrantListOut(**DataGrantOut.model_validate(row).model_dump(),
        user_display_name=names.get(row.user_id,'Teammitglied nicht verfügbar')) for row in rows],next_cursor=cursor)


@router.post('/{domain_id}/grants',response_model=DataGrantOut,status_code=201)
async def grant_data(domain_id: uuid.UUID,body: DataGrantCreate,idempotency_key: uuid.UUID = Header(),
                     auth: AuthContext = Depends(require_admin_dep),db: AsyncSession = Depends(get_db, scope="function")):
    return await PersonDataDomainService(db,auth).grant_data(domain_id,body,idempotency_key)


@router.post('/{domain_id}/grants/{grant_id}/revoke',status_code=204)
async def revoke_data(domain_id: uuid.UUID,grant_id: uuid.UUID,
                      auth: AuthContext = Depends(require_admin_dep),db: AsyncSession = Depends(get_db, scope="function")):
    await PersonDataDomainService(db,auth).revoke_data(domain_id,grant_id)
    return Response(status_code=204)
