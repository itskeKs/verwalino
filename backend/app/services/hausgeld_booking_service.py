"""Book the monthly Hausgeld of a finalized economic plan in one step per unit (#186, #1126).

Owner decision of 2026-12-01 on #1051: a unit has one claim a month and the full amount comes from one of its owners.
`offer` therefore lists one row per unit and month of the plan. The amount of a row is what the unit's account
(`PaymentService.unit_account`, §2.4b) still has open for the month, and the row carries the debtors of the month's claim,
the owners of the unit on its due date. A month counts as booked when its open amount is 0,00 or less, whoever paid it.
`book` creates and books the chosen rows through the ordinary single-payment path (`PaymentService.create_draft` and
`book`, the payment naming the unit), in one transaction: one refused row books nothing. Each row names the unit, the month
and the payer, who must be one of the debtors of that month's claim.

A month that a Hausgeld draft holds is offered as a draft and refused until that draft is booked or discarded, so booking
the draft later cannot book the month twice (`PaymentService.hausgeld_drafts`). A draft holds a unit's month only where
booking it would count for that month in the unit's account, that is where its payer owes that month for that unit
(`owes_claim`, the one test the account files a credit by and `book` checks the payer by), whether it names the unit or
none; the month it stands for is the month it names, else the month of its value date. A draft of a payer who does not owe
the month (a former owner whose standing order runs on, a future owner paying ahead) holds nothing: booked, it stands under
its payer as a position of its own and settles no month, so the month stays bookable. The refusal of a month held by a
draft without a month says so and does not send the user to book it: booked as it is, that payment is a position of its own
in the unit's account and settles no month (§2.4b), so the month would be offered again. `book` takes the organization-wide
financial input lock before it reads that state, so two identical requests at the same moment book once and the second
one is refused.
"""

from __future__ import annotations

import uuid
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Sequence

from fastapi import HTTPException

from app.core.rbac import ScopeCapability
from app.engine.mietkonto import PT_HAUSGELD_VORSCHUSS
from app.engine.unit_account import owes_claim
from app.models.economic_plan import EconomicPlan
from app.models.payment import Payment
from app.repositories.bank_account_repo import BankAccountRepository
from app.repositories.economic_plan_repo import EconomicPlanRepository
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.repositories.person_repo import PersonRepository
from app.repositories.unit_repo import UnitRepository
from app.services.financial_scope_service import FinancialScopeService
from app.services.payment_service import HausgeldDraft, PaymentService

# One request books at most twelve units for a whole year; the request holds the organization-wide
# financial input lock while it runs. The page books one unit (twelve rows) at a time.
MAX_ROWS = 144
_MAX_AMOUNT = Decimal("1e12")  # NUMERIC(14,2): at most twelve integer digits
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November",
           "Dezember")


@dataclass(frozen=True)
class HausgeldRow:
    """One month of one unit. `amount` is the open amount of the unit's account (its Soll once the month is booked);
    `debtor_ids` are the owners of the unit on the due date of the claim, None where that date falls in a gap of the
    ownership history (unknown, not none)."""

    unit_id: uuid.UUID
    period_year: int
    period_month: int
    amount: Decimal
    value_date: date
    booked: bool
    draft: bool
    draft_without_month: bool  # a draft that holds the month names none (it counts by its value date); only `book` reads it
    debtor_ids: tuple[uuid.UUID, ...] | None


@dataclass(frozen=True)
class RequestedRow:
    unit_id: uuid.UUID
    owner_profile_id: uuid.UUID  # the payer
    period_year: int
    period_month: int
    amount: str
    value_date: date


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _amount(value: str) -> Decimal:
    """A positive money amount with at most two decimals; never a float, NaN or infinity."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError):
        amount = None
    if (amount is None or not amount.is_finite() or amount <= 0 or amount >= _MAX_AMOUNT
            or amount.as_tuple().exponent < -2):
        raise _error(422, "HAUSGELD_AMOUNT_INVALID",
                     "Bitte geben Sie je Monat einen Betrag über 0,00 € mit höchstens zwei Nachkommastellen an.")
    return amount.quantize(Decimal("0.01"))


class HausgeldBookingService:
    def __init__(self, session, org_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._scope = FinancialScopeService(session, org_id, user_id)

    async def offer(self, plan_id: uuid.UUID) -> list[HausgeldRow]:
        plan = await self._open_plan(plan_id, ScopeCapability.READ)
        return await self._rows(plan)

    async def book(
        self, plan_id: uuid.UUID, bank_account_id: uuid.UUID, requested: Sequence[RequestedRow],
    ) -> list[Payment]:
        # Everything below reads the booked months: serialize with every other financial writer first.
        await self._scope.lock_inputs()
        plan = await self._open_plan(plan_id, ScopeCapability.PREPARE)
        account = await BankAccountRepository(self._session, self._org_id).get_by_id(bank_account_id)
        if account is None:
            raise _error(404, "BANK_ACCOUNT_NOT_FOUND", "Bankkonto nicht gefunden.")
        if account.property_id != plan.property_id:
            raise _error(422, "HAUSGELD_ACCOUNT_PROPERTY_MISMATCH",
                         "Das Bankkonto gehört nicht zum Objekt des Wirtschaftsplans.")
        amounts = [_amount(row.amount) for row in requested]
        keys = [(row.unit_id, row.period_year, row.period_month) for row in requested]
        if len(set(keys)) != len(keys):
            raise _error(422, "HAUSGELD_ROW_DUPLICATE", "Jeder Monat darf nur einmal je Einheit gebucht werden.")
        # A unit of another organization, of another WEG or outside the plan's Abrechnungskreis is not found (the units
        # the selected accounting scope does not hold are hidden by the database), whoever asks for it.
        numbers = {unit.id: unit.number for unit in await UnitRepository(self._session, self._org_id).list_by_property(
            plan.property_id)}
        for unit_id in dict.fromkeys(row.unit_id for row in requested):
            if unit_id not in numbers:
                raise _error(404, "UNIT_NOT_FOUND", "Einheit nicht gefunden.")
        names = {}
        for owner_id in dict.fromkeys(row.owner_profile_id for row in requested):
            profile = await OwnerProfileRepository(self._session, self._org_id).get_by_id(owner_id)
            if profile is None:
                raise _error(404, "OWNER_PROFILE_NOT_FOUND", "Eigentümer nicht gefunden.")
            person = await PersonRepository(self._session, self._org_id).get_by_id(profile.person_id)
            names[owner_id] = ((" ".join(part for part in (person.first_name, person.last_name) if part)
                                or person.company_name) if person is not None else None) or "Dieser Eigentümer"
        offer = {(row.unit_id, row.period_year, row.period_month): row for row in await self._rows(plan)}
        for key in keys:
            if key not in offer:
                raise _error(422, "HAUSGELD_ROW_NOT_OFFERED",
                             "Für diese Einheit und diesen Monat enthält der Wirtschaftsplan kein Hausgeld.")
        for row in requested:
            key = (row.unit_id, row.period_year, row.period_month)
            if not owes_claim(offer[key].debtor_ids, row.owner_profile_id):
                raise _error(422, "hausgeld_payer_not_debtor",
                             f"{names[row.owner_profile_id]} schuldet das Hausgeld der Einheit {numbers[row.unit_id]} für "
                             f"{_MONTHS[row.period_month - 1]} {row.period_year} nicht.")
        for key in keys:
            if offer[key].booked:
                raise _error(409, "HAUSGELD_MONTH_BOOKED",
                             f"Für Einheit {numbers[key[0]]} ist der Monat {key[2]:02d}/{key[1]} bereits gebucht.")
        for key in keys:
            if offer[key].draft_without_month:
                # Booked as it is, such a draft is a position of its own in the unit's account and leaves the month open:
                # sending the user to book it would lead into a second booking of the same receipt.
                raise _error(409, "HAUSGELD_MONTH_DRAFT",
                             f"Für Einheit {numbers[key[0]]} gibt es zum Monat {key[2]:02d}/{key[1]} einen "
                             "Zahlungsentwurf ohne Monat: Er wurde diesem Monat nur nach seiner Wertstellung zugeordnet, "
                             "weil „Periode Jahr“ und „Periode Monat“ nicht beide ausgefüllt sind. So gebucht, gilt der "
                             "Monat hier nicht als bezahlt. Öffnen Sie den Entwurf unter „Zahlungen“, tragen Sie über "
                             "„Bearbeiten“ Monat und Jahr ein und buchen Sie ihn dort, oder verwerfen Sie ihn und buchen "
                             "Sie den Monat hier.")
            if offer[key].draft:
                raise _error(409, "HAUSGELD_MONTH_DRAFT",
                             f"Für Einheit {numbers[key[0]]} gibt es zum Monat {key[2]:02d}/{key[1]} bereits einen "
                             "Zahlungsentwurf. Bitte buchen oder verwerfen Sie ihn unter „Zahlungen“, "
                             "bevor Sie den Monat hier buchen.")

        payments = PaymentService(self._session, self._org_id, self._user_id)
        booked: list[Payment] = []
        for row, amount in sorted(zip(requested, amounts), key=lambda pair: (
                pair[0].period_year, pair[0].period_month, str(pair[0].unit_id))):
            draft = await payments.create_draft(
                bank_account_id=account.id, direction="IN", amount=amount, value_date=row.value_date,
                payment_type=PT_HAUSGELD_VORSCHUSS, owner_profile_id=row.owner_profile_id, unit_id=row.unit_id,
                period_year=row.period_year, period_month=row.period_month)
            booked.append(await payments.book(draft.id))
        return booked

    async def _open_plan(self, plan_id: uuid.UUID, capability: ScopeCapability) -> EconomicPlan:
        plan = await EconomicPlanRepository(self._session, self._org_id).get_by_id(plan_id)
        if plan is None:
            raise HTTPException(404, "Wirtschaftsplan nicht gefunden.")
        await self._scope.enter(plan, capability=capability, computation=True)
        if plan.status != "finalized":
            raise _error(409, "ECONOMIC_PLAN_NOT_FINALIZED",
                         "Nur ein finalisierter Wirtschaftsplan kann als Hausgeld gebucht werden.")
        if plan.superseded_by_id is not None:
            raise _error(409, "ECONOMIC_PLAN_SUPERSEDED",
                         "Der Wirtschaftsplan wurde durch eine Korrektur ersetzt. Bitte buchen Sie mit der Korrektur.")
        return plan

    async def _rows(self, plan: EconomicPlan) -> list[HausgeldRow]:
        """One row per unit and month of the plan: the claims of the unit's account (`PaymentService.unit_account`)."""
        payments = PaymentService(self._session, self._org_id, self._user_id)
        drafts: dict[tuple[int, int], list[HausgeldDraft]] = {}
        for draft in await payments.hausgeld_drafts(plan):
            drafts.setdefault((draft.year, draft.month), []).append(draft)
        due_day = plan.monthly_due_day or 1
        rows = []
        for unit_id in await payments.plan_unit_ids(plan):
            account = await payments.unit_account(unit_id, plan.id, plan.period_start, plan.period_end)
            for entry in account.items:
                item = entry.item
                # A position of money without a claim (Soll 0,00) is no month of the plan.
                if item.payment_type != PT_HAUSGELD_VORSCHUSS or item.soll <= 0:
                    continue
                year, month = item.period_year, item.period_month
                debtors = None if entry.debtors is None else tuple(sorted(entry.debtors, key=str))
                booked = item.open_amount <= 0
                # A draft holds the month only where its payer owes it for this unit (the one test of the account), and it
                # holds this unit's month only if it names this unit or none.
                held = [d for d in drafts.get((year, month), ())
                        if d.unit_id in (None, unit_id) and owes_claim(debtors, d.payer)]
                rows.append(HausgeldRow(
                    unit_id=unit_id, period_year=year, period_month=month,
                    amount=item.soll if booked else item.open_amount,
                    # The plan's due day of the month, clamped to its last day; the user may change it per row.
                    value_date=date(year, month, min(due_day, monthrange(year, month)[1])),
                    booked=booked,
                    draft=bool(held),
                    draft_without_month=any(d.without_month for d in held),
                    debtor_ids=debtors))
        return sorted(rows, key=lambda row: (row.period_year, row.period_month, str(row.unit_id)))
