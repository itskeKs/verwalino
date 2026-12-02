"""A Storno booked after a statement was finalized takes back what that statement credited (#916, engine m4.18.0).

The WEG Jahresabrechnung counts an owner's payment in the year of its value date (#904). A Storno copies the value date
of the payment it reverses, so a payment credited by a finalized year and reversed afterwards left that year's credit
standing and reduced no later statement. Owner decision on #916, option (A): the Storno counts as a negative payment in
the statement year of its booking date (the Europe/Berlin calendar day of `booked_at`) when the original was credited
by a finalized statement, that is, held at its finalization (`app.engine.payment_transition.held_at`) and reversed
after it. A pair inside one open year, a payment reversed before the finalization and a payment booked after it (which no
statement credited, #1002) net to zero as before.

What the finalized statement credited is read again from the payments it could see, with the rule of its engine:
`statement_credit`. A statement of a period that corrects an earlier one (`m4.18.0`) credits what that one credited of
a payment reversed by a Storno booked after the period ended too, because that Storno counts on its booking day whichever
statement of the period is read (`carried_ids`, `carried_payments`); a Storno booked inside the period, even after an early
finalization, is a pair of that period and nets there.
The credit a Storno takes back is the credit of the statement without the payments reversed so far, less its credit
without the payments reversed before them, in the order the Stornos were booked, so that over all statements the pieces
add up to the change of the credit, each Storno is taken back in exactly one statement, and the reserve cover of that
year (`covered_reserve`: a reserve share counts only up to the Soll the Hausgeld left unpaid) is undone as it was applied.
Pure arithmetic over rows with the attributes of a payment (`id`, `payment_type`, `direction`, `amount`, `value_date`,
`status`, `booked_at`, `reversed_by_id`, `reverses_id`); the repository loads them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.engine.payment_transition import HAUSGELD, LEVY, RESERVE, TYPES, held_at
from app.engine.reserve_ledger import covered_reserve

BERLIN = ZoneInfo("Europe/Berlin")
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class CreditingStatement:
    """One finalized statement that counted payments by value date, read for one owner.

    `soll` is the Hausgeld Soll it froze for the owner, which capped the cover of his reserve shares (None: he had
    none, so no reserve share was credited), `reserve_in_full` that it credited them in full instead (engine m4.17.0,
    an owner without a unit and without a Soll), `paid` and `levy_paid` what it froze as his paid Hausgeld and paid levy
    payments (None: it froze no figure to compare with). The frozen figures include the credits of earlier statements
    that it took back itself (`payment_takebacks`, engine m4.18.0): `takeback_paid` and `takeback_levy` are their sums for
    the owner, signed, which the payments of its own period do not make. `earlier` are the finalization times of the
    statements of the same period that it corrects (engine m4.18.0, otherwise none, and none either when the year before
    it was counted by the assigned month, `app.repositories.weg_payment_year_repo.carries_credit`): a payment any of them
    held and that was reversed by a Storno booked after the period ended stays credited by this one, and so is read as
    credited (`carried_ids`).
    """

    period_start: date
    period_end: date
    finalized_at: datetime
    soll: Decimal | None = None
    reserve_in_full: bool = False
    paid: Decimal | None = None
    levy_paid: Decimal | None = None
    takeback_paid: Decimal = ZERO
    takeback_levy: Decimal = ZERO
    earlier: tuple[datetime, ...] = ()


@dataclass(frozen=True)
class TakeBack:
    """What a Storno takes back of one finalized statement's credit, in the statement of its booking date.

    `paid` changes the paid Hausgeld (Hausgeld and the reserve shares that covered it), `levy` the paid levy payments;
    both are signed, a credit taken back is negative. A payment reversed that the statement credited at 0,00 (a reserve
    share the Hausgeld had already covered) is a take-back of 0,00. `reserve_in_full` says that the statement credited
    the owner's reserve shares in full, so a reserve share taken back left the reserve with that credit and the reserve
    ledger gives it back.
    """

    owner_profile_id: uuid.UUID
    payment_id: uuid.UUID
    storno_id: uuid.UUID
    payment_type: str
    value_date: date
    reversed_on: date
    credited_start: date
    credited_end: date
    paid: Decimal
    levy: Decimal
    reserve_in_full: bool = False


class PreviousYearNotReproduced(Exception):
    """The payments a finalized statement could see do not make the figure it froze, so what it credited is unknown."""

    def __init__(self, credit: CreditingStatement, field: str):
        super().__init__(field)
        self.credit, self.field = credit, field


def _signed(payment) -> Decimal:
    return payment.amount if payment.direction == "IN" else -payment.amount


def statement_credit(held, credit: CreditingStatement, excluded=frozenset()) -> tuple[Decimal, Decimal]:
    """What the statement credited of the held payments without `excluded`: (paid Hausgeld, paid levy payments).

    The rule of the engines from m4.12.0: the net of each type received in the period, the reserve shares up to the Soll
    the Hausgeld left unpaid (`covered_reserve`, none without a Soll) or, from m4.17.0 for an owner without a unit and
    without a Soll, in full.
    """
    kept = [p for p in held if p.id not in excluded]
    hausgeld, reserve, levy = (
        sum((_signed(p) for p in kept if p.payment_type == payment_type), ZERO) for payment_type in (HAUSGELD, RESERVE, LEVY))
    if credit.reserve_in_full:
        return hausgeld + reserve, levy
    if credit.soll is None:
        return hausgeld, levy
    return hausgeld + covered_reserve(hausgeld, reserve, credit.soll), levy


def _held_by(payments, credit: CreditingStatement) -> list:
    """The payments of the period that the statement counted: those it could see and those it carried (`carried_ids`)."""
    typed = [p for p in payments if p.payment_type in TYPES]
    seen = {p.id for p in held_at(typed, credit.finalized_at)} | carried_ids(
        typed, credit.period_start, credit.period_end, credit.earlier)
    return [p for p in typed if p.id in seen and credit.period_start <= p.value_date <= credit.period_end]


class _Credited:
    """A payment as the statement of a period counts it when an earlier statement of the period credited it: not reversed."""

    reversed_by_id = None

    def __init__(self, payment):
        self._payment = payment

    def __getattr__(self, name):
        return getattr(self._payment, name)


def _booking_day(storno) -> date:
    return storno.booked_at.astimezone(BERLIN).date()


def carried_ids(payments, start: date, end: date, finalizations) -> frozenset:
    """The ids of the payments of [start, end] that a statement of that period counts as received though they were reversed (#916).

    One of the earlier statements of the period (`finalizations`, superseded ones included) held the payment, so it
    credited it, and its Storno was booked **after the period ended** (the Europe/Berlin calendar day of `booked_at` lies
    after `end`): that Storno counts in the statement of its booking day (`takebacks`), so this statement leaves it out and
    counts the payment. A Storno booked inside the period, after an early finalization, is part of the period and nets
    with its payment there: no later statement takes it back, and the correction is the way to take it into account.
    The one place that decides which payments are carried, read by the statement's paid amounts (`carried_payments`), by the
    figure a correction froze (`_held_by`) and by the roster of a correction (`WegPaymentYearRepository.carried_payers`);
    whether a correction carries at all is decided by `app.repositories.weg_payment_year_repo.carries_credit`.
    """
    typed = [p for p in payments if p.payment_type in TYPES]
    stornos = {p.reverses_id: p for p in typed if p.reverses_id is not None and p.status == "booked"}
    return frozenset(
        p.id for at in finalizations for p in held_at(typed, at)
        if p.reversed_by_id is not None and start <= p.value_date <= end and p.id in stornos
        and _booking_day(stornos[p.id]) > end)


def carried_payments(payments, start: date, end: date, finalizations) -> list:
    """The payments a statement of [start, end] counts, when earlier statements of that period were finalized (#916).

    A payment of the period that one of them held and that was reversed by a Storno booked after the period ended stays
    credited (`carried_ids`): its Storno counts on its booking day, in the statement of that day (`takebacks`), so this
    statement counts the payment as received and leaves the Storno out. Otherwise a correction of the period would net the
    pair and credit the amount a second time to the owner (once less by the statement that took it back).
    `finalizations` are the finalization times of the earlier statements, superseded ones included; a pair that none of
    them held (reversed before the first finalization, booked after it) or whose Storno was booked inside the period nets to
    zero as before. Returns `payments` itself when nothing is carried.
    """
    credited = carried_ids(payments, start, end, finalizations)
    if not credited:
        return payments
    return [_Credited(p) if p.id in credited else p for p in payments if p.reverses_id not in credited]


def takebacks(payments, start: date, end: date, credits) -> list[TakeBack]:
    """The credits of finalized statements that Stornos booked in the period [start, end] take back.

    `credits` are the owner's finalized, not superseded statements that counted by value date and ended before `start`.
    A Storno counts when the Europe/Berlin day of its booking lies in the period, its original was held by a statement
    at the finalization and reversed after it. Raises `PreviousYearNotReproduced` when the payments a statement could see
    do not make what it froze for the owner: nothing is guessed.
    """
    stornos = {p.reverses_id: p for p in payments if p.reverses_id is not None and p.status == "booked"}
    found = []
    for credit in sorted((c for c in credits if c.period_end < start), key=lambda c: (c.period_start, c.finalized_at)):
        held = _held_by(payments, credit)
        reversed_later = sorted(
            ((stornos[p.id], p) for p in held if p.reversed_by_id is not None and p.id in stornos),
            key=lambda pair: (pair[0].booked_at, str(pair[0].id)))
        if not reversed_later:
            continue
        before = statement_credit(held, credit)
        if credit.paid is not None and before[0] + credit.takeback_paid != credit.paid:
            raise PreviousYearNotReproduced(credit, "paid_advances")
        if credit.levy_paid is not None and before[1] + credit.takeback_levy != credit.levy_paid:
            raise PreviousYearNotReproduced(credit, "levy_paid")
        excluded: set = set()
        for storno, original in reversed_later:
            day = storno.booked_at.astimezone(BERLIN).date()
            if day > end:
                break
            excluded.add(original.id)
            after = statement_credit(held, credit, frozenset(excluded))
            if day >= start:
                found.append(TakeBack(
                    owner_profile_id=original.owner_profile_id, payment_id=original.id, storno_id=storno.id, payment_type=original.payment_type,
                    value_date=original.value_date, reversed_on=day, credited_start=credit.period_start,
                    credited_end=credit.period_end, paid=after[0] - before[0], levy=after[1] - before[1],
                    reserve_in_full=credit.reserve_in_full))
            before = after
    return found
