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
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import (
    KIND_HAUSGELD, KIND_LEVY, OwnerPayment, OwnSoll, UnitCredit, UnitCreditError, credit_key, credit_to_units,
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


def credits_of(payments, *, soll=SOLL, held=HELD, mea=MEA):
    return credit_to_units(payments, soll, held, mea)


def shares(credits, payment):
    """{unit: amount} a payment is credited to, as strings."""
    return {credit.unit_id: str(credit.amount) for credit in credits[payment.payment_id]}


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
    credits = credit_to_units(payments, soll, held, mea)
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
    """The levy claim (year, month) each credit of a payment was weighed by, None where it was weighed by nothing of the kind."""
    return [credit.levy_claim for credit in credits[payment.payment_id]]


def test_only_a_credit_weighed_by_the_open_levy_names_its_claim_and_a_storno_mirrors_it():
    # Only step 3.4 weighs by the open levy: not a payment with its period (June: 200,00 / 200,00 by the levy due in June),
    # not one that names its unit, not one that finds no open levy (the further 400,00 of 15.08.: MEA 266,67 / 133,33). The
    # levy of the example is due 01.06.2026, so the claim of the payment of 15.07. is (2026, 6).
    by_period = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 3), year=2026, month=6)
    assert claims_of(credits_of([by_period]), by_period) == [None, None]
    named = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15), unit=U2)
    assert claims_of(credits_of([named]), named) == [None]
    late_payment = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15))
    further = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 8, 15))
    credits = credits_of([late_payment, further])
    assert claims_of(credits, late_payment) == [(2026, 6), (2026, 6)] and claims_of(credits, further) == [None, None]
    # The Storno of the late payment takes -200,00 / -200,00 with the same claim, so that it names where its original was.
    storno = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 7, 15), out=True, reverses=late_payment.payment_id)
    credits = credits_of([late_payment, storno])
    assert shares(credits, storno) == {U2: '-200.00', U3: '-200.00'} and claims_of(credits, storno) == [(2026, 6), (2026, 6)]


def test_a_credit_is_counted_under_its_claim_else_under_the_period_of_its_payment():
    own = UnitCredit(U2, Decimal('10.00'))
    claim = UnitCredit(U2, Decimal('10.00'), (2026, 6))
    assert credit_key(own, 2026, 8) == (2026, 8) and credit_key(own, None, None) == (None, None)
    assert credit_key(claim, None, None) == (2026, 6) and credit_key(claim, 2026, 8) == (2026, 6)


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
        mine = [credit for credit in credits[p.payment_id] if credit.unit_id == unit]
        amount = sum((credit.amount for credit in mine), Decimal('0.00'))
        if amount:
            year, month = credit_key(mine[0], p.period_year, p.period_month)
            inputs.append(PaymentInput(
                payment_id=p.payment_id, payment_type=p.payment_type, direction='IN' if amount > 0 else 'OUT',
                amount=abs(amount), period_year=year, period_month=month, owner_profile_id=p.payer, value_date=p.value_date))
    return inputs


def account_of(unit, payments, claims, *, soll=SOLL, held=HELD, mirror_the_service=True):
    """The account of one unit as `PaymentService.unit_account` builds it."""
    inputs = credit_inputs(unit, payments, credits_of(payments, soll=soll, held=held), mirror_the_service=mirror_the_service)
    return unit_account(claims, inputs, [h for h in held if h.unit_id == unit], as_of=date(2026, 12, 31), period=YEAR)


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


def test_a_payment_larger_than_the_open_levy_leaves_the_surplus_as_a_credit_on_its_claim():
    # Bernd pays 500,00 on 15.07.2026 without a period: his open levy is 200,00 : 200,00, so 250,00 / 250,00 (the parts add up to
    # 500,00). Unit 2: Soll 400,00, Ist 250,00, open 150,00 (Carla paid nothing). Unit 3: Soll 200,00, Ist 250,00, open -50,00:
    # the surplus of 50,00 stays a credit, on the claim it was paid on.
    payments = [pay(BERND, 'SONDERZAHLUNG', '500.00', date(2026, 7, 15))]
    assert sum((c.amount for c in credits_of(payments)[payments[0].payment_id]), Decimal('0.00')) == Decimal('500.00')
    assert rows(account_of(U2, payments, [levy('400.00')])) == [(2026, 6, '400.00', '250.00', '150.00')]
    assert rows(account_of(U3, payments, [levy('200.00')])) == [(2026, 6, '200.00', '250.00', '-50.00')]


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


def test_with_two_levies_open_at_once_the_credit_stays_a_position_of_its_own_until_the_owner_decides():
    # Both levies of unit 3 (200,00 due 01.03. and 200,00 due 01.06.2026) are open; Bernd's 200,00 on 15.07.2026 without a
    # period are weighed by his open levy of 400,00 and credited to unit 3. Which of the two claims they settle is no rule
    # of #1125, so nothing is guessed: both stay open with 200,00 and the credit stays a position of its own, as before.
    soll = [OwnSoll(BERND, U3, KIND_LEVY, 2026, 3, date(2026, 3, 1), Decimal('200.00')),
            OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 1), Decimal('200.00'))]
    late = pay(BERND, 'SONDERZAHLUNG', '200.00', date(2026, 7, 15))
    account = account_of(U3, [late], [levy('200.00', 3), levy('200.00', 6)], soll=soll)
    assert rows(account) == [(None, None, '0.00', '200.00', '-200.00'), (2026, 3, '200.00', '0.00', '200.00'),
                             (2026, 6, '200.00', '0.00', '200.00')]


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
# One walk decides it: `credit_to_units` takes the payments in the order of their value dates, and the credit it weighs by the
# levy its payer still has open says which levy that was. The account files the credit under exactly that claim and selects
# nothing itself, so a second payment finds the first one's levy settled and settles the next.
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
        account.open_items, day, grace_days=0, current_year=2026) if item.payment_type == 'SONDERZAHLUNG']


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


def test_carla_alone_paying_the_levies_of_the_co_owned_unit_one_after_the_other_settles_her_part_of_each():
    # Carla pays 200,00 on 15.07. and 200,00 on 15.10. without a period; Bernd pays nothing. Her open levy is June on 15.07.
    # and September on 15.10. (June paid): unit 2 June Ist 200,00 of 400,00, September Ist 200,00 of 400,00; no row without a
    # period; both levies are open with Bernd's part, 200,00 each.
    payments = [late(CARLA, '200.00', date(2026, 7, 15)), late(CARLA, '200.00', date(2026, 10, 15))]
    account = account_of(U2, payments, [levy('400.00', 6), levy('400.00', 9)], soll=two_levies())
    assert rows(account) == [(2026, 6, '400.00', '200.00', '200.00'), (2026, 9, '400.00', '200.00', '200.00')]


def test_the_walk_takes_the_payments_by_value_date_whatever_the_order_of_booking():
    # The payment of 15.10. is booked before the one of 15.07. By value date the one of 15.07. comes first and settles June,
    # the one of 15.10. then finds only September open: the same accounts as when booked in order. Taken by booking, the
    # payment of 15.10. would find June and September both open (several levies open, a position of its own) and the
    # payment of 15.07. would find June paid by nobody.
    october = late(BERND, '200.00', date(2026, 10, 15))
    july = late(BERND, '200.00', date(2026, 7, 15))
    account = account_of(U3, [october, july], [levy('200.00', 6), levy('200.00', 9)], soll=levy_rows(BERND, U3))
    assert rows(account) == settled_rows(None, '200.00') and overdue_levies(account) == []


def test_the_storno_of_the_first_late_payment_leaves_the_second_one_without_a_claim_to_settle():
    # Bernd's payments of 200,00 on 15.07. (June) and 15.10. (September) are both counted; then the one of 15.07. is reversed.
    # A reversed payment and its Storno count for nothing in the walk, so it is as if the payment of 15.07. never happened:
    # on 15.10. the levies of June and September are both due and both open, and 200,00 do not say which of the two they pay
    # (the owner's open question). The payment of 15.10. is therefore a position of its own again and both levies are open
    # with 200,00: June, which the reversal opened again, and September, which lost its payment with it.
    soll = levy_rows(BERND, U3)
    first = late(BERND, '200.00', date(2026, 7, 15))
    second = late(BERND, '200.00', date(2026, 10, 15))
    storno = late(BERND, '200.00', date(2026, 7, 15), out=True, reverses=first.payment_id)
    account = account_of(U3, [first, second, storno], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == [(None, None, '0.00', '200.00', '-200.00'), (2026, 6, '200.00', '0.00', '200.00'),
                             (2026, 9, '200.00', '0.00', '200.00')]
    assert overdue_levies(account) == [(2026, 6), (2026, 9)]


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


def test_a_replacement_dated_after_the_second_payment_finds_both_levies_open_and_stays_a_position_of_its_own():
    # The payment of 15.07. is reversed and replaced on 20.10. By value date the walk takes 15.10. first: June and September
    # are both open, a position of its own (nothing says which one 200,00 pay); on 20.10. both are still open (a position of
    # its own settles nothing), so the replacement is one too. Both levies stay open with 200,00 and two credits of 200,00
    # lie beside them: the owner's open question (A: the oldest first would settle June and September).
    soll = levy_rows(BERND, U3)
    first = late(BERND, '200.00', date(2026, 7, 15))
    second = late(BERND, '200.00', date(2026, 10, 15))
    storno = late(BERND, '200.00', date(2026, 7, 15), out=True, reverses=first.payment_id)
    again = late(BERND, '200.00', date(2026, 10, 20))
    account = account_of(U3, [first, second, storno, again], [levy('200.00', 6), levy('200.00', 9)], soll=soll)
    assert rows(account) == [(None, None, '0.00', '400.00', '-400.00'), (2026, 6, '200.00', '0.00', '200.00'),
                             (2026, 9, '200.00', '0.00', '200.00')]


def test_two_levies_due_in_the_same_month_are_one_claim_whose_older_part_is_paid_first():
    # Levies of 200,00 due 01.06. and 20.06.2026 (Bernd, unit 3) are claims of the same month: the account keys by month and
    # matches the oldest due first. On 25.07. both are due and unpaid: one claim (June) is open, 200,00 under June pay the
    # levy of 01.06.; on 15.08. 200,00 of the claim are open and the second 200,00 under June pay the levy of 20.06.
    soll = [OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 1), Decimal('200.00')),
            OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 20), Decimal('200.00'))]
    claims = [levy('200.00', 6, 1), levy('200.00', 6, 20)]
    first = late(BERND, '200.00', date(2026, 7, 25))
    one = account_of(U3, [first], claims, soll=soll)
    assert [(i.item.due_date, str(i.item.ist), str(i.item.open_amount)) for i in one.items] == [
        (date(2026, 6, 1), '200.00', '0.00'), (date(2026, 6, 20), '0.00', '200.00')]
    both = account_of(U3, [first, late(BERND, '200.00', date(2026, 8, 15))], claims, soll=soll)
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
    # 400,00 dated 01.06.2026 with the period July (no levy due in July): the levy due that very day is already open, 200,00 /
    # 200,00, under June: unit 3 June Soll 200,00, Ist 200,00. Dated 31.05. the levy is not due yet, the 400,00 go by MEA
    # 266,67 / 133,33 and stay credits under their own period July: June is open with 200,00, July holds -133,33 on unit 3.
    on_the_day = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 6, 1), year=2026, month=7)
    day_before = pay(BERND, 'SONDERZAHLUNG', '400.00', date(2026, 5, 31), year=2026, month=7)
    assert rows(account_of(U3, [on_the_day], [levy('200.00')])) == [(2026, 6, '200.00', '200.00', '0.00')]
    assert rows(account_of(U3, [day_before], [levy('200.00')])) == [
        (2026, 6, '200.00', '0.00', '200.00'), (2026, 7, '0.00', '133.33', '-133.33')]


def test_an_open_amount_that_comes_only_from_a_refund_names_no_claim():
    # Bernd's levy of 01.06. on unit 3 (200,00) is settled by his 200,00 of 15.07. (claim June). His refund of 90,00 on 20.07.
    # finds nothing open and goes by MEA 400 : 200: -60,00 / -30,00, a credit position of its own. On 25.07. his open levy is
    # 200,00 - (200,00 - 30,00) = 30,00 for the units' pool, but no claim is open on unit 3 (June is paid): his 100,00 go to
    # unit 3 (the only unit with an open levy) and name no claim, they stay a position of its own.
    soll = levy_rows(BERND, U3, months=(6,))
    paid = late(BERND, '200.00', date(2026, 7, 15))
    refund = late(BERND, '90.00', date(2026, 7, 20), out=True)
    again = late(BERND, '100.00', date(2026, 7, 25))
    credits = credits_of([paid, refund, again], soll=soll)
    assert claims_of(credits, paid) == [(2026, 6)] and shares(credits, refund) == {U2: '-60.00', U3: '-30.00'}
    assert shares(credits, again) == {U3: '100.00'} and claims_of(credits, again) == [None]


def test_a_payment_that_covers_two_open_levies_in_full_stays_a_position_of_its_own_until_the_owner_decides():
    # The owner's question in its sharpest form: levies of 200,00 due 01.03. and 01.06. (Bernd, unit 3) are both open and
    # 400,00 on 15.07. cover both in full. No rule of the issue or of the owner decision says that this settles them, so
    # nothing is guessed: a credit of 400,00 of its own beside both open levies (option A would settle both, B leaves it).
    soll = [OwnSoll(BERND, U3, KIND_LEVY, 2026, 3, date(2026, 3, 1), Decimal('200.00')),
            OwnSoll(BERND, U3, KIND_LEVY, 2026, 6, date(2026, 6, 1), Decimal('200.00'))]
    account = account_of(U3, [late(BERND, '400.00', date(2026, 7, 15))], [levy('200.00', 3), levy('200.00', 6)], soll=soll)
    assert rows(account) == [(None, None, '0.00', '400.00', '-400.00'), (2026, 3, '200.00', '0.00', '200.00'),
                             (2026, 6, '200.00', '0.00', '200.00')]


# ---------------------------------------------------------------------------------------------------------------------
# Random sequences: the walk and the account never disagree about which claim a credit settles.
# ---------------------------------------------------------------------------------------------------------------------
def random_world(rng):
    """Unit 2 of Bernd and Carla; unit 3 of Bernd, of Carla or of both; one to three levies per unit (two may fall in the same
    month), each owed by every owner of the unit with an amount of his own; a Hausgeld Soll of 20,00 per owner and month."""
    owners_of = {U2: [BERND, CARLA], U3: rng.choice([[BERND], [CARLA], [BERND, CARLA]])}
    held = [OwnerPeriodInput(unit, owner, START, None, Decimal(100 // len(owners))) for unit, owners in owners_of.items()
            for owner in owners]
    soll, claims = [], {unit: [] for unit in owners_of}
    for unit, owners in owners_of.items():
        for _ in range(rng.randint(1, 3)):
            due = date(2026, rng.randint(1, 12), rng.randint(1, 28))
            amounts = {owner: (Decimal(rng.randint(5_000, 40_000)) / 100).quantize(Decimal('0.01')) for owner in owners}
            soll += [OwnSoll(owner, unit, KIND_LEVY, 2026, due.month, due, amount) for owner, amount in amounts.items()]
            claims[unit].append(ExpectedCharge(2026, due.month, 'SONDERZAHLUNG', sum(amounts.values()), due_date=due))
        for month in range(1, 13):
            due = date(2026, month, 2)
            soll += [OwnSoll(owner, unit, KIND_HAUSGELD, 2026, month, due, Decimal('20.00')) for owner in owners]
            claims[unit].append(ExpectedCharge(2026, month, 'HAUSGELD_VORSCHUSS', Decimal('20.00') * len(owners), due_date=due))
    return held, soll, claims, owners_of


def random_payments(rng, soll, owners_of):
    """Two to nine owner payments, most of them a Sonderzahlung, most of them without a period and without a unit; a fifth of
    them reversed by a Storno. The amount is often what a payer owes of a levy, so that equal and covering amounts occur."""
    payments = []
    for _ in range(rng.randint(2, 9)):
        payer = rng.choice([BERND, CARLA])
        own_levies = [row.amount for row in soll if row.owner_id == payer and row.kind == KIND_LEVY]
        amount = rng.choice(own_levies + [sum(rng.sample(own_levies, k=min(2, len(own_levies))), Decimal('0.00'))]) \
            if own_levies and rng.random() < .5 else (Decimal(rng.randint(1, 80_000)) / 100).quantize(Decimal('0.01'))
        kind = rng.choice(['SONDERZAHLUNG'] * 3 + ['HAUSGELD_VORSCHUSS'])
        day = date(2026, rng.randint(1, 12), rng.randint(1, 28))
        year, month = (2026, rng.randint(1, 12)) if rng.random() < .25 else (None, None)
        unit = rng.choice([u for u, owners in owners_of.items() if payer in owners]) if rng.random() < .1 else None
        out = rng.random() < .1
        payment = pay(payer, kind, str(amount), day, year=year, month=month, unit=unit, out=out)
        payments.append(payment)
        if rng.random() < .2:
            payments.append(pay(payer, kind, str(amount), day, year=year, month=month, unit=unit, out=not out,
                                reverses=payment.payment_id))
    return payments


def test_the_walk_and_the_account_agree_on_the_claim_of_every_credit_over_random_sequences():
    rng = random.Random(20261208)
    marked_credits = 0
    for _ in range(300):
        held, soll, claims, owners_of = random_world(rng)
        payments = random_payments(rng, soll, owners_of)
        credits = credit_to_units(payments, soll, held, MEA)
        reversed_ids = {p.reverses_id for p in payments if p.reverses_id is not None}
        counted = [p for p in payments if p.reverses_id is None and p.payment_id not in reversed_ids]
        walk = sorted(counted, key=lambda p: (p.value_date, p.booked_at, p.payment_id))

        # Every payment is credited to the cent, a Storno is its original negated unit for unit, and the order in which the
        # payments are handed over changes nothing.
        for p in payments:
            assert sum((c.amount for c in credits[p.payment_id]), Decimal('0.00')) == p.signed_amount
            if p.reverses_id is not None:
                assert credits[p.payment_id] == tuple(
                    UnitCredit(c.unit_id, -c.amount, c.levy_claim) for c in credits[p.reverses_id])
        shuffled = payments[:]
        rng.shuffle(shuffled)
        assert credit_to_units(shuffled, soll, held, MEA) == credits

        def due_of(payer, unit, claim, day):
            return sum((row.amount for row in soll if (row.owner_id, row.unit_id, row.kind) == (payer, unit, KIND_LEVY)
                        and (row.due_date.year, row.due_date.month) == claim and row.due_date <= day), Decimal('0.00'))

        def paid_of(payer, unit, claim, before):
            return sum((c.amount for q in before if q.payer == payer and q.payment_type == 'SONDERZAHLUNG'
                        for c in credits[q.payment_id]
                        if c.unit_id == unit and (c.levy_claim or (q.period_year, q.period_month)) == claim), Decimal('0.00'))

        # A claim is named only while it was the one levy claim its payer had open on that unit.
        for index, p in enumerate(walk):
            for c in credits[p.payment_id]:
                if c.levy_claim is None:
                    continue
                marked_credits += 1
                open_claims = {(row.due_date.year, row.due_date.month) for row in soll
                               if (row.owner_id, row.unit_id, row.kind) == (p.payer, c.unit_id, KIND_LEVY) and row.due_date <= p.value_date
                               and due_of(p.payer, c.unit_id, (row.due_date.year, row.due_date.month), p.value_date)
                               > paid_of(p.payer, c.unit_id, (row.due_date.year, row.due_date.month), walk[:index])}
                assert open_claims == {c.levy_claim}

        for unit in owners_of:
            credited = [(p, c) for p in counted for c in credits[p.payment_id] if c.unit_id == unit]
            account = unit_account(claims[unit], credit_inputs(unit, payments, credits),
                                   [h for h in held if h.unit_id == unit], as_of=date(2026, 12, 31), period=YEAR)
            # The positions add up to the claims less the payments credited to the unit.
            assert account.soll_total == sum((charge.amount for charge in claims[unit]), Decimal('0.00'))
            assert account.ist_total == sum((c.amount for _, c in credited), Decimal('0.00'))
            assert account.balance == account.soll_total - account.ist_total
            assert sum((entry.item.open_amount for entry in account.items), Decimal('0.00')) == account.balance
            # Each credit sits under exactly the key it names: its claim, else its own period; none under a claim it did not
            # name, so no claim shows open what a credit weighed by it paid, and none of them lies in a position of its own.
            expected, shown = {}, {}
            for p, c in credited:
                key = (*(c.levy_claim or (p.period_year, p.period_month)), p.payment_type)
                expected[key] = expected.get(key, Decimal('0.00')) + c.amount
            for entry in account.items:
                key = (entry.item.period_year, entry.item.period_month, entry.item.payment_type)
                shown[key] = shown.get(key, Decimal('0.00')) + entry.item.ist
            assert {k: v for k, v in shown.items() if v} == {k: v for k, v in expected.items() if v}
    assert marked_credits > 150  # the sequences do reach the rule under test
