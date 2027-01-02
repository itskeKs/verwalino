#!/usr/bin/env python3
"""Reference model of the amended allocation rule for WEG unit receipts without a period (#1180, round 4 design).

Stdlib only, deterministic (fixed seeds), Python 3.9 or later. `python3 model1180.py` runs the property checks (i)-(viii)
on seeded random ledgers and the worked ledgers of design1180.md, prints a pass/fail summary and exits with 0 only when
everything passed. The build copies this file to backend/tests/engine/model1180.py and uses it as the oracle of an engine
test: the same ledger in, the same items out (per item: open amount at D and dated changes, hence interest).

Words: HG = HAUSGELD_VORSCHUSS, SZ = SONDERZAHLUNG. A claim is an instalment or levy of the claims basis C(u); a share is
the unit share of a booked owner payment; a refund is the share of an OUT payment without a year (due on its value date).

The rule (design1180.md section 2):
  R1 split. Payments with both period fields (and their Stornos): main's credit_to_units run on those payments alone.
     Other payments: main's step 3, in walk order; the open-levy weight subtracts the payer's earlier SONDERZAHLUNG credits
     on the unit that name a levy claim: a credit of a payment with a period whose key (main's) is the month of one of his
     levies there, and of a payment without one the part that R3 put on a levy claim. Credits that name no claim
     (leftovers, a month without a levy) and refunds without a year are not subtracted (acceptance box 4).
  R2 money with a period stays on its key and counts first, whatever its value date.
  R3 walk: shares without a period, in walk order, pay the claims their payer owes, due by the value date, oldest first.
  R4 refunds of the state in walk order: the assigned surplus of the refund's group and type of C(u) (counted only,
     never moved), then free money (R3 leftovers), then used money (parts R3 put on claims); each of the refund's type
     and debtors, own group first, earliest value date first.
  R5 the shares minus what R4 took walk again as in R3; what is left is a credit of the payer's group on its value date.
  R6 history: A(p) = R3..R5 in the state of point p. Points: the value dates of OUT rows with a period (phase 0) and of
     refunds valued by D (phase 1). State (day, phase): OUT rows with a period valued by day; refunds valued before day,
     and on day in phase 1. A share is placed on its value date as the state of that day places it (the latest point
     at or before (value, 1)) and moves at every later point to where that point's state places it. A move onto or off
     a claim is dated f+1 at a refund point f (the refund bears interest from f+1) and e at an OUT point e. Money that
     reaches a repayment or a credit is dated on the point's day. Money that leaves one is dated on the point's day as
     far as money reaches the same row without a year at that point (or a refund of that row falls on that day); the
     rest leaves with the dates it entered, latest first, so no row without a year is ever negative except a refund.
     Principal at D is the last point's state; OUT rows with a period after D count, as their rows do in every reader.
  Readers: the dunning reader and the account statement, transcribed (reader_items); a reader that does not carry a
     charge sees its key as a credit without a charge (the 21 December note), so it shows a refund that the surplus of
     that key covers as open, as on main.
"""

from __future__ import annotations

import random
import sys
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Optional

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
HG, SZ = "HG", "SZ"
KIND_HG, KIND_LEVY = "HAUSGELD", "LEVY"
RATE = Decimal(
    "6.27"
)  # base rate 1.27 + 5 points; one rate for every span of the checks
ONE_DAY = timedelta(days=1)


def money(x) -> Decimal:
    return Decimal(x).quantize(CENT)


# ----------------------------------------------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class Holding:
    unit: str
    owner: str
    start: date
    end: Optional[date] = None  # inclusive
    share: Decimal = Decimal(100)  # the owner's share of the unit's Soll in percent


@dataclass(frozen=True)
class Claim:
    unit: str
    kind: str  # HG | SZ
    year: int
    month: int
    due: date
    amount: Decimal

    @property
    def order(self):
        return (self.due, 0 if self.kind == HG else 1, self.year, self.month)

    @property
    def key(self):
        return (self.year, self.month, self.kind)


@dataclass(frozen=True)
class Payment:
    pid: str
    payer: str
    ptype: str  # HG | SZ
    direction: str  # IN | OUT
    amount: Decimal
    value: date
    booked: int = 0
    year: Optional[int] = None
    month: Optional[int] = None
    unit: Optional[str] = None
    reverses: Optional[str] = None

    @property
    def signed(self):
        return self.amount if self.direction == "IN" else -self.amount

    @property
    def pinned(self):
        return self.year is not None and self.month is not None

    @property
    def walk(self):
        return (self.value, self.booked, self.pid)


@dataclass
class Ledger:
    holdings: list
    mea: dict
    claims: list
    payments: list

    def own_soll(self):
        rows = []
        for c in self.claims:
            for h in self.holdings:
                if (
                    h.unit == c.unit
                    and h.start <= c.due
                    and (h.end is None or c.due <= h.end)
                ):
                    rows.append(
                        (
                            h.owner,
                            c.unit,
                            KIND_LEVY if c.kind == SZ else KIND_HG,
                            c.year,
                            c.month,
                            c.due,
                            c.amount * h.share / 100,
                        )
                    )
        return rows


def merged_claims(claims):
    """Claims with identical unit, key and due date are one claim (the account merges them)."""
    out = {}
    for c in claims:
        k = (c.unit, c.kind, c.year, c.month, c.due)
        out[k] = replace(c, amount=out[k].amount + c.amount) if k in out else c
    return list(out.values())


# ----------------------------------------------------------------------------------------------------------- helpers
def distribute(total: Decimal, weights: list) -> list:
    """`rounding.distribute_amount` on Decimal weights (its Decimal path, default context): floors, then the spare cents by
    largest remainder, then the larger exact share, then input order."""
    total = total.quantize(CENT)
    if len(weights) == 1:
        return [total]
    weight_sum = Decimal(0)
    for w in weights:
        weight_sum += w
    exact = [total * w / weight_sum for w in weights]
    floors = [x.quantize(CENT, rounding=ROUND_FLOOR) for x in exact]
    k = int(((total - sum(floors, Decimal(0))) / CENT).quantize(Decimal(1)))
    frac = [exact[i] - floors[i] for i in range(len(weights))]
    order = sorted(range(len(weights)), key=lambda i: (frac[i], exact[i]), reverse=True)
    out = list(floors)
    for i in order[:k]:
        out[i] = out[i] + CENT
    return out


def holders(holdings, day):
    return frozenset(
        h.owner for h in holdings if h.start <= day and (h.end is None or day <= h.end)
    )


def group_of_payer(holdings, payer, day):
    """`unit_account._group_of_payer` over the holdings of one unit."""
    here = holders(holdings, day)
    if payer in here:
        return here
    mine = [h for h in holdings if h.owner == payer]
    ended = [h.end for h in mine if h.end is not None and h.end < day]
    if ended:
        return holders(holdings, max(ended))
    started = [h.start for h in mine if h.start > day]
    return holders(holdings, min(started)) if started else frozenset({payer})


def held_on(holdings, owner, day):
    return [
        h.unit
        for h in holdings
        if h.owner == owner and h.start <= day and (h.end is None or day <= h.end)
    ]


def held_around(holdings, owner, day):
    units = held_on(holdings, owner, day)
    if units:
        return units
    mine = [h for h in holdings if h.owner == owner]
    ended = [h.end for h in mine if h.end is not None and h.end < day]
    if ended:
        return held_on(holdings, owner, max(ended))
    started = [h.start for h in mine if h.start > day]
    return held_on(holdings, owner, min(started)) if started else []


class MeaMissing(ValueError):
    pass


def _soll_index(own_soll):
    own = defaultdict(list)
    for row in own_soll:
        own[(row[0], row[1])].append(row)
    units_of = defaultdict(set)
    for owner, unit in own:
        units_of[owner].add(unit)
    return own, units_of


def _soll_in_month(own, units_of, payer, kind, year, month):
    weights = {}
    for unit in units_of.get(payer, ()):
        amount = sum(
            (
                r[6]
                for r in own[payer, unit]
                if r[2] == kind
                and (
                    (r[5].year, r[5].month) == (year, month)
                    if kind == KIND_LEVY
                    else (r[3], r[4]) == (year, month)
                )
            ),
            ZERO,
        )
        if amount > 0:
            weights[unit] = amount
    return weights


def _by_mea(ledger, p):
    us = sorted(set(held_around(ledger.holdings, p.payer, p.value)))
    if len(us) <= 1:
        return {u: Decimal(1) for u in us}
    weights = {u: ledger.mea.get(u) or ZERO for u in us}
    if any(w <= 0 for w in weights.values()):
        raise MeaMissing()
    return weights


# ----------------------------------------------------------------------------------------------- main's split (R1)
def main_credit_to_units(ledger, payments):
    """origin/main `credit_to_units` (9e75e662) transcribed. Returns {pid: [(unit, signed amount, levy_claim)]}."""
    own, units_of = _soll_index(ledger.own_soll())
    reversed_ids = {p.reverses for p in payments if p.reverses is not None}
    ordered = sorted(payments, key=lambda p: p.walk)
    credits, credited = {}, {}

    def open_levy(p):
        weights, claims = {}, {}
        for unit in units_of.get(p.payer, ()):
            paid = credited.get((p.payer, unit), {})
            due = {}
            for r in own[p.payer, unit]:
                if r[2] == KIND_LEVY and r[5] <= p.value:
                    c = (r[5].year, r[5].month)
                    due[c] = due.get(c, ZERO) + r[6]
            still = sum(due.values(), ZERO) - sum(paid.values(), ZERO)
            if still > 0:
                weights[unit] = still
                open_claims = [c for c, a in due.items() if a > paid.get(c, ZERO)]
                claims[unit] = open_claims[0] if len(open_claims) == 1 else None
        return weights, claims

    for p in ordered:
        if p.reverses is not None:
            continue
        if p.unit is not None:
            placed = [(p.unit, p.signed, None)]
        else:
            month = (p.year, p.month) if p.pinned else (p.value.year, p.value.month)
            weights = _soll_in_month(
                own, units_of, p.payer, KIND_LEVY if p.ptype == SZ else KIND_HG, *month
            )
            claims = {}
            if not weights and p.ptype == SZ:
                weights, claims = open_levy(p)
            weights = weights or _by_mea(ledger, p)
            us = sorted(weights)
            placed = (
                [
                    (u, a, claims.get(u))
                    for u, a in zip(us, distribute(p.signed, [weights[u] for u in us]))
                    if a != ZERO
                ]
                if weights
                else []
            )
        credits[p.pid] = placed
        if p.ptype == SZ and p.pid not in reversed_ids:
            for unit, amount, lc in placed:
                by_key = credited.setdefault((p.payer, unit), {})
                key = lc or (p.year, p.month)
                by_key[key] = by_key.get(key, ZERO) + amount
    for p in ordered:
        if p.reverses is not None:
            credits[p.pid] = [(u, -a, lc) for u, a, lc in credits[p.reverses]]
    return {p.pid: credits[p.pid] for p in payments}


# ------------------------------------------------------------------------------------------------ claims basis, walk
def needs_allocation(p):
    return (
        p.reverses is None
        and p.direction == "IN"
        and p.ptype in (HG, SZ)
        and not p.pinned
    )


def is_refund(p):
    return (
        p.reverses is None
        and p.direction == "OUT"
        and p.ptype in (HG, SZ)
        and p.year is None
    )


@dataclass
class Basis:
    unit: str
    holdings: list
    claims: list  # merged, sorted by order
    debtors: dict  # claim -> frozenset (empty: unknown debtors)
    pinned: list  # [(pid, payer, key, signed, value, group or None)]

    def key_claims(self, group, key):
        return sorted(
            (c for c in self.claims if c.key == key and self.debtors[c] == group),
            key=lambda c: c.due,
        )


def make_basis(unit, ledger, pinned_rows):
    holdings = [h for h in ledger.holdings if h.unit == unit]
    claims = sorted(
        merged_claims(c for c in ledger.claims if c.unit == unit), key=lambda c: c.order
    )
    debtors = {c: holders(holdings, c.due) for c in claims}
    rows = []
    for pid, payer, key, signed, value in pinned_rows:
        group = None
        for c in sorted(
            claims, key=lambda c: c.due
        ):  # engine: the earliest due claim of the key the payer owes
            if c.key == key and payer in debtors[c]:
                group = debtors[c]
                break
        rows.append((pid, payer, key, signed, value, group))
    return Basis(unit, holdings, claims, debtors, rows)


def split_key_oldest_first(claims, total):
    """`account_statement`: a key's money goes to its claims oldest due first, the last one takes the rest."""
    out, rem = [], total
    for i, c in enumerate(claims):
        paid = rem if i == len(claims) - 1 else min(rem, c.amount)
        rem -= paid
        out.append(paid)
    return out


def pinned_cover(basis, *, out_until=None, in_until=None):
    """Per claim what money with a period covers: IN rows valued <= in_until (None: all), OUT rows valued <= out_until
    (None: all), per (group, key) oldest due first."""
    net = defaultdict(lambda: ZERO)
    for pid, payer, key, signed, value, group in basis.pinned:
        if group is None:
            continue
        if signed > 0 and in_until is not None and value > in_until:
            continue
        if signed < 0 and out_until is not None and value > out_until:
            continue
        net[(group, key)] += signed
    cover = {}
    for (group, key), total in net.items():
        cs = basis.key_claims(group, key)
        for c, paid in zip(cs, split_key_oldest_first(cs, total)):
            cover[c] = paid
    return cover


def surplus_of(basis, cover):
    """Assigned surplus per (group, type) of C(u): what the last claim of a (group, key) holds above its amount."""
    out = defaultdict(lambda: ZERO)
    seen = set()
    for c in basis.claims:
        g = basis.debtors[c]
        if not g or (g, c.key) in seen:
            continue
        seen.add((g, c.key))
        last = basis.key_claims(g, c.key)[-1]
        over = cover.get(last, ZERO) - last.amount
        if over > 0:
            out[(g, c.kind)] += over
    return out


@dataclass
class Share:
    pid: str
    payer: str
    ptype: str
    amount: Decimal
    value: date
    rank: int
    group: frozenset  # the payer's group on the value date (where a leftover sits)


@dataclass
class Refund:
    pid: str
    payee: str
    ptype: str
    amount: Decimal
    value: date
    rank: int
    group: frozenset  # its debtors: the payee's group on the value date


class Walk:
    """R3/R5: claims oldest first; a share pays claims its payer owes, due by its value date, up to their room."""

    def __init__(self, basis, rooms):
        self.basis = basis
        self.room = dict(rooms)

    def allocate(self, payer, value, amount):
        parts, left = [], amount
        for c in self.basis.claims:
            if not left or c.due > value:
                break
            if payer not in self.basis.debtors[c] or self.room[c] <= 0:
                continue
            take = min(left, self.room[c])
            self.room[c] -= take
            left -= take
            parts.append((c, take))
        return parts, left


def rooms_of(basis, cover):
    return {c: c.amount - cover.get(c, ZERO) for c in basis.claims}


# ------------------------------------------------------------------------------------------------------- R1 + R3
@dataclass
class Split:
    shares: dict  # pid -> [(unit, signed, levy_claim)]
    bases: dict  # unit -> Basis (C(u) and money with a period)


def credit_to_units(ledger: Ledger) -> Split:
    pays = ledger.payments
    by_id = {p.pid: p for p in pays}
    reversed_ids = {p.reverses for p in pays if p.reverses is not None}

    def original(p):
        return by_id[p.reverses] if p.reverses is not None else p

    pinned_pays = [p for p in pays if original(p).pinned]
    shares = dict(main_credit_to_units(ledger, pinned_pays))
    pinned_rows = defaultdict(list)
    for p in pinned_pays:
        if p.reverses is not None or p.pid in reversed_ids:
            continue
        for unit, amount, lc in shares[p.pid]:
            key = (lc[0], lc[1], p.ptype) if lc else (p.year, p.month, p.ptype)
            pinned_rows[unit].append((p.pid, p.payer, key, amount, p.value))
    units = sorted(
        {c.unit for c in ledger.claims}
        | {h.unit for h in ledger.holdings}
        | {p.unit for p in pays if p.unit}
    )
    bases = {u: make_basis(u, ledger, pinned_rows[u]) for u in units}
    walks = {u: Walk(b, rooms_of(b, pinned_cover(b))) for u, b in bases.items()}

    own, units_of = _soll_index(ledger.own_soll())
    pool = defaultdict(
        lambda: ZERO
    )  # (payer, unit): his earlier SZ credits that count under a levy
    levy_months = defaultdict(
        set
    )  # (payer, unit): the months of his own levies there, as main keys a levy claim
    for (owner, unit), rows in own.items():
        levy_months[(owner, unit)] |= {
            (r[5].year, r[5].month) for r in rows if r[2] == KIND_LEVY
        }

    def open_levy(p):
        weights = {}
        for unit in units_of.get(p.payer, ()):
            due = sum(
                (
                    r[6]
                    for r in own[p.payer, unit]
                    if r[2] == KIND_LEVY and r[5] <= p.value
                ),
                ZERO,
            )
            still = due - pool[(p.payer, unit)]
            if still > 0:
                weights[unit] = still
        return weights

    for p in sorted(pays, key=lambda p: p.walk):
        if p.reverses is not None:
            continue
        if p.pinned:
            if p.ptype == SZ and p.pid not in reversed_ids:
                for unit, amount, lc in shares[p.pid]:
                    if (lc or (p.year, p.month)) in levy_months[
                        (p.payer, unit)
                    ]:  # it names a levy claim (box 4)
                        pool[(p.payer, unit)] += amount
            continue
        if p.unit is not None:
            placed = [(p.unit, p.signed, None)]
        else:
            weights = _soll_in_month(
                own,
                units_of,
                p.payer,
                KIND_LEVY if p.ptype == SZ else KIND_HG,
                p.value.year,
                p.value.month,
            )
            if not weights and p.ptype == SZ:
                weights = open_levy(p)
            weights = weights or _by_mea(ledger, p)
            us = sorted(weights)
            placed = (
                [
                    (u, a, None)
                    for u, a in zip(us, distribute(p.signed, [weights[u] for u in us]))
                    if a != ZERO
                ]
                if weights
                else []
            )
        shares[p.pid] = placed
        if needs_allocation(p) and p.pid not in reversed_ids:
            for unit, amount, _ in placed:
                used, _ = walks[unit].allocate(p.payer, p.value, amount)
                if p.ptype == SZ:
                    pool[(p.payer, unit)] += sum(
                        (a for c, a in used if c.kind == SZ), ZERO
                    )
    for p in pays:
        if p.reverses is not None:
            shares[p.pid] = [(u, -a, lc) for u, a, lc in shares[p.reverses]]
    return Split(shares, bases)


# ------------------------------------------------------------------------------------------------- R4, R5 (one state)
def allocate_state(basis, shares, refunds, rooms, surplus):
    """A(state): R3, R4 (the refunds given), R5. Returns {share pid: {target: amount}} and
    {refund pid: surplus counted}. Targets: ("c", claim), ("r", refund pid), ("f",) for the leftover."""
    walk = Walk(basis, rooms)
    first = {s.pid: walk.allocate(s.payer, s.value, s.amount) for s in shares}
    free = {s.pid: first[s.pid][1] for s in shares}
    used = {s.pid: sum((a for _, a in first[s.pid][0]), ZERO) for s in shares}
    taken = defaultdict(lambda: ZERO)
    repay = defaultdict(lambda: ZERO)  # (refund pid, share pid) -> amount
    counted = {}
    surplus = dict(surplus)
    for r in refunds:
        need = r.amount
        s_ = min(need, surplus.get((r.group, r.ptype), ZERO))
        surplus[(r.group, r.ptype)] = surplus.get((r.group, r.ptype), ZERO) - s_
        counted[r.pid] = s_
        need -= s_
        eligible = [s for s in shares if s.ptype == r.ptype and s.payer in r.group]
        order = [s for s in eligible if s.group == r.group] + [
            s for s in eligible if s.group != r.group
        ]
        for pool in (
            free,
            used,
        ):  # R4 b: free money, R4 c: used money; each earliest first, own group first
            for s in order:
                if not need:
                    break
                take = min(need, pool[s.pid])
                if take:
                    pool[s.pid] -= take
                    taken[s.pid] += take
                    repay[(r.pid, s.pid)] += take
                    need -= take
    walk = Walk(basis, rooms)
    placement = {}
    for s in shares:
        parts, left = walk.allocate(s.payer, s.value, s.amount - taken[s.pid])
        tgt = defaultdict(lambda: ZERO)
        for c, a in parts:
            tgt[("c", c)] += a
        for (rp, sp), a in repay.items():
            if sp == s.pid and a:
                tgt[("r", rp)] += a
        if left:
            tgt[("f",)] += left
        placement[s.pid] = tgt
    return {
        pid: {t: a for t, a in tgt.items() if a} for pid, tgt in placement.items()
    }, counted


# --------------------------------------------------------------------------------------------------- settle + R6
@dataclass
class Settled:
    unit: str
    as_of: date
    basis: Basis
    shares: list
    refunds: list  # every refund of the unit (also those valued after D)
    placement: dict  # share pid -> {target: amount} at D
    counted: dict  # refund pid -> surplus counted at D
    claim_rows: dict  # claim -> [(day, delta)] of money without a period
    yearless_rows: dict  # (group, type) -> [(day, delta)]: refunds valued by D, their repayments, the credits
    points: list


def unit_inputs(ledger, split, unit):
    by_rank = {
        p.pid: i for i, p in enumerate(sorted(ledger.payments, key=lambda p: p.walk))
    }
    reversed_ids = {p.reverses for p in ledger.payments if p.reverses is not None}
    basis = split.bases[unit]
    shares, refunds = [], []
    for p in sorted(ledger.payments, key=lambda p: p.walk):
        if p.reverses is not None or p.pid in reversed_ids or p.pinned:
            continue
        for u, amount, _ in split.shares.get(p.pid, ()):
            if u != unit:
                continue
            if needs_allocation(p):
                shares.append(
                    Share(
                        p.pid,
                        p.payer,
                        p.ptype,
                        amount,
                        p.value,
                        by_rank[p.pid],
                        group_of_payer(basis.holdings, p.payer, p.value),
                    )
                )
            elif is_refund(p):
                refunds.append(
                    Refund(
                        p.pid,
                        p.payer,
                        p.ptype,
                        -amount,
                        p.value,
                        by_rank[p.pid],
                        group_of_payer(basis.holdings, p.payer, p.value),
                    )
                )
    return basis, shares, refunds


def _row_of(target, share, refund_by):
    """The row without a year that holds a repayment (the refund's group and type) or a credit (the payer's group)."""
    if target[0] == "r":
        r = refund_by[target[1]]
        return (r.group, r.ptype)
    return (share.group, share.ptype)


def _target_order(item):
    t = item[0]
    if t[0] == "c":
        return (0, t[1].order, "")
    if t[0] == "r":
        return (1, (), t[1])
    return (2, (), "")


def settle(ledger: Ledger, split: Split, unit: str, as_of: date) -> Settled:
    """R4-R6 for one unit at D, from C(u) and the whole ledger (no reader's charges: one result for every reader)."""
    basis, shares, refunds = unit_inputs(ledger, split, unit)
    due_refunds = [r for r in refunds if r.value <= as_of]
    outs = sorted({row[4] for row in basis.pinned if row[3] < 0})
    points = sorted({(x, 0) for x in outs} | {(r.value, 1) for r in due_refunds})

    def state(point):
        if point is None:
            cover = pinned_cover(basis, out_until=date.min)
            active = []
        else:
            day, phase = point
            cover = pinned_cover(basis, out_until=day)
            active = [
                r
                for r in due_refunds
                if r.value < day or (phase == 1 and r.value == day)
            ]
        return allocate_state(
            basis, shares, active, rooms_of(basis, cover), surplus_of(basis, cover)
        )

    states = {None: state(None)}
    for p in points:
        states[p] = state(p)
    final, counted = states[points[-1]] if points else states[None]

    refund_by = {r.pid: r for r in refunds}
    refund_days = {((r.group, r.ptype), r.value) for r in due_refunds}
    entries = defaultdict(list)  # (share pid, target) -> [[day, amount]]
    cur = {}
    for s in shares:  # a share is placed on its value date by the state of that day
        before = [p for p in points if p <= (s.value, 1)]
        cur[s.pid] = dict(states[before[-1] if before else None][0][s.pid])
        for t, a in cur[s.pid].items():
            entries[(s.pid, t)].append([s.value, a])
    for p in points:  # and moves at every later point
        day, phase = p
        claim_day = day + ONE_DAY if phase == 1 else day
        moving = [s for s in shares if p > (s.value, 1)]
        deltas = {}
        budget = defaultdict(
            lambda: ZERO
        )  # per row without a year: what arrives there at this point
        for s in moving:
            nxt = states[p][0][s.pid]
            deltas[s.pid] = {
                t: nxt.get(t, ZERO) - cur[s.pid].get(t, ZERO)
                for t in set(nxt) | set(cur[s.pid])
            }
            for t, dl in deltas[s.pid].items():
                if dl > 0 and t[0] != "c":
                    budget[_row_of(t, s, refund_by)] += dl
            cur[s.pid] = dict(nxt)
        for s in moving:
            for t, dl in sorted(deltas[s.pid].items(), key=_target_order):
                if dl > 0:
                    entries[(s.pid, t)].append([claim_day if t[0] == "c" else day, dl])
                elif dl < 0 and t[0] == "c":
                    entries[(s.pid, t)].append([claim_day, dl])
                elif dl < 0:
                    row = _row_of(t, s, refund_by)
                    dated = (
                        -dl
                        if phase == 1 and (row, day) in refund_days
                        else min(-dl, budget[row])
                    )
                    budget[row] -= (
                        dated  # leaves on the day where the row stays at or above zero that day
                    )
                    if dated:
                        entries[(s.pid, t)].append([day, -dated])
                    need = (
                        -dl - dated
                    )  # the rest never held what leaves it: its entries shrink, latest first
                    lst = entries[(s.pid, t)]
                    while need:
                        en = max((e for e in lst if e[1] > 0), key=lambda e: e[0])
                        take = min(need, en[1])
                        en[1] -= take
                        need -= take

    claim_rows = defaultdict(list)
    yearless = defaultdict(list)
    share_by = {s.pid: s for s in shares}
    for (pid, t), lst in entries.items():
        for day, a in lst:
            if not a:
                continue
            if t[0] == "c":
                claim_rows[t[1]].append((day, a))
            else:
                yearless[_row_of(t, share_by[pid], refund_by)].append((day, a))
    for r in due_refunds:
        yearless[(r.group, r.ptype)].append((r.value, -r.amount))
    return Settled(
        unit,
        as_of,
        basis,
        shares,
        refunds,
        final,
        counted,
        dict(claim_rows),
        dict(yearless),
        points,
    )


# ------------------------------------------------------------------------------------------------------- the reader
@dataclass
class Item:
    group: frozenset
    kind: str
    year: Optional[int]
    month: Optional[int]
    due: Optional[date]
    soll: Decimal
    open: Decimal
    changes: tuple  # ((day, delta), ...)

    @property
    def refund(self):
        return self.year is None

    @property
    def ident(self):
        return (tuple(sorted(self.group)), self.kind, self.year, self.month, self.due)


def _net(changes, keep_zero=False):
    out = defaultdict(lambda: ZERO)
    for day, a in changes:
        out[day] += a
    return tuple(sorted((day, a) for day, a in out.items() if a or keep_zero))


def _account_key(dues, ist, changes):
    """`account_statement`, one key with dated Soll: per due date (due, amount, paid, paid_changes)."""
    remaining = ist
    out = []
    for index, (due, amount) in enumerate(dues):
        last = index == len(dues) - 1
        paid = remaining if last else min(remaining, amount)
        remaining -= paid
        prior = paid - sum((x for _, x in changes), ZERO) + remaining
        allocated = prior if last else min(prior, amount)
        paid_changes, rest = [], []
        for day, delta in changes:
            prior += delta
            nxt = prior if last else min(prior, amount)
            ch = nxt - allocated
            if ch:
                paid_changes.append((day, ch))
            if delta != ch:
                rest.append((day, delta - ch))
            allocated = nxt
        changes = rest
        out.append((due, amount, paid, tuple(paid_changes)))
    return out


def _surplus_lots(soll, open_amount, changes):
    """`mietkonto._surplus_lots`."""
    credit = -open_amount
    lots, paid, held = [], ZERO, ZERO
    for day, delta in sorted(changes):
        paid += delta
        change = max(paid - soll, ZERO) - held
        held += change
        if change > 0:
            lots.append([day, change])
        while change < 0 and lots:
            take = min(-change, lots[-1][1])
            lots[-1][1] -= take
            change += take
            if not lots[-1][1]:
                lots.pop()
    known = sum((a for _, a in lots), ZERO)
    if known < credit:
        lots.insert(0, [None, credit - known])
    return lots


def _allocate_type(items):
    """`dunning._allocate_type` with annual=False (a WEG unit)."""
    lots, claims = [], []
    for index, it in enumerate(items):
        if it["open"] < 0:
            if it["year"] is not None and it["soll"] <= 0:
                continue  # money with a period and no charge in this call: no money for a refund
            for day, amount in _surplus_lots(it["soll"], it["open"], it["changes"]):
                lots.append([day, index, amount])
        elif (
            it["open"] > 0
            and it["is_due"]
            and it["due"] is not None
            and it["year"] is None
        ):
            claims.append(index)
    claims.sort(key=lambda i: items[i]["due"])
    slack = sum((lot[2] for lot in lots), ZERO)
    shares = {}
    for i in claims:
        paid = min(items[i]["open"], slack)
        slack -= paid
        shares[i] = paid
    lots.sort(key=lambda lot: (lot[0] or date.min, lot[1]))
    moved = defaultdict(lambda: ZERO)
    changes = [dict(it["changes"]) for it in items]
    for i in claims:
        need = shares[i]
        while need:
            lot = lots[0]
            take = min(need, lot[2])
            if not take:
                lots.pop(0)
                continue
            lot[2] -= take
            need -= take
            for row, delta in ((i, take), (lot[1], -take)):
                moved[row] += delta
                if lot[0] is not None:
                    changes[row][lot[0]] = changes[row].get(lot[0], ZERO) + delta
    for i, delta in moved.items():
        if delta:
            it = items[i]
            it["open"] = it["open"] - delta
            it["changes"] = tuple(sorted((x, a) for x, a in changes[i].items() if a))


def reader_items(st: Settled, visible=None):
    """Date the cover using all receipts and only the assigned withdrawals through each switch (#1501)."""
    keyed = defaultdict(list)
    for pid, payer, key, signed, value, group in st.basis.pinned:
        if group is not None:
            keyed[group, key].append((value, signed))
    for c, rows in st.claim_rows.items():
        keyed[st.basis.debtors[c], c.key] += rows
    items = _read(st, visible, keyed)
    withdrawals = {day for rows in keyed.values() for day, amount in rows if amount < 0}
    kinds = {(i.group, i.kind) for i in items if i.refund and i.due <= st.as_of}
    if not withdrawals or not kinds:
        return items
    switches = sorted(d for d in withdrawals if d <= st.as_of)
    states = {}
    for upto in [date.min, *switches]:
        kept = {key: [(d, a) for d, a in rows if a >= 0 or d <= upto] for key, rows in keyed.items()}
        states[upto] = {i.ident: i for i in _read(st, visible, kept)}

    def bearing(i, day):
        return i.open + sum((a for d, a in i.changes if d > day), ZERO)

    for item in items:
        if (item.group, item.kind) not in kinds or item.due >= st.as_of:
            continue
        first = item.due + ONE_DAY
        days = {d for state in states.values() for d, _ in state[item.ident].changes}
        days.update(d for d, _ in item.changes)
        changes = list(item.changes)
        previous = ZERO
        for day in sorted({first, *switches, *days}):
            if first <= day <= st.as_of:
                other = states[max(d for d in states if d <= day)][item.ident]
                gap = bearing(other, day) - bearing(item, day)
                changes.append((item.due if day == first else day, previous - gap))
                previous = gap
        changes.append((st.as_of + ONE_DAY, previous))
        item.changes = _net(changes)
    return items


def _read(st, visible, keyed):
    """The dunning reader (`unit_account(..., for_dunning=True)` -> `dunning_account` per debtor group and type), fed with
    the rows the settlement emits. `visible`: the claims the reading call carries (None: all of C(u)). Money on a key
    whose claim the call does not carry is a credit without a charge there and takes part in nothing."""
    b = st.basis
    D = st.as_of
    vis = set(b.claims) if visible is None else set(visible) & set(b.claims)
    groups = {b.debtors[c] for c in vis if b.debtors[c]} | {
        g for g, _ in st.yearless_rows
    }
    items = []
    for group in sorted(groups, key=lambda g: sorted(g)):
        per_type = defaultdict(list)
        for kind in (
            HG,
            SZ,
        ):  # the position without a year sorts first in the statement (year 0, month 0)
            if (group, kind) not in st.yearless_rows:
                continue
            receipts = []
            for day, net in _net(st.yearless_rows[(group, kind)], keep_zero=True):
                if net > 0:
                    receipts.append((day, net))
                else:
                    per_type[kind].append(
                        dict(
                            group=group,
                            kind=kind,
                            year=None,
                            month=None,
                            due=day,
                            soll=ZERO,
                            open=-net,
                            changes=(),
                            is_due=day <= D,
                        )
                    )
            if receipts:
                amount = sum((a for _, a in receipts), ZERO)
                per_type[kind].append(
                    dict(
                        group=group,
                        kind=kind,
                        year=None,
                        month=None,
                        due=None,
                        soll=ZERO,
                        open=-amount,
                        changes=tuple(receipts),
                        is_due=True,
                    )
                )
        for key in sorted({c.key for c in vis if b.debtors[c] == group}):
            dues = defaultdict(lambda: ZERO)
            for c in b.key_claims(group, key):
                if c in vis:
                    dues[c.due] += c.amount
            changes = list(_net(keyed.get((group, key), [])))
            ist = sum((a for _, a in changes), ZERO)
            for due, amount, paid, pch in _account_key(
                sorted(dues.items()), ist, changes
            ):
                per_type[key[2]].append(
                    dict(
                        group=group,
                        kind=key[2],
                        year=key[0],
                        month=key[1],
                        due=due,
                        soll=amount,
                        open=money(amount - paid),
                        changes=pch,
                        is_due=due <= D,
                    )
                )
        for kind, lst in per_type.items():
            _allocate_type(lst)
            for it in lst:
                if it["due"] is None and it["year"] is None:
                    continue  # the credit row without a year is no item of a notice
                items.append(
                    Item(
                        it["group"],
                        it["kind"],
                        it["year"],
                        it["month"],
                        it["due"],
                        it["soll"],
                        it["open"],
                        it["changes"],
                    )
                )
    for c in b.claims:  # a claim in an ownership gap: no debtors, nobody pays it
        if not b.debtors[c] and c in vis:
            items.append(
                Item(
                    frozenset(), c.kind, c.year, c.month, c.due, c.amount, c.amount, ()
                )
            )
    return items


# ------------------------------------------------------------------------------------------------------- interest
def interest(item: Item, through: date) -> Decimal:
    """`dunning._interest_item` with one rate, unrounded."""
    if item.due is None:
        return Decimal(0)
    first = item.due.toordinal() + 1
    end = through.toordinal() + 1
    after = [(x, a) for x, a in item.changes if x > item.due]
    changes = {x.toordinal(): a for x, a in after if x <= through}
    balance = item.open + sum((a for _, a in after), ZERO)
    balance -= changes.get(first, ZERO)
    start = first
    acc = Decimal(0)
    for b_ in sorted((set(changes) - {first}) | {end}):
        if b_ > start and balance > 0:
            acc += balance * RATE * (b_ - start) / 36500
        balance -= changes.get(b_, ZERO)
        start = b_
    return acc


def notice_interest(items, D):
    """The interest of a notice at D: every item with an open amount, due by D."""
    return sum(
        (
            interest(i, D)
            for i in items
            if i.open > 0 and i.due is not None and i.due <= D
        ),
        Decimal(0),
    )


def balance_on(item: Item, day: date) -> Decimal:
    """What the item is short on `day` in the D-view: its open amount plus every dated change after `day`."""
    return item.open + sum(
        (a for x, a in item.changes if x > day and x > item.due), ZERO
    )


def history_total(items, day):
    """H(day): what the items together are short on `day` (items overdue that day)."""
    return sum(
        (
            max(ZERO, balance_on(i, day))
            for i in items
            if i.due is not None and i.due < day
        ),
        ZERO,
    )


# ------------------------------------------------------------------------------------------- real shortfall (max-flow)
def _maxflow(edges, s, t):
    cap = defaultdict(int)
    adj = defaultdict(set)
    for u, v, c in edges:
        cap[(u, v)] += c
        adj[u].add(v)
        adj[v].add(u)
    flow = 0
    while True:
        parent = {s: None}
        queue = [s]
        for u in queue:
            for v in sorted(adj[u]):
                if v not in parent and cap[(u, v)] > 0:
                    parent[v] = u
                    queue.append(v)
        if t not in parent:
            return flow
        f, v = None, t
        while parent[v] is not None:
            u = parent[v]
            f = cap[(u, v)] if f is None else min(f, cap[(u, v)])
            v = u
        v = t
        while parent[v] is not None:
            u = parent[v]
            cap[(u, v)] -= f
            cap[(v, u)] += f
            v = u
        flow += f


BIG = 10**12


def real_shortfall(st: Settled, day: date, *, at_d=False) -> Decimal:
    """S(day): the least total the claims overdue on `day` (due before it) and the refunds overdue on `day` (valued before
    it and by D) can be short with the money booked by `day`, under the decisions' constraints:
      - money with a period covers its own claim from its value date and nothing else; the part above the claim's amount
        (the assigned surplus) repays refunds of the claim's group and type;
      - money without a period may pay, from its value date, a claim its payer owes that is due by that value date, up to
        the room that money with a period leaves on it (IN rows of any date, OUT rows valued by `day`, rule R2), or repay
        a refund of its own type whose debtors include its payer.
    `at_d`: the principal at D: every booked payment, every claim due by D, every refund valued by D."""
    b = st.basis
    D = st.as_of
    lim = date.max if at_d else day
    cov = pinned_cover(b, out_until=lim, in_until=lim)
    room_cov = pinned_cover(b, out_until=lim)
    claims = [c for c in b.claims if (c.due <= D if at_d else c.due < day)]
    refunds = [r for r in st.refunds if r.value <= D and (at_d or r.value < day)]
    shares = [s for s in st.shares if s.value <= lim]
    base = sum((max(ZERO, c.amount - cov.get(c, ZERO)) for c in claims), ZERO) + sum(
        (r.amount for r in refunds), ZERO
    )
    sur = surplus_of(b, cov)
    nodes = {}

    def node(x):
        return nodes.setdefault(x, len(nodes))

    S, T = node("S"), node("T")
    edges = []
    for s in shares:
        edges.append((S, node(("s", s.pid)), int(s.amount * 100)))
        for c in claims:
            if s.payer in b.debtors[c] and c.due <= s.value:
                edges.append((node(("s", s.pid)), node(("c", c)), BIG))
        for r in refunds:
            if r.ptype == s.ptype and s.payer in r.group:
                edges.append((node(("s", s.pid)), node(("r", r.pid)), BIG))
    for (g, k), a in sur.items():
        edges.append((S, node(("u", g, k)), int(a * 100)))
        for r in refunds:
            if r.group == g and r.ptype == k:
                edges.append((node(("u", g, k)), node(("r", r.pid)), BIG))
    for c in claims:
        need = max(ZERO, c.amount - cov.get(c, ZERO))
        room = max(ZERO, c.amount - room_cov.get(c, ZERO))
        edges.append((node(("c", c)), T, int(min(need, room) * 100)))
    for r in refunds:
        edges.append((node(("r", r.pid)), T, int(r.amount * 100)))
    return base - Decimal(_maxflow(edges, S, T)) / 100


def due_day_cover(st: Settled, day: date) -> Decimal:
    """X(day): money valued on `day` that the history puts that day on claims due that day. Such a claim is not overdue
    yet, so on that one day the real shortfall may be lower by up to this amount (money that pays a claim on its due date
    could have repaid an overdue refund for that day), and the same for money that repays a refund on its value date.
    The only allowed gap between H and S."""
    claims = sum(
        (
            a
            for c, rows in st.claim_rows.items()
            if c.due == day
            for x, a in rows
            if x == day and a > 0
        ),
        ZERO,
    )
    refunds = ZERO  # the same for a refund on its value date (it is due that day, interest from the next day)
    for row, entries in st.yearless_rows.items():
        due = sum(
            (
                r.amount
                for r in st.refunds
                if (r.group, r.ptype) == row and r.value == day
            ),
            ZERO,
        )
        if due:
            refunds += min(
                due, sum((a for x, a in entries if x == day and a > 0), ZERO)
            )
    return claims + refunds


def compare_shortfall(st: Settled, items):
    """Day by day through D. Returns (sum of H, sum of S, sum of the due-day gap, first day with H < S or H > S + X)."""
    D = st.as_of
    days = {D + ONE_DAY}
    for c in st.basis.claims:
        days |= {c.due, c.due + ONE_DAY}
    for r in st.refunds:
        days |= {r.value, r.value + ONE_DAY}
    for s in st.shares:
        days |= {s.value, s.value + ONE_DAY}
    for row in st.basis.pinned:
        days |= {row[4], row[4] + ONE_DAY}
    for i in items:
        for x, _ in i.changes:
            days |= {x, x + ONE_DAY}
    days = sorted(x for x in days if x <= D + ONE_DAY)
    h_sum = s_sum = gap = ZERO
    bad = None
    for i in range(len(days) - 1):
        a, z = days[i], days[i + 1]
        h, s = history_total(items, a), real_shortfall(st, a)
        x = due_day_cover(st, a)
        h_sum += h * (z - a).days
        s_sum += s * (z - a).days
        gap += (h - s) * (z - a).days if h > s else ZERO
        if (h < s or h > s + x) and bad is None:
            bad = (a, h, s, x)
    return h_sum, s_sum, gap, bad


# ------------------------------------------------------------------------------------------------------- utilities
def settle_all(ledger: Ledger, D: date):
    split = credit_to_units(ledger)
    return {u: settle(ledger, split, u, D) for u in split.bases}


def items_at(ledger, D, unit, visible=None):
    st = settle_all(ledger, D)[unit]
    return st, reader_items(st, visible)


def find(items, kind, year=None, month=None, due=None, refund=False):
    return [
        i
        for i in items
        if i.kind == kind
        and i.refund == refund
        and (year is None or i.year == year)
        and (month is None or i.month == month)
        and (due is None or i.due == due)
    ]


def d(s: str) -> date:
    dd, mm, yy = s.split(".")
    return date(int(yy), int(mm), int(dd))


def eur(x) -> Decimal:
    return money(Decimal(str(x)))


# ----------------------------------------------------------------------------------------------------- random ledgers
UNITS = ("U1", "U2", "U3")
MEA = {"U1": Decimal(100), "U2": Decimal(250), "U3": Decimal(150)}
YEAR = 2026


def _day(rng, start, end):
    return start + timedelta(days=rng.randint(0, (end - start).days))


def random_ledger(rng, *, single_group=False, pinned_only=False):
    """A seeded ledger of one property and scope: up to three units, owners B, C, O, instalments and levies of
    January-July 2026, owner payments of every kind the rule reads. `single_group`: one unit, B alone, B pays."""
    units = ["U2"] if single_group else rng.sample(UNITS, rng.choice([1, 1, 2, 2, 3]))
    holdings = []
    for u in units:
        kind = 0 if single_group else rng.choice([0, 0, 1, 2, 3, 4])
        switch = _day(rng, date(YEAR, 2, 1), date(YEAR, 6, 30))
        if kind == 0:
            holdings.append(Holding(u, "B", date(YEAR - 1, 1, 1)))
        elif kind == 1:
            holdings += [
                Holding(u, "B", date(YEAR - 1, 1, 1), None, Decimal(50)),
                Holding(u, "C", date(YEAR - 1, 1, 1), None, Decimal(50)),
            ]
        elif kind == 2:
            holdings += [
                Holding(u, "B", date(YEAR - 1, 1, 1), switch),
                Holding(u, "O", switch + ONE_DAY),
            ]
        elif kind == 3:
            holdings += [
                Holding(u, "B", date(YEAR - 1, 1, 1), switch, Decimal(50)),
                Holding(u, "C", date(YEAR - 1, 1, 1), switch, Decimal(50)),
                Holding(u, "B", switch + ONE_DAY),
            ]
        else:
            holdings += [
                Holding(u, "B", date(YEAR - 1, 1, 1), switch),
                Holding(u, "O", switch + timedelta(days=15)),
            ]
    claims = []
    for u in units:
        rate = rng.choice([40, 100, 400])
        due_day = rng.choice([1, 3, 6])
        months = [(YEAR, m) for m in range(1, 8)]
        if rng.random() < 0.3:
            months = [
                (YEAR - 1, 11),
                (YEAR - 1, 12),
            ] + months  # a second plan: November and December 2025
        for y, m in months:
            if rng.random() < 0.8:
                claims.append(Claim(u, HG, y, m, date(y, m, due_day), eur(rate)))
        for _ in range(rng.choice([0, 1, 1, 2, 3])):
            due = _day(rng, date(YEAR, 1, 1), date(YEAR, 7, 31))
            claims.append(
                Claim(
                    u,
                    SZ,
                    due.year,
                    due.month,
                    due,
                    eur(rng.choice([50, 120, 200, 300])),
                )
            )
    owners = sorted({h.owner for h in holdings})
    payers = owners if single_group else owners + ["C", "O"]
    if single_group:
        payers = ["B"]
    payments = []
    n = rng.randint(2, 9)
    for i in range(n):
        pid = "p%02d" % i
        payer = rng.choice(payers)
        ptype = rng.choice([HG, HG, SZ])
        named = rng.choice(units) if (rng.random() < 0.3 or single_group) else None
        roll = rng.random()
        if pinned_only:
            roll = 0.6 + roll * 0.4
        if i and roll > 0.93:
            orig = rng.choice(payments)
            if orig.reverses is None and not any(
                p.reverses == orig.pid for p in payments
            ):
                payments.append(
                    Payment(
                        pid,
                        orig.payer,
                        orig.ptype,
                        "OUT" if orig.direction == "IN" else "IN",
                        orig.amount,
                        orig.value,
                        i,
                        orig.year,
                        orig.month,
                        orig.unit,
                        orig.pid,
                    )
                )
                continue
        value = _day(rng, date(YEAR, 1, 1), date(YEAR, 8, 31))
        if roll < 0.35:
            amount = eur(
                rng.choice([10, 20, 50, 80, 100, 150, 200, 400, "33.33", "66.67"])
            )
            payments.append(
                Payment(pid, payer, ptype, "IN", amount, value, i, None, None, named)
            )
        elif roll < 0.6:
            amount = eur(rng.choice([10, 30, 50, 100, 150]))
            payments.append(
                Payment(
                    pid,
                    payer,
                    ptype,
                    "OUT",
                    amount,
                    value,
                    i,
                    None,
                    None,
                    rng.choice(units) if rng.random() < 0.4 else named,
                )
            )
        elif roll < 0.88:
            y, m = rng.choice([(YEAR - 1, 12)] + [(YEAR, x) for x in range(1, 8)])
            amount = eur(rng.choice([20, 40, 50, 100, 200, 400, 450, "66.67"]))
            value = _day(
                rng,
                max(date(y, m, 1) - timedelta(days=5), date(YEAR, 1, 1)),
                date(y, m, 1) + timedelta(days=60),
            )
            payments.append(
                Payment(pid, payer, ptype, "IN", amount, value, i, y, m, named)
            )
        else:
            m = rng.randint(1, 7)
            amount = eur(rng.choice([10, 20, 40, 50]))
            value = _day(rng, date(YEAR, m, 1), date(YEAR, 8, 31))
            payments.append(
                Payment(pid, payer, ptype, "OUT", amount, value, i, YEAR, m, named)
            )
    return Ledger(holdings, dict(MEA), claims, payments)


def random_day(rng):
    return _day(rng, date(YEAR, 1, 15), date(YEAR, 9, 30))


# ----------------------------------------------------------------------------------------------------- property checks
def _key(i):
    return repr(i.ident)


def _snapshot(items):
    return sorted((_key(i), i.open, i.changes) for i in items)


def _all_items(ledger, D):
    out = {}
    for u, st in settle_all(ledger, D).items():
        out[u] = (st, reader_items(st))
    return out


def _single_group(ledger):
    owners = {h.owner for h in ledger.holdings}
    units = {h.unit for h in ledger.holdings}
    return (
        len(owners) == 1
        and len(units) == 1
        and all(h.end is None for h in ledger.holdings)
        and all(p.payer in owners for p in ledger.payments)
    )


class Tally:
    def __init__(self):
        self.runs = defaultdict(int)
        self.fails = defaultdict(list)
        self.notes = defaultdict(int)

    def ok(self, name, cond, detail=None):
        self.runs[name] += 1
        if not cond:
            self.fails[name].append(detail)


def check_reader_agreement(t, ledger, D, sts):
    """(i) Every reader of the same D shows the same instalments and levies (open amount and interest); a refund differs
    only by the assigned surplus of claims the reader does not carry."""
    for u, (st, full) in sts.items():
        b = st.basis
        fmap = {_key(i): i for i in full}
        readers = {"levies": {c for c in b.claims if c.kind == SZ}}
        for y in sorted({c.year for c in b.claims if c.kind == HG}):
            readers["plan %d" % y] = {
                c for c in b.claims if c.kind == SZ or c.year == y
            }
        cover = pinned_cover(b)
        for name, vis in readers.items():
            items = reader_items(st, vis)
            hidden = defaultdict(lambda: ZERO)
            seen = set()
            for c in b.claims:
                g = b.debtors[c]
                if not g or (g, c.key) in seen:
                    continue
                seen.add((g, c.key))
                last = b.key_claims(g, c.key)[-1]
                if last not in vis:
                    hidden[(g, c.kind)] += max(
                        ZERO, cover.get(last, ZERO) - last.amount
                    )
            for i in items:
                f = fmap.get(_key(i))
                if f is None:
                    t.ok("(i) reader agreement", False, ("missing", u, name, _key(i)))
                    continue
                if not i.refund:
                    same = max(ZERO, i.open) == max(ZERO, f.open) and abs(
                        interest(i, D) - interest(f, D)
                    ) < Decimal("1e-9")
                    t.ok(
                        "(i) reader agreement",
                        same,
                        ("claim", u, name, _key(i), i.open, f.open),
                    )
                else:
                    gap = i.open - f.open
                    t.ok(
                        "(i) reader agreement",
                        ZERO <= gap <= hidden[(i.group, i.kind)],
                        (
                            "refund",
                            u,
                            name,
                            _key(i),
                            i.open,
                            f.open,
                            hidden[(i.group, i.kind)],
                        ),
                    )
                    if gap:
                        t.notes[
                            "(i) refund shown open by surplus the reader does not carry"
                        ] += 1


def surplus_removed_after_refund(st: Settled) -> Decimal:
    """R-1, closed by #1501: a surplus that a refund without a year counted and that an OUT with a period removes later. The
    principal uses the surviving surplus. Interest also counts the temporary cover (#1501)."""
    removed = ZERO
    for v in sorted({row[4] for row in st.basis.pinned if row[3] < 0}):
        before = surplus_of(st.basis, pinned_cover(st.basis, out_until=v - ONE_DAY))
        after = surplus_of(st.basis, pinned_cover(st.basis, out_until=v))
        for row, amount in before.items():
            if any((r.group, r.ptype) == row and r.value < v for r in st.refunds):
                removed += max(ZERO, amount - after.get(row, ZERO))
    return removed


def surplus_arriving_after_refund(st: Settled) -> Decimal:
    """Residual R-2: assigned surplus valued after a refund that R4 a counts for it. The readers date that repayment at
    the surplus's own value date; money without a period of the refund's type that could have repaid it in between stays
    on claims (R4 is greedy: surplus first)."""
    late = ZERO
    full = surplus_of(st.basis, pinned_cover(st.basis))
    for r in st.refunds:
        if st.counted.get(r.pid):
            early = surplus_of(st.basis, pinned_cover(st.basis, in_until=r.value))
            row = (r.group, r.ptype)
            late += min(
                st.counted[r.pid], max(ZERO, full.get(row, ZERO) - early.get(row, ZERO))
            )
    return late


def check_shortfall(t, ledger, D, sts, single):
    """(ii) The dated history is short on no day more than the real shortfall S(day); principal at D is the least."""
    for u, (st, items) in sts.items():
        h, s, gap, bad = compare_shortfall(st, items)
        if single:
            t.ok(
                "(ii) H >= S every day, one debtor group",
                bad is None or bad[1] >= bad[2],
                (u, D, bad),
            )
            t.ok(
                "(ii) H = S every day without refunds, one debtor group",
                bad is None or bool(st.refunds),
                (u, D, bad),
            )
            if bad is not None and bad[1] > bad[2]:
                vanished, late = (
                    surplus_removed_after_refund(st),
                    surplus_arriving_after_refund(st),
                )
                if bad[1] - bad[2] - bad[3] <= vanished + late:
                    t.notes[
                        "(ii) residual R-1/R-2 (surplus removed after or arriving after its refund)"
                    ] += 1
                else:
                    t.notes[
                        "(ii) residual R-3 (R4 takes later free money before earlier used money)"
                    ] += 1
                excess = gap * RATE / 36500
                t.notes[
                    "(ii) residual: cents of interest on more than S, all such ledgers"
                ] += int(excess * 100)
                bad = None
            if gap:
                t.notes["(ii) one debtor group: ledgers with a due-day gap"] += 1
            else:
                t.notes["(ii) one debtor group: H = S on every day"] += 1
            principal = sum(
                (max(ZERO, i.open) for i in items if i.due is not None and i.due <= D),
                ZERO,
            )
            t.ok(
                "(ii) principal at D is the least possible, one debtor group",
                principal == real_shortfall(st, D, at_d=True),
                (u, D, principal),
            )
        else:
            t.ok(
                "(ii) H >= S every day (S is a minimum)",
                bad is None or bad[1] >= bad[2],
                (u, D, bad),
            )
            if bad is not None:
                t.notes[
                    "(ii) several groups: interest on more than the real shortfall"
                ] += 1
            else:
                t.notes["(ii) several groups: H = S"] += 1


def check_conservation(t, ledger, D, sts, split):
    """(iii) Cents conserved, no money used twice, rows without a year never negative except a refund."""
    for p in ledger.payments:
        rows = split.shares.get(p.pid, [])
        t.ok(
            "(iii) conservation and no double use",
            not rows or sum((a for _, a, _ in rows), ZERO) == p.signed,
            ("split", p.pid),
        )
    for u, (st, items) in sts.items():
        room = rooms_of(st.basis, pinned_cover(st.basis))
        on = defaultdict(lambda: ZERO)
        for s in st.shares:
            t.ok(
                "(iii) conservation and no double use",
                sum(st.placement[s.pid].values(), ZERO) == s.amount,
                ("share", u, s.pid),
            )
            for tg, a in st.placement[s.pid].items():
                on[tg] += a
                if tg[0] == "c":
                    t.ok(
                        "(iii) conservation and no double use",
                        s.payer in st.basis.debtors[tg[1]] and tg[1].due <= s.value,
                        ("eligible", u, s.pid),
                    )
        for c in st.basis.claims:
            t.ok(
                "(iii) conservation and no double use",
                on[("c", c)] <= max(ZERO, room[c]),
                ("claim", u, c),
            )
        for r in st.refunds:
            got = on[("r", r.pid)] + st.counted.get(r.pid, ZERO)
            t.ok(
                "(iii) conservation and no double use",
                got <= r.amount and (r.value <= D or not got),
                ("refund", u, r.pid),
            )
        refund_days = {(r.group, r.ptype, r.value) for r in st.refunds if r.value <= D}
        for (g, k), rows in st.yearless_rows.items():
            for day, net in _net(rows):
                t.ok(
                    "(iii) conservation and no double use",
                    net >= 0 or (g, k, day) in refund_days,
                    ("negative", u, day),
                )
        for (g, k), rows in st.claim_rows.items() if False else []:
            pass


def check_reversal(t, ledger, D, rng, base):
    """(iii) A payment and its Storno together change nothing."""
    p = random_ledger(rng).payments[0]
    if p.reverses is not None:
        return
    x = replace(p, pid="x1", booked=100)
    y = Payment(
        "x2",
        x.payer,
        x.ptype,
        "OUT" if x.direction == "IN" else "IN",
        x.amount,
        x.value,
        101,
        x.year,
        x.month,
        x.unit,
        "x1",
    )
    try:
        other = _all_items(replace(ledger, payments=ledger.payments + [x, y]), D)
    except MeaMissing:
        return
    same = all(_snapshot(base[u][1]) == _snapshot(other[u][1]) for u in base)
    t.ok("(iii) reversed rows neutral", same, ("reversal", x))


def check_monotone(t, ledger, D1, D2, sts1, sts2):
    """(iv) From D1 to D2 nothing reopens unless a refund valued in between took money, and then by at most that money;
    refunds valued by D1 keep their open amounts."""
    for u in sts1:
        st1, it1 = sts1[u]
        st2, it2 = sts2[u]
        m2 = {_key(i): i for i in it2}
        between = {r.pid for r in st2.refunds if D1 < r.value <= D2}
        took = sum(
            (
                a
                for s in st2.shares
                for tg, a in st2.placement[s.pid].items()
                if tg[0] == "r" and tg[1] in between
            ),
            ZERO,
        )
        up = ZERO
        for i in it1:
            j = m2.get(_key(i))
            if i.refund:
                t.ok(
                    "(iv) monotone in D",
                    j is not None and j.open == i.open,
                    ("refund", u, _key(i)),
                )
            elif i.due <= D1:
                up += max(ZERO, j.open) - max(ZERO, i.open)
        t.ok("(iv) monotone in D", up <= took, ("claims", u, D1, D2, up, took))
        if up > 0:
            t.notes["(iv) a refund between D1 and D2 reopened claims"] += 1


def check_future_refund(t, ledger, D, base):
    """(v) A refund valued after D takes nothing: the same items as without it."""
    late = [p for p in ledger.payments if is_refund(p) and p.value > D]
    if not late:
        return
    ids = {p.pid for p in late}
    rest = [p for p in ledger.payments if p.pid not in ids and p.reverses not in ids]
    other = _all_items(replace(ledger, payments=rest), D)
    t.ok(
        "(v) a refund valued after D takes nothing",
        all(_snapshot(base[u][1]) == _snapshot(other[u][1]) for u in base),
        ("late", D),
    )


def check_named(t, ledger, D, base, split):
    """(vi) A payment naming the unit the split gives it is the same as naming none."""
    for p in ledger.payments:
        if p.pinned or p.reverses is not None or p.ptype not in (HG, SZ):
            continue
        rows = [r for r in split.shares.get(p.pid, []) if r[1]]
        if len(rows) != 1:
            continue
        flipped = replace(p, unit=None if p.unit else rows[0][0])
        pays = [
            flipped
            if q.pid == p.pid
            else (replace(q, unit=flipped.unit) if q.reverses == p.pid else q)
            for q in ledger.payments
        ]
        try:
            led2 = replace(ledger, payments=pays)
            if [r[0] for r in credit_to_units(led2).shares.get(p.pid, []) if r[1]] != [
                rows[0][0]
            ]:
                continue  # unnamed, the split would go elsewhere: not the same payment
            other = _all_items(led2, D)
        except MeaMissing:
            continue
        t.ok(
            "(vi) named equals unnamed",
            all(_snapshot(base[u][1]) == _snapshot(other[u][1]) for u in base),
            ("named", p.pid),
        )


def check_oldest_first(t, ledger, D, sts):
    """R5: no younger claim keeps money that could have paid an older open claim of the same payer."""
    for u, (st, items) in sts.items():
        b = st.basis
        open_at = {
            c: c.amount
            - pinned_cover(b).get(c, ZERO)
            - sum((pl.get(("c", c), ZERO) for pl in st.placement.values()), ZERO)
            for c in b.claims
        }
        for s in st.shares:
            for tg, a in st.placement[s.pid].items():
                if tg[0] != "c":
                    continue
                y = tg[1]
                for x in b.claims:
                    if (
                        x.order < y.order
                        and open_at[x] > 0
                        and x.due <= s.value
                        and s.payer in b.debtors[x]
                    ):
                        t.ok("(ii) oldest claim first", False, (u, s.pid, x, y))
                        break
                else:
                    t.ok("(ii) oldest claim first", True)


def check_pinned_split(t, ledger):
    """(viii) Payments with a period only: the split is main's to the cent."""
    mine = credit_to_units(ledger).shares
    main = main_credit_to_units(ledger, ledger.payments)
    t.ok(
        "(viii) payments with a period split as main",
        all(
            [(u, a) for u, a, _ in mine[p.pid]] == [(u, a) for u, a, _ in main[p.pid]]
            for p in ledger.payments
        ),
    )


def run_properties(seed=1180, mixed=2000, single=1000, pinned=2000):
    t = Tally()
    rng = random.Random(seed)
    done = 0
    while done < mixed + single:
        is_single = done >= mixed
        ledger = random_ledger(rng, single_group=is_single)
        D = random_day(rng)
        D2 = D + timedelta(days=rng.randint(1, 120))
        try:
            split = credit_to_units(ledger)
            base = {
                u: (st, reader_items(st))
                for u, st in ((u, settle(ledger, split, u, D)) for u in split.bases)
            }
            later = _all_items(ledger, D2)
        except MeaMissing:
            t.notes["ledgers skipped: a unit without MEA"] += 1
            continue
        done += 1
        check_reader_agreement(t, ledger, D, base)
        check_shortfall(t, ledger, D, base, _single_group(ledger))
        check_conservation(t, ledger, D, base, split)
        check_reversal(t, ledger, D, rng, base)
        check_monotone(t, ledger, D, D2, base, later)
        check_future_refund(t, ledger, D, base)
        check_named(t, ledger, D, base, split)
        if _single_group(ledger):
            check_oldest_first(t, ledger, D, base)
    for _ in range(pinned):
        check_pinned_split(t, random_ledger(rng, pinned_only=True))
    return t


# ----------------------------------------------------------------------------------------------------- worked ledgers
# The ledgers of design1180.md section 7, as data. Unit U2 of one property, MEA U2 250, U3 150 (U1 100). Owners B (Bernd),
# C (Carla), O (Dora). An expectation maps a label to the open amount at D of the matching items of the reader:
#   "HG03" = instalment 03/2026, "SZ06@15.06" = levy 06/2026 due 15.06., "HG01/27" = 01/2027, "R10.03" = refund of
#   10.03. (either type), "RHG10.03" = Hausgeld refund of 10.03.; a prefix "BC:" names the debtor group, "U3:" the unit.
# Every item due by D that no label matches must be 0,00. "~interest" is the notice's interest at D (2 decimals),
# "~changes:<label>" the dated changes of that item as "dd.mm.:+x" tokens.


def _hg(month, due, amount, year=YEAR, unit="U2"):
    return Claim(unit, HG, year, month, d(due), eur(amount))


def _sz(month, due, amount, year=YEAR, unit="U2"):
    return Claim(unit, SZ, year, month, d(due), eur(amount))


def _in(
    pid,
    amount,
    value,
    kind=HG,
    ym=None,
    payer="B",
    unit="U2",
    booked=0,
    out=False,
    reverses=None,
):
    return Payment(
        pid,
        payer,
        kind,
        "OUT" if out else "IN",
        eur(amount),
        d(value),
        booked,
        ym[0] if ym else None,
        ym[1] if ym else None,
        unit,
        reverses,
    )


def _out(pid, amount, value, kind=HG, ym=None, payer="B", unit="U2", booked=0):
    return _in(pid, amount, value, kind, ym, payer, unit, booked, out=True)


def _storno(pid, p, booked=0):
    return Payment(
        pid,
        p.payer,
        p.ptype,
        "OUT" if p.direction == "IN" else "IN",
        p.amount,
        p.value,
        booked,
        p.year,
        p.month,
        p.unit,
        p.pid,
    )


def _ledger(claims, payments, holdings=None):
    units = sorted(
        {c.unit for c in claims} | {p.unit for p in payments if p.unit} | {"U2"}
    )
    return Ledger(
        holdings or [Holding(u, "B", date(YEAR - 1, 1, 1)) for u in units],
        dict(MEA),
        claims,
        payments,
    )


def _monthly(months, day, amount, unit="U2", year=YEAR):
    return [_hg(m, "%02d.%02d.%d" % (day, m, year), amount, year, unit) for m in months]


def _paid(months, day, amount, unit="U2", year=YEAR, payer="B", value_day=None):
    return [
        _in(
            "a%02d%s" % (m, unit),
            amount,
            "%02d.%02d.%d" % (value_day or day, m, year),
            HG,
            (year, m),
            payer,
            unit,
        )
        for m in months
    ]


def _label(unit, i):
    g = "".join(sorted(i.group))
    if i.refund:
        return (unit, g, "R", i.kind, None, None, i.due)
    return (unit, g, "C", i.kind, i.year, i.month, i.due)


def _matches(spec, lab):
    unit, g, what, kind, year, month, due = lab
    if ":" in spec:
        pre, spec = spec.split(":", 1)
        if pre.startswith("U") and pre != unit:
            return False
        if not pre.startswith("U") and pre != g:
            return False
    if spec.startswith("R"):
        if what != "R":
            return False
        spec = spec[1:]
        for k in (HG, SZ):
            if spec.startswith(k):
                if kind != k:
                    return False
                spec = spec[len(k) :]
        dd, mm = spec.split(".")[:2]
        return due.day == int(dd) and due.month == int(mm)
    if what != "C" or not spec.startswith(kind):
        return False
    spec = spec[len(kind) :]
    at = None
    if "@" in spec:
        spec, at = spec.split("@")
    mm, yy = (spec.split("/") + [None])[:2]
    if int(mm) != month or (2000 + int(yy) if yy else YEAR) != year:
        return False
    return at is None or (due.day, due.month) == tuple(
        int(x) for x in at.split(".")[:2]
    )


def _fmt_changes(item):
    return " ".join(
        "%02d.%02d.:%+.2f" % (x.day, x.month, a) for x, a in sorted(item.changes)
    )


def check_worked(name, ledger, D, expect, visible=None, units=("U2",)):
    """One ledger at one D against its expectation; returns a list of failure strings."""
    fails = []
    D = d(D)
    sts = settle_all(ledger, D)
    labelled = []
    for u in units:
        st = sts[u]
        vis = None if visible is None else [c for c in st.basis.claims if visible(c)]
        for i in reader_items(st, vis):
            labelled.append((u, i))
    used = set()
    for spec, want in expect.items():
        if spec.startswith("~"):
            continue
        hits = [
            (k, i) for k, (u, i) in enumerate(labelled) if _matches(spec, _label(u, i))
        ]
        used |= {k for k, _ in hits}
        got = sum((i.open for _, i in hits), ZERO)
        if not hits and eur(want) != ZERO:
            fails.append("%s D %s: %s missing (want %s)" % (name, D, spec, want))
        elif got != eur(want):
            fails.append(
                "%s D %s: %s open %s, want %s" % (name, D, spec, got, eur(want))
            )
    for k, (u, i) in enumerate(labelled):
        if k not in used and i.due is not None and i.due <= D and i.open != ZERO:
            fails.append(
                "%s D %s: unexpected open %s on %s" % (name, D, i.open, _label(u, i))
            )
    if "~interest" in expect:
        got = money(
            sum(
                (
                    interest(i, D)
                    for _, i in labelled
                    if i.open > 0 and i.due is not None and i.due <= D
                ),
                Decimal(0),
            )
        )
        if got != eur(expect["~interest"]):
            fails.append(
                "%s D %s: interest %s, want %s"
                % (name, D, got, eur(expect["~interest"]))
            )
    for spec, want in expect.items():
        if spec.startswith("~changes:"):
            hits = [
                i
                for u, i in labelled
                if _matches(spec[len("~changes:") :], _label(u, i))
            ]
            got = " | ".join(_fmt_changes(i) for i in hits)
            if got != want:
                fails.append(
                    "%s D %s: changes of %s are '%s', want '%s'"
                    % (name, D, spec[9:], got, want)
                )
    for spec, want in expect.items():
        if spec.startswith("~split:"):
            pid = spec[len("~split:") :]
            mine = credit_to_units(ledger).shares[pid]
            main = main_credit_to_units(
                ledger, [p for p in ledger.payments if p.pinned]
            )[pid]
            got = " ".join("%s %s" % (u, a) for u, a, _ in mine)
            if [(u, a) for u, a, _ in mine] != [(u, a) for u, a, _ in main]:
                fails.append(
                    "%s: split of %s is '%s', main '%s'" % (name, pid, got, main)
                )
            if want != "main" and got != want:
                fails.append(
                    "%s: split of %s is '%s', want '%s'" % (name, pid, got, want)
                )
    for u in units:  # every worked ledger also meets (i) and (ii)
        st = sts[u]
        h, s, gap, bad = compare_shortfall(st, reader_items(st))
        if bad is not None and (
            bad[1] < bad[2]
            or bad[1] - bad[2] - bad[3]
            > surplus_removed_after_refund(st) + surplus_arriving_after_refund(st)
        ):
            if len({frozenset(x) for x in st.basis.debtors.values() if x}) <= 1:
                fails.append(
                    "%s D %s: dated history above the real shortfall on %s"
                    % (name, D, bad[0])
                )
    return fails


def _levies_only(c):
    return c.kind == SZ


def worked_ledgers():
    """Yields (name, ledger, D, expectation[, visible[, units]])."""
    B, C, O = "B", "C", "O"
    # L1 owner example of 22.12.
    l1 = _ledger(
        [_hg(3, "06.03.2026", 400)],
        [_out("r1", 50, "10.03.2026"), _in("p1", 50, "18.03.2026")],
    )
    yield "L1", l1, "09.03.2026", {"HG03": 350}
    yield "L1", l1, "20.03.2026", {"HG03": 400, "R10.03": 0}
    # L2 two refunds, one repaid
    months = _monthly(range(1, 4), 6, 400)
    l2 = _ledger(months, [_out("r1", 50, "10.03.2026"), _out("r2", 30, "15.03.2026")])
    yield (
        "L2 draft",
        l2,
        "20.03.2026",
        {"HG01": 400, "HG02": 400, "HG03": 400, "R10.03": 50, "R15.03": 30},
    )
    l2b = _ledger(months, l2.payments + [_in("p1", 50, "18.03.2026")])
    yield (
        "L2",
        l2b,
        "20.03.2026",
        {"HG01": 400, "HG02": 400, "HG03": 400, "R10.03": 0, "R15.03": 30},
    )
    # L3 refund valued after D
    l3 = _ledger(
        [_hg(12, "06.12.2026", 400)],
        [_in("p1", 400, "10.12.2026"), _out("r1", 50, "20.12.2026")],
    )
    yield "L3", l3, "15.12.2026", {"HG12": 0}
    yield (
        "L3",
        l3,
        "21.12.2026",
        {"HG12": 50, "R20.12": 0, "~changes:HG12": "10.12.:+400.00 21.12.:-50.00"},
    )
    # L4 payment with a period, no levy in its month
    l4 = _ledger(
        [_sz(6, "15.06.2026", 600), _sz(6, "25.06.2026", 2000)],
        [_in("p1", 6000, "15.06.2026", SZ, (2026, 5), unit=None)],
    )
    yield "L4", l4, "26.06.2026", {"SZ06@15.06": 0, "SZ06@25.06": -3400}
    l4b = _ledger(l4.claims + [_sz(4, "15.04.2026", 300)], l4.payments)
    yield "L4b", l4b, "26.06.2026", {"SZ04": 300, "SZ06@15.06": 600, "SZ06@25.06": 2000}
    # L5 debtor groups
    h5 = [
        Holding("U2", B, date(2025, 1, 1), d("31.03.2026"), Decimal(50)),
        Holding("U2", C, date(2025, 1, 1), d("31.03.2026"), Decimal(50)),
        Holding("U2", B, d("01.04.2026")),
    ]
    l5 = _ledger(
        _monthly((3, 4), 6, 400),
        [
            _in("a04", 400, "06.04.2026", ym=(2026, 4)),
            _out("r1", 50, "10.03.2026"),
            _in("p1", 50, "18.04.2026"),
        ],
        h5,
    )
    yield "L5", l5, "20.04.2026", {"BC:HG03": 400, "BC:R10.03": 0, "B:HG04": 0}
    l5b = _ledger(l5.claims, l5.payments[:2], h5)
    yield (
        "L5 without the receipt",
        l5b,
        "20.04.2026",
        {"BC:HG03": 400, "BC:R10.03": 50, "B:HG04": 0},
    )
    # L6 named versus unnamed (B owns U2 with C and U3 alone)
    h6 = [
        Holding("U2", B, date(2025, 1, 1), None, Decimal(50)),
        Holding("U2", C, date(2025, 1, 1), None, Decimal(50)),
        Holding("U3", B, date(2025, 1, 1)),
    ]
    for tag, unit in (("a", "U3"), (" b", None)):
        l6 = _ledger(
            [_sz(6, "01.06.2026", 200, unit="U3")],
            [
                _out("r1", 50, "10.06.2026", SZ, unit="U3"),
                _in("p1", 50, "05.07.2026", SZ, unit=unit),
            ],
            h6,
        )
        yield "L6" + tag, l6, "09.06.2026", {"U3:SZ06": 150}, None, ("U2", "U3")
        yield (
            "L6" + tag,
            l6,
            "01.07.2026",
            {"U3:SZ06": 200, "U3:R10.06": 0},
            None,
            ("U2", "U3"),
        )
    # L7 receipt before the refund (seventh decision as WEG)
    l7 = _ledger(
        [_hg(3, "03.03.2026", 500)],
        [_in("p1", 500, "03.03.2026"), _out("r1", 100, "15.05.2026")],
    )
    yield "L7", l7, "01.04.2026", {"HG03": 0}
    yield (
        "L7",
        l7,
        "01.10.2026",
        {
            "HG03": 100,
            "R15.05": 0,
            "~interest": "2.39",
            "~changes:HG03": "03.03.:+500.00 16.05.:-100.00",
        },
    )
    # L8 two refunds, partial repayment, competing April
    l8 = _ledger(
        _monthly((3, 4), 6, 400),
        [
            _in("a03", 400, "06.03.2026", ym=(2026, 3)),
            _out("r1", 50, "10.03.2026"),
            _out("r2", 30, "15.03.2026"),
            _in("p1", 60, "08.04.2026"),
        ],
    )
    yield "L8", l8, "12.03.2026", {"HG04": 390, "R10.03": 0}
    yield "L8", l8, "20.03.2026", {"HG04": 400, "R10.03": 0, "R15.03": 20}
    yield "L8", l8, "10.04.2026", {"HG04": 400, "R10.03": 0, "R15.03": 20}
    # L9 assigned overpayment used once
    l9 = _ledger(
        _monthly((3, 4), 6, 400),
        [
            _in("a03", 450, "06.03.2026", ym=(2026, 3)),
            _in("p1", 400, "07.04.2026"),
            _out("r1", 50, "10.04.2026"),
            _out("r2", 30, "20.04.2026"),
        ],
    )
    yield "L9", l9, "15.04.2026", {"HG03": 0, "HG04": 0, "R10.04": 0}
    yield (
        "L9",
        l9,
        "30.04.2026",
        {
            "HG04": 30,
            "R10.04": 0,
            "R20.04": 0,
            "~changes:HG04": "07.04.:+400.00 21.04.:-30.00",
        },
    )
    # L10 reversed rows
    p10 = _in("p1", 400, "15.07.2026", SZ)
    l10a = _ledger([_sz(6, "01.06.2026", 200), _sz(7, "01.07.2026", 200)], [p10])
    yield "L10a", l10a, "20.07.2026", {"SZ06": 0, "SZ07": 0}
    yield (
        "L10a Storno",
        _ledger(l10a.claims, [p10, _storno("s1", p10, 1)]),
        "20.07.2026",
        {"SZ06": 200, "SZ07": 200},
    )
    r10 = _out("r1", 50, "10.03.2026")
    yield (
        "L10b",
        _ledger(
            [_hg(3, "06.03.2026", 400)],
            [r10, _storno("s1", r10, 1), _in("p1", 50, "18.03.2026", booked=2)],
        ),
        "20.03.2026",
        {"HG03": 350},
    )
    yield (
        "L10c",
        _ledger(l1.claims, l1.payments + [_storno("s1", l1.payments[1], 2)]),
        "20.03.2026",
        {"HG03": 400, "R10.03": 50},
    )
    # L11 across years
    yield (
        "L11a",
        _ledger([_sz(12, "01.12.2026", 200)], [_in("p1", 200, "05.01.2027", SZ)]),
        "31.12.2026",
        {"SZ12": 0},
    )
    yield (
        "L11a",
        _ledger([_sz(12, "01.12.2026", 200)], [_in("p1", 200, "05.01.2027", SZ)]),
        "10.01.2027",
        {"SZ12": 0},
    )
    m11 = _monthly(range(1, 13), 1, 300) + [_hg(1, "01.01.2027", 300, 2027)]
    p11 = _paid(range(1, 13), 1, 300) + [_in("a0127", 300, "01.01.2027", ym=(2027, 1))]
    yield (
        "L11b",
        _ledger(m11, p11 + [_out("r1", 50, "20.12.2026"), _in("p1", 50, "05.01.2027")]),
        "10.01.2027",
        {},
    )
    # L12 refund first over a whole open year (rows 1, 2, 4; row 3 books the receipt in the sibling scope: no receipt here)
    m12 = _monthly(range(1, 13), 1, 100)
    for x, payer, refund in (("50", B, 0), ("20", B, 30), ("0", B, 50), ("50", O, 50)):
        hold = [
            Holding("U2", B, date(2025, 1, 1), d("31.12.2026")),
            Holding("U2", O, d("01.01.2027")),
        ]
        pays = [_out("r1", 50, "20.12.2026")] + (
            [_in("p1", x, "05.01.2027", payer=payer)] if x != "0" else []
        )
        exp = {"B:HG%02d" % m: 100 for m in range(1, 13)}
        exp["B:R20.12"] = refund
        yield "L12 %s by %s" % (x, payer), _ledger(m12, pays, hold), "10.01.2027", exp
    # L13 owner change
    h13 = [
        Holding("U2", B, date(2025, 1, 1), d("31.03.2026")),
        Holding("U2", O, d("01.04.2026")),
    ]
    m13 = _monthly((3, 4), 6, 400)
    yield (
        "L13a",
        _ledger(
            m13,
            [_out("r1", 50, "10.03.2026"), _in("p1", 50, "18.04.2026", payer=O)],
            h13,
        ),
        "20.04.2026",
        {"B:HG03": 400, "B:R10.03": 50, "O:HG04": 350},
    )
    yield (
        "L13b",
        _ledger(
            m13,
            [_out("r1", 50, "10.03.2026"), _in("p1", 50, "18.04.2026", payer=B)],
            h13,
        ),
        "20.04.2026",
        {"B:HG03": 400, "B:R10.03": 0, "O:HG04": 400},
    )
    # L14 sibling scope: the receipt is booked in the other scope, so this scope has no receipt
    yield "L14", _ledger([_sz(6, "01.06.2026", 200)], []), "20.06.2026", {"SZ06": 200}
    # L15 unit without a plan (the reader carries the levy only)
    l15 = _ledger(
        [_sz(6, "15.06.2026", 300)],
        [_in("p1", 300, "20.06.2026"), _out("r1", 100, "25.06.2026")],
    )
    yield "L15", l15, "22.06.2026", {"SZ06": 0}, _levies_only
    yield (
        "L15",
        l15,
        "30.06.2026",
        {"SZ06": 100, "R25.06": 0, "~changes:SZ06": "20.06.:+300.00 26.06.:-100.00"},
        _levies_only,
    )
    # L16 same-day ties
    yield (
        "L16a",
        _ledger(
            [_hg(6, "01.06.2026", 40), _sz(6, "01.06.2026", 200)],
            [_in("p1", 100, "01.06.2026")],
        ),
        "02.06.2026",
        {"HG06": 0, "SZ06": 140},
    )
    yield (
        "L16b",
        _ledger([_sz(6, "16.06.2026", 200)], [_in("p1", 200, "15.06.2026", SZ)]),
        "20.06.2026",
        {"SZ06": 200},
    )
    yield (
        "L16c",
        _ledger(
            [_hg(3, "06.03.2026", 400)],
            [_out("r1", 50, "10.03.2026"), _in("p1", 50, "10.03.2026")],
        ),
        "10.03.2026",
        {"HG03": 400},
    )
    yield (
        "L16d",
        _ledger([], [_out("r1", 50, "10.03.2026"), _out("r2", 30, "10.03.2026")]),
        "11.03.2026",
        {"R10.03": 80},
    )
    # L17 split over two units, refund on one
    h17 = [
        Holding("U2", B, date(2025, 1, 1), None, Decimal(50)),
        Holding("U2", C, date(2025, 1, 1), None, Decimal(50)),
        Holding("U3", B, date(2025, 1, 1)),
    ]
    l17 = _ledger(
        [_hg(3, "01.03.2026", 40), _hg(3, "01.03.2026", 20, unit="U3")],
        [
            _in("c1", 20, "01.03.2026", ym=(2026, 3), payer=C),
            _out("r1", 30, "10.03.2026", unit="U3"),
            _in("p1", 40, "12.03.2026", unit=None),
        ],
        h17,
    )
    yield (
        "L17",
        l17,
        "20.03.2026",
        {"U2:HG03": 0, "U3:HG03": 20, "U3:R10.03": 10},
        None,
        ("U2", "U3"),
    )
    # L18 later repayment by another debtor
    h18 = [
        Holding("U2", B, date(2025, 1, 1), d("28.02.2026")),
        Holding("U2", B, d("01.03.2026"), None, Decimal(50)),
        Holding("U2", C, d("01.03.2026"), None, Decimal(50)),
    ]
    l18 = _ledger(
        [_hg(2, "06.02.2026", 100)],
        [
            _out("r1", 50, "10.03.2026"),
            _out("r2", 50, "10.04.2026"),
            _in("p1", 100, "18.03.2026"),
            _in("p2", 50, "18.04.2026", payer=C),
        ],
        h18,
    )
    yield "L18", l18, "05.04.2026", {"B:HG02": 0, "BC:R10.03": 0}
    yield (
        "L18",
        l18,
        "10.01.2027",
        {
            "B:HG02": 50,
            "BC:R10.03": 0,
            "BC:R10.04": 0,
            "~changes:B:HG02": "18.03.:+100.00 11.04.:-50.00",
        },
    )
    # L19 mixed types
    l19 = _ledger(
        [_sz(6, "01.06.2026", 100), _sz(6, "01.06.2026", 100, unit="U3")],
        [
            _out("r1", 100, "10.06.2026"),
            _in("p1", 100, "18.06.2026"),
            _in("p2", 200, "01.07.2026", SZ, unit=None),
        ],
    )
    yield (
        "L19",
        l19,
        "15.07.2026",
        {"U2:SZ06": 0, "U2:R10.06": 0, "U3:SZ06": 0},
        None,
        ("U2", "U3"),
    )
    yield "L19", l19, "05.06.2026", {"U2:SZ06": 0, "U3:SZ06": 0}, None, ("U2", "U3")
    # L20 refunds only, L21 repayments after the draft
    m20 = _monthly(range(1, 4), 6, 400)
    yield (
        "L20",
        _ledger(m20, [_out("r1", 50, "10.03.2026"), _out("r2", 30, "10.06.2026")]),
        "20.03.2026",
        {"HG01": 400, "HG02": 400, "HG03": 400, "R10.03": 50},
    )
    for x, day, refund in (
        ("50", "05.03.2026", 0),
        ("50", "12.03.2026", 0),
        ("20", "12.03.2026", 30),
    ):
        yield (
            "L21 %s on %s" % (x, day),
            _ledger(m20, [_out("r1", 50, "10.03.2026"), _in("p1", x, day)]),
            "20.03.2026",
            {"HG01": 400, "HG02": 400, "HG03": 400, "R10.03": refund},
        )
    yield (
        "L21 dating",
        _ledger(m20, [_out("r1", 50, "10.03.2026"), _in("p1", 50, "05.03.2026")]),
        "20.03.2026",
        {
            "HG01": 400,
            "HG02": 400,
            "HG03": 400,
            "R10.03": 0,
            "~changes:HG01": "05.03.:+50.00 11.03.:-50.00",
        },
    )
    # L22 backdated receipt, older levy
    l22 = _ledger(
        [_sz(3, "06.03.2026", 200)],
        [_in("p1", 80, "09.03.2026", SZ), _out("r1", 50, "10.03.2026", SZ)],
    )
    yield "L22", l22, "09.03.2026", {"SZ03": 120}
    yield (
        "L22",
        l22,
        "10.03.2026",
        {"SZ03": 170, "R10.03": 0, "~changes:SZ03": "09.03.:+80.00 11.03.:-50.00"},
    )
    # L23 refund with a period
    l23 = _ledger(
        _monthly((3, 4), 1, 40),
        [
            _in("a03", 40, "10.03.2026", ym=(2026, 3)),
            _in("p1", 40, "10.04.2026"),
            _out("o1", 40, "10.05.2026", ym=(2026, 3)),
        ],
    )
    yield "L23", l23, "15.04.2026", {"HG03": 0, "HG04": 40}
    yield (
        "L23",
        l23,
        "15.05.2026",
        {"HG03": 0, "HG04": 40, "~changes:HG04": "10.04.:+40.00 10.05.:-40.00"},
    )
    # L24 the issue's user check ledgers
    for x, june, july in (("400", 0, 0), ("500", 0, 0), ("150", 50, 200)):
        yield (
            "L24 %s" % x,
            _ledger(
                [_sz(6, "01.06.2026", 200), _sz(7, "01.07.2026", 200)],
                [_in("p1", x, "15.07.2026", SZ)],
            ),
            "20.07.2026",
            {"SZ06": june, "SZ07": july},
        )
    for order in ((0, 1), (1, 0)):
        pays = [
            _in("a03", 40, "10.04.2026", ym=(2026, 3), booked=order[0]),
            _in("p1", 40, "10.04.2026", booked=order[1]),
        ]
        yield (
            "L24d %s" % (order,),
            _ledger(_monthly((3, 4), 1, 40), pays),
            "20.04.2026",
            {"HG03": 0, "HG04": 0},
        )
    yield (
        "L24f",
        _ledger(
            [_hg(6, "01.06.2026", 40), _sz(6, "15.06.2026", 200)],
            [_in("p1", 100, "20.06.2026")],
        ),
        "21.06.2026",
        {"HG06": 0, "SZ06": 140},
    )
    # L25 refund repaid in the next year, reader without a plan
    l25 = _ledger([], [_out("r1", 50, "20.12.2026"), _in("p1", 20, "05.01.2027")])
    yield "L25", l25, "10.01.2027", {"R20.12": 30}, _levies_only
    yield (
        "L25",
        _ledger([], l25.payments + [_in("p2", 30, "06.01.2027")]),
        "10.01.2027",
        {"R20.12": 0},
        _levies_only,
    )
    # L26 no surplus for a call without the charge
    m26 = _monthly(range(1, 10), 6, 400)
    p26 = [p for p in _paid(range(1, 10), 6, 400, value_day=10) if p.month != 3] + [
        _in("a03", 450, "10.03.2026", ym=(2026, 3)),
        _out("r1", 100, "15.05.2026"),
    ]
    yield "L26 plan", _ledger(m26, p26), "01.10.2026", {"R15.05": 50}
    yield (
        "L26 plan",
        _ledger(m26, p26 + [_in("p1", 50, "15.09.2026")]),
        "01.10.2026",
        {"R15.05": 0},
    )
    yield "L26 no plan", _ledger(m26, p26), "01.10.2026", {"R15.05": 100}, _levies_only
    yield (
        "L26 no plan",
        _ledger(m26, p26 + [_in("a03b", 50, "20.09.2026", ym=(2026, 3))]),
        "01.10.2026",
        {"R15.05": 100},
        _levies_only,
    )
    yield from new_ledgers()


def _hg_only(c):
    return c.kind == HG


def new_ledgers():
    """The ledgers that round 4 adds (design1180.md section 7, N1-N12)."""
    B, C = "B", "C"
    # N1 finding A: one result in every reader at the same D
    a = _ledger(
        _monthly((3, 4), 6, 400) + [_sz(4, "01.04.2026", 200)],
        [
            _in("a03", 450, "06.03.2026", ym=(2026, 3)),
            _in("a04", 400, "06.04.2026", ym=(2026, 4)),
            _in("p1", 200, "05.04.2026"),
            _out("r1", 50, "10.04.2026"),
        ],
    )
    yield (
        "N1 all charges",
        a,
        "20.04.2026",
        {"HG03": 0, "HG04": 0, "SZ04": 0, "R10.04": 0, "~interest": "0.00"},
    )
    yield (
        "N1 Hausgeld only",
        a,
        "20.04.2026",
        {"HG03": 0, "HG04": 0, "R10.04": 0},
        _hg_only,
    )
    yield "N1 levies only", a, "20.04.2026", {"SZ04": 0, "R10.04": 50}, _levies_only
    yield "N1 levies only before the refund", a, "09.04.2026", {"SZ04": 0}, _levies_only
    # N2 finding B: nothing short between the receipts and the refund
    b = [_in("p1", 100, "10.01.2026"), _in("p2", 100, "10.02.2026")]
    mb = [_hg(1, "06.01.2026", 100), _hg(2, "06.02.2026", 100)]
    yield (
        "N2",
        _ledger(mb, b + [_out("r1", 100, "01.12.2026")]),
        "31.12.2026",
        {
            "HG01": 0,
            "HG02": 100,
            "R01.12": 0,
            "~interest": "0.57",
            "~changes:HG02": "10.02.:+100.00 02.12.:-100.00",
        },
    )
    yield (
        "N2 before the refund",
        _ledger(mb, b + [_out("r1", 100, "01.12.2026")]),
        "30.11.2026",
        {"HG01": 0, "HG02": 0, "~interest": "0.00"},
    )
    # N3 finding B variant
    yield (
        "N3",
        _ledger(mb, b + [_out("r1", 100, "01.03.2026")]),
        "31.03.2026",
        {
            "HG02": 100,
            "R01.03": 0,
            "~interest": "0.57",
            "~changes:HG02": "10.02.:+100.00 02.03.:-100.00",
        },
    )
    # N4 the fifth decision's ledger as WEG
    yield (
        "N4",
        _ledger(
            [_hg(3, "03.03.2026", 500)],
            [
                _in("p1", 400, "03.03.2026"),
                _out("r1", 100, "15.05.2026"),
                _in("p2", 100, "15.08.2026"),
            ],
        ),
        "01.10.2026",
        {
            "HG03": 100,
            "R15.05": 0,
            "~interest": "5.20",
            "~changes:HG03": "03.03.:+400.00 16.05.:-100.00 15.08.:+100.00",
        },
    )
    # N5 assigned surplus that arrives after the refund
    yield (
        "N5",
        _ledger(
            _monthly((3, 4), 6, 400),
            [
                _in("p1", 400, "07.03.2026"),
                _out("r1", 50, "10.03.2026"),
                _in("a04", 450, "08.04.2026", ym=(2026, 4)),
            ],
        ),
        "20.04.2026",
        {
            "HG03": 0,
            "HG04": 0,
            "R10.03": 0,
            "~interest": "0.00",
            "~changes:HG03": "07.03.:+400.00",
        },
    )
    # N6 surplus of another debtor group repays nothing
    h6 = [
        Holding("U2", B, date(2025, 1, 1), d("31.03.2026")),
        Holding("U2", C, d("01.04.2026")),
    ]
    yield (
        "N6",
        _ledger(
            _monthly((3, 4), 6, 400),
            [
                _in("a03", 400, "06.03.2026", ym=(2026, 3)),
                _in("a04", 450, "06.04.2026", ym=(2026, 4), payer=C),
                _out("r1", 50, "10.03.2026"),
            ],
            h6,
        ),
        "20.04.2026",
        {"B:HG03": 0, "B:R10.03": 50, "C:HG04": -50},
    )
    # N7 finding C: payments with a period split as on main (the PR splits p02 152,38 / 47,62)
    h7 = [
        Holding("U2", B, date(2025, 1, 1)),
        Holding("U1", B, date(2025, 1, 1), d("24.05.2026"), Decimal(50)),
        Holding("U1", C, date(2025, 1, 1), d("24.05.2026"), Decimal(50)),
        Holding("U1", B, d("25.05.2026")),
    ]
    c7 = (
        _monthly((1, 2, 4, 5, 6), 3, 40, unit="U1")
        + [_sz(4, "13.04.2026", 200, unit="U1"), _sz(5, "11.05.2026", 120, unit="U1")]
        + _monthly((2, 3, 4), 1, 400)
        + [_sz(4, "28.04.2026", 50)]
    )
    p7 = [
        _in("p03", 200, "11.01.2026", SZ, (2026, 1), unit=None, booked=3),
        _in("p01", 20, "21.01.2026", HG, (2026, 1), payer="O", unit=None, booked=1),
        _in("p00", 50, "04.05.2026", SZ, (2026, 5), payer=C, booked=0),
        _in("p02", 200, "09.07.2026", SZ, (2026, 7), unit=None, booked=2),
    ]
    yield (
        "N7",
        _ledger(c7, p7, h7),
        "31.07.2026",
        {"~split:p02": "U1 200.00", "~split:p03": "main"},
        None,
        (),
    )
    # N8 the ninth decision's ledger as WEG: the older refund first
    yield (
        "N8",
        _ledger(
            [_hg(1, "03.01.2027", 500, 2027)],
            [_out("r1", 50, "20.12.2026"), _in("p1", 500, "05.01.2027")],
        ),
        "10.01.2027",
        {"HG01/27": 50, "R20.12": 0, "~changes:HG01/27": "05.01.:+450.00"},
    )
    # N9 a receipt dated before the instalment's due date stays a credit; a later refund takes it as free money first
    yield (
        "N9",
        _ledger(
            [_hg(3, "06.03.2026", 400)],
            [_in("p1", 400, "04.03.2026"), _out("r1", 50, "20.03.2026")],
        ),
        "31.03.2026",
        {"HG03": 400, "R20.03": 0, "~interest": "1.72"},
    )
    # N10: 200 - 100 covers the refund until 6 July. 50 survives from February.
    # The other 50 bears 26 days at the model's flat rate: 50 x 6.27% x 26 / 365 = 0.22,
    # formerly 50 x 6.27% x 36 / 365 = 0.31. February keeps its 100 payment on 10 February.
    yield (
        "N10",
        _ledger(
            [_hg(2, "06.02.2026", 100)],
            [
                _in("a02", 200, "10.02.2026", ym=(2026, 2)),
                _out("r1", 100, "25.06.2026"),
                _out("o1", 50, "06.07.2026", ym=(2026, 2)),
            ],
        ),
        "31.07.2026",
        {"HG02": 0, "R25.06": 50, "~interest": "0.22",
         "~changes:R25.06": "10.02.:+50.00 25.06.:+50.00 06.07.:-50.00"},
    )
    # N11 receipt on the refund's day (the allowed same-day gap)
    yield (
        "N11",
        _ledger(
            _monthly((1,), 6, 400),
            [_out("r1", 10, "12.01.2026"), _in("p1", "33.33", "12.01.2026")],
        ),
        "21.05.2026",
        {"HG01": "376.67", "~changes:HG01": "12.01.:+23.33"},
    )
    # N12 finding A with a Storno of the receipt: the readers still agree
    a2 = _ledger(a.claims, a.payments + [_storno("s1", a.payments[2], 1)])
    yield (
        "N12 all charges",
        a2,
        "20.04.2026",
        {"HG03": 0, "HG04": 0, "SZ04": 200, "R10.04": 0},
    )
    yield "N12 levies only", a2, "20.04.2026", {"SZ04": 200, "R10.04": 50}, _levies_only


def run_worked():
    fails = []
    count = 0
    for row in worked_ledgers():
        name, ledger, D, expect = row[:4]
        visible = row[4] if len(row) > 4 else None
        units = row[5] if len(row) > 5 else ("U2",)
        count += 1
        try:
            fails += check_worked(name, ledger, D, expect, visible, units)
        except Exception as exc:  # noqa: BLE001 - a broken ledger is a failure, not a crash
            fails.append("%s D %s: %s: %s" % (name, D, type(exc).__name__, exc))
    return count, fails


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    seed = int(argv[0]) if argv else 1180
    count, failed = run_worked()
    print("worked ledgers: %d checks, %d failing" % (count, len(failed)))
    for line in failed:
        print("   FAIL", line)
    t = run_properties(seed=seed, mixed=3000, single=1500, pinned=2000)
    bad = len(failed)
    for k in sorted(t.runs):
        print("%-66s runs %6d  fails %d" % (k, t.runs[k], len(t.fails[k])))
        for f in t.fails[k][:3]:
            print("   FAIL", f)
        bad += len(t.fails[k])
    for k, v in sorted(t.notes.items()):
        print("note: %s: %d" % (k, v))
    print("PASS" if not bad else "FAIL (%d)" % bad)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
