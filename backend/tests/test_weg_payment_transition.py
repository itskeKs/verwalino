"""A statement counted by value date follows a year counted by the assigned month: each payment counts once (#907, engine m4.16.0).

Engines m4.4.0 to m4.11.0 credited an owner's payment in the year of its assigned month; from m4.12.0 (#904) the
year of its value date decides. The first statement by value date after a finalized year of the old rule leaves out
what that year credited of a payment received in its own period, and catches up what that year could not count of a
payment received in the year before. Every expected figure is worked out by hand from the two rules, never from the
code; the old engine's own figure of the finalized year is written into the fixture beside it ("Y" below, the
statement of 2025, finalized 01.02.2026 by an engine that counted by assigned month; "P" the statement of 2026).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import psycopg2
import pytest
from psycopg2.extras import Json

from app.repositories.weg_payment_year_repo import PreviousStatement
from app.services.payment_service import PaymentService
from tests.test_m4_weg import (
    HV, RN, SYNC_URL, _compute_statement, _derived, _draft_run, _figures, _finalize_statement, _next_statement_run,
    _owner_payment, _roster, _single_unit_weg, _sell_unit,
)

LEVY = 'SONDERZAHLUNG'
FINALIZED = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)
BEFORE, AFTER = datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc), datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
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


def _p(rows, payment_type=HV, previous=Y, period=YEAR_2026):
    return PaymentService.net_received_in_period(rows, payment_type, *period, previous)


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
    assert sum((PaymentService._assigned_month_credit(row, Y.period_start, Y.period_end) for row in rows
                if row.booked_at <= FINALIZED), Decimal('0.00')) == Decimal(credited)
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
    'a-month-of-the-finalized-year-booked-after-its-finalization': ([('600.00', HV, 'IN', '2025-11-05', (2025, 11), True)], '0.00'),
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
    assert PaymentService._assigned_month_credit(rows[0], FISCAL_Y.period_start, FISCAL_Y.period_end) == Decimal(credited)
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
    credited_by_the_year = Decimal('0.00') if payment_type == LEVY else PaymentService._assigned_month_credit(
        row, Y.period_start, Y.period_end)
    assert credited_by_the_year == Decimal(credited)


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
def test_the_pdf_and_the_payload_say_so_only_for_a_statement_that_carried_payments_over():
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    owner_id = uuid.UUID(int=1)
    line = SimpleNamespace(addressee_owner_profile_id=owner_id, line_type='OWNER_COST_TOTAL',
        label='Summe anteilige Kosten (Ist)', amount=Decimal('4200.00'), sort_order=1)
    sentence = ('Die Abrechnung für den vorherigen Zeitraum 01.01.2025 bis 31.12.2025 zählte Zahlungen nach dem zugeordneten '
                'Monat: Zahlungen, die sie bereits berücksichtigt hat, zählen hier nicht erneut, Zahlungen, die sie nicht '
                'berücksichtigt hat, werden hier einmalig nachgeholt.')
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
    await _finalize_statement(api, run)
    freeze_as_assigned_month_engine(run, {w['anna']: credited}, version)
    for amount, payment_type, direction, value_date, assigned, late in payments:
        if late:
            await _owner_payment(api, w, w['anna'], amount, payment_type, value_date, direction=direction, assigned=assigned)
    return run


def _frozen_paid(statement, owner):
    return Decimal(next(row['paid'] for row in statement['owner_results'] if row['owner_profile_id'] == owner))


# Hausgeld and reserve shares; a reserve share received before the year end waits for a plan reference in the ledger of
# the finalized year, which is the ledger's business and not part of this rule (the levy has its own test below).
DERIVED = {name: case for name, case in ONCE.items()
           if case[0][0][1] in (HV, RN) and name != 'reserve-share-of-january-paid-in-december'}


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


@pytest.mark.asyncio
@pytest.mark.parametrize('version', ['m4.3.0', None])
async def test_a_previous_year_whose_paid_amounts_cannot_be_told_refuses_the_calculation(client_a_admin, seed_data, version):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    await _finalized_2025(api, w, [], '0.00', version=version)
    run_2026 = await _next_statement_run(api, w)
    response = await api.post(f'/api/weg-settlements/{run_2026}/paid-advances-derived')
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['previous_period_start'], detail['previous_period_end']) == (
        'weg_previous_year_payments_unknown', '2025-01-01', '2025-12-31')
    assert 'Abrechnung 01.01.2025 bis 31.12.2025' in detail['message'] and 'korrigieren' in detail['message']


@pytest.mark.asyncio
async def test_a_payer_with_a_caught_up_payment_belongs_to_the_statement_and_the_finalized_year_keeps_its_bytes(
        client_a_admin, seed_data):
    from tests.test_reserve_ledger import pdf_text

    # Anna sold on 31.12.2025 and paid 600,00 for January 2026 on 28.12.2025: Y (assigned month 2026) could not count
    # it, P catches it up for her although she owns nothing in 2026 (Soll 0,00, a credit of 600,00).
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
    assert finalized['engine_version'] == 'm4.16.0'
    assert finalized['payment_transition'] == {'previous_period_start': '2025-01-01', 'previous_period_end': '2025-12-31'}
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_payload->'inputs'->'payment_transition' FROM settlement_run WHERE id=%s", (run_2026,))
        assert cursor.fetchone()[0] == {'previous_period': {'start': '2025-01-01', 'end': '2025-12-31'}}
    text = ' '.join(pdf_text((await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content).split())
    assert ('Die Abrechnung für den vorherigen Zeitraum 01.01.2025 bis 31.12.2025 zählte Zahlungen nach dem zugeordneten '
            'Monat') in text
    # The finalized year is as it was: figures, version, digest and PDF.
    reloaded = (await api.get(f'/api/weg-settlements/{run_2025}')).json()
    assert (reloaded['owner_results'], reloaded['engine_version'], reloaded['snapshot_sha256']) == (
        frozen['owner_results'], 'm4.11.0', frozen['snapshot_sha256'])
    assert (await api.get(f'/api/weg-settlements/{run_2025}/pdf')).content == frozen_pdf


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


@pytest.mark.asyncio
async def test_a_superseded_statements_credits_do_not_count(client_a_admin, seed_data):
    # From the correction on, 2025 is superseded, and with it what it froze: the statement of 2026 has no previous
    # statement to carry payments over from and counts by value date alone (700,00 caught up and 600,00 left out
    # become the 600,00 received in 2026), whether or not the correction is finalized.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    payments = [('600.00', HV, 'IN', '2026-01-05', (2025, 12), False), ('700.00', HV, 'IN', '2025-12-28', (2026, 1), False)]
    run_2025 = await _finalized_2025(api, w, payments, '600.00')
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {w['anna']: '700.00'}
    correction = await api.post(f'/api/settlements/{run_2025}/correction')
    assert correction.status_code == 201, correction.text
    assert await _derived(api, run_2026) == {w['anna']: '600.00'}


@pytest.mark.asyncio
async def test_co_owners_do_not_see_each_others_payments_around_the_year_end(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, co_owner=True)
    anna, carla = w['anna'], w['carla']
    # Anna's December Hausgeld arrived in January (Y credited it to her), Carla's January Hausgeld in December.
    await _owner_payment(api, w, anna, '2500.00', HV, '2026-01-05', assigned=(2025, 12))
    await _owner_payment(api, w, carla, '2500.00', HV, '2025-12-28', assigned=(2026, 1))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {anna: '2500.00', carla: '0.00'})
    assert await _derived(api, await _next_statement_run(api, w)) == {anna: '0.00', carla: '2500.00'}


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
