"""Independent claim and dated-payment oracles for the #1439 decisions.

The small grid enumerates feasible paid vectors by Hall's condition and all
integer flows realizing the oldest-first vector. Random ledgers use a residual
max-flow graph to find prefix ranks and maximize each claim/lot edge in order.
Neither oracle calls the allocation engine. Golden amounts are hand computed.
"""
from __future__ import annotations

import itertools
import random
from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

import pytest

from app.engine.dunning import assemble_dunning, dunning_account, find_overdue_items, select_dunning_period
from app.engine.mietkonto import ExpectedCharge, PaymentInput, account_statement

pytestmark = pytest.mark.no_db

Z = Decimal("0.00")
SETOFF = {"KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG"}
RATES = tuple((date(y, m, 1), Decimal("1.27")) for y in range(2024, 2031) for m in (1, 7))


def money(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Charge:
    year: int
    month: int
    ptype: str
    amount: Decimal
    due: date


@dataclass(frozen=True)
class Pay:
    ptype: str
    signed: Decimal            # + IN, - OUT
    value_date: date
    year: int | None = None    # None: booked without a year
    month: int | None = None   # with year None: the month key


D = date
R = "KALTMIETE"
NK = "NK_VORAUSZAHLUNG"
H = "HAUSGELD_VORSCHUSS"


def rent_year(year, amount="500", day=3, months=range(1, 13), ptype=R):
    return [Charge(year, m, ptype, Decimal(amount), D(year, m, day)) for m in months]


def paid(year, months, amount="500", day=3, ptype=R):
    return [Pay(ptype, Decimal(amount), D(year, m, day), year, m) for m in months]


def yl(day, amount, ptype=R, mkey=None):
    return Pay(ptype, Decimal(amount), day, None, mkey)


def refund(day, principal, interest_=None, ptype=R, mkey=None):
    return (ptype, None, mkey, day), (Decimal(principal), None if interest_ is None else Decimal(interest_))


def rent(year, month, principal, interest_=None, ptype=R, day=3):
    return (ptype, year, month, D(year, month, day)), (Decimal(principal), None if interest_ is None else Decimal(interest_))


def _ledgers():
    """Hand-computed notices at 6.27% interest (base 1.27 + premium 5)."""
    out = []

    def add(name, ch, pays, ref, mode, expected, source):
        out.append((name, ch, pays, ref, mode, expected, source))

    # ---- review round 1 and 3 (WEG units: no set-off)
    hg = [Charge(y, m, H, Decimal("300"), D(y, m, 3)) for y in (2026, 2027) for m in range(1, 13) if (y, m) <= (2027, 1)]
    hp = [Pay(H, Decimal("300"), D(y, m, 3), y, m) for y in (2026, 2027) for m in range(1, 13) if (y, m) <= (2027, 1)]
    # January receipt settles the December refund, even in the 2026 cut.
    add("R1 WEG refund 20.12.26 repaid 05.01.27, plan-2026 notice", hg,
        hp + [yl(D(2026, 12, 20), -50, H), yl(D(2027, 1, 5), 50, H)], D(2027, 1, 10), "unit",
        {(D(2026, 1, 1), D(2026, 12, 31)): {}}, "round 1")
    # All booked money counts, so the 12 January receipt covers the earlier refund.
    add("R3.1c Hausgeld refund 20.12 repaid 12.01 (after D)", hg,
        hp + [yl(D(2026, 12, 20), -60, H), yl(D(2027, 1, 12), 60, H)], D(2027, 1, 10), "unit", {None: {}},
        "round 3 / decision 2")
    # ---- review round 2
    ch = rent_year(2025) + rent_year(2026) + rent_year(2027, months=[1])
    pays = paid(2025, range(1, 13)) + paid(2026, [m for m in range(1, 13) if m != 6]) + paid(2027, [1])
    pays += [yl(D(2025, 7, 31), -20), yl(D(2026, 5, 25), -50), yl(D(2026, 12, 12), 20)]
    whole = dict([refund(D(2026, 5, 25), "50.00", "2.02"), rent(2026, 6, "500.00", "19.41")])
    # The oldest refund takes the 20; June rent and the younger refund stay open (50 × 235 and 500 × 226 days).
    add("R2.1 OUT 20 31.07.25, OUT 50 25.05.26, IN 20 12.12.26, June unpaid", ch, pays, D(2027, 1, 15), "lease",
        {None: whole, (D(2025, 1, 1), D(2025, 12, 31)): {}, (D(2026, 1, 1), D(2026, 6, 30)): whole,
         (D(2026, 7, 1), D(2026, 12, 31)): {}}, "round 2")
    ch = rent_year(2026, months=range(1, 9))
    # The August payment repays the February refund even in the first-half-year cut.
    add("R2.2 refund 01.02 repaid 10.08, notice 01.01.-30.06.", ch,
        paid(2026, range(1, 9)) + [yl(D(2026, 2, 1), -80), yl(D(2026, 8, 10), 80)], D(2026, 8, 20), "lease",
        {(D(2026, 1, 1), D(2026, 6, 30)): {}}, "round 2")
    # Both payments belong to the same lease account; the refund is fully repaid.
    add("R2.3 OUT 50 scope A 10.03, IN 50 scope B 20.03 (one lease, #803)", ch,
        paid(2026, range(1, 9)) + [yl(D(2026, 3, 10), -50), yl(D(2026, 3, 20), 50)], D(2026, 8, 20), "lease",
        {None: {}}, "round 2 / #803")
    # ---- review round 3
    ch = rent_year(2026, months=range(1, 7))
    # The June receipt covers June rent even though its value date follows the reference date.
    add("R3.1a June 500 due 03.06, D 15.06, IN 500 20.06", ch, paid(2026, range(1, 6)) + [yl(D(2026, 6, 20), 500)],
        D(2026, 6, 15), "lease", {None: {}}, "round 3 / decision 2")
    # The later receipt repays the entire June refund.
    add("R3.1b refund 01.06 repaid 20.06, D 15.06", ch,
        paid(2026, range(1, 7)) + [yl(D(2026, 6, 1), -40), yl(D(2026, 6, 20), 40)], D(2026, 6, 15), "lease",
        {None: {}}, "round 3 / decision 2")
    ch = rent_year(2026) + rent_year(2027, months=[1])
    # The older refund consumes the entire 50 receipt, leaving January wholly unpaid for seven days.
    add("R3.2a OUT 20.12 IN 05.01, Jan 2027 unpaid", ch,
        paid(2026, range(1, 13)) + [yl(D(2026, 12, 20), -50), yl(D(2027, 1, 5), 50)], D(2027, 1, 10), "lease",
        {None: dict([rent(2027, 1, "500.00", "0.60")])}, "round 3")
    ch = rent_year(2026) + rent_year(2027, months=range(1, 10))
    pays = paid(2026, range(1, 13)) + paid(2027, [1, 2, 4, 5, 6, 8, 9])
    pays += [Pay(R, Decimal("440"), D(2027, 3, 3), 2027, 3), Pay(R, Decimal("560"), D(2027, 7, 3), 2027, 7)]
    # The older refund takes 23 + 27 of July surplus; March gets 33 in July (60 × 121 + 27 × 75 days).
    for label, out_day in (("R3.2b", D(2026, 12, 20)), ("R3.2c", D(2027, 1, 2))):
        add(f"{label} Mar 440 Jul 560, OUT {out_day:%d.%m.%y}, IN 23 20.02.27", ch,
            pays + [yl(out_day, -50), yl(D(2027, 2, 20), 23)], D(2027, 9, 15), "lease",
            {None: dict([rent(2027, 3, "27.00", "1.59")])}, "round 3")
    # ---- review round 4
    ch = rent_year(2026) + rent_year(2027, months=[1])
    base = paid(2026, range(1, 12)) + paid(2027, [1]) + [yl(D(2026, 12, 28), 500)]
    # The December receipt pays December rent; the January receipt covers the January refund.
    add("R4.1 Dec by yearless, IN 05.01 OUT 10.01", ch, base + [yl(D(2027, 1, 5), 100), yl(D(2027, 1, 10), -100)],
        D(2027, 1, 15), "lease", {None: {}}, "round 4")
    # The same full coverage holds with the January repayment dated after the refund.
    add("R4.1b same, OUT 10.01 IN 20.01", ch, base + [yl(D(2027, 1, 10), -100), yl(D(2027, 1, 20), 100)],
        D(2027, 1, 22), "lease", {None: {}}, "round 4")
    ch = rent_year(2024) + rent_year(2025) + rent_year(2026) + rent_year(2027, months=[1])
    base = paid(2024, [m for m in range(1, 13) if m != 5]) + paid(2025, range(1, 13)) + paid(2026, range(1, 13))
    base += paid(2027, [1]) + [yl(D(2024, 5, 3), 500), yl(D(2026, 12, 20), -50)]
    # May needs its 2024 receipt, and the January 2027 receipt covers the December refund.
    add("R4.2 May 2024 by yearless, OUT 20.12.26 IN 05.01.27", ch, base + [yl(D(2027, 1, 5), 50)],
        D(2027, 1, 10), "lease", {None: {}}, "round 4")
    # Without the January receipt the refund stays open (50 × 21 days).
    add("R4.2b same without the repayment", ch, base, D(2027, 1, 10), "lease",
        {None: dict([refund(D(2026, 12, 20), "50.00", "0.18")])}, "round 4")
    ch = rent_year(2026) + rent_year(2027, months=[1])
    # The February receipt pays February rent, and the January receipt repays December’s refund.
    add("R4.3 Feb by yearless, OUT 20.12 IN 05.01", ch,
        paid(2026, [m for m in range(1, 13) if m != 2]) + paid(2027, [1])
        + [yl(D(2026, 2, 3), 500), yl(D(2026, 12, 20), -50), yl(D(2027, 1, 5), 50)], D(2027, 1, 10), "lease",
        {None: {}}, "round 4")
    # January takes both 2026 receipts, leaving the June refund unpaid (100 × 25 days).
    add("R4.4 Jan open, IN 400 10.01, IN 100 10.06, OUT 100 20.06", rent_year(2026, months=range(1, 8)),
        paid(2026, range(2, 8)) + [yl(D(2026, 1, 10), 400), yl(D(2026, 6, 10), 100), yl(D(2026, 6, 20), -100)],
        D(2026, 7, 15), "lease", {None: dict([refund(D(2026, 6, 20), "100.00", "0.43")])}, "round 4")
    # ---- review round 5
    ch = rent_year(2026, amount="100")
    # January takes its 100 receipt; the November and January receipts together repay the refund.
    add("R5.G spare used twice", ch,
        paid(2026, range(2, 13), amount="100") + [yl(D(2026, 1, 10), 100), yl(D(2026, 6, 1), -100),
                                                   yl(D(2026, 11, 1), 50), yl(D(2027, 1, 15), 50)],
        D(2027, 1, 20), "lease", {None: {}}, "round 5")
    r5h = paid(2026, [m for m in range(1, 13) if m != 5], amount="100")
    r5h += [yl(D(2026, 4, 20), 60), yl(D(2026, 9, 18), -100), yl(D(2026, 11, 25), 100)]
    # The future refund is no claim; the two 2026 receipts cover May in full.
    add("R5.H refund after D, repaid after D", ch, r5h, D(2026, 6, 1), "lease", {None: {}}, "round 5")
    # May takes 60 + 40; the refund gets 60 in November, leaving 40 open (100 × 67 + 40 × 7 days).
    add("R5.H+ same at D 01.12.2026", ch, r5h, D(2026, 12, 1), "lease",
        {None: dict([refund(D(2026, 9, 18), "40.00", "1.20")])}, "new (prefix of R5.H)")
    ch = rent_year(2026) + rent_year(2027, months=[1])
    # The future refund takes nothing from January’s receipt.
    add("R5.L1 refund after D, Jan by yearless", ch,
        paid(2026, range(1, 13)) + [yl(D(2027, 1, 5), 500), yl(D(2027, 1, 20), -100)], D(2027, 1, 15), "lease",
        {None: {}}, "round 5")
    # The future refund takes nothing from March’s receipt.
    add("R5.L2 refund after D, March by yearless", rent_year(2026),
        paid(2026, [m for m in range(1, 13) if m != 3]) + [yl(D(2026, 3, 3), 500), yl(D(2026, 9, 1), -200)],
        D(2026, 8, 1), "lease", {None: {}}, "round 5")
    # ---- owner decisions
    ch = rent_year(2026) + rent_year(2027, months=[1])
    # Earlier unused credit is allowed to cover the January refund.
    add("Dec4 unused 2026 credit settles a 2027 refund", ch,
        paid(2026, range(1, 13)) + paid(2027, [1]) + [yl(D(2026, 12, 28), 100), yl(D(2027, 1, 10), -100)],
        D(2027, 1, 20), "lease", {None: {}}, "decision 4")
    # December credit covers the refund while January’s own receipt pays January rent.
    add("Dec4b same, January 2027 paid by a yearless 500 on 03.01.", ch,
        paid(2026, range(1, 13)) + [yl(D(2027, 1, 3), 500), yl(D(2026, 12, 28), 100), yl(D(2027, 1, 10), -100)],
        D(2027, 1, 15), "lease", {None: {}}, "decision 4 (head test)")
    ch = rent_year(2026)
    dec5 = paid(2026, [m for m in range(1, 13) if m != 3])
    dec5 += [yl(D(2026, 3, 3), 400), yl(D(2026, 5, 15), -100), yl(D(2026, 8, 15), 100)]
    # March takes 400 + 100 of 2026 receipts, leaving the refund open (100 × 139 days).
    add("Dec5 March 400, OUT 15.05, IN 15.08", ch, dec5, D(2026, 10, 1), "lease",
        {None: dict([refund(D(2026, 5, 15), "100.00", "2.39")])}, "decision 5")
    # March takes 500; the refund gets the additional 60 (100 × 91 + 40 × 48 days).
    add("Dec5+60 extra IN 60 on 15.08", ch, dec5 + [yl(D(2026, 8, 15), 60)], D(2026, 10, 1), "lease",
        {None: dict([refund(D(2026, 5, 15), "40.00", "1.89")])}, "round 5 (variant of decision 5)")
    ch = rent_year(2026) + rent_year(2027, months=[1])
    attack = paid(2026, range(1, 12)) + paid(2027, [1]) + [yl(D(2026, 12, 20), -50), yl(D(2026, 12, 28), 500)]
    # December rent takes its own 500; the refund takes the January repayment.
    add("Dec6 attack: Dec late 28.12 yearless, OUT 50 20.12, IN 50 05.01.27", ch, attack + [yl(D(2027, 1, 5), 50)],
        D(2027, 1, 10), "lease", {None: {}}, "decision 6 (main: December 50.00/2.18)")
    # Moving the repayment to December still permits full coverage.
    add("Dec6b attack, repayment on 30.12.26", ch, attack + [yl(D(2026, 12, 30), 50)], D(2027, 1, 10), "lease",
        {None: {}}, "decision 6")
    # March is fully paid and the unrepaid refund owes 100 for 139 days.
    add("Dec7 March by yearless 500, refund 100 never repaid", rent_year(2026),
        paid(2026, [m for m in range(1, 13) if m != 3]) + [yl(D(2026, 3, 3), 500), yl(D(2026, 5, 15), -100)],
        D(2026, 10, 1), "lease", {None: dict([refund(D(2026, 5, 15), "100.00", "2.39")])}, "decision 7")
    # The assigned December overpayment is available to repay the January refund.
    add("Dec8 December assigned 600, refund 100 10.01.27", ch,
        paid(2026, range(1, 12)) + paid(2026, [12], amount="600") + paid(2027, [1]) + [yl(D(2027, 1, 10), -100)],
        D(2027, 1, 20), "lease", {None: {}}, "decision 8")
    # ---- cases the rule must decide (new)
    # The older refund gets 50; January receives 450 on 5 January (500 × 1 + 50 × 6 days).
    add("Decision 9: refund 20.12.26 never repaid, Jan 2027 by yearless 500 05.01.", ch,
        paid(2026, range(1, 13)) + [yl(D(2026, 12, 20), -50), yl(D(2027, 1, 5), 500)], D(2027, 1, 10), "lease",
        {None: dict([rent(2027, 1, "50.00", "0.14")])}, "new")
    # May rent wins the due-date tie, leaving the refund open (100 × 29 days).
    add("tie: May due 03.05, refund 03.05, IN 500 10.04", rent_year(2026, months=range(1, 6)),
        paid(2026, range(1, 5)) + [yl(D(2026, 4, 10), 500), yl(D(2026, 5, 3), -100)], D(2026, 6, 1), "lease",
        {None: dict([refund(D(2026, 5, 3), "100.00", "0.50")])}, "new")
    # NK credit cannot repay rent-type refund (50 × 92 days).
    add("two types: KM refund 01.03, NK receipt 10.03", rent_year(2026, months=range(1, 7))
        + rent_year(2026, amount="100", months=range(1, 7), ptype=NK),
        paid(2026, range(1, 7)) + paid(2026, range(1, 7), amount="100", ptype=NK)
        + [yl(D(2026, 3, 1), -50), yl(D(2026, 3, 10), 50, NK)], D(2026, 6, 1), "lease",
        {None: dict([refund(D(2026, 3, 1), "50.00", "0.79")])}, "new (as main)")
    # A different month key does not prevent repayment of the same-type refund.
    add("month key: OUT 50 key 3 10.03, IN 50 no key 20.03", rent_year(2026, months=range(1, 7)),
        paid(2026, range(1, 7)) + [yl(D(2026, 3, 10), -50, mkey=3), yl(D(2026, 3, 20), 50)], D(2026, 6, 1), "lease",
        {None: {}}, "new (main: refund 50.00/0.71)")
    hg26 = [Charge(2026, m, H, Decimal("300"), D(2026, m, 3)) for m in range(1, 10)]
    # The May assigned surplus repays the same-type WEG refund.
    add("WEG decision 8: May Hausgeld 400 assigned, refund 100 01.07", hg26,
        [Pay(H, Decimal("400" if m == 5 else "300"), D(2026, m, 3), 2026, m) for m in range(1, 10)]
        + [yl(D(2026, 7, 1), -100, H)], D(2026, 10, 1), "unit", {None: {}}, "new (main: refund 100.00/1.58)")
    # A refund due today is not overdue.
    add("refund valued on D (due, not overdue)", rent_year(2026, months=range(1, 7)),
        paid(2026, range(1, 7)) + [yl(D(2026, 6, 1), -70)], D(2026, 6, 1), "lease", {None: {}}, "new")
    # The post-reference receipt lowers principal to 200 but interest runs on 500 for 12 days.
    add("receipt after D pays due rent in part", rent_year(2026, months=range(1, 7)),
        paid(2026, range(1, 6)) + [yl(D(2026, 6, 20), 300)], D(2026, 6, 15), "lease",
        {None: dict([rent(2026, 6, "200.00", "1.03")])}, "new (as main)")
    october = rent_year(2026, months=range(1, 11))
    november = paid(2026, range(1, 10)) + paid(2026, [11])
    as_of = D(2026, 12, 1)
    nk = yl(D(2026, 6, 1), -10, NK)
    add("P0", october, november, as_of, "lease", {None: {}}, "#806")
    add("P1", october, november + [nk], as_of, "lease",
        {None: dict([refund(nk.value_date, "10.00", "0.31", NK)])}, "#806")
    add("P2", october, november + [yl(D(2026, 12, 2), -50)], as_of, "lease", {None: {}}, "#806")
    june = rent_year(2026, months=range(1, 7))
    add("P3", june, paid(2026, range(1, 6)) + [Pay(R, Decimal(500), D(2026, 6, 3), 2026, 7),
        yl(D(2026, 7, 1), -50), yl(D(2026, 7, 15), 50)], D(2026, 8, 1), "lease", {None: {}}, "#806")
    annual = [Pay(R, Decimal(3000), D(2026, 1, 5), 2026)]
    add("L0", june, annual, D(2026, 7, 1), "lease", {None: {}}, "#806")
    add("L1", june, annual + [nk, yl(D(2026, 6, 2), 10, NK)], D(2026, 7, 1), "lease", {None: {}}, "#806")
    return out



def extract(charges, pays, ref, mode):
    """Claims and lots per type, written without the model: {ptype: (claims, lots, rent_edges)}.
    claim: dict(id, kind, year, month, due, q); lot: dict(id, year, day, amount)."""
    out = {}
    for ptype in sorted({c.ptype for c in charges} | {p.ptype for p in pays}):
        soll, paid, dated, due = {}, {}, {}, {}
        for c in charges:
            if c.ptype == ptype:
                k = (c.year, c.month)
                soll[k] = soll.get(k, Z) + Decimal(c.amount)
                due[k] = c.due
        day_net = {}
        for p in pays:
            if p.ptype != ptype:
                continue
            if p.year is None:
                day_net[(p.month, p.value_date)] = day_net.get((p.month, p.value_date), Z) + Decimal(p.signed)
            else:
                k = (p.year, p.month)
                paid[k] = paid.get(k, Z) + Decimal(p.signed)
                dated.setdefault(k, []).append((p.value_date, Decimal(p.signed)))
                due.setdefault(k, date(p.year, p.month or 1, 1))
        claims, lots = [], []
        for k in set(soll) | set(paid):
            gap = soll.get(k, Z) - paid.get(k, Z)
            if gap > 0 and due[k] <= ref:
                claims.append(dict(id=("pos", ptype, k[0], k[1]), kind=0, year=k[0], month=k[1], due=due[k], q=gap))
            elif gap < 0:
                # A missing charge allows annual set-off only.
                running, excess = Z, Z
                for day in sorted({d for d, _ in dated[k]}):
                    running += sum((a for d, a in dated[k] if d == day), Z)
                    step = max(Z, running - soll.get(k, Z)) - excess
                    assert step >= 0, "generator makes no assigned OUT"
                    if step:
                        lots.append(dict(id=("pos", ptype, k[0], k[1], day), year=k[0], day=day, amount=step,
                                         annual_only=soll.get(k, Z) <= 0))
                    excess += step
        for (mkey, day), net in day_net.items():
            if net > 0:
                lots.append(dict(id=("yl", ptype, mkey, day), year=day.year, day=day, amount=net))
            elif net < 0 and day <= ref:
                claims.append(dict(id=("refund", ptype, mkey, day), kind=1, year=None, month=mkey, due=day, q=-net))
        claims.sort(key=lambda c: (c["due"], c["kind"], (c["year"] or 0, c["month"] or 0) if c["kind"] == 0
                                   else (0, c["month"] or 0)))
        lots.sort(key=lambda lot: (lot["day"], lot["id"][0] != "yl", lot["year"],
                                   (lot["id"][3] or 0) if lot["id"][0] == "pos" else (lot["id"][2] or 0)))
        out[ptype] = (claims, lots, mode == "lease" and ptype in SETOFF)
    return out


def allowed(claim, lot, rent_edges) -> bool:
    if claim["kind"] == 1:
        return not lot.get("annual_only")
    return rent_edges and lot["year"] == claim["year"]


# ------------------------------------------------------------------------------------------- max-flow oracle
class Flow:
    """Edmonds-Karp on integer cents."""

    def __init__(self):
        self.cap = {}
        self.adj = {}

    def edge(self, u, v, c):
        self.adj.setdefault(u, set()).add(v)
        self.adj.setdefault(v, set()).add(u)
        self.cap[(u, v)] = self.cap.get((u, v), 0) + c
        self.cap.setdefault((v, u), 0)

    def augment(self, s, t, limit=None) -> int:
        total = 0
        while limit is None or total < limit:
            prev = {s: None}
            queue = deque([s])
            while queue and t not in prev:
                u = queue.popleft()
                for v in self.adj.get(u, ()):
                    if v not in prev and self.cap[(u, v)] > 0:
                        prev[v] = u
                        queue.append(v)
            if t not in prev:
                return total
            path, v = [], t
            while prev[v] is not None:
                path.append((prev[v], v))
                v = prev[v]
            push = min(self.cap[e] for e in path)
            if limit is not None:
                push = min(push, limit - total)
            for u, v in path:
                self.cap[(u, v)] -= push
                self.cap[(v, u)] += push
            total += push
        return total


def cents(x: Decimal) -> int:
    return int((x * 100).to_integral_value())


def oracle(claims, lots, rent_edges):
    """Least open total and each claim's lexicographic share (prefix ranks), lots merged by equal neighbourhood."""
    g = Flow()
    groups = {}
    for lot in lots:
        node = ("annual" if lot.get("annual_only") else "shared", lot["year"])
        groups[node] = groups.get(node, 0) + cents(lot["amount"])
    for node, amount in groups.items():
        g.edge("S", node, amount)
    share = {}
    for c in claims:
        for node in groups:
            if allowed(c, {"annual_only": node[0] == "annual", "year": node[1]}, rent_edges):
                g.edge(node, c["id"], 10 ** 12)
        g.edge(c["id"], "T", cents(c["q"]))
        share[c["id"]] = g.augment("S", "T")
    open_total = sum(cents(c["q"]) for c in claims) - sum(share.values())
    # A second graph has an individual node per dated lot. Saturate all
    # required claim shares, then maximize each allowed edge in claim/lot
    # order by sending residual flow around cycles. Removing a maximized
    # edge freezes it while the later edges are optimized.
    graph = Flow()
    for lot in lots:
        graph.edge("S", lot["id"], cents(lot["amount"]))
    edges = []
    for c in claims:
        graph.edge(c["id"], "T", share[c["id"]])
        for lot in lots:
            if allowed(c, lot, rent_edges) and share[c["id"]]:
                edge = lot["id"], c["id"]
                graph.edge(*edge, min(cents(lot["amount"]), share[c["id"]]))
                edges.append(edge)
    assert graph.augment("S", "T") == sum(share.values())
    flow = {}
    for lot, claim in edges:
        available = graph.cap[lot, claim]
        assigned = graph.cap[claim, lot]
        graph.cap[lot, claim] = graph.cap[claim, lot] = 0
        assigned += graph.augment(claim, lot, available)
        if assigned:
            flow[lot, claim] = Decimal(assigned) / 100
    return open_total, share, flow


# ------------------------------------------------------------------------------------------- exhaustive small grid
def brute(claims, lots, rent_edges, unit=Decimal("50")):
    """Minimum open, lexicographic maximum paid vector, and the lexicographic maximum flow realising it."""
    qs = [int(c["q"] / unit) for c in claims]
    amounts = [int(lot["amount"] / unit) for lot in lots]
    assert all(Decimal(q) * unit == c["q"] for q, c in zip(qs, claims))
    assert all(Decimal(a) * unit == lot["amount"] for a, lot in zip(amounts, lots))
    n = len(claims)
    nbr = [[j for j, lot in enumerate(lots) if allowed(c, lot, rent_edges)] for c in claims]
    subsets = []
    for mask in range(1, 1 << n):
        members = [i for i in range(n) if mask >> i & 1]
        cover = set().union(*(nbr[i] for i in members))
        subsets.append((members, sum(amounts[j] for j in cover)))
    best_total, lexmax = -1, None
    for xs in itertools.product(*(range(q, -1, -1) for q in qs)):
        if all(sum(xs[i] for i in members) <= cap for members, cap in subsets):
            if lexmax is None:
                lexmax = xs                                     # descending order: the first feasible is lexmax
            best_total = max(best_total, sum(xs))
    best = None

    def walk(i, left, rows):
        nonlocal best
        if i == n:
            key = tuple(v for row in rows for v in row)
            if best is None or key > best:
                best = key
            return
        options = nbr[i]

        def split(k, need, row):
            if k == len(options):
                if need == 0:
                    for j, v in zip(options, row):
                        left[j] -= v
                    full = [0] * len(lots)
                    for j, v in zip(options, row):
                        full[j] = v
                    walk(i + 1, left, rows + [full])
                    for j, v in zip(options, row):
                        left[j] += v
                return
            for v in range(min(need, left[options[k]]), -1, -1):
                split(k + 1, need - v, row + [v])
        split(0, lexmax[i], [])
    walk(0, list(amounts), [])
    flow = {}
    for i, c in enumerate(claims):
        for j, lot in enumerate(lots):
            v = best[i * len(lots) + j]
            if v:
                flow[(lot["id"], c["id"])] = Decimal(v) * unit
    return sum(qs) - best_total, lexmax, flow


def grid():
    """Lease (rent 100 a month) and WEG unit: March 2026, December 2026, January 2027, each paid, short 50, unpaid
    or paid 150 ten days late; up to two bookings without a year of +-50/+-100 on six days; two reference dates."""
    days = [date(2026, 3, 3), date(2026, 5, 15), date(2026, 12, 20), date(2026, 12, 28), date(2027, 1, 5),
            date(2027, 1, 20)]
    events = [(d, a) for d in days for a in (-100, -50, 50, 100)]
    months = [(2026, 3), (2026, 12), (2027, 1)]
    for mode, ptype, refs in (("lease", R, (date(2027, 1, 15), date(2026, 6, 1))), ("unit", H, (date(2027, 1, 15),))):
        for states in itertools.product(range(4), repeat=3):
            charges = [Charge(y, m, ptype, Decimal(100), date(y, m, 3)) for y, m in months]
            pays = []
            for (y, m), s in zip(months, states):
                if s == 0:
                    pays.append(Pay(ptype, Decimal(100), date(y, m, 3), y, m))
                elif s == 1:
                    pays.append(Pay(ptype, Decimal(50), date(y, m, 3), y, m))
                elif s == 3:
                    pays.append(Pay(ptype, Decimal(150), date(y, m, 13), y, m))
            for k in range(3):
                for combo in itertools.combinations_with_replacement(events, k):
                    extra = [Pay(ptype, Decimal(a), d) for d, a in combo]
                    for ref in refs:
                        yield charges, pays + extra, ref, mode




def _day(rng, start, end):
    return start + timedelta(days=rng.randint(0, max(0, (end - start).days)))


def _amount(rng, base):
    if rng.random() < 0.08:
        return Decimal(rng.randint(100, 9999)) / 100
    return Decimal(rng.choice([20, 50, 100, 200, int(base), rng.randint(1, 60) * 10]))


def gen(rng, *, mode="lease", types=(R,), style="plain", mkeys=False):
    """Generate assigned under-, over-, late and split payments; money without a year in
    the next year and after the reference date; refunds repaid within the year, across it, in part, several at once."""
    y0 = rng.choice([2024, 2025])
    last = y0 + rng.choice([0, 1, 1, 2])
    first_month = rng.choice([1, 1, 1, 3, 7]) if last > y0 else 1
    dday = rng.choice([1, 3, 3, 5])
    start, end = date(y0, first_month, 1), date(last, 12, 31)
    ref = _day(rng, start + timedelta(days=20), end - timedelta(days=30)) if style == "late" else _day(
        rng, date(last, 1, 15), date(last, 12, 28))
    tail = end + timedelta(days=rng.choice([0, 0, 30, 75]))
    charges, pays = [], []

    def key():
        return rng.choice([None, None, 3, 7]) if mkeys else None

    for ptype in types:
        amount = Decimal(rng.choice([300, 450, 500, 720])) if ptype != NK else Decimal(rng.choice([80, 120]))
        dues = []
        for y in range(y0, last + 1):
            for m in range(first_month if y == y0 else 1, 13):
                due = date(y, m, dday)
                dues.append(due)
                charges.append(Charge(y, m, ptype, amount, due))
                r = rng.random()
                vd = min(max(due + timedelta(days=rng.randint(-2, 5)), start), end)
                if r < 0.55:
                    pays.append(Pay(ptype, amount, vd, y, m))
                elif r < 0.66:
                    pass
                elif r < 0.75:
                    pays.append(Pay(ptype, max(Decimal(10), amount - Decimal(rng.choice([10, 50, 100, int(amount) // 2]))), vd, y, m))
                elif r < 0.84:
                    pays.append(Pay(ptype, amount + Decimal(rng.choice([10, 50, 100, 200])), vd, y, m))
                elif r < 0.94:
                    pays.append(Pay(ptype, amount, min(due + timedelta(days=rng.randint(10, 60)), end), y, m))
                else:
                    pays.append(Pay(ptype, amount / 2, vd, y, m))
                    pays.append(Pay(ptype, amount / 2, min(vd + timedelta(days=rng.randint(1, 40)), end), y, m))
        for _ in range(rng.choice([0, 1, 1, 2, 3, 4])):
            day = rng.choice(dues) if rng.random() < 0.15 else _day(rng, start, tail)
            pays.append(Pay(ptype, _amount(rng, amount), day, None, key()))
        if style == "free":
            continue
        outs = []
        n_out = {"plain": rng.choice([0, 1, 1, 2, 3]), "within": rng.choice([1, 1, 2, 3]), "repay": rng.choice([1, 1, 2]),
                 "multi": rng.choice([2, 2, 3]), "late": rng.choice([1, 2, 3])}[style]
        for _ in range(n_out):
            out = _amount(rng, amount)
            day = rng.choice(dues) if rng.random() < 0.1 else _day(rng, start, tail - timedelta(days=1))
            k = key()
            outs.append((day, out, k))
            pays.append(Pay(ptype, -out, day, None, k))
            if rng.random() < 0.12:
                pays.append(Pay(ptype, _amount(rng, amount), day, None, k))
        if style == "within":
            for day, out, k in outs:
                back = _day(rng, day + timedelta(days=1), date(day.year, 12, 31))
                if back > day:
                    pays.append(Pay(ptype, out + Decimal(rng.choice([0, 0, 10, 100, -10])), back, None, k))
        elif style in ("repay", "late"):
            for day, out, k in outs:
                share = Decimal(rng.choice(["0", "0.3", "0.5", "1", "1", "1.2"]))
                parts = rng.choice([1, 1, 2])
                for _ in range(parts):
                    if share:
                        pays.append(Pay(ptype, money(out * share / parts), day + timedelta(days=rng.randint(1, 120)),
                                          None, k))
        elif style == "multi":
            total = sum((o for _, o, _ in outs), Z)
            last_out = max(d for d, _, _ in outs)
            pays.append(Pay(ptype, total + Decimal(rng.choice([0, 0, -30, 50])),
                              last_out + timedelta(days=rng.randint(1, 90)), None, outs[-1][2]))
    return charges, pays, ref, mode


def has_refund(pays) -> bool:
    nets = Counter()
    for p in pays:
        if p.year is None:
            nets[(p.ptype, p.month, p.value_date)] += p.signed
    return any(v < 0 for v in nets.values())



# Engine adapter and property assertions. The oracles above operate only on
# the synthetic input ledger and implement neither engine algorithm.
def inputs(charges, pays):
    return (
        [ExpectedCharge(c.year, c.month, c.ptype, c.amount, due_date=c.due) for c in charges],
        [PaymentInput(UUID(int=i), p.ptype, "IN" if p.signed >= 0 else "OUT", abs(p.signed), p.year, p.month,
                      value_date=p.value_date) for i, p in enumerate(pays, 1)],
    )


def allocate(led):
    charges, pays, ref, mode = led
    return dunning_account(*inputs(charges, pays), as_of=ref, set_off_surplus=mode == "lease", include_payment_dates=True)


def notice_rows(account, ref, period=None):
    if period is not None:
        account = select_dunning_period(account, period)
    items = find_overdue_items(list(account.open_items), ref)
    notice = assemble_dunning(items, 0, ref, rate_periods=RATES, premium=5)
    if notice is None:
        return {}
    rows = {(r["payment_type"], r["period_year"] or None, r["period_month"], date.fromisoformat(r["due_date"])):
            (Decimal(r["principal"]), Decimal(r["interest"])) for r in notice.interest_snapshot["items"]}
    assert len(rows) == len(items)
    assert sums(rows) == (notice.principal_amount, notice.interest_amount)
    return rows


def sums(rows):
    return tuple(sum((v[i] for v in rows.values()), Z) for i in range(2))


def test_assigned_payment_for_a_chargeless_month_leaves_the_refund_open():
    ref = D(2026, 8, 1)
    charges = rent_year(2026, "300", months=[4], ptype=H)
    pays = paid(2026, [4, 5], "300", ptype=H) + [yl(D(2026, 7, 1), -100, H)]
    account = allocate((charges, pays, ref, "unit"))
    assert notice_rows(account, ref) == dict([refund(D(2026, 7, 1), 100, "0.53", H)])


def test_next_year_prepayment_without_its_charge_leaves_the_refund_open():
    ref = D(2026, 12, 31)
    pays = paid(2026, [12]) + [Pay(R, Decimal("500"), D(2026, 12, 28), 2027, 1), yl(D(2026, 12, 20), -100)]
    account = allocate((rent_year(2026, months=[12]), pays, ref, "lease"))
    assert notice_rows(account, ref) == dict([refund(D(2026, 12, 20), 100, "0.19")])


def test_known_charge_supplies_only_its_surplus_to_the_refund():
    ref = D(2027, 1, 20)
    pays = paid(2026, [12], "600") + [yl(D(2027, 1, 10), -150)]
    account = allocate((rent_year(2026, months=[12]), pays, ref, "lease"))
    assert notice_rows(account, ref) == dict([refund(D(2027, 1, 10), 50, "0.09")])


def _golden_cases():
    for name, charges, pays, ref, mode, expectations, source in _ledgers():
        for period, expected in expectations.items():
            yield pytest.param((charges, pays, ref, mode), period, expected,
                               id=f"{name} / {period or 'whole account'} ({source})")


@pytest.mark.parametrize("ledger,period,expected", list(_golden_cases()))
def test_notice_matches_the_review_and_owner_decision_ledgers(ledger, period, expected):
    assert notice_rows(allocate(ledger), ledger[2], period) == expected


def identity(item):
    if item.period_year is not None:
        return "pos", item.payment_type, item.period_year, item.period_month
    return "refund", item.payment_type, item.period_month, item.due_date


def claim_rows(account):
    rows = {}
    for item in account.open_items:
        if item.period_year is None and item.due_date is None:
            continue  # receipt-only credits are not claims
        key = identity(item)
        assert key not in rows
        rows[key] = item
    return rows


def assert_optimum(ledger, account, *, exhaustive):
    """Check every due claim, even the fully paid ones, and its allocated dates.

    Compare assigned and newly allocated dated changes separately. The public
    API presents changes by day, so sums by date are the observable part of the
    exact optimal lot assignment. The witness verifies the allowed edges and
    each lot's capacity, including when lots of different origins share a day.
    """
    _, payments, ref, _ = ledger
    assigned = {}
    for p in payments:
        if p.year is not None:
            dates = assigned.setdefault(("pos", p.ptype, p.year, p.month), Counter())
            dates[p.value_date] += p.signed
    items = claim_rows(account)
    # Check the money left at each source too. A transfer must debit the
    # right year and payment day even when two lots have the same value date.
    credits = Counter()
    for item in account.open_items:
        if item.period_year is None and item.due_date is None:
            for day, amount in item.payment_changes:
                credits["yl", item.payment_type, item.period_month, day] += amount
    assert sum((item.ist for item in account.open_items), Z) == sum((p.signed for p in payments), Z)
    want_open = Z
    expected_rows = {}
    for claims, lots, rent_edges in extract(*ledger).values():
        if exhaustive:
            low, paid, flow = brute(claims, lots, rent_edges)
            shares = {c["id"]: cents(Decimal(x) * 50) for c, x in zip(claims, paid)}
            minimum = Decimal(low) * 50
        else:
            low, shares, flow = oracle(claims, lots, rent_edges)
            minimum = Decimal(low) / 100
        want_open += minimum
        by_lot = {lot["id"]: lot for lot in lots}
        by_claim = {c["id"]: c for c in claims}
        used = Counter()
        paid_by_date = {}
        for (lot_id, claim_id), amount in flow.items():
            lot = by_lot[lot_id]
            assert allowed(by_claim[claim_id], lot, rent_edges)
            used[lot_id] += amount
            paid_by_date.setdefault(claim_id, Counter())[lot["day"]] += amount
        assert all(amount <= by_lot[lot_id]["amount"] for lot_id, amount in used.items())
        for key, lot in by_lot.items():
            left = lot["amount"] - used[key]
            if key[0] == "yl":
                assert credits[key] == left
            else:
                position, day = key[:-1], key[-1]
                retained = dict(items[position].payment_changes).get(day, Z)
                assert retained == assigned[position][day] - used[key]
        got_open = Z
        for c in claims:
            key = c["id"]
            item = items[key]
            paid = Decimal(shares[key]) / 100
            open_amount = c["q"] - paid
            assert item.open_amount == open_amount, (key, item.open_amount, open_amount)
            assert item.soll - item.ist == open_amount
            got_open += item.open_amount
            dates = paid_by_date.get(key, Counter())
            assert sum(dates.values(), Z) == paid
            changes = dates + assigned.get(key, Counter())
            observed = Counter()
            for day, delta in item.payment_changes:
                observed[day] += delta
            assert observed == changes, (key, observed, changes)
            if open_amount and c["due"] < ref:
                # At the fixed rate, a payment stops interest on its value day.
                # An after-reference payment reduces principal but not elapsed interest.
                running = open_amount + sum((a for day, a in changes.items() if day > c["due"]), Z)
                prior = c["due"] + timedelta(days=1)
                amount_days = Z
                for day, delta in sorted(changes.items()):
                    if c["due"] < day <= ref:
                        amount_days += running * (day - prior).days
                        running -= delta
                        prior = day
                amount_days += running * ((ref + timedelta(days=1)) - prior).days
                interest = money(amount_days * Decimal("6.27") / 36500)
                expected_rows[(key[1], c["year"], c["month"], c["due"])] = (open_amount, interest)
        assert got_open == minimum
    rows = notice_rows(account, ref)
    if want_open == 0:
        assert rows == {}  # a balanceable account is never dunned
    assert rows == expected_rows
    return rows


@pytest.mark.parametrize("mode", ["lease", "unit"])
def test_every_small_ledger_matches_the_exhaustive_optimum(mode):
    count = 0
    for ledger in grid():
        if ledger[3] != mode:
            continue
        count += 1
        try:
            assert_optimum(ledger, allocate(ledger), exhaustive=True)
        except AssertionError as error:
            raise AssertionError(f"Grid ledger {count}: {ledger}") from error
    assert count == (41600 if mode == "lease" else 20800)


def random_ledgers(seed):
    rng = random.Random(seed)
    batches = [
        ("free", 900, {}), ("free", 300, {"types": (R, NK)}),
        ("free", 300, {"mode": "unit", "types": (H,)}),
        ("plain", 900, {}), ("within", 450, {}), ("repay", 900, {}),
        ("multi", 450, {}), ("late", 900, {}), ("repay", 300, {"types": (R, NK)}),
        ("repay", 450, {"mode": "unit", "types": (H,)}), ("repay", 300, {"mkeys": True}),
    ]
    for style, n, options in batches:
        for _ in range(n):
            yield gen(rng, style=style, **options)


def assert_unrelated_refunds(charges, pays, ref, rows):
    # A fresh month key avoids netting against an existing receipt. Repay in
    # a later year with no rent so the receipt cannot itself settle rent.
    day = ref - timedelta(days=1)
    other = "HK_VORAUSZAHLUNG"
    for extra in (
        [yl(ref + timedelta(days=1), -50, mkey=11)],
        [yl(day, -50, mkey=11), yl(D(ref.year + 2, 1, 1), 50, mkey=11)],
        [yl(day, -50, mkey=11), yl(day, 50, mkey=11)],
        [yl(day, -50, other)],
    ):
        actual = notice_rows(allocate((charges, pays + extra, ref, "lease")), ref)
        assert {k: v for k, v in actual.items() if k[1] is not None} == rows


def test_chargeless_assignments_match_flow_and_annual_set_off():
    rng = random.Random(14395)
    for i in range(600):
        charges, pays, ref, mode = gen(rng, style="free" if i < 300 else "repay", types=(R, NK))
        # Remove the first month's charges, leaving assigned payments before
        # the lease starts. Also book a payment for a year without a month.
        first = charges[0]
        charges = [c for c in charges if (c.year, c.month) != (first.year, first.month)]
        pays.append(Pay(rng.choice((R, NK)), Decimal(rng.choice((50, 250, 500))), first.due, ref.year))
        ledger = charges, pays, ref, mode
        account = allocate(ledger)
        rows = assert_optimum(ledger, account, exhaustive=False)
        assert_invariants(ledger, account, rows)


def assert_invariants(ledger, account, rows):
    charges, pays, ref, mode = ledger
    if not has_refund(pays):
        ordinary = account_statement(*inputs(charges, pays), as_of=ref, set_off_surplus=mode == "lease",
                                     include_payment_dates=True)
        assert rows == notice_rows(ordinary, ref)
        if mode == "lease":
            assert_unrelated_refunds(charges, pays, ref, rows)
    # Splitting and shuffling a payment preserve the complete notice.
    shuffled = list(pays)
    random.Random(len(pays)).shuffle(shuffled)
    assert notice_rows(allocate((charges, shuffled, ref, mode)), ref) == rows
    split = list(pays)
    if split:
        p = split.pop(random.Random(len(pays) + 1).randrange(len(split)))
        first = money(p.signed / 3)
        split.extend([replace(p, signed=first), replace(p, signed=p.signed - first)])
        assert notice_rows(allocate((charges, split, ref, mode)), ref) == rows
    years = sorted({c.year for c in charges} | {p.value_date.year for p in pays})
    joined = {}
    for y in years:
        for period in ((date(y, 1, 1), date(y, 6, 30)), (date(y, 7, 1), date(y, 12, 31))):
            cut = notice_rows(account, ref, period)
            assert not joined.keys() & cut.keys()
            joined.update(cut)
    assert joined == rows
    # Extra receipts cannot increase principal or interest, even when valued after D.
    rr = random.Random(len(pays) * 7 + 3)
    ptype = rr.choice(sorted({c.ptype for c in charges}))
    extra = Pay(ptype, Decimal(rr.choice([20, 50, 100, 300])), _day(rr, date(years[0], 1, 1), ref + timedelta(days=90)))
    more = notice_rows(allocate((charges, pays + [extra], ref, mode)), ref)
    assert all(new <= old for new, old in zip(sums(more), sums(rows)))
    # Later reference dates preserve every earlier claim's paid amount.
    later = ref + timedelta(days=rr.randint(1, 200))
    now = claim_rows(account)
    then = claim_rows(allocate((charges, pays, later, mode)))
    for claims, _, _ in extract(*ledger).values():
        for c in claims:
            assert then[c["id"]].open_amount == now[c["id"]].open_amount


@pytest.mark.parametrize("seed", [14393, 14394])
def test_random_ledgers_match_the_max_flow_and_preserve_invariants(seed):
    count = 0
    for ledger in random_ledgers(seed):
        count += 1
        try:
            account = allocate(ledger)
            rows = assert_optimum(ledger, account, exhaustive=False)
            assert_invariants(ledger, account, rows)
        except AssertionError as error:
            raise AssertionError(f"Random ledger {seed}/{count}: {ledger}") from error
    assert count == 6150
