"""A Storno booked after a statement was finalized takes back what that statement credited (#916, engine m4.18.0).

A Storno copies the value date of the payment it reverses, so a payment credited by a finalized year and reversed in a
later year used to reduce no Jahresabrechnung: the pair counted zero in both years while the owner kept the credit. Owner
decision on #916, option (A): the Storno counts as a negative payment in the statement year of its booking date (the
Europe/Berlin day of `booked_at`) when its original was credited by a finalized statement, that is, held at the
finalization and reversed after it. Every expected figure is worked out by hand from the bank statement (what was
received and returned) and from the rule of the finalized year, never from the code. "Y" is the statement of 2025,
finalized on 01.02.2026 by an engine that counts by value date; "P" is a statement of a later year.
"""
from __future__ import annotations

import asyncio
import json
import random
import uuid
from types import SimpleNamespace
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from zoneinfo import ZoneInfo

from app.engine.payment_takeback import (
    CreditingStatement, PreviousYearNotReproduced, carried_ids, carried_payments, statement_credit, takebacks,
)
from tests.test_weg_former_owner_reserve_share import COVER_REASON, FORMER_OWNER_REASON, SELLER, _ledger_of
from tests.test_weg_payment_transition import AFTER, BEFORE, BETWEEN, FINALIZED, OWNER, _frozen, _row, _service, _storno

HV, RN, LEVY = 'HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL', 'SONDERZAHLUNG'
YEAR_2024 = (date(2024, 1, 1), date(2024, 12, 31))
YEAR_2025 = (date(2025, 1, 1), date(2025, 12, 31))
YEAR_2026 = (date(2026, 1, 1), date(2026, 12, 31))
YEAR_2027 = (date(2027, 1, 1), date(2027, 12, 31))
YEAR_2028 = (date(2028, 1, 1), date(2028, 12, 31))
# The Storno of the user check, booked on 10.02.2026 (10:00 in Berlin, 09:00 UTC).
FEBRUARY = datetime(2026, 2, 10, 9, 0, tzinfo=timezone.utc)
# The same story one year earlier: 2024 finalized on 01.02.2025, its payments booked on 10.01.2025, a Storno on 10.02.2025.
FIN_2024 = datetime(2025, 2, 1, 10, 0, tzinfo=timezone.utc)
BOOKED_2024 = datetime(2025, 1, 10, 9, 0, tzinfo=timezone.utc)
FEBRUARY_2025 = datetime(2025, 2, 10, 9, 0, tzinfo=timezone.utc)
# The correction of 2025, finalized on 20.02.2026, after the Storno of 10.02.2026 and the statement finalized on 01.02.2026.
CORRECTION = datetime(2026, 2, 20, 10, 0, tzinfo=timezone.utc)
D = Decimal


def _y(paid=None, *, soll='7200.00', levy=None, in_full=False, finalized=FINALIZED, period=YEAR_2025,
       takeback_paid='0.00', takeback_levy='0.00', earlier=()):
    return CreditingStatement(*period, finalized, None if soll is None else D(soll), in_full,
                              None if paid is None else D(paid), None if levy is None else D(levy),
                              D(takeback_paid), D(takeback_levy), tuple(earlier))


def _hausgeld_2025():
    """Twelve payments of 600,00 for 2025, each received on the 5th and booked before the finalization (7.200,00)."""
    return [_row(HV, '600.00', f'2025-{month:02d}-05', (2025, month)) for month in range(1, 13)]


def _hausgeld_2024():
    """Twelve payments of 600,00 for 2024, booked before the finalization of 2024 (7.200,00)."""
    return [_row(HV, '600.00', f'2024-{month:02d}-05', (2024, month), booked_at=BOOKED_2024) for month in range(1, 13)]


def _paid(items):
    return sum((item.paid for item in items), D('0.00'))


# ---------------------------------------------------------------------------------------------------------------
# The user check of #916
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.no_db
def test_a_storno_booked_in_the_next_year_takes_back_the_credit_of_the_december_payment():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    # 2025 credited 12 x 600,00 = 7.200,00. Both years must show what the bank shows: 8.400,00 received (twelve payments
    # of 2025 and the payments of January and February 2026) and 600,00 returned, so 7.800,00.
    items = takebacks(rows + [storno], *YEAR_2026, [_y('7200.00')])
    assert [(item.payment_id, item.storno_id, item.paid, item.levy) for item in items] == [
        (rows[11].id, storno.id, D('-600.00'), D('0.00'))]
    assert (items[0].value_date, items[0].reversed_on) == (date(2025, 12, 5), date(2026, 2, 10))
    assert (items[0].credited_start, items[0].credited_end) == YEAR_2025
    january_and_february = D('1200.00')
    assert D('7200.00') + january_and_february + _paid(items) == D('7800.00')


@pytest.mark.no_db
@pytest.mark.parametrize('year', [YEAR_2026, YEAR_2027, YEAR_2028])
def test_a_storno_is_taken_back_exactly_once_in_the_statement_of_its_booking_year(year):
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=datetime(2027, 2, 10, 9, 0, tzinfo=timezone.utc))
    items = takebacks(rows + [storno], *year, [_y('7200.00')])
    assert _paid(items) == (D('-600.00') if year == YEAR_2027 else D('0.00'))


@pytest.mark.no_db
@pytest.mark.parametrize('booked_utc,year', [
    # 23:59 in Berlin on 31.12.2026 (UTC+1) is still 2026, midnight in Berlin is 2027, whatever the UTC date says.
    (datetime(2026, 12, 31, 22, 59, tzinfo=timezone.utc), YEAR_2026),
    (datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc), YEAR_2027),
    (datetime(2027, 1, 1, 22, 59, tzinfo=timezone.utc), YEAR_2027),
])
def test_the_booking_day_is_the_berlin_calendar_day(booked_utc, year):
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=booked_utc)
    other = YEAR_2027 if year == YEAR_2026 else YEAR_2026
    assert _paid(takebacks(rows + [storno], *year, [_y('7200.00')])) == D('-600.00')
    assert takebacks(rows + [storno], *other, [_y('7200.00')]) == []
    # The statement of the year that follows takes nothing more.
    assert takebacks(rows + [storno], *YEAR_2028, [_y('7200.00')]) == []


# ---------------------------------------------------------------------------------------------------------------
# Only a credit of a finalized statement is taken back
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.no_db
def test_a_payment_reversed_before_the_finalization_was_never_credited_and_nets_to_zero():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=BETWEEN)  # 20.01.2026, before the finalization on 01.02.2026
    # Y credited the eleven payments it saw: 11 x 600,00 = 6.600,00.
    assert takebacks(rows + [storno], *YEAR_2026, [_y('6600.00')]) == []


@pytest.mark.no_db
def test_a_payment_booked_after_the_finalization_was_never_credited_and_nets_to_zero():
    rows = _hausgeld_2025()
    late = _row(HV, '600.00', '2025-12-05', (2025, 12), booked_at=AFTER)  # booked 01.03.2026, Y never saw it
    storno = _storno(late, booked_at=datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc))
    # Y credited the twelve payments it saw: 7.200,00. The late booking is no credit of Y (#1002), so nothing comes back.
    assert takebacks(rows + [late, storno], *YEAR_2026, [_y('7200.00')]) == []


@pytest.mark.no_db
def test_a_pair_inside_the_open_year_nets_to_zero():
    rows = _hausgeld_2025()
    january = _row(HV, '600.00', '2026-01-05', (2026, 1), booked_at=AFTER)
    storno = _storno(january, booked_at=datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc))
    assert takebacks(rows + [january, storno], *YEAR_2026, [_y('7200.00')]) == []


@pytest.mark.no_db
def test_a_payment_of_no_finalized_year_is_taken_back_by_nobody():
    january = _row(HV, '600.00', '2026-01-05', (2026, 1))
    storno = _storno(january, booked_at=datetime(2027, 2, 10, 9, 0, tzinfo=timezone.utc))
    assert takebacks([january, storno], *YEAR_2027, [_y('7200.00')]) == []


@pytest.mark.no_db
def test_a_statement_that_does_not_end_before_the_period_takes_nothing():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    assert takebacks(rows + [storno], *YEAR_2025, [_y('7200.00')]) == []


@pytest.mark.no_db
def test_the_payment_of_an_earlier_finalized_year_names_the_year_that_credited_it():
    old = _row(HV, '300.00', '2024-11-05', (2024, 11))
    storno = _storno(old, booked_at=FEBRUARY)
    y2024 = CreditingStatement(date(2024, 1, 1), date(2024, 12, 31), datetime(2025, 2, 1, tzinfo=timezone.utc), D('3600.00'),
                               False, D('300.00'))
    # The old payment was booked 10.01.2026, after 2024 was finalized (01.02.2025): 2024 never saw it, so nothing is taken back.
    assert takebacks([old, storno], *YEAR_2026, [y2024, _y('0.00')]) == []
    old.booked_at = datetime(2025, 1, 10, tzinfo=timezone.utc)
    items = takebacks([old, storno], *YEAR_2026, [y2024, _y('0.00')])
    assert [(item.paid, item.credited_start, item.credited_end) for item in items] == [(D('-300.00'), date(2024, 1, 1), date(2024, 12, 31))]


# ---------------------------------------------------------------------------------------------------------------
# Sign, types and the reserve cover
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.no_db
def test_a_refund_that_is_reversed_afterwards_gives_its_credit_back():
    rows = _hausgeld_2025()
    refund = _row(HV, '100.00', '2025-12-20', (2025, 12), direction='OUT')
    storno = _storno(refund, booked_at=FEBRUARY)
    # 2025 credited 7.200,00 less the refund of 100,00 = 7.100,00; the refund never happened, so 100,00 returns.
    assert _paid(takebacks(rows + [refund, storno], *YEAR_2026, [_y('7100.00')])) == D('100.00')


@pytest.mark.no_db
def test_a_levy_payment_reversed_afterwards_is_taken_back_from_the_levy_not_from_the_hausgeld():
    levy = _row(LEVY, '800.00', '2025-03-15', (2025, 3))
    storno = _storno(levy, booked_at=FEBRUARY)
    items = takebacks([levy, storno], *YEAR_2026, [_y('0.00', soll='0.00', levy='800.00')])
    assert [(item.payment_type, item.paid, item.levy) for item in items] == [(LEVY, D('0.00'), D('-800.00'))]


# (payments of 2025 as (type, amount), index of the payment reversed afterwards, Y's Soll, what Y credited, what the Storno
# takes back), by hand from `paid = H + min(max(R, 0), max(Soll - H, 0))`.
COVER = {
    # Soll 12.000,00: Hausgeld 11.000,00 leaves 1.000,00 unpaid and the share of 1.000,00 covers it: Y credited 12.000,00.
    # Without the share Y would have credited 11.000,00.
    'the-share-covered-the-unpaid-soll': ([(HV, '11000.00'), (RN, '1000.00')], 1, '12000.00', '12000.00', '-1000.00'),
    # Hausgeld 12.000,00 paid the Soll: the share was credited nothing and stays in the reserve, so nothing is taken back.
    'the-share-above-the-soll-was-credited-nothing': ([(HV, '12000.00'), (RN, '1000.00')], 1, '12000.00', '12000.00', '0.00'),
    # Hausgeld 11.500,00 leaves 500,00 unpaid: of the share of 1.000,00 Y credited 500,00 and takes back exactly that.
    'the-share-covered-part-of-the-unpaid-soll': ([(HV, '11500.00'), (RN, '1000.00')], 1, '12000.00', '12000.00', '-500.00'),
    # The Hausgeld payment of 600,00 is reversed instead: Hausgeld 11.400,00 leaves 600,00 unpaid, which the share of
    # 1.000,00 now covers, so Y would have credited 11.400,00 + 600,00 = 12.000,00 and its credit does not change.
    'a-hausgeld-reversal-is-covered-by-the-share': ([(HV, '11400.00'), (HV, '600.00'), (RN, '1000.00')], 1, '12000.00', '12000.00', '0.00'),
    # Without a Soll no reserve share was credited (an absent Soll never credits reserve): Hausgeld 1.000,00 only.
    'no-soll-no-credit': ([(HV, '1000.00'), (RN, '500.00')], 1, None, '1000.00', '0.00'),
}


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(COVER))
def test_the_cover_of_a_reserve_share_is_undone_as_it_was_applied(case):
    payments, reversed_index, soll, credited, taken = COVER[case]
    rows = [_row(payment_type, amount, f'2025-{month:02d}-05', (2025, month))
            for month, (payment_type, amount) in enumerate(payments, 1)]
    storno = _storno(rows[reversed_index], booked_at=FEBRUARY)
    assert statement_credit(rows, _y(None, soll=soll))[0] == D(credited)
    assert _paid(takebacks(rows + [storno], *YEAR_2026, [_y(credited, soll=soll)])) == D(taken)


@pytest.mark.no_db
def test_two_shares_reversed_in_two_years_are_taken_back_each_in_its_own_statement_and_add_up_to_the_credit_taken_back():
    rows = [_row(HV, '11000.00', '2025-01-05', (2025, 1)), _row(RN, '600.00', '2025-03-05', (2025, 3)),
            _row(RN, '400.00', '2025-04-05', (2025, 4))]
    first = _storno(rows[1], booked_at=FEBRUARY)
    second = _storno(rows[2], booked_at=datetime(2027, 2, 10, 9, 0, tzinfo=timezone.utc))
    y = _y('12000.00', soll='12000.00')
    # Y credited 11.000,00 + 1.000,00 of the shares. Without the first share: 11.000,00 + 400,00 = 11.400,00 (-600,00 in
    # 2026); without both: 11.000,00 (-400,00 in 2027); the two years take back the 1.000,00 that Y credited of them.
    assert _paid(takebacks(rows + [first, second], *YEAR_2026, [y])) == D('-600.00')
    assert _paid(takebacks(rows + [first, second], *YEAR_2027, [y])) == D('-400.00')
    assert _paid(takebacks(rows + [first, second], *YEAR_2028, [y])) == D('0.00')


@pytest.mark.no_db
def test_a_reserve_share_credited_in_full_to_an_owner_without_a_unit_is_taken_back_in_full():
    share = _row(RN, '1000.00', '2025-06-10', (2025, 6))
    storno = _storno(share, booked_at=FEBRUARY)
    assert _paid(takebacks([share, storno], *YEAR_2026, [_y('1000.00', soll='0.00', in_full=True)])) == D('-1000.00')
    # The same share capped by a Soll of 0,00 (an owner who never owned a unit) was credited nothing.
    assert _paid(takebacks([share, storno], *YEAR_2026, [_y('0.00', soll='0.00')])) == D('0.00')


# ---------------------------------------------------------------------------------------------------------------
# Nothing is guessed
# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.no_db
@pytest.mark.parametrize('paid,levy,field', [('7000.00', None, 'paid_advances'), ('7200.00', '100.00', 'levy_paid')])
def test_a_finalized_year_that_its_payments_do_not_reproduce_refuses_instead_of_guessing(paid, levy, field):
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    with pytest.raises(PreviousYearNotReproduced) as refused:
        takebacks(rows + [storno], *YEAR_2026, [_y(paid, levy=levy)])
    assert refused.value.field == field


@pytest.mark.no_db
def test_a_finalized_year_is_not_read_when_no_storno_of_the_period_concerns_it():
    rows = _hausgeld_2025()
    assert takebacks(rows, *YEAR_2026, [_y('1.00')]) == []


# ---------------------------------------------------------------------------------------------------------------
# Consecutive years: a statement that took a credit back is reproduced when the next year takes its own credit back
# ---------------------------------------------------------------------------------------------------------------
def _three_years(years):
    """The payments of 2024 and 2025 and a Storno of the December payment of each: booked 10.02.2025 and 10.02.2026."""
    p24, p25 = years
    return p24 + p25, _storno(p24[-1], booked_at=FEBRUARY_2025), _storno(p25[-1], booked_at=FEBRUARY)


@pytest.mark.no_db
def test_a_statement_that_took_a_credit_back_does_not_make_the_next_years_take_back_refuse():
    p24, p25 = _hausgeld_2024(), _hausgeld_2025()
    rows, first, second = _three_years((p24, p25))
    rows = rows + [first, second]
    # 2024 credited 12 x 600,00 = 7.200,00. 2025 received 12 x 600,00, took the 600,00 of December 2024 back (the Storno of
    # 10.02.2025) and froze 7.200,00 - 600,00 = 6.600,00. The Storno of the December 2025 payment of 10.02.2026 is for 2026.
    y2024 = _y('7200.00', period=YEAR_2024, finalized=FIN_2024)
    y2025 = _y('6600.00', takeback_paid='-600.00')
    in_2025 = takebacks(rows, *YEAR_2025, [y2024])
    in_2026 = takebacks(rows, *YEAR_2026, [y2024, y2025])
    assert [(t.storno_id, t.payment_id, t.paid) for t in in_2025] == [(first.id, p24[-1].id, D('-600.00'))]
    assert [(t.storno_id, t.payment_id, t.paid, t.credited_start) for t in in_2026] == [
        (second.id, p25[-1].id, D('-600.00'), date(2025, 1, 1))]
    # Each Storno is taken back once over three years, and the credits are what the bank kept: 15.600,00 received (two
    # years of 7.200,00 and 1.200,00 in 2026), 1.200,00 returned, so 14.400,00 = 7.200,00 + 6.600,00 + (1.200,00 - 600,00).
    assert takebacks(rows, *YEAR_2027, [y2024, y2025]) == []
    assert D('7200.00') + (D('7200.00') + _paid(in_2025)) + (D('1200.00') + _paid(in_2026)) == D('14400.00')


@pytest.mark.no_db
def test_a_frozen_figure_that_the_own_take_backs_do_not_explain_still_refuses():
    p24, p25 = _hausgeld_2024(), _hausgeld_2025()
    rows, first, second = _three_years((p24, p25))
    y2024 = _y('7200.00', period=YEAR_2024, finalized=FIN_2024)
    with pytest.raises(PreviousYearNotReproduced) as refused:
        takebacks(rows + [first, second], *YEAR_2026, [y2024, _y('6600.00')])  # 6.600,00 without a take-back that explains it
    assert (refused.value.field, refused.value.credit.period_start) == ('paid_advances', date(2025, 1, 1))
    with pytest.raises(PreviousYearNotReproduced):
        takebacks(rows + [first, second], *YEAR_2026, [y2024, _y('6600.00', takeback_paid='-500.00')])


@pytest.mark.no_db
def test_a_levy_payment_credit_taken_back_by_a_statement_does_not_make_the_next_years_levy_take_back_refuse():
    l24 = _row(LEVY, '800.00', '2024-03-15', (2024, 3), booked_at=BOOKED_2024)
    l25 = _row(LEVY, '500.00', '2025-04-15', (2025, 4))
    first, second = _storno(l24, booked_at=FEBRUARY_2025), _storno(l25, booked_at=FEBRUARY)
    rows = [l24, l25, first, second]
    # 2024 credited 800,00 of levy payments. 2025 received 500,00, took the 800,00 back and froze 500,00 - 800,00 = -300,00.
    y2024 = _y('0.00', soll='0.00', levy='800.00', period=YEAR_2024, finalized=FIN_2024)
    y2025 = _y('0.00', soll='0.00', levy='-300.00', takeback_levy='-800.00')
    assert [(t.levy, t.paid) for t in takebacks(rows, *YEAR_2025, [y2024])] == [(D('-800.00'), D('0.00'))]
    in_2026 = takebacks(rows, *YEAR_2026, [y2024, y2025])
    assert [(t.storno_id, t.levy, t.paid, t.payment_type) for t in in_2026] == [(second.id, D('-500.00'), D('0.00'), LEVY)]
    # The bank kept nothing of either levy payment, they were both returned.
    # 2026 receives 1.000,00 of levy payments: 800,00 + (-300,00) + (1.000,00 - 500,00) = 1.000,00, what the bank kept.
    assert D('800.00') + D('-300.00') + (D('1000.00') + sum((t.levy for t in in_2026), D('0.00'))) == D('1000.00')


@pytest.mark.no_db
def test_a_reserve_share_credit_taken_back_by_a_statement_does_not_make_the_next_years_take_back_refuse():
    def year(number, booked):
        return [_row(HV, '11000.00', f'{number}-03-05', (number, 3), booked_at=booked),
                _row(RN, '1000.00', f'{number}-07-05', (number, 7), booked_at=booked)]
    p24, p25 = year(2024, BOOKED_2024), year(2025, BEFORE)
    first, second = _storno(p24[1], booked_at=FEBRUARY_2025), _storno(p25[1], booked_at=FEBRUARY)
    rows = p24 + p25 + [first, second]
    # Soll 12.000,00: Hausgeld 11.000,00 leaves 1.000,00 unpaid and the share of 1.000,00 covers it, so a year credits
    # 12.000,00. 2025 took the 1.000,00 of the share of 2024 back: it froze 12.000,00 - 1.000,00 = 11.000,00.
    y2024 = _y('12000.00', soll='12000.00', period=YEAR_2024, finalized=FIN_2024)
    y2025 = _y('11000.00', soll='12000.00', takeback_paid='-1000.00')
    assert _paid(takebacks(rows, *YEAR_2025, [y2024])) == D('-1000.00')
    in_2026 = takebacks(rows, *YEAR_2026, [y2024, y2025])
    assert [(t.storno_id, t.payment_id, t.paid) for t in in_2026] == [(second.id, p25[1].id, D('-1000.00'))]
    # The bank kept 11.000,00 of Hausgeld in each year and no share: 12.000,00 + 11.000,00 + (R - 1.000,00) with R = 12.000,00.
    assert D('12000.00') + D('11000.00') + (D('12000.00') + _paid(in_2026)) == D('11000.00') + D('11000.00') + D('12000.00')


@pytest.mark.no_db
def test_the_statement_of_the_year_of_the_storno_with_no_payment_of_its_own_credits_the_negative_total():
    p24, p25 = _hausgeld_2024(), _hausgeld_2025()
    rows, first, second = _three_years((p24, p25))
    y2024 = _y('7200.00', period=YEAR_2024, finalized=FIN_2024)
    y2025 = _y('6600.00', takeback_paid='-600.00')
    # 2026 receives nothing: its total is -600,00, a negative paid Hausgeld, not 0,00.
    assert asyncio.run(_service(rows + [first, second]).derive_hausgeld_total_for_period(
        OWNER, *YEAR_2026, plan_soll=D('7200.00'), takebacks=takebacks(rows + [first, second], *YEAR_2026, [y2024, y2025]))) == D('-600.00')


# ---------------------------------------------------------------------------------------------------------------
# A correction of the crediting year: the Storno still counts on its booking day, not in the corrected year
# ---------------------------------------------------------------------------------------------------------------
def _credited(rows, *, period=YEAR_2025, finalizations=(), plan_soll='12000.00', reserve_in_full=False, previous=None):
    """What the statement of the period credits (paid Hausgeld) when the finalizations of its period are `finalizations`."""
    return asyncio.run(_service(rows).derive_hausgeld_total_for_period(
        OWNER, *period, plan_soll=None if plan_soll is None else D(plan_soll), reserve_in_full=reserve_in_full,
        previous=previous, finalizations=finalizations))


@pytest.mark.no_db
def test_the_correction_of_the_crediting_year_still_credits_what_the_finalized_statement_credited_and_the_years_add_up_to_the_bank():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    everything = rows + [storno]
    # 2025 was finalized on 01.02.2026 with 7.200,00; the December payment is returned on 10.02.2026; 2026 (receiving
    # 1.200,00) takes 600,00 back; then 2025 is corrected. The bank kept 7.200,00 + 1.200,00 - 600,00 = 7.800,00.
    took_back = _paid(takebacks(everything, *YEAR_2026, [_y('7200.00')]))
    assert took_back == D('-600.00')
    corrected = _credited(everything, plan_soll='7200.00', finalizations=(FINALIZED,))
    assert corrected == D('7200.00')
    assert corrected + D('1200.00') + took_back == D('7800.00')
    # Before: the correction netted the pair (6.600,00) and 2026 still took 600,00 back: 7.200,00 for the 7.800,00 kept.
    assert _credited(everything, plan_soll='7200.00') + D('1200.00') + took_back == D('7200.00')


@pytest.mark.no_db
def test_a_correction_calculated_before_the_year_of_the_storno_credits_the_same_and_the_storno_is_taken_back_once():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    everything = rows + [storno]
    # 2025 (01.02.2026) is corrected and the correction finalized on 20.02.2026, after the Storno of 10.02.2026, before 2026
    # is calculated: the correction credits 7.200,00 as the statement it replaces did, 2026 reads the correction and takes
    # the 600,00 back from it once, because the first statement of the period held the payment: 7.200,00 + 600,00 = 7.800,00.
    assert _credited(everything, plan_soll='7200.00', finalizations=(FINALIZED,)) == D('7200.00')
    correction = _y('7200.00', finalized=CORRECTION, earlier=(FINALIZED,))
    in_2026 = takebacks(everything, *YEAR_2026, [correction])
    assert [(t.storno_id, t.paid, t.credited_end) for t in in_2026] == [(storno.id, D('-600.00'), date(2025, 12, 31))]
    assert D('7200.00') + D('1200.00') + _paid(in_2026) == D('7800.00')
    # A correction of an earlier engine netted the pair (6.600,00) and holds the payment no more: nothing to take back,
    # nothing refused, and the sum is the same, 6.600,00 + 1.200,00 = 7.800,00.
    netted = _y('6600.00', finalized=CORRECTION)
    assert takebacks(everything, *YEAR_2026, [netted]) == []


@pytest.mark.no_db
def test_a_pair_that_no_earlier_statement_of_the_period_held_nets_in_the_correction_as_before():
    rows = _hausgeld_2025()
    reversed_before = _storno(rows[11], booked_at=BETWEEN)  # booked 20.01.2026, before the finalization of 01.02.2026
    assert _credited(rows + [reversed_before], plan_soll='7200.00', finalizations=(FINALIZED,)) == D('6600.00')
    late = _row(HV, '600.00', '2025-12-05', (2025, 12), booked_at=AFTER)  # booked 01.03.2026: no statement saw it
    reversal = _storno(late, booked_at=datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc))
    assert _credited(_hausgeld_2025()[:11] + [late, reversal], plan_soll='7200.00', finalizations=(FINALIZED,)) == D('6600.00')
    # With no earlier statement (the first calculation of the year) the pair nets whatever its dates are.
    again = _hausgeld_2025()
    assert _credited(again + [_storno(again[11], booked_at=FEBRUARY)], plan_soll='7200.00') == D('6600.00')


@pytest.mark.no_db
def test_a_correction_of_a_correction_credits_a_payment_that_only_the_second_statement_held():
    rows = _hausgeld_2025()[:11]
    thirteenth = _row(HV, '600.00', '2025-12-05', (2025, 12), booked_at=datetime(2026, 2, 5, 9, 0, tzinfo=timezone.utc))
    storno = _storno(thirteenth, booked_at=datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc))
    everything = rows + [thirteenth, storno]
    # The first statement (01.02.2026) never saw the December payment (booked 05.02.2026), the correction (20.02.2026) held
    # it and credited 7.200,00; the Storno of 01.03.2026 is for the statement of 2026. The correction of the correction credits
    # 7.200,00 as well; with only the first statement it would net the pair.
    assert _credited(everything, plan_soll='7200.00', finalizations=(FINALIZED, CORRECTION)) == D('7200.00')
    assert _credited(everything, plan_soll='7200.00', finalizations=(FINALIZED,)) == D('6600.00')
    second = _y('7200.00', finalized=CORRECTION, earlier=(FINALIZED,))
    assert [(t.storno_id, t.paid) for t in takebacks(everything, *YEAR_2026, [second])] == [(storno.id, D('-600.00'))]


@pytest.mark.no_db
@pytest.mark.parametrize('payments,reversed_index,credited_with,credited_without', [
    # Soll 12.000,00: the share of 1.000,00 covered the unpaid 1.000,00 of the finalized year and stays credited by the correction.
    ([(HV, '11000.00'), (RN, '1000.00')], 1, '12000.00', '11000.00'),
    # The share above the Soll was credited nothing: carried, it still adds nothing, the cap holds (Hausgeld 12.000,00).
    ([(HV, '12000.00'), (RN, '1000.00')], 1, '12000.00', '12000.00'),
    # A Hausgeld payment of 600,00 reversed: Hausgeld 12.000,00 less 600,00 would leave 600,00 unpaid for the share, which
    # covers it, so both readings credit 12.000,00; carried, the payment counts and the share covers nothing.
    ([(HV, '11400.00'), (HV, '600.00'), (RN, '1000.00')], 1, '12000.00', '12000.00'),
])
def test_the_cover_of_a_reserve_share_is_applied_to_the_payments_the_correction_carries(payments, reversed_index, credited_with, credited_without):
    rows = [_row(payment_type, amount, f'2025-{month:02d}-05', (2025, month)) for month, (payment_type, amount) in enumerate(payments, 1)]
    storno = _storno(rows[reversed_index], booked_at=FEBRUARY)
    assert _credited(rows + [storno], finalizations=(FINALIZED,)) == D(credited_with)
    assert _credited(rows + [storno]) == D(credited_without)


@pytest.mark.no_db
def test_the_levy_payments_of_a_correction_carry_a_payment_reversed_after_the_finalization():
    levy = _row(LEVY, '800.00', '2025-03-15', (2025, 3))
    storno = _storno(levy, booked_at=FEBRUARY)
    service = _service([levy, storno])
    assert asyncio.run(service.derive_special_levy_total_for_period(OWNER, *YEAR_2025, finalizations=(FINALIZED,))) == D('800.00')
    assert asyncio.run(service.derive_special_levy_total_for_period(OWNER, *YEAR_2025)) == D('0.00')
    # The Storno of 10.02.2026 is for 2026, which takes the credit of 800,00 back: -800,00.
    assert _paid(takebacks([levy, storno], *YEAR_2026, [_y('0.00', soll='0.00', levy='800.00')])) == D('0.00')
    assert [t.levy for t in takebacks([levy, storno], *YEAR_2026, [_y('0.00', soll='0.00', levy='800.00')])] == [D('-800.00')]


@pytest.mark.no_db
def test_after_a_year_counted_by_the_assigned_month_the_transition_decides_and_nothing_is_carried():
    pair = _row(HV, '600.00', '2026-01-05', (2026, 1))
    # The Storno is booked in 2027, after the period that is corrected (finalized on 01.02.2026): only then is it carried.
    storno = _storno(pair, booked_at=datetime(2027, 3, 1, 9, 0, tzinfo=timezone.utc))
    previous = _frozen('0.00')
    assert _credited([pair, storno], period=YEAR_2026, finalizations=(FINALIZED,), previous=previous) == D('0.00')
    assert _credited([pair, storno], period=YEAR_2026, finalizations=(FINALIZED,)) == D('600.00')


@pytest.mark.no_db
def test_carrying_leaves_the_payment_rows_and_the_payments_nobody_held_as_they_are():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    everything = rows + [storno]
    assert carried_payments(everything, *YEAR_2025, ()) is everything
    # A statement finalized before the payments were booked held none of them.
    assert carried_payments(everything, *YEAR_2025, (datetime(2026, 1, 1, tzinfo=timezone.utc),)) is everything
    carried = carried_payments(everything, *YEAR_2025, (FINALIZED,))
    assert [p.id for p in carried] == [p.id for p in rows]  # the Storno is left out, the payment is kept
    assert (rows[11].reversed_by_id, carried[11].reversed_by_id, carried[11].amount, carried[11].value_date) == (
        storno.id, None, D('600.00'), date(2025, 12, 5))
    # A payment of another year is not carried by the statement of this one.
    assert carried_payments(everything, *YEAR_2026, (FINALIZED,)) is everything


# ---------------------------------------------------------------------------------------------------------------
# A Storno booked inside the crediting year, after an early finalization, is a pair of that year: nobody carries it
# ---------------------------------------------------------------------------------------------------------------
BERLIN = ZoneInfo('Europe/Berlin')
EARLY = datetime(2025, 12, 20, 10, 0, tzinfo=timezone.utc)  # 2025 finalized on 20.12.2025, before its period ended
BOOKED_2025 = datetime(2025, 12, 6, 9, 0, tzinfo=timezone.utc)  # the payments of 2025 were booked before that


def _hausgeld_2025_booked_early():
    """Twelve payments of 600,00 for 2025, each received on the 5th and booked on 06.12.2025 (7.200,00 at 20.12.2025)."""
    return [_row(HV, '600.00', f'2025-{month:02d}-05', (2025, month), booked_at=BOOKED_2025) for month in range(1, 13)]


@pytest.mark.no_db
def test_a_storno_booked_in_the_crediting_year_after_its_early_finalization_nets_in_the_correction_and_no_later_statement_takes_it_back():
    rows = _hausgeld_2025_booked_early()
    storno = _storno(rows[11], booked_at=datetime(2025, 12, 28, 9, 0, tzinfo=timezone.utc))  # 10:00 in Berlin on 28.12.2025
    everything = rows + [storno]
    # 2025 was finalized on 20.12.2025 with 7.200,00 and the December payment came back on 28.12.2025, still in 2025: 2026
    # (receiving 1.200,00) takes nothing back, and the figure of 2025 is still reproduced by the payments it could see.
    assert takebacks(everything, *YEAR_2026, [_y('7200.00', finalized=EARLY)]) == []
    # The correction of 2025 is the remedy and nets the pair: 11 x 600,00 = 6.600,00 (before: it carried the payment, 7.200,00).
    corrected = _credited(everything, plan_soll='7200.00', finalizations=(EARLY,))
    assert corrected == D('6600.00')
    # By hand: 7.200,00 received, 600,00 returned, 1.200,00 received in 2026: the bank kept 7.800,00.
    assert corrected + D('1200.00') == D('7800.00')
    assert carried_ids(everything, *YEAR_2025, (EARLY,)) == frozenset()


@pytest.mark.no_db
def test_the_year_after_a_correction_that_netted_such_a_pair_reproduces_its_figure_and_takes_nothing_back():
    rows = _hausgeld_2025_booked_early()
    storno = _storno(rows[11], booked_at=datetime(2025, 12, 28, 9, 0, tzinfo=timezone.utc))
    # The correction (finalized 20.02.2026) froze 11 x 600,00 = 6.600,00. 2026 reads it with the payments it counted: the
    # eleven that stayed. Before, the payment of the statement it replaces was read into it too (7.200,00 for the 6.600,00 it
    # froze) and 2026 refused with `PreviousYearNotReproduced`.
    correction = _y('6600.00', finalized=CORRECTION, earlier=(EARLY,))
    assert takebacks(rows + [storno], *YEAR_2026, [correction]) == []


@pytest.mark.no_db
@pytest.mark.parametrize('storno_at,carried', [
    # 23:50 in Berlin on 31.12.2025 (22:50 UTC), the last day of the period, after the finalization at 23:30: a pair of 2025.
    (datetime(2025, 12, 31, 23, 50, tzinfo=BERLIN), False),
    # 00:10 in Berlin on 01.01.2026 (23:10 UTC on 31.12.2025): the first day of 2026, taken back by the statement of 2026.
    (datetime(2026, 1, 1, 0, 10, tzinfo=BERLIN), True),
])
def test_the_berlin_booking_day_of_the_storno_decides_whether_the_correction_carries_the_payment(storno_at, carried):
    finalized = datetime(2025, 12, 31, 23, 30, tzinfo=BERLIN)
    rows = _hausgeld_2025_booked_early()
    storno = _storno(rows[11], booked_at=storno_at)
    everything = rows + [storno]
    credit = D('7200.00') if carried else D('6600.00')
    taken_back = [D('-600.00')] if carried else []
    assert _credited(everything, plan_soll='7200.00', finalizations=(finalized,)) == credit
    assert carried_ids(everything, *YEAR_2025, (finalized,)) == ({rows[11].id} if carried else frozenset())
    # 2026 takes the 600,00 back from the statement that credited it, or nothing; the correction (finalized later) is read
    # by the year after it the same way, without refusing.
    assert [t.paid for t in takebacks(everything, *YEAR_2026, [_y('7200.00', finalized=finalized)])] == taken_back
    correction = _y(str(credit), finalized=CORRECTION, earlier=(finalized,))
    assert [t.paid for t in takebacks(everything, *YEAR_2026, [correction])] == taken_back
    # 1.200,00 received in 2026: both years together are what the bank kept, 7.800,00.
    assert credit + D('1200.00') + sum(taken_back, D('0.00')) == D('7800.00')


# ---------------------------------------------------------------------------------------------------------------
# What every statement together credits is what the bank shows
# ---------------------------------------------------------------------------------------------------------------
def _random_case(seed):
    generator = random.Random(seed)
    soll = D(generator.choice([0, 6000, 12000]))
    payments = []
    for number in range(generator.randint(2, 7)):
        payment_type = generator.choice([HV, HV, RN, LEVY])
        direction = generator.choice(['IN', 'IN', 'IN', 'OUT'])
        amount = D(generator.randint(1, 600) * 100 + generator.choice([0, 1, 50])) / D(10)
        payments.append(_row(payment_type, f'{amount:.2f}', f'2025-{generator.randint(1, 12):02d}-{generator.randint(1, 28):02d}',
                             (2025, generator.randint(1, 12)), direction=direction, booked_at=BEFORE))
    stornos = []
    for payment in payments:
        if generator.random() < 0.6:
            booked = generator.choice([BETWEEN, AFTER, datetime(2027, 3, 1, tzinfo=timezone.utc), datetime(2028, 3, 1, tzinfo=timezone.utc)])
            stornos.append(_storno(payment, booked_at=booked))
    return soll, payments, stornos


@pytest.mark.no_db
@pytest.mark.parametrize('seed', range(60))
@pytest.mark.parametrize('in_full', [False, True])
def test_the_statements_of_all_years_credit_what_the_payments_that_stayed_make_once(seed, in_full):
    soll, payments, stornos = _random_case(seed)
    soll = D('0.00') if in_full else soll
    everything = payments + stornos
    y_held = [p for p in payments if p.booked_at <= FINALIZED and not any(
        s.reverses_id == p.id and s.booked_at <= FINALIZED for s in stornos)]
    probe = _y(None, soll=str(soll), in_full=in_full)
    credited_by_y = statement_credit(y_held, probe)
    y = _y(str(credited_by_y[0]), soll=str(soll), in_full=in_full, levy=str(credited_by_y[1]))
    pieces = [takebacks(everything, *year, [y]) for year in (YEAR_2026, YEAR_2027, YEAR_2028)]
    # Every Storno booked after the finalization of a payment Y credited is taken back in one statement only.
    taken = [item.storno_id for items in pieces for item in items]
    assert len(taken) == len(set(taken))
    assert set(taken) == {s.id for s in stornos if s.reverses_id in {p.id for p in y_held} and s.booked_at > FINALIZED}
    # Y plus the take-backs of the later years is what Y would have credited of the payments that stayed (by hand: the
    # reversed payments are no payments of the bank).
    stayed = [p for p in y_held if p.reversed_by_id is None]
    expected = statement_credit(stayed, probe)
    got = (credited_by_y[0] + sum((item.paid for items in pieces for item in items), D('0.00')),
           credited_by_y[1] + sum((item.levy for items in pieces for item in items), D('0.00')))
    assert got == expected


# ---------------------------------------------------------------------------------------------------------------
# The paid Hausgeld of the statement: the take-back is a negative payment outside the cap of the reserve cover
# ---------------------------------------------------------------------------------------------------------------
def _take(rows, *, period=YEAR_2026, **credit):
    return takebacks(rows, *period, [_y(**credit)])


def _paid_hausgeld(rows, items, *, plan_soll='12000.00', reserve_in_full=False):
    return asyncio.run(_service(rows).derive_hausgeld_total_for_period(
        OWNER, *YEAR_2026, plan_soll=None if plan_soll is None else D(plan_soll), reserve_in_full=reserve_in_full,
        takebacks=items))


@pytest.mark.no_db
def test_the_statement_credits_what_it_received_less_what_the_storno_took_back_of_the_year_before():
    rows = _hausgeld_2025()
    january, february = _row(HV, '600.00', '2026-01-05', (2026, 1)), _row(HV, '600.00', '2026-02-05', (2026, 2))
    storno = _storno(rows[11], booked_at=FEBRUARY)
    items = _take(rows + [january, february, storno], paid='7200.00')
    # By hand: 1.200,00 received in January and February 2026, less the 600,00 of December 2025 that came back: 600,00.
    assert _paid_hausgeld(rows + [january, february, storno], items, plan_soll='7200.00') == D('600.00')
    # Without the Storno the 600,00 stays credited in 2025 and 2026 credits the 1.200,00 only (the defect of #916).
    assert _paid_hausgeld(rows + [january, february], [], plan_soll='7200.00') == D('1200.00')


@pytest.mark.no_db
def test_a_reserve_share_credit_that_is_taken_back_is_not_floored_away_by_the_cover_of_the_year_it_is_taken_back_in():
    # Soll 12.000,00. 2025: Hausgeld 11.000,00 and a share of 1.000,00 that covered the unpaid 1.000,00, credited 12.000,00.
    rows = [_row(HV, '11000.00', '2025-03-05', (2025, 3)), _row(RN, '1000.00', '2025-07-05', (2025, 7))]
    # 2026: Hausgeld 12.000,00 received, and the share of 2025 returned. By hand the bank keeps 11.000,00 + 12.000,00 =
    # 23.000,00; 2025 credited 12.000,00, so 2026 credits 12.000,00 - 1.000,00 = 11.000,00 (before the fix 12.000,00:
    # 24.000,00 credited for 23.000,00 received).
    hausgeld_2026 = _row(HV, '12000.00', '2026-03-05', (2026, 3))
    storno = _storno(rows[1], booked_at=FEBRUARY)
    everything = rows + [hausgeld_2026, storno]
    items = _take(everything, paid='12000.00', soll='12000.00')
    assert _paid(items) == D('-1000.00')
    assert _paid_hausgeld(everything, items) == D('11000.00')
    assert D('12000.00') + _paid_hausgeld(everything, items) == D('23000.00')


@pytest.mark.no_db
def test_the_credit_that_a_year_counted_by_the_assigned_month_gave_a_reserve_share_is_not_floored_away_when_it_is_taken_back():
    # The line recorded on #1001. Soll 12.000,00; 2025 (finalized 01.02.2026 by m4.11.0, by the assigned month) credited the
    # Hausgeld of 11.000,00 and the share of 1.000,00 that covered the unpaid 1.000,00: 12.000,00. The share was booked before
    # the finalization and is returned afterwards. 2026 receives 12.000,00 of Hausgeld. By hand the bank kept 11.000,00 +
    # 12.000,00 = 23.000,00, so 2026 credits 12.000,00 - 1.000,00 = 11.000,00 (before: 12.000,00, 24.000,00 for 23.000,00).
    hausgeld_2025 = _row(HV, '11000.00', '2025-03-05', (2025, 3))
    share = _row(RN, '1000.00', '2025-07-05', (2025, 7))
    hausgeld_2026 = _row(HV, '12000.00', '2026-03-05', (2026, 3))
    storno = _storno(share, booked_at=AFTER)
    rows = [hausgeld_2025, share, hausgeld_2026, storno]
    previous = _frozen('12000.00', plan_soll='12000.00')
    paid = asyncio.run(_service(rows).derive_hausgeld_total_for_period(OWNER, *YEAR_2026, plan_soll=D('12000.00'), previous=previous))
    assert paid == D('11000.00')
    assert D('12000.00') + paid == D('23000.00')
    # Without a Soll in 2026 the credit that 2025 gave is taken back as well (an absent Soll credits no share, but takes none back).
    assert asyncio.run(_service(rows).derive_hausgeld_total_for_period(OWNER, *YEAR_2026, plan_soll=None, previous=previous)) == D('11000.00')


@pytest.mark.no_db
def test_a_payer_credited_in_full_has_the_take_back_in_his_credit_too():
    share = _row(RN, '1000.00', '2025-06-10', (2025, 6))
    storno = _storno(share, booked_at=FEBRUARY)
    items = _take([share, storno], paid='1000.00', soll='0.00', in_full=True)
    assert _paid_hausgeld([share, storno], items, plan_soll='0.00', reserve_in_full=True) == D('-1000.00')


@pytest.mark.no_db
def test_a_levy_take_back_changes_the_paid_levy_payments_of_the_statement():
    levy = _row(LEVY, '800.00', '2025-03-15', (2025, 3))
    storno = _storno(levy, booked_at=FEBRUARY)
    items = _take([levy, storno], paid='0.00', soll='0.00', levy='800.00')
    other = _row(LEVY, '300.00', '2026-05-15', (2026, 5))
    paid = asyncio.run(_service([levy, storno, other]).derive_special_levy_total_for_period(OWNER, *YEAR_2026, takebacks=items))
    # By hand: 300,00 received in 2026 less the 800,00 of 2025 that came back; 2025 credited 800,00, together 300,00.
    assert paid == D('-500.00')


# ---------------------------------------------------------------------------------------------------------------
# The reserve ledger agrees: what the statement takes back is not taken out of the reserve a second time
# ---------------------------------------------------------------------------------------------------------------
def _reserve_year(paid, rows, *, soll='12000.00'):
    """The frozen ledger of 2025 for Anna's payments: each payment's contribution (the Hausgeld part is 0,00 without a
    planned reserve) and the correction that takes the covered reserve share out of it, by hand."""
    entries = [{'kind': 'CONTRIBUTION', 'date': row.value_date.isoformat(), 'payment_id': str(row.id),
                'owner_profile_id': str(OWNER), 'amount': '0.00' if row.payment_type == HV else str(row.amount)} for row in rows]
    covered = statement_credit(rows, _y(None, soll=soll))[0] - sum((r.amount for r in rows if r.payment_type == HV), D('0.00'))
    if covered:
        entries.append({'kind': 'CONTRIBUTION', 'date': '2025-12-31', 'amount': str(-covered), 'owner_profile_id': str(OWNER),
                        'reason': COVER_REASON, 'correction': 'SPLIT_RESERVE'})
    reserve = sum((r.amount for r in rows if r.payment_type == RN), D('0.00')) - covered
    return {'closing': format(reserve, '.2f'), 'entries': entries, 'soll': soll}


def _anna(ledger):
    return sorted((row['kind'], row['amount'], row['reason'] if row.get('correction') else 'payment')
                  for row in ledger['entries'] if row.get('owner_profile_id') == str(OWNER))


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_a_reserve_share_that_covered_the_soll_and_is_reversed_afterwards_goes_back_to_the_bank_once(monkeypatch):
    # Soll 12.000,00, Hausgeld 11.000,00 and a share of 1.000,00 that covered the unpaid 1.000,00: 2025 credited 12.000,00
    # and its reserve kept 0,00 of the share (the cover took it out). The share is returned in 2026.
    rows = [_row(HV, '11000.00', '2025-03-05', (2025, 3)), _row(RN, '1000.00', '2025-07-05', (2025, 7))]
    storno = _storno(rows[1], booked_at=FEBRUARY)
    year = _reserve_year('12000.00', rows)
    items = {OWNER: _take(rows + [storno], paid='12000.00', soll='12000.00')}
    ledger = await _ledger_of(monkeypatch, rows + [storno], held=SELLER, year=year, takebacks=items,
                              statement_rows=rows + [storno])
    # The Storno leaves the reserve (-1.000,00) and the cover of 2025 is undone (+1.000,00): the reserve keeps nothing, and
    # the statement of 2026 takes the 1.000,00 back: 12.000,00 - 1.000,00 credited + 0,00 reserve = the 11.000,00 of the bank.
    assert _anna(ledger) == sorted([('LATE_CASH', '-1000.00', 'payment'), ('LATE_CASH', '1000.00', COVER_REASON)])
    assert (ledger['opening_balance'], ledger['closing_balance']) == ('0.00', '0.00')
    assert D('12000.00') + _paid(items[OWNER]) + D(ledger['closing_balance']) == D('11000.00')


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_a_hausgeld_payment_reversed_afterwards_lets_the_share_cover_the_soll_and_the_reserve_loses_what_it_covers(monkeypatch):
    # Soll 12.000,00 paid by Hausgeld 11.400,00 and 600,00, and a share of 1.000,00 above the Soll (2025 credited 12.000,00,
    # its reserve kept the 1.000,00). The Hausgeld payment of 600,00 is returned in 2026: the share now covers the 600,00
    # unpaid, so the credit of 2025 does not change (0,00 taken back) and the reserve gives 600,00 to the Soll.
    rows = [_row(HV, '11400.00', '2025-03-05', (2025, 3)), _row(HV, '600.00', '2025-04-05', (2025, 4)),
            _row(RN, '1000.00', '2025-07-05', (2025, 7))]
    storno = _storno(rows[1], booked_at=FEBRUARY)
    year = _reserve_year('12000.00', rows)
    items = {OWNER: _take(rows + [storno], paid='12000.00', soll='12000.00')}
    ledger = await _ledger_of(monkeypatch, rows + [storno], held=SELLER, year=year, takebacks=items,
                              statement_rows=rows + [storno])
    assert _paid(items[OWNER]) == D('0.00') and D(year['closing']) == D('1000.00')
    # Bank: Hausgeld 11.400,00 + share 1.000,00 = 12.400,00; credited 12.000,00 and the reserve keeps 400,00.
    assert (ledger['opening_balance'], ledger['closing_balance']) == ('1000.00', '400.00')
    assert D('12000.00') + _paid(items[OWNER]) + D(ledger['closing_balance']) == D('12400.00')


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_a_share_credited_in_full_and_reversed_afterwards_is_given_back_to_the_reserve_by_the_statement_that_takes_it_back(monkeypatch):
    # Anna holds no unit and no Soll: 2025 credited her share of 1.000,00 in full and took it out of the reserve (the
    # contribution and its correction net to 0,00). The share is returned in 2026: the statement takes the 1.000,00 back
    # from her, so the reserve must not lose it a second time. Bank: 1.000,00 - 1.000,00 = 0,00.
    share = _row(RN, '1000.00', '2025-06-10', (2025, 6))
    storno = _storno(share, booked_at=FEBRUARY)
    year = {'closing': '0.00', 'soll': None, 'entries': [
        {'kind': 'CONTRIBUTION', 'date': '2025-06-10', 'payment_id': str(share.id), 'owner_profile_id': str(OWNER), 'amount': '1000.00'},
        {'kind': 'CONTRIBUTION', 'date': '2025-12-31', 'amount': '-1000.00', 'owner_profile_id': str(OWNER),
         'reason': FORMER_OWNER_REASON, 'correction': 'SPLIT_RESERVE'}]}
    items = {OWNER: _take([share, storno], paid='1000.00', soll='0.00', in_full=True)}
    ledger = await _ledger_of(monkeypatch, [share, storno], held=SELLER, year=year, takebacks=items, statement_rows=[share, storno])
    assert _paid(items[OWNER]) == D('-1000.00')
    assert _anna(ledger) == sorted([('LATE_CASH', '-1000.00', 'payment'), ('LATE_CASH', '1000.00', FORMER_OWNER_REASON)])
    assert (ledger['opening_balance'], ledger['closing_balance']) == ('0.00', '0.00')
    assert D('1000.00') + _paid(items[OWNER]) + D(ledger['closing_balance']) == D('0.00')


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_a_take_back_of_a_hausgeld_payment_gives_nothing_back_to_the_reserve_of_a_payer_credited_in_full(monkeypatch):
    # Only a reserve share that a year credited in full left the reserve with that credit; a Hausgeld payment never did.
    hausgeld = _row(HV, '600.00', '2025-06-10', (2025, 6))
    storno = _storno(hausgeld, booked_at=FEBRUARY)
    items = {OWNER: _take([hausgeld, storno], paid='600.00', soll='0.00', in_full=True)}
    ledger = await _ledger_of(monkeypatch, [hausgeld, storno], held=SELLER, takebacks=items, statement_rows=[hausgeld, storno])
    assert _paid(items[OWNER]) == D('-600.00')
    assert [row for row in ledger['entries'] if row.get('correction')] == []
    assert ledger['late_cash_total'] == '0.00'


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_a_year_the_payments_do_not_reproduce_leaves_the_ledger_as_it_was(monkeypatch):
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from app.services.payment_service import PaymentService

    share = _row(RN, '1000.00', '2026-03-10', (2026, 3))
    ledger = await _ledger_of(monkeypatch, [share], held={OWNER: True, uuid.UUID(int=8): True})
    monkeypatch.setattr(PaymentService, 'derive_takebacks', AsyncMock(side_effect=HTTPException(
        422, {'code': 'weg_previous_year_payments_mismatch'})))
    assert (await _ledger_of(monkeypatch, [share], held={OWNER: True, uuid.UUID(int=8): True})) == ledger


# ---------------------------------------------------------------------------------------------------------------
# What the statement shows: only an owner with a take-back, and no other statement changes
# ---------------------------------------------------------------------------------------------------------------
def _frozen_with_takebacks(version='m4.18.0'):
    from tests.test_weg_former_owner_reserve_share import _frozen_statement

    run, lines = _frozen_statement(version, [(1, 'holds', '7200.00'), (2, 'holds', '7200.00')])
    credited = {'start': '2025-01-01', 'end': '2025-12-31'}
    run.snapshot_payload['inputs']['payment_takebacks'] = [
        {'owner_profile_id': str(uuid.UUID(int=1)), 'payment_id': str(uuid.uuid4()), 'storno_id': str(uuid.uuid4()),
         'payment_type': HV, 'value_date': '2025-12-05', 'reversed_on': '2026-02-10', 'credited_period': credited,
         'paid': '-600.00', 'levy': '0.00'},
        {'owner_profile_id': str(uuid.UUID(int=1)), 'payment_id': str(uuid.uuid4()), 'storno_id': str(uuid.uuid4()),
         'payment_type': LEVY, 'value_date': '2025-03-15', 'reversed_on': '2026-03-01', 'credited_period': credited,
         'paid': '0.00', 'levy': '-800.00'}]
    return run, lines


@pytest.mark.no_db
def test_the_result_names_the_credits_taken_back_of_the_owner_who_has_some_with_the_amount_of_their_kind():
    from app.services.weg_owner_balance import owner_balance_results

    run, _ = _frozen_with_takebacks()
    results = {row['owner_profile_id']: row for row in owner_balance_results(run.snapshot_payload)}
    credited = {'credited_start': '2025-01-01', 'credited_end': '2025-12-31'}
    assert results[str(uuid.UUID(int=1))]['takebacks'] == [
        {'payment_type': HV, 'value_date': '2025-12-05', 'reversed_on': '2026-02-10', **credited, 'amount': '-600.00'},
        {'payment_type': LEVY, 'value_date': '2025-03-15', 'reversed_on': '2026-03-01', **credited, 'amount': '-800.00'}]
    assert 'takebacks' not in results[str(uuid.UUID(int=2))]


@pytest.mark.no_db
def test_the_pdf_names_the_credit_taken_back_and_the_year_it_was_credited_in_for_the_owner_who_has_one_only():
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html
    from tests.test_weg_former_owner_reserve_share import _squash

    run, lines = _frozen_with_takebacks()
    html = _squash(build_weg_jahresabrechnung_html(run, lines))
    assert html.count(_squash('Zurückgenommene Gutschriften: Eine Zahlung, die eine abgeschlossene Abrechnung gutgeschrieben hat '
                              'und die danach storniert wurde, mindert die Abrechnung des Zeitraums, in dem das Storno gebucht '
                              'wurde (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.')) == 1
    for line in ('Hausgeld, Zahlung vom 05.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am '
                 '10.02.2026, zurückgenommen -600,00 EUR',
                 'Sonderumlage, Zahlung vom 15.03.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am '
                 '01.03.2026, zurückgenommen -800,00 EUR'):
        assert html.count(_squash(line)) == 1
    run.snapshot_payload['inputs'].pop('payment_takebacks')
    assert 'Zurückgenommene' not in build_weg_jahresabrechnung_html(run, lines)


# ---------------------------------------------------------------------------------------------------------------
# The repository and the service: which statements and which Stornos are read, and what is refused
# ---------------------------------------------------------------------------------------------------------------
class _Rows(list):
    def all(self):
        return list(self)


class _Session:
    """Answers the reads of `WegPaymentYearRepository.takebacks` in the order it makes them and records what was asked."""

    def __init__(self, statements, candidates, payments):
        self.statements, self.candidates, self.payments, self.asked = statements, candidates, payments, []

    async def execute(self, statement, params=None):
        sql = ' '.join(str(statement).split())
        self.asked.append((sql, params))
        if 'FROM settlement_run' in sql:
            return _Rows(self.statements)
        if 'DISTINCT s.owner_profile_id' in sql:
            return _Rows(SimpleNamespace(owner_profile_id=owner) for owner in self.candidates)
        return _Rows(self.payments)


def _statement_row(paid='7200.00', *, version='m4.17.0', soll='7200.00', owners=(OWNER,), period=YEAR_2025, finalized=FINALIZED,
                   takebacks=None, superseded_at=None):
    inputs = {'paid_advances': [{'owner_profile_id': str(owner), 'paid_total': paid} for owner in owners],
              'plan_advances': [] if soll is None else [{'owner_profile_id': str(owner), 'plan_advance_total': soll} for owner in owners]}
    if takebacks is not None:
        inputs['payment_takebacks'] = takebacks
    return SimpleNamespace(period_start=period[0], period_end=period[1], finalized_at=finalized, engine_version=version,
                           inputs=json.dumps(inputs), superseded_at=superseded_at)


async def _holders(subject):
    return {str(OWNER): False}  # Anna owned a unit at some time and holds none in the period asked for


def _read(statements, payments, *, candidates=(OWNER,), unit_owners=_holders, period=YEAR_2026):
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository

    session = _Session(statements, candidates, payments)
    property_id, org = uuid.uuid4(), uuid.uuid4()
    found, refused = asyncio.run(WegPaymentYearRepository(session, org).takebacks(property_id, None, *period, unit_owners))
    return found, refused, session, property_id, org


@pytest.mark.no_db
def test_the_repository_reads_the_statements_and_stornos_of_the_property_of_the_organization_only():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    found, refused, session, property_id, org = _read([_statement_row()], rows + [storno])
    assert refused == {} and [(item.paid, item.credited_end) for item in found[OWNER]] == [(D('-600.00'), date(2025, 12, 31))]
    # Every read is bound to the organization and the property of the statement, and the Stornos to the period (Berlin day).
    assert len(session.asked) == 3
    for sql, params in session.asked:
        assert params['org'] == org and params['property'] == property_id, sql
        assert 'organization_id=:org' in sql and 'property_id=:property' in sql, sql
    assert "AT TIME ZONE 'Europe/Berlin'" in session.asked[1][0] and session.asked[1][1]['start'] == YEAR_2026[0]
    assert 'AS superseded_at' in session.asked[0][0] and "status='finalized'" in session.asked[0][0]


@pytest.mark.no_db
def test_the_repository_reads_what_a_statement_took_back_itself_so_that_the_next_year_is_reproduced():
    p24, p25 = _hausgeld_2024(), _hausgeld_2025()
    rows, first, second = _three_years((p24, p25))
    other = uuid.UUID(int=99)
    y2024 = _statement_row('7200.00', period=YEAR_2024, finalized=FIN_2024)
    # What 2025 froze: 12 x 600,00 received less the 600,00 of December 2024 it took back (and a take-back of another owner,
    # which is no part of this owner's figure).
    entry = {'payment_id': str(uuid.uuid4()), 'storno_id': str(uuid.uuid4()), 'payment_type': HV, 'levy': '0.00'}
    y2025 = _statement_row('6600.00', version='m4.18.0', takebacks=[
        {**entry, 'owner_profile_id': str(OWNER), 'paid': '-600.00'}, {**entry, 'owner_profile_id': str(other), 'paid': '-9.00'}])
    found, refused, _, _, _ = _read([y2024, y2025], rows + [first, second])
    assert refused == {} and [(item.storno_id, item.paid, item.credited_start) for item in found[OWNER]] == [
        (second.id, D('-600.00'), date(2025, 1, 1))]
    # Without the entry nothing explains the 600,00 of difference: the figure is not reproduced and the year refuses.
    found, refused, _, _, _ = _read([y2024, _statement_row('6600.00', version='m4.18.0')], rows + [first, second])
    assert found == {} and refused[OWNER].field == 'paid_advances' and refused[OWNER].credit.period_start == date(2025, 1, 1)


@pytest.mark.no_db
def test_a_correction_of_m4_18_0_credits_what_the_statement_it_replaces_credited_and_an_older_one_netted_the_pair():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    # Finalized 01.02.2026 and superseded when the correction was created (15.02.2026).
    replaced = _statement_row('7200.00', version='m4.18.0', superseded_at=datetime(2026, 2, 15, tzinfo=timezone.utc))
    correction = _statement_row('7200.00', version='m4.18.0', finalized=CORRECTION)
    found, refused, _, _, _ = _read([replaced, correction], rows + [storno])
    assert refused == {} and [(item.storno_id, item.paid) for item in found[OWNER]] == [(storno.id, D('-600.00'))]
    assert [(c.finalized_at, c.earlier) for c in _credit_chain(replaced, correction)] == [(CORRECTION, (FINALIZED,))]
    # The correction of an older engine netted the pair, froze 6.600,00 and held the payment no more.
    older = _statement_row('6600.00', version='m4.17.0', finalized=CORRECTION)
    found, refused, _, _, _ = _read([replaced, older], rows + [storno])
    assert (found, refused) == ({}, {})
    assert [(c.finalized_at, c.earlier) for c in _credit_chain(replaced, older)] == [(CORRECTION, ())]
    # While its correction is only a draft, the statement it replaces is still the one in force: 2026 calculated now takes
    # the 600,00 back from it, and the correction (which credits the same 7.200,00) finds it taken back when it is finalized.
    found, refused, _, _, _ = _read([replaced], rows + [storno])
    assert refused == {} and [(item.storno_id, item.paid) for item in found[OWNER]] == [(storno.id, D('-600.00'))]
    assert [(c.finalized_at, c.earlier) for c in _credit_chain(replaced)] == [(FINALIZED, ())]


def _credit_chain(*statements):
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository

    session = _Session(statements, (), [])
    return asyncio.run(WegPaymentYearRepository(session, uuid.uuid4()).credited_statements(uuid.uuid4(), None, YEAR_2026[0]))


@pytest.mark.no_db
def test_the_finalization_times_of_the_earlier_statements_are_read_for_the_period_only_and_by_value_date_only():
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository

    first, second, third = (datetime(2026, 2, day, tzinfo=timezone.utc) for day in (1, 5, 20))
    session = _Session([SimpleNamespace(finalized_at=first, engine_version='m4.11.0'),
                        SimpleNamespace(finalized_at=second, engine_version='m4.17.0'),
                        SimpleNamespace(finalized_at=third, engine_version='m4.18.0')], (), [])
    property_id, org = uuid.uuid4(), uuid.uuid4()
    found = asyncio.run(WegPaymentYearRepository(session, org).earlier_finalizations(property_id, None, *YEAR_2025))
    assert found == (second, third)  # the statement of the assigned month credited other payments
    (sql, params), = session.asked
    assert params == {'org': org, 'property': property_id, 'scope': None, 'start': YEAR_2025[0], 'end': YEAR_2025[1]}
    assert 'organization_id=:org' in sql and 'property_id=:property' in sql and "status='finalized'" in sql
    assert 'period_start=CAST(:start AS date) AND r.period_end=CAST(:end AS date)' in sql
    assert 'superseded_by_id' not in sql  # a superseded statement credited the payments it held too


def _carried_payers(statements, payments, *, period=YEAR_2025):
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository

    session = _Session(statements, (), payments)
    property_id, org = uuid.uuid4(), uuid.uuid4()
    found = asyncio.run(WegPaymentYearRepository(session, org).carried_payers(property_id, None, *period))
    return found, session, property_id, org


@pytest.mark.no_db
def test_a_correction_lists_the_payer_of_a_payment_that_an_earlier_statement_credited_and_a_later_year_reversed():
    other = uuid.UUID(int=99)
    rows = _hausgeld_2025()
    for row in rows:
        row.owner_profile_id = other
    storno = _storno(rows[11], booked_at=FEBRUARY)  # booked 10.02.2026, after the period ended
    found, session, property_id, org = _carried_payers([_statement_row('7200.00', version='m4.18.0', owners=(other,))], rows + [storno])
    assert found == {other}
    # Both reads are bound to the organization and the property, the second to the reversed payments of the period.
    assert len(session.asked) == 2
    for sql, params in session.asked:
        assert params['org'] == org and params['property'] == property_id, sql
        assert 'organization_id=:org' in sql and 'property_id=:property' in sql, sql
    assert 'reversed_by_id IS NOT NULL' in session.asked[1][0] and session.asked[1][1]['start'] == YEAR_2025[0]


@pytest.mark.no_db
@pytest.mark.parametrize('case', ['storno-inside-the-period', 'reversed-before-the-finalization', 'booked-after-the-finalization'])
def test_a_correction_does_not_list_the_payer_of_a_pair_that_it_nets(case):
    rows = _hausgeld_2025_booked_early()
    if case == 'booked-after-the-finalization':
        # Booked on 05.01.2026, after 2025 was finalized on 20.12.2025: no statement credited it (#1002).
        rows[11].booked_at = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
    booked = {'storno-inside-the-period': datetime(2025, 12, 28, 9, 0, tzinfo=timezone.utc),
              'reversed-before-the-finalization': datetime(2025, 12, 10, 9, 0, tzinfo=timezone.utc),
              'booked-after-the-finalization': FEBRUARY}[case]
    storno = _storno(rows[11], booked_at=booked)
    # Reversed on 28.12.2025 (inside 2025) or on 10.12.2025 (before the finalization): a pair of 2025; a payment booked after the
    # finalization was held by no statement. The payer of none of them is carried, whoever else pays.
    found, session, _, _ = _carried_payers([_statement_row('7200.00', version='m4.18.0', finalized=EARLY)], rows + [storno])
    assert found == set()


@pytest.mark.no_db
def test_a_period_no_statement_was_finalized_for_has_no_carried_payer_and_nothing_is_read_for_it():
    rows = _hausgeld_2025_booked_early()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    found, session, _, _ = _carried_payers([], rows + [storno])
    assert found == set() and len(session.asked) == 1 and 'FROM settlement_run' in session.asked[0][0]
    # A statement that counted by the assigned month credited other payments: nothing is carried from it either.
    found, session, _, _ = _carried_payers([_statement_row(version='m4.11.0')], rows + [storno])
    assert found == set() and len(session.asked) == 1


@pytest.mark.no_db
def test_a_statement_of_the_assigned_month_engines_is_no_crediting_statement_and_nothing_else_is_read():
    rows = _hausgeld_2025()
    found, refused, session, _, _ = _read([_statement_row(version='m4.11.0')], rows + [_storno(rows[11], booked_at=FEBRUARY)])
    assert (found, refused) == ({}, {}) and len(session.asked) == 1


@pytest.mark.no_db
def test_an_owner_a_statement_listed_no_figure_for_had_nothing_credited_by_it():
    rows = _hausgeld_2025()
    other = uuid.UUID(int=99)
    found, refused, _, _, _ = _read([_statement_row(owners=(other,))], rows + [_storno(rows[11], booked_at=FEBRUARY)])
    assert (found, refused) == ({}, {})


@pytest.mark.no_db
@pytest.mark.parametrize('holds,credited,reads_as', [
    (False, '1000.00', 'in full'),   # no unit in 2025, a Soll of none: the engine of #917 credited the share in full
    (True, '0.00', 'capped'),         # a unit in 2025 and a Soll of none: the cover took nothing
])
def test_a_year_credited_a_reserve_share_in_full_only_to_an_owner_without_a_unit_who_had_owned_one(holds, credited, reads_as):
    async def unit_owners(subject):
        return {str(OWNER): holds}

    share = _row(RN, '1000.00', '2025-06-10', (2025, 6))
    storno = _storno(share, booked_at=FEBRUARY)
    found, refused, _, _, _ = _read([_statement_row(credited, soll=None)], [share, storno], unit_owners=unit_owners)
    assert refused == {}, reads_as
    assert [(item.paid, item.reserve_in_full) for item in found[OWNER]] == [(D('-1000.00') if not holds else D('0.00'), not holds)]


@pytest.mark.no_db
def test_a_year_whose_figure_the_payments_do_not_make_is_named_not_guessed():
    rows = _hausgeld_2025()
    storno = _storno(rows[11], booked_at=FEBRUARY)
    found, refused, _, _, _ = _read([_statement_row('7000.00')], rows + [storno])
    assert found == {} and refused[OWNER].field == 'paid_advances' and refused[OWNER].credit.period_end == date(2025, 12, 31)


@pytest.mark.no_db
def test_the_calculation_is_refused_with_the_period_and_the_owner_where_a_finalized_year_cannot_be_reproduced(monkeypatch):
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from app.services.payment_service import PaymentService

    credit = _y('7000.00')
    monkeypatch.setattr(WegPaymentYearRepository, 'takebacks', AsyncMock(return_value=({}, {OWNER: PreviousYearNotReproduced(credit, 'levy_paid')})))
    with pytest.raises(HTTPException) as refused:
        asyncio.run(PaymentService(None, uuid.uuid4(), uuid.uuid4()).derive_takebacks(uuid.uuid4(), None, *YEAR_2026))
    detail = refused.value.detail
    assert refused.value.status_code == 422
    assert (detail['code'], detail['field'], detail['owner_profile_id']) == ('weg_previous_year_payments_mismatch', 'levy_paid', str(OWNER))
    assert (detail['previous_period_start'], detail['previous_period_end']) == ('2025-01-01', '2025-12-31')
    assert 'Die Abrechnung 01.01.2025 bis 31.12.2025 lässt sich aus den gebuchten Zahlungen nicht nachvollziehen' in detail['message']
    assert 'die gezahlten Sonderzahlungen' in detail['message']


@pytest.mark.no_db
@pytest.mark.parametrize('payment_type', ['RUECKLAGENENTNAHME', 'KAUTION', 'NK_VORAUSZAHLUNG'])
def test_a_storno_of_a_payment_that_is_no_hausgeld_reserve_share_or_levy_takes_nothing_back(payment_type):
    # The reserve itself (a withdrawal) and the lease side are no payment of an owner's statement.
    payment = _row(payment_type, '500.00', '2025-05-05', (2025, 5))
    storno = _storno(payment, booked_at=FEBRUARY)
    assert takebacks([payment, storno], *YEAR_2026, [_y('0.00', soll='0.00')]) == []


# ---------------------------------------------------------------------------------------------------------------
# A correction after a year counted by the assigned month carries nothing: the year after it is reproduced, not refused
# ---------------------------------------------------------------------------------------------------------------
FINALIZED_2027 = datetime(2027, 2, 1, 10, 0, tzinfo=timezone.utc)  # 2026 finalized on 01.02.2027
BOOKED_JANUARY_2027 = datetime(2027, 1, 10, 9, 0, tzinfo=timezone.utc)
FEBRUARY_2027 = datetime(2027, 2, 10, 9, 0, tzinfo=timezone.utc)
CORRECTION_2027 = datetime(2027, 2, 20, 10, 0, tzinfo=timezone.utc)  # 2026 corrected on 20.02.2027
FINALIZED_2025 = datetime(2026, 1, 20, 10, 0, tzinfo=timezone.utc)  # the year before 2026, finalized by the engine of m4.11.0


def _hausgeld_2026_with_its_december_returned():
    """Twelve payments of 600,00 for 2026, received on the 5th and booked 10.01.2027; the December one is returned on 10.02.2027."""
    rows = [_row(HV, '600.00', f'2026-{month:02d}-05', (2026, month), booked_at=BOOKED_JANUARY_2027) for month in range(1, 13)]
    return rows, _storno(rows[11], booked_at=FEBRUARY_2027)


def _statements_of_2026(corrected_paid, year_before=()):
    """The year before (as given), 2026 finalized 01.02.2027 (superseded) and its correction finalized 20.02.2027 (in force)."""
    original = _statement_row('7200.00', version='m4.18.0', period=YEAR_2026, finalized=FINALIZED_2027,
                              superseded_at=datetime(2027, 2, 12, tzinfo=timezone.utc))  # its correction was created on 12.02.2027
    correction = _statement_row(corrected_paid, version='m4.18.0', period=YEAR_2026, finalized=CORRECTION_2027)
    return [*year_before, original, correction]


@pytest.mark.no_db
def test_the_year_after_a_correction_that_netted_a_returned_payment_after_a_year_counted_by_the_assigned_month_takes_nothing_back():
    rows, storno = _hausgeld_2026_with_its_december_returned()
    receipt = _row(HV, '600.00', '2027-01-05', (2027, 1))
    everything = rows + [storno, receipt]
    # 2025 was counted by the assigned month (it had no payment). 2026: 12 x 600,00 finalized with 7.200,00 on 01.02.2027, the
    # December payment returned on 10.02.2027, 2026 corrected on 20.02.2027. The transition decides there and nothing is
    # carried: the pair nets, the correction freezes 11 x 600,00 = 6.600,00 (carrying it would have made 7.200,00).
    previous = _frozen('0.00', plan_soll='7200.00')
    assert _credited(everything, period=YEAR_2026, plan_soll='7200.00', finalizations=(FINALIZED_2027,), previous=previous) == D('6600.00')
    assert _credited(everything, period=YEAR_2026, plan_soll='7200.00', finalizations=(FINALIZED_2027,)) == D('7200.00')
    # 2027 reads the correction as its payments make it: nothing to take back, and no refusal (before: `paid_advances`, the
    # December payment of the replaced statement was read into the correction, 7.200,00 for the 6.600,00 it froze).
    year_before = [_statement_row('0.00', version='m4.11.0', period=YEAR_2025, finalized=FINALIZED_2025)]
    found, refused, _, _, _ = _read(_statements_of_2026('6600.00', year_before), everything, period=YEAR_2027)
    assert (found, refused) == ({}, {})
    # By hand the bank kept 7.200,00 + 600,00 received - 600,00 returned = 7.200,00 = 0,00 (2025) + 6.600,00 (2026) + 600,00 (2027).
    assert _credited(everything, period=YEAR_2027, plan_soll='7200.00') == D('600.00')
    assert D('0.00') + D('6600.00') + D('600.00') == D('7200.00')


@pytest.mark.no_db
@pytest.mark.parametrize('year_before_version', [None, 'm4.18.0'])
def test_without_a_year_counted_by_the_assigned_month_before_it_a_correction_that_carried_is_reproduced_and_the_next_year_takes_the_credit_back(
        year_before_version):
    rows, storno = _hausgeld_2026_with_its_december_returned()
    everything = rows + [storno]
    # No year before, or one counted by value date: the correction carries the returned payment (the Storno of 10.02.2027 is
    # booked after the period ended) and freezes 7.200,00; 2027 reads it as the payments the first statement held make it and
    # takes the 600,00 back, -600,00 (it credits 600,00 received - 600,00).
    assert _credited(everything, period=YEAR_2026, plan_soll='7200.00', finalizations=(FINALIZED_2027,)) == D('7200.00')
    year_before = [] if year_before_version is None else [
        _statement_row('0.00', version=year_before_version, period=YEAR_2025, finalized=FINALIZED_2025)]
    found, refused, _, _, _ = _read(_statements_of_2026('7200.00', year_before), everything, period=YEAR_2027)
    assert refused == {}
    assert [(item.storno_id, item.payment_id, item.paid, item.credited_start) for item in found[OWNER]] == [
        (storno.id, rows[11].id, D('-600.00'), date(2026, 1, 1))]
    # By hand: 7.200,00 + (600,00 received - 600,00 taken back) = 7.200,00 = what the bank kept.
    assert D('7200.00') + (D('600.00') + found[OWNER][0].paid) == D('7200.00')


@pytest.mark.no_db
def test_whether_a_correction_carried_is_read_from_the_year_before_as_it_was_in_force_when_the_correction_was_finalized():
    rows, storno = _hausgeld_2026_with_its_december_returned()
    everything = rows + [storno]

    def year_2025(corrected_on):
        """The statement of 2025 counted by the assigned month, replaced when its correction was created and finalized."""
        replaced = _statement_row('0.00', version='m4.11.0', period=YEAR_2025, finalized=FINALIZED_2025, superseded_at=corrected_on)
        return [replaced, _statement_row('0.00', version='m4.18.0', period=YEAR_2025, finalized=corrected_on)]

    # 2025 is corrected (by value date) on 01.03.2027, after the correction of 2026 (20.02.2027) was finalized: that one followed
    # a year counted by the assigned month and carried nothing, 6.600,00. It is still reproduced, and takes nothing back.
    after = year_2025(datetime(2027, 3, 1, 10, 0, tzinfo=timezone.utc))
    found, refused, _, _, _ = _read(_statements_of_2026('6600.00', after), everything, period=YEAR_2027)
    assert (found, refused) == ({}, {})
    # 2025 is corrected on 05.02.2027, before the correction of 2026: that one followed a year counted by value date, carried the
    # payment and froze 7.200,00, which 2027 takes the 600,00 back from.
    before = year_2025(datetime(2027, 2, 5, 10, 0, tzinfo=timezone.utc))
    found, refused, _, _, _ = _read(_statements_of_2026('7200.00', before), everything, period=YEAR_2027)
    assert refused == {} and [(item.storno_id, item.paid) for item in found[OWNER]] == [(storno.id, D('-600.00'))]


@pytest.mark.no_db
def test_a_correction_carries_unless_the_year_before_it_was_counted_by_the_assigned_month():
    from app.repositories.weg_payment_year_repo import PreviousStatement, carries_credit

    def year_before(version):
        return PreviousStatement(*YEAR_2025, FINALIZED_2025, version)

    assert carries_credit(None) is True
    assert [carries_credit(year_before(version)) for version in ('m4.4.0', 'm4.11.0', 'm4.11')] == [False, False, False]
    assert [carries_credit(year_before(version)) for version in ('m4.12.0', 'm4.16.0', 'm4.18.0')] == [True, True, True]


# ---------------------------------------------------------------------------------------------------------------
# The year before a correction was calculated from: one reading for the calculation and for its reproduction
# ---------------------------------------------------------------------------------------------------------------
def _on(month, day, year=2027):
    return datetime(year, month, day, 10, 0, tzinfo=timezone.utc)


@pytest.mark.no_db
def test_a_statement_is_in_force_from_its_finalization_until_a_correction_of_it_is_created_not_until_it_is_finalized():
    from app.repositories.weg_payment_year_repo import PreviousStatement, statement_in_force

    day = YEAR_2025[1]
    # 2025 finalized on 20.01.2026 (A); its correction B is created on 05.02.2027 and finalized on 01.03.2027; B is corrected
    # by C, created on 10.03.2027 and finalized on 01.04.2027.
    a = PreviousStatement(*YEAR_2025, FINALIZED_2025, 'm4.11.0', superseded_at=_on(2, 5))
    b = PreviousStatement(*YEAR_2025, _on(3, 1), 'm4.18.0', superseded_at=_on(3, 10))
    c = PreviousStatement(*YEAR_2025, _on(4, 1), 'm4.18.0')
    chain = [a, b, c]
    assert [statement_in_force(chain, day, at) for at in (
        _on(1, 1, 2026), FINALIZED_2025, _on(2, 4), _on(2, 5), _on(2, 20), _on(3, 1), _on(3, 9), _on(3, 10), _on(3, 25),
        _on(4, 1), _on(6, 1))] == [None, a, a, None, None, b, b, None, None, c, c]
    # Now is the instant after every event: the statement no correction replaced, none while its correction is a draft.
    assert statement_in_force(chain, day) is c
    assert statement_in_force([a, b], day) is None and statement_in_force([a], day) is None
    assert statement_in_force([PreviousStatement(*YEAR_2025, FINALIZED_2025, 'm4.18.0')], day) is not None
    # Only the statement that closed on the day asked for, and the first of the read order among several in force.
    assert statement_in_force(chain, date(2026, 12, 31), _on(6, 1)) is None
    short = PreviousStatement(date(2025, 7, 1), YEAR_2025[1], FINALIZED_2025, 'm4.18.0')
    assert statement_in_force([c, short], day) is c and statement_in_force([short, c], day) is short


@pytest.mark.no_db
def test_the_calculation_and_the_reproduction_read_the_year_before_through_the_same_function(monkeypatch):
    from app.repositories import weg_payment_year_repo as repo

    asked = []
    real = repo.statement_in_force

    def recording(statements, day, at=None):
        asked.append((day, at))
        return real(statements, day, at)

    monkeypatch.setattr(repo, 'statement_in_force', recording)
    org, property_id = uuid.uuid4(), uuid.uuid4()
    year_before = _statement_row('0.00', version='m4.18.0', period=YEAR_2025, finalized=FINALIZED_2025)
    original = _statement_row('7200.00', version='m4.18.0', period=YEAR_2026, finalized=FINALIZED_2027, superseded_at=_on(2, 12))
    correction = _statement_row('7200.00', version='m4.18.0', period=YEAR_2026, finalized=CORRECTION_2027)
    # The calculation of a statement of 2026 reads the year before now.
    session = _Session([year_before], (), [])
    found = asyncio.run(repo.WegPaymentYearRepository(session, org).previous_statement(property_id, None, YEAR_2026[0]))
    assert found is not None and found.finalized_at == FINALIZED_2025 and asked == [(date(2025, 12, 31), None)]
    # The reproduction of each statement reads its year before at the instant that statement was finalized: the statement of 2025
    # (20.01.2026) and the correction of 2026 (20.02.2027).
    asked.clear()
    session = _Session([year_before, original, correction], (), [])
    asyncio.run(repo.WegPaymentYearRepository(session, org).credited_statements(property_id, None, YEAR_2027[0]))
    assert asked == [(date(2024, 12, 31), FINALIZED_2025), (date(2025, 12, 31), CORRECTION_2027)]


# When the correction of 2025 (the year before) was created and finalized against the finalization of the correction of 2026
# (20.02.2027), and which statement of 2025 the calculation of that correction saw then: A, the original, until its correction is
# created; none while the correction is a draft; B, the correction, once it is finalized. The correction of 2026 freezes 7.200,00
# unless it saw A and A was counted by the assigned month. By hand: 2026 received 12 x 600,00 = 7.200,00 and had 600,00 returned
# on 10.02.2027, 2027 receives 600,00: the bank kept 7.200,00.
YEAR_BEFORE_ORDERS = {
    'never-corrected': ('A', None),
    'finalized-before': ('B', (_on(2, 5), _on(2, 6))),
    'created-before-never-finalized': (None, (_on(2, 5), None)),
    'created-before-finalized-after': (None, (_on(2, 5), _on(3, 1))),
    'created-after': ('A', (_on(2, 25), _on(3, 1))),
}


@pytest.mark.no_db
@pytest.mark.parametrize('how, order', [('none', 'never-corrected')] + [
    (how, order) for how in ('assigned-month', 'value-date') for order in YEAR_BEFORE_ORDERS])
def test_the_correction_of_2026_and_2027_add_up_to_the_bank_in_every_order_of_the_correction_of_the_year_before(how, order):
    seen, correction_2025 = YEAR_BEFORE_ORDERS[order]
    if how == 'none':
        seen = None
    rows, storno = _hausgeld_2026_with_its_december_returned()
    everything = rows + [storno]
    version = 'm4.11.0' if how == 'assigned-month' else 'm4.18.0'
    created, finalized = correction_2025 or (None, None)
    year_before = [] if how == 'none' else [
        _statement_row('0.00', version=version, period=YEAR_2025, finalized=FINALIZED_2025, superseded_at=created)]
    if finalized is not None:
        year_before.append(_statement_row('0.00', version='m4.18.0', period=YEAR_2025, finalized=finalized))
    # The calculation of the correction of 2026 on 20.02.2027 saw `seen`: only a year counted by the assigned month stops it
    # carrying the returned payment, and it stops the transition to apply only when that year is in force.
    previous = _frozen('0.00', plan_soll='7200.00') if (how == 'assigned-month' and seen == 'A') else None
    frozen = _credited(everything, period=YEAR_2026, plan_soll='7200.00', finalizations=(FINALIZED_2027,), previous=previous)
    assert frozen == (D('6600.00') if previous is not None else D('7200.00'))
    # 2027 reproduces what the correction froze: no refusal, a take-back exactly when it carried.
    found, refused, _, _, _ = _read(_statements_of_2026(str(frozen), year_before), everything, period=YEAR_2027)
    assert refused == {}
    taken_back = [item.paid for item in found.get(OWNER, [])]
    assert taken_back == ([D('-600.00')] if frozen == D('7200.00') else [])
    # The correction of 2026 and 2027 (600,00 received less what it takes back) are what the bank kept.
    assert frozen + D('600.00') + sum(taken_back, D('0.00')) == D('7200.00')
