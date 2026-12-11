"""Bank matching proposals and atomic pending-only assignment/ignore (T21)."""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.bank_accounts import BankTransactionOut
from app.api.payments import PaymentMutationOut, payment_mutation_out
from app.core.tenant import AuthContext, get_current_user, get_db, require_write_dep
from app.services.bank_import_service import BankImportService
from app.services.payment_service import OWNER_TYPES

router = APIRouter(prefix="/api/bank-transactions", tags=["bank-transactions"])
Status = Literal["NEU", "ZUGEORDNET", "IGNORIERT"]
PaymentType = Literal["KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG", "KAUTION", "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "RUECKLAGENENTNAHME", "SONDERZAHLUNG", "NACHZAHLUNG"]


class AssignmentLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_type: PaymentType
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2, allow_inf_nan=False)]
    period_year: Annotated[int, Field(ge=1, le=9999, strict=True)]
    period_month: Annotated[int, Field(ge=1, le=12, strict=True)]
    lease_agreement_id: uuid.UUID | None = None
    tenant_profile_id: uuid.UUID | None = None
    owner_profile_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    reserve_cost_entry_id: uuid.UUID | None = None
    reserve_register_entry_id: uuid.UUID | None = None
    note: Annotated[str, Field(max_length=500)] | None = None

    @model_validator(mode="after")
    def coherent_target(self):
        tenant = self.lease_agreement_id is not None
        owner = self.owner_profile_id is not None
        if self.payment_type == 'RUECKLAGENENTNAHME':
            if tenant or owner or self.tenant_profile_id:
                raise ValueError('Reserve payouts have no personal counterparty')
            return self
        # Let the service report the missing owner with the same typed error
        # as direct payment creation. Keep the split target shape checks.
        missing_owner = self.payment_type in OWNER_TYPES and not owner and self.tenant_profile_id is None
        if (tenant and owner or owner and self.tenant_profile_id is not None
                or not (tenant or owner or missing_owner)):
            raise ValueError("Choose exactly one lease or owner target")
        return self


class AssignmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: Annotated[list[AssignmentLine] | None, Field(min_length=1, max_length=100)] = None
    cost_entry_id: uuid.UUID | None = None

    @model_validator(mode='after')
    def exactly_one_assignment(self):
        if (self.lines is None) == (self.cost_entry_id is None):
            raise ValueError('Bitte Zahlungszeilen oder genau eine bestehende Kostenposition wählen.')
        return self


class MatchLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    payment_type: str
    period_year: int
    period_month: int
    amount: Decimal | None
    open_amount: Decimal
    lease_agreement_id: uuid.UUID | None
    tenant_profile_id: uuid.UUID | None
    owner_profile_id: uuid.UUID | None
    unit_id: uuid.UUID | None


class MatchSuggestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    target_name: str
    confidence: Literal["HIGH", "MEDIUM", "LOW"]
    lines: list[MatchLineOut]
    reasons: list[str]
    requires_review: bool
    unallocated_amount: Decimal


class TransactionWithSuggestionsOut(BankTransactionOut):
    suggestions: list[MatchSuggestionOut]


class TransactionPageOut(BaseModel):
    items: list[TransactionWithSuggestionsOut]
    next_offset: int | None


class StatusOut(BaseModel):
    id: uuid.UUID
    status: Status
    model_config = ConfigDict(from_attributes=True)


class AssignmentOut(StatusOut):
    payments: list[PaymentMutationOut]


@router.get("", response_model=TransactionPageOut)
async def list_transactions(
    status: Literal["ALL", "NEU", "ZUGEORDNET", "IGNORIERT"] | None = "NEU",
    bank_account_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await BankImportService(db, auth.organization_id, auth.user_id).list_transactions(
        bank_account_id=bank_account_id, status=None if status == "ALL" else status,
        limit=limit, offset=offset)


@router.post("/{transaction_id}/assign", response_model=AssignmentOut)
async def assign_transaction(
    transaction_id: uuid.UUID,
    body: AssignmentIn,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    service = BankImportService(db, auth.organization_id, auth.user_id)
    transaction, payments = await (
        service.assign_cost(transaction_id, body.cost_entry_id) if body.cost_entry_id is not None
        else service.assign(transaction_id, [line.model_dump() for line in body.lines]))
    return {"id": transaction.id, "status": transaction.status,
            "payments": [payment_mutation_out(payment, warning) for payment, warning in payments]}


@router.post("/{transaction_id}/ignore", response_model=StatusOut)
async def ignore_transaction(
    transaction_id: uuid.UUID,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    return await BankImportService(db, auth.organization_id, auth.user_id).ignore(transaction_id)
