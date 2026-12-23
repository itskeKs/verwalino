"""Hand calculations for Hausgeld credits and their reserve parts."""
from datetime import date
from decimal import Decimal as D

import pytest

from app.engine.reserve_ledger import block_reserve, unit_reserve_part
from app.engine.unit_account import Block, UnitCredit, OwnSoll, KIND_HAUSGELD, credit_to_units
from tests.engine.test_unit_account import BERND, CARLA, START, U2, U3, MEA, HELD, pay

pytestmark = pytest.mark.no_db
MARCH = date(2026, 3, 2)
BC, B3 = Block(U2, START), Block(U3, START)


def calculate(payment, lines):
    planned, owners, soll = [], [], []
    for unit, owner, annual, reserve, monthly in lines:
        cell = dict(unit_id=str(unit), owner_profile_id=str(owner))
        owners.append(dict(cell, annual_advance=annual))
        planned.append(dict(cell, amount=reserve))
        soll.append(OwnSoll(owner, unit, KIND_HAUSGELD, 2026, 3, MARCH, D(monthly)))
    shares = credit_to_units([payment], soll, HELD, MEA, {})[payment.payment_id]
    credits = {Block(c.unit_id, START): c.amount for c in shares}
    parts = {b: unit_reserve_part(amount, str(payment.payer), str(b.unit_id), planned, owners,
                                  date(2026, 1, 1), date(2026, 12, 31), 2026, 3) for b, amount in credits.items()}
    return credits, block_reserve(parts, None, credits)


def test_g1_uneven_shares():
    """1,000 / 3 gives 333.34, 333.33, 333.33. Reserve 300 by 333/333/334 gives 99.90, 99.90, 100.20.
    Unit 2 owes 433.23. Bernd's 300 × 99.90 / 433.23 rounds to 69.18. Carla credits another 100.
    Cover 100 of 133.23, out 100 + 69.18 − 99.90 = 69.28, paid 400, ledger 99.90.
    """
    lines = [(U2, BERND, '216.62', '49.95', '18.06'), (U2, CARLA, '216.61', '49.95', '18.06')]
    assert calculate(pay(BERND, 'HAUSGELD_VORSCHUSS', 300, MARCH, unit=U2), lines) == (
        {BC: 300}, (D('69.18'), {BC: D('69.18')}))
    share = pay(CARLA, 'RUECKLAGENANTEIL', 100, MARCH, unit=U2)
    assert credit_to_units([share], [], HELD, MEA, {})[share.payment_id] == (UnitCredit(U2, D(100)),)


@pytest.mark.parametrize('amount,credit2,credit3,total,reserve2,reserve3', [
    pytest.param('33.33', '16.67', '16.66', '6.67', '3.34', '3.33', id='B4'),
    pytest.param('100', '56.76', '43.24', '13.51', '13.51', '0', id='B4b'),
    pytest.param('1234.56', '700.70', '533.86', '166.83', '166.83', '0', id='G2'),
])
def test_march_split(amount, credit2, credit3, total, reserve2, reserve3):
    """FR splits 33.33 equally, 3.334 + 3.332 rounds once to 6.67. FR2 gives 56.76 × 150 / 630 = 13.51.
    G2: 1,234.56 by 26.25 / 20 gives 700.6962 / 533.8638, extra cent to unit 2.
    700.70 × 150 / 630 = 166.8333, plus zero on unit 3. The pooled 150 / 870 would give 212.86.
    """
    line = ('300', '60', '25') if amount == '33.33' else ('315', '75', '26.25')
    lines = [(U2, BERND, *line), (U2, CARLA, *line),
             (U3, BERND, *(line if amount == '33.33' else ('240', '0', '20')))]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', amount, MARCH, year=2026, month=3)
    assert calculate(payment, lines) == ({BC: D(credit2), B3: D(credit3)}, (D(total), {BC: D(reserve2), B3: D(reserve3)}))


def test_g1_split():
    from copy import deepcopy
    from fractions import Fraction
    from tests.weg_block_rows import Blocks
    w = Blocks()
    w.annual[U2], w.reserve[U2] = D("433.23"), D("99.90")
    w.pay(300)
    w.pay(100, U2, "c", "R")
    x = w.fin()
    assert w.record.paid_by_block() == {BC: 400}
    assert x.ledger.block_split == {BC: D("69.28")}
    assert x.ledger.closing == D("99.90")
    old = Blocks()
    old.soll[2026].update(b="216.62", c="216.61")
    old.plan[2026] = Fraction(9990, 43323)
    old.rows = deepcopy(w.rows)
    old.cash = dict(w.cash)
    ledger = old.fin(engine="m4.19.0").ledger
    assert ledger.split[CARLA] == D("50.05")
    assert ledger.closing == D("119.13")
