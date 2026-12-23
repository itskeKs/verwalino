"""The crediting rule of the Hausgeld account of a unit (#1125, owner decision of 2026-12-01 on #1051).

Every expected figure is worked by hand from the domain rule, never read back from the code.

The world of #1051 (the amounts are the plan 2026 without reserve): unit 2 (MEA 400) belongs to Bernd and Carla,
50 and 50, and owes 40,00 EUR a month; unit 3 (MEA 200, the Stellplatz) belongs to Bernd alone and owes 20,00 EUR a month.
The plan lines are per owner: Bernd 240,00 EUR a year for unit 2 and 240,00 EUR for unit 3, Carla 240,00 EUR for unit 2.
So Bernd's own Soll of a month is 20,00 EUR on unit 2 and 20,00 EUR on unit 3, Carla's 20,00 EUR on unit 2. A levy of
1.000,00 EUR due 01.06.2026 is allocated 200,00 EUR to Bernd for unit 2, 200,00 EUR to Bernd for unit 3 and 200,00 EUR to
Carla for unit 2 (the rest of the levy is the other units').

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

import app.engine.unit_account as unit_engine

from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import (
    KIND_HAUSGELD, KIND_LEVY, OwnerPayment, OwnSoll, UnitCredit, UnitCreditError, credit_input, credit_key, credit_to_units, needs_allocation,
)

pytestmark = pytest.mark.no_db

U2, U3 = uuid.UUID(int=2), uuid.UUID(int=3)
BERND, CARLA, DORA = uuid.UUID(int=101), uuid.UUID(int=102), uuid.UUID(int=103)
MEA = {U2: Decimal('400'), U3: Decimal('200')}
START = date(2020, 1, 1)
HELD = [
    OwnerPeriodInput(U2, BERND, START, None, Decimal('50')),
    OwnerPeriodInput(U2, CARLA, START, None, Decimal('50')),
    OwnerPeriodInput(U3, BERND, START, None, Decimal('100')),
]
LEVY_DUE = date(2026, 6, 1)


def hausgeld_soll():
    """The own Hausgeld Soll of every month of 2026: 20,00 / 20,00 for Bernd, 20,00 for Carla."""
    rows = []
    for month in range(1, 13):
        due = date(2026, month, 2)
        rows += [OwnSoll(BERND, U2, KIND_HAUSGELD, 2026, month, due, Decimal('20.00')),
                 OwnSoll(BERND, U3, KIND_HAUSGELD, 2026, month, due, Decimal('20.00')),
                 OwnSoll(CARLA, U2, KIND_HAUSGELD, 2026, month, due, Decimal('20.00'))]
    return rows


def levy_soll():
    return [OwnSoll(BERND, U2, KIND_LEVY, 2026, 6, LEVY_DUE, Decimal('200.00')),
            OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, LEVY_DUE, Decimal('200.00')),
            OwnSoll(CARLA, U2, KIND_LEVY, 2026, 6, LEVY_DUE, Decimal('200.00'))]


SOLL = hausgeld_soll() + levy_soll()
_clock = [0]


def pay(owner, payment_type, amount, value_date, *, year=None, month=None, unit=None, out=False, reverses=None,
        payment_id=None):
    """A booked owner payment; the booking order is the order of the calls."""
    _clock[0] += 1
    return OwnerPayment(
        payment_id=payment_id or uuid.UUID(int=10_000 + _clock[0]), payer=owner, payment_type=payment_type,
        direction='OUT' if out else 'IN', amount=Decimal(amount), value_date=value_date, period_year=year,
        period_month=month, unit_id=unit, reverses_id=reverses,
        booked_at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=_clock[0]))


def claims_from_soll(soll):
    grouped = {}
    for row in soll:
        kind = 'SONDERZAHLUNG' if row.kind == KIND_LEVY else 'HAUSGELD_VORSCHUSS'
        key = (row.unit_id, row.year, row.month, kind, row.due_date)
        grouped[key] = grouped.get(key, Decimal('0.00')) + row.amount
    claims = {}
    for (unit, year, month, kind, due), amount in grouped.items():
        claims.setdefault(unit, []).append(ExpectedCharge(year, month, kind, amount, due_date=due))
    return claims


def credits_of(payments, *, soll=SOLL, held=HELD, mea=MEA, claims=None):
    # The split tests use the levy world in isolation unless explicit claims are supplied.
    if claims is None:
        claims = claims_from_soll([row for row in soll if row.kind == KIND_LEVY])
    return credit_to_units(payments, soll, held, mea, claims)


def shares(credits, payment):
    """{unit: amount} a payment is credited to, as strings."""
    totals = {}
    for credit in credits[payment.payment_id]:
        totals[credit.unit_id] = totals.get(credit.unit_id, Decimal('0.00')) + credit.amount
    return {unit: str(amount) for unit, amount in totals.items()}


def test_hausgeld_without_a_unit_is_credited_by_the_own_soll_of_its_month():
    # Bernd's own Soll of March: 20,00 on unit 2 and 20,00 on unit 3. 40,00 over 20 : 20 = 20,00 / 20,00.
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment]), payment) == {U2: '20.00', U3: '20.00'}


def test_carla_with_one_unit_pays_it_in_full():
    payment = pay(CARLA, 'HAUSGELD_VORSCHUSS', '20.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment]), payment) == {U2: '20.00'}


def test_a_payment_that_names_its_unit_is_credited_in_full_to_it():
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3, unit=U2)
    assert shares(credits_of([payment]), payment) == {U2: '40.00'}


def test_a_transfer_that_does_not_follow_the_own_soll_is_still_weighed_by_it():
    # 60,00 over 20 : 20 = 30,00 / 30,00; the weight is the Soll, not the amount paid.
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '60.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment]), payment) == {U2: '30.00', U3: '30.00'}


def test_a_sonderzahlung_is_weighed_by_the_own_levy_soll_of_its_month():
    # Bernd's levy Soll: 200,00 on each unit. 400,00 over 200 : 200 = 200,00 / 200,00; Carla's 200,00 go to unit 2.
    bernd = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 3), year=2026, month=6)
    carla = pay(CARLA, 'SONDERZAHLUNG', '200.00', date(2026, 6, 3), year=2026, month=6)
    credits = credits_of([bernd, carla])
    assert shares(credits, bernd) == {U2: '200.00', U3: '200.00'}
    assert shares(credits, carla) == {U2: '200.00'}


def test_a_levy_paid_after_its_due_month_without_a_period_is_credited_by_the_open_levy():
    # 15.07.2026 gives M = July, where nobody owes a levy: the levy of 01.06.2026 is still open, 200,00 on each unit,
    # so 400,00 give 200,00 / 200,00 (owner decision of 2026-12-07), as with period June or naming the units.
    bernd = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15))
    carla = pay(CARLA, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    credits = credits_of([bernd, carla])
    assert shares(credits, bernd) == {U2: '200.00', U3: '200.00'}
    assert shares(credits, carla) == {U2: '200.00'}


def test_a_further_sonderzahlung_after_the_levy_is_settled_is_credited_by_mea():
    # The levy is settled by the 400,00 of 15.07. A further 400,00 on 15.08.2026 finds no open levy and goes to the
    # units Bernd holds on the value date by their MEA 400 : 200: 266,666... and 133,333..., so 266,67 / 133,33, each a credit.
    first = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15))
    further = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 8, 15))
    credits = credits_of([first, further])
    assert shares(credits, first) == {U2: '200.00', U3: '200.00'}
    assert shares(credits, further) == {U2: '266.67', U3: '133.33'}


def test_the_open_levy_counts_the_earlier_payment_by_value_date_and_then_by_booking_order():
    # Two payments of 200,00 on the same day without a period: the open levy of unit 2 and unit 3 is 200,00 each.
    # The earlier booking takes the open levy 200 : 200 (100,00 / 100,00), the later one finds 100 : 100 left.
    early = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    late = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    credits = credits_of([late, early])  # the input order does not matter
    assert shares(credits, early) == {U2: '100.00', U3: '100.00'}
    assert shares(credits, late) == {U2: '100.00', U3: '100.00'}
    third = pay(BERND, 'SONDERZAHLUNG', '30.00', date(2026, 7, 15))
    # Nothing is open any more: 30,00 go by MEA 400 : 200 = 20,00 / 10,00.
    assert shares(credits_of([early, late, third]), third) == {U2: '20.00', U3: '10.00'}


def test_an_earlier_payment_that_names_its_unit_also_takes_from_the_open_levy():
    # 200,00 for unit 2 named: unit 2's levy of Bernd is settled, only unit 3's 200,00 stay open.
    named = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 1), unit=U2)
    later = pay(BERND, 'SONDERZAHLUNG', '150.00', date(2026, 7, 15))
    assert shares(credits_of([named, later]), later) == {U3: '150.00'}


def test_a_reversed_levy_payment_leaves_the_levy_open_again():
    paid = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 1))
    storno = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 1), out=True, reverses=paid.payment_id)
    later = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15))
    credits = credits_of([paid, storno, later])
    assert shares(credits, later) == {U2: '200.00', U3: '200.00'}
    assert shares(credits, storno) == {U2: '-200.00', U3: '-200.00'}


def test_a_ruecklagenanteil_is_weighed_by_the_hausgeld_soll_that_includes_the_reserve():
    payment = pay(BERND, 'RUECKLAGENANTEIL', '30.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment]), payment) == {U2: '15.00', U3: '15.00'}


def test_a_nachzahlung_without_a_unit_is_weighed_by_the_hausgeld_soll_not_by_a_spitze():
    payment = pay(BERND, 'NACHZAHLUNG', '100.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment]), payment) == {U2: '50.00', U3: '50.00'}


def test_a_refund_is_weighed_like_a_receipt_and_credited_negative():
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 9), year=2026, month=3, out=True)
    assert shares(credits_of([payment]), payment) == {U2: '-20.00', U3: '-20.00'}


def test_a_refund_that_names_its_unit_is_credited_negative_to_it():
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 9), year=2026, month=3, out=True, unit=U3)
    assert shares(credits_of([payment]), payment) == {U3: '-40.00'}


def test_uneven_amounts_hand_the_remaining_cent_to_the_larger_remainder():
    # 1.234,57 over the own Soll 1.000,00 and 333,33: exact 925,9298... and 308,6401...; the floors 925,92 + 308,64 =
    # 1.234,56; the remaining cent goes to the larger remainder (0,0098 against 0,0001): 925,93 and 308,64.
    soll = [OwnSoll(BERND, U2, KIND_HAUSGELD, 2026, 3, date(2026, 3, 2), Decimal('1000.00')),
            OwnSoll(BERND, U3, KIND_HAUSGELD, 2026, 3, date(2026, 3, 2), Decimal('333.33'))]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '1234.57', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment], soll=soll), payment) == {U2: '925.93', U3: '308.64'}


def test_without_a_plan_for_the_month_the_units_held_on_the_value_date_receive_it_by_mea():
    # No Soll is known for January 2027 (never taken as 0,00). 40,00 over MEA 400 : 200: 26,666... and 13,333..., so
    # 26,67 and 13,33: the cent of the floors 26,66 + 13,33 goes to the larger remainder.
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2027, 1, 4), year=2027, month=1)
    assert shares(credits_of([payment]), payment) == {U2: '26.67', U3: '13.33'}


def test_a_payer_who_owes_nothing_in_the_month_is_credited_by_mea_too():
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '60.00', date(2026, 3, 2), year=2026, month=3)
    only_carla = [row for row in SOLL if row.owner_id == CARLA]
    assert shares(credits_of([payment], soll=only_carla), payment) == {U2: '40.00', U3: '20.00'}


def test_a_period_without_a_month_reads_the_month_of_the_value_date():
    # Year 2026 but no month: the month of the value date is March.
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026)
    assert shares(credits_of([payment]), payment) == {U2: '20.00', U3: '20.00'}


def test_nobody_is_left_the_units_held_on_the_last_day_he_held_any_receive_it():
    # Bernd's half of unit 2 passes to Carla and unit 3 to Dora on 01.07.2026. On 15.08.2026 he pays 60,00 without unit and
    # period: he owes nothing in August and holds no unit on the value date; on 30.06.2026 he held units 2 and 3, so
    # 60,00 go by MEA 400 : 200 = 40,00 / 20,00.
    held = [OwnerPeriodInput(U2, BERND, START, date(2026, 6, 30), Decimal('50')),
            OwnerPeriodInput(U2, CARLA, START, None, Decimal('50')),
            OwnerPeriodInput(U3, BERND, START, date(2026, 6, 30), Decimal('100')),
            OwnerPeriodInput(U3, DORA, date(2026, 7, 1), None, Decimal('100'))]
    soll = [row for row in SOLL if row.month <= 6 or row.owner_id == CARLA]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '60.00', date(2026, 8, 15))
    assert shares(credits_of([payment], soll=soll, held=held), payment) == {U2: '40.00', U3: '20.00'}


def test_a_buyer_paying_ahead_is_credited_to_the_units_he_holds_from_the_first_day_he_holds_any():
    held = [OwnerPeriodInput(U2, CARLA, START, date(2026, 8, 31), Decimal('100')),
            OwnerPeriodInput(U2, DORA, date(2026, 9, 1), None, Decimal('100')),
            OwnerPeriodInput(U3, DORA, date(2026, 9, 1), None, Decimal('100'))]
    payment = pay(DORA, 'HAUSGELD_VORSCHUSS', '90.00', date(2026, 8, 20))
    assert shares(credits_of([payment], soll=[], held=held), payment) == {U2: '60.00', U3: '30.00'}


def test_a_payer_who_never_held_a_unit_of_the_property_gets_no_credit():
    stranger = uuid.UUID(int=999)
    payment = pay(stranger, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3)
    assert credits_of([payment])[payment.payment_id] == ()


def test_units_without_a_weight_never_receive_a_cent():
    soll = [OwnSoll(BERND, U2, KIND_HAUSGELD, 2026, 3, date(2026, 3, 2), Decimal('20.00')),
            OwnSoll(BERND, U3, KIND_HAUSGELD, 2026, 3, date(2026, 3, 2), Decimal('0.00'))]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment], soll=soll), payment) == {U2: '40.00'}


def test_one_unit_with_no_mea_is_credited_in_full_and_several_without_mea_refuse():
    one = [OwnerPeriodInput(U3, BERND, START, None, Decimal('100'))]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment], soll=[], held=one, mea={}), payment) == {U3: '40.00'}
    with pytest.raises(UnitCreditError):
        credits_of([payment], soll=[], held=HELD, mea={U2: Decimal('400')})


def test_a_tie_of_remainders_goes_to_the_earlier_unit_id():
    # 1,00 over three equal weights: 0,33 each and one cent left, which the earliest unit id takes (0,34).
    a, b, c = uuid.UUID(int=7), uuid.UUID(int=5), uuid.UUID(int=6)
    soll = [OwnSoll(BERND, unit, KIND_HAUSGELD, 2026, 3, date(2026, 3, 2), Decimal('10.00')) for unit in (a, b, c)]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '1.00', date(2026, 3, 2), year=2026, month=3)
    assert shares(credits_of([payment], soll=soll), payment) == {b: '0.34', c: '0.33', a: '0.33'}
    two = pay(BERND, 'HAUSGELD_VORSCHUSS', '0.01', date(2026, 3, 2), year=2026, month=3)
    # one cent over two equal weights: only the earlier unit id (5) receives it, never a zero credit.
    assert shares(credits_of([two], soll=soll[:2]), two) == {b: '0.01'}


def test_a_storno_mirrors_its_original_unit_for_unit_and_cent_for_cent():
    # 0,01 over two equal weights goes to the earlier unit id (unit 2). Weighed on its own the OUT of 0,01 would round
    # the other way (the floors -0,01 / -0,01 leave the cent to the earlier unit and put -0,01 on the later one), so the
    # Storno must take the credits of its original negated: -0,01 on unit 2.
    original = pay(BERND, 'HAUSGELD_VORSCHUSS', '0.01', date(2026, 3, 2), year=2026, month=3)
    storno = pay(BERND, 'HAUSGELD_VORSCHUSS', '0.01', date(2026, 3, 2), year=2026, month=3, out=True,
                 reverses=original.payment_id)
    credits = credits_of([original, storno])
    assert shares(credits, original) == {U2: '0.01'}
    assert shares(credits, storno) == {U2: '-0.01'}
    alone = pay(BERND, 'HAUSGELD_VORSCHUSS', '0.01', date(2026, 3, 2), year=2026, month=3, out=True)
    assert shares(credits_of([alone]), alone) == {U3: '-0.01'}


def test_the_storno_of_a_split_payment_returns_each_unit_its_credit():
    original = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3)
    storno = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3, out=True,
                 reverses=original.payment_id)
    assert shares(credits_of([original, storno]), storno) == {U2: '-20.00', U3: '-20.00'}


def test_the_storno_of_a_payment_that_names_its_unit_names_it_as_well():
    original = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3, unit=U2)
    storno = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3, out=True, unit=U2,
                 reverses=original.payment_id)
    assert shares(credits_of([original, storno]), storno) == {U2: '-40.00'}


def test_a_chain_of_corrections_takes_back_each_link_and_credits_the_new_booking_on_its_own():
    first = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3)
    storno = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3, out=True,
                 reverses=first.payment_id)
    again = pay(BERND, 'HAUSGELD_VORSCHUSS', '60.00', date(2026, 3, 2), year=2026, month=3)
    credits = credits_of([first, storno, again])
    assert shares(credits, first) == {U2: '20.00', U3: '20.00'}
    assert shares(credits, storno) == {U2: '-20.00', U3: '-20.00'}
    assert shares(credits, again) == {U2: '30.00', U3: '30.00'}
    for unit in (U2, U3):  # the chain nets to the new booking alone
        assert sum(c.amount for p in (first, storno, again) for c in credits[p.payment_id] if c.unit_id == unit) == Decimal('30.00')


def test_a_storno_without_its_original_is_refused_never_guessed():
    storno = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 3, 2), year=2026, month=3, out=True,
                 reverses=uuid.UUID(int=424242))
    with pytest.raises(UnitCreditError):
        credits_of([storno])


def test_the_credits_of_500_generated_payments_add_up_to_each_payment_to_the_cent():
    rng = random.Random(1125)
    units = [uuid.UUID(int=n) for n in (31, 11, 22, 44)]
    mea = {unit: Decimal(rng.randint(50, 500)) for unit in units}
    owners = [BERND, CARLA, DORA]
    held = [OwnerPeriodInput(unit, owners[i % 3], START, None, Decimal('100')) for i, unit in enumerate(units)]
    soll = [OwnSoll(owner, unit, KIND_HAUSGELD, 2026, month, date(2026, month, 2), Decimal(rng.randint(1, 99_999)) / 100)
            for owner in owners for unit in units for month in (1, 2, 3) if rng.random() < .6]
    payments = []
    for _ in range(500):
        payments.append(pay(rng.choice(owners), rng.choice(['HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL', 'NACHZAHLUNG']),
            str((Decimal(rng.randint(1, 500_000)) / 100).quantize(Decimal('0.01'))), date(2026, rng.randint(1, 4), rng.randint(1, 28)),
            year=2026 if rng.random() < .8 else None, month=rng.randint(1, 3) if rng.random() < .8 else None,
            unit=rng.choice(units + [None, None]), out=rng.random() < .2))
    credits = credit_to_units(payments, soll, held, mea, {})
    assert set(credits) == {p.payment_id for p in payments}
    for p in payments:
        placed = credits[p.payment_id]
        signed = p.amount if p.direction == 'IN' else -p.amount
        if p.unit_id is not None:
            assert placed == (UnitCredit(p.unit_id, signed),)
        else:
            assert sum((c.amount for c in placed), Decimal('0.00')) == signed
            assert all(c.amount != 0 for c in placed)
            # a refund never makes a unit receive money, a receipt never makes it pay
            assert all((c.amount > 0) == (signed > 0) for c in placed)


def test_the_period_of_a_payment_decides_its_month_not_the_month_of_its_value_date():
    # Bernd sells his halves on 30.06.2026 and pays June's Hausgeld on 15.08.2026 with the period 2026/06. His own Soll of
    # June was 20,00 on unit 2 and 20,00 on unit 3 (he owes nothing after June): 60,00 over 20 : 20 = 30,00 / 30,00.
    # Read by the value date (August) he would owe nothing and the 60,00 would go by the MEA of the units he held on
    # 30.06.2026, 400 : 200 = 40,00 / 20,00.
    held = [OwnerPeriodInput(U2, BERND, START, date(2026, 6, 30), Decimal('50')),
            OwnerPeriodInput(U2, CARLA, START, None, Decimal('50')),
            OwnerPeriodInput(U3, BERND, START, date(2026, 6, 30), Decimal('100')),
            OwnerPeriodInput(U3, DORA, date(2026, 7, 1), None, Decimal('100'))]
    soll = [row for row in hausgeld_soll() if row.owner_id == BERND and row.month <= 6]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '60.00', date(2026, 8, 15), year=2026, month=6)
    assert shares(credits_of([payment], soll=soll, held=held), payment) == {U2: '30.00', U3: '30.00'}


def test_the_open_levy_counts_an_earlier_value_date_before_an_earlier_booking():
    # Booked first, but dated later: 400,00 on 20.07.2026. Booked second, but dated earlier: 100,00 on 10.07.2026. Bernd's open
    # levy is 200,00 on each unit. By value date the 100,00 comes first: 100 over 200 : 200 = 50,00 / 50,00; the 400,00 then
    # finds 150 : 150 open: 400 over 150 : 150 = 200,00 / 200,00. In the order of booking the 400,00 would take the open
    # levy first (200,00 / 200,00) and the 100,00 would find none and go by MEA, 66,67 / 33,33.
    booked_first = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 20))
    dated_first = pay(BERND, 'SONDERZAHLUNG', '100.00', date(2026, 7, 10))
    credits = credits_of([booked_first, dated_first])
    assert shares(credits, dated_first) == {U2: '50.00', U3: '50.00'}
    assert shares(credits, booked_first) == {U2: '200.00', U3: '200.00'}


def test_a_levy_due_on_the_value_date_is_already_open_on_that_day():
    # The levy of 01.06.2026 and a payment of 400,00 dated 01.06.2026 with the period July, where nobody owes a levy: the levy
    # due on the value date counts as open (200,00 on each unit), so 200,00 / 200,00; not by MEA (266,67 / 133,33).
    payment = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 1), year=2026, month=7)
    assert shares(credits_of([payment]), payment) == {U2: '200.00', U3: '200.00'}


def test_a_levy_due_after_the_value_date_is_not_open_yet():
    # The same payment dated 31.05.2026 finds the levy of 01.06.2026 not yet due: no open levy, so the units he holds on the
    # value date by MEA 400 : 200 = 266,67 / 133,33.
    payment = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 5, 31), year=2026, month=7)
    assert shares(credits_of([payment]), payment) == {U2: '266.67', U3: '133.33'}


def test_a_payer_with_two_ended_holdings_is_credited_to_the_units_of_the_last_day_he_held_any():
    # Bernd held unit 3 until 31.12.2024 and unit 2 until 30.06.2026. On 15.08.2026 he pays 60,00 without unit and period
    # (nothing owed in August): the last day he held any unit is 30.06.2026, when he held unit 2 alone: 60,00 to unit 2.
    # Taken from the first ended holding (31.12.2024) it would be unit 3.
    held = [OwnerPeriodInput(U3, BERND, START, date(2024, 12, 31), Decimal('100')),
            OwnerPeriodInput(U2, BERND, START, date(2026, 6, 30), Decimal('50')),
            OwnerPeriodInput(U2, CARLA, START, None, Decimal('50')),
            OwnerPeriodInput(U3, DORA, date(2025, 1, 1), None, Decimal('100'))]
    payment = pay(BERND, 'HAUSGELD_VORSCHUSS', '60.00', date(2026, 8, 15))
    assert shares(credits_of([payment], soll=[], held=held), payment) == {U2: '60.00'}


def claims_of(credits, payment):
    """The claim key of each allocated receipt share."""
    return [(*credit.claim, credit.claim_type or payment.payment_type) if credit.claim else None for credit in credits[payment.payment_id]]


def test_allocated_receipts_name_their_claim_and_a_storno_mirrors_it():
    # Pinned payments keep their booked period. Named and derived period-less receipts settle claims.
    by_period = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 3), year=2026, month=6)
    assert claims_of(credits_of([by_period]), by_period) == [None, None]
    named = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15), unit=U2)
    assert claims_of(credits_of([named]), named) == [(2026, 6, 'SONDERZAHLUNG')]
    late_payment = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15))
    further = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 8, 15))
    credits = credits_of([late_payment, further])
    assert claims_of(credits, late_payment) == [(2026, 6, 'SONDERZAHLUNG')] * 2
    assert claims_of(credits, further) == [(2026, 6, 'SONDERZAHLUNG'), None, None]
    # The Storno of the late payment takes -200,00 / -200,00 with the same claim, so that it names where its original was.
    storno = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15), out=True, reverses=late_payment.payment_id)
    credits = credits_of([late_payment, storno])
    assert shares(credits, storno) == {U2: '-200.00', U3: '-200.00'}
    assert claims_of(credits, storno) == [(2026, 6, 'SONDERZAHLUNG')] * 2


def test_a_credit_is_counted_under_its_claim_else_under_the_period_of_its_payment():
    own = UnitCredit(U2, Decimal('10.00'))
    claim = UnitCredit(U2, Decimal('10.00'), (2026, 6), claim_type='SONDERZAHLUNG')
    assert credit_key(own, 2026, 8, 'HAUSGELD_VORSCHUSS') == (2026, 8, 'HAUSGELD_VORSCHUSS')
    assert credit_key(own, None, None, 'HAUSGELD_VORSCHUSS') == (None, None, 'HAUSGELD_VORSCHUSS')
    assert credit_key(claim, None, None, 'HAUSGELD_VORSCHUSS') == (2026, 6, 'SONDERZAHLUNG')
    assert credit_key(claim, 2026, 8, 'HAUSGELD_VORSCHUSS') == (2026, 6, 'SONDERZAHLUNG')


# ---------------------------------------------------------------------------------------------------------------------
# The Soll of a unit: the installments of its frozen lines, summed per due date, whoever owes them.
# ---------------------------------------------------------------------------------------------------------------------
from app.engine.mietkonto import OwnerAdvanceChargeInput  # noqa: E402
from app.engine.unit_account import unit_expected_charges  # noqa: E402

PLAN_2026 = (date(2026, 1, 1), date(2026, 12, 31))


def lines_of_the_example():
    return [OwnerAdvanceChargeInput(BERND, U2, Decimal('240.00')), OwnerAdvanceChargeInput(CARLA, U2, Decimal('240.00')),
            OwnerAdvanceChargeInput(BERND, U3, Decimal('240.00'))]


def test_the_soll_of_a_unit_is_the_sum_of_the_installments_of_its_lines():
    # Unit 2: 240,00 + 240,00 a year = 40,00 a month in all twelve months; unit 3: 240,00 = 20,00 a month.
    two = unit_expected_charges(lines_of_the_example(), U2, *PLAN_2026, plan_start=PLAN_2026[0], plan_end=PLAN_2026[1])
    three = unit_expected_charges(lines_of_the_example(), U3, *PLAN_2026, plan_start=PLAN_2026[0], plan_end=PLAN_2026[1])
    assert [(c.period_month, str(c.amount)) for c in two] == [(month, '40.00') for month in range(1, 13)]
    assert [(c.period_month, str(c.amount)) for c in three] == [(month, '20.00') for month in range(1, 13)]
    assert {c.payment_type for c in two} == {'HAUSGELD_VORSCHUSS'}
    assert sum(c.amount for c in two) == Decimal('480.00')


def test_the_due_dates_of_a_unit_move_off_weekends_and_holidays_like_the_owner_soll():
    # Due on the 1st: 01.01.2026 is New Year (Friday 02.01.), 01.03.2026 a Sunday (Monday 02.03.), 01.04.2026 a Wednesday,
    # 01.05.2026 the Labour Day (Monday 04.05.).
    two = unit_expected_charges(lines_of_the_example(), U2, *PLAN_2026, plan_start=PLAN_2026[0], plan_end=PLAN_2026[1],
                                monthly_due_day=1)
    due = {c.period_month: c.due_date for c in two}
    assert (due[1], due[3], due[4], due[5]) == (date(2026, 1, 2), date(2026, 3, 2), date(2026, 4, 1), date(2026, 5, 4))


def test_the_installments_of_an_uneven_line_hand_the_cents_to_the_first_months():
    # 100,00 over twelve months: 8,33 each = 99,96, the four remaining cents go to the first four installments.
    lines = [OwnerAdvanceChargeInput(BERND, U2, Decimal('100.00'))]
    charges = unit_expected_charges(lines, U2, *PLAN_2026, plan_start=PLAN_2026[0], plan_end=PLAN_2026[1])
    assert [str(c.amount) for c in charges] == ['8.34'] * 4 + ['8.33'] * 8
    assert sum(c.amount for c in charges) == Decimal('100.00')


def test_a_period_lists_only_its_own_months_and_a_short_plan_charges_its_whole_amount():
    lines = [OwnerAdvanceChargeInput(BERND, U2, Decimal('600.00'))]
    charges = unit_expected_charges(lines, U2, date(2026, 9, 1), date(2026, 12, 31),
                                    plan_start=date(2026, 7, 1), plan_end=date(2026, 12, 31))
    assert [(c.period_month, str(c.amount)) for c in charges] == [(9, '100.00'), (10, '100.00'), (11, '100.00'), (12, '100.00')]


def test_a_unit_without_lines_has_no_soll_and_the_lines_of_another_unit_never_count():
    assert unit_expected_charges(lines_of_the_example(), uuid.UUID(int=77), *PLAN_2026,
                                 plan_start=PLAN_2026[0], plan_end=PLAN_2026[1]) == []


# ---------------------------------------------------------------------------------------------------------------------
# The account of a unit: where a credit that was weighed by the open levy is counted (owner decision of 2026-12-07).
#
# The levy of 1.000,00 EUR due 01.06.2026 is a claim of 400,00 EUR on unit 2 (Bernd 200,00 + Carla 200,00) and of 200,00 EUR
# on unit 3 (Bernd). A payment without a period that was weighed by the levy its payer still has open is counted under that
# levy's claim, so that the claim shows what it was paid; it is not a position of its own.
# ---------------------------------------------------------------------------------------------------------------------
from app.engine.mietkonto import ExpectedCharge, PaymentInput  # noqa: E402
from app.engine.unit_account import unit_account  # noqa: E402

YEAR = (date(2026, 1, 1), date(2026, 12, 31))


def levy(amount, month=6, day=1):
    return ExpectedCharge(2026, month, 'SONDERZAHLUNG', Decimal(amount), due_date=date(2026, month, day))


def credit_inputs(unit, payments, credits, *, mirror_the_service=True):
    """What `PaymentService.unit_account` hands the engine for one unit: its share of each payment, counted under its
    `credit_key`, and (like the service) neither a reversed payment nor its Storno."""
    reversed_ids = {p.reverses_id for p in payments if p.reverses_id is not None}
    inputs = []
    for p in payments:
        if mirror_the_service and (p.reverses_id is not None or p.payment_id in reversed_ids):
            continue
        for share in credits[p.payment_id]:
            if share.unit_id == unit and share.amount:
                inputs.append(credit_input(share, p.payment_id, p.payment_type, p.period_year, p.period_month,
                                           p.payer, p.value_date))
    return inputs


def account_of(unit, payments, claims, *, soll=SOLL, held=HELD, mirror_the_service=True):
    """The account of one unit as `PaymentService.unit_account` builds it."""
    kinds = {KIND_LEVY if c.payment_type == 'SONDERZAHLUNG' else KIND_HAUSGELD for c in claims}
    all_claims = claims_from_soll([row for row in soll if row.kind in kinds])
    all_claims[unit] = claims
    inputs = credit_inputs(unit, payments, credits_of(payments, soll=soll, held=held, claims=all_claims),
                           mirror_the_service=mirror_the_service)
    owners = [h for h in held if h.unit_id == unit]
    if mirror_the_service:
        inputs = unit_engine.settle_unit(inputs, claims, owners, as_of=YEAR[1])
    return unit_account(claims, inputs, owners, as_of=YEAR[1], period=YEAR)


def rows(account):
    return [(i.item.period_year, i.item.period_month, str(i.item.soll), str(i.item.ist), str(i.item.open_amount))
            for i in account.items]


def test_a_levy_paid_late_without_a_period_settles_the_claim_of_both_units():
    # Bernd's 400,00 on 15.07.2026 without a period give 200,00 / 200,00 (his levy of 01.06. is open), Carla's 200,00 go to unit 2.
    # Unit 2: Soll 400,00, Ist 200,00 + 200,00 = 400,00, open 0,00. Unit 3: Soll 200,00, Ist 200,00, open 0,00. Each is one
    # row, the levy: no position of its own beside it.
    payments = [pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15)), pay(CARLA, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))]
    assert rows(account_of(U2, payments, [levy('400.00')])) == [(2026, 6, '400.00', '400.00', '0.00')]
    assert rows(account_of(U3, payments, [levy('200.00')])) == [(2026, 6, '200.00', '200.00', '0.00')]


def test_the_further_sonderzahlung_after_the_levy_is_settled_stays_a_credit_of_its_own():
    # Bernd's further 400,00 on 15.08.2026 finds no open levy: 266,67 / 133,33 by MEA, each a credit. Nothing is open, so each
    # lands under no levy but as a credit position (no period) in the payer's group (on 15.08. Bernd and Carla hold unit 2;
    # Bernd holds unit 3). The levy claims stay settled: unit 2 400,00 / 400,00, unit 3 200,00 / 200,00.
    payments = [pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15)), pay(CARLA, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15)),
                pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 8, 15))]
    assert rows(account_of(U2, payments, [levy('400.00')])) == [
        (None, None, '0.00', '266.67', '-266.67'), (2026, 6, '400.00', '400.00', '0.00')]
    assert rows(account_of(U3, payments, [levy('200.00')])) == [
        (None, None, '0.00', '133.33', '-133.33'), (2026, 6, '200.00', '200.00', '0.00')]


def test_a_payment_larger_than_the_open_levy_leaves_the_surplus_as_a_separate_credit():
    # Bernd pays 500,00 on 15.07.2026 without a period: his open levy is 200,00 : 200,00, so 250,00 / 250,00 (the parts add up to
    # 500,00). Unit 2: Soll 400,00, Ist 250,00, open 150,00 (Carla paid nothing). Unit 3: Soll 200,00, Ist 200,00, and
    # the surplus of 50,00 stays a separate credit.
    payments = [pay(BERND, 'SONDERZAHLUNG', '500.00', date(2026, 7, 15))]
    assert sum((c.amount for c in credits_of(payments)[payments[0].payment_id]), Decimal('0.00')) == Decimal('500.00')
    assert rows(account_of(U2, payments, [levy('400.00')])) == [(2026, 6, '400.00', '250.00', '150.00')]
    assert rows(account_of(U3, payments, [levy('200.00')])) == [
        (None, None, '0.00', '50.00', '-50.00'), (2026, 6, '200.00', '200.00', '0.00')]


def test_the_storno_of_a_levy_paid_late_opens_the_levy_again_with_exactly_the_old_amount():
    # Carla paid 200,00, Bernd's 400,00 (200,00 / 200,00) settled the levy, then Bernd's payment was reversed. Unit 2 is open
    # with 400,00 - 200,00 = 200,00 again, unit 3 with 200,00: what was open before his payment.
    paid = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15))
    carla = pay(CARLA, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    storno = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 16), out=True, reverses=paid.payment_id)
    for service_like in (True, False):  # the service drops both; the account is also right when it gets both
        two = account_of(U2, [paid, carla, storno], [levy('400.00')], mirror_the_service=service_like)
        three = account_of(U3, [paid, carla, storno], [levy('200.00')], mirror_the_service=service_like)
        assert rows(two) == [(2026, 6, '400.00', '200.00', '200.00')]
        assert rows(three) == [(2026, 6, '200.00', '0.00', '200.00')]


def test_a_levy_paid_in_parts_without_a_period_is_settled_by_the_last_part():
    # Bernd pays 100,00 on 15.07.2026: his open levy is 200 : 200, so 50,00 / 50,00. Carla pays 200,00 (unit 2). Unit 2 has
    # Ist 50,00 + 200,00 = 250,00, open 150,00; unit 3 Ist 50,00, open 150,00. Bernd's open levy is 150 : 150 now, so his
    # further 300,00 on 15.08.2026 give 150,00 / 150,00: unit 2 Ist 400,00 and unit 3 Ist 200,00, both settled, still one row.
    first = pay(BERND, 'SONDERZAHLUNG', '100.00', date(2026, 7, 15))
    carla = pay(CARLA, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    assert rows(account_of(U2, [first, carla], [levy('400.00')])) == [(2026, 6, '400.00', '250.00', '150.00')]
    assert rows(account_of(U3, [first, carla], [levy('200.00')])) == [(2026, 6, '200.00', '50.00', '150.00')]
    rest = pay(BERND, 'SONDERZAHLUNG', '300.00', date(2026, 8, 15))
    assert rows(account_of(U2, [first, carla, rest], [levy('400.00')])) == [(2026, 6, '400.00', '400.00', '0.00')]
    assert rows(account_of(U3, [first, carla, rest], [levy('200.00')])) == [(2026, 6, '200.00', '200.00', '0.00')]


def test_of_two_levies_the_one_that_is_still_open_is_the_one_a_late_payment_settles():
    # Unit 3 has levies of 200,00 due 01.03., 01.06. and 01.09.2026. Bernd paid the first with its period (200,00 for March).
    # His 200,00 on 15.07.2026 without a period are weighed by what he has open then (the levies due by 15.07.: 400,00 - 200,00
    # paid = 200,00): the claim of June, the only one open and due. The claim of September is not due yet and stays open.
    soll = [OwnSoll(BERND, U3, KIND_LEVY, 2026, month, date(2026, month, 1), Decimal('200.00')) for month in (3, 6, 9)]
    march = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 3, 5), year=2026, month=3)
    late = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    account = account_of(U3, [march, late], [levy('200.00', 3), levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == [(2026, 3, '200.00', '200.00', '0.00'), (2026, 6, '200.00', '200.00', '0.00'),
                             (2026, 9, '200.00', '0.00', '200.00')]


def test_with_two_levies_open_at_once_the_credit_settles_the_oldest():
    # Two levies are open: 200,00 settles March first and leaves June open.
    soll = [OwnSoll(BERND, U3, KIND_LEVY, 2026, 3, date(2026, 3, 1), Decimal('200.00')),
            OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 1), Decimal('200.00'))]
    late = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    account = account_of(U3, [late], [levy('200.00', 3), levy('200.00', 6)], soll=soll)
    assert rows(account) == [(2026, 3, '200.00', '200.00', '0.00'), (2026, 6, '200.00', '0.00', '200.00')]


def test_a_credit_under_a_claim_its_payer_does_not_owe_is_a_credit_of_the_group_of_its_payer():
    # The levy of unit 3 (200,00 due 01.06.2026) is Bernd's. A credit of 200,00 of Dora, who never held the unit, even under
    # the key of that claim, owes nothing there: the claim stays open with 200,00 and her 200,00 are a credit of her own group.
    stranger = PaymentInput(payment_id=uuid.UUID(int=9001), payment_type='SONDERZAHLUNG', direction='IN', amount=Decimal('200.00'),
                            period_year=2026, period_month=6, owner_profile_id=DORA, value_date=date(2026, 7, 15))
    account = unit_account([levy('200.00')], [stranger], [h for h in HELD if h.unit_id == U3], as_of=date(2026, 12, 31), period=YEAR)
    assert rows(account) == [(2026, 6, '0.00', '200.00', '-200.00'), (2026, 6, '200.00', '0.00', '200.00')]


# ---------------------------------------------------------------------------------------------------------------------
# Which levy claim a payment without a period settles (review round 2 of PR #1162).
#
# Pinned months count first. The walk then splits each unit share over the debtor's oldest open claims.
# A later receipt sees only the balances that earlier receipts left open.
#
# The world: levies of 1.000,00 EUR due 01.06. and 01.09.2026; by MEA each is Bernd 200,00 on unit 2, Bernd 200,00 on unit 3
# and Carla 200,00 on unit 2. The claims of the accounts: unit 2 400,00 and unit 3 200,00 per levy.
# ---------------------------------------------------------------------------------------------------------------------
from app.engine.dunning import find_overdue_items  # noqa: E402

AFTER = date(2026, 12, 1)  # every levy of the world is due by then


def levy_rows(owner, unit, months=(6, 9), amount='200.00', day=1):
    return [OwnSoll(owner, unit, KIND_LEVY, 2026, month, date(2026, month, day), Decimal(amount)) for month in months]


def two_levies():
    return levy_rows(BERND, U2) + levy_rows(BERND, U3) + levy_rows(CARLA, U2)


def late(owner, amount, day, *, out=False, reverses=None):
    """A Sonderzahlung without a period and without a unit."""
    return pay(owner, 'SONDERZAHLUNG', amount, day, out=out, reverses=reverses)


def overdue_levies(account, day=AFTER):
    return [(item.period_year, item.period_month) for item in find_overdue_items(
        account.open_items, day, grace_days=0) if item.payment_type == 'SONDERZAHLUNG']


def settled_rows(rows_of_unit, claim_amount):
    return [(2026, 6, claim_amount, claim_amount, '0.00'), (2026, 9, claim_amount, claim_amount, '0.00')]


def test_two_levies_paid_late_one_after_the_other_without_a_period_are_both_settled():
    # Unit 3 has levies of 200,00 due 01.06. and 01.09.2026, owed by Bernd, who pays 200,00 on 15.07. and 200,00 on 15.10.,
    # both without a period and without a unit. On 15.07. only the levy of June is due: it is the one open levy, 200,00 to
    # unit 3 under June. On 15.10. the levies due are June 200,00 and September 200,00, of which June is paid: September is
    # the one open levy, 200,00 under September. Unit 3: June Soll 200,00, Ist 200,00; September Soll 200,00, Ist 200,00; no
    # row without a period, nothing open, nothing overdue (Fristenmonitor).
    soll = levy_rows(BERND, U3)
    payments = [late(BERND, '200.00', date(2026, 7, 15)), late(BERND, '200.00', date(2026, 10, 15))]
    account = account_of(U3, payments, [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == settled_rows(None, '200.00')
    assert account.balance == Decimal('0.00') and overdue_levies(account) == []
    # After the first payment alone the levy of September is not paid, and only that one is open.
    first = account_of(U3, payments[:1], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(first) == [(2026, 6, '200.00', '200.00', '0.00'), (2026, 9, '200.00', '0.00', '200.00')]


def test_the_two_late_levy_payments_of_both_co_owners_settle_the_levies_of_the_co_owned_unit_too():
    # Bernd pays 400,00 and Carla 200,00 on 15.07., the same on 15.10., all without a period and without a unit. 15.07.:
    # Bernd's open levy is June, 200 : 200 -> 200,00 / 200,00 under June; Carla's 200,00 go to unit 2 under June. 15.10.:
    # June is paid for both, September is the one open levy of each: 200,00 / 200,00 and 200,00 under September.
    # Unit 2: per levy Soll 400,00 = Ist 200,00 + 200,00; unit 3: per levy Soll 200,00 = Ist 200,00; no position of its own.
    payments = [late(BERND, '400.00', date(2026, 7, 15)), late(CARLA, '200.00', date(2026, 7, 15)),
                late(BERND, '400.00', date(2026, 10, 15)), late(CARLA, '200.00', date(2026, 10, 15))]
    two = account_of(U2, payments, [levy('400.00', 6), levy('400.00', 9)], soll=two_levies())
    three = account_of(U3, payments, [levy('200.00', 6), levy('200.00', 9)], soll=two_levies())
    assert rows(two) == settled_rows(None, '400.00') and rows(three) == settled_rows(None, '200.00')
    assert overdue_levies(two) == [] and overdue_levies(three) == []


def test_carla_alone_paying_the_levies_of_the_co_owned_unit_settles_the_whole_oldest_claim_first():
    # A payment settles the unit's claim, irrespective of how much each debtor owes individually.
    payments = [late(CARLA, '200.00', date(2026, 7, 15)), late(CARLA, '200.00', date(2026, 10, 15))]
    account = account_of(U2, payments, [levy('400.00', 6), levy('400.00', 9)], soll=two_levies())
    assert rows(account) == [(2026, 6, '400.00', '400.00', '0.00'), (2026, 9, '400.00', '0.00', '400.00')]


def test_the_walk_takes_the_payments_by_value_date_whatever_the_order_of_booking():
    # The payment of 15.10. is booked before the one of 15.07. By value date the one of 15.07. comes first and settles June,
    # the one of 15.10. then finds only September open: the same accounts as when booked in order. Taken by booking, the
    # second payment would settle June first even though it has the later value date.
    october = late(BERND, '200.00', date(2026, 10, 15))
    july = late(BERND, '200.00', date(2026, 7, 15))
    account = account_of(U3, [october, july], [levy('200.00', 6), levy('200.00', 9)], soll=levy_rows(BERND, U3))
    assert rows(account) == settled_rows(None, '200.00') and overdue_levies(account) == []


def test_the_storno_of_the_first_late_payment_reallocates_the_second_to_the_oldest_claim():
    # Reversing July reopens June. October now settles June and leaves September open.
    soll = levy_rows(BERND, U3)
    first = late(BERND, '200.00', date(2026, 7, 15))
    second = late(BERND, '200.00', date(2026, 10, 15))
    storno = late(BERND, '200.00', date(2026, 7, 15), out=True, reverses=first.payment_id)
    account = account_of(U3, [first, second, storno], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == [(2026, 6, '200.00', '200.00', '0.00'), (2026, 9, '200.00', '0.00', '200.00')]
    assert overdue_levies(account) == [(2026, 9)]


def test_the_storno_of_the_last_late_payment_opens_the_last_levy_again_and_leaves_the_first_settled():
    # The payment of 15.10. is reversed: the walk sees the payment of 15.07. alone, June stays settled by it, September is
    # open again with exactly 200,00.
    soll = levy_rows(BERND, U3)
    first = late(BERND, '200.00', date(2026, 7, 15))
    second = late(BERND, '200.00', date(2026, 10, 15))
    storno = late(BERND, '200.00', date(2026, 10, 15), out=True, reverses=second.payment_id)
    account = account_of(U3, [first, second, storno], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == [(2026, 6, '200.00', '200.00', '0.00'), (2026, 9, '200.00', '0.00', '200.00')]
    assert overdue_levies(account) == [(2026, 9)]


def test_a_replacement_booked_with_the_value_date_of_the_reversed_payment_settles_both_levies_again():
    # The payment of 15.07. is reversed and booked again with the same value date: the walk sees the payment of 15.07. and the
    # one of 15.10. exactly as before the reversal, June and September are settled.
    soll = levy_rows(BERND, U3)
    first = late(BERND, '200.00', date(2026, 7, 15))
    second = late(BERND, '200.00', date(2026, 10, 15))
    storno = late(BERND, '200.00', date(2026, 7, 15), out=True, reverses=first.payment_id)
    again = late(BERND, '200.00', date(2026, 7, 15))
    account = account_of(U3, [first, second, storno, again], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == settled_rows(None, '200.00')


def test_a_replacement_dated_after_the_second_payment_settles_the_remaining_claim():
    # The October payment settles June and the later replacement settles September.
    soll = levy_rows(BERND, U3)
    first = late(BERND, '200.00', date(2026, 7, 15))
    second = late(BERND, '200.00', date(2026, 10, 15))
    storno = late(BERND, '200.00', date(2026, 7, 15), out=True, reverses=first.payment_id)
    again = late(BERND, '200.00', date(2026, 10, 20))
    account = account_of(U3, [first, second, storno, again], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == settled_rows(None, '200.00')


def test_two_levies_due_in_the_same_month_are_two_claims_settled_oldest_first():
    # Two claims with the same month retain separate due dates; each takes at most its open amount.
    soll = [OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 1), Decimal('200.00')),
            OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 20), Decimal('200.00'))]
    claims = [levy('200.00', 6, 1), levy('200.00', 6, 20)]
    first = late(BERND, '250.00', date(2026, 7, 25))
    one = account_of(U3, [first], claims, soll=soll)
    assert [(i.item.due_date, str(i.item.ist), str(i.item.open_amount)) for i in one.items] == [
        (date(2026, 6, 1), '200.00', '0.00'), (date(2026, 6, 20), '50.00', '150.00')]
    both = account_of(U3, [first, late(BERND, '150.00', date(2026, 8, 15))], claims, soll=soll)
    credit = credits_of([first], soll=soll, claims={U3: claims})[first.payment_id]
    assert [(c.claim_due_date, c.amount) for c in credit] == [(date(2026, 6, 1), Decimal('200.00')),
                                                           (date(2026, 6, 20), Decimal('50.00'))]
    assert [(i.item.due_date, str(i.item.ist), str(i.item.open_amount)) for i in both.items] == [
        (date(2026, 6, 1), '200.00', '0.00'), (date(2026, 6, 20), '200.00', '0.00')]


def test_a_payment_with_a_period_settles_its_levy_first_and_the_late_one_without_a_period_settles_the_other():
    # Bernd pays 200,00 for June with its period (10.06.), then 200,00 on 15.10. without a period. On 15.10. June is paid by
    # the payment with its period, so September is the one open levy: both settled, no row without a period.
    soll = levy_rows(BERND, U3)
    june = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 6, 10), year=2026, month=6)
    october = late(BERND, '200.00', date(2026, 10, 15))
    account = account_of(U3, [june, october], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == settled_rows(None, '200.00')


def test_a_levy_paid_ahead_with_its_period_leaves_the_other_levy_to_the_late_payment_without_a_period():
    # Bernd pays the levy of 01.09. ahead on 05.08. with the period 2026/09 (200,00); on 15.10. he pays 200,00 without a
    # period. Both levies are due then, September is paid, June is the one open levy: June is settled by the late payment.
    soll = levy_rows(BERND, U3)
    september = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 8, 5), year=2026, month=9)
    october = late(BERND, '200.00', date(2026, 10, 15))
    account = account_of(U3, [september, october], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == settled_rows(None, '200.00')


def test_a_levy_due_on_the_value_date_settles_its_claim_and_one_due_the_day_after_does_not():
    # Unassigned receipt on the due date settles the levy. The day before it is not eligible.
    on_the_day = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 1))
    day_before = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 5, 31))
    assert rows(account_of(U3, [on_the_day], [levy('200.00')])) == [(2026, 6, '200.00', '200.00', '0.00')]
    assert rows(account_of(U3, [day_before], [levy('200.00')])) == [
        (None, None, '0.00', '133.33', '-133.33'), (2026, 6, '200.00', '0.00', '200.00')]


def test_an_open_amount_that_comes_only_from_a_refund_names_no_claim():
    # A refund with no assigned claim does not reopen a settled levy for weighing another receipt.
    soll = levy_rows(BERND, U3, months=(6,))
    paid = late(BERND, '200.00', date(2026, 7, 15))
    refund = late(BERND, '90.00', date(2026, 7, 20), out=True)
    again = late(BERND, '100.00', date(2026, 7, 25))
    credits = credits_of([paid, refund, again], soll=soll)
    assert claims_of(credits, paid) == [(2026, 6, 'SONDERZAHLUNG')] and shares(credits, refund) == {U2: '-60.00', U3: '-30.00'}
    assert shares(credits, again) == {U2: '66.67', U3: '33.33'} and claims_of(credits, again) == [None, None]


@pytest.mark.parametrize(('amount', 'first_ist', 'second_ist', 'surplus'), [
    ('400.00', '200.00', '200.00', '0.00'),
    ('500.00', '200.00', '200.00', '100.00'),
    ('150.00', '150.00', '0.00', '0.00'),
])
def test_two_overdue_levies_settle_oldest_first(amount, first_ist, second_ist, surplus):
    soll = levy_rows(BERND, U3, months=(6, 7))
    account = account_of(U3, [late(BERND, amount, date(2026, 7, 15))],
                         [levy('200.00', 6), levy('200.00', 7)], soll=soll)
    expected = [(2026, 6, '200.00', first_ist, str(Decimal('200.00') - Decimal(first_ist))),
                (2026, 7, '200.00', second_ist, str(Decimal('200.00') - Decimal(second_ist)))]
    if Decimal(surplus):
        expected.insert(0, (None, None, '0.00', surplus, str(-Decimal(surplus))))
    assert rows(account) == expected


@pytest.mark.parametrize(('day', 'pinned_first'), [(10, True), (10, False), (11, False)])
def test_hausgeld_with_period_has_priority_even_if_booked_later(day, pinned_first):
    claims = [ExpectedCharge(2026, month, 'HAUSGELD_VORSCHUSS', Decimal('40.00'), due_date=date(2026, month, 1))
              for month in (3, 4)]
    unassigned = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 4, 10), unit=U3)
    pinned = pay(BERND, 'HAUSGELD_VORSCHUSS', '40.00', date(2026, 4, day), year=2026, month=3, unit=U3)
    if pinned_first:
        unassigned, pinned = (replace(unassigned, booked_at=pinned.booked_at), replace(pinned, booked_at=unassigned.booked_at))
    credits = credits_of([unassigned, pinned], claims={U3: claims})
    assert claims_of(credits, unassigned) == [(2026, 4, 'HAUSGELD_VORSCHUSS')]
    assert rows(account_of(U3, [unassigned, pinned], claims)) == [
        (2026, 3, '40.00', '40.00', '0.00'), (2026, 4, '40.00', '40.00', '0.00')]


@pytest.mark.parametrize('kind', ['HAUSGELD_VORSCHUSS', 'SONDERZAHLUNG'])
def test_hausgeld_and_levy_compete_by_due_date(kind):
    claims = [ExpectedCharge(2026, 6, 'HAUSGELD_VORSCHUSS', Decimal('40.00'), due_date=date(2026, 6, 1)),
              levy('200.00', 6, 15)]
    payment = pay(BERND, kind, '100.00', date(2026, 6, 20), unit=U3)
    assert rows(account_of(U3, [payment], claims)) == [
        (2026, 6, '40.00', '40.00', '0.00'), (2026, 6, '200.00', '60.00', '140.00')]


def test_named_periodless_payment_settles_its_unit_even_in_the_due_month():
    payment = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 6, 20), unit=U3)
    assert rows(account_of(U3, [payment], [levy('200.00')])) == [(2026, 6, '200.00', '200.00', '0.00')]


def test_cross_year_payment_settles_claim_in_its_year():
    payment = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2027, 1, 5), unit=U3)
    assert rows(account_of(U3, [payment], [levy('200.00', 12)])) == [(2026, 12, '200.00', '200.00', '0.00')]


def test_storno_of_one_payment_settling_multiple_levies_reopens_every_claim():
    claims = [levy('200.00', 6), levy('200.00', 7)]
    soll = levy_rows(BERND, U3, months=(6, 7))
    payment = late(BERND, '400.00', date(2026, 7, 15))
    storno = late(BERND, '400.00', date(2026, 7, 15), out=True, reverses=payment.payment_id)
    assert rows(account_of(U3, [payment], claims, soll=soll)) == [
        (2026, 6, '200.00', '200.00', '0.00'), (2026, 7, '200.00', '200.00', '0.00')]
    assert rows(account_of(U3, [payment, storno], claims, soll=soll)) == [
        (2026, 6, '200.00', '0.00', '200.00'), (2026, 7, '200.00', '0.00', '200.00')]

    later = late(BERND, '400.00', date(2026, 7, 16))
    credits = credits_of([payment, storno, later], soll=soll)
    assert credits[payment.payment_id] == credits[later.payment_id] == (
        UnitCredit(U3, Decimal('200'), (2026, 6), claim_type='SONDERZAHLUNG', claim_due_date=date(2026, 6, 1)),
        UnitCredit(U3, Decimal('200'), (2026, 7), claim_type='SONDERZAHLUNG', claim_due_date=date(2026, 7, 1)))
    assert credits[storno.payment_id] == tuple(replace(c, amount=-c.amount) for c in credits[payment.payment_id])


def test_split_over_units_keeps_the_cent_and_settles_each_unit_separately():
    payment = late(BERND, '400.01', date(2026, 7, 15))
    soll = levy_rows(BERND, U2, months=(6,)) + levy_rows(BERND, U3, months=(6,))
    assert rows(account_of(U2, [payment], [levy('200.00', 6)], soll=soll)) == [
        (None, None, '0.00', '0.01', '-0.01'), (2026, 6, '200.00', '200.00', '0.00')]
    assert rows(account_of(U3, [payment], [levy('200.00', 6)], soll=soll)) == [(2026, 6, '200.00', '200.00', '0.00')]


@pytest.mark.parametrize(('year', 'month'), [(2026, None), (None, 6), (None, None)])
def test_partial_period_receipts_allocate_and_leave_one_unassigned_credit(year, month):
    payment = pay(BERND, 'SONDERZAHLUNG', '250.00', date(2026, 6, 20), year=year, month=month, unit=U3)
    assert needs_allocation(payment)
    assert rows(account_of(U3, [payment], [levy('200.00')])) == [
        (None, None, '0.00', '50.00', '-50.00'), (2026, 6, '200.00', '200.00', '0.00')]
    refund = pay(BERND, 'SONDERZAHLUNG', '25.00', date(2026, 6, 21), year=year, month=month, unit=U3, out=True)
    assert not needs_allocation(refund)
    refund_credit = credits_of([refund])[refund.payment_id][0]
    assert credit_key(refund_credit, year, month, refund.payment_type) == (year, month, 'SONDERZAHLUNG')
    reversal = pay(BERND, 'SONDERZAHLUNG', '25.00', date(2026, 6, 21), year=year, month=month, unit=U3,
                   reverses=refund.payment_id)
    assert not needs_allocation(reversal)


def test_same_month_claims_with_different_debtor_groups_settle_for_a_continuous_co_owner():
    held = [OwnerPeriodInput(U2, BERND, START, None, Decimal('50')),
            OwnerPeriodInput(U2, CARLA, START, date(2026, 6, 10), Decimal('50')),
            OwnerPeriodInput(U2, DORA, date(2026, 6, 11), None, Decimal('50'))]
    claims = [levy('200.00', 6, 1), levy('200.00', 6, 20)]
    payment = pay(BERND, 'SONDERZAHLUNG', '450.00', date(2026, 6, 25), unit=U2)
    account = account_of(U2, [payment], claims, held=held, soll=[])
    assert rows(account) == [(None, None, '0.00', '50.00', '-50.00'),
                             (2026, 6, '200.00', '200.00', '0.00'), (2026, 6, '200.00', '200.00', '0.00')]
    assert [entry.debtors for entry in account.items if entry.item.soll] == [
        frozenset({BERND, CARLA}), frozenset({BERND, DORA})]


def test_ex_owner_settles_only_own_claims_and_cannot_settle_unknown_debtors_or_successor_claims():
    held = [OwnerPeriodInput(U3, BERND, START, date(2026, 6, 10), Decimal('100')),
            OwnerPeriodInput(U3, DORA, date(2026, 6, 21), None, Decimal('100'))]
    claims = [levy('200.00', 6, 1), levy('200.00', 6, 15), levy('200.00', 7, 1)]
    payment = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 10), unit=U3)
    account = account_of(U3, [payment], claims, held=held, soll=[])
    assert rows(account) == [(None, None, '0.00', '200.00', '-200.00'), (2026, 6, '200.00', '200.00', '0.00'),
                             (2026, 6, '200.00', '0.00', '200.00'), (2026, 7, '200.00', '0.00', '200.00')]
    assert account.items[2].debtors is None


def test_equal_due_dates_place_hausgeld_first():
    claims = [levy('200.00'), ExpectedCharge(2026, 6, 'HAUSGELD_VORSCHUSS', Decimal('40.00'), due_date=LEVY_DUE)]
    payment = pay(BERND, 'SONDERZAHLUNG', '100.00', date(2026, 6, 20), unit=U3)
    assert rows(account_of(U3, [payment], claims)) == [
        (2026, 6, '40.00', '40.00', '0.00'), (2026, 6, '200.00', '60.00', '140.00')]


def test_open_levy_weights_pool_only_credits_naming_levy_claims():
    soll = levy_rows(BERND, U2, months=(6, 7)) + levy_rows(BERND, U3, months=(6, 7))
    claims = claims_from_soll(soll)
    # June and July total 400 per unit. The 400 assigned to June consumes all of U2’s weight.
    # The unrelated August credit does not count.
    june = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 1), year=2026, month=6, unit=U2)
    unrelated = pay(BERND, 'SONDERZAHLUNG', '300.00', date(2026, 8, 1), year=2026, month=8, unit=U2)
    later = late(BERND, '300.00', date(2026, 9, 1))
    credits = credits_of([june, unrelated, later], soll=soll, claims=claims)
    assert claims_of(credits, unrelated) == [None]
    assert shares(credits, later) == {U3: '300.00'}
    # With June unpaid, counting the unrelated credit would distort equal weights.
    assert shares(credits_of([unrelated, later], soll=soll, claims=claims), later) == {U2: '150.00', U3: '150.00'}


def test_open_levy_weight_ignores_a_hausgeld_receipt_allocated_to_a_levy():
    soll = levy_rows(BERND, U2, months=(6,)) + levy_rows(BERND, U3, months=(6,))
    paid = pay(BERND, 'HAUSGELD_VORSCHUSS', '200.00', date(2026, 7, 1), unit=U2)
    later = late(BERND, '150.00', date(2026, 7, 15))
    credits = credits_of([paid, later], soll=soll)
    assert claims_of(credits, paid) == [(2026, 6, 'SONDERZAHLUNG')]
    assert shares(credits, later) == {U2: '75.00', U3: '75.00'}


# ---------------------------------------------------------------------------------------------------------------------
# Random sequences: the walk and the account never disagree about which claim a credit settles.
# ---------------------------------------------------------------------------------------------------------------------
def random_world(rng):
    """Two units, changing owners (including a continuous co-owner), claims over three years and same-month levies."""
    change = date(2026, 6, 15)
    held = [OwnerPeriodInput(U2, BERND, START, None, Decimal('50')),
            OwnerPeriodInput(U2, CARLA, START, change - timedelta(days=1), Decimal('50')),
            OwnerPeriodInput(U2, DORA, change, None, Decimal('50')),
            OwnerPeriodInput(U3, rng.choice([BERND, CARLA, DORA]), START, None, Decimal('100'))]
    soll = []
    for unit in (U2, U3):
        dues = [(date(year, month, 2), KIND_HAUSGELD) for year in (2025, 2026, 2027) for month in range(1, 13)]
        dues += [(date(2026, 6, day), KIND_LEVY) for day in (1, 20)]
        dues += [(date(rng.randint(2025, 2027), rng.randint(1, 12), rng.randint(1, 28)), KIND_LEVY)
                 for _ in range(2)]
        for due, kind in dues:
            for h in held:
                if h.unit_id == unit and h.valid_from <= due and (h.valid_to is None or h.valid_to >= due):
                    amount = Decimal('20.00') if kind == KIND_HAUSGELD else Decimal(rng.randint(5000, 40000)) / 100
                    soll.append(OwnSoll(h.owner_profile_id, unit, kind, due.year, due.month, due, amount))
    return held, soll, claims_from_soll(soll)


def random_payments(rng, held, count):
    payments = []
    for _ in range(count):
        payer = rng.choice([BERND, CARLA, DORA])
        kind = rng.choice(['SONDERZAHLUNG'] * 3 + ['HAUSGELD_VORSCHUSS'])
        amount = Decimal(rng.randint(1, 80000)) / 100
        day = date(rng.randint(2025, 2027), rng.randint(1, 12), rng.randint(1, 28))
        year, month = rng.choice([(None, None)] * 5 + [(2026, rng.randint(1, 12)), (2026, None), (None, 6)])
        unit = rng.choice([h.unit_id for h in held if h.owner_profile_id == payer]) if rng.random() < .2 else None
        out = rng.random() < .1
        payment = pay(payer, kind, str(amount), day, year=year, month=month, unit=unit, out=out)
        payments.append(payment)
        if rng.random() < .2:
            payments.append(pay(payer, kind, str(amount), day, year=year, month=month, unit=unit, out=not out,
                                reverses=payment.payment_id))
    return payments


def check_walk(rng, held, soll, claims, payments):
    credits = credit_to_units(payments, soll, held, MEA, claims)
    reversed_ids = {p.reverses_id for p in payments if p.reverses_id is not None}
    counted = [p for p in payments if p.reverses_id is None and p.payment_id not in reversed_ids]
    walk = sorted(counted, key=lambda p: (p.value_date, p.booked_at, p.payment_id))
    walk = [p for p in walk if p.period_year is not None and p.period_month is not None] + [
        p for p in walk if p.period_year is None or p.period_month is None]
    period = (date(2025, 1, 1), date(2027, 12, 31))
    marked = 0
    for p in payments:
        assert sum((c.amount for c in credits[p.payment_id]), Decimal('0.00')) == p.signed_amount
        assert all((c.amount > 0) == (p.signed_amount > 0) for c in credits[p.payment_id])
        if p.reverses_id is not None:
            assert credits[p.payment_id] == tuple(
                replace(c, amount=-c.amount) for c in credits[p.reverses_id])
    shuffled = payments[:]
    rng.shuffle(shuffled)
    assert credit_to_units(shuffled, soll, held, MEA, claims) == credits

    for unit in claims:
        history = []
        unit_holdings = [h for h in held if h.unit_id == unit]

        for p in walk:
            shares = [c for c in credits[p.payment_id] if c.unit_id == unit]
            if needs_allocation(p) and shares:
                before = unit_account(claims[unit], history, unit_holdings, as_of=p.value_date, period=period)
                due = sorted((entry.item for entry in before.items if entry.debtors and p.payer in entry.debtors
                              and entry.item.soll and entry.item.open_amount > 0 and entry.item.due_date <= p.value_date),
                             key=lambda item: (item.due_date, item.payment_type, item.period_year, item.period_month))
                remaining = sum(c.amount for c in shares)
                allocated = sum(c.amount for c in shares if c.claim is not None)
                assert allocated == min(remaining, sum(item.open_amount for item in due))
                for share in shares:
                    if allocated:
                        item = due.pop(0)
                        assert (*share.claim, share.claim_type) == (item.period_year, item.period_month, item.payment_type)
                        assert share.claim_due_date == item.due_date
                        assert share.amount == min(item.open_amount, allocated)
                        allocated -= share.amount
                        marked += 1
                    else:
                        assert share.claim is None and share.amount == remaining
                    remaining -= share.amount
            else:
                assert all(c.claim_due_date is None for c in shares)
            history.extend(credit_input(c, p.payment_id, p.payment_type, p.period_year, p.period_month, p.payer, p.value_date)
                           for c in shares)
        account = unit_account(claims[unit], credit_inputs(unit, payments, credits), unit_holdings,
                               as_of=period[1], period=period)
        credited = [(p, c) for p in counted for c in credits[p.payment_id] if c.unit_id == unit]
        assert account.soll_total == sum(c.amount for c in claims[unit])
        assert account.ist_total == sum(c.amount for _, c in credited)
        assert account.balance == account.soll_total - account.ist_total
        assert sum(entry.item.open_amount for entry in account.items) == account.balance
        expected, shown = {}, {}
        for p, c in credited:
            key = credit_key(c, p.period_year, p.period_month, p.payment_type)
            expected[key] = expected.get(key, Decimal('0.00')) + c.amount
        for entry in account.items:
            key = (entry.item.period_year, entry.item.period_month, entry.item.payment_type)
            shown[key] = shown.get(key, Decimal('0.00')) + entry.item.ist
        assert {k: v for k, v in shown.items() if v} == {k: v for k, v in expected.items() if v}
    return marked


def test_the_walk_and_the_account_agree_on_the_claim_of_every_credit_over_random_sequences():
    rng = random.Random(20261208)
    marked = 0
    for _ in range(100):
        held, soll, claims = random_world(rng)
        marked += check_walk(rng, held, soll, claims, random_payments(rng, held, rng.randint(2, 9)))
    assert marked > 150


def test_three_hundred_payments_over_thirty_six_monthly_claims():
    rng = random.Random(1180)
    held = [OwnerPeriodInput(U3, BERND, START, None)]
    claims = {U3: [ExpectedCharge(year, month, 'HAUSGELD_VORSCHUSS', Decimal('40.00'), due_date=date(year, month, 1))
                   for year in (2025, 2026, 2027) for month in range(1, 13)]}
    payments = [pay(BERND, 'HAUSGELD_VORSCHUSS', '5.00', date(2027, 12, 31), unit=U3) for _ in range(300)]
    assert check_walk(rng, held, [], claims, payments) == 288  # 36 × 40 / 5, with 60 left over


def test_eligible_claims_are_built_and_visited_once_as_receipts_grow(monkeypatch):
    held = [OwnerPeriodInput(U3, CARLA, START, None), OwnerPeriodInput(U3, BERND, date(2025, 1, 1), None)]
    real_account, real_get = unit_engine.unit_account, unit_engine.OpenItem.__getattribute__
    builds = visits = 0

    def account(*args, **kwargs):
        nonlocal builds
        builds += 1
        return real_account(*args, **kwargs)

    def get(item, name):
        nonlocal visits
        if name == 'due_date':
            visits += 1
        return real_get(item, name)

    monkeypatch.setattr(unit_engine, 'unit_account', account)
    monkeypatch.setattr(unit_engine.OpenItem, '__getattribute__', get)

    def work(n):
        nonlocal builds, visits
        builds = visits = 0
        dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(n)]
        claims = {U3: [ExpectedCharge(d.year, d.month, 'SONDERZAHLUNG', Decimal('1.01'), due_date=d) for d in dates]}
        soll = [OwnSoll(BERND, U3, KIND_LEVY, d.year, d.month, d, Decimal('1.01')) for d in dates]
        # Unnamed receipts use the open-levy fallback, including one overpayment.
        payments = [pay(BERND, 'SONDERZAHLUNG', '1.01', date(2026, 12, 31)) for _ in range(n + 1)]
        # Carla alone owes an earlier claim. Each reversed receipt reaches past it,
        # but must not rescan the settled co-owned claims.
        claims[U3].append(ExpectedCharge(2024, 12, 'SONDERZAHLUNG', Decimal('0.01'), due_date=date(2024, 12, 1)))
        pairs = []
        for _ in range(n):
            original = pay(CARLA, 'SONDERZAHLUNG', '1.01', date(2026, 12, 31), unit=U3)
            pairs.extend([original, pay(CARLA, 'SONDERZAHLUNG', '1.01', original.value_date,
                                        unit=U3, out=True, reverses=original.payment_id)])
        credited = credit_to_units(payments + pairs, soll, held, MEA, claims)
        assert all([c.claim_due_date for c in credited[p.payment_id]] == [date(2024, 12, 1), None] for p in pairs)
        assert [credited[p.payment_id][0].claim_due_date for p in payments] == [*dates, None]
        return builds, visits

    small, large = work(60), work(120)
    assert small[0] <= 2 and large[0] <= 2
    assert 0 < small[1] <= 1200 and large[1] <= 2 * small[1] + 10


def test_pinned_levy_fallback_only_reads_affected_months(monkeypatch):
    held = [OwnerPeriodInput(U3, BERND, START, None)]
    real_account = unit_engine.unit_account
    visits = 0

    def account(charges, payments, *args, **kwargs):
        nonlocal visits
        visits += len(charges) + len(payments)
        return real_account(charges, payments, *args, **kwargs)

    monkeypatch.setattr(unit_engine, 'unit_account', account)

    def work(n):
        nonlocal visits
        visits = 0
        months = [(2020 + i // 12, i % 12 + 1) for i in range(n)]
        claims = {U3: [ExpectedCharge(y, m, 'SONDERZAHLUNG', Decimal('1'), due_date=date(y, m, 1))
                       for y, m in months]}
        soll = [OwnSoll(BERND, U3, KIND_LEVY, y, m, date(y, m, 1), Decimal('1')) for y, m in months]
        # Each payment has a month with no levy of its own, so it uses the open levy weight.
        payments = [pay(BERND, 'SONDERZAHLUNG', '1', date(2030, 1, 1), year=2030, month=1) for _ in months]
        credit_to_units(payments, soll, held, MEA, claims)
        return visits

    small, large = work(30), work(60)
    assert small <= 60 and large <= 2 * small + 2


def test_pinned_levy_money_reduces_the_payers_whole_unit_weight():
    # Bernd owes half of both 200 levies on U2 and all 100 on U3. Paying 200 for June on U2
    # consumes both of his own shares in the pool, leaving only U3.
    soll = [OwnSoll(owner, U2, KIND_LEVY, 2026, 6, date(2026, 6, day), Decimal('100.00'))
            for owner in (BERND, CARLA) for day in (1, 20)]
    soll += levy_rows(BERND, U3, months=(6,), amount='100.00')
    pinned = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 6, 25), year=2026, month=6, unit=U2)
    receipt = late(BERND, '200.00', date(2026, 7, 1))
    assert shares(credits_of([pinned, receipt], soll=soll), receipt) == {U3: '200.00'}


def test_mea_split_settles_only_each_units_own_claims():
    # No August Hausgeld weights. Each share goes to that unit's June levy only.
    receipt = pay(BERND, 'HAUSGELD_VORSCHUSS', '400.00', date(2026, 8, 15))
    claims = {U2: [levy('200.00')], U3: [levy('200.00')]}
    credits = credits_of([receipt], soll=[], claims=claims)
    assert shares(credits, receipt) == {U2: '266.67', U3: '133.33'}
    assert [(c.unit_id, c.amount, (*c.claim, c.claim_type) if c.claim else None) for c in credits[receipt.payment_id]] == [
        (U2, Decimal('200'), (2026, 6, 'SONDERZAHLUNG')), (U2, Decimal('66.67'), None),
        (U3, Decimal('133.33'), (2026, 6, 'SONDERZAHLUNG'))]


def test_later_free_money_covers_the_refund_and_leaves_ten_in_credit():
    payments = [pay(BERND, 'SONDERZAHLUNG', amount, date(2026, 6, day), unit=U3, out=out)
                for amount, day, out in [('200.00', 1, False), ('90.00', 2, True), ('100.00', 3, False)]]
    credits = credits_of(payments)
    assert [credits[p.payment_id][0].amount for p in payments] == [200, -90, 100]
    assert [claims_of(credits, p)[0] for p in payments] == [(2026, 6, 'SONDERZAHLUNG'), None, None]
    assert rows(account_of(U3, payments, [levy('200.00')])) == [
        (None, None, '0.00', '10.00', '-10.00'), (2026, 6, '200.00', '200.00', '0.00')]


def refund_account(payments, claims, *, held=HELD, unit=U3, period=YEAR, as_of=date(2027, 1, 10)):
    credits = credits_of(payments, soll=[], held=held, claims={unit: claims})
    owners = [h for h in held if h.unit_id == unit]
    settled = unit_engine.settle_unit(credit_inputs(unit, payments, credits), claims, owners, as_of=as_of)
    return unit_account(claims, settled, owners,
                        as_of=as_of, period=period, for_dunning=True)


def refund_positions(account):
    return [(entry.item.due_date, entry.item.open_amount) for entry in account.items]


@pytest.mark.parametrize('day', [date(2026, 3, 9), date(2026, 3, 18)])
def test_a_periodless_receipt_repays_the_refund_before_the_installment(day):
    kind = 'HAUSGELD_VORSCHUSS'
    claims = [ExpectedCharge(2026, 3, kind, Decimal('400.00'), due_date=date(2026, 3, 6))]
    refund = pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U3, out=True)
    receipt = pay(BERND, kind, '50.00', day, unit=U3)
    account = refund_account([refund, receipt], claims)
    assert refund_positions(account) == [(date(2026, 3, 10), 0), (date(2026, 3, 6), 400)]


def test_the_oldest_of_two_refunds_is_settled_before_an_installment():
    kind = 'HAUSGELD_VORSCHUSS'
    claims = [ExpectedCharge(2026, 3, kind, Decimal('400.00'), due_date=date(2026, 3, 6))]
    first = pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U3, out=True)
    second = pay(BERND, kind, '30.00', date(2026, 3, 15), unit=U3, out=True)
    receipt = pay(BERND, kind, '50.00', date(2026, 3, 18), unit=U3)
    assert refund_positions(refund_account([first, second], claims)) == [
        (date(2026, 3, 10), 50), (date(2026, 3, 15), 30), (date(2026, 3, 6), 400)]
    assert refund_positions(refund_account([first, second, receipt], claims)) == [
        (date(2026, 3, 10), 0), (date(2026, 3, 15), 30), (date(2026, 3, 6), 400)]


def test_a_cross_year_refund_keeps_its_day_until_settled_despite_older_installments():
    kind = 'HAUSGELD_VORSCHUSS'
    claims = [ExpectedCharge(2026, 3, kind, Decimal('400.00'), due_date=date(2026, 3, 6))]
    refund = pay(BERND, kind, '50.00', date(2026, 12, 20), unit=U3, out=True)
    part = pay(BERND, kind, '20.00', date(2027, 1, 5), unit=U3)
    rest = pay(BERND, kind, '30.00', date(2027, 1, 6), unit=U3)
    period = (date(2026, 12, 1), date(2026, 12, 31))
    assert refund_positions(refund_account([refund, part], claims, period=period)) == [(date(2026, 12, 20), 30)]
    assert refund_positions(refund_account([refund, part, rest], claims, period=period)) == [(date(2026, 12, 20), 0)]


def test_known_assigned_excess_and_periodless_money_repay_refunds_before_installments():
    kind = 'HAUSGELD_VORSCHUSS'
    claims = [ExpectedCharge(2026, month, kind, Decimal('400.00'), due_date=date(2026, month, 6)) for month in (3, 4)]
    refund = pay(BERND, kind, '50.00', date(2026, 4, 10), unit=U3, out=True)
    pinned = pay(BERND, kind, '420.00', date(2026, 3, 6), year=2026, month=3, unit=U3)
    receipt = pay(BERND, kind, '60.00', date(2026, 4, 18), unit=U3)
    assert refund_positions(refund_account([refund, pinned, receipt], claims)) == [
        (date(2026, 4, 10), 0), (date(2026, 3, 6), 0), (date(2026, 4, 6), 370)]


def test_refund_priority_stays_with_its_unit_debtor_group_and_payment_type():
    kind = 'HAUSGELD_VORSCHUSS'
    day = date(2026, 3, 6)
    claims = [ExpectedCharge(2026, 3, kind, Decimal('400.00'), due_date=day)]
    # None of these refunds can use Bernd's Hausgeld receipt on U3.
    refunds = [pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U2, out=True),
               pay(CARLA, kind, '50.00', date(2026, 3, 10), unit=U3, out=True),
               pay(BERND, 'SONDERZAHLUNG', '50.00', date(2026, 3, 10), unit=U3, out=True)]
    receipt = pay(BERND, kind, '50.00', date(2026, 3, 18), unit=U3)
    account = refund_account([*refunds, receipt], claims, as_of=date(2026, 3, 20))
    assert sorted(refund_positions(account)) == [(day, 350), (date(2026, 3, 10), 50), (date(2026, 3, 10), 50)]


def test_a_backdated_receipt_reopens_the_levy_after_the_refund_date():
    claim = levy('200.00', 3, 6)
    receipt = pay(BERND, 'SONDERZAHLUNG', '80.00', date(2026, 3, 9), unit=U3)
    refund = pay(BERND, 'SONDERZAHLUNG', '50.00', date(2026, 3, 10), unit=U3, out=True)
    assert refund_positions(refund_account([receipt, refund], [claim])) == [
        (date(2026, 3, 10), 0), (date(2026, 3, 6), 170)]


def test_a_refund_does_not_consume_a_successor_groups_receipt_on_the_same_unit():
    day = date(2026, 4, 6)
    kind = 'HAUSGELD_VORSCHUSS'
    held = [OwnerPeriodInput(U3, BERND, START, date(2026, 3, 31)),
            OwnerPeriodInput(U3, CARLA, date(2026, 4, 1), None)]
    claims = [ExpectedCharge(2026, 4, kind, Decimal('400.00'), due_date=day)]
    refund = pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U3, out=True)
    receipt = pay(CARLA, kind, '50.00', date(2026, 4, 18), unit=U3)
    assert refund_positions(refund_account([refund, receipt], claims, held=held)) == [
        (date(2026, 3, 10), 50), (day, 350)]


def test_a_cancelled_refund_leaves_the_receipt_available_for_its_installment():
    day = date(2026, 3, 6)
    kind = 'HAUSGELD_VORSCHUSS'
    claims = [ExpectedCharge(2026, 3, kind, Decimal('400.00'), due_date=day)]
    refund = pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U3, out=True)
    reversal = pay(BERND, kind, '50.00', refund.value_date, unit=U3, reverses=refund.payment_id)
    receipt = pay(BERND, kind, '50.00', date(2026, 3, 18), unit=U3)
    assert refund_positions(refund_account([refund, reversal, receipt], claims)) == [(day, 350)]


def test_a_receipt_reaching_competing_plans_is_refused_even_when_a_refund_would_take_it():
    kind = 'HAUSGELD_VORSCHUSS'
    day = date(2026, 3, 6)
    alternatives = {U3: [[ExpectedCharge(2026, 3, kind, Decimal(amount), due_date=day)]
                        for amount in ('400.00', '500.00')]}
    refund = pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U3, out=True)
    receipt = pay(BERND, kind, '50.00', date(2026, 3, 18), unit=U3)
    with pytest.raises(unit_engine.HausgeldPlanAmbiguous):
        credit_to_units([refund, receipt], [], HELD, MEA, {}, ambiguous_claims=alternatives)
    with pytest.raises(unit_engine.HausgeldPlanAmbiguous):
        credit_to_units([refund, replace(receipt, amount=Decimal('50.01'))], [], HELD, MEA, {}, ambiguous_claims=alternatives)


def test_refund_repayment_leaves_both_levies_open_for_a_later_unnamed_receipt():
    kind = 'HAUSGELD_VORSCHUSS'
    refund = pay(BERND, kind, '100.00', date(2026, 6, 10), unit=U2, out=True)
    repayment = pay(BERND, kind, '100.00', date(2026, 6, 18), unit=U2)
    receipt = late(BERND, '200.00', date(2026, 7, 1))
    soll = levy_rows(BERND, U2, months=(6,), amount='100.00') + levy_rows(BERND, U3, months=(6,), amount='100.00')
    credits = credits_of([refund, repayment, receipt], soll=soll)
    assert claims_of(credits, repayment) == [(2026, 6, 'SONDERZAHLUNG')]
    assert shares(credits, receipt) == {U2: '100.00', U3: '100.00'}
    assert_settled_balances(credits, [refund, repayment, receipt], ['0', '0'])


def test_early_unassigned_money_repays_the_refund_without_reserving_the_later_receipt():
    kind = 'HAUSGELD_VORSCHUSS'
    claim = ExpectedCharge(2026, 3, kind, Decimal('400.00'), due_date=date(2026, 3, 6))
    early = pay(BERND, kind, '50.00', date(2026, 3, 1), unit=U3)
    refund = pay(BERND, kind, '50.00', date(2026, 3, 10), unit=U3, out=True)
    later = pay(BERND, kind, '50.00', date(2026, 3, 18), unit=U3)
    assert refund_positions(refund_account([early, refund, later], [claim])) == [
        (date(2026, 3, 10), 0), (date(2026, 3, 6), 350)]


def test_an_unnamed_receipt_uses_its_actual_open_levy_weights_and_repays_the_refund_on_its_unit():
    kind = 'SONDERZAHLUNG'
    refund = pay(BERND, kind, '200.00', date(2026, 6, 10), unit=U2, out=True)
    repayment = pay(BERND, kind, '100.00', date(2026, 6, 18), unit=U2)
    receipt = late(BERND, '100.00', date(2026, 7, 1))
    soll = levy_rows(BERND, U2, months=(6,), amount='100.00') + levy_rows(BERND, U3, months=(6,), amount='100.00')
    credits = credits_of([refund, repayment, receipt], soll=soll)
    assert claims_of(credits, repayment) == [(2026, 6, 'SONDERZAHLUNG')]
    assert shares(credits, receipt) == {U3: '100.00'}
    assert_settled_balances(credits, [refund, repayment, receipt], ['200.00', '0.00'])


def assert_settled_balances(credits, payments, amounts):
    for unit, amount in zip((U2, U3), amounts):
        held = [h for h in HELD if h.unit_id == unit]
        claims = [levy('100.00')]
        settled = unit_engine.settle_unit(credit_inputs(unit, payments, credits), claims, held, as_of=YEAR[1])
        account = unit_account(claims, settled, held, as_of=YEAR[1], period=YEAR)
        assert sum(i.open_amount for i in account.open_items) == Decimal(amount)


def test_missing_mea_refuses_a_receipt_when_both_levy_weights_are_exhausted():
    kind = 'SONDERZAHLUNG'
    payments = [pay(BERND, kind, '100.00', date(2026, 6, day), unit=unit, out=out)
                for unit in (U2, U3) for day, out in [(10, True), (18, False)]]
    receipt = late(BERND, '200.00', date(2026, 7, 1))
    soll = levy_rows(BERND, U2, months=(6,), amount='100.00') + levy_rows(BERND, U3, months=(6,), amount='100.00')
    with pytest.raises(UnitCreditError):
        credits_of([*payments, receipt], soll=soll, mea={U2: None, U3: None})
    credits = credits_of([*payments, receipt], soll=soll)
    assert claims_of(credits, receipt) == [None, None]
    assert shares(credits, receipt) == {U2: '133.33', U3: '66.67'}
    assert_settled_balances(credits, [*payments, receipt], ['-33.33', '33.33'])


def test_an_unnamed_refund_uses_mea_after_both_levy_weights_are_exhausted():
    kind = 'SONDERZAHLUNG'
    payments = [pay(BERND, kind, '100.00', date(2026, 6, day), unit=unit, out=out)
                for unit in (U2, U3) for day, out in [(10, True), (18, False)]]
    refund = late(BERND, '20.00', date(2026, 7, 1), out=True)
    soll = levy_rows(BERND, U2, months=(6,), amount='100.00') + levy_rows(BERND, U3, months=(6,), amount='100.00')
    credits = credits_of([*payments, refund], soll=soll)
    assert shares(credits, refund) == {U2: '-13.33', U3: '-6.67'}


def test_each_refund_uses_its_later_repayment_before_taking_money_from_an_earlier_claim():
    kind = 'HAUSGELD_VORSCHUSS'
    held = [OwnerPeriodInput(U3, BERND, START, None), OwnerPeriodInput(U3, CARLA, date(2026, 3, 1), None)]
    claim = ExpectedCharge(2026, 2, kind, Decimal('100.00'), due_date=date(2026, 2, 6))
    payments = [pay(BERND, kind, '50.00', date(2026, month, 10), unit=U3, out=True) for month in (3, 4)]
    payments += [pay(BERND, kind, '100.00', date(2026, 3, 18), unit=U3),
                 pay(CARLA, kind, '50.00', date(2026, 4, 18), unit=U3)]
    result = refund_account(payments, [claim], held=held)
    assert refund_positions(result) == [(date(2026, 3, 10), 0), (date(2026, 4, 10), 0), (date(2026, 2, 6), 50)]


def test_an_unrelated_unnamed_refund_does_not_change_the_money_available_to_a_refund():
    kind = 'SONDERZAHLUNG'
    payments = [pay(BERND, kind, '50.00', date(2026, 6, 1), unit=U2),
                pay(BERND, kind, '50.00', date(2026, 6, 10), unit=U2, out=True),
                pay(BERND, kind, '100.00', date(2026, 6, 10), unit=U3, out=True),
                pay(BERND, kind, '100.00', date(2026, 6, 18), unit=U3),
                late(BERND, '50.00', date(2026, 7, 1))]
    unit = uuid.UUID(int=4)
    held = [*HELD, OwnerPeriodInput(unit, DORA, START, None)]
    soll = levy_rows(BERND, U2, months=(6,), amount='100.00') + levy_rows(BERND, U3, months=(6,), amount='100.00')
    unrelated = late(DORA, '10.00', date(2026, 7, 2), out=True)
    before = credits_of(payments, soll=soll, held=held)
    after = credits_of([*payments, unrelated], soll=soll, held=held)
    assert all(after[p.payment_id] == before[p.payment_id] for p in payments)


def test_an_unnamed_refund_uses_free_money_before_the_earlier_levy_payment():
    soll = levy_rows(BERND, U2, months=(6,), amount='100.00') + levy_rows(BERND, U3, months=(6,), amount='100.00')
    refund = late(BERND, '20.00', date(2026, 7, 1), out=True)
    repayment = pay(BERND, 'SONDERZAHLUNG', '10.00', date(2026, 7, 2), unit=U2)
    later = late(BERND, '300.00', date(2026, 7, 3))
    credits = credits_of([refund, repayment, later], soll=soll)
    assert claims_of(credits, repayment) == [(2026, 6, 'SONDERZAHLUNG')]
    assert shares(credits, later) == {U2: '142.11', U3: '157.89'}
    assert_settled_balances(credits, [refund, repayment, later], ['-42.11', '-47.89'])
