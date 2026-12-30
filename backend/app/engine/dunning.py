"""M7 Dunning engine -- pure functions for overdue detection and escalation.

HARD RULE (same as the rest of app/engine, SDD section 16):
  This module contains ONLY pure computation. It MUST NOT import from
  app.models, app.repositories, app.services, app.api, sqlalchemy, fastapi,
  or perform any DB / HTTP / file I/O.

Responsibilities:
  1. Overdue detection: given open items + a reference date, determine which
     items are overdue (Soll > Ist, past grace period).
  2. Escalation level: given how often the most-demanded item of a notice was
     already demanded in issued notices, compute the next level (1 -> 2 -> 3).
  3. Fee calculation: per-level organization fees
     [section 18/fachlich -- must be appropriate/contractually agreed].
  4. Dunning notice assembly: combine overdue items into a DunningInput with
     principal, fee, total, and the included items snapshot.
  5. The open principal of an item (`open_principal`), read when a draft is made and
     again, from the ledger as it is then, when it is issued, so that a draft whose item
     owes another amount by now can be told (#973; an owner draft keeps its frozen Soll, #1065).
  6. The due date of an item: its own due date, else the first of its month. A booking without a year (a refund
     or payout) is due on its value date, one item per value date (`dated_positions`); where even that is unknown
     the item is refused (`UnknownDueDate`). No clock decides a due date (#1187).

Money is ALWAYS Decimal, never float.

[section 18/fachlich] Provisionally marked items:
  - Grace period (Karenzfrist): default 0 days (every overdue item qualifies).
    The correct grace period depends on lease/contract terms and is to be
    confirmed by a legal expert before productive use.
  - Due date for the dunning notice: issue_date + 14 days (provisional).
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from app.engine.rounding import round_money

from app.engine.mietkonto import (
    PT_SONDERZAHLUNG, TENANT_SOLL_TYPES, ExpectedCharge, MietkontoResult, OpenItem, PaymentInput,
    _surplus_lots, account_statement,
)

# ---------------------------------------------------------------------------
# [section 18/fachlich] Provisional defaults -- must be validated by legal.
# ---------------------------------------------------------------------------

# Default grace period in days after the Soll due date before an item is
# considered overdue. 0 = no grace, item is overdue on the first day after
# its period ends without full payment. Overridable per call.
DEFAULT_GRACE_DAYS: int = 0

# Dunning fee per level. Overridable at dunning creation time.
# [section 18/fachlich]: fees must be appropriate and contractually agreed.
DEFAULT_FEES: dict[int, Decimal] = {
    1: Decimal("0.00"),   # Zahlungserinnerung -- no fee
    2: Decimal("2.50"),   # 1. Mahnung
    3: Decimal("2.50"),   # letzte Mahnung
}

# Default payment deadline offset from issue date.
DEFAULT_DUE_DAYS: int = 14

# Maximum dunning level in the escalation chain.
MAX_LEVEL: int = 3

# Marker in the frozen items lets the renderer distinguish old interest-free
# notices from new ones while both retain a null interest snapshot.
NOTICE_FORMAT_KEY = "_dunning_format"
SEGMENTED_NOTICE_FORMAT = 2
SPECIAL_LEVY_KEY = "_dunning_special_levy_id"

STANDARD_PREMIUM = 5
COMMERCIAL_PREMIUM = 9

# Stored beside the premium of a tenant notice: the premium follows from the usage of the unit
# (commercial unit: 9 points, otherwise 5). Notices without the key (issued before it was stored,
# and every owner notice) are rendered without a statement of the rule.
PREMIUM_RULE_UNIT_USAGE = "unit_usage"


class MissingBaseInterestRate(ValueError):
    """A half-year of positive overdue principal has no published base rate."""

    def __init__(self, valid_from: date):
        self.valid_from = valid_from
        super().__init__(f"Für das Halbjahr ab {valid_from} ist kein amtlicher Basiszinssatz hinterlegt.")


class UnknownDueDate(ValueError):
    """A claim has no due date: a booking without a year whose value date is unknown (#1187).

    A booking without a year (a refund or payout) is due on its value date; with no value date either, nothing dates it and
    the clock never does, so the claim is refused instead of guessed. `undated` are the positions without a due date,
    `overdue` the items that could be dated, so that a caller that only counts (the deadline monitor) can count both.
    """

    code = "dunning_value_date_missing"

    def __init__(self, undated: Iterable[OpenItem | OverdueItem], overdue: Iterable[OverdueItem] = ()):
        self.undated = tuple(undated)
        self.overdue = tuple(overdue)
        super().__init__("Eine Buchung ohne Zeitraum und ohne Wertstellungsdatum hat kein Fälligkeitsdatum.")


def _money(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("Der Betrag muss eine gültige Zahl sein.")
    if value.copy_abs() >= Decimal("1000000000000"):
        raise ValueError("Ein Betrag der Mahnung darf höchstens 999.999.999.999,99 € betragen.")
    with localcontext() as ctx:
        ctx.prec = max(50, len(value.as_tuple().digits) + 5)
        result = round_money(value)
    if result.copy_abs() > Decimal("999999999999.99"):
        raise ValueError("Ein Betrag der Mahnung darf höchstens 999.999.999.999,99 € betragen.")
    return result


def open_principal(soll: Decimal, ist: Decimal) -> Decimal:
    """What an item still owes: its Soll less what is assigned to it, to the cent (half up).

    The one rule of the principal a notice demands: `find_overdue_items` reads it for every position of the ledger when
    a draft is made, and issuing the draft reads it again for every position of the ledger as it is then
    (`open_principal_by_item`, #973). A claim is positive, a surplus negative; a refund without a charge (negative Ist)
    is a claim. Fees and interest are not part of it.
    """
    return _money(soll - ist)


# ---------------------------------------------------------------------------
# Inputs / Outputs (frozen copies)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class OverdueItem:
    """An open item that is overdue (arrears, past grace period).

    `period_year` is None for a booking without a year (a refund or payout), which is due on its value date (`due_date`,
    #1187). The year 0 is what a notice issued before that stored for it; such a row is read as it was (`is_dated_yearless`).
    """
    period_year: int | None
    period_month: int | None
    payment_type: str
    soll: Decimal
    ist: Decimal
    open_amount: Decimal  # > 0 (arrears)
    due_date: date | None = None
    payment_changes: tuple[tuple[date, Decimal], ...] = ()
    combined_advance: bool = False
    special_levy_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DunningInput:
    """Assembled dunning notice data (ready for persistence)."""
    level: int
    issue_date: date
    due_date: date
    principal_amount: Decimal  # Sum of overdue arrears
    fee_amount: Decimal        # Dunning fee for this level
    total_amount: Decimal      # principal + fee + interest
    overdue_items: tuple[OverdueItem, ...]

    interest_amount: Decimal = Decimal("0.00")
    interest_snapshot: dict | None = None

    # Serializable snapshot for the JSONB column.
    def items_snapshot(self) -> list[dict]:
        rows = [
            {
                **item_key(it),
                **({"combined_advance": True} if it.combined_advance else {}),
                "soll": str(it.soll),
                "ist": str(it.ist),
                "open_amount": str(it.open_amount),
                **({"due_date": it.due_date.isoformat()} if it.due_date is not None else {}),
            }
            for it in self.overdue_items
        ]
        if rows:
            rows[0][NOTICE_FORMAT_KEY] = SEGMENTED_NOTICE_FORMAT
        return rows


# A month can hold several dated levies. Older rows identify them by due date alone.
DUE_DATE_KEYED_TYPES = frozenset({PT_SONDERZAHLUNG})


def is_dated_yearless(period_year: int | None, due_date: date | str | None) -> bool:
    """Whether an item is a booking without a year that is dated by its value date, the rule of #1187.

    The one decision of what a stored or a built item is: it has no year at all (None) and a due date, the value date of its
    refund or payout. The old rule stored the year 0 for such an item and, as its due date, the first of January of the
    year the notice was made in; a notice issued under it is a document and reads as it was issued, so the year 0 is never
    a dated item. The letter, the refusals, the item key (and with it the level that counts earlier demands) and the page all
    decide by this: what the key stores is what the others read.
    """
    return period_year is None and due_date is not None


def item_key(item: OverdueItem) -> dict:
    """Identity of an overdue item across notices; the level counts demands per key.

    payment_type + period_year + period_month. Rent, advances and Hausgeld have one item per
    month and type, and their due date moves with the property's federal state or a holiday
    rule, so it is not part of their key. One month can hold several special levies, so
    their keys add the due date and, when known, the levy id. An item without a year is a booking
    without a period (a refund or payout) and has one item per
    value date (`dated_positions`): its year is None and its key adds the due date, the value date, which tells two
    refunds apart (#1187, `is_dated_yearless`). The year 0 and the first of January of the clock year, which an earlier
    notice stored for such an item, are another key: a refund of the new rule never counts as demanded by it, not even one
    valued on that very day. Part payments and corrected or reversed postings leave the key as it is. The notice stores
    these fields in every item row and the next notice counts earlier demands with the key.
    """
    key = {
        "payment_type": item.payment_type,
        "period_year": item.period_year,
        "period_month": item.period_month,
    }
    if item.due_date is not None and (
            is_dated_yearless(item.period_year, item.due_date)
            or (item.payment_type in DUE_DATE_KEYED_TYPES and item.period_year)):
        key["due_date"] = item.due_date.isoformat()
    if item.special_levy_id is not None:
        key[SPECIAL_LEVY_KEY] = str(item.special_levy_id)
    return key


def item_identity(item: OverdueItem) -> tuple:
    """`item_key` as a hashable value: what finds the position of a frozen item in a ledger."""
    return tuple(sorted(item_key(item).items()))


def open_item_identity(item: OpenItem) -> tuple:
    """`item_identity` of an open position of a ledger: the identity a notice counts its demands by."""
    return item_identity(OverdueItem(
        period_year=item.period_year, period_month=item.period_month,
        payment_type=item.payment_type, soll=item.soll, ist=item.ist, open_amount=item.open_amount,
        due_date=item.due_date, special_levy_id=item.special_levy_id))


def index_position(index, position: OpenItem, value) -> None:
    """Index a position and its legacy due-date key. Ambiguous keys have no single value."""
    key = open_item_identity(position)
    index[key] = None if key in index else value
    if position.special_levy_id is not None:
        legacy = open_item_identity(replace(position, special_levy_id=None))
        index[legacy] = None if legacy in index else value


def open_principal_by_item(open_items: Iterable[OpenItem]) -> dict[tuple, Decimal | None]:
    """What every position of a ledger owes now, by the identity a notice counts its demands by (#973).

    Every position is listed, overdue or not, settled or in credit: the item of a draft may have left the overdue
    list and still be what it was. The figure is `open_principal` of the position's own Soll and Ist, so a Soll that
    moved (a rent change, a lease that ends, a part month) shows exactly like a payment. A booking without a year is
    listed as the positions `_dunning_positions` makes of it, one per value date, as the draft was made. A key that two
    positions share (including a legacy key for two levies of one day) does not tell which one an item is, so it holds
    None: no single position, never one of them and never their sum. A key that is not listed is no position of the ledger.
    """
    owed: dict[tuple, Decimal | None] = {}
    for position in _dunning_positions(open_items):
        index_position(owed, position, open_principal(position.soll, position.ist))
    return owed


def frozen_soll_charges(items: Iterable[OverdueItem], owner_profile_id: uuid.UUID | None = None) -> list[ExpectedCharge]:
    """The Soll an owner draft keeps when its account is read again at issue: what the draft froze (#1065, #1127).

    An owner draft keeps its selected plan in its scope context or, for an unscoped draft, its own columns. The Soll of
    every item stays the one the draft froze. One charge per item, with the due date the draft froze. Other months of a selected plan retain their live Soll
    for refund allocation (`overlay_frozen_charges`). An item that has no Soll is no
    charge (a refund without a claim is made by its payment alone), and neither is an item that its due date tells apart
    (`item_key`: a special levy): its Soll is read from the live allocations, so that a month with several levies
    still splits what was paid oldest due first, and a levy that moved shows as the difference it is. The Soll of a unit
    names no owner (`owner_profile_id` None): the debtors of a claim are the owners of the unit on its due date.
    """
    return [
        ExpectedCharge(period_year=item.period_year, period_month=item.period_month, payment_type=item.payment_type,
                       amount=item.soll, owner_profile_id=owner_profile_id, due_date=item.due_date)
        for item in items if item.soll and "due_date" not in item_key(item)
    ]


def overlay_frozen_charges(charges: list[ExpectedCharge], frozen_charges: list[ExpectedCharge]) -> list[ExpectedCharge]:
    """Keep the frozen recurring claims and the live plan's other months for refund allocation (#1439).

    An assigned receipt is available to settle a refund only above its known charge. The due date is part of the frozen
    claim, so replace the recurring position by year, month and type, without matching on its due date. Special levies are
    added independently from live allocations by the unit account.
    """
    frozen_keys = {(charge.period_year, charge.period_month, charge.payment_type) for charge in frozen_charges}
    return [charge for charge in charges
            if (charge.period_year, charge.period_month, charge.payment_type) not in frozen_keys] + frozen_charges


# ---------------------------------------------------------------------------
# Overdue detection
# ---------------------------------------------------------------------------

def due_day(item: OpenItem | OverdueItem) -> date | None:
    """The day an item falls due: its due date, else the first of its month (January without a month) of its year.

    Tenant rent/operating advances and frozen one-off charges carry an explicit due date. Other recurring items
    retain the provisional first-of-month rule; this is not the tenant rent rule. An item without a year has no day of
    its own: a booking without a year is dated by its value date and carries it as its due date (`dated_positions`),
    None where nothing dates it. The one reader of an item's due day; no clock and no reference date is read (#1187).
    """
    if item.due_date is not None:
        return item.due_date
    if item.period_year:
        return date(item.period_year, item.period_month or 1, 1)
    return None


def dated_positions(item: OpenItem) -> list[OpenItem]:
    """The positions an open item stands for in a dunning: itself, or for a refund without a year one per value date (#1187).

    A booking without a year (an OUT payment of a type that has no claim: a refund or payout) is due on its value date, and
    the position of the ledger merges the bookings of several days. Each day's net refund is a claim of its own with that
    day as its due date and Soll 0,00 (its Ist the refund, negative); an incoming booking without a year is no claim and
    pays the oldest claims first, whatever its day (the rule of the allocation of a month's money, oldest due first), so
    the claims add up to the open amount of the position. A claim that is paid back stays listed with 0,00 open, and so does
    a day whose bookings net to nothing (a refund paid back on its own day; the ledger keeps such a day with the change 0):
    the item of a draft is found again and owes nothing, so issuing the draft is refused for the amount and not for a missing
    position (`find_overdue_items` skips what owes nothing). The claims of a position in credit add up to nothing; the
    credit itself is no claim and no item. Money booked without a value
    date comes first: as a claim it is a position without a due date (`find_overdue_items` refuses it), as a credit it pays
    first. The days are the position's `payment_changes`, which the caller reads with the payment dates
    (`include_payment_dates`). A position with a year, one that is dated already and one that has no refund and no claim
    are returned as they are.
    """
    if item.period_year or item.due_date is not None:
        return [item]
    by_day: dict[date, Decimal] = {}
    refunded: set[date] = set()
    for day, change in item.payment_changes:
        by_day[day] = by_day.get(day, Decimal("0.00")) + change
        if change <= 0:
            refunded.add(day)
    refunds = [[day, max(-net, Decimal("0.00"))] for day, net in sorted(by_day.items()) if day in refunded]
    receipts = [[day, net] for day, net in sorted(by_day.items()) if net > 0]
    undated = item.open_amount - sum((amount for _, amount in refunds), Decimal("0.00")) + sum(
        (amount for _, amount in receipts), Decimal("0.00"))
    claims = ([[None, undated]] if undated > 0 else []) + refunds
    if not claims:
        return [item]
    money = ([[None, -undated]] if undated < 0 else []) + receipts
    settled, _ = _settle_refunds(item, claims, money)
    return settled


def _settle_refunds(item: OpenItem, claims: list[list], money: list[list]) -> tuple[list[OpenItem], list[tuple]]:
    """Apply receipts in value-date order to the oldest refunds, returning both claims and unused receipts."""
    paid_with: list[list[tuple[date, Decimal]]] = [[] for _ in claims]
    surplus = []
    claim = 0
    for day, amount in money:
        while amount > 0 and claim < len(claims):
            take = min(amount, claims[claim][1])
            claims[claim][1] -= take
            amount -= take
            if day is not None and take > 0:
                paid_with[claim].append((day, take))
            if not claims[claim][1]:
                claim += 1
        if amount > 0:
            surplus.append((day, amount))
    return [
        replace(item, soll=Decimal("0.00"), ist=Decimal("0.00") - left, open_amount=left, due_date=day,
                payment_changes=tuple(paid_with[index]))
        for index, (day, left) in enumerate(claims)
    ], surplus


def _dunning_positions(open_items: Iterable[OpenItem]) -> Iterable[OpenItem]:
    """Rejoin the dated fragments of a yearless position of one debtor and type for dunning (#1439).

    A tenant statement separates these by calendar year and statement period, then sets off surplus against
    assigned charges. Here only the remaining money is available to repay yearless refunds, oldest value date first
    across the year end. Undated rows and already dated items retain their identities. Overlapping dates in separate
    rows may mean ambiguous identities, so those rows are kept separate, as are rows that contain only credits.
    """
    groups: dict[tuple[str, int | None], list[OpenItem]] = {}
    for item in open_items:
        if (item.period_year is None and item.due_date is None and not item.soll
                and item.payment_changes and sum((change for _, change in item.payment_changes), Decimal("0.00")) == item.ist):
            groups.setdefault((item.payment_type, item.period_month), []).append(item)
        else:
            yield from dated_positions(item)

    for fragments in groups.values():
        changes = tuple(change for fragment in fragments for change in fragment.payment_changes)
        if (len(fragments) > 1 and len({day for day, _ in changes}) == len(changes)
                and any(change <= 0 for _, change in changes)):
            ist = sum((fragment.ist for fragment in fragments), Decimal("0.00"))
            yield from dated_positions(replace(fragments[0], ist=ist, open_amount=Decimal("0.00") - ist,
                                               payment_changes=changes))
        else:
            for fragment in fragments:
                yield from dated_positions(fragment)


@dataclass
class _Lot:
    day: date | None
    year: int | None
    source: int
    left: Decimal


def _split_yearless(item: OpenItem, as_of: date) -> Iterable[OpenItem]:
    """The statement already nets per type, month key and day. Keep zero days for draft rechecks."""
    undated = item.ist
    receipts = []
    for day, net in item.payment_changes:
        undated -= net
        if net > 0:
            receipts.append((day, net))
        else:
            yield replace(item, ist=net, open_amount=-net, due_date=day, is_due=day <= as_of, payment_changes=())
    if undated:
        yield replace(item, ist=undated, open_amount=-undated, payment_changes=())
    if receipts:
        amount = sum(net for _, net in receipts)
        yield replace(item, ist=amount, open_amount=-amount, payment_changes=tuple(receipts))


def _allocate_type(items: list[OpenItem], annual: bool) -> list[OpenItem]:
    """Allocate one payment type. Positions can draw on one year, refunds on every year (#1439)."""
    zero = Decimal("0.00")
    lots = []
    claims = []
    annual_only: dict[int | None, Decimal] = {}
    shared_surplus: dict[int | None, Decimal] = {}
    restricted_sources: set[int] = set()
    for index, item in enumerate(items):
        if item.is_credit:
            # Assigned receipts without a charge are available for annual lease
            # set-off, but never constitute surplus for paying a refund.
            restricted = item.period_year is not None and item.soll <= zero
            if restricted:
                if not annual:
                    continue
                restricted_sources.add(index)
            available = annual_only if restricted else shared_surplus
            for day, amount in _surplus_lots(item):
                year = item.period_year if item.period_year is not None else day.year if day else None
                lots.append(_Lot(day, year, index, amount))
                available[year] = available.get(year, zero) + amount
        elif (item.is_arrears and item.is_due and due_day(item) is not None
              and (annual or item.period_year is None)):
            claims.append(index)

    # Fix the oldest-first shares. Reserving annual-only money first minimizes
    # the shared money each position needs, leaving as much as possible for
    # refunds. Refunds consume the shared total without committing to a year.
    # Stable ties preserve the recording order of levies due on one day.
    claims.sort(key=lambda i: (due_day(items[i]), items[i].period_year is None,
                               items[i].period_year or 0, items[i].period_month or 0))
    shared_slack = sum(shared_surplus.values(), zero)
    required_shared: dict[int, Decimal] = {}
    shares = {}
    for index in claims:
        item = items[index]
        year = item.period_year
        if year is None:
            paid = min(item.open_amount, shared_slack)
            shared_slack -= paid
        else:
            restricted_paid = min(item.open_amount, annual_only.get(year, zero))
            annual_only[year] = annual_only.get(year, zero) - restricted_paid
            shared_paid = min(item.open_amount - restricted_paid, shared_slack, shared_surplus.get(year, zero))
            if shared_paid:
                required_shared[year] = required_shared.get(year, zero) + shared_paid
                shared_surplus[year] -= shared_paid
            shared_slack -= shared_paid
            paid = restricted_paid + shared_paid
        shares[index] = paid

    # Choose the oldest feasible lots without changing any share. Refunds can
    # use a year's shared surplus beyond its required annual payments. Annual
    # positions may use their required shared money plus the uncommitted global
    # slack, even when restricted money could have paid them instead.
    # The queues reference the same lots. The statement's row order breaks ties.
    all_lots: deque[_Lot] = deque()
    by_year: dict[int, deque[_Lot]] = {}
    for lot in sorted(lots, key=lambda lot: (lot.day or date.min, lot.source)):
        if lot.source not in restricted_sources:
            all_lots.append(lot)
        if annual and lot.year is not None:
            by_year.setdefault(lot.year, deque()).append(lot)

    moved = [zero] * len(items)
    changes = [dict(item.payment_changes) for item in items]
    for index, need in shares.items():
        if not need:
            continue
        year = items[index].period_year
        pool = all_lots if year is None else by_year[year]
        while need:
            lot = pool[0]
            take = min(need, lot.left)
            if year is None:
                take = min(take, shared_surplus[lot.year])
                shared_surplus[lot.year] -= take
            elif lot.source not in restricted_sources:
                required = required_shared.get(year, zero)
                take = min(take, required + shared_slack)
                required_shared[year] = max(required - take, zero)
                extra = max(take - required, zero)
                shared_surplus[year] -= extra
                shared_slack -= extra
            if not take:
                pool.popleft()
                continue
            lot.left -= take
            need -= take
            for row, delta in ((index, take), (lot.source, -take)):
                moved[row] += delta
                if lot.day is not None:
                    changes[row][lot.day] = changes[row].get(lot.day, zero) + delta

    for index, delta in enumerate(moved):
        if delta:
            item = items[index]
            items[index] = replace(item, ist=item.ist + delta, open_amount=item.open_amount - delta,
                                   payment_changes=tuple(sorted((d, a) for d, a in changes[index].items() if a)))
    return items


def _allocated(charges, payments, as_of, set_off_surplus):
    """The allocation of the notice (#1439) with every item's dated payments: the principal and which money pays it."""
    result = account_statement(charges, payments, as_of=as_of, include_payment_dates=True)
    groups: dict[str, list[OpenItem]] = {}
    for item in result.open_items:
        group = groups.setdefault(item.payment_type, [])
        if item.period_year is None:
            group.extend(_split_yearless(item, as_of))
        else:
            group.append(item)
    items = []
    for kind, group in groups.items():
        items.extend(_allocate_type(group, set_off_surplus and kind in TENANT_SOLL_TYPES))
    return result, items


def _cover_key(item):
    return item.payment_type, item.period_year, item.period_month, item.due_date, item.special_levy_id


def _bearing(item, day):
    """What an item of one state bears on `day`: its open amount plus the cover it receives only after that day."""
    if item is None:
        return Decimal("0.00")
    return item.open_amount + sum((amount for when, amount in item.payment_changes if when > day), Decimal("0.00"))


def _cover_history(charges, payments, as_of, set_off_surplus, items):
    """Date the cover of the claims of a type with a refund by the take-backs (#1501).

    Every booked receipt counts in every state, as in the notice; an assigned outgoing payment counts from its value
    date. The allocation of the notice is repeated once per such value date up to the reference date (`switches`), so a
    claim bears on each day what the state of that day leaves it, through its own dated payments and the dated money
    that state gives it. Principal and identity stay those of `items`; only the dated changes are replaced.
    """
    kinds = {item.payment_type for item in account_statement(charges, payments, as_of=as_of).open_items
             if item.period_year is None and any(net < 0 and day <= as_of for day, net in item.payment_changes)}
    history = {index for index, p in enumerate(payments) if p.period_year is not None and p.direction == "OUT"
               and p.value_date is not None and p.is_booked and not p.is_reversed and not p.is_reversal}
    if not history or not any(item.payment_type in kinds and item.is_arrears and (due := due_day(item)) is not None
                              and due < as_of for item in items):
        return items
    switches = sorted({payments[index].value_date for index in history if payments[index].value_date <= as_of})

    def state(upto):
        kept = [p for index, p in enumerate(payments)
                if index not in history or (upto is not None and p.value_date <= upto)]
        return {_cover_key(item): item for item in _allocated(charges, kept, as_of, set_off_surplus)[1]
                if item.payment_type in kinds}

    states = [state(None)] + [state(upto) for upto in switches]

    def bearing(key, day):
        index = sum(1 for upto in switches if upto <= day)
        return _bearing(states[index].get(key), day)

    dated = []
    zero = Decimal("0.00")
    for item in items:
        due = due_day(item)
        if item.payment_type not in kinds or due is None or due >= as_of:
            dated.append(item)
            continue
        key = _cover_key(item)
        first = due + timedelta(days=1)
        days = {when for each in states if (other := each.get(key)) is not None for when, _ in other.payment_changes}
        days |= set(switches) | {first} | {when for when, _ in item.payment_changes}

        def gap(day):  # what the history bears beyond what the notice's own dated payments bear
            return bearing(key, day) - _bearing(item, day)

        merged = dict(item.payment_changes)
        if start := gap(first):  # the cover the history adds or takes on the due date, so the corrections sum to zero
            merged[due] = merged.get(due, zero) - start
        for day in sorted(day for day in days if first < day <= as_of):
            delta = gap(day - timedelta(days=1)) - gap(day)
            if delta:
                merged[day] = merged.get(day, zero) + delta
        if after := gap(as_of):
            merged[as_of + timedelta(days=1)] = merged.get(as_of + timedelta(days=1), zero) + after
        changes = sorted((day, amount) for day, amount in merged.items() if amount)
        if changes == sorted(item.payment_changes):
            dated.append(item)
            continue
        dated.append(replace(item, payment_changes=tuple(changes)))
    return dated


def dunning_account(
    charges: list[ExpectedCharge], payments: list[PaymentInput], *, as_of: date,
    set_off_surplus: bool = False, include_payment_dates: bool = False,
) -> MietkontoResult:
    """Allocate the entire lease across scopes, or one unit's debtor group, before selecting a period."""
    if not any(p.period_year is None and p.direction == "OUT" and p.is_booked
               and not p.is_reversed and not p.is_reversal for p in payments):
        result = account_statement(charges, payments, as_of=as_of, set_off_surplus=set_off_surplus,
                                   include_payment_dates=include_payment_dates)
        return replace(result, open_items=tuple(_dunning_positions(result.open_items)))

    result, allocated = _allocated(charges, payments, as_of, set_off_surplus)
    if include_payment_dates:
        allocated = _cover_history(charges, payments, as_of, set_off_surplus, allocated)
    items = []
    for item in allocated:
        if not include_payment_dates and item.period_year is not None:
            item = replace(item, payment_changes=())
        items.append(item)
    due_balance = sum((item.open_amount for item in items if item.is_due), Decimal("0.00"))
    return replace(result, open_items=tuple(items), due_balance=due_balance,
                   not_yet_due_balance=result.balance - due_balance)


def select_dunning_period(result: MietkontoResult, period: tuple[date, date]) -> MietkontoResult:
    """Select already allocated positions by due date; never change a position's principal.

    Keep settled dated claims for draft rechecks and undated claims for the structured refusal. Totals
    describe the selected rows of the dunning account, which need not equal the ordinary statement.
    """
    items = tuple(item for item in result.open_items if (
        period[0] <= day <= period[1] if (day := due_day(item)) is not None else item.open_amount > 0))
    soll = sum((item.soll for item in items), Decimal("0.00"))
    ist = sum((item.ist for item in items), Decimal("0.00"))
    due_balance = sum((item.open_amount for item in items if item.is_due), Decimal("0.00"))
    return replace(result, open_items=items, soll_total=soll, ist_total=ist, balance=soll - ist,
                   due_balance=due_balance, not_yet_due_balance=soll - ist - due_balance)


def find_overdue_items(
    open_items: list[OpenItem],
    reference_date: date,
    grace_days: int = DEFAULT_GRACE_DAYS,
) -> list[OverdueItem]:
    """Filter open items to those that are overdue as of reference_date.

    An item is overdue if:
      - open_amount > 0 (arrears, not credit/balanced)
      - its due date (`due_day`) + grace_days < reference_date

    A booking without a year is one item per value date (`dated_positions`), due on that day. A claim whose due
    date is unknown (money booked without a year and without a value date) raises `UnknownDueDate`.

    Returns items sorted by (period_year, period_month, payment_type).
    """
    overdue: list[OverdueItem] = []
    undated: list[OpenItem] = []
    for item in _dunning_positions(open_items):
        open_amount = open_principal(item.soll, item.ist)
        if open_amount <= Decimal("0"):
            continue
        item_due = due_day(item)
        if item_due is None:
            undated.append(item)
            continue
        deadline = item_due + timedelta(days=grace_days)
        if reference_date > deadline:
            overdue.append(OverdueItem(
                period_year=item.period_year,
                period_month=item.period_month,
                payment_type=item.payment_type,
                soll=_money(item.soll),
                ist=_money(item.ist),
                open_amount=open_amount,
                due_date=item.due_date,
                payment_changes=item.payment_changes,
                combined_advance=item.combined_advance,
                special_levy_id=item.special_levy_id,
            ))
    overdue.sort(key=lambda x: (x.period_year or 0, x.period_month or 0, x.payment_type))
    if undated:
        raise UnknownDueDate(undated, overdue)
    return overdue


# ---------------------------------------------------------------------------
# Escalation level
# ---------------------------------------------------------------------------

def next_dunning_level(existing_notice_count: int) -> int:
    """Compute the next dunning level from how often the most-demanded item was demanded.

    existing_notice_count is the number of already-issued notices that contain the
    item of the new notice that was demanded most often (the level counts per item;
    the whole notice takes the highest one). 0 when none of its items was demanded.
    Level 1 (Zahlungserinnerung) -> Level 2 (Mahnung) -> Level 3 (letzte Mahnung).
    Capped at MAX_LEVEL; further calls still return MAX_LEVEL (the service
    may decide whether to proceed or escalate to legal).
    """
    next_level = existing_notice_count + 1
    return min(next_level, MAX_LEVEL)


# ---------------------------------------------------------------------------
# Fee calculation
# ---------------------------------------------------------------------------

def dunning_fee(level: int, custom_fees: dict[int, Decimal] | None = None) -> Decimal:
    """Return the dunning fee for a given level.

    [section 18/fachlich] Uses organization defaults unless custom fees are supplied.
    """
    fees = custom_fees if custom_fees is not None else DEFAULT_FEES
    return _money(fees.get(level, Decimal("0.00")))


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def assemble_dunning(
    overdue_items: list[OverdueItem],
    existing_notice_count: int,
    issue_date: date,
    due_days: int = DEFAULT_DUE_DAYS,
    custom_fees: dict[int, Decimal] | None = None,
    override_level: int | None = None,
    override_fee: Decimal | None = None,
    rate_periods: tuple[tuple[date, Decimal], ...] | None = None,
    premium: int = STANDARD_PREMIUM,
    premium_rule: str | None = None,
) -> DunningInput | None:
    """Assemble a dunning notice from overdue items.

    Returns None if there are no overdue items (nothing to dun).

    The level is derived from existing_notice_count (how often the most-demanded
    item was already demanded, see next_dunning_level) unless override_level is
    given. The fee is derived from the level unless override_fee is given.
    """
    if not overdue_items:
        return None

    level = override_level if override_level is not None else next_dunning_level(existing_notice_count)
    fee = _money(override_fee) if override_fee is not None else dunning_fee(level, custom_fees)
    with localcontext() as ctx:
        ctx.prec = 50
        principal = _money(sum((_money(it.open_amount) for it in overdue_items), Decimal("0")))
        interest = Decimal("0.00")
        snapshot = None
        if rate_periods is not None:
            rates = dict(rate_periods)
            rows = [_interest_item(item, issue_date, rates, premium) for item in overdue_items]
            interest = _money(sum((Decimal(row["interest"]) for row in rows), Decimal("0")))
            snapshot = {"premium": premium, **({"premium_rule": premium_rule} if premium_rule else {}),
                        "reference_date": issue_date.isoformat(), "items": rows}
        total = _money(principal + fee + interest)
    due_date = issue_date + timedelta(days=due_days)

    return DunningInput(
        level=level,
        issue_date=issue_date,
        due_date=due_date,
        principal_amount=principal,
        fee_amount=fee,
        total_amount=total,
        overdue_items=tuple(overdue_items),
        interest_amount=interest,
        interest_snapshot=snapshot,
    )


def _half_year(day: date) -> date:
    return date(day.year, 1 if day.month < 7 else 7, 1)


def _interest_item(
    item: OverdueItem, issue_date: date, rates: dict[date, Decimal], premium: int,
) -> dict:
    due = due_day(item)
    if due is None:
        raise UnknownDueDate([item])
    first_day = due.toordinal() + 1
    through = issue_date.toordinal() + 1
    after_due = [(day, amount) for day, amount in item.payment_changes if day > due]
    changes = {day.toordinal(): amount for day, amount in after_due if day <= issue_date}
    balance = item.open_amount + sum((amount for _, amount in after_due), Decimal("0"))
    balance -= changes.get(first_day, Decimal("0"))
    boundaries = set(changes) - {first_day}
    half_year = _half_year(due)
    while half_year.toordinal() < through:
        if half_year.toordinal() > first_day:
            boundaries.add(half_year.toordinal())
        if half_year == date(9999, 7, 1):
            break
        half_year = date(half_year.year, 7, 1) if half_year.month == 1 else date(half_year.year + 1, 1, 1)

    spans: list[tuple[int, int, Decimal, Decimal]] = []
    start = first_day
    for end in sorted(boundaries | {through}):
        if end > start and balance > 0:
            valid_from = _half_year(date.fromordinal(start))
            base = rates.get(valid_from)
            if base is None:
                raise MissingBaseInterestRate(valid_from)
            if spans and start not in changes and spans[-1][1:] == (start, balance, base):
                spans[-1] = (spans[-1][0], end, balance, base)
            else:
                spans.append((start, end, balance, base))
        balance -= changes.get(end, Decimal("0"))
        start = end

    segments = []
    accrued = Decimal("0")
    # Round the item once. Differences between rounded running totals let
    # the displayed segment amounts add up exactly to the frozen item amount.
    for start, end, principal, base in spans:
        annual = base + premium
        days = end - start
        previous = round_money(accrued)
        accrued += principal * annual * days / 36500
        segments.append({
            "start": date.fromordinal(start).isoformat(),
            "end": date.fromordinal(end - 1).isoformat(),
            "days": days,
            "principal": str(_money(principal)),
            "base_interest_rate": str(base),
            "annual_rate": str(annual),
            "interest": str(round_money(accrued) - previous),
        })
    return {
        "payment_type": item.payment_type,
        **({"combined_advance": True} if item.combined_advance else {}),
        # The table of the interest names the item by this year and its due date: a booking without a year keeps the 0 it always had
        # there (the key of the item in the notice is the one that tells the rules apart).
        "period_year": item.period_year or 0, "period_month": item.period_month,
        "due_date": due.isoformat(),
        "interest_start": date.fromordinal(first_day).isoformat() if first_day < through else None,
        "days": sum(row["days"] for row in segments),
        "principal": str(_money(item.open_amount)), "interest": str(_money(accrued)),
        "segments": segments,
    }
