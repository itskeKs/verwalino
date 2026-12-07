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
    KIND_HAUSGELD, KIND_LEVY, OwnerPayment, OwnSoll, UnitCredit, UnitCreditError, credit_to_units,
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
