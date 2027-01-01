"""A statement counted by value date follows a year counted by the assigned month: each payment counts once (#907, engine m4.16.0).

Engines m4.4.0 to m4.11.0 credited an owner's payment in the year of its assigned month; from m4.12.0 (#904) the
year of its value date decides. The first statement by value date after a finalized year of the old rule leaves out
what that year credited of a payment received in its own period, and catches up what that year could not count of a
payment received in the year before for a month after it. What the finalized year credited is what existed at its
`finalized_at` (a payment booked later, a Storno booked later), and a month cut by a year end is rounded once for all
its payments, as that year froze it. Every expected figure is worked out by hand from the two rules and from the bank
statement (what was received), never from the code; the old engine's own figure of the finalized year is written
into the fixture beside it ("Y" below, the statement of 2025, finalized 01.02.2026 by an engine that counted by
assigned month; "P" the statement of 2026).
"""
from __future__ import annotations

import random
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import product
from types import SimpleNamespace

import psycopg2
import pytest
from psycopg2.extras import Json
from sqlalchemy import text

from app.engine.payment_placement import RecordRefusal
from app.engine.payment_record import build_payment_record
from app.engine.payment_refusals import refusal_detail
from app.repositories.weg_payment_year_repo import PreviousStatement
from app.services.payment_service import PaymentService
from tests.test_m4_weg import (
    HV, RN, SYNC_URL, _compute_statement, _derived, _draft_run, _figures, _finalize_statement, _next_statement_run,
    _owner_payment, _roster, _sell_unit, _single_unit_weg,
)
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world  # noqa: F401
from tests.weg_record_clock import clock as clock
from tests.weg_statement import legacy_engine

LEVY = 'SONDERZAHLUNG'
FINALIZED = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)
BEFORE, AFTER = datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc), datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
BETWEEN = datetime(2026, 1, 20, 9, 0, tzinfo=timezone.utc)  # after BEFORE, before FINALIZED
# The API tests that reverse a payment book at these instants too (`clock`): the Storno of a payment a finalized statement counted
# counts in the year of its booking day, so one booked on the day of the test run leaves the statement of 2026 when 2026 ends (#1614).
OWNER = uuid.UUID(int=7)
Y = PreviousStatement(date(2025, 1, 1), date(2025, 12, 31), FINALIZED, 'm4.11.0')
YEAR_2026 = (date(2026, 1, 1), date(2026, 12, 31))


def _row(payment_type, amount, value_date, assigned=None, *, direction='IN', status='booked', booked_at=BEFORE,
         reversed_by=None, reverses=None):
    """A payment row as the repository returns it; `assigned` is (year, month), either may be None."""
    year, month = assigned if assigned else (None, None)
    return SimpleNamespace(id=uuid.uuid4(), payment_type=payment_type, direction=direction, amount=Decimal(amount),
        period_year=year, period_month=month, lease_agreement_id=None, tenant_profile_id=None, owner_profile_id=OWNER,
        status=status, reversed_by_id=reversed_by, reverses_id=reverses, value_date=date.fromisoformat(value_date),
        booked_at=booked_at)


def _storno(original, *, booked_at):
    """The Storno row of a payment, as the repository returns it beside the original (which it marks as reversed)."""
    storno = _row(original.payment_type, str(original.amount), original.value_date.isoformat(),
                  (original.period_year, original.period_month), direction='OUT' if original.direction == 'IN' else 'IN',
                  booked_at=booked_at, reverses=original.id)
    original.reversed_by_id = storno.id
    return storno


def _p(rows, payment_type=HV, previous=Y, period=YEAR_2026):
    return PaymentService.net_received_in_period(rows, payment_type, *period, previous)


def _credited_by_y(rows, payment_type=HV, previous=Y):
    """What the finalized year froze of these payments: the old rule applied to what existed at its finalization."""
    from app.engine.payment_transition import credited_before
    return credited_before(rows, payment_type, previous)


def _received(rows, first, last):
    """What the bank statement shows: booked, not reversed, not a reversal payments with a value date in [first, last]."""
    return sum((row.amount if row.direction == 'IN' else -row.amount for row in rows
                if row.status == 'booked' and row.reversed_by_id is None and row.reverses_id is None
                and first <= row.value_date <= last), Decimal('0.00'))


# A payment is (amount, type, direction, value date, (assigned year, month) or None, booked after the finalization).
# (payments, what Y credited by the assigned month, what P credits), by hand. Y + P is what the bank received in both
# years, the one thing the two statements together must show.
ONCE = {
    'december-paid-in-january': ([('600.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '600.00', '0.00'),
    'january-paid-in-december': ([('600.00', HV, 'IN', '2025-12-28', (2026, 1), False)], '0.00', '600.00'),
    'year-without-month-paid-in-february': ([('1200.00', HV, 'IN', '2026-02-01', (2025, None), False)], '1200.00', '0.00'),
    'year-without-month-paid-in-december': ([('1200.00', HV, 'IN', '2025-12-30', (2026, None), False)], '0.00', '1200.00'),
    'without-assignment': ([('600.00', HV, 'IN', '2025-12-31', None, False),
                            ('700.00', HV, 'IN', '2026-01-01', None, False)], '600.00', '700.00'),
    'assigned-month-in-the-year-itself': ([('500.00', HV, 'IN', '2026-03-01', (2026, 3), False)], '0.00', '500.00'),
    'refund-of-december-after-the-year-end': ([('600.00', HV, 'IN', '2025-03-05', (2025, 3), False),
                                               ('100.00', HV, 'OUT', '2026-01-10', (2025, 12), False)], '500.00', '0.00'),
    'refund-of-january-before-the-year-end': ([('600.00', HV, 'IN', '2026-01-05', (2026, 1), False),
                                               ('100.00', HV, 'OUT', '2025-12-28', (2026, 1), False)], '0.00', '500.00'),
    'partial-payments-either-side-of-the-year-end': ([('400.00', HV, 'IN', '2025-12-30', (2025, 12), False),
                                                      ('200.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '600.00', '0.00'),
    'december-booked-after-the-finalization': ([('600.00', HV, 'IN', '2026-01-05', (2025, 12), True)], '0.00', '600.00'),
    'reserve-share-of-december-paid-in-january': ([('1000.00', RN, 'IN', '2026-01-05', (2025, 12), False)], '1000.00', '0.00'),
    'reserve-share-of-january-paid-in-december': ([('1000.00', RN, 'IN', '2025-12-28', (2026, 1), False)], '0.00', '1000.00'),
    'levy-payment-of-december-paid-in-january': ([('800.00', LEVY, 'IN', '2026-01-15', (2025, 12), False)], '800.00', '0.00'),
    'levy-payment-of-january-paid-in-december': ([('800.00', LEVY, 'IN', '2025-12-28', (2026, 1), False)], '0.00', '800.00'),
    'levy-payment-of-a-year-without-month': ([('800.00', LEVY, 'IN', '2025-12-30', (2026, None), False)], '0.00', '800.00'),
}


def _rows(payments):
    return [_row(payment_type, amount, value_date, assigned, direction=direction,
                 booked_at=AFTER if late else BEFORE) for amount, payment_type, direction, value_date, assigned, late in payments]


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(ONCE))
def test_each_payment_around_the_year_end_counts_once_across_a_year_counted_by_the_assigned_month(case):
    payments, credited, paid = ONCE[case]
    rows = _rows(payments)
    payment_type = payments[0][1]
    assert _p(rows, payment_type) == Decimal(paid)
    # The old rule, applied to what existed at the finalization, is what the finalized year froze.
    assert _credited_by_y(rows, payment_type) == Decimal(credited)
    assert Decimal(credited) + Decimal(paid) == _received(rows, date(2025, 1, 1), date(2026, 12, 31))


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(ONCE))
def test_a_year_counted_by_value_date_or_no_year_before_leaves_the_period_as_it_is(case):
    payments, _, _ = ONCE[case]
    rows = _rows(payments)
    payment_type = payments[0][1]
    # Without a previous statement the period counts by value date alone: what it received, whatever it is assigned to.
    assert _p(rows, payment_type, previous=None) == _received(rows, *YEAR_2026)


# Payments the transition does not touch: (payments, P). The same figure as by value date alone.
UNTOUCHED = {
    'received-before-the-finalized-year': ([('600.00', HV, 'IN', '2024-12-31', (2025, 1), False)], '0.00'),
    'received-two-years-ahead-of-its-month': ([('600.00', HV, 'IN', '2024-12-30', (2026, 1), False)], '0.00'),
    'received-after-the-period': ([('600.00', HV, 'IN', '2027-01-05', (2026, 12), False)], '0.00'),
    'received-in-the-period-for-a-month-of-the-period': ([('600.00', HV, 'IN', '2026-06-05', (2026, 6), False)], '600.00'),
    'received-in-the-period-for-a-year-before-the-finalized-one': ([('600.00', HV, 'IN', '2026-06-05', (2024, 12), True)], '600.00'),
    'another-type': ([('600.00', RN, 'IN', '2026-01-05', (2025, 12), False)], '0.00'),
}


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(UNTOUCHED))
def test_a_payment_outside_the_year_end_is_counted_as_by_value_date_alone(case):
    payments, paid = UNTOUCHED[case]
    rows = _rows(payments)
    assert _p(rows) == _p(rows, previous=None) == Decimal(paid)


@pytest.mark.no_db
def test_a_payment_that_is_no_payment_credits_nothing_in_either_year():
    storno = uuid.uuid4()
    rows = [_row(HV, '600.00', '2026-01-05', (2025, 12), status='draft', booked_at=None),
            _row(HV, '600.00', '2026-01-06', (2025, 12), reversed_by=storno),
            _row(HV, '600.00', '2026-01-07', (2025, 12), direction='OUT', reverses=uuid.uuid4()),
            _row(HV, '600.00', '2025-12-28', (2026, 1), status='draft', booked_at=None),
            _row(HV, '600.00', '2025-12-29', (2026, 1), reversed_by=storno)]
    assert _p(rows) == Decimal('0.00')


@pytest.mark.no_db
def test_a_payment_caught_up_once_is_not_caught_up_again_by_the_following_year():
    caught_up = _row(HV, '600.00', '2025-12-28', (2026, 1))
    # 2026 caught it up; the next year is a year of the new rule, whose previous statement is 2026 itself.
    assert _p([caught_up]) == Decimal('600.00')
    assert _p([caught_up], previous=None, period=(date(2027, 1, 1), date(2027, 12, 31))) == Decimal('0.00')


# A fiscal year from July: Y = 01.07.2025 to 30.06.2026 credited a payment of the year 2026 without a month by the
# months it covers (January to June, 6/12), the statement after it covers the other months.
FISCAL_Y = PreviousStatement(date(2025, 7, 1), date(2026, 6, 30), datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc), 'm4.11.0')
FISCAL_P = (date(2026, 7, 1), date(2027, 6, 30))


@pytest.mark.no_db
@pytest.mark.parametrize('payment,credited,paid', [
    # 1.200,00 for the year 2026 received on 01.02.2026: Y credited 600,00 (January to June), P catches up the other 600,00.
    (('1200.00', HV, 'IN', '2026-02-01', (2026, None), False), '600.00', '600.00'),
    # The same payment received on 01.08.2026: P counts it whole by its value date, less the 600,00 of Y.
    (('1200.00', HV, 'IN', '2026-08-01', (2026, None), False), '600.00', '600.00'),
    # June 2026 Hausgeld 100,00 received on 03.07.2026: Y credited it, P leaves it out.
    (('100.00', HV, 'IN', '2026-07-03', (2026, 6), False), '100.00', '0.00'),
    # July 2026 Hausgeld 100,00 received on 28.06.2026: nobody counted it, P catches it up.
    (('100.00', HV, 'IN', '2026-06-28', (2026, 7), False), '0.00', '100.00'),
    # A levy payment of the year 2026 without a month counts whole in every statement whose years contain 2026, so Y
    # credited all of it and P must add nothing of what Y already credited, in the year of Y and in its own.
    (('800.00', LEVY, 'IN', '2026-02-01', (2026, None), False), '800.00', '0.00'),
    (('800.00', LEVY, 'IN', '2026-08-01', (2026, None), False), '800.00', '0.00'),
])
def test_a_year_that_does_not_end_with_december_splits_a_payment_without_a_month_by_the_months_it_covered(
        payment, credited, paid):
    amount, payment_type, direction, value_date, assigned, _ = payment
    rows = [_row(payment_type, amount, value_date, assigned, direction=direction)]
    assert _p(rows, payment_type, FISCAL_Y, FISCAL_P) == Decimal(paid)
    assert _credited_by_y(rows, payment_type, FISCAL_Y) == Decimal(credited)
    assert Decimal(credited) + Decimal(paid) == Decimal(amount)


@pytest.mark.no_db
@pytest.mark.parametrize('payment,credited,paid', [
    # Y of m4.9.0 had no levy block: it credited no levy payment, so none is left out of P and one assigned to a month of P
    # that was received in Y is caught up whole; Hausgeld and reserve shares follow the rule as for m4.11.0.
    (('800.00', LEVY, 'IN', '2026-01-15', (2025, 12), False), '0.00', '800.00'),
    (('800.00', LEVY, 'IN', '2025-12-28', (2026, 1), False), '0.00', '800.00'),
    (('600.00', HV, 'IN', '2026-01-05', (2025, 12), False), '600.00', '0.00'),
    (('1000.00', RN, 'IN', '2025-12-28', (2026, 1), False), '0.00', '1000.00'),
])
def test_a_year_before_the_levy_block_credited_no_levy_payment_and_the_rule_holds_for_the_rest(payment, credited, paid):
    amount, payment_type, direction, value_date, assigned, _ = payment
    row = _row(payment_type, amount, value_date, assigned, direction=direction)
    previous = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.9.0')
    assert previous.by_assigned_month
    assert _p([row], payment_type, previous) == Decimal(paid)
    assert _credited_by_y([row], payment_type, previous) == Decimal(credited)


@pytest.mark.no_db
@pytest.mark.parametrize('version,expected', [
    (None, 'unknown'), ('', 'unknown'), ('m3.6.0 beta', 'unknown'), ('m4.3.0', 'unknown'), ('m4.3.9', 'unknown'),
    ('m4.4.0', 'assigned month'), ('m4.11.0', 'assigned month'), ('m4.11', 'assigned month'),
    ('m4.12.0', 'value date'), ('m4.12', 'value date'), ('m4.16.0', 'value date'), ('m5.0.0', 'value date'),
])
def test_the_previous_statement_tells_its_basis_from_the_frozen_engine_version(version, expected):
    previous = PreviousStatement(date(2025, 1, 1), date(2025, 12, 31), FINALIZED, version)
    assert ('value date' if previous.by_value_date else 'assigned month' if previous.by_assigned_month else 'unknown') == expected


@pytest.mark.no_db
def test_the_pdf_names_the_year_before_in_a_sentence_that_holds_whenever_the_statement_froze_it():
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    owner_id = uuid.UUID(int=1)
    line = SimpleNamespace(addressee_owner_profile_id=owner_id, line_type='OWNER_COST_TOTAL',
        label='Summe anteilige Kosten (Ist)', amount=Decimal('4200.00'), sort_order=1)
    # True in every case it is shown: it names what the finalized year had counted and what is caught up of the payments
    # received in its period for later months, and it promises nothing about a payment booked after its finalization.
    sentence = ('Die Abrechnung für den vorherigen Zeitraum 01.01.2025 bis 31.12.2025 zählte Zahlungen nach dem zugeordneten '
                'Monat: Was sie bereits berücksichtigt hat, zählt hier nicht erneut; in ihrem Zeitraum eingegangene Zahlungen '
                'für spätere Monate werden hier einmalig nachgeholt, soweit sie nicht schon berücksichtigt wurden.')
    for inputs, shown in (({}, False),
                          ({'payment_transition': {'previous_period': {'start': '2025-01-01', 'end': '2025-12-31'}}}, True)):
        payload = {'run_type': 'WEG_JAHRESABRECHNUNG', 'engine_version': 'm4.16.0', 'inputs': inputs,
            'period': {'start': '2026-01-01', 'end': '2026-12-31'},
            'result': {'owners': [{'owner_profile_id': str(owner_id), 'owner_cost_total': '4200.00',
                'abrechnungsspitze': '0.00', 'plan_soll': '7800.00', 'paid': '7800.00', 'account_balance': '0.00',
                'payment_amount': '0.00'}]}}
        run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version='m4.16.0',
            period_start=date(2026, 1, 1), period_end=date(2026, 12, 31))
        assert (sentence in build_weg_jahresabrechnung_html(run, [line])) == shown


# What existed at the finalization decides what the finalized year credited (review round 1, finding 1).
@pytest.mark.no_db
@pytest.mark.parametrize('rebooked_for', [(2026, 1), (2025, 12)])
def test_a_payment_reversed_and_booked_again_after_the_finalization_counts_once_across_both_years(rebooked_for):
    # 600,00 for December 2025, received on 05.01.2026 and booked before Y was finalized: Y froze 600,00. Afterwards the
    # payment is reversed and booked again with the same value date, for January 2026 or for December again. The bank
    # received the 600,00 once: Y froze it, so P credits 0,00. The Storno does not undo what Y credited, and the new
    # booking is a payment Y never saw, so the 600,00 of the new booking are the 600,00 Y credited.
    original = _row(HV, '600.00', '2026-01-05', (2025, 12))
    rows = [original, _storno(original, booked_at=AFTER), _row(HV, '600.00', '2026-01-05', rebooked_for, booked_at=AFTER)]
    assert _received(rows, *YEAR_2026) == Decimal('600.00')
    assert _p(rows) == Decimal('0.00')
    assert _credited_by_y(rows) + _p(rows) == Decimal('600.00')


@pytest.mark.no_db
def test_a_payment_reversed_after_the_finalization_is_taken_back_in_the_next_year():
    # Y froze the 600,00 of a booking that was reversed afterwards and not booked again: the bank received nothing. Y
    # keeps its figure (a statement is never changed), so P takes the 600,00 back and both years together show 0,00.
    original = _row(HV, '600.00', '2026-01-05', (2025, 12))
    rows = [original, _storno(original, booked_at=AFTER)]
    assert _received(rows, date(2025, 1, 1), date(2026, 12, 31)) == Decimal('0.00')
    assert _p(rows) == Decimal('-600.00')
    assert _credited_by_y(rows) == Decimal('600.00')


@pytest.mark.no_db
def test_a_payment_reversed_before_the_finalization_was_never_credited():
    original = _row(HV, '600.00', '2026-01-05', (2025, 12))
    rows = [original, _storno(original, booked_at=BETWEEN)]
    assert _p(rows) == Decimal('0.00')
    assert _credited_by_y(rows) == Decimal('0.00')


# A payment received in the finalized year that the finalized year credited and that is reversed afterwards (review round 2).
# Hand figures from the bank statement: the payment is received on 15.12.2025 for December 2025 and booked before 2025 is
# finalized, so Y froze it (600,00 Hausgeld, 1.000,00 reserve share, 800,00 levy payment). After the finalization it is
# reversed. The bank received the amount once, if it is booked again, and not at all, if it is not: Y + P must say so.
RECEIVED_IN_Y = {HV: '600.00', RN: '1000.00', LEVY: '800.00'}


@pytest.mark.no_db
@pytest.mark.parametrize('rebooked_for', [(2026, 1), (2026, 8), (2025, 12), (2025, 11), (2025, None)])
@pytest.mark.parametrize('payment_type', list(RECEIVED_IN_Y))
def test_a_payment_of_the_finalized_year_reversed_and_booked_again_counts_once_across_both_years(
        payment_type, rebooked_for):
    # Y froze the amount for December 2025; the new booking, for whichever month, has the same value date and is a payment
    # Y never saw, so P catches it up, and what Y froze of the reversed booking is taken back: the amount once, Y's credit
    # and P's 0,00.
    amount = RECEIVED_IN_Y[payment_type]
    original = _row(payment_type, amount, '2025-12-15', (2025, 12))
    rows = [original, _storno(original, booked_at=AFTER), _row(payment_type, amount, '2025-12-15', rebooked_for, booked_at=AFTER)]
    assert _received(rows, date(2025, 1, 1), date(2026, 12, 31)) == Decimal(amount)
    assert _credited_by_y(rows, payment_type) == Decimal(amount)
    assert _p(rows, payment_type) == Decimal('0.00')


@pytest.mark.no_db
@pytest.mark.parametrize('assigned', [(2025, 11), (2025, 12), (2025, None), (2026, 1), (2026, 8), (2024, 12), None])
@pytest.mark.parametrize('payment_type', list(RECEIVED_IN_Y))
def test_a_payment_received_in_the_finalized_year_and_booked_after_its_finalization_is_caught_up_whatever_its_month(
        payment_type, assigned):
    # Received on 20.11.2025 and booked only after 2025 was finalized: Y never saw it and credited nothing of it, so the
    # bank's amount is P's, once, and the statement after P (by value date) never sees a payment received in 2025.
    amount = RECEIVED_IN_Y[payment_type]
    rows = [_row(payment_type, amount, '2025-11-20', assigned, booked_at=AFTER)]
    assert _received(rows, date(2025, 1, 1), date(2026, 12, 31)) == Decimal(amount)
    assert _credited_by_y(rows, payment_type) == Decimal('0.00')
    assert _p(rows, payment_type) == Decimal(amount)
    assert PaymentService.net_received_in_period(rows, payment_type, date(2027, 1, 1), date(2027, 12, 31)) == Decimal('0.00')


@pytest.mark.no_db
def test_a_refund_received_in_the_finalized_year_and_booked_after_its_finalization_is_caught_up_with_the_right_sign():
    # 600,00 received on 05.03.2025 (Y froze 600,00) and 100,00 paid back on 20.11.2025, booked after the finalization: the
    # bank statement shows 500,00 over both years, so P credits -100,00.
    rows = [_row(HV, '600.00', '2025-03-05', (2025, 3)), _row(HV, '100.00', '2025-11-20', (2025, 11), direction='OUT', booked_at=AFTER)]
    assert _received(rows, date(2025, 1, 1), date(2026, 12, 31)) == Decimal('500.00')
    assert _credited_by_y(rows) == Decimal('600.00')
    assert _p(rows) == Decimal('-100.00')


@pytest.mark.no_db
@pytest.mark.parametrize('payment_type', list(RECEIVED_IN_Y))
def test_a_payment_of_the_finalized_year_reversed_and_not_booked_again_is_taken_back_in_the_next_year(payment_type):
    amount = RECEIVED_IN_Y[payment_type]
    original = _row(payment_type, amount, '2025-12-15', (2025, 12))
    rows = [original, _storno(original, booked_at=AFTER)]
    assert _received(rows, date(2025, 1, 1), date(2026, 12, 31)) == Decimal('0.00')
    assert _credited_by_y(rows, payment_type) == Decimal(amount)
    assert _p(rows, payment_type) == -Decimal(amount)


@pytest.mark.no_db
def test_a_refund_of_the_finalized_year_reversed_afterwards_is_taken_back_with_the_right_sign():
    # 600,00 received on 05.03.2025 and 100,00 paid back on 20.12.2025, both for their month: Y froze 500,00. The refund is
    # reversed afterwards, so the bank statement shows 600,00 in the end and P credits the 100,00 that Y deducted.
    paid, refund = _row(HV, '600.00', '2025-03-05', (2025, 3)), _row(HV, '100.00', '2025-12-20', (2025, 12), direction='OUT')
    rows = [paid, refund, _storno(refund, booked_at=AFTER)]
    assert _received(rows, date(2025, 1, 1), date(2026, 12, 31)) == Decimal('600.00')
    assert _credited_by_y(rows) == Decimal('500.00')
    assert _p(rows) == Decimal('100.00')


@pytest.mark.no_db
@pytest.mark.parametrize('assigned,booked_at', [
    ((2026, 1), AFTER),     # Y credited nothing of a payment for January 2026, so there is nothing to take back.
    ((2025, 12), BETWEEN),  # reversed before the finalization: Y never credited it.
    ((2025, 12), AFTER),    # the case above, as a control: Y did credit it.
])
def test_only_what_the_finalized_year_credited_of_a_reversed_payment_is_taken_back(assigned, booked_at):
    original = _row(HV, '600.00', '2025-12-28', assigned)
    rows = [original, _storno(original, booked_at=booked_at)]
    credited = Decimal('600.00') if (assigned, booked_at) == ((2025, 12), AFTER) else Decimal('0.00')
    assert _credited_by_y(rows) == credited
    assert _p(rows) == -credited


@pytest.mark.no_db
def test_a_payer_whose_payment_of_the_finalized_year_was_booked_after_its_finalization_belongs_to_the_statement():
    # Received on 20.11.2025 for November 2025 and booked after 2025 was finalized: P catches it up.
    late = _row(HV, '600.00', '2025-11-20', (2025, 11), booked_at=AFTER)
    assert has_payments_to_settle([late], *YEAR_2026, Y) is True
    # The same payment booked before the finalization was credited by Y and leaves nothing to settle.
    assert has_payments_to_settle([_row(HV, '600.00', '2025-11-20', (2025, 11))], *YEAR_2026, Y) is False


@pytest.mark.no_db
def test_a_payer_whose_payment_of_the_finalized_year_was_reversed_afterwards_stays_on_the_statement():
    original = _row(HV, '600.00', '2025-12-15', (2025, 12))
    assert has_payments_to_settle([original, _storno(original, booked_at=AFTER)], *YEAR_2026, Y) is True
    reversed_early = _row(HV, '600.00', '2025-12-15', (2025, 12))
    assert has_payments_to_settle([reversed_early, _storno(reversed_early, booked_at=BETWEEN)], *YEAR_2026, Y) is False


# A month cut by the year end is rounded once for all its payments, as the finalized year froze it (finding 2).
# Y = 15.03.2025 to 14.03.2026 cuts March 2026 after 14 of its 31 days.
CUT_Y = PreviousStatement(date(2025, 3, 15), date(2026, 3, 14), FINALIZED, 'm4.11.0')
CUT_P = (date(2026, 3, 15), date(2027, 3, 14))


@pytest.mark.no_db
@pytest.mark.parametrize('received', [('2026-03-05', '2026-03-06'), ('2026-03-05', '2026-03-20'), ('2026-03-20', '2026-03-21')])
def test_a_month_cut_by_the_year_end_is_rounded_once_for_all_its_payments_as_the_finalized_year_froze_it(received):
    # Two payments of 100,01 for March 2026 make a bucket of 200,02. Y credits 14/31 of it, rounded once: 90,33
    # (rounding each payment gives 2 x 45,16 = 90,32). The 200,02 received are Y's 90,33 and P's 109,69, not 200,03.
    rows = [_row(HV, '100.01', day, (2026, 3)) for day in received]
    assert _p(rows, previous=CUT_Y, period=CUT_P) == Decimal('109.69')
    assert _credited_by_y(rows, previous=CUT_Y) == Decimal('90.33')


# A payment received in the finalized year is caught up whatever later month it is assigned to (finding 3).
FIRST_HALF = (date(2026, 1, 1), date(2026, 6, 30))


@pytest.mark.no_db
@pytest.mark.parametrize('assigned', [(2026, 7), (2026, 8), (2027, 1), (2027, None)])
def test_a_payment_received_in_the_finalized_year_is_caught_up_whatever_later_month_it_is_assigned_to(assigned):
    # P is the first half of 2026. Y credited nothing of a payment for August 2026, and the statement after P (July to
    # December 2026, by value date like every statement from now on) never sees a payment received in 2025: 600,00 once.
    rows = [_row(HV, '600.00', '2025-12-28', assigned)]
    assert _p(rows, period=FIRST_HALF) == Decimal('600.00')
    assert _credited_by_y(rows) == Decimal('0.00')
    assert PaymentService.net_received_in_period(rows, HV, date(2026, 7, 1), date(2026, 12, 31)) == Decimal('0.00')


# The bank statement is the measure: what Y credited and what P credits add up to what was received, to the cent.
BASES = {
    'calendar-year': (PreviousStatement(date(2025, 1, 1), date(2025, 12, 31), FINALIZED, 'm4.11.0'), (date(2026, 1, 1), date(2026, 12, 31))),
    'year-cut-inside-a-month': (CUT_Y, CUT_P),
    'fiscal-year-from-july': (PreviousStatement(date(2025, 7, 1), date(2026, 6, 30), FINALIZED, 'm4.11.0'), (date(2026, 7, 1), date(2027, 6, 30))),
}


def _random_payments(previous, period, payment_type, seed):
    """Payments received in both years for months wholly inside them: some booked after the finalization of Y, some
    reversed (before or after it, the Storno row beside the original) and some of those booked again.

    Every kind has an outcome the rule defines, in either year and for any month: a payment of Y that Y never saw, booked
    only after its finalization, is caught up whole by P, and a credit of Y of a payment reversed afterwards is taken back.
    """
    chance = random.Random(seed)
    first, last = previous.period_start, period[1]
    months = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        start = date(year, month, 1)
        end = (date(year + month // 12, month % 12 + 1, 1)) - timedelta(days=1)
        if first <= start and end <= last:
            months.append((year, month))
        year, month = year + month // 12, month % 12 + 1
    years = [y for y in range(first.year, last.year + 1) if first <= date(y, 1, 1) and date(y, 12, 31) <= last]
    assignments = months + [(y, None) for y in years]
    rows = []
    for _ in range(60):
        value_date = first + timedelta(days=chance.randrange((last - first).days + 1))
        late = chance.random() < 0.2
        direction = 'OUT' if chance.random() < 0.15 else 'IN'
        amount = f'{chance.randrange(100, 200000) / 100:.2f}'
        row = _row(payment_type, amount, value_date.isoformat(), chance.choice(assignments), direction=direction,
                   booked_at=AFTER if late else BEFORE)
        rows.append(row)
        if not late and chance.random() < 0.25:
            reversed_at = chance.choice([BETWEEN, AFTER])
            rows.append(_storno(row, booked_at=reversed_at))
            if chance.random() < 0.6:
                rows.append(_row(payment_type, amount, value_date.isoformat(), chance.choice(assignments),
                                 direction=direction, booked_at=reversed_at))
    return rows


def _kinds(rows, previous):
    """What the generated payments cover, so that the property cannot pass over a kind without noticing."""
    kinds = set()
    for row in (r for r in rows if r.reverses_id is None):
        year = 'old' if row.value_date <= previous.period_end else 'new'
        if row.reversed_by_id is not None:
            storno = next(r for r in rows if r.reverses_id == row.id)
            kinds.add(f'{year}-reversed-{"after" if storno.booked_at > FINALIZED else "before"}')
        elif row.booked_at > FINALIZED:
            kinds.add(f'{year}-booked-after')
            if year == 'old':
                month = date(row.period_year, row.period_month or 1, 1)
                kinds.add('old-booked-after-for-a-month-after-y' if month > previous.period_end else 'old-booked-after-for-a-month-of-y')
    return kinds


@pytest.mark.no_db
@pytest.mark.parametrize('payment_type', [HV, RN, LEVY])
@pytest.mark.parametrize('base', list(BASES))
def test_both_years_add_up_to_what_the_bank_received_to_the_cent(base, payment_type):
    previous, period = BASES[base]
    kinds = set()
    for seed in range(8):
        rows = _random_payments(previous, period, payment_type, seed)
        kinds |= _kinds(rows, previous)
        received = _received(rows, previous.period_start, period[1])
        assert _credited_by_y(rows, payment_type, previous) + _p(rows, payment_type, previous, period) == received, seed
    # A payment received in Y is reversed after the finalization, and one is booked after it, as well as one of P.
    assert kinds >= {'old-reversed-after', 'old-reversed-before', 'old-booked-after', 'new-reversed-after',
                     'new-reversed-before', 'new-booked-after', 'old-booked-after-for-a-month-of-y',
                     'old-booked-after-for-a-month-after-y'}


# What the finalized year froze is compared with what is derived from the payments (finding 4).
def _service(rows):
    async def list_for_owner(owner_profile_id, *, property_id=None):
        return rows
    service = PaymentService.__new__(PaymentService)
    service._repo = SimpleNamespace(list_for_owner=list_for_owner)
    return service


def _frozen(paid, *, levy=None, plan_soll='12000.00', listed=True, rows=None):
    """The finalized year of the fixtures with the figures its payload froze for the owner.

    With the `rows` its payments are over, its ledger booked the split that the split rule gives over what the year holds (the
    one a later statement needs to read the parts of its reserve shares, #1119): what these tests look at is the credit, the
    readability of an assigned-month year is the business of the guard rows."""
    statement = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0',
        paid={OWNER: Decimal(paid)} if listed else {}, plan_soll={OWNER: Decimal(plan_soll)},
        levy_paid={OWNER: Decimal(levy)} if levy else {})
    if rows is None:
        return statement
    from dataclasses import replace

    from app.engine.payment_placement import Ledger, Placement
    from app.engine.payment_record import reproduce_record, unreproduced_fields

    reader = Placement(rows, [statement], (Y.period_start, Y.period_end), None, reproduce=reproduce_record,
                       unreproduced=unreproduced_fields)
    rule = reader._split_rule(statement, OWNER, [(*item, None) for item in reader._derived(statement)])
    return replace(statement, ledger=Ledger(split={OWNER: sum(rule[1].values(), Decimal('0.00'))}))


def _record(rows, previous, *, plan_soll=None, in_full=False):
    """The payment record of the owner's statement 2026 (`app.engine.payment_record`), as the repository builds it."""
    return build_payment_record(rows, *YEAR_2026, statements=[] if previous is None else [previous], previous=previous,
                                plan_soll={} if plan_soll is None else {OWNER: plan_soll}, unit_owners={OWNER: not in_full})


def has_payments_to_settle(rows, start, end, previous, *, in_full=False):
    """Whether the statement names the owner as a payer: the roster of a statement reads the payers of the record."""
    assert (start, end) == YEAR_2026
    return OWNER in _record(rows, previous, in_full=in_full).payers


def _hausgeld(rows, previous):
    return _record(rows, previous, plan_soll=Decimal('12000.00')).paid(OWNER)


def _levy(rows, previous):
    return _record(rows, previous).levy(OWNER)


def _refused(call, *args):
    """The 422 a record that cannot be placed answers with (`app.engine.payment_refusals`)."""
    with pytest.raises(RecordRefusal) as refusal:
        call(*args)
    return refusal.value.statement, refusal_detail(refusal.value)


@pytest.mark.no_db
def test_a_derivation_that_reproduces_what_the_finalized_year_froze_goes_through():
    december = [_row(HV, '600.00', '2026-01-05', (2025, 12))]
    assert _hausgeld(december, _frozen('600.00')) == Decimal('0.00')
    reserve = [_row(RN, '1000.00', '2026-01-05', (2025, 12))]
    assert _hausgeld(reserve, _frozen('1000.00')) == Decimal('0.00')
    assert _levy([_row(LEVY, '800.00', '2026-01-15', (2025, 12))], _frozen('0.00', levy='800.00')) == Decimal('0.00')
    # A payment booked after the finalization is not part of what it froze.
    late = [_row(HV, '600.00', '2026-01-05', (2025, 12), booked_at=AFTER)]
    assert _hausgeld(late, _frozen('0.00')) == Decimal('600.00')
    # Nor is one received in 2025 and booked after it: it is no mismatch, and the new year catches it up.
    assert _hausgeld([_row(HV, '600.00', '2025-11-20', (2025, 11), booked_at=AFTER)], _frozen('0.00')) == Decimal('600.00')


@pytest.mark.no_db
@pytest.mark.parametrize('rows,paid', [
    # The year froze 500,00 of Hausgeld; the booked payments make 600,00.
    ([_row(HV, '600.00', '2026-01-05', (2025, 12))], '500.00'),
    # An engine before a4cae661 counted no separate reserve share: it froze 0,00, the payments make 1.000,00.
    ([_row(RN, '1000.00', '2026-01-05', (2025, 12))], '0.00'),
])
def test_a_finalized_year_that_cannot_be_reproduced_refuses_the_hausgeld_calculation(rows, paid):
    statement, detail = _refused(_hausgeld, rows, _frozen(paid))
    assert statement.period == (date(2025, 1, 1), date(2025, 12, 31))
    assert (detail['code'], detail['field'], detail['owner_profile_id']) == (
        'weg_previous_year_payments_mismatch', 'paid_advances', str(OWNER))
    assert (detail['previous_period_start'], detail['previous_period_end']) == ('2025-01-01', '2025-12-31')
    assert 'Abrechnung 01.01.2025 bis 31.12.2025' in detail['message']
    assert 'korrigieren Sie diese Abrechnung' in detail['message'] and 'berechnen Sie' in detail['message']


@pytest.mark.no_db
def test_a_finalized_year_is_read_only_where_a_payment_it_counts_needs_its_amount():
    # The year froze 600,00 for payments that do not exist: nothing of it is read, so nothing is refused (unknown is not
    # zero, but a payment the year does not count is held at 0,00, and one that it counts is the only one that needs it).
    assert _hausgeld([], _frozen('600.00')) == Decimal('0.00')
    # A payment of 2026 for which the year holds nothing: its amount is not read either.
    assert _hausgeld([_row(HV, '700.00', '2026-03-05', (2026, 3))], _frozen('500.00')) == Decimal('700.00')


@pytest.mark.no_db
@pytest.mark.parametrize('levy', [None, '500.00'])
def test_a_finalized_year_whose_levy_payments_cannot_be_reproduced_refuses_the_calculation(levy):
    _, detail = _refused(_levy, [_row(LEVY, '800.00', '2026-01-15', (2025, 12))], _frozen('0.00', levy=levy))
    assert (detail['code'], detail['field']) == ('weg_previous_year_payments_mismatch', 'levy_paid')
    assert 'korrigieren Sie diese Abrechnung' in detail['message']


@pytest.mark.no_db
def test_an_owner_the_finalized_year_did_not_list_had_nothing_credited_and_nothing_is_left_out():
    # The year froze no figure for the owner, so it credited him nothing: the December payment received in January counts
    # in P, and a payment received in 2025 for January 2026 is caught up as for every other owner.
    rows = [_row(HV, '600.00', '2026-01-05', (2025, 12)), _row(HV, '700.00', '2025-12-28', (2026, 1))]
    assert _hausgeld(rows, _frozen('0.00', listed=False)) == Decimal('1300.00')


# A payer whose payments the transition leaves out has nothing to settle and is not named (finding 5).
@pytest.mark.no_db
@pytest.mark.parametrize('rows,settles', [
    # December 2025 received on 05.01.2026 and credited by Y: nothing is left.
    ([_row(HV, '600.00', '2026-01-05', (2025, 12))], False),
    # A payment Y never saw, booked after its finalization, counts in P.
    ([_row(HV, '600.00', '2026-01-05', (2025, 12), booked_at=AFTER)], True),
    # January 2026 received on 28.12.2025 is caught up.
    ([_row(HV, '600.00', '2025-12-28', (2026, 1))], True),
    ([_row(HV, '600.00', '2026-06-05', (2026, 6))], True),
    ([_row(RN, '600.00', '2026-01-05', (2025, 12))], False),
    ([_row(LEVY, '600.00', '2026-01-05', (2025, 12))], False),
])
def test_a_payer_has_something_to_settle_only_if_a_payment_survives_the_transition(rows, settles):
    assert has_payments_to_settle(rows, *YEAR_2026, Y) is settles


@pytest.mark.no_db
def test_a_payer_whose_payment_was_reversed_after_the_finalization_is_taken_back_and_stays_on_the_statement():
    original = _row(HV, '600.00', '2026-01-05', (2025, 12))
    assert has_payments_to_settle([original, _storno(original, booked_at=AFTER)], *YEAR_2026, Y) is True
    # Reversed before the finalization it never counted anywhere.
    reversed_early = _row(HV, '600.00', '2026-01-05', (2025, 12))
    assert has_payments_to_settle([reversed_early, _storno(reversed_early, booked_at=BETWEEN)], *YEAR_2026, Y) is False


@pytest.mark.no_db
def test_the_month_rule_of_the_finalized_year_is_the_one_of_the_owner_account():
    # The engines up to m4.11.0 selected a payment by `PaymentService._scope_payments_to_period`; the transition reads
    # the same rule where the repository cannot call the service.
    from app.engine.payment_transition import assigned_to_period
    for (start, end), year, month, value_date in product(
            [(date(2025, 1, 1), date(2025, 12, 31)), (date(2025, 3, 15), date(2026, 3, 14)), (date(2025, 7, 1), date(2026, 6, 30))],
            [None, 2024, 2025, 2026, 2027], [None, *range(1, 13)],
            ['2024-12-31', '2025-06-01', '2026-03-01', '2027-01-01']):
        payment = _row(LEVY, '1.00', value_date, (year, month))
        assert assigned_to_period(payment, start, end) is bool(PaymentService._scope_payments_to_period([payment], start, end))


# ---------------------------------------------------------------------------------------------------------------
# The same, on a property with real payments and a finalized statement of 2025 (the API as the page uses it)
# ---------------------------------------------------------------------------------------------------------------
def freeze_as_assigned_month_engine(run_id, credited, version='m4.11.0'):
    """Rewrite a finalized statement as an engine that counted by the assigned month froze it.

    The test database cannot finalize with an older engine. This is the same frozen statement carrying the version
    and, per owner, the figure that engine credited (worked out by hand in the case); `credited` maps an owner to it.
    A version of None removes the key, as in a payload that never had one.
    """
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute("SELECT snapshot_payload FROM settlement_run WHERE id=%s", (run_id,))
        payload = cursor.fetchone()[0]
        if version is None:
            payload.pop('engine_version')
        else:
            payload['engine_version'] = version
        # An engine before m4.18.0 froze no payment record: the statement after it must read this one as it always did.
        payload['inputs'].pop('payment_record', None)
        for row in payload['inputs']['paid_advances']:
            row['paid_total'] = credited.get(row['owner_profile_id'], row['paid_total'])
        for row in payload['result']['owners']:
            for key in ('paid', 'paid_advances'):
                row[key] = credited.get(row['owner_profile_id'], row[key])
        cursor.execute("UPDATE settlement_run SET engine_version=%s, snapshot_payload=%s WHERE id=%s",
                       (version or 'm4.0.0', Json(payload), run_id))
        assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


async def _finalized_2025(api, w, payments, credited, *, version='m4.11.0'):
    """Book the payments (the ones booked before the finalization), finalize 2025 and freeze it as `version` credited it."""
    for amount, payment_type, direction, value_date, assigned, late in payments:
        if not late:
            await _owner_payment(api, w, w['anna'], amount, payment_type, value_date, direction=direction, assigned=assigned)
    run = await _draft_run(api, w, w['plan'], 2025)
    with legacy_engine():       # the year before the switch: a per-owner statement, then frozen as the older engine froze it
        await _finalize_statement(api, run)
    freeze_as_assigned_month_engine(run, {w['anna']: credited}, version)
    for amount, payment_type, direction, value_date, assigned, late in payments:
        if late:
            await _owner_payment(api, w, w['anna'], amount, payment_type, value_date, direction=direction, assigned=assigned)
    return run


def _frozen_paid(statement, owner):
    rows = [row for row in statement['owner_results'] if row['owner_profile_id'] == owner]
    assert len(rows) == 1, (f"Expected one owner row for {owner} on a statement of {statement['engine_version']}, got {len(rows)}: "
                            "a block statement has none (read it with statement_block)")
    return Decimal(rows[0]['paid'])


# Hausgeld and reserve shares; a reserve share received before the year end waits for a plan reference in the ledger of
# the finalized year, which is the ledger's business and not part of this rule (the levy has its own test below).
DERIVED = {name: case for name, case in ONCE.items()
           if case[0][0][1] in (HV, RN) and name != 'reserve-share-of-january-paid-in-december'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(DERIVED))
async def test_the_derived_paid_hausgeld_counts_each_payment_once_across_a_year_counted_by_the_assigned_month(
        client_a_admin, seed_data, case):
    api = client_a_admin
    payments, credited, paid = DERIVED[case]
    w = await _single_unit_weg(api, seed_data, reserve='0.00')
    run_2025 = await _finalized_2025(api, w, payments, credited)
    run_2026 = await _next_statement_run(api, w)
    # The reserve share is credited only up to the Soll Hausgeld has not paid: 12.000,00 in 2026, so 1.000,00 in full.
    assert await _derived(api, run_2026) == {w['anna']: paid}
    frozen = (await api.get(f'/api/weg-settlements/{run_2025}')).json()
    assert _frozen_paid(frozen, w['anna']) + Decimal(paid) == _received(_rows(payments), date(2025, 1, 1), date(2026, 12, 31))


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('version', ['m4.12.0', 'm4.16.0'])
@pytest.mark.parametrize('case', ['december-paid-in-january', 'january-paid-in-december', 'partial-payments-either-side-of-the-year-end'])
async def test_a_property_whose_previous_year_is_counted_by_value_date_is_computed_as_before(
        client_a_admin, seed_data, case, version):
    api = client_a_admin
    payments, _, _ = ONCE[case]
    w = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, w, payments, '0.00', version=version)
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: format(_received(_rows(payments), *YEAR_2026), '.2f')}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_property_without_a_previous_statement_is_computed_as_before(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-05', assigned=(2025, 12))
    await _owner_payment(api, w, w['anna'], '700.00', HV, '2025-12-28', assigned=(2026, 1))
    # 2025 is only a draft, and another property's finalized statement of an old engine is no predecessor.
    other = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, other, [], '0.00')
    assert await _derived(api, await _next_statement_run(api, w)) == {w['anna']: '600.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('version', ['m4.3.0', None])
async def test_a_previous_year_whose_paid_amounts_cannot_be_told_refuses_the_calculation_where_a_payment_needs_them(
        client_a_admin, seed_data, version):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    # December 2025 received on 05.01.2026: the year before counted it by its assigned month (booked before it was
    # finalized), and so does the new year by its value date; what the year credited of it cannot be told, so it refuses.
    await _finalized_2025(api, w, [('600.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '0.00', version=version)
    run_2026 = await _next_statement_run(api, w)
    response = await api.post(f'/api/weg-settlements/{run_2026}/paid-advances-derived')
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['previous_period_start'], detail['previous_period_end']) == (
        'weg_previous_year_payments_unknown', '2025-01-01', '2025-12-31')
    assert 'Abrechnung 01.01.2025 bis 31.12.2025' in detail['message'] and 'korrigieren' in detail['message']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('version', ['m4.3.0', None])
async def test_a_previous_year_whose_paid_amounts_cannot_be_told_refuses_nothing_where_no_payment_needs_them(
        client_a_admin, seed_data, version):
    # Unknown is not zero, but a payment the year does not count is held at 0,00 there (#1118, U1): nothing of the year is
    # read for a payment of 2026 that no month of 2025 names, so the calculation goes through.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, w, [], '0.00', version=version)
    await _owner_payment(api, w, w['anna'], '700.00', HV, '2026-03-05', assigned=(2026, 3))
    assert await _derived(api, await _next_statement_run(api, w)) == {w['anna']: '700.00'}


@pytest.mark.parametrize('engine', [
    pytest.param('owner-walk', marks=pytest.mark.engine_m4_19),
    pytest.param('blocks', marks=pytest.mark.engine_m4_20),
])
@pytest.mark.asyncio
async def test_a_payer_with_a_caught_up_payment_belongs_to_the_statement_and_the_finalized_year_keeps_its_bytes(
        client_a_admin, seed_data, engine):
    from tests.test_reserve_ledger import pdf_text

    # Anna sold on 31.12.2025 and paid 600,00 for January 2026 on 28.12.2025: Y (assigned month 2026) could not count
    # it, P catches it up for her although she owns nothing in 2026 (Soll 0,00, a credit of 600,00). The PDF of a statement
    # of m4.19.0 names the basis of the year before; a block statement has no PDF yet (409, part F).
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    payments = [('600.00', HV, 'IN', '2025-12-28', (2026, 1), False)]
    run_2025 = await _finalized_2025(api, w, payments, '0.00')
    frozen = (await api.get(f'/api/weg-settlements/{run_2025}')).json()
    frozen_pdf = (await api.get(f'/api/weg-settlements/{run_2025}/pdf')).content
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == sorted([w['anna'], bernd])
    assert await _derived(api, run_2026) == {w['anna']: '600.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, w['anna']) == ('0.00', '600.00', '-600.00')
    assert _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')
    finalized = await _finalize_statement(api, run_2026)
    assert finalized['engine_version'] == ('m4.19.1' if engine == 'owner-walk' else 'm4.20.0')
    assert finalized['payment_transition'] == {'previous_period_start': '2025-01-01', 'previous_period_end': '2025-12-31'}
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_payload->'inputs'->'payment_transition' FROM settlement_run WHERE id=%s", (run_2026,))
        assert cursor.fetchone()[0] == {'previous_period': {'start': '2025-01-01', 'end': '2025-12-31'}}
    if engine == 'owner-walk':
        text = ' '.join(pdf_text((await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content).split())
        assert ('Die Abrechnung für den vorherigen Zeitraum 01.01.2025 bis 31.12.2025 zählte Zahlungen nach dem zugeordneten '
                'Monat') in text
    # The finalized year is as it was: figures, version, digest and PDF.
    reloaded = (await api.get(f'/api/weg-settlements/{run_2025}')).json()
    assert (reloaded['owner_results'], reloaded['engine_version'], reloaded['snapshot_sha256']) == (
        frozen['owner_results'], 'm4.11.0', frozen['snapshot_sha256'])
    assert (await api.get(f'/api/weg-settlements/{run_2025}/pdf')).content == frozen_pdf


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_year_after_the_transition_counts_by_value_date_and_a_correction_of_it_keeps_the_caught_up_payment(
        client_a_admin, seed_data):
    # Hausgeld 600,00 for December 2025 received on 05.01.2026 (Y credited it), 600,00 for January 2026 received on
    # 28.12.2025 (nobody did), 600,00 for January 2027 received on 30.12.2026. By hand: P = 600,00 caught up
    # + 600,00 received in 2026 = 1.200,00; 2027 = 0,00; the three together are the 1.800,00 received.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    payments = [('600.00', HV, 'IN', '2026-01-05', (2025, 12), False), ('600.00', HV, 'IN', '2025-12-28', (2026, 1), False),
                ('600.00', HV, 'IN', '2026-12-30', (2027, 1), False)]
    await _finalized_2025(api, w, payments, '600.00')
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: '1200.00'}
    await _finalize_statement(api, run_2026)
    # Counted by value date from 2026 on: nothing of 2026's payments or of the one it caught up is counted again.
    assert await _derived(api, await _next_statement_run(api, w, year=2027)) == {w['anna']: '0.00'}
    correction = await api.post(f'/api/settlements/{run_2026}/correction')
    assert correction.status_code == 201, correction.text
    assert await _derived(api, correction.json()['id']) == {w['anna']: '1200.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_statements_credits_stop_counting_when_its_correction_is_finalized(client_a_admin, seed_data):
    # While the correction of 2025 is a draft, the finalized 2025 stands and with it what it froze: the statement of 2026
    # carries the payments over (700,00 caught up, 600,00 left out; #1067, the standing statement). Once the correction is
    # finalized, 2025 is superseded and with it what it froze, and the placement decides (#1118): the payment of 700,00
    # received on 28.12.2025 for January 2026 was left to a later period by the root of 2025 (assigned month), so it is
    # carried by 2026, not counted by the correction of 2025; the 600,00 received in 2026 (credited by the root, held by
    # nobody now) are counted by 2026 by value date. 2026 shows 1.300,00 = all that was received, 2025' shows nothing of it:
    # before, the 700,00 were credited by no statement.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    payments = [('600.00', HV, 'IN', '2026-01-05', (2025, 12), False), ('700.00', HV, 'IN', '2025-12-28', (2026, 1), False)]
    run_2025 = await _finalized_2025(api, w, payments, '600.00')
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: '700.00'}
    correction = await api.post(f'/api/settlements/{run_2025}/correction')
    assert correction.status_code == 201, correction.text
    assert await _derived(api, run_2026) == {w['anna']: '700.00'}
    await _finalize_statement(api, correction.json()['id'])
    assert await _derived(api, run_2026) == {w['anna']: '1300.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_co_owners_do_not_see_each_others_payments_around_the_year_end(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, co_owner=True)
    anna, carla = w['anna'], w['carla']
    # Anna's December Hausgeld arrived in January (Y credited it to her), Carla's January Hausgeld in December.
    await _owner_payment(api, w, anna, '2500.00', HV, '2026-01-05', assigned=(2025, 12))
    await _owner_payment(api, w, carla, '2500.00', HV, '2025-12-28', assigned=(2026, 1))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {anna: '2500.00', carla: '0.00'})
    assert await _derived(api, await _next_statement_run(api, w)) == {anna: '0.00', carla: '2500.00'}


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_statement_of_another_accounting_scope_is_no_predecessor(client_a_admin, seed_data, app_rw_session):
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from tests.test_weg_cost_payment import read_as_app

    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, w, [], '0.00')
    await read_as_app(app_rw_session, seed_data)
    years = WegPaymentYearRepository(app_rw_session, seed_data['org_a_id'])
    found = await years.previous_statement(uuid.UUID(w['property']), None, date(2026, 1, 1))
    assert (found.period_start, found.period_end, found.engine_version) == (date(2025, 1, 1), date(2025, 12, 31), 'm4.11.0')
    assert await years.previous_statement(uuid.UUID(w['property']), uuid.uuid4(), date(2026, 1, 1)) is None
    # Only a statement that closes the day before counts.
    assert await years.previous_statement(uuid.UUID(w['property']), None, date(2026, 1, 2)) is None
    assert await years.previous_statement(uuid.UUID(w['property']), None, date(2025, 1, 1)) is None


@pytest.mark.asyncio
async def test_finalized_statements_of_one_period_resolve_to_the_smallest_id_as_the_previous_statement(rent_world, rent_db):
    """The previous statement is the first row of `ORDER BY period_start, finalized_at LIMIT 1`: ties go by id.

    No database rule keeps two non-superseded WEG statements of one period and scope apart (the overlap guard of
    0182 and 0220 covers statements of a lease only), so a legacy pair is inserted directly, in one transaction:
    one `finalized_at`. Each row carries its own id as the engine version, which names the one that was read.
    """
    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from tests.test_csv_exports import tied_rows_world, tied_scan
    ids = await tied_rows_world(rent_db, rent_world)
    keys = sorted((uuid.uuid4() for _ in range(3)), reverse=True)  # inserted largest first
    await rent_db.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                          {'org': str(ids['org']), 'actor': str(ids['actor'])})
    for key in keys:
        await rent_db.execute(text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,
            engine_version,snapshot_payload,snapshot_sha256,finalized_at,finalized_by)
            VALUES (:id,:org,:property,'WEG_JAHRESABRECHNUNG','2025-01-01','2025-12-31','finalized','test',
            jsonb_build_object('engine_version',CAST(:label AS text)),:digest,now(),:actor)"""),
            {**ids, 'id': key, 'label': str(key), 'digest': 'a' * 64})
    await tied_scan(rent_db)
    for _ in range(3):
        found = await WegPaymentYearRepository(rent_db, ids['org']).previous_statement(ids['property'], None, date(2026, 1, 1))
        assert found.engine_version == str(min(keys))


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_payment_reversed_and_booked_again_after_the_finalization_is_credited_once_across_both_years(
        client_a_admin, seed_data, clock):
    # 600,00 for December 2025 received on 05.01.2026, booked before 2025 was finalized (2025 froze 600,00). It is reversed
    # afterwards and booked again for January 2026 with the same value date: the bank received 600,00 once, so by hand
    # 2026 credits 0,00 (the review reproduced 600,00, 1.200,00 for 600,00 received).
    api = client_a_admin
    clock(BEFORE)
    w = await _single_unit_weg(api, seed_data, reserve='0.00')
    payment = await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-05', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {w['anna']: '600.00'})
    clock(AFTER)
    response = await api.post(f'/api/payments/{payment}/reverse', json={'note': 'Synthetic: booked for the wrong month'})
    assert response.status_code == 201, response.text
    run_2026 = await _next_statement_run(api, w)
    # The Storno does not undo what 2025 credited, and nothing is received now: 2026 takes the 600,00 back.
    assert await _derived(api, run_2026) == {w['anna']: '-600.00'}
    await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-05', assigned=(2026, 1))
    assert await _derived(api, run_2026) == {w['anna']: '0.00'}
    assert _frozen_paid((await api.get(f'/api/weg-settlements/{run_2025}')).json(), w['anna']) == Decimal('600.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_payment_received_in_the_finalized_year_and_reversed_afterwards_is_credited_once_across_both_years(
        client_a_admin, seed_data, clock):
    # 600,00 for December 2025, received on 15.12.2025 and booked before 2025 was finalized (2025 froze 600,00). It is
    # reversed afterwards and booked again for January 2026 with the same value date: the bank received 600,00 once, so by
    # hand 2026 credits 0,00 (the review reproduced 600,00, 1.200,00 over both years). Only reversed, 2026 takes it back.
    api = client_a_admin
    clock(BEFORE)
    w = await _single_unit_weg(api, seed_data, reserve='0.00')
    payment = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-12-15', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {w['anna']: '600.00'})
    clock(AFTER)
    response = await api.post(f'/api/payments/{payment}/reverse', json={'note': 'Synthetic: booked for the wrong month'})
    assert response.status_code == 201, response.text
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: '-600.00'}
    await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-12-15', assigned=(2026, 1))
    assert await _derived(api, run_2026) == {w['anna']: '0.00'}
    assert _frozen_paid((await api.get(f'/api/weg-settlements/{run_2025}')).json(), w['anna']) == Decimal('600.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_payment_of_the_finalized_year_reversed_and_booked_again_for_a_month_of_that_year_is_credited_once(
        client_a_admin, seed_data, clock):
    # As above, but the new booking is for December 2025 again: a payment 2025 never saw. 2025 froze 600,00 and the bank
    # received 600,00 once, so by hand 2026 credits -600,00 + 600,00 = 0,00 (the new booking is caught up whatever its month).
    api = client_a_admin
    clock(BEFORE)
    w = await _single_unit_weg(api, seed_data, reserve='0.00')
    payment = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-12-15', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {w['anna']: '600.00'})
    clock(AFTER)
    response = await api.post(f'/api/payments/{payment}/reverse', json={'note': 'Synthetic: booked twice'})
    assert response.status_code == 201, response.text
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: '-600.00'}
    await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-12-15', assigned=(2025, 12))
    assert await _derived(api, run_2026) == {w['anna']: '0.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_payment_of_the_finalized_year_booked_after_its_finalization_is_caught_up_once_and_not_again_by_the_next_year(
        client_a_admin, seed_data):
    # Hausgeld 600,00 for November 2025 received on 20.11.2025 and booked after 2025 was finalized (2025 froze 0,00): by
    # hand 2026 credits 600,00, and 2027, which counts by value date, nothing of it.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, w, [('600.00', HV, 'IN', '2025-11-20', (2025, 11), True)], '0.00')
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: '600.00'}
    await _finalize_statement(api, run_2026)
    assert await _derived(api, await _next_statement_run(api, w, year=2027)) == {w['anna']: '0.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_former_owner_whose_payment_of_the_finalized_year_was_booked_after_its_finalization_is_on_the_statement(
        client_a_admin, seed_data):
    # Anna sold on 31.12.2025. Her Hausgeld of 600,00 for November 2025, received on 20.11.2025, was booked after 2025 was
    # finalized: 2025 froze nothing of it, 2026 catches it up for her (Soll 0,00, a credit of 600,00).
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    await _finalized_2025(api, w, [('600.00', HV, 'IN', '2025-11-20', (2025, 11), True)], '0.00')
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == sorted([w['anna'], bernd])
    assert await _derived(api, run_2026) == {w['anna']: '600.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, w['anna']) == ('0.00', '600.00', '-600.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('payments,credited,computes', [
    # 2025 froze 500,00; the booked payments make 600,00.
    ([('600.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '500.00', True),
    # An engine before a4cae661 counted no separate reserve share: it froze 0,00 where the payments make 1.000,00.
    ([('1000.00', RN, 'IN', '2026-01-05', (2025, 12), False)], '0.00', False),
])
async def test_a_finalized_year_that_cannot_be_reproduced_from_the_payments_refuses_the_calculation(
        client_a_admin, seed_data, payments, credited, computes):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, reserve='0.00')
    await _finalized_2025(api, w, payments, credited)
    run_2026 = await _next_statement_run(api, w)
    # The figure, the roster of the statement and the calculation read the same record, so all three refuse (#1118).
    requests = [(f'/api/weg-settlements/{run_2026}/paid-advances-derived', {}), (f'/api/weg-settlements/{run_2026}/input-owners', {})]
    if computes:
        requests.append((f'/api/weg-settlements/{run_2026}/compute', {'json': {'paid_advances': []}}))
    for path, arguments in requests:
        if path.endswith('input-owners'):
            response = await api.get(path)
            assert response.status_code == 422, response.text
            assert response.json()['detail']['code'] == 'weg_previous_year_payments_mismatch'
            continue
        response = await api.post(path, **arguments)
        assert response.status_code == 422, response.text
        detail = response.json()['detail']
        assert (detail['code'], detail['field'], detail['owner_profile_id']) == (
            'weg_previous_year_payments_mismatch', 'paid_advances', w['anna'])
        assert (detail['previous_period_start'], detail['previous_period_end']) == ('2025-01-01', '2025-12-31')
        assert 'Hausgeld' in detail['message'] and 'korrigieren Sie diese Abrechnung' in detail['message']


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_former_owner_whose_only_payment_the_finalized_year_counted_is_not_on_the_statement(
        client_a_admin, seed_data):
    # Anna sold on 31.12.2025 and paid December's Hausgeld of 600,00 on 05.01.2026; 2025 credited it. 2026 leaves it out, so
    # Anna has nothing to settle in 2026 (the review saw her listed with Soll, paid and balance 0,00) and Bernd is the
    # only owner on the statement.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    await _finalized_2025(api, w, [('600.00', HV, 'IN', '2026-01-05', (2025, 12), False)], '600.00')
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == [bernd]
    assert await _derived(api, run_2026) == {bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert list(statement) == [bernd]
    assert _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_former_owner_whose_counted_payment_was_reversed_afterwards_stays_on_the_statement_with_the_credit_taken_back(
        client_a_admin, seed_data, clock):
    api = client_a_admin
    clock(BEFORE)
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    payment = await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-05', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {w['anna']: '600.00'})
    clock(AFTER)
    assert (await api.post(f'/api/payments/{payment}/reverse', json={'note': 'Synthetic duplicate'})).status_code == 201
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == sorted([w['anna'], bernd])
    assert await _derived(api, run_2026) == {w['anna']: '-600.00', bernd: '0.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_payload_freezes_the_previous_period_whenever_the_year_before_counted_by_the_assigned_month(
        client_a_admin, seed_data):
    # The key is frozen for every statement after such a year, also when no payment was carried over, so that page and
    # PDF name the basis of the year before whichever way the payments fall.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, w, [], '0.00')
    run_2026 = await _next_statement_run(api, w)
    finalized = await _finalize_statement(api, run_2026)
    assert finalized['engine_version'] == 'm4.20.0'     # 2026 is computed new (2025 was frozen as the older engine froze it)
    assert finalized['payment_transition'] == {'previous_period_start': '2025-01-01', 'previous_period_end': '2025-12-31'}
