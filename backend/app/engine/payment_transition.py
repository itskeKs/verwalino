"""Owner payments at the year end where a statement counted by value date follows one counted by the assigned month (#907).

The WEG Jahresabrechnung of the engines m4.4.0 to m4.11.0 credited an owner's payment in the year of its assigned month;
from m4.12.0 (#904) the year of its value date decides, and a statement finalized by an older engine is never changed
(ADR 0003). The first statement by value date after such a year, P, is computed from the payments of the owner and from
the finalized year Y that closes the day before it, so that both years together match the bank statement.

What Y credited is what its engine credited of the payments that existed at its `finalized_at`: a payment booked later,
or reversed later, is no part of it, and a month cut by a year end was rounded once for all the payments of that month.
P then counts, of the payments received in its own period, what the bank statement shows, less what Y credited of them,
and catches up what Y could not count of a payment received in Y's period: the part for a month after it, and the whole
of a payment booked after its finalization, which Y never saw, whatever month it is assigned to. What Y credited of a
payment received in either period that was reversed after its finalization is taken back. Pure arithmetic over rows
with the attributes of a payment (`id`, `payment_type`, `direction`, `amount`, `period_year`, `period_month`,
`value_date`, `status`, `booked_at`, `reversed_by_id`, `reverses_id`); the repository and the service load them.
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

from app.engine.mietkonto import AdvanceFilter, PaymentInput, account_statement, derive_advance_total_for_period
from app.engine.reserve_ledger import covered_reserve

HAUSGELD, RESERVE, LEVY = "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG"
TYPES = (HAUSGELD, RESERVE, LEVY)


def _item(payment) -> PaymentInput:
    return PaymentInput(
        payment_id=payment.id, payment_type=payment.payment_type, direction=payment.direction, amount=payment.amount,
        period_year=payment.period_year, period_month=payment.period_month, owner_profile_id=payment.owner_profile_id,
        is_booked=payment.status == "booked", is_reversed=payment.reversed_by_id is not None,
        is_reversal=payment.reverses_id is not None, value_date=payment.value_date)


def held_at(payments, at: datetime) -> list:
    """The payments a statement finalized at `at` could read: booked by then, not a Storno row, not reversed by then.

    A Storno booked after `at` does not undo what the statement credited. The Storno row of a reversed payment that
    cannot be found counts as booked by `at`, so that nothing is credited on a guess.
    """
    reversed_at = {p.reverses_id: p.booked_at for p in payments if p.reverses_id is not None and p.status == "booked"}
    return [p for p in payments
            if p.status == "booked" and p.reverses_id is None and p.booked_at is not None and p.booked_at <= at
            and (p.reversed_by_id is None or reversed_at.get(p.id, at) > at)]


def assigned_to_period(payment, start: date, end: date) -> bool:
    """The month rule of the owner account (`PaymentService._scope_payments_to_period`), for one payment.

    A payment belongs to the period by its assigned month, else by its assigned year within the years of the period; one
    without an assigned year belongs to it by its value date. The engines up to m4.11.0 selected levy payments by it.
    """
    if payment.period_year is None:
        return start <= payment.value_date <= end
    if payment.period_month is not None:
        return (start.year, start.month) <= (payment.period_year, payment.period_month) <= (end.year, end.month)
    return start.year <= payment.period_year <= end.year


def _held_item(payment) -> PaymentInput:
    return replace(_item(payment), is_booked=True, is_reversed=False, is_reversal=False)


def credited_by_assigned_month(payments, payment_type: str, start: date, end: date) -> Decimal:
    """What a statement of the engines m4.4.0 to m4.11.0 credited of these payments for its period, signed (#907).

    The payments are booked and not reversed. Hausgeld and reserve shares: the share of the months a payment names that
    lie in the period, per assigned year and month, one rounding for all payments of such a bucket and direction
    (`derive_advance_total_for_period`; a payment of a year without a month is spread over the months of that year, a
    month cut by a period boundary split by its days); a payment without an assigned year counts whole by its value date.
    A levy payment counts whole when its month, or its year, lies in the period.
    """
    chosen = [p for p in payments if p.payment_type == payment_type]
    if payment_type == LEVY:
        return account_statement([], [_held_item(p) for p in chosen if assigned_to_period(p, start, end)]).ist_total
    total = Decimal("0.00")
    for direction, sign in (("IN", 1), ("OUT", -1)):
        assigned = [_held_item(p) for p in chosen if p.direction == direction and p.period_year is not None]
        for year in range(start.year, end.year + 1):
            total += sign * derive_advance_total_for_period(
                assigned, AdvanceFilter(frozenset({payment_type}), year), start, end)
    return total + account_statement(
        [], [_held_item(p) for p in chosen if p.period_year is None and start <= p.value_date <= end]).ist_total


def credited_before(payments, payment_type: str, previous) -> Decimal:
    """What the previous statement credited of the owner's payments of one type: the old rule over what it could read.

    `previous` has `period_start`, `period_end`, `finalized_at` and `credited_levy_payments` (a levy block exists from
    m4.10.0; an earlier statement credited no levy payment).
    """
    if payment_type == LEVY and not previous.credited_levy_payments:
        return Decimal("0.00")
    return credited_by_assigned_month(
        held_at([p for p in payments if p.payment_type == payment_type], previous.finalized_at),
        payment_type, previous.period_start, previous.period_end)


def _reaches_past(payment, payment_type: str, end: date) -> bool:
    """The assigned month of the payment lies, wholly or in part, after `end`, the last day of the previous statement."""
    if payment.period_year is None:
        return False
    if payment_type == LEVY:
        # Counted whole by its month: a month, or a year, after the one `end` falls in.
        return (payment.period_year, payment.period_month or 0) > (end.year, end.month)
    month = payment.period_month
    last = date(payment.period_year, 12, 31) if month is None else date(
        payment.period_year, month, monthrange(payment.period_year, month)[1])
    return last > end


def net_received_in_period(
    payments, payment_type: str, start: date, end: date, previous=None, *, listed: bool = True,
    credited_in_full: bool = False, cover_soll: Decimal | None = None,
) -> Decimal:
    """Net booked amount of one payment type received in the period (value date), after the year before (#907).

    Without `previous` it is the account statement's Ist of the payments whose value date lies in the period. With the
    statement that closes the day before and counted by the assigned month, two things change, so that both years add up
    to what was received, to the cent:

    - of every payment received in the period, what `previous` credited of it is left out, even if the payment was
      reversed after that statement was finalized (then the credit is taken back); the same holds for a payment received
      in the period of `previous` that `previous` credited and that was reversed after it was finalized, whether or not
      a new booking replaces it;
    - of every payment received in the period of `previous` whose assigned month lies after it, what `previous` did not
      credit is caught up, whichever month of whichever later period it is assigned to; and every payment received
      in the period of `previous` that was booked after its finalization is caught up whole, whatever month it is
      assigned to, because `previous` never saw it.

    The credit of `previous` of the touched payments is the difference of two bucket sums (`credited_by_assigned_month`
    of all and of the untouched payments), so a month cut by the year end is rounded once. `listed` is False for an
    owner the statement froze no figure for: it credited him nothing, so nothing is left out.

    `credited_in_full` is set for the separately paid reserve shares of a payer the statement credits in full (#917,
    `payment_type` RESERVE). `previous` credited of such a share only what its cover took of it (`covered_reserve`
    against `cover_soll`, the Soll it froze for the payer, none: no cover), which may be nothing, a part or the whole
    share, and the rest stayed in its reserve. A share that was reversed after the finalization is taken back by exactly
    that credit, not by the share: otherwise the payer is charged what `previous` never credited her.
    """
    cash, taken_back = _received_in_period(
        payments, payment_type, start, end, previous, listed=listed,
        by_cover=credited_in_full and payment_type == RESERVE, cover_soll=cover_soll)
    return cash + taken_back


def reserve_received_in_period(
    payments, start: date, end: date, previous=None, *, listed: bool = True, cover_soll: Decimal | None = None,
) -> tuple[Decimal, Decimal]:
    """The separately paid reserve shares of the period, after the year before: (cash, credit taken back) (#916).

    The sum is `net_received_in_period` of a payer credited in full. The credit of `previous` of a share reversed after
    its finalization is taken back by what its cover took of it, for every payer, and is kept apart from the cash of the
    period: the cap of the cover (`covered_reserve`) floors a negative net reserve to nothing, and a credit that was
    given must not be floored away.
    """
    return _received_in_period(payments, RESERVE, start, end, previous, listed=listed, by_cover=True, cover_soll=cover_soll)


def _received_in_period(
    payments, payment_type: str, start: date, end: date, previous, *, listed: bool, by_cover: bool,
    cover_soll: Decimal | None,
) -> tuple[Decimal, Decimal]:
    """`net_received_in_period` as (cash, credit of `previous` taken back); the second part is only set `by_cover`."""
    mine = [p for p in payments if p.payment_type == payment_type]
    received = account_statement([], [_item(p) for p in mine if start <= p.value_date <= end]).ist_total
    if previous is None:
        return received, Decimal("0.00")

    def received_before(p):
        return previous.period_start <= p.value_date <= previous.period_end

    def carried(p):
        return received_before(p) and _reaches_past(p, payment_type, previous.period_end)

    def unseen(p):
        # Booked after the finalization: `previous` credited nothing of it, whatever month it is assigned to.
        return p.booked_at is not None and p.booked_at > previous.finalized_at

    def withdrawn(p):
        # Held at the finalization and reversed after it (`held_at`), received in the period `previous` counted.
        return p.reversed_by_id is not None and received_before(p)

    held = held_at(mine, previous.finalized_at) if listed and (payment_type != LEVY or previous.credited_levy_payments) else []
    touched = {p.id for p in held if start <= p.value_date <= end or carried(p) or withdrawn(p)}

    def credit(selection):
        return credited_by_assigned_month(selection, payment_type, previous.period_start, previous.period_end)

    left_out = credit(held) - credit([p for p in held if p.id not in touched])
    taken_back = {p.id for p in held if p.id in touched and p.reversed_by_id is not None} if by_cover else set()
    taken = Decimal("0.00")
    if taken_back:
        # The credit of `previous` of the reversed shares is what its cover took of them, with the Hausgeld it credited
        # (`credited_before`), not their value by the assigned month: the other touched shares keep the arithmetic above.
        remaining = [p for p in held if p.id not in taken_back]
        hausgeld = credited_before(payments, HAUSGELD, previous)

        def cover(reserve):
            return Decimal("0.00") if cover_soll is None else covered_reserve(hausgeld, reserve, cover_soll)

        left_out -= credit(held) - credit(remaining)
        taken = cover(credit(remaining)) - cover(credit(held))
    caught_up = account_statement([], [_item(p) for p in mine if carried(p) or (received_before(p) and unseen(p))]).ist_total
    return received + caught_up - left_out, taken


def own_cash_credited(
    payments, start: date, end: date, previous, *, listed: bool = True, cover_soll: Decimal | None = None,
) -> Decimal:
    """What the statement credits of the separately paid reserve shares received in the period itself (#917).

    For a payer credited in full: the shares with a value date in the period that were not reversed, less what `previous`
    credited of them where it had them at its finalization, signed (`net_received_in_period` over just those shares). It
    is the part of the credit that the contribution rows of the period carry, so the reserve ledger takes exactly this
    out of them. A credit of the finalized year that is taken back (a share reversed after its finalization) is no cash
    of this period, whatever it nets against what the payer pays in it, and a share reversed within it is no cash at all.
    """
    own = [p for p in payments if start <= p.value_date <= end and p.reversed_by_id is None and p.reverses_id is None]
    return net_received_in_period(own, RESERVE, start, end, previous, listed=listed, credited_in_full=True,
                                  cover_soll=cover_soll)


def has_payments_to_settle(
    payments, start: date, end: date, previous, *, listed: bool = True, credited_in_full: bool = False,
    cover_soll: Decimal | None = None,
) -> bool:
    """Whether a payer outside the period's owners still has a payment to settle after the transition (#907).

    A payer whose only payments `previous` already credited has nothing to settle and is not named; a credit that is
    taken back, or a payment `previous` never saw, keeps the payer on the statement. The figure that decides is the one
    the statement credits (`net_received_in_period` with the same `listed`, `credited_in_full` and `cover_soll`, #917),
    so a payer the statement credits is always on it. For a payer credited in full the reading by the assigned month
    names her beside it: a share reversed after the finalization keeps her on the statement, with 0,00 where its cover
    credited nothing of it, as it did before.
    """
    def net(payment_type: str, in_full: bool) -> Decimal:
        return net_received_in_period(payments, payment_type, start, end, previous, listed=listed,
                                      credited_in_full=in_full, cover_soll=cover_soll)

    return any(net(payment_type, credited_in_full) for payment_type in TYPES) or (
        credited_in_full and net(RESERVE, False) != 0)
