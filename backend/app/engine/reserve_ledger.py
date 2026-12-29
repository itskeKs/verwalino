"""Deterministic cash reserve ledger; planned shares never increase cash holdings."""
import uuid
from calendar import monthrange
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.engine.payment_blocks import spread
from app.engine.unit_account import Block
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


def hausgeld_paid_month(period_year: int | None, period_month: int | None, value_date: date) -> tuple[int, int]:
    """The (year, month) a Hausgeld payment pays: the month it names, else the month of its value date.

    One rule for the months the Hausgeld booking marks as booked and for the instalment whose reserve part a payment
    carries into the reserve (#1156).
    """
    if period_year is not None and period_month is not None:
        return period_year, period_month
    return value_date.year, value_date.month


def hausgeld_instalment_reserve(cash: Decimal, payer: str, units: set[str], planned: list[dict], owners: list[dict],
                                period_start: date, period_end: date, year: int, month: int) -> Decimal | None:
    """The reserve part of a Hausgeld payment that is exactly one instalment of the plan: the plan's own reserve instalment (#1156).

    A payment of the instalment of one month pays the instalment of the plan, and the plan has already cut its yearly
    reserve into instalments with `distribute_amount` (ADR-0005; the cents of the remainder go to the first months:
    1,000.00 euros are 83.34 euros for January to April and 83.33 euros for May to December). The signed `cash` of
    `year`/`month` that equals the Hausgeld instalment of the payer's own plan lines in `units`, or else of all plan
    lines of `units` (a buyer pays the instalment of the unit, co-owners their own), carries the reserve instalment of
    the same cells; so the twelve instalments of a year carry exactly the yearly reserve to the cent, per owner. `planned`
    are the annual reserve cells of the plan (`amount`), `owners` its annual Hausgeld lines (`annual_advance`), both of
    `unit_id` and `owner_profile_id`. Index 0 of the instalments is the plan's first calendar month.

    None for any other amount (a part of an instalment, several, a refund of another amount) and for a month that is no
    instalment of the plan (before it, after its last one, the thirteenth a mid-month year touches): those keep the
    ratio of the whole year, rounded once (ADR-0005 amendment of 2026-10-31).
    """
    count = plan_instalment_count(period_start, period_end)
    index = (year - period_start.year) * 12 + month - period_start.month
    if not 0 <= index < count:
        return None
    ones = [Decimal(1)] * count

    def instalment(cells: list[dict], key: str, mine: bool) -> Decimal:
        return sum((distribute_amount(Decimal(cell[key]), ones)[index] for cell in cells
                    if cell['unit_id'] in units and (not mine or cell['owner_profile_id'] == payer)), Decimal('0.00'))

    for mine in (True, False):
        hausgeld = instalment(owners, 'annual_advance', mine)
        if hausgeld > 0 and abs(cash) == hausgeld:
            reserve = instalment(planned, 'amount', mine)
            return -reserve if cash < 0 else reserve
    return None


def money(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError('Reserve amounts must be finite')
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def unit_reserve_part(cash: Decimal, payer: str, unit: str, planned: list[dict], owners: list[dict],
                      period_start: date, period_end: date, year: int, month: int) -> Decimal | None:
    """Keep the plan's instalment cents, otherwise apply the unrounded ratio of this unit alone."""
    part = hausgeld_instalment_reserve(cash, payer, {unit}, planned, owners, period_start, period_end, year, month)
    if part is not None:
        return part
    advance = sum(Decimal(row['annual_advance']) for row in owners if row['unit_id'] == unit)
    if not advance:
        return None
    reserve = sum(Decimal(row['amount']) for row in planned if row['unit_id'] == unit)
    return cash * reserve / advance


def reserve_parts_by_block(parts: Mapping[uuid.UUID, Decimal | None],
                           credits: Mapping[Block, Decimal]) -> dict[Block, Decimal | None]:
    """Apportion each unit's exact part over its nonzero decided credits before rounding the movement."""
    totals = {}
    for block, credit in credits.items():
        totals[block.unit_id] = totals.get(block.unit_id, Decimal(0)) + credit
    return {b: part * credit / totals[b.unit_id] if (part := parts[b.unit_id]) is not None else None
            for b, credit in credits.items()}


def block_reserve(parts: Mapping[Block, Decimal | None], frozen: Decimal | None,
                  credits: Mapping[Block, Decimal]) -> tuple[Decimal | None, dict[Block, Decimal]]:
    """Round once for the cash row and distribute that amount, preserving an earlier decision."""
    known = [part for part in parts.values() if part is not None]
    if frozen is None and not known:
        return None, {}
    total = frozen if frozen is not None else money(sum(known, Decimal(0)))
    weights = {b: part or Decimal(0) for b, part in parts.items()} if any(known) else credits
    return total, spread(total, weights)


def override_row(entry, current_amount):
    """The immutable entry plus its balance as of this particular statement."""
    return {'kind': 'OVERRIDE', 'component': entry.component, 'date': str(entry.entry_date),
            'amount': format(entry.amount, '.2f'), 'reason': entry.reason, 'id': str(entry.id),
            **({'reverses_entry_id': str(entry.reverses_entry_id)} if entry.reverses_entry_id else {}),
            **({'current_amount': format(current_amount, '.2f')}
               if entry.component == 'CONTRIBUTION' and entry.unit_id and not entry.reverses_entry_id else {}),
            **({'unit_id': str(entry.unit_id)} if entry.unit_id else {}),
            **({'cost_entry_id': str(entry.cost_entry_id), 'register_entry_id': str(entry.register_entry_id)}
               if entry.cost_entry_id else {})}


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


# The ledger of the payment record (#1120, engine m4.19.0) -------------------------------------------------------------------
HAUSGELD, RESERVE, LEVY, WITHDRAWAL = 'HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL', 'SONDERZAHLUNG', 'RUECKLAGENENTNAHME'
ZERO = Decimal('0.00')
SPLIT_RESERVE_CORRECTION_REASON = 'Rücklagenanteil bereits im Hausgeld-Soll enthalten'
# The same marker for a payer without a unit in the period, whose reserve share the statement credits in full (#917).
FORMER_OWNER_CORRECTION_REASON = 'Rücklagenanteil in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben'
# Structured markers of the rows that name no payment (`correction`); readers never match the display text. SPLIT_RESERVE is the
# split of the record's shares that are not pinned (and, in an older ledger, its late split rows); PINNED what leaves the reserve
# for a pinned entry; COUNTER a counter-entry of an older late split row; KEPT such a row that a correction keeps.
SPLIT_RESERVE, PINNED, COUNTER, KEPT = 'SPLIT_RESERVE', 'PINNED', 'COUNTER', 'KEPT'


@dataclass(frozen=True, eq=False)
class Booked:
    """A standing statement of another period of the reserve as the ledger of the record reads it (#1120): one per period, the
    standing WEG statement, else the standing asset report.

    `statement` is what a refusal names (`period_start`, `period_end`, `id`, `run_type`), `ledger` what its reserve ledger booked
    (`app.engine.payment_placement.Ledger`: `cash`, `countered`, `opening`, `closing`), `placed` whether an m4.19.0 engine finalized
    it, `root_finalized_at` when the first member of its chain was finalized and `members` its chain's finalized members, oldest
    first, each (finalized_at, created_at, closing). `typed` says that its opening was typed in by the manager: a statement of
    before the reserve ledger (v0.1.x, `reserve_opening_balance`, no `reserve_ledger` in its payload). Since the reserve ledger an
    opening is the closing of the year before, and one typed in only in the first year of a reserve (`RESERVE_OPENING_IMPORT_ONLY`).
    """

    statement: Any
    ledger: Any
    placed: bool
    finalized_at: datetime
    root_finalized_at: datetime
    members: tuple = ()
    typed: bool = False

    @property
    def period_start(self) -> date:
        return self.statement.period_start

    @property
    def period_end(self) -> date:
        return self.statement.period_end


RESERVE_OPENING_NOTE = 'Anfangsbestand laut Rücklagenbuch'


def opening_note(corrections: Decimal) -> str:
    """The note of the line „Erhaltungsruecklage Anfangsbestand“ of a Jahresabrechnung and of a Vermögensbericht (#1120): where the
    opening holds an adjustment from corrections of earlier statements (`opening_corrections`), the note names it with its sign; a
    line of its own would need a new line type and a migration (ADR 0018, amendment of 2026-12-08, (c))."""
    if not corrections:
        return RESERVE_OPENING_NOTE
    amount = format(corrections, ',.2f').translate(str.maketrans({',': '.', '.': ','})) + ' €'
    return f'{RESERVE_OPENING_NOTE}; darin Anpassung aus Korrekturen früherer Abrechnungen: {amount}'


def _signed(movement) -> Decimal:
    return movement.amount if movement.direction == 'IN' else -movement.amount


def _period_text(start: date, end: date) -> str:
    return f'{start:%d.%m.%Y} bis {end:%d.%m.%Y}' if start != date.min else f'bis {end:%d.%m.%Y}'


def standing_opening(earlier: Sequence[Booked]) -> tuple[Decimal, Decimal]:
    """(the opening balance, `opening_corrections`) after the standing statements `earlier` (in period order): the opening of
    the first plus what each added, and the part of it that is not the closing of the last."""
    if not earlier:
        return ZERO, ZERO
    opening = money(earlier[0].ledger.opening + sum((x.ledger.closing - x.ledger.opening for x in earlier), ZERO))
    return opening, money(opening - earlier[-1].ledger.closing)


def chain_listed(members) -> frozenset[uuid.UUID]:
    return frozenset(m for member in members for m, amount in member.cash.items() if amount)


def record_ledger(
    *, start: date, end: date, entries: Iterable, pinned: Iterable[uuid.UUID], in_full: Iterable[uuid.UUID | Block],
    counters: Iterable, kept: Iterable, holders: Mapping, lam: Mapping[uuid.UUID, Decimal | None], movements: Iterable,
    others: Sequence[Booked], members: Sequence, counted: Iterable[uuid.UUID] = (),
) -> tuple[list[dict], Decimal, Decimal]:
    """The rows the reserve ledger of a statement of [start, end] books from its payment record (#1120, design of #916, §2).

    `entries`, `pinned`, `in_full`, `counters`, `kept`, `holders` and `counted` are what the record gives (`PaymentRecord`; a
    movement it counts without a cash is counted all the same, its row lists what the others have not), `lam` the reserve
    cash of each Hausgeld payment and Storno (None: no plan share and no assignment, `UNASSIGNED`), `movements` the booked owner
    payments of the property and its withdrawals, `others` the standing statements of the other periods of the reserve (`Booked`)
    and `members` the ledgers of the finalized members of the statement's own chain (`Ledger`). Returns (the rows, the opening
    balance, the part of it that is `opening_corrections`). Rows name a payment by `payment_id` (cash) or a movement by
    `movement_id` (what leaves the reserve for it, a counter-entry, a kept row).

    1. *Cash.* `L[m]` is the reserve cash the other standing ledgers list of `m`. For each movement the record counts, and each
       one a finalized member of the own chain listed (continuity), one row: a payment `λ(m) - L[m]`, a Storno
       `-(L[p] + S[p]) - L[q]` (`S[p]`: this ledger's row of its payment); an owner payment of a period whose standing statement
       is an asset report, booked after it was finalized, which no payment record counts, is listed like a late withdrawal. A withdrawal is listed by the statement of its period,
       or by a later one where it was booked after the root of its period was finalized: `λ(w) - L[w]`. The kind is the one of
       its value date's period (`CONTRIBUTION`, `WITHDRAWAL`), else `LATE_CASH` with that component.
    2. *Out.* Per owner the split, minus the `out` of the entries that are not pinned (dated the period end; the part of the
       `carried` entries a `LATE_CASH` row beside their late cash, the rest a `CONTRIBUTION` row), and one `LATE_CASH` row minus
       its `out` per pinned entry; the counter-entries and the kept rows (`Placement.counters`, `.kept`).
    3. *Opening.* The prior's closing plus `opening_corrections`: the opening of the first standing statement plus what each
       standing statement before this one added (closing less opening), less the prior's closing.

    Refuses (`RecordRefusal`, R1) with R2 where the other standing ledgers list a movement this statement is responsible for other
    than 0 or `λ` once, where a Storno it counts finds its payment listed other than 0 or `λ` once (its own rows included) or
    its Storno listed while the payment is not, or where an older standing record holds a movement of another period with
    `λ` != 0 that no standing ledger lists, outside the continuity of its own chain; named: the older ledger listing it last, or
    the older record holding it. With R3 where two consecutive standing statements `a`, `b` (`b` older) do not meet (`b` opened
    otherwise than `a` closes) because an older engine's correction replaced the member of `a`'s chain that stood when `b` was
    finalized, unless that correction was created before `b` was finalized and `b` opened at the closing of the member that
    stood (left as it is, owner decision of 2026-12-03; `opening_corrections` carries the difference); named: `b`. With R3 also
    where `b`'s opening was typed in (`Booked.typed`, v0.1.x) and is neither `a`'s closing nor the closing of the member of `a`'s
    chain that stood when `b` was finalized (none stood: `a`'s closing alone), whatever the engines and the periods: the standing
    sum cannot tell such a gap from money, and older data is not repaired (owner decision of 2026-12-02); named: `b`. The first
    statement keeps its typed opening (it has no year before), and so does one that is the closing of the year before. The opening
    refusals come before the cash rows (R2), the earliest pair first.
    """
    from app.engine.payment_placement import LISTED, OPENING, R1, RecordRefusal

    movements = [m for m in movements if m.status == 'booked']
    by_id = {m.id: m for m in movements}
    entries = list(entries)
    counted = set(counted) | {e.movement_id for e in entries if e.movement_id is not None}
    listed_by_members = chain_listed(members)

    def lam_of(movement) -> Decimal | None:
        if movement.payment_type in (RESERVE, WITHDRAWAL):
            return _signed(movement)
        if movement.payment_type == LEVY:
            return ZERO
        if movement.id in lam:
            return lam[movement.id]
        payment = by_id.get(movement.reverses_id) if movement.reverses_id is not None else None
        if payment is not None:
            found = lam_of(payment)
            return None if found is None else -found
        return None

    listed: dict[uuid.UUID, Decimal] = {}
    listers: dict[uuid.UUID, list[Booked]] = {}
    for x in others:
        for movement_id, amount in x.ledger.cash.items():
            if amount:
                listed[movement_id] = listed.get(movement_id, ZERO) + amount
                listers.setdefault(movement_id, []).append(x)

    def refuse(found: Sequence, reason: str):
        older = [x for x in found if not getattr(x, 'placed', False)] or list(found)
        named = max(older, key=lambda x: (x.finalized_at, str(getattr(x, 'statement', x).id)))
        raise RecordRefusal(R1, getattr(named, 'statement', named), reason=reason)

    def once(movement_id, amount: Decimal) -> None:
        if listed.get(movement_id, ZERO) not in (ZERO, amount):
            refuse(listers[movement_id], LISTED)

    def missed(movement_id, sticky: bool) -> None:
        movement = by_id.get(movement_id)
        older = holders.get(movement_id, ())
        if (movement is not None and not sticky and older and not start <= movement.value_date <= end
                and not listed.get(movement_id) and lam_of(movement)):
            refuse(older, LISTED)

    def late(movement, *, reports_only: bool = False) -> bool:
        """Booked after the root of the standing statement of its value-date period was finalized (with `reports_only`: where that
        statement is an asset report, which no payment record reads: the reserve cash of an owner payment booked after it is
        listed by the next ledger, as a withdrawal is)."""
        home = next((x for x in others if x.period_start <= movement.value_date <= x.period_end), None)
        if home is None or (reports_only and getattr(home.statement, 'run_type', None) != 'VERMOEGENSBERICHT'):
            return False
        return movement.booked_at is not None and home.root_finalized_at < movement.booked_at

    # Opening: the standing sum of the statements before this one; R3 where an older correction left two of them apart, and where
    # a typed opening is not what the year before closed at when it was finalized (the sum would carry the typed difference as an
    # adjustment from corrections of earlier statements, which it is not). The earliest pair that does not meet is named.
    earlier = sorted((x for x in others if x.period_end < start), key=lambda x: x.period_start)
    for a, b in zip(earlier, earlier[1:]):
        if b.ledger.opening == a.ledger.closing:
            continue
        stood = [member for member in a.members if member[0] < b.finalized_at]
        if b.typed and (not stood or b.ledger.opening != stood[-1][2]):
            raise RecordRefusal(R1, b.statement, reason=OPENING)
        if b.placed or a.placed or b.period_start != a.period_end + timedelta(days=1):
            continue
        if not stood or stood[-1] is a.members[-1]:
            continue                # the member that stood when `b` was finalized stands still: nothing replaced it
        successor = a.members[a.members.index(stood[-1]) + 1]
        if successor[1] < b.finalized_at and b.ledger.opening == stood[-1][2]:
            continue                # the shape of the owner decision of 2026-12-03 (Q3a): left as it is
        raise RecordRefusal(R1, b.statement, reason=OPENING)
    opening, corrections = standing_opening(earlier)

    rows: list[dict] = []
    mine: dict[uuid.UUID, Decimal] = {}

    def cash_row(movement, amount: Decimal, component: str) -> None:
        mine[movement.id] = amount
        in_period = start <= movement.value_date <= end
        row = {'kind': component if in_period else 'LATE_CASH', 'date': str(movement.value_date),
               'amount': format(-amount if in_period and component == 'WITHDRAWAL' else amount, '.2f'),
               'payment_id': str(movement.id)}
        if not in_period:
            row['component'] = component
        if movement.owner_profile_id is not None:
            row['owner_profile_id'] = str(movement.owner_profile_id)
        rows.append(row)

    ordered = sorted(movements, key=lambda m: (m.reverses_id is not None, m.value_date, str(m.id)))
    for movement in ordered:
        sticky = movement.id in listed_by_members
        if movement.payment_type == WITHDRAWAL:
            if not (start <= movement.value_date <= end or (movement.value_date < start and late(movement)) or sticky):
                continue
            amount = lam_of(movement)
            once(movement.id, amount)
            remainder = amount - listed.get(movement.id, ZERO)
            if remainder:
                cash_row(movement, remainder, 'WITHDRAWAL')
            continue
        if movement.owner_profile_id is None or not (
                movement.id in counted or sticky or (movement.value_date < start and late(movement, reports_only=True))):
            continue
        amount = lam_of(movement)
        if amount is None:
            rows.append({'kind': 'UNASSIGNED', 'date': str(movement.value_date), 'amount': format(_signed(movement), '.2f'),
                         'payment_id': str(movement.id), 'owner_profile_id': str(movement.owner_profile_id)})
            continue
        if movement.reverses_id is None:
            once(movement.id, amount)
            missed(movement.id, sticky)
            remainder = amount - listed.get(movement.id, ZERO)
        else:
            payment_id = movement.reverses_id
            payment = by_id.get(payment_id)
            payment_lam = lam_of(payment) if payment is not None else -amount
            held = listed.get(payment_id, ZERO) + mine.get(payment_id, ZERO)
            once(movement.id, amount)
            if payment_id not in mine:
                missed(payment_id, sticky)
            if held not in (ZERO, payment_lam) or (held == ZERO and listed.get(movement.id, ZERO) == amount != ZERO):
                refuse(listers.get(payment_id, []) + listers.get(movement.id, []), LISTED)
            remainder = -held - listed.get(movement.id, ZERO)
        # A Hausgeld payment without a reserve part keeps its row of 0,00 where no other ledger lists it, as the ledger always showed.
        if remainder or (movement.payment_type == HAUSGELD and amount == ZERO and not listed.get(movement.id)):
            cash_row(movement, remainder, 'CONTRIBUTION')

    # Out: the split of the shares that are not pinned, per owner or block; one row per pinned entry. The split of the shares dated before
    # the period (`carried`) is a late row beside their late cash, so that what the statement shows as the owner's contribution
    # and as late bookings each keep their meaning; both rows are the owner's own split (`Ledger.split`).
    pinned = set(pinned)
    in_full = set(in_full)
    def block_keys(block):
        return {"unit_id": str(block.unit_id), "since": block.since.isoformat()}

    own: dict[tuple[uuid.UUID | Block, bool], Decimal] = {}
    for entry in entries:
        if entry.movement_id not in pinned:
            key = (entry.block or entry.owner_profile_id, entry.role == 'carried')
            own[key] = own.get(key, ZERO) + entry.out
    for owner, late in sorted(own, key=lambda key: (str(key[0]), key[1])):
        if own[(owner, late)]:
            rows.append({'kind': 'LATE_CASH' if late else 'CONTRIBUTION', **({'component': 'CONTRIBUTION'} if late else {}),
                         'date': str(end), 'amount': format(-own[(owner, late)], '.2f'),
                         **(block_keys(owner) if isinstance(owner, Block) else {'owner_profile_id': str(owner)}),
                         'correction': SPLIT_RESERVE,
                         'reason': FORMER_OWNER_CORRECTION_REASON if owner in in_full else SPLIT_RESERVE_CORRECTION_REASON})
    for entry in entries:
        if entry.movement_id in pinned and entry.out:
            movement = by_id.get(entry.movement_id)
            payment = by_id.get(movement.reverses_id, movement) if movement is not None else None
            rows.append({'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': str(end),
                         'amount': format(-entry.out, '.2f'), 'owner_profile_id': str(entry.owner_profile_id),
                         'movement_id': str(entry.movement_id), 'correction': PINNED,
                         **(block_keys(entry.block) if entry.block else {}),
                         'reason': 'Rücklagenanteil zurückgenommen' + (
                             f' (Zahlung vom {payment.value_date:%d.%m.%Y})' if payment is not None else '')})
    for owner, period, payment, taken, row_period_end in counters:
        rows.append({'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': str(period[1]), 'amount': format(taken, '.2f'),
                     'owner_profile_id': str(owner), 'movement_id': str(payment), 'correction': COUNTER,
                     'row_period_end': str(row_period_end),
                     'reason': f'Gegenbuchung der nachträglichen Rücklagenbuchung der Abrechnung {_period_text(*period)}'})
    for owner, period, payment, taken, _ in kept:
        rows.append({'kind': 'LATE_CASH', 'component': 'CONTRIBUTION', 'date': str(period[1]), 'amount': format(-taken, '.2f'),
                     'owner_profile_id': str(owner), 'movement_id': str(payment), 'correction': KEPT,
                     'reason': SPLIT_RESERVE_CORRECTION_REASON})

    return rows, opening, corrections


# The whole-plan-year rule of an asset report (#466, engine m4.19.1) --------------------------------------------------------
# A row of the rule carries PLAN_YEAR. The frozen ledger keeps under PERIOD_ONLY the balances it has without those rows and,
# per owner, what the rule holds out of the reserve (`taken`).
PLAN_YEAR, PERIOD_ONLY = 'plan_year', 'period_only'


def without_plan_years(ledger: Mapping) -> Mapping:
    """A frozen ledger as every reserve history reads it: the rows and balances of its period, without the whole-plan-year rule."""
    kept = ledger.get(PERIOD_ONLY)
    if kept is None:
        return ledger
    return {**ledger, 'opening_balance': kept['opening_balance'], 'closing_balance': kept['closing_balance'],
            'entries': [row for row in ledger.get('entries') or [] if not row.get(PLAN_YEAR)]}


def held_out(ledger: Mapping) -> dict[str, Decimal]:
    """What the whole-plan-year rule of a frozen ledger holds out of the reserve, per owner; nothing for a ledger without it."""
    return {owner: Decimal(amount) for owner, amount in ledger.get(PERIOD_ONLY, {}).get('taken', {}).items()}


def split_taken(rows: Iterable[Mapping]) -> dict[str, Decimal]:
    """What the split rows of the periods themselves took out of the reserve, per owner (no whole-plan-year row)."""
    taken = {}
    for row in rows:
        if row.get('correction') == SPLIT_RESERVE and not row.get(PLAN_YEAR) and row.get('owner_profile_id'):
            taken[row['owner_profile_id']] = taken.get(row['owner_profile_id'], ZERO) - Decimal(row['amount'])
    return taken


def with_plan_years(ledger: Mapping, end: date, due: Mapping[str, Decimal], before: Mapping[str, Decimal],
                    shown_closing: Decimal | None) -> dict:
    """`ledger` of a report that ends on `end`, measured against its whole plan years.

    One row per owner for the change from what the ledger before holds out (`before`) to what must have left by `end` beyond
    the split rows of the periods (`due`); the opening less `before`; `opening_corrections` as its difference from the closing
    that the ledger ending the day before printed (`shown_closing`, None where there is none).
    """
    due = {owner: amount for owner, amount in due.items() if amount}
    rows = [{'kind': 'CONTRIBUTION', 'date': str(end), 'amount': format(before.get(owner, ZERO) - due.get(owner, ZERO), '.2f'),
             'owner_profile_id': owner, 'correction': SPLIT_RESERVE, PLAN_YEAR: True, 'reason': SPLIT_RESERVE_CORRECTION_REASON}
            for owner in sorted({*due, *before}) if due.get(owner, ZERO) != before.get(owner, ZERO)]
    opening = Decimal(ledger['opening_balance']) - sum(before.values(), ZERO)
    totals = reserve_totals(
        opening, Decimal(ledger['contributions_total']) + sum((Decimal(row['amount']) for row in rows), ZERO),
        Decimal(ledger['withdrawals_total']), Decimal(ledger['overrides_total']), Decimal(ledger['late_cash_total']))
    return {**ledger, **totals,
            'opening_corrections': format(ZERO if shown_closing is None else opening - shown_closing, '.2f'),
            PERIOD_ONLY: {'opening_balance': ledger['opening_balance'], 'closing_balance': ledger['closing_balance'],
                          'taken': {owner: format(amount, '.2f') for owner, amount in sorted(due.items())}},
            'entries': sorted([*ledger['entries'], *rows], key=lambda row: row['date'])}
