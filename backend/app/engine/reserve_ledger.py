"""Deterministic cash reserve ledger; planned shares never increase cash holdings."""
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from app.engine.periods import plan_instalment_count
from app.engine.rounding import CENT, distribute_amount


def covered_reserve(hausgeld: Decimal, reserve: Decimal, plan_soll: Decimal) -> Decimal:
    """Separate net reserve covers only the Soll still unpaid by Hausgeld."""
    return min(max(reserve, Decimal('0.00')), max(plan_soll - hausgeld, Decimal('0.00')))


def reserve_credited_in_full(*, holds_unit: bool, ever_owned: bool, plan_soll: Decimal) -> bool:
    """Whether a payer's separately paid reserve shares count in full in the statement of the period (#917, m4.17.0).

    A payer who holds no unit of the accounting scope in the period but owns or owned one of it at another time (a
    seller after the sale, a buyer before the first day) has no Soll to cap the cover by: his reserve shares are credited
    in full, with their sign, and leave the reserve. A payer who holds a unit keeps the cap of `covered_reserve`, also
    with a dated Soll of 0,00, and a person who never owned a unit is capped and credited nothing. One decision for the
    paid Hausgeld, the reserve ledger and the PDF of the statement.
    """
    return ever_owned and not holds_unit and plan_soll == Decimal('0.00')


def own_cash_credit(credited: Decimal, received: Decimal) -> Decimal:
    """The part of a credit given to a payer in full that the shares received in the period itself carry (#917).

    `credited` is what the statement credits of the payer's reserve shares, `received` what the period itself received
    of them, both signed. The correction of the contribution rows takes out of the reserve what its own cash carries and
    never gives back more than its own refunds took out: a credit below zero that no refund of the period carries is a
    credit of a finalized year taken back, and what that year took out of the reserve is booked by the late-cash rows
    (the Storno and the recomputed cover), so it adds no row that would raise the reserve.
    """
    return max(min(credited, received), min(received, Decimal('0.00')))


def reserve_contribution_correction(hausgeld: Decimal, reserve: Decimal, plan_soll: Decimal,
                                    hausgeld_share: Decimal, planned_reserve: Decimal) -> Decimal:
    """Remove covered reserve and Hausgeld shares above planned reserve."""
    covered = covered_reserve(hausgeld, reserve, plan_soll)
    if covered <= Decimal('0.00'):
        return Decimal('0.00')
    return max(Decimal('0.00'), covered + hausgeld_share - planned_reserve)


def planned_reserve_per_owner(rows: list[dict]) -> dict[str, Decimal]:
    """Sum the canonical PLANNED rows without distributing owner shares again."""
    totals = {}
    for row in rows:
        if row.get('kind') == 'PLANNED' and row.get('owner_profile_id'):
            owner = row['owner_profile_id']
            totals[owner] = totals.get(owner, Decimal('0.00')) + Decimal(row['amount'])
    return totals


def planned_reserve_per_unit(rows: list[dict]) -> dict[str, Decimal]:
    """Sum the canonical PLANNED rows of each unit, whoever owns it (#899)."""
    totals = {}
    for row in rows:
        if row.get('kind') == 'PLANNED' and row.get('unit_id'):
            unit = row['unit_id']
            totals[unit] = totals.get(unit, Decimal('0.00')) + Decimal(row['amount'])
    return totals


def money(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError('Reserve amounts must be finite')
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def reserve_totals(opening, contributions, withdrawals, overrides, late_cash=Decimal('0.00')):
    opening, contributions, withdrawals, overrides = map(money, (opening, contributions, withdrawals, overrides))
    late_cash = money(late_cash)
    closing = money(opening + contributions - withdrawals + overrides + late_cash)
    return {'opening_balance': format(opening, '.2f'), 'contributions_total': format(contributions, '.2f'),
            'withdrawals_total': format(withdrawals, '.2f'), 'overrides_total': format(overrides, '.2f'),
            'late_cash_total': format(late_cash, '.2f'),
            'closing_balance': format(closing, '.2f'), 'overdrawn': closing < 0}


def planned_reserve_entries(total, cells, period_start, period_end):
    """Frozen MEA/co-owner cells, stable ID ties, then the plan's cent-exact rates."""
    cells = sorted(cells)
    if not cells:
        if total:
            raise ValueError('Reserve plan has no owner/unit shares')
        return []
    annual = distribute_amount(money(total), [cell[2] for cell in cells])
    return monthly_reserve_entries(
        [(unit, owner, share) for (unit, owner, _weight), share in zip(cells, annual)], period_start, period_end)


def monthly_reserve_entries(cells, period_start, period_end):
    """Schedule canonical annual owner/unit amounts without reallocating them.

    One rate per plan month, at most twelve: the same instalment count as the
    Wirtschaftsplan and the Hausgeld ledger (#602).
    """
    rows = []
    for unit, owner, share in cells:
        rates = distribute_amount(share, [Decimal(1)] * plan_instalment_count(period_start, period_end))
        for offset, amount in enumerate(rates):
            month_number = period_start.year * 12 + period_start.month - 1 + offset
            year, month = divmod(month_number, 12)
            # The start day in each month, clamped to the month's length and to the plan end.
            when = min(date(year, month + 1, min(period_start.day, monthrange(year, month + 1)[1])), period_end)
            rows.append({'kind': 'PLANNED', 'date': str(when), 'unit_id': unit,
                         'owner_profile_id': owner, 'amount': format(amount, '.2f')})
    return sorted(rows, key=lambda row: (row['date'], row['unit_id'], row['owner_profile_id']))
