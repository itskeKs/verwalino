"""Explicit reviewed scope configuration. This API does not activate team rollout."""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import ScopeCapability
from app.core.tenant import AuthContext, get_current_user, get_db, require_admin_dep
from app.models.accounting_scope import AccountingScope
from app.models.scope_grant import ScopeGrant
from app.models.user import User
from app.repositories.pagination import Page, PageQuery, page_query, page_rows
from app.schemas.accounting_scope import (
    BindingCreate, BindingOut, GrantCreate, GrantOut, GrantListOut, ScopeCreate, ScopeDetail, ScopeOut, ScopeUnitInput,
)
from app.services.accounting_scope_service import AccountingScopeService

from app.schemas.scope_payment_reconciliation import LegacyPaymentCandidate, ReconciliationCommand, ReconciliationResult
from app.services.scope_payment_reconciliation_service import ScopePaymentReconciliationService

from app.schemas.scope_control import ScopeControlCommand, ScopeControlEvent, ScopeControlState
from app.services.scope_control_service import ScopeControlService

router = APIRouter(prefix='/api/accounting-scopes', tags=['accounting_scopes'])


@router.get('/page', response_model=Page[ScopeOut])
async def page_scopes(property_id: uuid.UUID | None = None, management_mandate_id: uuid.UUID | None = None, capability: ScopeCapability | None = None,
                      scope_type: Literal['WEG', 'MIET', 'SEV'] | None = None, financial_creation: bool = False,
                      query: PageQuery = Depends(page_query), auth: AuthContext = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    filters = [AccountingScope.property_id == property_id] if property_id else []
    if management_mandate_id is not None:
        filters.append(AccountingScope.management_mandate_id == management_mandate_id)
    if capability is not None:
        filters.append(func.has_scope_capability(AccountingScope.organization_id, AccountingScope.id, capability.value))
    if scope_type is not None:
        filters.append(AccountingScope.scope_type == scope_type)
    if financial_creation:
        filters.append(AccountingScope.scope_type != 'SEV')
    context = f'{property_id or ""}:{management_mandate_id or ""}:{capability.value if capability else ""}:{scope_type or ""}:{financial_creation}'
    items, cursor = await page_rows(db, auth, AccountingScope, AccountingScope.label,
        [AccountingScope.label], query, filters=tuple(filters), context=context)
    return Page(items=[ScopeOut.model_validate(item) for item in items], next_cursor=cursor)


@router.post('', response_model=ScopeOut, status_code=201)
async def create_scope(body: ScopeCreate, idempotency_key: uuid.UUID = Header(),
                       auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    try:
        async with db.begin_nested():
            return await AccountingScopeService(db, auth).create_scope(body, idempotency_key)
    except IntegrityError:
        raise HTTPException(422, 'Die Angaben zum Abrechnungskreis widersprechen dem Objekt, dem Mandat oder der Eigentümer-Historie.') from None


@router.get('/control', response_model=ScopeControlState)
async def scope_control(auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db)):
    return await ScopeControlService(db, auth).current()


@router.post('/control', response_model=ScopeControlEvent, status_code=201)
async def change_scope_control(body: ScopeControlCommand, idempotency_key: uuid.UUID = Header(),
                               auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    return await ScopeControlService(db, auth).change(body, idempotency_key)


@router.get('/{scope_id}', response_model=ScopeDetail)
async def scope_detail(scope_id: uuid.UUID, capability: ScopeCapability | None = None, auth: AuthContext = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    service = AccountingScopeService(db, auth)
    scope = await service.require(scope_id, capability) if capability is not None else await service.get(scope_id)
    units = await service.repo.units(scope.id)
    return ScopeDetail(**ScopeOut.model_validate(scope).model_dump(),
        units=[ScopeUnitInput(unit_id=u.unit_id, owner_profile_id=u.owner_profile_id) for u in units])


@router.get('/{scope_id}/grants/page', response_model=Page[GrantListOut])
async def page_grants(scope_id: uuid.UUID, query: PageQuery = Depends(page_query),
                      auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db)):
    service = AccountingScopeService(db, auth)
    await service._require_administration()
    await service.get(scope_id)
    items, cursor = await page_rows(db, auth, ScopeGrant, ScopeGrant.reason, [ScopeGrant.reason],
        query, filters=(ScopeGrant.scope_id == scope_id,), context=str(scope_id))
    users = (await db.scalars(select(User).where(User.organization_id == auth.organization_id,
        User.id.in_([item.user_id for item in items])))).all() if items else []
    names = {user.id: user.display_name or user.email for user in users}
    return Page(items=[GrantListOut(**GrantOut.model_validate(item).model_dump(),
        user_display_name=names.get(item.user_id, 'Teammitglied nicht verfügbar')) for item in items], next_cursor=cursor)


@router.post('/{scope_id}/grants', response_model=GrantOut, status_code=201)
async def grant_scope(scope_id: uuid.UUID, body: GrantCreate, idempotency_key: uuid.UUID = Header(),
                      auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    return await AccountingScopeService(db, auth).create_grant(scope_id, body, idempotency_key)


@router.post('/{scope_id}/grants/{grant_id}/revoke', status_code=204)
async def revoke_scope(scope_id: uuid.UUID, grant_id: uuid.UUID,
                       auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    await AccountingScopeService(db, auth).revoke_grant(scope_id, grant_id)
    return Response(status_code=204)


@router.post('/{scope_id}/bindings', response_model=BindingOut, status_code=201)
async def bind_resource(scope_id: uuid.UUID, body: BindingCreate,
                        auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    binding = await AccountingScopeService(db, auth).bind_resource(scope_id, body)
    return BindingOut(id=binding.id, scope_id=binding.scope_id, resource_type=body.resource_type,
        resource_id=body.resource_id, reason=binding.reason)


@router.get('/{scope_id}/legacy-payments', response_model=Page[LegacyPaymentCandidate])
async def legacy_payment_preview(scope_id: uuid.UUID, query: PageQuery = Depends(page_query),
                                 auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db)):
    return await ScopePaymentReconciliationService(db, auth).preview(scope_id, query)


@router.post('/{scope_id}/legacy-payments', response_model=ReconciliationResult, status_code=201)
async def reconcile_payments(scope_id: uuid.UUID, body: ReconciliationCommand, idempotency_key: uuid.UUID = Header(),
                             auth: AuthContext = Depends(require_admin_dep), db: AsyncSession = Depends(get_db, scope="function")):
    return await ScopePaymentReconciliationService(db, auth).apply(scope_id, body, idempotency_key)
