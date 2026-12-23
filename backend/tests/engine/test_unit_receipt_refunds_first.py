"""Reference-date ledgers for unit receipts (#1180). Dates are MMDD in 2026 or 1MMDD in 2027."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import product

import pytest
from hypothesis import given, seed, settings, strategies as st

from app.engine.dunning import OverdueItem, _interest_item
from app.engine.mietkonto import ExpectedCharge, OpenItem, PaymentInput
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import KIND_HAUSGELD, KIND_LEVY, OwnSoll, UnitCredit, credit_to_units, settle_unit, unit_account
from tests.engine import model1180 as model
from tests.engine.test_unit_receipt_oracle import Engine, compare
from tests.engine.test_unit_account import BERND as B, CARLA as C, DORA, HELD, MEA, START, U2, U3, credit_inputs, pay

pytestmark = pytest.mark.no_db
HG, SZ = "HAUSGELD_VORSCHUSS", "SONDERZAHLUNG"
SOLO = [OwnerPeriodInput(U2, B, START, None, Decimal(100))]


def day(n):
    return date(2026 + n // 10000, n // 100 % 100, n % 100)


def charge(n, amount=400, kind=HG):
    d = day(n)
    return ExpectedCharge(d.year, d.month, kind, Decimal(amount), due_date=d)


def row(n, amount, kind=HG, month=None, payer=B, unit=U2):
    return pay(payer, kind, abs(amount), day(n), year=day(n).year if month else None,
               month=month, unit=unit, out=amount < 0)


def reverse(p):
    return pay(p.payer, p.payment_type, p.amount, p.value_date, out=p.direction == "IN",
               unit=p.unit_id, reverses=p.payment_id)


def account_at(unit, payments, claims, holdings, *, as_of, for_dunning, charges=None):
    soll = []
    for uid, rows in claims.items():
        for c in rows:
            for h in holdings:
                if h.unit_id == uid and h.valid_from <= c.due_date <= (h.valid_to or date.max):
                    kind = KIND_LEVY if c.payment_type == SZ else KIND_HAUSGELD
                    soll.append(OwnSoll(h.owner_profile_id, uid, kind, c.period_year, c.period_month,
                                        c.due_date, c.amount * h.mea_share / 100))
    split = credit_to_units(payments, soll, holdings, MEA, claims)
    inputs = credit_inputs(unit, payments, split)
    held = [h for h in holdings if h.unit_id == unit]
    if charges is None:
        charges = claims[unit]
    settled = settle_unit(inputs, claims[unit], held, as_of=as_of)
    account = unit_account(charges, settled, held, as_of=as_of, period=(START, day(11231)),
                           for_dunning=for_dunning, include_payment_dates=True)
    return {(i.period_year, i.period_month, i.payment_type, i.due_date): i for i in account.open_items}


def ledger(d, claims, payments, *, held=SOLO, unit=U2, charges=None, display=False):
    return account_at(unit, payments, claims if isinstance(claims, dict) else {unit: claims}, held,
                      as_of=day(d), for_dunning=not display, charges=charges)


def check(items, expected):
    """Nonzero principal by due day, including future instalments but excluding future refunds in the caller."""
    actual = [(i.due_date, i.open_amount) for i in items.values() if i.open_amount > 0 and
              (i.period_year or i.is_due)]
    assert sorted(actual) == sorted((day(n), amount) for n, amount in expected.items())


def changes(items, n, expected):
    item, = [i for i in items.values() if i.due_date == day(n)]
    assert item.payment_changes == tuple((day(d), amount) for d, amount in expected)
    return item


def credit(items, amount, month=None):
    assert [(i.period_month, i.open_amount) for i in items.values() if i.open_amount < 0] == [(month, -amount)]


MARCH = [charge(306)]
SPRING = MARCH + [charge(406)]
REFUND = row(310, -50)
RECEIPT = row(318, 50)
PLAN = [charge(m * 100 + 6) for m in range(1, 13)]
LEVIES = [charge(601, 200, SZ), charge(701, 200, SZ)]


@pytest.mark.parametrize("d,amount", [(309, 350), (320, 400)])
def test_l1(d, amount):
    check(ledger(d, MARCH, [REFUND, RECEIPT]), {306: amount})


def test_l2():
    payments = [REFUND, row(315, -30)]
    months = {106: 400, 206: 400, 306: 400}
    check(ledger(320, PLAN[:3], payments), {**months, 310: 50, 315: 30})
    check(ledger(320, PLAN[:3], payments + [RECEIPT]), {**months, 315: 30})


@pytest.mark.parametrize("d", [1215, 1221])
def test_l3(d):
    items = ledger(d, [charge(1206)], [row(1210, 400), row(1220, -50)])
    check(items, {} if d == 1215 else {1206: 50})
    if d == 1221:
        changes(items, 1206, [(1210, 400), (1221, -50)])


@pytest.mark.parametrize("april", [False, True], ids=["L4", "L4b"])
def test_l4(april):
    claims = [charge(615, 600, SZ), charge(625, 2000, SZ)]
    if april:
        claims.append(charge(415, 300, SZ))
    payments = [row(615, 6000, SZ, 5, unit=None)]
    check(ledger(626, claims, payments), {415: 300, 615: 600, 625: 2000} if april else {})
    credit(ledger(626, claims, payments, display=True), 6000 if april else 3400, 5 if april else 6)


def test_l5():
    held = [replace(h, valid_to=day(331)) for h in HELD[:2]] + [replace(SOLO[0], valid_from=day(401))]
    payments = [REFUND, row(406, 400, month=4)]
    check(ledger(420, SPRING, payments, held=held), {306: 400, 310: 50})
    check(ledger(420, SPRING, payments + [row(418, 50)], held=held), {306: 400})


def levy_variants(d):
    # U3 alone has levy weight (200). The refund adds nothing.
    refund = row(610, -50, SZ, unit=U3)
    receipt = row(705, 50, SZ, unit=U3)
    return [ledger(d, {U2: [], U3: LEVIES[:1]}, [refund, replace(receipt, unit_id=u)], held=HELD, unit=U3)
            for u in (U3, None)]


@pytest.mark.parametrize("d", [609, 701])
def test_l6_named_equals_unnamed(d):
    named, unnamed = levy_variants(d)
    assert named == unnamed


@pytest.mark.parametrize("d,amount", [(609, 150), (701, 200)])
def test_l6_principal(d, amount):
    for items in levy_variants(d):
        check(items, {601: amount})


@pytest.mark.parametrize("d", [401, 1001])
def test_l7(d):
    claims = [charge(100*m+3, 500) for m in range(1, 13)]
    payments = [row(100*m+3, 500, month=m if m != 3 else None) for m in range(1, 13)]
    items = ledger(d, claims, payments + [row(515, -100)])
    check(items, {} if d == 401 else {303: 100})
    if d == 1001:
        i = changes(items, 303, [(303, 500), (516, -100)])
        overdue = OverdueItem(2026, 3, HG, i.soll, i.ist, i.open_amount, i.due_date, i.payment_changes)
        interest = _interest_item(overdue, day(d), {day(101): Decimal("1.27"), day(701): Decimal("1.27")}, 5)
        assert [(s["start"], s["principal"]) for s in interest["segments"]] == [("2026-05-16", "100.00")]
        assert interest["segments"][0]["end"] == "2026-10-01"


@pytest.mark.parametrize("d", [312, 320, 410])
def test_l8(d):
    payments = [row(306, 400, month=3), REFUND, row(315, -30), row(408, 60)]
    check(ledger(d, SPRING, payments), {406: 390} if d == 312 else {406: 400, 315: 20})


@pytest.mark.parametrize("d", [415, 430])
def test_l9(d):
    items = ledger(d, SPRING, [row(306, 450, month=3), row(407, 400), row(410, -50), row(420, -30)])
    check(items, {} if d == 415 else {406: 30})
    if d == 430:
        changes(items, 406, [(407, 400), (421, -30)])


def test_l10():
    p = row(715, 400, SZ)
    check(ledger(720, LEVIES, [p]), {})
    check(ledger(720, LEVIES, [p, reverse(p)]), {601: 200, 701: 200})
    check(ledger(320, MARCH, [REFUND, RECEIPT, reverse(REFUND)]), {306: 350})
    check(ledger(320, MARCH, [REFUND, RECEIPT, reverse(RECEIPT)]), {306: 400, 310: 50})


def test_l11():
    for d in (1231, 10110):
        check(ledger(d, [charge(1201, 200, SZ)], [row(10105, 200, SZ)]), {})
    months = [100*m+6 for m in range(1, 13)] + [10106]
    paid = [row(n, 300, month=day(n).month) for n in months]
    check(ledger(10110, [charge(n, 300) for n in months], paid + [row(1220, -50), row(10105, 50)]), {})


@pytest.mark.parametrize("amount,payer,left", [(50, B, 0), (20, B, 30), (0, B, 50), (50, DORA, 50)])
def test_l12(amount, payer, left):
    held = [replace(SOLO[0], valid_to=day(1231)), replace(SOLO[0], owner_profile_id=DORA, valid_from=day(10101))]
    payments = [row(1220, -50)] + ([row(10105, amount, payer=payer)] if amount else [])
    expected = {100*m+6: 100 for m in range(1, 13)}
    check(ledger(10110, [charge(n, 100) for n in expected], payments, held=held),
          expected | ({1220: left} if left else {}))


def test_l13():
    held = [replace(SOLO[0], valid_to=day(331)), replace(SOLO[0], owner_profile_id=DORA, valid_from=day(401))]
    for payer, expected in [(DORA, {306: 400, 310: 50, 406: 350}), (B, {306: 400, 406: 400})]:
        check(ledger(420, SPRING, [REFUND, row(418, 50, payer=payer)], held=held), expected)


def test_l14():
    check(ledger(620, LEVIES[:1], []), {601: 200})
    credit(ledger(620, [], [row(610, 200, SZ)], display=True), 200)


@pytest.mark.parametrize("d", [622, 630])
def test_l15(d):
    items = ledger(d, [charge(615, 300, SZ)], [row(620, 300), row(625, -100)])
    check(items, {} if d == 622 else {615: 100})
    if d == 630:
        changes(items, 615, [(620, 300), (626, -100)])


def test_l16():
    check(ledger(602, [charge(601, 40), *LEVIES[:1]], [row(601, 100)]), {601: 140})
    items = ledger(620, [charge(616, 200, SZ)], [row(615, 200)], display=True)
    check(items, {616: 200})
    credit(items, 200)
    check(ledger(310, MARCH, [REFUND, row(310, 50)]), {306: 400})
    check(ledger(310, [], [REFUND, row(310, -30)]), {310: 80})


def test_l17():
    claims = {U2: [charge(301, 40)], U3: [charge(301, 20)]}
    payments = [row(301, 20, month=3, payer=C), row(310, -30, unit=U3), row(312, 40, unit=None)]
    check(ledger(320, claims, payments, held=HELD), {})
    check(ledger(320, claims, payments, held=HELD, unit=U3), {301: 20, 310: 10})


@pytest.mark.parametrize("d", [405, 10110])
def test_l18(d):
    held = [replace(SOLO[0], valid_to=day(228))] + [replace(h, valid_from=day(301)) for h in HELD[:2]]
    payments = [REFUND, row(410, -50), row(318, 100), row(418, 50, payer=C)]
    items = ledger(d, [charge(206, 100)], payments, held=held)
    check(items, {} if d == 405 else {206: 50})
    if d == 10110:
        changes(items, 206, [(318, 100), (411, -50)])


def test_l19():
    # Hausgeld does not reduce either SZ weight, even when it pays a levy.
    held = SOLO + [HELD[2]]
    claims = {u: [charge(601, 100, SZ)] for u in (U2, U3)}
    payments = [row(610, -100), row(618, 100), row(701, 200, SZ, unit=None)]
    for u in claims:
        check(ledger(715, claims, payments, held=held, unit=u), {})
    credit(ledger(605, claims, payments, held=held, display=True), 100)


@pytest.mark.parametrize("extra,left", [([row(610, -30)], 50), ([], 50), ([row(305, 50)], 0),
                                         ([row(312, 50)], 0), ([row(312, 20)], 30)])
def test_l20_l21(extra, left):
    items = ledger(320, PLAN, [REFUND, *extra])
    check(items, {100*m+6: 400 for m in range(1, 13)} | ({310: left} if left else {}))
    if extra and extra[0].value_date == day(305):
        changes(items, 106, [(305, 50), (311, -50)])


@pytest.mark.parametrize("d", [309, 310])
def test_l22(d):
    items = ledger(d, [charge(306, 200, SZ)], [row(309, 80, SZ), row(310, -50, SZ)])
    check(items, {306: 120 if d == 309 else 170})
    if d == 310:
        changes(items, 306, [(309, 80), (311, -50)])


def test_l23():
    for d in (415, 515):
        items = ledger(d, [charge(301, 40), charge(401, 40)],
                       [row(310, 40, month=3), row(410, 40), row(510, -40, month=3)])
        check(items, {401: 40})
        changes(items, 401, [(410, 40), (510, -40)])


def test_l24():
    for amount, expected in [(400, {}), (500, {}), (150, {601: 50, 701: 200})]:
        check(ledger(720, LEVIES, [row(715, amount, SZ)]), expected)
    credit(ledger(720, LEVIES, [row(715, 500, SZ)], display=True), 100)
    for months in [(3, None), (None, 3)]:
        check(ledger(410, [charge(301, 40), charge(401, 40)], [row(410, 40, month=m) for m in months]), {})
    check(ledger(620, [charge(601, 40), charge(615, 200, SZ)], [row(620, 100)]), {615: 140})


def test_l25():
    payments = [row(1220, -50), row(10105, 20)]
    check(ledger(10110, PLAN, payments, charges=[]), {1220: 30})
    check(ledger(10110, PLAN, payments + [row(10106, 30)], charges=[]), {})


def test_l26():
    payments = [row(100*m+10, 450 if m == 3 else 400, month=m) for m in range(1, 10)] + [row(515, -100)]
    check(ledger(1001, PLAN[:9], payments), {515: 50})
    check(ledger(1001, PLAN[:9], payments + [row(915, 50)]), {})
    for extra in ([], [row(915, 50, month=3)]):
        check(ledger(1001, PLAN, payments + extra, charges=[]), {515: 100})


@seed(1180)
@settings(max_examples=180, deadline=None, database=None)
@given(st.lists(st.tuples(st.sampled_from([305, 306, 310, 318, 410]),
                          st.sampled_from([-50, -20, 10, 30, 60]), st.sampled_from([HG, SZ])), max_size=10),
       st.sampled_from([306, 310, 320, 420]))
def test_i1_to_i6(rows, d):
    claims = [charge(306, 40), charge(406, 50, SZ)]
    payments = [row(*r) for r in rows]
    split = credit_to_units(payments, [], SOLO, MEA, {U2: claims})
    inputs = credit_inputs(U2, payments, split)
    settled = settle_unit(inputs, claims, SOLO, as_of=day(d))
    for p in payments:
        assert sum(c.amount for c in split[p.payment_id]) == p.signed_amount
        assert sum(c.signed_amount for c in settled if c.payment_id == p.payment_id) == p.signed_amount

    def due(ps):
        return {k: i for k, i in ledger(d, claims, ps).items() if i.is_due}

    actual = due(payments)
    assert actual == due([p for p in payments if p.direction == "IN" or p.value_date <= day(d)])
    assert actual == due(payments[::-1])
    assert actual == due([replace(p, unit_id=None) for p in payments])
    extra = row(307, 30)
    assert actual == due([extra, *payments, reverse(extra)])
    own = credit_inputs(U2, payments, {p.payment_id: [UnitCredit(U2, p.signed_amount)] for p in payments})
    main = unit_account(claims, own, SOLO, as_of=day(d), period=(START, day(1231)), for_dunning=True)
    assert sum(max(0, i.open_amount) for i in actual.values()) <= sum(
        max(0, i.open_amount) for i in main.open_items if i.is_due)


def optimum(claims, receipts, refunds, surplus):
    """Enumerate all ways to spend each ten euros, retaining distinct balances."""
    balances = {tuple(c.amount for c in claims) + tuple(p.amount for p in refunds)}
    for payment in receipts:
        eligible = [j for j, c in enumerate(claims) if c.due_date <= payment.value_date]
        eligible += [len(claims)+j for j, p in enumerate(refunds) if p.payment_type == payment.payment_type]
        if payment.period_month:
            eligible = [j for j in eligible if j >= len(claims)]
        for _ in range(int((surplus if payment.period_month else payment.amount) / 10)):
            balances |= {b[:j] + (b[j]-10,) + b[j+1:] for b in balances for j in eligible if b[j]}
    n = len(claims)
    return min(balances, key=lambda b: (sum(b[n:]), sum(b[:n]), b[:n], b[n:]))


def test_i7_exhaustive_single_group():
    # Exhaust both amounts at every position, both type orders and both cutoffs.
    for sizes in product((10, 20), repeat=8):
        for kind, other in [(HG, SZ), (SZ, HG)]:
            claims = [charge(n, a, k) for n, a, k in zip((206, 306, 406), sizes, (kind, other, kind))]
            receipts = [row(n, a, k) for n, a, k in zip((210, 310, 410), sizes[3:], (other, kind, other))]
            refunds = [row(315, -sizes[6], kind), row(415, -sizes[7], other)]
            for surplus, d in product((0, 10), (412, 420)):
                pinned = row(106, 10+surplus, month=1)
                active = [p for p in refunds if p.value_date <= day(d)]
                expected = optimum(claims, [pinned, *receipts], active, surplus)
                items = ledger(d, [charge(106, 10), *claims], [pinned, *receipts, *refunds])
                check(items, {n: a for n, a in zip((206, 306, 406, 315, 415), expected) if a})


def test_i8_settlement_visits(monkeypatch):
    visits = 0
    original = object.__getattribute__

    def count(obj, name):
        nonlocal visits
        if name in ("value_date", "due_date"):
            visits += 1
        return original(obj, name)

    monkeypatch.setattr(PaymentInput, "__getattribute__", count)
    monkeypatch.setattr(OpenItem, "__getattribute__", count)

    def work(n, points=1):
        nonlocal visits
        payments = [row(418, 10) for _ in range(n)] + [row(510 + j % points, -10) for j in range(n)]
        dates = [day(101) + timedelta(days=j) for j in range(n)]
        claims = [ExpectedCharge(d.year, d.month, SZ, Decimal(10), due_date=d) for d in dates]
        inputs = credit_inputs(U2, payments, credit_to_units(payments, [], SOLO, MEA, {U2: claims}))
        visits = 0
        settle_unit(inputs, claims, SOLO, as_of=day(520))
        return visits

    small, large = work(40), work(80)
    assert 0 < small < large <= 2.5 * small
    # Double the number of distinct refund dates with a fixed number of rows.
    four, eight = work(80, 4), work(80, 8)
    assert large < four < eight <= 2.5 * four


def test_unknown_debtors_leave_the_claim_open_after_a_refund():
    items = ledger(320, MARCH, [REFUND, row(318, 80)], held=[], display=True)
    check(items, {306: 400})
    credit(items, 30)


def test_future_refund_cannot_net_away_money_for_an_earlier_refund():
    items = ledger(306, [], [row(305, -50), row(310, -50), row(310, 10)])
    check(items, {305: 40})
    changes(items, 305, [(310, 10)])


@pytest.mark.parametrize("case", [pytest.param(row, id=f"{row[0]} {row[2]}") for row in model.worked_ledgers()])
def test_worked_ledger(case):
    name, data, cutoff, expected, *options = case
    failures = model.check_worked(*case)
    assert not failures, failures
    engine = Engine(data)
    split = model.credit_to_units(data)
    d = model.d(cutoff)
    if name == "N7":
        assert engine.rows == model.main_credit_to_units(data, data.payments)
    interest = Decimal(0)
    reader = options[0] if options else None
    units = options[1] if len(options) > 1 else ("U2",)
    for unit in units:
        state = model.settle(data, split, unit, d)
        visible = [c for c in state.basis.claims if reader is None or reader(c)]
        for entry in compare(engine, unit, d, state, visible):
            i = entry.item
            if "~interest" in expected and i.open_amount > 0 and i.due_date and i.due_date <= d:
                overdue = OverdueItem(i.period_year, i.period_month, i.payment_type, i.soll, i.ist, i.open_amount,
                                      i.due_date, i.payment_changes)
                rates = {day(101): Decimal("1.27"), day(701): Decimal("1.27")}
                interest += Decimal(_interest_item(overdue, d, rates, 5)["interest"])
    if "~interest" in expected:
        assert interest == Decimal(expected["~interest"])


def test_n9_early_receipt_leaves_a_separate_credit():
    items = ledger(331, MARCH, [row(304, 400), row(320, -50)], display=True)
    check(items, {306: 400})
    credit(items, 350)


def test_another_units_surplus_cannot_extend_refund_cover():
    # Bernd owns both units. U3 still holds 500 extra after U2 loses its 500.
    claims = {U2: [charge(303)], U3: [charge(303)]}
    payments = [row(301, 900, month=3), row(310, -500), row(910, -500, month=3),
                row(301, 900, month=3, unit=U3)]
    items = ledger(1001, claims, payments, held=HELD)
    check(items, {310: 500})
    changes(items, 310, [(310, 500), (910, -500)])
