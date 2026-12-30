"""Payment service -- create draft / book (atomic) / reverse / Mietkonto views.

m6-zahlungen-mietkonto.md section 8.3; ADR-0009 (Storno statt Edit), ADR-0010.

Boundary discipline (SDD section 16): the service loads ORM rows, maps them to
the engine's frozen dataclasses (app.engine.mietkonto), calls the PURE engine,
and persists / returns. The engine never sees the DB; the service never
re-implements Soll/Ist/Saldo math.

Lifecycle (mirrors cost_entry_service):
  create_draft -> editable draft.
  update_draft -> only while draft.
  book         -> draft -> booked (atomic; sets booked_at/by, retention_until,
                  audit). Immutable from commit (ADR-0003 trigger, 0018).
  reverse_payment -> Storno: a NEW booked OUT/IN row with reverses_id -> original
                  + set the original's reversed_by_id (the SINGLE allowed mutation
                  of a booked row). Correction = Storno + a fresh Neubuchung.

Vermoegens-Kohaerenz (ADR-0010): property_id/management_mandate_id are MIRRORED
from the chosen bank_account (not client-chosen). The Composite-FK enforces it
DB-hard; the service sets the consistent values so a normal write succeeds.
"""

from __future__ import annotations

import uuid
from calendar import monthrange
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from functools import cache
from types import MappingProxyType
from typing import NamedTuple

from fastapi import HTTPException
from app.core.rbac import ScopeCapability
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.temporal import db_exclusive_to_engine_inclusive
from app.engine import payment_blocks
from app.engine.payment_blocks import BlockInputs, UnitOwnersUnknown, block_of_month, record_parts
from app.engine.payment_placement import BLOCKS_FROM, at_least
from app.engine.booking_day import booking_date
from app.engine.dunning import dunning_account, overlay_frozen_charges, select_dunning_period
from app.engine.types import OwnerPeriodInput
from app.engine.payment_transition import (
    HAUSGELD, RESERVE, net_received_in_period as transition_net_received, own_cash_credited,
)
from app.engine.reserve_ledger import hausgeld_paid_month
from app.engine.rounding import distribute_amount
from app.engine.unit_account import (
    HausgeldPlanAmbiguous, KIND_HAUSGELD, KIND_LEVY, OwnerPayment, OwnSoll, UnitAccount, UnitCredit, UnitCreditError, credit_input, credit_to_units,
    needs_allocation, settle_unit,
    unit_account as engine_unit_account, unit_expected_charges,
)
from app.engine.mietkonto import (
    AdvanceFilter,
    AdvanceCredit,
    advance_modes_for_period,
    ExpectedCharge,
    LeaseChargeInput,
    RentChangeInput,
    MietkontoResult,
    OwnerAdvanceChargeInput,
    PaymentInput,
    account_statement,
    derive_advance_total,
    derive_advance_credits_for_period,
    uncredited_advance_total,
    deposit_statement,
    owner_expected_charges,
    tenant_expected_charges,
    tenant_refund_buckets,
    tenant_reversal_buckets,
)
from app.models.audit_event import AuditEvent
from app.models.economic_plan import EconomicPlan
from app.models.lease_agreement import LeaseAgreement
from app.services.financial_scope_service import FinancialScopeService
from app.services.letter_service import german_decimal
from app.models.payment import Payment
from app.services.special_levy_service import SpecialLevyService
from app.repositories.cost_entry_repo import CostEntryRepository
from app.repositories.register_entry_repo import RegisterEntryRepository
from app.repositories.audit_repo import AuditRepository
from app.repositories.bank_account_repo import BankAccountRepository
from app.repositories.bank_transaction_repo import BankTransactionRepository
from app.repositories.economic_plan_repo import (
    EconomicPlanLineRepository,
    EconomicPlanRepository,
)
from app.repositories.lease_agreement_repo import LeaseAgreementRepository, tenant_name_order
from app.repositories.lease_rent_change_repo import LeaseRentChangeRepository
from app.repositories.payment_repo import PaymentRepository, SCOPE_REQUIRED_MESSAGE
from app.repositories.person_repo import PersonRepository, person_name
from app.repositories.property_repo import PropertyRepository
from app.repositories.weg_payment_year_repo import PreviousStatement, WegPaymentYearRepository
from app.repositories.tenant_profile_repo import TenantProfileRepository
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.repositories.settlement_repo import SettlementRunRepository
from app.repositories.ownership_history_repo import OwnershipHistoryRepository
from app.repositories.unit_repo import UnitRepository

# Tenant-bound vs owner-bound vocabulary (kept in sync with the DB CHECK in 0016
# and the engine vocabulary). The service uses it for the OUT-direction of a
# Storno and for input validation messages.
TENANT_TYPES = frozenset({"KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG", "KAUTION"})
OWNER_TYPES = frozenset({"HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG"})


class PaymentAccountWarning(StrEnum):
    DEPOSIT = "DEPOSIT_ACCOUNT_TYPE_MISMATCH"
    RESERVE = "RESERVE_ACCOUNT_TYPE_MISMATCH"


# ADR-0010 item 5: these pairings are advisory.
_PAYMENT_ACCOUNT_PAIRS = {
    "KAUTION": ("KAUTION", PaymentAccountWarning.DEPOSIT),
    "RUECKLAGENANTEIL": ("RUECKLAGE", PaymentAccountWarning.RESERVE),
    "RUECKLAGENENTNAHME": ("RUECKLAGE", PaymentAccountWarning.RESERVE),
}


def payment_account_type_warning(payment_type: str, account_type: str) -> PaymentAccountWarning | None:
    pairing = _PAYMENT_ACCOUNT_PAIRS.get(payment_type)
    if pairing is None:
        return None
    expected, warning = pairing
    return warning if account_type != expected else None


# What a Storno copies unchanged from its original (reverse_payment); direction is the
# opposite one, and booking, retention and note are the Storno's own. The organization
# import and the database (trg_payment_immutability) refuse a pair that differs in any of these.
REVERSAL_COPIED_COLUMNS = (
    "bank_account_id", "property_id", "management_mandate_id", "amount", "value_date", "payment_type",
    "tenant_profile_id", "owner_profile_id", "lease_agreement_id", "period_year", "period_month",
    "settlement_run_id", "reserve_cost_entry_id", "reserve_register_entry_id", "unit_id",
)


def payment_counterparty_error(payment_type: str, *, owner_given: bool) -> HTTPException:
    """The refusal names what is wrong: a missing tenant, or an owner where a tenant belongs."""
    if payment_type in TENANT_TYPES and owner_given:
        message = "Dieser Zahlungstyp gehört zu einem Mietverhältnis, nicht zu einem Eigentümer."
    elif payment_type in TENANT_TYPES:
        message = "Bitte wählen Sie einen Mieter. Dieser Zahlungstyp gehört zu einem Mietverhältnis."
    elif payment_type in OWNER_TYPES:
        message = "Dieser Zahlungstyp erfordert einen Eigentümer als Gegenpartei."
    else:
        message = "Bitte wählen Sie eine gültige Gegenpartei für diesen Zahlungstyp."
    return HTTPException(422, {"code": "PAYMENT_COUNTERPARTY_TYPE_MISMATCH", "message": message})


def validate_payment_counterparty(
    payment_type: str, tenant_profile_id: uuid.UUID | None, owner_profile_id: uuid.UUID | None,
) -> None:
    if (
        payment_type in TENANT_TYPES and (tenant_profile_id is None or owner_profile_id is not None)
        or payment_type in OWNER_TYPES and (owner_profile_id is None or tenant_profile_id is not None)
    ):
        raise payment_counterparty_error(payment_type, owner_given=owner_profile_id is not None)


def payment_unit_error(code: str, message: str) -> HTTPException:
    return HTTPException(422, {"code": code, "message": message})


class PaymentUnitRefusal(NamedTuple):
    code: str
    message: str


def payment_unit_refusal(
    *, payment_type: str, owner_profile_id: uuid.UUID | str | None, payment_property_id: uuid.UUID | str | None,
    unit_property_id: uuid.UUID | str | None, payer_held: bool,
) -> PaymentUnitRefusal | None:
    """The one rule for the unit an owner payment names (#1124, #1154); None when the unit fits the payment.

    The callers read the facts, this decides: `PaymentService.require_payment_unit` from the database when a payment is
    created, edited, assigned from a bank line and booked, the organization import from the archived rows before it
    inserts any. The payment must be an owner's (`OWNER_TYPES`, or a `NACHZAHLUNG` that has an owner), the unit must belong
    to the payment's property, and the payer must hold or have held it at any time (`payer_held`: an uncorrected ownership
    row), so no date decides. The first failing check answers, in that order.
    """
    if owner_profile_id is None or not (payment_type in OWNER_TYPES or payment_type == "NACHZAHLUNG"):
        return PaymentUnitRefusal("payment_unit_not_allowed", "Für diesen Zahlungstyp kann keine Einheit angegeben werden.")
    if unit_property_id != payment_property_id:
        return PaymentUnitRefusal("payment_unit_wrong_property", "Die Einheit gehört nicht zum Objekt dieser Zahlung.")
    if not payer_held:
        return PaymentUnitRefusal("payment_unit_not_owned", "Der Zahler war nie Eigentümer dieser Einheit.")
    return None


RETENTION_YEARS = 8
LAST_VALUE_DATE = date(date.max.year - RETENTION_YEARS, 12, 31)


def require_representable_value_date(value_date: date) -> None:
    """Refuse a value date whose retention anchor (value date + 8 years) would not be a date any more.

    The one place for single payments and the Hausgeld booking, which books its rows through them.
    """
    if value_date > LAST_VALUE_DATE:
        raise HTTPException(422, {
            "code": "PAYMENT_VALUE_DATE_OUT_OF_RANGE", "field": "value_date",
            "message": (f"Das Wertstellungsdatum {value_date.day:02d}.{value_date.month:02d}.{value_date.year} "
                        f"ist zu weit entfernt. Bitte wählen Sie ein Datum bis zum "
                        f"{LAST_VALUE_DATE.day:02d}.{LAST_VALUE_DATE.month:02d}.{LAST_VALUE_DATE.year}."),
        })


def _compute_retention_until(value_date: date) -> date:
    """Aufbewahrungs-Anker for a booking record (m6 section 5; ADR-0003 #3).

    PROVISIONALLY: end of the value_date's calendar year + 8 years (the same
    provisional rule as cost_entry_service / invoice_document, O-1). The correct
    legal start per record type is to be confirmed by tax advisor before M9.
    """
    require_representable_value_date(value_date)
    year_end = date(value_date.year, 12, 31)
    return year_end.replace(year=year_end.year + RETENTION_YEARS)


def to_payment_input(
    p: Payment, *, combined_advance: bool = False, unallocated_advance: bool = False,
) -> PaymentInput:
    """Map a Payment ORM row to the pure engine's frozen PaymentInput."""
    return PaymentInput(
        payment_id=p.id,
        payment_type=p.payment_type,
        direction=p.direction,
        amount=p.amount,
        period_year=p.period_year,
        period_month=p.period_month,
        lease_agreement_id=p.lease_agreement_id,
        tenant_profile_id=p.tenant_profile_id,
        owner_profile_id=p.owner_profile_id,
        is_booked=(p.status == "booked"),
        is_reversed=(p.reversed_by_id is not None),
        is_reversal=(p.reverses_id is not None),
        value_date=p.value_date,
        combined_advance=combined_advance,
        unallocated_advance=unallocated_advance,
    )


def dated_plan_soll(
    shares: dict[tuple[uuid.UUID, uuid.UUID], tuple[Decimal, Decimal]],
) -> dict[uuid.UUID, Decimal]:
    """Per-owner plan Soll: each unit's line amount divided by its dated charges.

    The owners' Soll of a unit always sums to the unit's OWNER_ADVANCE
    planned_amount to the cent (central largest-remainder, remainder exactly
    once); the dated charges decide only the division. Over the whole plan period
    they already sum to the planned amount, because the ledger charges one
    instalment per plan month (#602), so a continuing co-owner keeps the cents of
    the plan line. A unit whose dated
    charges are all zero keeps its plan-line amounts (#402). An owner whose
    dated Soll is 0.00 is without Soll — no entry — for the settlement, the
    1(b) reserve-coverage cap and the reserve ledger alike.
    """
    per_owner: dict[uuid.UUID, Decimal] = {}
    by_unit: dict[uuid.UUID, list[tuple[uuid.UUID, Decimal, Decimal]]] = {}
    for (unit_id, owner_id), (line_amount, dated) in shares.items():
        by_unit.setdefault(unit_id, []).append((owner_id, line_amount, dated))
    for rows in by_unit.values():
        rows = sorted(rows, key=lambda row: str(row[0]))
        planned = sum((line_amount for _, line_amount, _ in rows), Decimal('0.00'))
        if any(dated for _, _, dated in rows):
            for (owner_id, _, _), share in zip(rows, distribute_amount(
                    planned, [dated for _, _, dated in rows])):
                per_owner[owner_id] = per_owner.get(owner_id, Decimal('0.00')) + share
        else:
            for owner_id, line_amount, _ in rows:
                per_owner[owner_id] = per_owner.get(owner_id, Decimal('0.00')) + line_amount
    return {owner: amount for owner, amount in per_owner.items() if amount != Decimal('0.00')}


def planned_soll_per_unit(
    shares: dict[tuple[uuid.UUID, uuid.UUID], tuple[Decimal, Decimal]],
) -> dict[uuid.UUID, Decimal]:
    """Per-unit plan Soll: the unit's planned amount, whoever owed which installment (#899).

    The owners' dated Soll of a unit adds up to the unit's OWNER_ADVANCE planned amount to the cent
    (`dated_plan_soll`), so the unit's Soll is the sum of the frozen line amounts of its owners. A unit
    whose planned amount is 0.00 has no entry.
    """
    per_unit: dict[uuid.UUID, Decimal] = {}
    for (unit_id, _owner_id), (line_amount, _dated) in shares.items():
        per_unit[unit_id] = per_unit.get(unit_id, Decimal('0.00')) + line_amount
    return {unit: amount for unit, amount in per_unit.items() if amount != Decimal('0.00')}


class HausgeldDraft(NamedTuple):
    """A Hausgeld draft that stands for a month of a plan period (#566, #1126): `unit_id` is the unit it names (None: it names
    none), `payer` its owner, `year` and `month` the month it stands for (the month it names, else the month of its value
    date). With `without_month` set, booking may settle an earlier claim instead. A draft can only hold a month
    its payer owes on that unit (`HausgeldBookingService.offer`)."""

    unit_id: uuid.UUID | None
    payer: uuid.UUID
    year: int
    month: int
    without_month: bool


class PropertyCredits(NamedTuple):
    """What the unit accounts of one property read: its booked owner payments with their credits (`credit_to_units`),
    the ownership history, levy allocations and the claims walked per unit."""

    payments: dict[uuid.UUID, Payment]
    credits: dict[uuid.UUID, tuple[UnitCredit, ...]]
    history: list[OwnerPeriodInput]
    levies: list
    claims: Mapping[uuid.UUID, list[ExpectedCharge]] = MappingProxyType({})


def _ambiguous_plan_error() -> HTTPException:
    return HTTPException(409, {'code': 'hausgeld_plan_ambiguous',
        'message': 'Mehrere finalisierte Wirtschaftspläne gelten im selben Abrechnungsmonat. Bitte klären Sie den gültigen Plan über eine Korrektur.'})


class PaymentService:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._repo = PaymentRepository(session, org_id)
        self._accounts = BankAccountRepository(session, org_id)
        self._leases = LeaseAgreementRepository(session, org_id)
        self._plans = EconomicPlanRepository(session, org_id)
        self._plan_lines = EconomicPlanLineRepository(session, org_id)
        self._audit = AuditRepository(session, org_id)
        self._unit_numbers: dict[uuid.UUID, str] = {}  # filled by _owner_plan_inputs, read by its refusal
        self._record_inputs = {}
        self._record_totals = {}
        self._record_plans = None
        self._record_covering_plans = {}
        self._credit_cache: dict[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None], PropertyCredits] = {}
        self._shared_credit_cache: dict[tuple[uuid.UUID, uuid.UUID | None], PropertyCredits] = {}

    async def account_type_warning(self, payment: Payment) -> PaymentAccountWarning | None:
        if payment.payment_type not in _PAYMENT_ACCOUNT_PAIRS:
            return None
        account = await self._accounts.get_by_id(payment.bank_account_id)
        return payment_account_type_warning(payment.payment_type, account.account_type) if account else None

    async def require_payment_unit(
        self, *, payment_type: str, owner_profile_id: uuid.UUID | None, property_id: uuid.UUID, unit_id: uuid.UUID | None,
    ) -> None:
        """Refuse the unit an owner payment names (#1124) before anything is written; no unit is always accepted.

        The one place for creating, editing, assigning a payment from a bank line and booking a draft (#1154). A unit of
        another organization looks like one that does not exist (404); the rest is `payment_unit_refusal`.
        """
        if unit_id is None:
            return
        unit = await UnitRepository(self._session, self._org_id).get_by_id(unit_id)
        if unit is None:
            raise HTTPException(404, "Einheit nicht gefunden.")
        refusal = payment_unit_refusal(
            payment_type=payment_type, owner_profile_id=owner_profile_id, payment_property_id=property_id,
            unit_property_id=unit.property_id,
            payer_held=owner_profile_id is not None and await OwnershipHistoryRepository(
                self._session, self._org_id).ever_held(owner_profile_id, unit.id))
        if refusal is not None:
            raise payment_unit_error(*refusal)

    async def _require_deposit_sources(self, payment: Payment) -> None:
        """A deposit must be attributable to its visible contract, tenant and account."""
        if payment.payment_type == 'RUECKLAGENENTNAHME':
            from app.repositories.accounting_scope_repo import AccountingScopeRepository
            from app.repositories.property_repo import PropertyRepository
            account = await self._accounts.get_by_id(payment.bank_account_id)
            if account is None:
                raise HTTPException(404, {'code': 'RESERVE_FUNDING_SOURCE_NOT_FOUND', 'message': 'Bankkonto nicht gefunden.'})
            scope_id = await FinancialScopeService(self._session, self._org_id, self._user_id).enter(account)
            if scope_id:
                sphere = await AccountingScopeRepository(self._session, self._org_id).get_by_id(scope_id)
                if sphere is None or sphere.scope_type != 'WEG':
                    raise HTTPException(422, {'code': 'RESERVE_PAYOUT_WEG_REQUIRED', 'message': 'Rücklagenentnahmen benötigen einen WEG-Abrechnungskreis.'})
            else:
                prop = await PropertyRepository(self._session, self._org_id).get_by_id(account.property_id)
                if prop is None or prop.management_type not in ('WEG', 'MISCH'):
                    raise HTTPException(422, {'code': 'RESERVE_PAYOUT_WEG_REQUIRED', 'message': 'Rücklagenentnahmen benötigen ein WEG-Objekt.'})
        if payment.payment_type == 'RUECKLAGENENTNAHME' and (
                payment.direction != 'OUT' or payment.tenant_profile_id or payment.owner_profile_id or payment.lease_agreement_id):
            raise HTTPException(422, {'code': 'RESERVE_PAYOUT_DIRECTION_REQUIRED', 'message': 'Eine Rücklagenentnahme ist eine Auszahlung ohne Mieter- oder Eigentümerzuordnung.'})
        if payment.payment_type != "KAUTION":
            return
        if payment.lease_agreement_id is None:
            raise HTTPException(422, "Für eine Kautionszahlung ist ein Mietvertrag erforderlich. Bitte wählen Sie den Mietvertrag aus.")
        with self._session.no_autoflush:
            account = await self._accounts.get_by_id(payment.bank_account_id)
            if account is None:
                raise HTTPException(404, "Bankkonto nicht gefunden.")
            await FinancialScopeService(self._session, self._org_id, self._user_id).enter(
                account, capability=ScopeCapability.READ)
            lease = await self._leases.get_by_id(payment.lease_agreement_id)
            tenant = await TenantProfileRepository(self._session, self._org_id).get_by_id(payment.tenant_profile_id)
            if lease is None or tenant is None:
                raise HTTPException(404, "Mietvertrag, Mieter oder Einheit der Kaution nicht gefunden oder nicht zugänglich. Bitte prüfen Sie die Auswahl von Mietvertrag und Mieter.")
            unit = await UnitRepository(self._session, self._org_id).get_by_id(lease.unit_id)
            if unit is None:
                raise HTTPException(404, "Mietvertrag, Mieter oder Einheit der Kaution nicht gefunden oder nicht zugänglich. Bitte prüfen Sie die Auswahl von Mietvertrag und Mieter.")
            if unit.property_id != account.property_id or lease.tenant_profile_id != tenant.id:
                raise HTTPException(422, "Mietvertrag, Mieter und Bankkonto der Kaution passen nicht zusammen. Bitte wählen Sie den Mieter des Vertrags und ein Konto desselben Objekts.")

    async def _reserve_evidence(self, payment, *, complete):
        from app.services.reserve_ledger_service import ReserveLedgerService
        if payment.payment_type != 'RUECKLAGENENTNAHME':
            if payment.reserve_cost_entry_id or payment.reserve_register_entry_id:
                raise HTTPException(422, {'code': 'RESERVE_FUNDING_LINKS_INVALID', 'message': 'Diese Belege sind nur für eine Rücklagenentnahme zulässig.'})
            return
        await ReserveLedgerService(self._session, self._org_id, self._user_id).require_evidence(
            payment.property_id, payment.reserve_cost_entry_id, payment.reserve_register_entry_id,
            complete=complete, payment=payment if complete else None)

    # ------------------------------------------------------------------
    # create / update draft
    # ------------------------------------------------------------------
    async def _resolve_parents(self, links):
        parents = {}
        for field, repository, detail in (
            ("reserve_cost_entry_id", CostEntryRepository, {"code": "RESERVE_FUNDING_SOURCE_NOT_FOUND", "message": "Finanzierungsbeleg nicht gefunden."}),
            ("reserve_register_entry_id", RegisterEntryRepository, {"code": "RESERVE_FUNDING_SOURCE_NOT_FOUND", "message": "Finanzierungsbeleg nicht gefunden."}),
            ("bank_account_id", BankAccountRepository, "Bankkonto nicht gefunden."),
            ("tenant_profile_id", TenantProfileRepository, "Mieter nicht gefunden."),
            ("owner_profile_id", OwnerProfileRepository, "Eigentümer nicht gefunden."),
            ("lease_agreement_id", LeaseAgreementRepository, "Mietvertrag nicht gefunden."),
            ("settlement_run_id", SettlementRunRepository, "Abrechnung nicht gefunden."),
        ):
            if links.get(field) is not None:
                parent = await repository(self._session, self._org_id).get_by_id(links[field])
                if parent is None:
                    raise HTTPException(404, detail)
                parents[field] = parent
        return parents

    async def create_draft(
        self,
        *,
        bank_account_id: uuid.UUID,
        direction: str,
        amount: Decimal,
        value_date: date,
        payment_type: str,
        tenant_profile_id: uuid.UUID | None = None,
        owner_profile_id: uuid.UUID | None = None,
        lease_agreement_id: uuid.UUID | None = None,
        period_year: int | None = None,
        period_month: int | None = None,
        settlement_run_id: uuid.UUID | None = None,
        note: str | None = None,
        bank_transaction_id: uuid.UUID | None = None,
        reserve_cost_entry_id: uuid.UUID | None = None,
        reserve_register_entry_id: uuid.UUID | None = None,
        unit_id: uuid.UUID | None = None,
    ) -> Payment:
        """Create an editable draft payment (m6 section 5; ADR-0009 E6-3).

        property_id/management_mandate_id are MIRRORED from the bank_account
        (ADR-0010) -- never client-chosen. A draft is freely editable; the
        bewusste `book` step freezes it.
        """
        require_representable_value_date(value_date)
        context = FinancialScopeService(self._session, self._org_id, self._user_id)
        await context.lock_inputs()
        parents = await self._resolve_parents({
            "bank_account_id": bank_account_id, "tenant_profile_id": tenant_profile_id,
            "owner_profile_id": owner_profile_id, "lease_agreement_id": lease_agreement_id,
            "settlement_run_id": settlement_run_id, "reserve_cost_entry_id": reserve_cost_entry_id,
            "reserve_register_entry_id": reserve_register_entry_id,
        })
        account = parents["bank_account_id"]

        if not account.is_active:
            raise HTTPException(409, "Das Bankkonto ist inaktiv. Neue Zahlungen können nur mit einem aktiven Bankkonto erfasst werden.")

        payment = Payment(
            organization_id=self._org_id,
            bank_account_id=account.id,
            bank_transaction_id=bank_transaction_id,
            property_id=account.property_id,  # mirrored (ADR-0010)
            management_mandate_id=None,  # DB derives this from the canonical account scope when bound
            direction=direction,
            amount=amount,
            value_date=value_date,
            payment_type=payment_type,
            tenant_profile_id=tenant_profile_id,
            owner_profile_id=owner_profile_id,
            lease_agreement_id=lease_agreement_id,
            period_year=period_year,
            period_month=period_month,
            settlement_run_id=settlement_run_id,
            status="draft",
            note=note,
            reserve_cost_entry_id=reserve_cost_entry_id,
            reserve_register_entry_id=reserve_register_entry_id,
            unit_id=unit_id,
        )
        with self._session.no_autoflush:
            await self._require_deposit_sources(payment)
            await self._reserve_evidence(payment, complete=False)
        try:
            validate_payment_counterparty(payment_type, tenant_profile_id, owner_profile_id)
            with self._session.no_autoflush:
                await self.require_payment_unit(payment_type=payment_type, owner_profile_id=owner_profile_id,
                                                property_id=account.property_id, unit_id=unit_id)
        except HTTPException:
            # A scoped INSERT would check prepare access before the CHECK.
            # Preserve that precedence when reporting the error before the write.
            await context.enter(account, capability=ScopeCapability.PREPARE)
            raise
        payment = await self._repo.create(payment)
        await self._session.refresh(payment, ["management_mandate_id"])
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="payment",
                entity_id=payment.id,
                action="payment.created",
                payload_diff={
                    "payment_type": payment_type,
                    "direction": direction,
                    "amount": str(amount),
                    "bank_account_id": str(account.id),
                    "status": "draft",
                    **({"unit_id": str(unit_id)} if unit_id is not None else {}),
                },
            )
        )
        return payment

    async def update_draft(self, payment_id: uuid.UUID, updates: dict) -> Payment:
        """Update a draft payment. Booked payments cannot be edited (ADR-0009)."""
        if updates.get("value_date") is not None:
            require_representable_value_date(updates["value_date"])
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        payment = await self._repo.get_by_id(payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail="Zahlung nicht gefunden.")
        parents = await self._resolve_parents(updates)
        if payment.status == "booked" or payment.cancelled_at is not None:
            raise HTTPException(
                status_code=409,
                detail="Eine gebuchte oder verworfene Zahlung kann nicht geändert werden. Korrekturen gebuchter Zahlungen erfolgen durch Storno und Neubuchung.",
            )

        if payment.bank_transaction_id and any(
                field in updates and updates[field] != getattr(payment, field)
                for field in ('amount', 'direction', 'value_date', 'bank_account_id')):
            raise HTTPException(409, {'code': 'RESERVE_IMPORTED_DRAFT_BOUND',
                'message': 'Betrag, Richtung, Wertstellung und Konto folgen dem importierten Bankumsatz. Bitte ergänzen Sie die Belege im Entwurf.'})

        # The unit follows its owner, type and property (#1124): checked on the final state, before anything is changed.
        if any(field in updates for field in ("unit_id", "owner_profile_id", "payment_type", "bank_account_id")):
            account = parents.get("bank_account_id")
            final = {name: updates[name] if name in updates else getattr(payment, name)
                     for name in ("unit_id", "owner_profile_id", "payment_type")}
            try:
                with self._session.no_autoflush:
                    await self.require_payment_unit(
                        payment_type=final["payment_type"], owner_profile_id=final["owner_profile_id"],
                        property_id=account.property_id if account is not None else payment.property_id,
                        unit_id=final["unit_id"])
            except HTTPException:
                # A scoped write would check prepare access before the unit; keep that precedence.
                await FinancialScopeService(self._session, self._org_id, self._user_id).enter(
                    payment, capability=ScopeCapability.PREPARE)
                raise

        # If the bank account changes, re-mirror property_id (ADR-0010).
        if "bank_account_id" in updates and updates["bank_account_id"] is not None:
            if updates["bank_account_id"] != payment.bank_account_id and await self._repo.is_scope_bound(payment.id):
                raise HTTPException(409, "Das Konto dieses Entwurfs kann nicht geändert werden. Bitte verwerfen Sie den Entwurf und legen Sie einen neuen an.")
            account = parents["bank_account_id"]
            if account.id != payment.bank_account_id and not account.is_active:
                raise HTTPException(409, "Das Bankkonto ist inaktiv. Bitte wählen Sie ein aktives Bankkonto.")
            payment.bank_account_id = account.id
            payment.property_id = account.property_id

        changed: dict = {}
        for field_name, value in updates.items():
            if field_name in ("bank_account_id", "property_id"):
                continue  # handled above / not directly settable
            if hasattr(payment, field_name):
                old_val = getattr(payment, field_name)
                setattr(payment, field_name, value)
                changed[field_name] = {"old": str(old_val), "new": str(value)}

        with self._session.no_autoflush:
            await self._require_deposit_sources(payment)
            await self._reserve_evidence(payment, complete=False)
        payment = await self._repo.update(payment)
        if changed:
            await self._audit.create(
                AuditEvent(
                    actor_user_id=self._user_id,
                    entity_type="payment",
                    entity_id=payment.id,
                    action="payment.updated",
                    payload_diff=changed,
                )
            )
        return payment

    async def delete_draft(self, payment_id: uuid.UUID) -> None:
        """Discard a scope-bound draft; preserve its canonical evidence. Legacy drafts may be deleted."""
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        payment = await self._repo.get_by_id(payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail="Zahlung nicht gefunden.")
        if payment.bank_transaction_id:
            if (payment.payment_type != 'RUECKLAGENENTNAHME' or payment.status != 'draft'
                    or payment.cancelled_at is not None or payment.booked_at is not None or payment.booked_by is not None
                    or (payment.reserve_cost_entry_id and payment.reserve_register_entry_id)
                    or await self._repo.has_reserve_entry(payment.id)
                    or await self._repo.has_other_bank_payments(payment)):
                raise HTTPException(409, {'code': 'RESERVE_IMPORTED_DRAFT_BOUND',
                    'message': 'Diese Zuordnung bleibt wegen Buchung, vollständiger Belege oder weiterer verknüpfter Einträge gebunden.'})
            transactions = BankTransactionRepository(self._session, self._org_id)
            transaction = await transactions.get_by_id_for_update(payment.bank_transaction_id)
            if transaction is None:
                raise HTTPException(404, 'Bankumsatz nicht gefunden.')
            previous_status = transaction.status
            transaction.status = 'NEU'
            await transactions.update(transaction)
            await self._audit.create(AuditEvent(actor_user_id=self._user_id,
                entity_type='bank_transaction', entity_id=transaction.id,
                action='bank_transaction.released', payload_diff={
                    'payment_id': str(payment.id), 'previous_status': previous_status}))
        if payment.status == "booked":
            raise HTTPException(
                status_code=409,
                detail="Eine gebuchte Zahlung kann nicht gelöscht werden (GoBD). Korrekturen erfolgen durch Storno und Neubuchung.",
            )
        if payment.cancelled_at is not None:
            return
        bound = await self._repo.is_scope_bound(payment.id)
        if bound:
            payment.cancelled_at = datetime.now(timezone.utc)
            await self._repo.update(payment)
        else:
            await self._repo.delete(payment)
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="payment",
                entity_id=payment_id,
                action="payment.discarded" if bound else "payment.deleted",
                payload_diff={"status": "cancelled" if bound else "draft"},
            )
        )

    # ------------------------------------------------------------------
    # book (atomic, freeze)
    # ------------------------------------------------------------------
    async def book(self, payment_id: uuid.UUID) -> Payment:
        """Book a draft payment -- atomic freeze (ADR-0009 / section 5).

        Sets status='booked', booked_at/by, retention_until + audit, all in the
        active transaction. The ADR-0003 trigger (0018) freezes it from commit.
        """
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        payment = await self._repo.get_by_id(payment_id)
        if payment is None:
            raise HTTPException(status_code=404, detail="Zahlung nicht gefunden.")
        if payment.status != "draft" or payment.cancelled_at is not None:
            raise HTTPException(
                status_code=409,
                detail="Diese Zahlung kann in ihrem aktuellen Status nicht gebucht werden. Bitte laden Sie die Seite neu.",
            )

        if payment.unit_id is not None:
            # The draft may have been stored around the rule of create and update (#1154); the booked row is frozen.
            try:
                await self.require_payment_unit(payment_type=payment.payment_type, owner_profile_id=payment.owner_profile_id,
                                                property_id=payment.property_id, unit_id=payment.unit_id)
            except HTTPException:
                # A scoped booking would check confirm access before the unit; keep that precedence.
                await FinancialScopeService(self._session, self._org_id, self._user_id).enter(
                    payment, capability=ScopeCapability.CONFIRM)
                raise

        assigned_modes = None
        if (payment.payment_type in {"NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG"}
                and payment.lease_agreement_id is not None and payment.period_year is not None):
            if not 1 <= payment.period_year <= 9999:
                raise HTTPException(422, "Das Zuordnungsjahr muss zwischen 1 und 9999 liegen.")
            lease = await self._leases.get_by_id(payment.lease_agreement_id)
            if lease is None:
                raise HTTPException(404, "Mietvertrag nicht gefunden.")
            history = await LeaseRentChangeRepository(self._session, self._org_id).list_for_lease(lease.id)
            modes = self._assigned_advance_modes(lease, history, payment)
            if payment.payment_type == "HK_VORAUSZAHLUNG" and modes == {"COMBINED"}:
                raise HTTPException(422, "Für diesen Zeitraum enthält die Betriebskosten-Vorauszahlung bereits die Heizkosten.")
            if payment.payment_type == "NK_VORAUSZAHLUNG":
                assigned_modes = sorted(mode or "LEGACY" for mode in modes)

        await self._require_deposit_sources(payment)
        await self._reserve_evidence(payment, complete=True)
        reserve_plan_unresolved = False
        if payment.payment_type == 'HAUSGELD_VORSCHUSS':
            from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
            await FinancialScopeService(self._session, self._org_id, self._user_id).enter(payment)
            reserves = ReserveLedgerRepository(self._session, self._org_id)
            reserve_plan_unresolved = True
            for plan in (await reserves.payment_plans(payment))[:1]:
                # Historical plans without allocation inputs cannot establish a
                # reserve ratio. Booking still succeeds with an unresolved audit.
                if not plan.snapshot_payload or not {'inputs', 'result'} <= plan.snapshot_payload.keys():
                    continue
                units = (await reserves.owner_units([payment])).get(payment.id, set())
                reserve_plan_unresolved = await reserves.hausgeld_share(payment.amount, units, plan) is None

        now = datetime.now(timezone.utc)
        payment.status = "booked"
        payment.booked_at = now
        payment.booked_by = self._user_id
        payment.retention_until = _compute_retention_until(payment.value_date)
        with self._session.no_autoflush:
            await self._require_deposit_sources(payment)
            await self._reserve_evidence(payment, complete=False)
        payment = await self._repo.update(payment)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="payment",
                entity_id=payment.id,
                action="payment.booked",
                payload_diff={
                    "booked_by": str(self._user_id),
                    "amount": str(payment.amount),
                    "payment_type": payment.payment_type,
                    "retention_until": str(payment.retention_until),
                    **({"assigned_advance_modes": assigned_modes} if assigned_modes is not None else {}),
                    **({'reserve_plan_unresolved': True} if reserve_plan_unresolved else {}),
                },
            )
        )
        return payment

    # ------------------------------------------------------------------
    # reverse (Storno + Neubuchung is two steps; this is the Storno)
    # ------------------------------------------------------------------
    async def reverse_payment(self, payment_id: uuid.UUID, note: str | None = None) -> Payment:
        """Storno a booked payment (m6 section 5; ADR-0009).

        Creates a NEW booked row with the OPPOSITE direction, reverses_id ->
        original, and sets the original's reversed_by_id (the SINGLE allowed
        mutation of a booked row, analogous to create_correction_run). The
        corrected Neubuchung, if any, is a separate create_draft + book.
        """
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        original = await self._repo.get_by_id(payment_id)
        if original is None:
            raise HTTPException(status_code=404, detail="Zahlung nicht gefunden.")
        if original.status != "booked":
            raise HTTPException(
                status_code=409,
                detail="Nur gebuchte Zahlungen können storniert werden.",
            )
        if original.reversed_by_id is not None:
            raise HTTPException(status_code=409, detail="Diese Zahlung wurde bereits storniert. Bitte laden Sie die Seite neu.")
        if original.reverses_id is not None:
            raise HTTPException(
                status_code=409, detail="Eine Stornobuchung kann nicht selbst storniert werden. Bitte erfassen Sie bei Bedarf eine neue Zahlung."
            )

        if original.payment_type == 'RUECKLAGENENTNAHME':
            from app.services.reserve_ledger_service import ReserveLedgerService
            await ReserveLedgerService(self._session, self._org_id, self._user_id).require_payout_reversal(original)

        now = datetime.now(timezone.utc)
        opposite = "OUT" if original.direction == "IN" else "IN"
        storno = Payment(
            organization_id=self._org_id,
            **{column: getattr(original, column) for column in REVERSAL_COPIED_COLUMNS},
            direction=opposite,
            status="booked",
            booked_at=now,
            booked_by=self._user_id,
            # A Storno is a new record booked now: its retention counts from its own booking
            # date (the day of booked_at in Europe/Berlin, #749), never from the older value date
            # it copies; a future value date keeps the anchor no earlier than the original's.
            retention_until=_compute_retention_until(max(original.value_date, booking_date(now))),
            reverses_id=original.id,
            note=note or f"Storno zur Zahlung vom {original.value_date:%d.%m.%Y} über {german_decimal(original.amount)} €",
        )
        storno = await self._repo.create(storno)
        await self._session.refresh(storno, ["management_mandate_id"])

        # The single allowed mutation on the booked original.
        original.reversed_by_id = storno.id
        await self._repo.update(original)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="payment",
                entity_id=original.id,
                action="payment.reversed",
                payload_diff={"reversed_by_id": str(storno.id)},
            )
        )
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="payment",
                entity_id=storno.id,
                action="payment.created",
                payload_diff={
                    "reverses_id": str(original.id),
                    "direction": opposite,
                    "amount": str(original.amount),
                    "status": "booked",
                },
            )
        )
        return storno

    # ------------------------------------------------------------------
    # Mietkonto views (read-only, pure-engine-backed)
    # ------------------------------------------------------------------
    async def deposits(self, accounting_scope_id: uuid.UUID | None = None) -> list[dict]:
        """Complete deposit view in one rental source context, without date/account filters."""
        sphere = await FinancialScopeService(self._session, self._org_id, self._user_id).select_read_scope(accounting_scope_id)
        if sphere is not None and sphere.scope_type != "MIET":
            raise HTTPException(422, "Die Art des gewählten Abrechnungskreises passt nicht zu dieser Auswertung.")
        leases = await self._leases.list_all(tenant_name_order(), LeaseAgreement.valid_from)
        lease_ids = {lease.id for lease in leases}
        deposit_rows = await self._repo.list_by_filters(payment_type="KAUTION", status="booked")
        if any(p.reversed_by_id is None and p.reverses_id is None
               and p.lease_agreement_id not in lease_ids for p in deposit_rows):
            raise HTTPException(409, "Die Kautionsübersicht kann nicht erstellt werden, weil eine Kautionszahlung keinem sichtbaren Mietvertrag zugeordnet ist oder nicht zu dessen Objekt oder Mieter passt. Bitte prüfen Sie die Zuordnung der Kautionszahlungen.")
        rows = []
        for lease in leases:
            payments = await self._repo.list_for_lease(lease.id)
            result = deposit_statement(lease.deposit or Decimal("0.00"),
                                       [to_payment_input(p) for p in payments])
            if result.expected_amount == 0 and result.paid_amount == 0 and result.refunded_amount == 0:
                continue
            unit = await UnitRepository(self._session, self._org_id).get_by_id(lease.unit_id)
            profile = await TenantProfileRepository(self._session, self._org_id).get_by_id(lease.tenant_profile_id)
            if unit is None or profile is None:
                raise HTTPException(404, "Sie haben keinen Zugriff auf alle Einheiten, Objekte und Personen dieser Kautionsübersicht.")
            if any(p.payment_type == "KAUTION" and p.status == "booked"
                   and p.reversed_by_id is None and p.reverses_id is None
                   and (p.property_id != unit.property_id or p.tenant_profile_id != lease.tenant_profile_id)
                   for p in payments):
                raise HTTPException(409, "Die Kautionsübersicht kann nicht erstellt werden, weil eine Kautionszahlung keinem sichtbaren Mietvertrag zugeordnet ist oder nicht zu dessen Objekt oder Mieter passt. Bitte prüfen Sie die Zuordnung der Kautionszahlungen.")
            prop = await PropertyRepository(self._session, self._org_id).get_by_id(unit.property_id)
            person = await PersonRepository(self._session, self._org_id).get_by_id(profile.person_id)
            if prop is None or person is None:
                raise HTTPException(404, "Sie haben keinen Zugriff auf alle Einheiten, Objekte und Personen dieser Kautionsübersicht.")
            rows.append({
                "lease_agreement_id": str(lease.id),
                "tenant_profile_id": str(lease.tenant_profile_id),
                "unit_id": str(unit.id), "property_id": str(prop.id),
                "tenant_name": person_name(person).label,
                "unit_label": unit.number, "property_name": prop.name,
                "expected_amount": result.expected_amount, "paid_amount": result.paid_amount,
                "refunded_amount": result.refunded_amount, "held_amount": result.held_amount,
            })
        return rows

    async def account_statement_for_lease(
        self, lease_agreement_id: uuid.UUID, period_start: date, period_end: date,
        accounting_scope_id: uuid.UUID | None = None,
        *, as_of: date | None = None, include_payment_dates: bool = False, for_dunning: bool = False,
    ) -> MietkontoResult:
        """Soll/Ist/Saldo + offene Posten of one lease over a period (§3.1)."""
        await FinancialScopeService(self._session, self._org_id, self._user_id).select_report_scope(
            accounting_scope_id, scope_type='MIET', period_start=period_start, period_end=period_end,
            lease_id=lease_agreement_id)
        lease = await self._leases.get_by_id(lease_agreement_id)
        if lease is None:
            raise HTTPException(status_code=404, detail="Mietvertrag nicht gefunden.")

        return await self.tenant_statement_in_current_scope(
            lease, period_start, period_end, as_of=as_of, include_payment_dates=include_payment_dates, for_dunning=for_dunning)

    async def tenant_statement_in_current_scope(
        self, lease, period_start: date, period_end: date,
        *, as_of: date | None = None, include_payment_dates: bool = False, for_dunning: bool = False,
    ) -> MietkontoResult:
        """Compute a visible lease in the caller's already admitted reporting scope."""
        rent_changes = await LeaseRentChangeRepository(self._session, self._org_id).list_for_lease(lease.id)
        lc = LeaseChargeInput(
            lease_agreement_id=lease.id,
            valid_from=lease.valid_from,
            valid_to=db_exclusive_to_engine_inclusive(lease.valid_to),
            base_rent=lease.base_rent,
            advance_payment=lease.advance_payment, heating_advance_payment=lease.heating_advance_payment,
            advance_mode=lease.advance_mode, rent_changes=tuple(RentChangeInput(
                valid_from=row.valid_from, base_rent=row.base_rent, advance_payment=row.advance_payment, heating_advance_payment=row.heating_advance_payment,
                advance_mode=row.advance_mode,
            ) for row in rent_changes),
        )
        unit = await UnitRepository(self._session, self._org_id).get_by_id(lease.unit_id)
        prop = await PropertyRepository(self._session, self._org_id).get_by_id(unit.property_id) if unit else None
        if prop is None:
            raise HTTPException(404, "Objekt nicht gefunden.")
        # A surplus is set off within its calendar year (#806), so the statement reads the complete years the period
        # touches, whatever part of them the period names: the positions of the lease as it defines them (a lease
        # that begins or ends inside a month shortens it, the edge of the period does not) and the payments of
        # those years. The period only selects the positions listed, with the Soll it always showed for the period.
        # A period that ends before it starts has none.
        years = ((period_start.replace(month=1, day=1), period_end.replace(month=12, day=31))
                 if period_start <= period_end else (period_start, period_end))
        as_of = as_of or booking_date(datetime.now(timezone.utc))
        # The debt of a lease counts every booked payment of it, whichever accounting scope's account received it
        # (#803): the selected scope decides what the caller may open, not what the lease owes. The payments it
        # cannot read come as amounts only and are shown as one summed amount.
        payments = await self._repo.list_for_lease(lease.id)
        elsewhere = await self._repo.list_outside_scope_for_lease(lease.id, [p.id for p in payments])
        if for_dunning:
            # Read the lease through the reference date independently of the notice period. Use full
            # months (and the lease's own day-accurate edges) for the annual set-off, and all booked keys.
            years = (lease.valid_from.replace(month=1, day=1), as_of.replace(month=12, day=31))
        charges = tenant_expected_charges(lc, *years, federal_state=prop.federal_state)

        def counted(rows):
            selected = rows if for_dunning else self._scope_payments_to_period(rows, *years)
            return [p for p in selected if p.payment_type != "KAUTION"]

        inputs = await self._tenant_payment_inputs(lease, rent_changes, counted(payments))
        inputs += [replace(row, other_scope=True) for row in await self._tenant_payment_inputs(lease, rent_changes, counted(elsewhere))]
        if for_dunning:
            allocated = dunning_account(charges, inputs, as_of=as_of, set_off_surplus=True,
                                        include_payment_dates=include_payment_dates)
            return select_dunning_period(allocated, (period_start, period_end))
        period_charges = tenant_expected_charges(lc, period_start, period_end, federal_state=prop.federal_state)
        return account_statement(charges, inputs, as_of=as_of, include_payment_dates=include_payment_dates,
                                 set_off_surplus=True, period=(period_start, period_end), period_charges=period_charges)

    async def _owner_plan_inputs(self, plan: EconomicPlan):
        """Frozen owner advances, dated ownership and the property of a plan's Hausgeld Soll."""
        if self._record_plans is not None and plan.id in self._record_plans:
            return self._record_plans[plan.id]
        lines = await self._plan_lines.list_for_plan(plan.id)
        advance_lines = [
            OwnerAdvanceChargeInput(
                owner_profile_id=ln.owner_profile_id, unit_id=ln.unit_id,
                annual_amount=ln.planned_amount,
            )
            for ln in lines
            if ln.line_type == "OWNER_ADVANCE"
            and ln.owner_profile_id is not None
        ]
        runs = SettlementRunRepository(self._session, self._org_id)
        history = [OwnerPeriodInput(o.unit_id, o.owner_profile_id, o.valid_from,
            db_exclusive_to_engine_inclusive(o.valid_to), o.mea_share)
            for o in await runs.ownership_for_property(plan.property_id)]
        self._unit_numbers = {u.id: u.number for u in await runs.units_for_property(plan.property_id)}
        prop = await PropertyRepository(self._session, self._org_id).get_by_id(plan.property_id)
        if prop is None:
            raise HTTPException(404, 'Objekt nicht gefunden.')
        if self._record_plans is not None:
            self._record_plans[plan.id] = advance_lines, history, prop
        return advance_lines, history, prop

    def _owner_charges(self, plan, prop, advance_lines, history, owner_profile_id, period_start, period_end):
        def charges_of(lines):
            return owner_expected_charges(lines, owner_profile_id, period_start, period_end,
                owner_periods=history, plan_start=plan.period_start, plan_end=plan.period_end,
                monthly_due_day=plan.monthly_due_day, federal_state=prop.federal_state)
        try:
            return charges_of(advance_lines)
        except ValueError as exc:
            raise HTTPException(422, self._ownership_refusal(plan, advance_lines, charges_of)) from exc

    def _ownership_refusal(self, plan, advance_lines, charges_of) -> dict:
        """The 422 of an ownership history the plan's frozen lines cannot follow (#668).

        The units are independent in the engine, so the first unit whose own lines are refused is
        the one to name. A history corrected after the plan was finalized is followed again once
        the plan is corrected and finalized anew, which the message names as the way out.
        """
        unit_id = None
        for candidate in sorted({ln.unit_id for ln in advance_lines if ln.unit_id is not None},
                                key=lambda unit: (self._unit_numbers.get(unit, ''), str(unit))):
            try:
                charges_of([ln for ln in advance_lines if ln.unit_id == candidate])
            except ValueError:
                unit_id = candidate
                break
        number = self._unit_numbers.get(unit_id)
        return {
            'code': 'hausgeld_ownership_invalid', 'unit_id': str(unit_id) if unit_id else None, 'unit_number': number,
            'message': (
                f'Die Eigentumszeiträume oder Miteigentumsanteile von {"Einheit " + number if number else "einer Einheit"} '
                f'passen nicht zum finalisierten Wirtschaftsplan {plan.plan_year}: Ein Eigentümerwechsel muss einen '
                f'bisherigen Eigentümer ablösen, und der Plan muss die Eigentümer zu seinem Beginn enthalten. '
                f'Bitte prüfen Sie die Eigentümer-Historie der Einheit. Wurde sie nach der Finalisierung des Plans '
                f'korrigiert, öffnen Sie den Wirtschaftsplan {plan.plan_year} unter „Wirtschaftspläne“, erstellen Sie '
                f'mit „Korrektur erstellen“ einen Korrektur-Wirtschaftsplan und finalisieren Sie ihn.'),
        }

    async def unit_plan_charges(
        self, plan: EconomicPlan, unit_id: uuid.UUID, period_start: date, period_end: date,
    ) -> list[ExpectedCharge]:
        """The Hausgeld Soll of one unit from an authorized finalized plan over the period, shared with dunning (#1127)."""
        advance_lines, _history, prop = await self._owner_plan_inputs(plan)
        return self._unit_charges_of(plan, advance_lines, prop, unit_id, period_start, period_end)

    @staticmethod
    def _unit_charges_of(plan: EconomicPlan, advance_lines, prop, unit_id: uuid.UUID, period_start: date, period_end: date):
        """The Soll of one unit from the frozen lines of a plan that `_owner_plan_inputs` read (the one rule of both readers)."""
        return unit_expected_charges(
            advance_lines, unit_id, max(period_start, plan.period_start), min(period_end, plan.period_end),
            plan_start=plan.period_start, plan_end=plan.period_end, monthly_due_day=plan.monthly_due_day,
            federal_state=prop.federal_state)

    async def owner_plan_charge_totals(
        self, plan: EconomicPlan, period_start: date, period_end: date,
    ) -> dict[tuple[uuid.UUID, uuid.UUID], tuple[Decimal, Decimal]]:
        """Frozen line amount and dated charge per (unit, owner) over the clamped period.

        One load of plan lines, ownership history and property for the whole
        run (#402); the engine walks each unit's own lines, so units stay
        independent. The settlement divides each unit's line amount by these
        dated charges, so a short plan's Soll is not truncated to the charged
        instalments. A history the ledger refuses raises its 422 here exactly
        as in the owner account.
        """
        key = (plan.id, period_start, period_end) if self._record_plans is not None else None
        if key in self._record_totals:
            return self._record_totals[key]
        advance_lines, history, prop = await self._owner_plan_inputs(plan)
        start, end = max(period_start, plan.period_start), min(period_end, plan.period_end)
        totals: dict[tuple[uuid.UUID, uuid.UUID], tuple[Decimal, Decimal]] = {}
        for unit_id in sorted({ln.unit_id for ln in advance_lines}, key=str):
            lines = [ln for ln in advance_lines if ln.unit_id == unit_id]
            owners = {ln.owner_profile_id for ln in lines}
            owners |= {p.owner_profile_id for p in history
                       if p.unit_id == unit_id and p.valid_from <= end
                       and (p.valid_to is None or p.valid_to >= start)}
            for owner_id in sorted(owners, key=str):
                charges = self._owner_charges(plan, prop, lines, history, owner_id, start, end)
                line_amount = sum((ln.annual_amount for ln in lines
                                   if ln.owner_profile_id == owner_id), Decimal('0.00'))
                totals[(unit_id, owner_id)] = (line_amount,
                    sum((c.amount for c in charges), Decimal('0.00')))
        if key is not None:
            self._record_totals[key] = totals
        return totals

    async def hausgeld_drafts(self, plan: EconomicPlan) -> list[HausgeldDraft]:
        """The Hausgeld drafts that stand for a month of the plan period, with the unit they name and their payer.

        A Hausgeld payment received (IN) that is still a draft and was not discarded (`cancelled_at` empty) counts for no
        Ist, but booking its month a second time would book it twice once the draft is booked. The payments are those of
        the plan's property, kept by `_scope_payments_to_period` over the plan period. A refund (OUT), another payment type,
        a booked or reversed payment and a discarded draft hold nothing. The month a draft stands for is this action's own
        rule: the month it names; one without year and month, or without one of them, stands for the month of its value
        date (`hausgeld_paid_month`, issue #566). Which of the months a draft holds is not decided here but where the debtors
        of a month are known: only a month its payer owes is held (`HausgeldBookingService.offer`), a conservative guard
        against booking twice even when an older claim will take the receipt first.
        """
        rows = [p for p in await self._repo.list_owner_payments_for_property(plan.property_id)
                if p.payment_type == "HAUSGELD_VORSCHUSS" and p.direction == "IN" and p.status == "draft"
                and p.cancelled_at is None]
        return [HausgeldDraft(p.unit_id, p.owner_profile_id, *hausgeld_paid_month(p.period_year, p.period_month, p.value_date),
                              p.period_year is None or p.period_month is None)
                for p in self._scope_payments_to_period(rows, plan.period_start, plan.period_end)]

    async def plan_unit_ids(self, plan: EconomicPlan) -> list[uuid.UUID]:
        """The units that carry a Hausgeld Soll in the plan: the units of its frozen OWNER_ADVANCE lines, by id."""
        lines = await self._plan_lines.list_for_plan(plan.id)
        return sorted({ln.unit_id for ln in lines if ln.line_type == 'OWNER_ADVANCE' and ln.owner_profile_id is not None
                       and ln.unit_id is not None and ln.planned_amount != 0})

    async def unit_account(
        self,
        unit_id: uuid.UUID,
        economic_plan_id: uuid.UUID | None,
        period_start: date,
        period_end: date,
        accounting_scope_id: uuid.UUID | None = None,
        *, as_of: date | None = None, include_payment_dates: bool = False,
        frozen_charges: list[ExpectedCharge] | None = None, for_dunning: bool = False,
    ) -> UnitAccount:
        """The Hausgeld account of one unit over a period (#1125; owner decision of 2026-12-01 on #1051).

        One claim and one account per unit: the Soll is the installments of the frozen plan lines of the unit, summed per due
        date, whoever owes them ([F6-5]: only from a FINALIZED plan; frozen special levies add their one-off SONDERZAHLUNG
        claims independently of a plan). The payments are the booked owner payments of the unit's property with the credits
        `credit_to_units` gives the unit; the claims are grouped by their debtors (`unit_account` of the engine). Nothing is
        written. A unit of another organization, or one outside the selected accounting scope, is not found (404).

        `frozen_charges` replace the matching Hausgeld Soll positions of the plan: the re-read of a dunning draft at issue keeps
        their frozen amounts and due dates (#1065, #1127). Other months of the finalized plan stored with the draft keep their live Soll to determine
        which assigned payments supply refund surplus (#1439). Payments, levies and owners are read again.
        """
        unit = await UnitRepository(self._session, self._org_id).get_by_id(unit_id)
        if unit is None:
            raise HTTPException(404, 'Einheit nicht gefunden.')
        context = FinancialScopeService(self._session, self._org_id, self._user_id)
        if economic_plan_id is not None and accounting_scope_id is None:
            inherited_plan = await self._plans.get_by_id(economic_plan_id)
            if inherited_plan is None:
                raise HTTPException(404, 'Wirtschaftsplan nicht gefunden.')
            await context.enter(inherited_plan, computation=True)
        sphere = await self._unit_report_scope(context, accounting_scope_id, unit, period_start, period_end)
        plan = None
        charges: list[ExpectedCharge] = []
        if economic_plan_id is not None:
            # Read after the scope is selected: a plan of another scope is hidden from it and not found.
            plan = await self._plans.get_by_id(economic_plan_id)
            if plan is None:
                raise HTTPException(status_code=404, detail="Wirtschaftsplan nicht gefunden.")
            if plan.property_id != unit.property_id:
                raise HTTPException(422, 'Der Wirtschaftsplan gehört nicht zum Objekt der Einheit. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört.')
            await context.enter(plan, computation=True)
            sphere = await self._unit_report_scope(context, accounting_scope_id, unit, period_start, period_end)
            if sphere is not None and (period_start < plan.period_start or period_end > plan.period_end):
                raise HTTPException(422, 'Der Zeitraum liegt nicht vollständig im Zeitraum des Wirtschaftsplans.')
            if plan.status == "finalized":
                charges = await self.unit_plan_charges(plan, unit.id, plan.period_start if for_dunning else period_start,
                                                       plan.period_end if for_dunning else period_end)
        if frozen_charges is not None:
            charges = overlay_frozen_charges(charges, frozen_charges)

        basis = await self._property_credits(unit.property_id, sphere, plan)
        account, credits = self._unit_account_of(
            unit, basis, charges, period_start, period_end, as_of or booking_date(datetime.now(timezone.utc)),
            include_payment_dates, for_dunning=for_dunning)
        # Period selection can hide a payer's credit after the account has counted it.
        owners = {h.owner_profile_id for h in account.owners} | {c.owner_profile_id for c in credits}
        if for_dunning:
            owners.update(owner for entry in account.items for owner in entry.debtors or ())
        await self._require_owner_profiles_readable(owners)
        return account

    async def unit_accounts(
        self,
        unit_ids: list[uuid.UUID],
        economic_plan_id: uuid.UUID,
        period_start: date,
        period_end: date,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> dict[uuid.UUID, UnitAccount]:
        """The accounts of several units of one plan, each as `unit_account` gives it alone, read in one batch (#1236).

        What the units of a plan share is read once, not once per unit: the units, the plan and the selected accounting scope
        with its source checks, the frozen lines with the ownership history and the property, the credits of the property's
        booked payments and the readability of the owners that the accounts show. Only the pure account of each unit is
        computed per unit, so the number of statements does not grow with the units. The refusals are those of `unit_account`:
        a unit of another organization (or one that the selected scope does not hold) is not found (404), a unit of another
        property than the plan's is refused (422), and no unit is read at all for an empty list.
        """
        wanted = list(dict.fromkeys(unit_ids))
        if not wanted:
            return {}
        units = {unit.id: unit for unit in await UnitRepository(self._session, self._org_id).list_by_ids(wanted)}
        if len(units) != len(wanted):
            raise HTTPException(404, 'Einheit nicht gefunden.')
        first = units[wanted[0]]
        context = FinancialScopeService(self._session, self._org_id, self._user_id)
        if accounting_scope_id is None:
            inherited_plan = await self._plans.get_by_id(economic_plan_id)
            if inherited_plan is None:
                raise HTTPException(404, 'Wirtschaftsplan nicht gefunden.')
            await context.enter(inherited_plan, computation=True)
        sphere = await self._unit_report_scope(context, accounting_scope_id, first, period_start, period_end)
        plan = await self._plans.get_by_id(economic_plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Wirtschaftsplan nicht gefunden.")
        if any(unit.property_id != plan.property_id for unit in units.values()):
            raise HTTPException(422, 'Der Wirtschaftsplan gehört nicht zum Objekt der Einheit. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört.')
        await context.enter(plan, computation=True)
        sphere = await self._unit_report_scope(context, accounting_scope_id, first, period_start, period_end)
        if sphere is not None:
            await self._require_units_in_scope(wanted[1:])
            if period_start < plan.period_start or period_end > plan.period_end:
                raise HTTPException(422, 'Der Zeitraum liegt nicht vollständig im Zeitraum des Wirtschaftsplans.')
        charges: dict[uuid.UUID, list[ExpectedCharge]] = {unit_id: [] for unit_id in wanted}
        if plan.status == "finalized":
            advance_lines, _history, prop = await self._owner_plan_inputs(plan)
            charges = {unit_id: self._unit_charges_of(plan, advance_lines, prop, unit_id, period_start, period_end) for unit_id in wanted}
        basis = await self._property_credits(plan.property_id, sphere, plan)
        as_of = booking_date(datetime.now(timezone.utc))
        accounts, owners = {}, set()
        for unit_id in wanted:
            accounts[unit_id], credits = self._unit_account_of(units[unit_id], basis, charges[unit_id], period_start, period_end, as_of, False)
            owners |= {h.owner_profile_id for h in accounts[unit_id].owners} | {c.owner_profile_id for c in credits}
        await self._require_owner_profiles_readable(owners)
        return accounts

    def _unit_account_of(self, unit, basis: PropertyCredits, charges, period_start: date, period_end: date, as_of: date,
                         include_payment_dates: bool, *, for_dunning: bool = False):
        """The account of one unit from the credits its property's accounts share, and the credits it counts (#1125)."""
        charges = [*charges, *(charge for charge in self._unit_levies(basis.levies, for_dunning=for_dunning).get(unit.id, ())
                               if for_dunning or period_start <= charge.due_date <= period_end)]
        credits = []
        for payment_id, shares in basis.credits.items():
            p = basis.payments[payment_id]
            if p.reversed_by_id is not None or p.reverses_id is not None:
                continue
            for share in shares:
                if share.unit_id != unit.id:
                    continue
                credits.append(credit_input(share, p.id, p.payment_type, p.period_year, p.period_month,
                                            p.owner_profile_id, p.value_date))
        holdings = [h for h in basis.history if h.unit_id == unit.id]
        credits = settle_unit(credits, basis.claims.get(unit.id, ()), holdings, as_of=as_of)
        # One payment can count in several report periods, including a surplus dated by value date.
        if not for_dunning:
            credits = [c for c in credits if c.payment_type != 'SONDERZAHLUNG' or c.claim_due_date is None
                       or period_start <= c.claim_due_date <= period_end]
            credits = self._scope_payments_to_period(credits, period_start, period_end)
        account = engine_unit_account(
            charges, credits, holdings, as_of=as_of,
            period=(period_start, period_end), include_payment_dates=include_payment_dates, for_dunning=for_dunning)
        return account, credits

    async def _require_units_in_scope(self, unit_ids: list[uuid.UUID]) -> None:
        """404 unless the selected accounting scope holds every one of the units, asked in one read (`_unit_report_scope`)."""
        if unit_ids and await self._session.scalar(text(
                'SELECT EXISTS(SELECT 1 FROM unnest(CAST(:units AS uuid[])) AS u(id) '
                'WHERE unit_in_financial_context(:org, u.id) IS NOT TRUE)'), {'org': self._org_id, 'units': unit_ids}):
            raise HTTPException(404, 'Einheit nicht gefunden.')

    async def _unit_report_scope(self, context, scope_id, unit, period_start: date, period_end: date):
        """The read context of a unit account; a unit that the selected accounting scope does not hold is not found."""
        sphere = await context.select_report_scope(scope_id, scope_type='WEG', period_start=period_start,
            period_end=period_end, property_id=unit.property_id)
        if sphere is not None and (sphere.property_id != unit.property_id or not await self._session.scalar(
                text('SELECT unit_in_financial_context(:org,:unit)'), {'org': self._org_id, 'unit': unit.id})):
            raise HTTPException(404, 'Einheit nicht gefunden.')
        # Without a scope only a property whose finance is not classified into scopes can be read: otherwise the payments and
        # levies of its sibling scopes would be added up, and only an accounting scope says which are the unit's.
        if sphere is None and await self._session.scalar(
                text('SELECT property_has_classified_finance(:org,:property)'), {'org': self._org_id, 'property': unit.property_id}):
            raise HTTPException(409, SCOPE_REQUIRED_MESSAGE)
        return sphere

    async def _require_owner_profiles_readable(self, owner_ids) -> None:
        """The profiles whose payments or ownership an account shows must be readable (source access, #33), asked in one read."""
        if owner_ids and not await self._session.scalar(text(
                "SELECT property_source_security_mode(:org)='PREPARATION' OR NOT EXISTS (SELECT 1 FROM unnest(CAST(:profiles AS uuid[])) AS p(id) "
                "WHERE profile_source_access(:org,'owner_profile',p.id,'read') IS NOT TRUE)"),
                {'org': self._org_id, 'profiles': sorted(owner_ids, key=str)}):
            raise HTTPException(404, 'Sie haben keinen Zugriff auf alle Eigentümer, deren Hausgeld oder Zahlungen dafür benötigt werden.')

    @staticmethod
    def _unit_levies(allocations, *, for_dunning: bool = False) -> dict[uuid.UUID, list[ExpectedCharge]]:
        """Build each levy once across all co-owners, for both allocation and reporting."""
        totals = {}
        for allocation, due in allocations:
            key = (allocation.unit_id, due, allocation.special_levy_id)
            totals[key] = totals.get(key, Decimal('0.00')) + allocation.amount
        claims: dict[uuid.UUID, list[ExpectedCharge]] = {}
        # Only dunning keeps the recording order from property_allocations and the levy identity.
        for (unit, due, levy_id), amount in (totals.items() if for_dunning else sorted(totals.items())):
            claims.setdefault(unit, []).append(ExpectedCharge(
                due.year, due.month, 'SONDERZAHLUNG', amount, due_date=due,
                special_levy_id=levy_id if for_dunning else None))
        return claims

    async def record_blocks(self, property_id, sphere, plan, start, end) -> BlockInputs | None:
        """Read the unit accounts at the statement cutoff, sharing each plan with the owner totals."""
        from app.services.weg_settlement_service import ENGINE_VERSION

        if not at_least(ENGINE_VERSION, BLOCKS_FROM):
            return None
        key = (property_id, sphere.id if sphere else None, plan.id if plan else None, start, end)
        if key in self._record_inputs:
            return self._record_inputs[key]
        if self._record_plans is None:
            self._record_plans = {}
        units = frozenset((await self._session.scalars(text(
            'SELECT id FROM unit WHERE organization_id=:org AND property_id=:property '
            'AND unit_in_financial_context(:org,id)'), {'org': self._org_id, 'property': property_id})).all())
        soll = {}
        if plan is not None:
            lines, history, prop = await self._owner_plan_inputs(plan)
            # The owner walk for an unnamed receipt would otherwise mask the missing due-day owner.
            for unit in sorted(units, key=str):
                soll[unit] = self._unit_charges_of(plan, lines, prop, unit, start, end)
                holdings = [h for h in history if h.unit_id == unit]
                try:
                    for charge in soll[unit]:
                        block_of_month(holdings, unit, charge)
                except UnitOwnersUnknown as error:
                    raise HTTPException(422, {'code': 'weg_unit_owners_unknown', 'message':
                        f'Für Einheit {self._unit_numbers[unit]} sind die Eigentümer am {error.day:%d.%m.%Y} nicht bekannt.'}) from None
        try:
            basis = await self._property_credits(property_id, sphere, plan)
        except HTTPException as error:
            if error.status_code == 409 and isinstance(error.detail, dict) and error.detail.get('code') == 'hausgeld_plan_ambiguous':
                raise HTTPException(422, error.detail) from error
            raise
        if len(basis.credits) > payment_blocks.MAX_RECORD_PAYMENTS:
            raise HTTPException(422, {
                'code': 'weg_payment_record_too_large',
                'message': f'Für diese Liegenschaft sind {len(basis.credits):,} Eigentümerzahlungen gebucht. '.replace(',', '.')
                           + f'Die Zahlungsübersicht der Abrechnung wird für höchstens {payment_blocks.MAX_RECORD_PAYMENTS:,} '.replace(',', '.')
                           + 'Zahlungen berechnet. '
                           'Bitte wenden Sie sich an den Betreiber dieser Verwalino-Installation.',
            })
        claims = {unit: list(rows) for unit, rows in basis.claims.items()}
        missing = set()
        for pid, shares in basis.credits.items():
            payment = basis.payments[pid]
            if payment.payment_type == HAUSGELD and payment.period_year and payment.period_month:
                missing.update((share.unit_id, payment.period_year, payment.period_month)
                               for share in shares if share.unit_id in units)
        missing.difference_update((u, c.period_year, c.period_month) for u, rows in claims.items()
                                  for c in rows if c.payment_type == HAUSGELD)
        if missing:
            plans = await self._current_plans(property_id)
            needed = {}
            for unit, year, month in sorted(missing):
                covering, _ = self._covering(plans, (year, month), plan)
                # A competing claim already reached by the allocation would
                # have refused in _property_credits; a named booked month can
                # still stay with its payer when neither plan is preferred.
                if len(covering) == 1:
                    source = covering[0]
                    needed.setdefault((source.id, unit), (source, set()))[1].add((year, month))
            for (_, unit), (source, months) in needed.items():
                lines, _, prop = await self._owner_plan_inputs(source)
                charges = self._unit_charges_of(source, lines, prop, unit, source.period_start, source.period_end)
                claims.setdefault(unit, []).extend(c for c in charges if (c.period_year, c.period_month) in months)
        parts = record_parts(basis.payments, basis.credits, claims, basis.history, end=end)
        result = BlockInputs(basis.history, parts, claims, soll, (), {}, units, start, end)
        self._record_inputs[key] = result
        return result

    async def _current_plans(self, property_id):
        if property_id in self._record_covering_plans:
            return self._record_covering_plans[property_id]
        plans = [plan for plan in await self._plans.list_by_property(property_id)
                 if plan.status == 'finalized' and plan.superseded_by_id is None]
        if self._record_plans is not None:
            self._record_covering_plans[property_id] = plans
        return plans

    @staticmethod
    def _covering(plans, month, preferred):
        covering = [plan for plan in plans if (plan.period_start.year, plan.period_start.month) <= month
                    <= (plan.period_end.year, plan.period_end.month)]
        competing = len(covering) > 1
        if competing and preferred is not None and preferred.id in {plan.id for plan in covering}:
            return [preferred], True
        return covering, competing

    async def _property_credits(self, property_id: uuid.UUID, sphere, plan=None) -> PropertyCredits:
        """The credits of every booked owner payment of the property, read once per property, accounting scope and plan (#1125).

        Read within one request: accounts of the same property and scope reuse one allocation unless the
        selected plan can resolve competing finalized plans covering the same month.
        """
        key = (property_id, sphere.id if sphere is not None else None, plan.id if plan is not None else None)
        if key[:2] in self._shared_credit_cache:
            return self._shared_credit_cache[key[:2]]
        if key in self._credit_cache:
            return self._credit_cache[key]
        rows = [p for p in await self._repo.list_owner_payments_for_property(property_id)
                if p.status == 'booked' and (p.payment_type in OWNER_TYPES or p.payment_type == 'NACHZAHLUNG')]
        runs = SettlementRunRepository(self._session, self._org_id)
        history = [OwnerPeriodInput(o.unit_id, o.owner_profile_id, o.valid_from, db_exclusive_to_engine_inclusive(o.valid_to),
                                    o.mea_share) for o in await runs.ownership_for_property(property_id)]
        units = await runs.units_for_property(property_id)
        levies = await SpecialLevyService(self._session, self._org_id, self._user_id).property_allocations(
            property_id, date(1900, 1, 1), date(9999, 12, 31), sphere.id if sphere is not None else None)
        own_soll = [OwnSoll(allocation.owner_profile_id, allocation.unit_id, KIND_LEVY, due.year, due.month, due, allocation.amount)
                    for allocation, due in levies]
        payments = [OwnerPayment(
            payment_id=p.id, payer=p.owner_profile_id, payment_type=p.payment_type, direction=p.direction,
            amount=p.amount, value_date=p.value_date, booked_at=p.booked_at or p.created_at,
            period_year=p.period_year, period_month=p.period_month, unit_id=p.unit_id, reverses_id=p.reverses_id)
            for p in rows]
        allocate = any(needs_allocation(p) and row.reversed_by_id is None for p, row in zip(payments, rows))
        weights, claims, alternatives, competing = await self._hausgeld_basis(property_id, rows, plan, allocate=allocate)
        own_soll += weights
        # Pinned levy payments also need whole claims for the open-levy fallback weight.
        unit_levies = self._unit_levies(levies)
        for unit_id, charges in unit_levies.items():
            claims.setdefault(unit_id, []).extend(charges)
        try:
            credits = credit_to_units(payments, own_soll, history, {u.id: u.mea for u in units}, claims,
                                      ambiguous_claims=alternatives)
        except HausgeldPlanAmbiguous as error:
            raise _ambiguous_plan_error() from error
        except UnitCreditError as error:
            raise HTTPException(422, {
                'code': 'unit_mea_missing',
                'message': 'Ein Eigentümer hält mehrere Einheiten, von denen eine keinen Miteigentumsanteil (MEA) hat. '
                           'Bitte tragen Sie die MEA der Einheiten ein, damit seine Zahlungen ohne Einheit zugeordnet werden können.'}) from error
        result = PropertyCredits({p.id: p for p in rows}, credits, history, levies, claims)
        self._credit_cache[key] = result
        if not competing:
            self._shared_credit_cache[key[:2]] = result
        return result

    async def _hausgeld_basis(
        self, property_id: uuid.UUID, rows, preferred, *, allocate: bool,
    ) -> tuple[list[OwnSoll], dict[uuid.UUID, list[ExpectedCharge]], dict[uuid.UUID, list[list[ExpectedCharge]]], bool]:
        """Read each needed plan once for both own weights and whole-unit allocation.

        Only the weight of an unnamed payment needs the owner walk and can
        refuse a history the frozen lines cannot follow.
        """
        claims: dict[uuid.UUID, list[ExpectedCharge]] = {}
        alternatives: dict[uuid.UUID, list[list[ExpectedCharge]]] = {}
        competing = False
        weighted = [p for p in rows if p.unit_id is None and p.reverses_id is None and p.payment_type != 'SONDERZAHLUNG']
        if not weighted and not allocate:
            return [], claims, alternatives, competing
        plans = await self._current_plans(property_id)

        @cache
        def plans_of(month):
            nonlocal competing
            covering, multiple = self._covering(plans, month, preferred)
            competing |= multiple
            return covering

        wanted: dict[uuid.UUID, set[uuid.UUID]] = {}
        for p in weighted:
            month = ((p.period_year, p.period_month) if p.period_year is not None and p.period_month is not None
                     else (p.value_date.year, p.value_date.month))
            covering = plans_of(month)
            if len(covering) > 1:
                raise _ambiguous_plan_error()
            if covering:
                wanted.setdefault(covering[0].id, set()).add(p.owner_profile_id)
        soll: list[OwnSoll] = []
        for plan in plans:
            if not allocate and plan.id not in wanted:
                continue
            advance_lines, history, prop = await self._owner_plan_inputs(plan)
            lines_of: dict[uuid.UUID, list[OwnerAdvanceChargeInput]] = {}
            for ln in advance_lines:
                if ln.unit_id is not None:
                    lines_of.setdefault(ln.unit_id, []).append(ln)
            if allocate:
                # The walk sees whole plans across year boundaries. Frozen unit amounts need no owner walk.
                for unit, lines in lines_of.items():
                    charges = self._unit_charges_of(plan, lines, prop, unit, plan.period_start, plan.period_end)
                    ambiguous = []
                    for charge in charges:
                        covering = plans_of((charge.period_year, charge.period_month))
                        if len(covering) > 1:
                            ambiguous.append(charge)
                        elif covering and covering[0].id == plan.id:
                            claims.setdefault(unit, []).append(charge)
                    if ambiguous:
                        # Each alternative is matched against pinned payments separately. The
                        # walk only refuses when one of the resulting open claims is reached.
                        alternatives.setdefault(unit, []).append(ambiguous)
            for payer in sorted(wanted.get(plan.id, ()), key=str):
                for unit, lines in sorted(lines_of.items(), key=lambda pair: str(pair[0])):
                    if not any(ln.owner_profile_id == payer for ln in lines) and not any(
                            h.unit_id == unit and h.owner_profile_id == payer and h.valid_from <= plan.period_end
                            and (h.valid_to is None or h.valid_to >= plan.period_start) for h in history):
                        continue
                    soll += [OwnSoll(payer, unit, KIND_HAUSGELD, charge.period_year, charge.period_month, charge.due_date, charge.amount)
                             for charge in self._owner_charges(plan, prop, lines, history, payer, plan.period_start, plan.period_end)]
        return soll, claims, alternatives, competing

    @staticmethod
    def owner_payments_property(sphere, plan, property_id=None):
        """The property whose payments an owner statement and an owner dunning notice read (#675).

        The property asked for, otherwise the one of the selected accounting scope, otherwise the one
        of the economic plan: a payment booked for another WEG never reduces what one WEG shows as
        open. Without any of them the account is the owner's over every property. A property asked
        for that differs from the scope's or the plan's is refused (422), never read over them (#753).
        """
        if property_id is not None:
            if sphere is not None and sphere.property_id != property_id:
                raise HTTPException(422, 'Das Objekt passt nicht zum gewählten Abrechnungskreis.')
            if plan is not None and plan.property_id != property_id:
                raise HTTPException(422, 'Der Wirtschaftsplan gehört nicht zum gewählten Objekt. Bitte wählen Sie einen Wirtschaftsplan, der zu diesem Objekt gehört.')
            return property_id
        if sphere is not None:
            return sphere.property_id
        return plan.property_id if plan is not None else None

    @staticmethod
    def _scope_payments_to_period(payments, period_start: date, period_end: date):
        """Keep payments belonging to the statement period (m6 §3.1, "Zeitraum").

        A statement over a period must align Ist to that period (the Soll already
        is). A payment belongs to the period if its erfasster period_year falls in
        [period_start.year, period_end.year]. If period_month is present, match
        the exact year/month range (Zuordnung, M6-A8), not the value date.
        Payments WITHOUT a period_year fall back to value_date
        within [period_start, period_end]. Payments tagged to other years are
        excluded so the Saldo is not polluted by a different period's Ist.
        """
        y_lo, y_hi = period_start.year, period_end.year
        scoped = []
        for p in payments:
            if p.period_year is not None:
                if p.period_month is not None:
                    if (period_start.year, period_start.month) <= (p.period_year, p.period_month) <= (period_end.year, period_end.month):
                        scoped.append(p)
                elif y_lo <= p.period_year <= y_hi:
                    scoped.append(p)
            elif period_start <= p.value_date <= period_end:
                scoped.append(p)
        return scoped

    # ------------------------------------------------------------------
    # DERIVED advance totals (the abrechnungs-anbindung, section 6) -- used by
    # the M3/M4 services. Loads the right rows via the repo, sums via the pure
    # engine, so the value is bit-identical to the MANUAL path (I6-E).
    # ------------------------------------------------------------------
    @staticmethod
    def _nk_credit_buckets_change(lease, inputs, start, end, old_end, new_end, payment_type="NK_VORAUSZAHLUNG"):
        def buckets(lease_end):
            return tuple(credit
                for year in range(start.year, end.year + 1)
                for credit in derive_advance_credits_for_period(inputs, AdvanceFilter(
                    frozenset({payment_type}), year, lease.id), start, end,
                    lease_start=lease.valid_from, lease_end=lease_end))

        return buckets(old_end) != buckets(new_end)

    async def lease_end_conflict_period(self, lease: LeaseAgreement, last_day: date) -> tuple[date, date, bool] | None:
        """Return the first affected period and whether its booking evidence is incomplete."""
        windows = {}
        for row in await self._leases.end_credit_inputs(lease.id, last_day):
            windows.setdefault(row.window_number, []).append(row)
        for number in sorted(windows):
            rows = windows[number]
            window = rows[0]
            minor = window.engine_minor
            if minor is None:
                return window.window_start, window.window_end, True
            if minor < 5:
                bases = ((True, 'gross'),)
            elif minor == 5:
                bases = ((False, 'attributed'), (True, 'attributed'))
                # Both signing standalone refunds and separating component attributions first shipped as m3.5.0.
                if not window.attribution_recorded:
                    bases += ((True, 'gross'), (True, 'signed'))
            else:
                bases = ((False, 'attributed'),)
            viable = {}
            for scoped, credit_format in bases:
                outcome = self._lease_end_basis([row for row in rows if row.scoped_basis == scoped], last_day, credit_format)
                if outcome != 'contradicted':
                    viable[scoped, credit_format] = outcome
            outcomes = set(viable.values())
            if minor == 5 and 'unchanged' in outcomes and len(outcomes) > 1:
                # Check further evidence only when it can establish that the edit is safe.
                incompatible = await self._leases.incompatible_end_credit_bases(lease.id, last_day, number, viable)
                for basis in incompatible:
                    del viable[basis]
                outcomes = set(viable.values())
            if outcomes != {'unchanged'}:
                return window.window_start, window.window_end, outcomes != {'changed'}
        return None

    @classmethod
    def _lease_end_basis(cls, rows, last_day, credit_format):
        # Both advance components used the same reader. Either can contradict a basis for the entire statement.
        components = {}
        for row in rows:
            components.setdefault(row.payment_type, []).append(row)
        results = set()
        for component in components.values():
            if component[0].credit is None:
                results.add(cls._legacy_lease_end_credit(component, last_day, credit_format))
            else:
                results.update(cls._frozen_lease_end_credit(row, last_day, credit_format) for row in component)
        for outcome in ('contradicted', 'changed', 'incomplete'):
            if outcome in results:
                return outcome
        return 'unchanged'

    @classmethod
    def _legacy_lease_end_credit(cls, rows, last_day, credit_format):
        # Legacy statements only recorded the net total. Retained bookings can disprove a whole basis, but
        # comparing the edited buckets also requires the original lease span and complete booking evidence.
        window = rows[0]
        if window.span_incomplete or any(cls._lease_end_evidence_incomplete(row, credit_format) for row in rows):
            return 'incomplete'
        pairs = []
        for row in rows:
            if row.period_year is not None:
                replay = cls._lease_end_replay(row, credit_format)
                pairs.append((replay(row.lease_end), replay(last_day)))
        if sum((old[0] for old, _ in pairs), Decimal('0.00')) != window.legacy_total:
            return 'contradicted'
        return 'changed' if any(old != new for old, new in pairs) else 'unchanged'

    @staticmethod
    def _lease_end_evidence_incomplete(row, credit_format):
        return row.incomplete or row.prior_incomplete or (credit_format == 'attributed' and row.mode_incomplete)

    @staticmethod
    def _lease_end_replay(row, credit_format):
        """Apply the existing cent allocation to the retained bookings and earlier frozen contributions."""
        start, end = row.window_start, row.window_end
        year, month = row.period_year, row.period_month
        attributed = credit_format == 'attributed'
        payments = [PaymentInput(None, row.payment_type, 'IN' if credit_format == 'gross' else direction,
                        Decimal(amount), year, month, combined_advance=attributed and mode == 'combined',
                        unallocated_advance=attributed and mode == 'unallocated')
                    for direction, mode, amount in row.bookings]
        prior = tuple(AdvanceCredit(year, month, date.fromisoformat(left), date.fromisoformat(right),
                      Decimal(amount), Decimal(combined), Decimal(unallocated))
                      for left, right, amount, combined, unallocated, recorded in row.prior_credits if recorded)
        # m3.5 and m3.6 reconciled omitted buckets only for signed credits. m3.7 made a recorded window's
        # zero persistent for later bookings too. m3.6 began taking reversed credits back from later runs.
        windows = tuple({(date.fromisoformat(left), date.fromisoformat(right))
                        for left, right, *_ in row.prior_credits}) if (
            row.engine_minor >= 7 or (year, month) in tenant_refund_buckets(payments, list(prior))) else ()
        filt = AdvanceFilter(frozenset({row.payment_type}), year)

        def replay(lease_end):
            result = derive_advance_credits_for_period(payments, filt, start, end, lease_start=row.lease_start,
                lease_end=lease_end, finalized_credits=prior, finalized_windows=windows,
                reconcile_reversals=row.engine_minor >= 6)
            bucket = next((credit for credit in result if credit.month == month), None)
            if bucket is None:
                return (Decimal('0.00'),) * 3
            return bucket.amount, bucket.combined_amount, bucket.unallocated_amount

        return replay

    @classmethod
    def _frozen_lease_end_credit(cls, row, last_day, credit_format):
        frozen = tuple(Decimal(amount) for amount in row.credit)
        if row.withdrawn:
            return 'changed' if any(frozen) else 'unchanged'
        if cls._lease_end_evidence_incomplete(row, credit_format):
            return 'incomplete'
        replay = cls._lease_end_replay(row, credit_format)
        proposed = replay(last_day)
        if row.span_incomplete:
            if proposed == frozen:
                return 'unchanged'
            # Only ends in the assigned month or year can produce distinct shares. The day before it represents
            # no overlap and its last day also represents an open end. Require a match to the frozen result.
            year, month = row.period_year, row.period_month
            first = date(year, month or 1, 1)
            last = date(year, month, monthrange(year, month)[1]) if month else date(year, 12, 31)
            earliest = max(row.lease_start.toordinal(), first.toordinal() - 1)
            if any(replay(date.fromordinal(day)) == frozen for day in range(earliest, last.toordinal() + 1)):
                return 'changed'
            return 'contradicted'
        if replay(row.lease_end) != frozen:
            return 'contradicted'
        return 'changed' if proposed != frozen else 'unchanged'

    async def derive_nk_advance_total_for_period(
        self, lease_agreement_id: uuid.UUID, period_start: date, period_end: date,
        *, payment_type: str = "NK_VORAUSZAHLUNG",
    ) -> Decimal:
        """Derive one component total, retaining earlier frozen credits after edits."""
        credits, _excluded = await self.nk_advance_credits_for_period(lease_agreement_id, period_start, period_end, payment_type=payment_type)
        return sum((credit.amount for credit in credits), Decimal("0.00"))

    async def nk_advance_credits_for_period(
        self, lease_agreement_id: uuid.UUID, period_start: date, period_end: date,
        *, payment_type: str = "NK_VORAUSZAHLUNG",
    ) -> tuple[tuple[AdvanceCredit, ...], Decimal]:
        """Return auditable year/month buckets plus wholly outside-lease bookings."""
        from app.repositories.settlement_repo import SettlementRunRepository

        lease, inputs = await self._nk_advance_inputs(
            lease_agreement_id, payment_type=payment_type, classify=True)
        lease_end = db_exclusive_to_engine_inclusive(lease.valid_to)
        # What every finalized statement of the lease credited, whichever accounting scope it belongs to (#805): the
        # advances of a lease are shared by the statements of all its scopes, so the credit of this one is right
        # only against what those froze. One reader for the runs the scope shows and the ones it does not.
        windows = await SettlementRunRepository(self._session, self._org_id).frozen_advance_windows(
            lease_agreement_id, payment_type, period_start, period_end)
        frozen, known_windows, legacy_windows = [], [], []
        for window in windows:
            if window.credits is None:
                legacy_windows.append((window.start, window.end, window.lease_end, window.total))
                continue
            known_windows.append((window.start, window.end))
            frozen.extend(AdvanceCredit(row.year, row.month, window.start, window.end, row.amount,
                row.combined_amount, row.unallocated_amount) for row in window.credits)

        # A reversed advance and its Storno leave the booked advances, so a statement without a breakdown cannot be
        # told from the books that its month was credited: a reversed bucket counts like a refunded one.
        signed_buckets = {(year, month) for year, month in
                          tenant_refund_buckets(inputs, frozen) | tenant_reversal_buckets(inputs)
                          if period_start.year <= year <= period_end.year}
        for start, end, old_end, old_total in legacy_windows:
            affected_by_refund = any(
                (start.year, start.month) <= (year, month or 12)
                and (year, month or 1) <= (end.year, end.month)
                for year, month in signed_buckets
            )
            # A statement of these very days that froze no breakdown credited them in a way this one cannot be
            # reconciled with.
            if affected_by_refund or (old_total and (start, end) == (period_start, period_end)) or (
                old_end != lease_end and old_total
                and self._nk_credit_buckets_change(lease, inputs, start, end, old_end, lease_end, payment_type)
            ):
                raise HTTPException(409, {"code": "advance_credit_history_missing",
                    "message": f"Für die Abrechnung vom {start:%d.%m.%Y} bis {end:%d.%m.%Y} fehlt der eingefrorene "
                               "Vorauszahlungsnachweis, daher lassen sich die Vorauszahlungen nicht mit ihr abgleichen. "
                               "Bitte erstellen Sie für diese Abrechnung eine Korrekturabrechnung und leiten Sie die "
                               "Vorauszahlungen danach erneut ab."})

        # A recorded breakdown lists the buckets that held an advance at finalization; the others credited zero, and
        # the engine counts them so (a refund, a reversal or a payment booked after the statement froze its month).
        credits = tuple(credit
            for year in range(period_start.year, period_end.year + 1)
            for credit in derive_advance_credits_for_period(inputs, AdvanceFilter(
                types=frozenset({payment_type}),
                year=year,
                lease_agreement_id=lease_agreement_id,
            ), period_start, period_end, lease_start=lease.valid_from,
                lease_end=lease_end, finalized_credits=tuple(frozen), finalized_windows=tuple(known_windows)))
        return credits, self._uncredited_nk_total(lease, inputs, period_start, period_end, payment_type)

    async def _nk_advance_inputs(self, lease_agreement_id, *, payment_type="NK_VORAUSZAHLUNG", classify=False):
        lease = await self._leases.get_by_id(lease_agreement_id)
        if lease is None:
            raise HTTPException(404, "Mietvertrag nicht gefunden.")
        rows = await self._repo.derived_for_nk_for_lease(lease_agreement_id, payment_type=payment_type)
        # The advances of a lease credit its statement whichever accounting scope's account received them (#805, as
        # the debt of #803): the ones the selected scope cannot read come as amounts only, selected like the ones it
        # reads (the type and an assigned year), and are credited by the month they are assigned to.
        elsewhere = await self._repo.list_outside_scope_for_lease(lease.id, [p.id for p in rows])
        rows = [*rows, *(p for p in elsewhere if p.payment_type == payment_type and p.period_year is not None)]
        if not classify or not rows or payment_type != "NK_VORAUSZAHLUNG":
            return lease, [to_payment_input(p) for p in rows]
        history = await LeaseRentChangeRepository(self._session, self._org_id).list_for_lease(lease.id)
        return lease, await self._tenant_payment_inputs(lease, history, rows)

    async def _tenant_payment_inputs(self, lease, history, rows):
        def assigned(p):
            return (p.payment_type == "NK_VORAUSZAHLUNG"
                    and p.period_year is not None and 1 <= p.period_year <= 9999 and p.booked_at is not None)
        # A payment of another accounting scope has no id here and its audit rows are as hidden as it is: its
        # advance assignment is read from the lease history as of its booking, like a legacy payment's.
        candidates = [p.id for p in rows if assigned(p) and p.id is not None]
        frozen = await self._audit.booked_advance_modes(candidates) if candidates else {}
        inputs = []
        for payment in rows:
            modes = ()
            if assigned(payment):
                modes = (frozen[payment.id] if payment.id in frozen
                         else self._assigned_advance_modes(lease, history, payment))
            includes_combined = "COMBINED" in modes
            inputs.append(to_payment_input(payment,
                combined_advance=includes_combined and len(modes) == 1,
                unallocated_advance=includes_combined and len(modes) > 1))
        return inputs

    @staticmethod
    def _assigned_advance_modes(lease, history, payment):
        # A backdated rate inserted after booking cannot change its meaning.
        if payment.booked_at is not None:
            history = [row for row in history if row.created_at <= payment.booked_at]
        if payment.period_month is None:
            start, end = date(payment.period_year, 1, 1), date(payment.period_year, 12, 31)
        else:
            year, month = payment.period_year, payment.period_month
            start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
        start = max(start, lease.valid_from)
        end = min(end, db_exclusive_to_engine_inclusive(lease.valid_to) or end)
        return advance_modes_for_period(lease, history, start, end) if start <= end else frozenset()

    @staticmethod
    def _uncredited_nk_total(lease, inputs, period_start, period_end, payment_type="NK_VORAUSZAHLUNG"):
        return sum((uncredited_advance_total(inputs, AdvanceFilter(
            frozenset({payment_type}), year, lease.id), lease.valid_from,
            db_exclusive_to_engine_inclusive(lease.valid_to), period_start=period_start, period_end=period_end)
            for year in sorted({p.period_year for p in inputs if p.period_year is not None})), Decimal("0.00"))

    async def uncredited_nk_advance_total(
        self, lease_agreement_id: uuid.UUID, period_start: date, period_end: date,
        *, payment_type: str = "NK_VORAUSZAHLUNG",
    ) -> Decimal:
        """Notice-only derivation; manual statement totals need no frozen history."""
        lease, inputs = await self._nk_advance_inputs(lease_agreement_id, payment_type=payment_type)
        return self._uncredited_nk_total(lease, inputs, period_start, period_end, payment_type)

    async def derive_hausgeld_total(
        self, owner_profile_id: uuid.UUID, period_year: int
    ) -> Decimal:
        """DERIVED Hausgeld-Vorschuss sum (nachrichtlich, NOT the Spitze) (§6.3)."""
        rows = await self._repo.derived_for_hausgeld(owner_profile_id, period_year)
        filt = AdvanceFilter(
            types=frozenset({"HAUSGELD_VORSCHUSS"}),
            year=period_year,
            owner_profile_id=owner_profile_id,
        )
        return derive_advance_total([to_payment_input(p) for p in rows], filt)

    @staticmethod
    def net_received_in_period(
        payments, payment_type: str, period_start: date, period_end: date, previous: PreviousStatement | None = None,
        *, listed: bool = True, credited_in_full: bool = False, cover_soll: Decimal | None = None,
    ) -> Decimal:
        """Net booked amount of one payment type received in the period, by value date.

        The WEG Jahresabrechnung counts receipts and payments in the year they were made (owner
        decision of #787): every payment whose value date lies in the period counts, whatever year
        and month it is assigned to, and counts once, so consecutive periods add up to what was
        received. The sum is the account statement's Ist: booked, not reversed, not a reversal,
        OUT reducing it. The owner account keeps `_scope_payments_to_period` (the assigned month).

        `previous` is the finalized statement that closes the day before the period and counted its payments by
        the assigned month (engine m4.11.0 or earlier, #907): at that one year end the arithmetic of
        `app.engine.payment_transition` leaves out what it credited and catches up what it could not count.
        """
        return transition_net_received(payments, payment_type, period_start, period_end, previous, listed=listed,
                                       credited_in_full=credited_in_full, cover_soll=cover_soll)

    async def previous_assigned_month_statement(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date,
    ) -> PreviousStatement | None:
        """The statement that closes the day before `start` if it counted owner payments by their assigned month (#907).

        A statement counted by value date (engine m4.12.0 and later) or no statement at all leaves the period as it is.
        Which payments a statement of an engine before m4.4.0 credited cannot be told (its paid Hausgeld could be
        typed in), so the calculation is refused rather than guessed.
        """
        previous = await WegPaymentYearRepository(self._session, self._org_id).previous_statement(
            property_id, scope_id, start)
        if previous is None or previous.by_value_date:
            return None
        if not previous.by_assigned_month:
            raise HTTPException(422, {
                'code': 'weg_previous_year_payments_unknown',
                'previous_period_start': previous.period_start.isoformat(),
                'previous_period_end': previous.period_end.isoformat(),
                'message': (f'Die Abrechnung {previous.period_start:%d.%m.%Y} bis {previous.period_end:%d.%m.%Y} wurde mit einer '
                            'älteren Version erstellt, deren Zahlungsstand sich nicht aus den gebuchten Zahlungen herleiten '
                            'lässt. Bitte korrigieren Sie diese Abrechnung und berechnen Sie die Abrechnung dieses '
                            'Zeitraums danach erneut.')})
        return previous

    @staticmethod
    def _previous_reading(previous: PreviousStatement | None, owner_profile_id: uuid.UUID) -> tuple[bool, Decimal | None]:
        """Whether the previous statement listed the owner, and the Soll it froze for him (which capped its cover)."""
        if previous is None:
            return True, None
        return previous.lists(owner_profile_id), previous.soll_of(owner_profile_id)

    @classmethod
    def _hausgeld_and_reserve_in_period(
        cls, rows, owner_profile_id: uuid.UUID, period_start: date, period_end: date, previous: PreviousStatement | None,
        *, reserve_in_full: bool = False,
    ) -> tuple[Decimal, Decimal]:
        """The net Hausgeld and the net separately paid reserve shares the statement counts for the owner in the period.

        The reserve ledger's sum of them, which takes the credited reserve shares out of the reserve (#917); the paid
        Hausgeld of a statement is the sum of its payment record. For a payer credited in full
        (`reserve_in_full`) the previous statement credited of a share what its cover took of it, which is what a share
        reversed after its finalization takes back (`app.engine.payment_transition.net_received_in_period`); the payment
        record of the statement (`app.engine.payment_record`) holds the same figures.
        """
        listed, soll = cls._previous_reading(previous, owner_profile_id)
        return (cls.net_received_in_period(rows, HAUSGELD, period_start, period_end, previous, listed=listed),
                cls.net_received_in_period(rows, RESERVE, period_start, period_end, previous, listed=listed,
                                           credited_in_full=reserve_in_full, cover_soll=soll))

    async def derive_reserve_credited_in_full(
        self, owner_profile_id: uuid.UUID, period_start: date, period_end: date,
        *, property_id: uuid.UUID, previous: PreviousStatement | None = None,
    ) -> tuple[Decimal, Decimal]:
        """The separately paid reserve shares the statement credits in full to a payer without a unit (#917), and the part
        of them that is her own cash of the period.

        The reserve part of the paid figure of a payer credited in full (the `paid` parts of her payment record), read the same way, also
        after a year counted by the assigned month (#907): the reserve ledger corrects its contributions by this amount.
        The second figure is the part the shares received in the period itself carry (`own_cash_credited`), which the
        contribution rows take out of the reserve whatever the rest nets against it; what the credit holds beyond it
        is what the transition caught up from that year, which the ledger takes out of the frozen ledger of that year,
        or a credit of that year taken back, which the Storno and the recomputed cover of the ledger already book.
        """
        rows = await self._repo.list_for_owner(owner_profile_id, property_id=property_id)
        credited = self._hausgeld_and_reserve_in_period(
            rows, owner_profile_id, period_start, period_end, previous, reserve_in_full=True)[1]
        listed, soll = self._previous_reading(previous, owner_profile_id)
        return credited, own_cash_credited(rows, period_start, period_end, previous, listed=listed, cover_soll=soll)
