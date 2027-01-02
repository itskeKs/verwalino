"""BankAccount endpoints -- minimal CRUD for M6 frontend (Zahlungen need a BankAccount).

RBAC (like M0-M4): GET for all roles; POST requires a write role.
Organization-scoped via the standard tenant repo pattern.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from app.core.iban import validate_iban
from app.core.live_principal import get_live_member_db, get_live_writer_db
from app.core.rbac import ScopeCapability
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant import AuthContext, get_current_user, require_write_dep
from app.models.bank_account import BankAccount
from app.services.financial_scope_service import FinancialScopeService
from app.repositories.bank_account_repo import BankAccountRepository
from app.repositories.bank_transaction_repo import BankTransactionRepository
from app.core.uploads import read_upload_limited
from app.engine import bank_account_iban
from app.engine.bank_import import BankImportError, MAX_IMPORT_BYTES
from app.services.bank_import_service import BankImportService

router = APIRouter(prefix="/api/bank-accounts", tags=["bank_accounts"])

IBAN_BLANK = "Die IBAN darf nicht leer sein. Lassen Sie das Feld frei, wenn das Konto keine IBAN hat."


def clean_iban(value: str | None, *, account_type: str | None = None) -> str | None:
    """The IBAN as this API stores it: trimmed, never blank, checked, and present where `bank_account_iban.iban_refusal` says the type needs one."""
    if (refusal := bank_account_iban.iban_refusal(account_type, value)) is not None:
        raise HTTPException(422, {"code": refusal.code, "field": "iban", "message": refusal.message})
    cleaned = value.strip() if value is not None else None
    if cleaned:
        try:
            validate_iban(cleaned)
        except ValueError as exc:
            raise HTTPException(422, {"code": "bank_account_iban_invalid", "field": "iban", "message": str(exc)}) from exc
        return cleaned
    if value is None:
        return None
    raise HTTPException(422, {"code": "bank_account_iban_blank", "field": "iban", "message": IBAN_BLANK})


def require_label(value: str) -> None:
    if not value.strip():
        raise HTTPException(422, {"code": "bank_account_label_missing", "field": "label",
                                  "message": "Bitte geben Sie eine Bezeichnung ein."})


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class BankAccountCreate(BaseModel):
    accounting_scope_id: uuid.UUID | None = None
    property_id: str
    account_type: str  # LAUFEND | RUECKLAGE | KAUTION
    label: str
    iban: str | None = None
    bic: str | None = None
    bank_name: str | None = None


class BankAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, max_length=255)
    bank_name: str | None = Field(default=None, max_length=255)
    iban: str | None = Field(default=None, max_length=34)
    bic: str | None = Field(default=None, max_length=11)
    is_active: StrictBool | None = None

    @field_validator("label", "is_active")
    @classmethod
    def reject_null(cls, value):
        if value is None:
            raise ValueError("Field cannot be null")
        return value


class BankAccountOut(BaseModel):
    is_active: bool
    property_name: str | None = None
    accounting_scope_label: str | None = None
    id: str
    organization_id: str
    property_id: str
    account_type: str
    label: str
    iban: str | None
    bic: str | None
    bank_name: str | None

    model_config = {"from_attributes": True}


class BankImportTransactionOut(BaseModel):
    booking_date: date
    value_date: date
    amount: Decimal
    counterparty_name: str | None
    counterparty_iban: str | None
    purpose: str | None
    import_hash: str
    is_duplicate: bool


class BankImportOut(BaseModel):
    count: int
    new_count: int
    duplicate_count: int
    imported_count: int
    total_amount: Decimal
    new_total_amount: Decimal
    date_from: date | None
    date_to: date | None
    transactions: list[BankImportTransactionOut]
    preview_truncated: bool


class BankTransactionOut(BaseModel):
    id: uuid.UUID
    bank_account_id: uuid.UUID
    booking_date: date
    value_date: date
    amount: Decimal
    counterparty_name: str | None
    counterparty_iban: str | None
    purpose: str | None
    status: Literal["NEU", "ZUGEORDNET", "IGNORIERT"]
    cost_entry_id: uuid.UUID | None = None

    model_config = {"from_attributes": True}


class BankTransactionPageOut(BaseModel):
    items: list[BankTransactionOut]
    next_offset: int | None


def _to_out(a: BankAccount, property_name: str | None = None, scope_label: str | None = None) -> BankAccountOut:
    return BankAccountOut(
        is_active=a.is_active,
        property_name=property_name,
        accounting_scope_label=scope_label,
        id=str(a.id),
        organization_id=str(a.organization_id),
        property_id=str(a.property_id),
        account_type=a.account_type,
        label=a.label,
        iban=a.iban,
        bic=a.bic,
        bank_name=a.bank_name,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("", response_model=list[BankAccountOut])
async def list_bank_accounts(
    property_id: uuid.UUID | None = None,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
):
    repo = BankAccountRepository(db, auth.organization_id)
    items = await repo.list_with_property_names(property_id)
    return [_to_out(account, name, scope_label) for account, name, scope_label in items]


@router.get("/{account_id}", response_model=BankAccountOut)
async def get_bank_account(
    account_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
):
    repo = BankAccountRepository(db, auth.organization_id)
    account = await repo.get_by_id(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Bankkonto nicht gefunden.")
    return _to_out(account, scope_label=await repo.scope_label(account.id))


@router.post("", response_model=BankAccountOut, status_code=201)
async def create_bank_account(
    body: BankAccountCreate,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_live_writer_db),
):
    valid_types = {"LAUFEND", "RUECKLAGE", "KAUTION"}
    if body.account_type not in valid_types:
        raise HTTPException(
            status_code=422,
            detail="Der Kontotyp ist ungültig. Bitte wählen Sie einen der angebotenen Kontotypen.",
        )

    require_label(body.label)
    iban = clean_iban(body.iban, account_type=body.account_type)
    repo = BankAccountRepository(db, auth.organization_id)
    account = BankAccount(
        organization_id=auth.organization_id,
        property_id=uuid.UUID(body.property_id),
        account_type=body.account_type,
        label=body.label,
        iban=iban,
        bic=body.bic,
        bank_name=body.bank_name,
    )
    await FinancialScopeService(db, auth.organization_id, auth.user_id).prepare_new(account, body.accounting_scope_id)
    account = await repo.create(account)
    return _to_out(account, scope_label=await repo.scope_label(account.id))


@router.patch("/{account_id}", response_model=BankAccountOut)
async def update_bank_account(
    account_id: uuid.UUID,
    body: BankAccountUpdate,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_live_writer_db),
):
    updates = body.model_dump(exclude_unset=True)
    context = FinancialScopeService(db, auth.organization_id, auth.user_id)
    await context.lock_inputs()
    repo = BankAccountRepository(db, auth.organization_id)
    account = await repo.get_by_id_for_update(account_id)
    if account is None:
        raise HTTPException(404, "Bankkonto nicht gefunden.")
    await context.enter(account, capability=ScopeCapability.PREPARE)
    if not await db.scalar(text("SELECT property_source_permitted(:org,'property',:property,'prepare')"),
            {"org": auth.organization_id, "property": account.property_id}):
        raise HTTPException(404, "Bankkonto nicht gefunden oder nicht zur Bearbeitung zugänglich.")
    if "label" in updates:
        require_label(updates["label"])
    # A request that names the IBAN is judged like create, with the type the account has (it cannot be edited); one that
    # does not name it leaves an account saved before the rule of #618 as it is.
    if "iban" in updates:
        updates["iban"] = clean_iban(updates["iban"], account_type=account.account_type)
    for key, value in updates.items():
        setattr(account, key, value)
    try:
        await db.flush()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23514":
            raise HTTPException(409, "IBAN und BIC eines bereits verwendeten Bankkontos können nicht geändert werden. Bitte legen Sie stattdessen ein neues Bankkonto an.") from exc
        raise
    return _to_out(account, scope_label=await repo.scope_label(account.id))


@router.get("/{account_id}/transactions", response_model=BankTransactionPageOut)
async def list_bank_transactions(
    account_id: uuid.UUID,
    status: Literal["NEU", "ZUGEORDNET", "IGNORIERT"] | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_live_member_db),
):
    if await BankAccountRepository(db, auth.organization_id).get_by_id(account_id) is None:
        raise HTTPException(status_code=404, detail="Bankkonto nicht gefunden.")
    rows = await BankTransactionRepository(db, auth.organization_id).list_page_by_account(
        account_id, status=status, offset=offset, limit=limit,
    )
    return {"items": rows[:limit], "next_offset": offset + limit if len(rows) > limit else None}


@router.post("/{account_id}/imports", response_model=BankImportOut)
async def import_bank_statement(
    account_id: uuid.UUID,
    file: UploadFile = File(...),
    dry_run: bool = True,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_live_writer_db),
):
    try:
        content = await read_upload_limited(file, max_bytes=MAX_IMPORT_BYTES)
        return await BankImportService(db, auth.organization_id).import_statement(
            account_id, content, file.filename or "", dry_run=dry_run,
        )
    except BankImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()
