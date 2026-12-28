"""WEG-Jahresabrechnung + Vermoegensbericht endpoints (m4 section 10.4).

Both are settlement_run run_types (E4-1). Separate router from the BK path so
the WEG-specific create/compute payloads stay clear; the underlying entity is
the shared settlement_run.

RBAC: GET for all roles; POST/compute/finalize require write role. Foreign ID
-> 404. No DELETE of a finalized run (ADR-0003). PDF only for a finalized run.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import DBAPIError

from app.schemas.document_addressee import DocumentAddressee
from app.core.rbac import ScopeCapability
from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.core.tenant import AuthContext, get_current_user, get_db, require_write_dep
from app.engine.payment_placement import BLOCKS_FROM, at_least
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun
from app.repositories.settlement_repo import (
    SettlementLineRepository,
    SettlementRunRepository,
)
from app.services.financial_scope_service import FinancialScopeService
from app.services.render_names import (
    vermoegensbericht_render_names,
    weg_render_names,
)
from app.services.vermoegensbericht_pdf import render_vermoegensbericht_pdf
from app.services.weg_jahresabrechnung_pdf import render_weg_jahresabrechnung_pdf
from app.services.weg_late_bookings import late_booking_lines_of
from app.services.weg_owner_balance import block_balance_results, owner_balance_results
from app.services.weg_takebacks import refund_takeback_lines_of, takeback_lines_of
from app.services.weg_statement_resolution import BLOCK_PENDING, WegStatementResolutionService, resolution_links, resolution_recipients
from app.services.weg_settlement_service import (
    AssetItemEntry,
    AssetReportInputs,
    BankBalanceEntry,
    CostPaymentDeclaration,
    ManualOwnerAdvance,
    WegComputeExtras,
    WegSettlementService,
)
from app.services.reserve_ledger_service import (
    CONTRIBUTION_EXCEEDS_BOOKED, CORRECTION_ALREADY_ZERO, CORRECTION_AMOUNT_INVALID, CORRECTION_NOT_YOURS,
    ReserveLedgerService, _raise_reserve_opening_error,
)

router = APIRouter(prefix="/api/weg-settlements", tags=["weg-settlements"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class WegRunCreate(BaseModel):
    accounting_scope_id: uuid.UUID | None = None
    property_id: str
    economic_plan_id: str
    period_start: date
    period_end: date
    management_mandate_id: str | None = None

    @field_validator('economic_plan_id', mode='before')
    @classmethod
    def require_valid_plan_id(cls, value):
        try:
            uuid.UUID(value)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(422, {'code': 'WEG_PLAN_REQUIRED',
                'message': 'Bitte wählen Sie einen gültigen Wirtschaftsplan.'}) from None
        return value


class PlanSuccessorSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_plan_id: uuid.UUID
    successor_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=2000)
    confirmed: bool = Field(strict=True)


class PaidAdvanceIn(BaseModel):
    owner_profile_id: str
    paid_total: str


class CostPaymentIn(BaseModel):
    """The declared payment of a cost that no bank line evidences (#903): a date and a community account, or neither."""

    model_config = ConfigDict(extra='forbid')
    cost_entry_id: uuid.UUID
    paid_on: date | None = None
    bank_account_id: uuid.UUID | None = None

    @model_validator(mode='after')
    def date_and_account_belong_together(self):
        if (self.paid_on is None) != (self.bank_account_id is None):
            raise ValueError('A declared payment names its date and its account, or neither')
        return self


class WegComputeRequest(BaseModel):
    reserve_opening_balance: str | None = None
    reserve_withdrawals_total: str | None = None
    reserve_override_reason: str = Field(default='', max_length=2000)
    paid_advances: list[PaidAdvanceIn]
    cost_payments: list[CostPaymentIn] = Field(default_factory=list, max_length=500)


class AssetReportCreate(BaseModel):
    accounting_scope_id: uuid.UUID | None = None
    property_id: str
    period_start: date
    period_end: date
    management_mandate_id: str | None = None


class BankBalanceIn(BaseModel):
    bank_account_id: str
    label: str
    account_type: str
    balance: str


class AssetItemIn(BaseModel):
    label: str
    amount: str


class AssetReportComputeRequest(BaseModel):
    reserve_opening_balance: str | None = None
    reserve_withdrawals_total: str | None = None
    reserve_contributions_total: str | None = None
    reserve_override_reason: str = Field(default='', max_length=2000)
    bank_balances: list[BankBalanceIn]
    receivables: list[AssetItemIn]
    payables: list[AssetItemIn]


class WegLineOut(BaseModel):
    id: str
    line_type: str
    addressee_owner_profile_id: str | None
    addressee_unit_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    addressee_since: date | None = Field(default=None, exclude_if=lambda value: value is None)
    cost_category_code: str | None
    label: str
    distribution_key: str | None
    total_amount: str | None
    distribution_base_total: str | None
    distribution_base_share: str | None
    time_share_days: int | None
    time_share_total_days: int | None
    amount: str
    sort_order: int
    note: str | None


class OwnerBalancePeriodOut(BaseModel):
    unit_number: str
    valid_from: str
    valid_to: str


class OwnerUnitSpitzeOut(BaseModel):
    """The Abrechnungsspitze of one unit and this owner's share of it (#899)."""

    unit_number: str
    key_date: str
    cost_total: str
    plan_reserve_soll: str
    plan_advance: str
    levy_soll: str
    abrechnungsspitze: str
    amount: str


class OwnerStatementPeriodOut(BaseModel):
    """The period of a statement a line names (#1121, #1122)."""

    start: date
    end: date


class OwnerTakeBackOut(BaseModel):
    """A credit of an earlier statement that a Storno took back in this statement (#1121, engine m4.19.0): one per `taken_back`
    entry of the frozen payment record that names the statements that credited it (`credited_by`)."""

    payment_type: str
    value_date: date
    reversed_on: date
    # The periods of the statements that credited the payment, in period order; empty where none of them can be read.
    credited: list[OwnerStatementPeriodOut]
    # What the Storno took back (the `paid` of the entry, the `levy` of a Sonderzahlung), never negative.
    amount: str


class OwnerRefundTakeBackOut(BaseModel):
    """A refund of an earlier statement that a Storno gave back in this statement (#1260, engine m4.19.0): one per `taken_back` entry of
    the frozen payment record that names the statements that charged it (`charged_by`)."""

    payment_type: str
    # The value date of the refund that was reversed.
    value_date: date
    # The Berlin day of the Storno's booking.
    reversed_on: date
    # What the Storno gave back (the `paid` of the entry, the `levy` of a Sonderzahlung), never negative or zero.
    amount: str


class OwnerLateBookingOut(BaseModel):
    """A payment this statement counts for a year that was already closed (#1122, engine m4.19.0): one per `carried` entry of the
    frozen payment record that names the statement that closed the year (`closed_by`)."""

    payment_type: str
    value_date: date
    # The period of the statement that closed the year without the payment; None where that statement cannot be read.
    closed: OwnerStatementPeriodOut | None = None
    # What the statement counts of the payment (the `cash` of the entry), never zero: positive for a credit, negative for a refund (#1260).
    amount: str


class OwnerBalanceOut(BaseModel):
    owner_profile_id: str
    owner_cost_total: str
    abrechnungsspitze: str
    # Absent only for an owner of the day of the resolution who owned no unit in the statement period (#901): the
    # statement has no Hausgeld figure of the period for them.
    plan_soll: str | None
    paid: str | None
    account_balance: str | None
    payment_amount: str
    levy_soll: str | None = None
    levy_paid: str | None = None
    levy_balance: str | None = None
    # The units whose Abrechnungsspitze the owner receives as owner on the key date; absent in statements of
    # engines before m4.14.0, whose Spitze is the owner's own.
    units: list[OwnerUnitSpitzeOut] | None = None
    # The credits of earlier statements that a Storno took back here, named with the year that credited them (#1121); the key is
    # absent where there is none, so the answer for a statement finalized by an earlier engine is what it always was.
    takebacks: list[OwnerTakeBackOut] | None = None
    # The payments credited here for a year that was already closed, named with that year (#1122); absent like `takebacks`.
    late_bookings: list[OwnerLateBookingOut] | None = None
    # The refunds a Storno gave back here, named with the Storno day (#1260); absent like `takebacks`.
    refund_takebacks: list[OwnerRefundTakeBackOut] | None = None
    ownership_periods: list[OwnerBalancePeriodOut]

    @model_serializer(mode='wrap')
    def _without_absent_lines(self, handler):
        found = handler(self)
        for key in ('takebacks', 'late_bookings', 'refund_takebacks'):
            if found.get(key) is None:
                found.pop(key, None)
        return found


class BlockUnitOut(BaseModel):
    unit_id: str
    unit_number: str
    since: date
    key_date: date
    cost_total: str
    plan_reserve_soll: str
    plan_advance: str
    levy_soll: str
    abrechnungsspitze: str


class BlockBalanceOut(BaseModel):
    unit_id: str
    unit_number: str
    since: date
    owner_profile_ids: list[str]
    period: OwnerStatementPeriodOut | None
    unit: BlockUnitOut | None = None
    subtotal_umlagefaehig: str
    subtotal_nicht_umlagefaehig: str
    subtotal_reserve: str
    reserve_notice: str | None = None
    owner_cost_total: str
    plan_advance: str
    plan_soll: str
    plan_reserve_soll: str
    abrechnungsspitze: str
    paid_advances: str
    paid: str
    account_balance: str
    payment_amount: str
    levy_soll: str | None = None
    levy_paid: str | None = None
    levy_balance: str | None = None
    cost_lines: list[dict]
    takebacks: list[OwnerTakeBackOut] | None = None
    late_bookings: list[OwnerLateBookingOut] | None = None
    refund_takebacks: list[OwnerRefundTakeBackOut] | None = None

    @model_serializer(mode='wrap')
    def _without_absent_fields(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None or k == 'period'}


class PaymentTransitionOut(BaseModel):
    """The previous statement that counted owner payments by the assigned month, which this one counted against (#907, engine m4.16.0)."""

    previous_period_start: date
    previous_period_end: date


class SavedBankBalanceOut(BaseModel):
    bank_account_id: str
    balance: str


class WegRunOut(BaseModel):
    addressees: list[DocumentAddressee] = []
    id: str
    organization_id: str
    property_id: str
    run_type: str
    period_start: date
    period_end: date
    economic_plan_id: str | None
    total_cost: str | None
    balance: str | None
    status: str
    snapshot_sha256: str | None
    engine_version: str
    finalized_at: str | None
    superseded_by_id: str | None
    # The accepted resolution that resolved the Abrechnungsspitze and its day, once linked (#900).
    resolution_id: str | None = None
    resolution_date: date | None = None
    lines: list[WegLineOut] = []
    owner_results: list[OwnerBalanceOut] = []
    block_results: list[BlockBalanceOut] | None = Field(default=None, exclude_if=lambda value: value is None)
    payment_transition: PaymentTransitionOut | None = None
    delete_restriction: dict[str, str] | None = None
    # The finalized statement that this draft corrects; the detail of a draft only, which the page needs to ask about and to open it (#1116).
    corrected_run_id: str | None = None
    # The Kontostand of each bank account in the last saved Datengrundlage of a Vermögensbericht draft; the detail of that draft only (#1155).
    saved_bank_balances: list[SavedBankBalanceOut] = []


class StatementResolutionReference(BaseModel):
    model_config = ConfigDict(extra='forbid')
    resolution_id: uuid.UUID


def _dec(value: str | None, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(value)
        if not result.is_finite():
            raise ValueError('finite amount required')
        return result
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=422, detail=f"Der Wert „{value}“ ist kein gültiger Betrag.")


async def _weg_extras(body: WegComputeRequest | None, svc: WegSettlementService, run_id: uuid.UUID, *, capability=ScopeCapability.PREPARE) -> WegComputeExtras:
    if body is None:
        return WegComputeExtras()
    paid = []
    for item in body.paid_advances:
        owner_id = uuid.UUID(item.owner_profile_id)
        try:
            amount = Decimal(item.paid_total)
            if not amount.is_finite():
                raise ValueError('finite amount required')
        except (InvalidOperation, ValueError):
            await svc.reject_paid_amount(run_id, owner_id, missing=not item.paid_total.strip(), capability=capability)
        paid.append(ManualOwnerAdvance(owner_profile_id=owner_id, paid_total=amount))
    declared = [CostPaymentDeclaration(cost_entry_id=item.cost_entry_id, paid_on=item.paid_on,
                                       bank_account_id=item.bank_account_id) for item in body.cost_payments]
    if len({item.cost_entry_id for item in declared}) != len(declared):
        raise HTTPException(422, {'code': 'weg_cost_payment_duplicate',
            'message': 'Für eine Kostenposition ist nur eine Zahlungserklärung möglich.'})
    return WegComputeExtras(
        cost_payments=sorted(declared, key=lambda item: str(item.cost_entry_id)),
        reserve_override_reason=body.reserve_override_reason,
        reserve_opening_balance=_dec(body.reserve_opening_balance, "reserve_opening_balance"),
        reserve_withdrawals_total=_dec(body.reserve_withdrawals_total, "reserve_withdrawals_total"),
        paid_advances=paid,
    )


def _report_inputs(body: AssetReportComputeRequest | None) -> AssetReportInputs:
    if body is None:
        return AssetReportInputs()
    return AssetReportInputs(
        reserve_override_reason=body.reserve_override_reason,
        reserve_opening_balance=_dec(body.reserve_opening_balance, "reserve_opening_balance"),
        reserve_withdrawals_total=_dec(body.reserve_withdrawals_total, "reserve_withdrawals_total"),
        reserve_contributions_total=_dec(body.reserve_contributions_total, "reserve_contributions_total"),
        bank_balances=[
            BankBalanceEntry(
                bank_account_id=uuid.UUID(b.bank_account_id), label=b.label,
                account_type=b.account_type, balance=_dec(b.balance, "balance"),
            )
            for b in body.bank_balances
        ],
        receivables=[AssetItemEntry(label=r.label, amount=_dec(r.amount, "amount")) for r in body.receivables],
        payables=[AssetItemEntry(label=p.label, amount=_dec(p.amount, "amount")) for p in body.payables],
    )


def _line_out(ln: SettlementLine, blocks: bool) -> WegLineOut:
    owner = None if blocks else ln.addressee_owner_profile_id
    return WegLineOut(
        id=str(ln.id),
        line_type=ln.line_type,
        addressee_owner_profile_id=str(owner) if owner else None,
        addressee_unit_id=str(ln.addressee_unit_id) if blocks and ln.addressee_unit_id else None,
        addressee_since=ln.addressee_since if blocks else None,
        cost_category_code=ln.cost_category_code,
        label=ln.label,
        distribution_key=ln.distribution_key,
        total_amount=str(ln.total_amount) if ln.total_amount is not None else None,
        distribution_base_total=str(ln.distribution_base_total) if ln.distribution_base_total is not None else None,
        distribution_base_share=str(ln.distribution_base_share) if ln.distribution_base_share is not None else None,
        time_share_days=ln.time_share_days,
        time_share_total_days=ln.time_share_total_days,
        amount=str(ln.amount),
        sort_order=ln.sort_order,
        note=ln.note,
    )


def _payment_transition(payload: dict | None) -> PaymentTransitionOut | None:
    frozen = ((payload or {}).get("inputs") or {}).get("payment_transition")
    if not frozen:
        return None
    period = frozen["previous_period"]
    return PaymentTransitionOut(previous_period_start=period["start"], previous_period_end=period["end"])


async def _named_payments(db, auth, runs) -> tuple[dict, dict, dict]:
    """The lines that name payments on the statements of `runs`, each by run id: the credits a Storno took back (#1121), the payments
    counted for a year that was already closed (#1122, the refunds of #1260 among them) and the refunds a Storno gave back (#1260)."""
    return (await takeback_lines_of(db, auth.organization_id, runs), await late_booking_lines_of(db, auth.organization_id, runs),
            await refund_takeback_lines_of(db, auth.organization_id, runs))


def _run_out(run: SettlementRun, lines: list[SettlementLine], *, delete_restriction=None, resolution=None,
             recipients=None, corrected_run_id=None, saved_bank_balances=(), takebacks=None, late_bookings=None,
             refund_takebacks=None) -> WegRunOut:
    blocks = run.run_type == 'WEG_JAHRESABRECHNUNG' and at_least(run.engine_version, BLOCKS_FROM)
    payload = run.snapshot_payload
    if run.run_type == 'WEG_JAHRESABRECHNUNG' and payload:
        result = payload.get('result')
        expected, forbidden = ('blocks', 'owners') if blocks else ('owners', 'blocks')
        if not isinstance(result, dict) or not isinstance(result.get(expected), list) or forbidden in result:
            raise RuntimeError('WEG statement result does not match its engine version')
    return WegRunOut(
        block_results=block_balance_results(payload, takebacks, late_bookings, refund_takebacks) if blocks and payload else None,
        addressees=(run.snapshot_payload or {}).get("addressees", []),
        owner_results=[] if blocks else owner_balance_results(run.snapshot_payload, recipients,
                                            resolution.resolution_date if resolution else None, takebacks, late_bookings,
                                            refund_takebacks),
        payment_transition=_payment_transition(run.snapshot_payload),
        id=str(run.id),
        organization_id=str(run.organization_id),
        property_id=str(run.property_id),
        run_type=run.run_type,
        period_start=run.period_start,
        period_end=run.period_end,
        economic_plan_id=str(run.economic_plan_id) if run.economic_plan_id else None,
        total_cost=str(run.total_cost) if run.total_cost is not None else None,
        balance=str(run.balance) if run.balance is not None else None,
        status=run.status,
        snapshot_sha256=run.snapshot_sha256,
        engine_version=run.engine_version,
        finalized_at=str(run.finalized_at) if run.finalized_at else None,
        superseded_by_id=str(run.superseded_by_id) if run.superseded_by_id else None,
        resolution_id=str(resolution.resolution_id) if resolution else None,
        resolution_date=resolution.resolution_date if resolution else None,
        lines=[_line_out(ln, blocks) for ln in lines],
        delete_restriction=delete_restriction,
        corrected_run_id=str(corrected_run_id) if corrected_run_id else None,
        saved_bank_balances=list(saved_bank_balances),
    )


async def _saved_bank_balances(db, auth, run):
    """What the last saved Datengrundlage of a Vermögensbericht draft holds as the Kontostand of each bank account (#1155).

    The typed balances are kept nowhere else before the first calculation; the page fills its fields from them after a reload.
    Only this draft's own declaration is read, never a sibling's, and a finalized report shows its lines instead.
    """
    if run.run_type != "VERMOEGENSBERICHT" or run.status != "draft":
        return []
    declaration = await CoverageDeclarationRepository(db, auth.organization_id).latest(run.id, "settlement")
    if declaration is None:
        return []
    return [SavedBankBalanceOut(bank_account_id=item["bank_account_id"], balance=item["balance"])
            for item in declaration.values["bank_balances"]]


async def _corrected_run_id(db, auth, run):
    """The statement a draft corrects (#1116); the page replaces its run by every answer of an action, so each one carries it."""
    if run.status != "draft":
        return None
    corrected = await SettlementRunRepository(db, auth.organization_id).corrected_run(run.id)
    return corrected.id if corrected else None


async def _checked_run_out(db, auth, run, lines):
    restriction = await WegSettlementService(db, auth.organization_id, auth.user_id).delete_restriction(run.id)
    takebacks, late, refunds = await _named_payments(db, auth, [run])
    return _run_out(run, lines, delete_restriction=restriction, corrected_run_id=await _corrected_run_id(db, auth, run),
                    takebacks=takebacks.get(run.id), late_bookings=late.get(run.id), refund_takebacks=refunds.get(run.id))


# ---------------------------------------------------------------------------
# Shared read endpoints (both run types)
# ---------------------------------------------------------------------------
class ReserveOverrideRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    component: Literal['OPENING', 'CONTRIBUTION', 'WITHDRAWAL', 'ADJUSTMENT', 'FUNDING']
    amount: Decimal | None = Field(default=None, max_digits=14, decimal_places=2, allow_inf_nan=False)
    corrected_opening_balance: Decimal | None = Field(default=None, max_digits=14, decimal_places=2, allow_inf_nan=False)
    expected_opening_balance: Decimal | None = Field(default=None, max_digits=14, decimal_places=2, allow_inf_nan=False)
    reason: str = Field(default='', max_length=2000)
    payment_id: uuid.UUID | None = None
    cost_entry_id: uuid.UUID | None = None
    register_entry_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None


@router.get('/{run_id}/reserve-ledger')
async def reserve_ledger(run_id: uuid.UUID, auth: AuthContext = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    service = ReserveLedgerService(db, auth.organization_id, auth.user_id)
    run = await service.subject(run_id)
    return await service.read_display(run)


@router.post('/{run_id}/reserve-ledger/overrides', status_code=201)
async def reserve_override(run_id: uuid.UUID, body: ReserveOverrideRequest,
                           auth: AuthContext = Depends(require_write_dep), db: AsyncSession = Depends(get_db, scope='function')):
    service = ReserveLedgerService(db, auth.organization_id, auth.user_id)
    run = await service.subject(run_id, write=True)
    try:
        entry = await service.add(run, **body.model_dump())
    except DBAPIError as exc:
        _raise_reserve_opening_error(exc)
        code = getattr(exc.orig, 'sqlstate', None)
        if code in {'23514', '23505', '23503'}:
            constraint = getattr(getattr(exc.orig, '__cause__', None), 'constraint_name', None)
            if constraint == 'reserve_contribution_exceeds_booked':
                raise HTTPException(422, CONTRIBUTION_EXCEEDS_BOOKED) from None
            if constraint == 'reserve_assignment_amount':
                raise HTTPException(422, {'code': 'RESERVE_ASSIGNMENT_EXCEEDS_PAYMENT',
                    'message': 'Die Rücklagenzuordnung muss zwischen null und dem vorzeichenbehafteten Zahlungsbetrag liegen.'}) from None
            duplicate_payment = code == '23505' and constraint == 'reserve_ledger_entry_organization_id_payment_id_key'
            raise HTTPException(409 if duplicate_payment else 422,
                {'code': 'RESERVE_PAYMENT_ALREADY_ASSIGNED' if duplicate_payment else 'RESERVE_INPUT_INVALID',
                 'message': 'Bitte prüfen Sie Rücklagenzeitraum, Auszahlung, Kostenbetrag und Beschlussverknüpfung.'}) from None
        raise
    return {'id': str(entry.id)}


class ReserveCorrectionReason(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reason: str = Field(default='', max_length=2000)


class ReserveContributionReduction(ReserveCorrectionReason):
    reduced_to: Decimal = Field(max_digits=14, decimal_places=2, allow_inf_nan=False)


async def _reduce_reserve_contribution(run_id, entry_id, reduced_to, reason, auth, db):
    """Reduce a Zuführungskorrektur to `reduced_to`, or take a correction back entirely where `reduced_to` is None."""
    service = ReserveLedgerService(db, auth.organization_id, auth.user_id)
    run = await service.subject(run_id, write=True, require_draft=False)
    try:
        async with db.begin_nested():
            entry = await (service.take_back(run, entry_id, reason) if reduced_to is None
                           else service.reduce_contribution(run, entry_id, reduced_to, reason))
    except DBAPIError as exc:
        constraint = getattr(getattr(exc.orig, '__cause__', None), 'constraint_name', None)
        _raise_reserve_opening_error(exc)
        if getattr(exc.orig, 'sqlstate', None) == '23514':
            if constraint == 'reserve_correction_inherited':
                raise HTTPException(409, CORRECTION_NOT_YOURS) from None
            if constraint == 'reserve_amount_invalid':
                raise HTTPException(422, CORRECTION_AMOUNT_INVALID) from None
            if constraint == 'reserve_correction_already_zero':
                raise HTTPException(422, CORRECTION_ALREADY_ZERO) from None
            if constraint in ('reserve_adjustment_exceeds_withdrawals', 'reserve_payout_evidence_required'):
                original = await service.repo.get_by_id(entry_id)
                if original is not None and original.component in ('WITHDRAWAL', 'ADJUSTMENT'):
                    refusal = await service.take_back_refusal(original, -await service.repo.current_contribution_amount(original))
                    if refusal:
                        raise HTTPException(422, refusal) from None
            if constraint == 'reserve_contribution_exceeds_booked':
                original = await service.repo.get_by_id(entry_id)
                if original is not None:
                    current = await service.repo.current_contribution_amount(original)
                    _, detail = await service.contribution_reduction_limit(run, original, current)
                    raise HTTPException(422, detail) from None
                raise HTTPException(422, CONTRIBUTION_EXCEEDS_BOOKED) from None
            if constraint == 'reserve_correction_reason_required':
                raise HTTPException(422, {'code': 'RESERVE_CORRECTION_REASON_REQUIRED',
                    'message': 'Bitte begründen Sie die Rücklagenkorrektur.'}) from None
            raise HTTPException(422, {'code': 'RESERVE_INPUT_INVALID',
                'message': 'Bitte prüfen Sie den verbleibenden Korrekturbetrag und den Einheitenbezug.'}) from None
        raise
    return {'id': str(entry.id)}


@router.post('/{run_id}/reserve-ledger/overrides/{entry_id}/reduce', status_code=201)
async def reduce_reserve_contribution(run_id: uuid.UUID, entry_id: uuid.UUID, body: ReserveContributionReduction,
        auth: AuthContext = Depends(require_write_dep), db: AsyncSession = Depends(get_db, scope='function')):
    return await _reduce_reserve_contribution(run_id, entry_id, body.reduced_to, body.reason, auth, db)


@router.post('/{run_id}/reserve-ledger/overrides/{entry_id}/delete', status_code=201)
async def delete_reserve_contribution(run_id: uuid.UUID, entry_id: uuid.UUID, body: ReserveCorrectionReason = ReserveCorrectionReason(),
        auth: AuthContext = Depends(require_write_dep), db: AsyncSession = Depends(get_db, scope='function')):
    return await _reduce_reserve_contribution(run_id, entry_id, None, body.reason, auth, db)


@router.get("", response_model=list[WegRunOut])
async def list_weg_runs(
    property_id: uuid.UUID | None = None,
    run_type: str = "WEG_JAHRESABRECHNUNG",
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List active WEG runs of one run_type (WEG_JAHRESABRECHNUNG | VERMOEGENSBERICHT).

    Lines are omitted in the list (load the detail for lines), mirroring the BK
    settlements list. Superseded (corrected) runs are excluded.
    """
    if run_type not in ("WEG_JAHRESABRECHNUNG", "VERMOEGENSBERICHT"):
        raise HTTPException(status_code=422, detail="Die Art der Abrechnung ist ungültig.")
    runs_repo = SettlementRunRepository(db, auth.organization_id)
    runs = await (
        runs_repo.list_by_property(property_id) if property_id else runs_repo.list_active()
    )
    runs = [r for r in runs if r.run_type == run_type and r.superseded_by_id is None]
    links = await resolution_links(db, auth.organization_id, [r.id for r in runs])
    frozen = await resolution_recipients(db, auth.organization_id, [r.id for r in runs])
    takebacks, late, refunds = await _named_payments(db, auth, runs)
    return [_run_out(r, [], resolution=links.get(r.id), recipients=frozen.get(r.id), takebacks=takebacks.get(r.id),
                     late_bookings=late.get(r.id), refund_takebacks=refunds.get(r.id)) for r in runs]


@router.get("/{run_id}", response_model=WegRunOut)
async def get_weg_run(
    run_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    runs_repo = SettlementRunRepository(db, auth.organization_id)
    run = await runs_repo.get_by_id(run_id)
    if run is None or run.run_type not in ("WEG_JAHRESABRECHNUNG", "VERMOEGENSBERICHT"):
        raise HTTPException(status_code=404, detail="WEG-Abrechnung nicht gefunden.")
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)
    restriction = await WegSettlementService(db, auth.organization_id, auth.user_id).delete_restriction(run_id)
    link = (await resolution_links(db, auth.organization_id, [run.id])).get(run.id)
    frozen = (await resolution_recipients(db, auth.organization_id, [run.id])).get(run.id)
    takebacks, late, refunds = await _named_payments(db, auth, [run])
    return _run_out(run, list(lines), delete_restriction=restriction, resolution=link, recipients=frozen,
                    corrected_run_id=await _corrected_run_id(db, auth, run),
                    saved_bank_balances=await _saved_bank_balances(db, auth, run),
                    takebacks=takebacks.get(run.id), late_bookings=late.get(run.id), refund_takebacks=refunds.get(run.id))


@router.delete('/{run_id}', status_code=204)
async def delete_weg_draft(run_id: uuid.UUID, auth: AuthContext = Depends(require_write_dep),
                           db: AsyncSession = Depends(get_db, scope="function")):
    await WegSettlementService(db, auth.organization_id, auth.user_id).delete_draft(run_id)
    return Response(status_code=204)


@router.delete('/asset-reports/{run_id}', status_code=204)
async def delete_asset_report_draft(run_id: uuid.UUID, auth: AuthContext = Depends(require_write_dep),
                                   db: AsyncSession = Depends(get_db, scope="function")):
    await WegSettlementService(db, auth.organization_id, auth.user_id).delete_draft(run_id, asset_report=True)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# WEG-Jahresabrechnung
# ---------------------------------------------------------------------------
@router.get('/{run_id}/input-owners', response_model=list[uuid.UUID])
async def input_owners(
    run_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await SettlementRunRepository(db, auth.organization_id).get_by_id(run_id)
    if run is None or run.run_type != 'WEG_JAHRESABRECHNUNG':
        raise HTTPException(404, 'WEG-Abrechnung nicht gefunden.')
    await FinancialScopeService(db, auth.organization_id, auth.user_id).enter(
        run, capability=ScopeCapability.READ)
    # Draft visibility alone does not authorize disclosure of its complete sources.
    if not await db.scalar(text(
        "SELECT property_financial_disclosure_access(:org,:property,'read')"),
        {'org': auth.organization_id, 'property': run.property_id}):
        raise HTTPException(404, 'Sie haben keinen Zugriff auf alle Finanzquellen des Objekts.')
    owners = await CoverageDeclarationRepository(db, auth.organization_id).owner_ids(run)
    return await OwnerProfileRepository(db, auth.organization_id).ids_in_name_order(owners)


@router.get('/{run_id}/economic-plan-successor')
async def plan_successor_preview(run_id: uuid.UUID, auth: AuthContext = Depends(require_write_dep),
                                 db: AsyncSession = Depends(get_db)):
    return await WegSettlementService(db, auth.organization_id, auth.user_id).plan_successor_preview(run_id)


@router.patch('/{run_id}/economic-plan', response_model=WegRunOut)
async def select_plan_successor(run_id: uuid.UUID, body: PlanSuccessorSelection,
                                auth: AuthContext = Depends(require_write_dep), db: AsyncSession = Depends(get_db, scope="function")):
    if not body.confirmed or not body.reason.strip():
        raise HTTPException(422, 'Bitte bestätigen Sie die Prüfung und geben Sie eine Begründung an.')
    run = await WegSettlementService(db, auth.organization_id, auth.user_id).select_plan_successor(
        run_id, body.expected_plan_id, body.successor_id, body.reason.strip())
    lines = await SettlementLineRepository(db, auth.organization_id).list_for_run(run.id)
    return await _checked_run_out(db, auth, run, list(lines))


@router.post("", response_model=WegRunOut, status_code=201)
async def create_weg_run(
    body: WegRunCreate,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    try:
        run = await svc.create_weg_draft(
            accounting_scope_id=body.accounting_scope_id,
            property_id=uuid.UUID(body.property_id),
            economic_plan_id=uuid.UUID(body.economic_plan_id),
            period_start=body.period_start,
            period_end=body.period_end,
            management_mandate_id=uuid.UUID(body.management_mandate_id) if body.management_mandate_id else None,
        )
    except DBAPIError as exc:
        _raise_reserve_opening_error(exc)
        raise
    return await _checked_run_out(db, auth, run, [])


@router.post("/{run_id}/compute", response_model=WegRunOut)
async def compute_weg_run(
    run_id: uuid.UUID,
    body: WegComputeRequest | None = None,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    run, _result = await svc.compute_weg(run_id, await _weg_extras(body, svc, run_id))
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)
    return await _checked_run_out(db, auth, run, list(lines))


@router.post("/{run_id}/finalize", response_model=WegRunOut)
async def finalize_weg_run(
    run_id: uuid.UUID,
    body: WegComputeRequest | None = None,
    auth: AuthContext = Depends(require_write_dep),
    # The PDF may be opened as soon as the success response arrives.
    db: AsyncSession = Depends(get_db, scope="function"),
):
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    run = await svc.finalize_weg(run_id, await _weg_extras(body, svc, run_id))
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)
    return await _checked_run_out(db, auth, run, list(lines))


@router.put("/{run_id}/resolution", response_model=WegRunOut)
async def link_weg_resolution(
    run_id: uuid.UUID,
    body: StatementResolutionReference,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Link the finalized statement once to the accepted resolution that resolved its Abrechnungsspitze (#900)."""
    run, link = await WegStatementResolutionService(db, auth.organization_id, auth.user_id).link(
        run_id, body.resolution_id)
    lines = await SettlementLineRepository(db, auth.organization_id).list_for_run(run.id)
    restriction = await WegSettlementService(db, auth.organization_id, auth.user_id).delete_restriction(run.id)
    frozen = (await resolution_recipients(db, auth.organization_id, [run.id])).get(run.id)
    takebacks, late, refunds = await _named_payments(db, auth, [run])
    return _run_out(run, list(lines), delete_restriction=restriction, resolution=link, recipients=frozen,
                    takebacks=takebacks.get(run.id), late_bookings=late.get(run.id), refund_takebacks=refunds.get(run.id))


# ---------------------------------------------------------------------------
# Paid advances derivation (T09)
# ---------------------------------------------------------------------------
class PaidAdvancesResult(BaseModel):
    owner_profile_id: str
    paid_total: str


@router.post("/{run_id}/paid-advances-derived", response_model=list[PaidAdvancesResult])
async def derive_paid_advances_route(
    run_id: uuid.UUID,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Derive paid advances per owner from actual payments (nachrichtlich)."""
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    run = await db.get(SettlementRun, run_id)
    if run is None or run.run_type != "WEG_JAHRESABRECHNUNG":
        raise HTTPException(status_code=404, detail="WEG-Abrechnung nicht gefunden.")
    
    result = await svc.derive_paid_advances(
        run.economic_plan_id, run.period_start.year, run.period_start, run.period_end, run_id=run.id)
    return [
        PaidAdvancesResult(
            owner_profile_id=str(r.owner_profile_id),
            paid_total=str(r.paid_total),
        )
        for r in result
    ]


# ---------------------------------------------------------------------------
# Vermoegensbericht
# ---------------------------------------------------------------------------
@router.post("/asset-reports", response_model=WegRunOut, status_code=201)
async def create_asset_report(
    body: AssetReportCreate,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    try:
        run = await svc.create_asset_report_draft(
            accounting_scope_id=body.accounting_scope_id,
            property_id=uuid.UUID(body.property_id),
            period_start=body.period_start,
            period_end=body.period_end,
            management_mandate_id=uuid.UUID(body.management_mandate_id) if body.management_mandate_id else None,
        )
    except DBAPIError as exc:
        _raise_reserve_opening_error(exc)
        raise
    return await _checked_run_out(db, auth, run, [])


@router.post("/asset-reports/{run_id}/compute", response_model=WegRunOut)
async def compute_asset_report(
    run_id: uuid.UUID,
    body: AssetReportComputeRequest | None = None,
    auth: AuthContext = Depends(require_write_dep),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    run, _result = await svc.compute_asset_report(run_id, _report_inputs(body))
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)
    return await _checked_run_out(db, auth, run, list(lines))


@router.post("/asset-reports/{run_id}/finalize", response_model=WegRunOut)
async def finalize_asset_report(
    run_id: uuid.UUID,
    body: AssetReportComputeRequest | None = None,
    auth: AuthContext = Depends(require_write_dep),
    # Commit before the client can request the finalized report's PDF.
    db: AsyncSession = Depends(get_db, scope="function"),
):
    svc = WegSettlementService(db, auth.organization_id, auth.user_id)
    run = await svc.finalize_asset_report(run_id, _report_inputs(body))
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)
    return await _checked_run_out(db, auth, run, list(lines))


# ---------------------------------------------------------------------------
# PDFs
# ---------------------------------------------------------------------------
@router.get("/{run_id}/pdf")
async def get_weg_pdf(
    run_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    runs_repo = SettlementRunRepository(db, auth.organization_id)
    run = await runs_repo.get_by_id(run_id)
    if run is None or run.run_type != "WEG_JAHRESABRECHNUNG":
        raise HTTPException(status_code=404, detail="WEG-Abrechnung nicht gefunden.")
    if run.status != "finalized":
        raise HTTPException(status_code=409, detail="Das PDF ist erst nach dem Finalisieren verfügbar.")
    await FinancialScopeService(db, auth.organization_id, auth.user_id).require_export(run)
    if at_least(run.engine_version, BLOCKS_FROM):
        raise HTTPException(409, {'code': 'weg_statement_pdf_pending', 'message': BLOCK_PENDING})
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)

    # Anzeige-Namen: eingefroren aus dem Snapshot (finalisiert), sonst live.
    dn = await weg_render_names(db, auth.organization_id, run)

    link = (await resolution_links(db, auth.organization_id, [run.id])).get(run.id)
    frozen = (await resolution_recipients(db, auth.organization_id, [run.id])).get(run.id)
    takebacks, late, refunds = await _named_payments(db, auth, [run])
    pdf_bytes = render_weg_jahresabrechnung_pdf(run, list(lines), dn,
                                                resolution_date=link.resolution_date if link else None, recipients=frozen,
                                                takebacks=takebacks.get(run.id), late_bookings=late.get(run.id),
                                                refund_takebacks=refunds.get(run.id))
    return StreamingResponse(
        iter([pdf_bytes]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="weg-jahresabrechnung-{run_id}.pdf"',
            "Content-Length": str(len(pdf_bytes)),
        },
    )


@router.get("/asset-reports/{run_id}/pdf")
async def get_asset_report_pdf(
    run_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    runs_repo = SettlementRunRepository(db, auth.organization_id)
    run = await runs_repo.get_by_id(run_id)
    if run is None or run.run_type != "VERMOEGENSBERICHT":
        raise HTTPException(status_code=404, detail="Vermögensbericht nicht gefunden.")
    if run.status != "finalized":
        raise HTTPException(status_code=409, detail="Das PDF ist erst nach dem Finalisieren verfügbar.")
    await FinancialScopeService(db, auth.organization_id, auth.user_id).require_export(run)
    lines_repo = SettlementLineRepository(db, auth.organization_id)
    lines = await lines_repo.list_for_run(run_id)

    # Anzeige-Namen: eingefroren aus dem Snapshot (finalisiert), sonst live.
    dn = await vermoegensbericht_render_names(db, auth.organization_id, run)

    pdf_bytes = render_vermoegensbericht_pdf(run, list(lines), dn)
    return StreamingResponse(
        iter([pdf_bytes]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="vermoegensbericht-{run_id}.pdf"',
            "Content-Length": str(len(pdf_bytes)),
        },
    )
