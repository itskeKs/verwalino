"""The Jahresabrechnung takes back a credit that a Storno of a later year reverses (#916, engine m4.18.0), through the API.

Owner decision on #916, option (A): a Storno counts as a negative payment in the statement year of its booking date (the
Europe/Berlin day of `booked_at`) when its original was credited by a finalized statement. The test database finalizes
with the real clock, so the times that decide are written into the rows afterwards (finalization 01.02.2026, the
payments booked before, each Storno on the day the case names), exactly as a production instance would have recorded
them. Every expected figure is worked out by hand from the bank statement (what was received and returned), never from
the code. Anna owns the only unit; her Hausgeld is 600,00 a month (Soll 7.200,00 of the plan 2025 unless a case says
otherwise).
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import psycopg2
import pytest

from tests.test_m4_weg import (
    HV, RN, SYNC_URL, _compute_statement, _derived, _draft_run, _finalize_statement, _next_statement_run, _owner_payment,
    _roster, _sell_unit, _single_unit_weg,
)
from tests.test_reserve_ledger import pdf_text
from tests.test_weg_payment_transition import freeze_as_assigned_month_engine

UTC = timezone.utc
FINALIZED = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
BOOKED_BEFORE = datetime(2026, 1, 10, 9, 0, tzinfo=UTC)
FEBRUARY = datetime(2026, 2, 10, 9, 0, tzinfo=UTC)  # 10:00 on 10.02.2026 in Berlin
# The same story one year earlier (2024 finalized on 01.02.2025, a Storno on 10.02.2025), and the correction of 2025 finalized
# on 20.02.2026, after the Storno of 10.02.2026.
FIN_2024 = datetime(2025, 2, 1, 10, 0, tzinfo=UTC)
BOOKED_2024 = datetime(2025, 1, 10, 9, 0, tzinfo=UTC)
FEBRUARY_2025 = datetime(2025, 2, 10, 9, 0, tzinfo=UTC)
CORRECTION = datetime(2026, 2, 20, 10, 0, tzinfo=UTC)
D = Decimal


def _write_times(*, finalized=None, booked=None, created=None):
    """Set `finalized_at` and `created_at` of statements and `booked_at` of payments: {id: datetime} each (the clock of the
    test is today's). A correction is created when its original is superseded, so `created_at` of a correction is the instant
    its original stopped being the statement in force."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute("ALTER TABLE payment DISABLE TRIGGER USER")
        for run, at in (finalized or {}).items():
            cursor.execute("UPDATE settlement_run SET finalized_at=%s WHERE id=%s", (at, run))
            assert cursor.rowcount == 1
        for run, at in (created or {}).items():
            cursor.execute("UPDATE settlement_run SET created_at=%s WHERE id=%s", (at, run))
            assert cursor.rowcount == 1
        for payment, at in (booked or {}).items():
            cursor.execute("UPDATE payment SET booked_at=%s WHERE id=%s", (at, payment))
            assert cursor.rowcount == 1
        cursor.execute("ALTER TABLE payment ENABLE TRIGGER USER")
        cursor.execute("ALTER TABLE settlement_run ENABLE TRIGGER USER")


async def _reverse(api, payment):
    response = await api.post(f'/api/payments/{payment}/reverse', json={'note': 'Synthetic returned direct debit'})
    assert response.status_code == 201, response.text
    return response.json()['id']


async def _payments_of_2025(api, w, months=range(1, 13)):
    """Payments of 600,00 for the months of 2025, each received on the 5th: twelve make 7.200,00. Returns their ids."""
    return [await _owner_payment(api, w, w['anna'], '600.00', HV, f'2025-{month:02d}-05', assigned=(2025, month))
            for month in months]


async def _payments_of_year(api, w, year, *, payment_type=HV, amount='600.00'):
    """Twelve payments, one for each month of `year`, each received on the 5th. Returns their ids."""
    return [await _owner_payment(api, w, w['anna'], amount, payment_type, f'{year}-{month:02d}-05', assigned=(year, month))
            for month in range(1, 13)]


async def _paid(api, run, owner):
    return (await _compute_statement(api, run))[owner]['paid']


async def _frozen(api, run):
    detail = (await api.get(f'/api/weg-settlements/{run}')).json()
    return detail['snapshot_sha256'], detail['owner_results'], (await api.get(f'/api/weg-settlements/{run}/pdf')).content


@pytest.mark.asyncio
async def test_a_storno_booked_in_the_next_year_reduces_the_statement_of_that_year_and_both_years_show_the_bank(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    payments = await _payments_of_2025(api, w)
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    finalized_2025 = await _finalize_statement(api, run_2025)
    assert _paid_of(finalized_2025, w['anna']) == '7200.00'
    _write_times(finalized={run_2025: FINALIZED}, booked={payment: BOOKED_BEFORE for payment in payments})
    frozen = await _frozen(api, run_2025)
    # 2026: the payments of January and February, and the December payment of 2025 returned (a Storno booked on 10.02.2026).
    for month in (1, 2):
        await _owner_payment(api, w, w['anna'], '600.00', HV, f'2026-{month:02d}-05', assigned=(2026, month))
    storno = await _reverse(api, payments[11])
    _write_times(booked={storno: FEBRUARY})
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    # By hand: 1.200,00 received in 2026 less the 600,00 of December 2025 that came back = 600,00 (before the fix 1.200,00).
    assert await _derived(api, run_2026) == {w['anna']: '600.00'}
    statement = await _compute_statement(api, run_2026)
    assert (statement[w['anna']]['paid'], statement[w['anna']]['account_balance']) == ('600.00', '6600.00')
    # Both years show what the bank shows: 8.400,00 received (twelve payments of 2025, two of 2026) less 600,00 returned.
    assert D(_paid_of(finalized_2025, w['anna'])) + D(statement[w['anna']]['paid']) == D('7800.00')
    # The finalized statement of 2025 keeps payload, digest and PDF bytes.
    assert await _frozen(api, run_2025) == frozen
    # The statement of 2026 names the amount taken back and the year it was credited in, on the page and in the PDF.
    finalized = await _finalize_statement(api, run_2026)
    assert finalized['engine_version'] == 'm4.18.0'
    row = next(row for row in finalized['owner_results'] if row['owner_profile_id'] == w['anna'])
    assert row['takebacks'] == [{'payment_type': HV, 'value_date': '2025-12-05', 'reversed_on': '2026-02-10',
                                 'credited_start': '2025-01-01', 'credited_end': '2025-12-31', 'amount': '-600.00'}]
    text = ' '.join(pdf_text((await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content).split())
    assert ('Zurückgenommene Gutschriften' in text and 'Hausgeld, Zahlung vom 05.12.2025: gutgeschrieben in der Abrechnung '
            '01.01.2025 bis 31.12.2025, storniert am 10.02.2026, zurückgenommen -600,00 EUR' in text), text


def _paid_of(statement, owner):
    return next(row['paid'] for row in statement['owner_results'] if row['owner_profile_id'] == owner)


# (what is reversed and when, what 2025 credited, what 2026 credits), by hand from the bank statement of 2025 and 2026.
# 2026 receives 600,00 in January and 600,00 in February in every case.
CASES = {
    # Booked 10.01.2026, before the finalization: 2025 never counted the payment of December (11 x 600,00 = 6.600,00) and
    # the pair is no payment of the bank.
    'reversed-before-the-finalization': ('before', '6600.00', '1200.00'),
    # Booked 01.03.2026, after the finalization, which never saw it (#1002): nobody credited it, nobody takes it back.
    'booked-after-the-finalization': ('late', '6600.00', '1200.00'),
    # The Storno is booked on 10.02.2027, in the year after: the statement of 2026 does not count it.
    'storno-in-the-year-after': ('storno-2027', '7200.00', '1200.00'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(CASES))
async def test_a_pair_that_no_finalized_statement_credited_or_booked_in_another_year_reduces_nothing(
        client_a_admin, seed_data, case):
    kind, credited, paid = CASES[case]
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    payments = await _payments_of_2025(api, w, range(1, 12) if kind == 'late' else range(1, 13))
    storno_booked = {'before': datetime(2026, 1, 20, 9, 0, tzinfo=UTC), 'late': datetime(2026, 4, 1, 9, 0, tzinfo=UTC),
                     'storno-2027': datetime(2027, 2, 10, 9, 0, tzinfo=UTC)}[kind]
    booked = {payment: BOOKED_BEFORE for payment in payments}
    if kind == 'before':
        reversed_payment = await _reverse(api, payments[11])
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    finalized_2025 = await _finalize_statement(api, run_2025)
    assert _paid_of(finalized_2025, w['anna']) == credited
    if kind == 'late':
        # December is booked on 01.03.2026, after the finalization of 2025, which never saw it.
        december = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-12-05', assigned=(2025, 12))
        booked[december] = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
        storno = await _reverse(api, december)
    elif kind == 'storno-2027':
        storno = await _reverse(api, payments[11])
    else:
        storno = reversed_payment
    booked[storno] = storno_booked
    _write_times(finalized={run_2025: FINALIZED}, booked=booked)
    for month in (1, 2):
        await _owner_payment(api, w, w['anna'], '600.00', HV, f'2026-{month:02d}-05', assigned=(2026, month))
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    assert await _paid(api, run_2026, w['anna']) == paid
    assert (await _compute_statement(api, run_2026))[w['anna']].get('takebacks') is None


@pytest.mark.asyncio
async def test_a_pair_inside_the_open_year_nets_to_zero(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    payments = await _payments_of_2025(api, w)
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    await _finalize_statement(api, run_2025)
    _write_times(finalized={run_2025: FINALIZED}, booked={payment: BOOKED_BEFORE for payment in payments})
    # 600,00 received in January and returned in March, 600,00 received in February: the bank kept 600,00.
    january = await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-01-05', assigned=(2026, 1))
    await _owner_payment(api, w, w['anna'], '600.00', HV, '2026-02-05', assigned=(2026, 2))
    storno = await _reverse(api, january)
    _write_times(booked={storno: datetime(2026, 3, 1, 9, 0, tzinfo=UTC)})
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    assert await _paid(api, run_2026, w['anna']) == '600.00'


@pytest.mark.asyncio
async def test_a_storno_is_taken_back_once_not_again_by_the_following_statement_nor_by_a_correction_of_the_one_that_took_it(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    payments = await _payments_of_2025(api, w)
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    await _finalize_statement(api, run_2025)
    _write_times(finalized={run_2025: FINALIZED}, booked={payment: BOOKED_BEFORE for payment in payments})
    storno = await _reverse(api, payments[11])
    _write_times(booked={storno: FEBRUARY})
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    assert await _paid(api, run_2026, w['anna']) == '-600.00'
    await _finalize_statement(api, run_2026)
    # 2027 receives 600,00 and takes nothing back again: the Storno was booked in 2026.
    run_2027 = await _next_statement_run(api, w, 2027, amount='7200.00')
    await _owner_payment(api, w, w['anna'], '600.00', HV, '2027-01-05', assigned=(2027, 1))
    assert await _paid(api, run_2027, w['anna']) == '600.00'
    # A correction of 2026 supersedes it: the correction takes the 600,00 back once (and 2025 stays finalized).
    correction = await api.post(f'/api/settlements/{run_2026}/correction')
    assert correction.status_code == 201, correction.text
    assert await _derived(api, correction.json()['id']) == {w['anna']: '-600.00'}


@pytest.mark.asyncio
async def test_a_reserve_share_that_covered_the_soll_is_taken_back_not_floored_and_the_reserve_agrees(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='12000.00')
    hausgeld = await _owner_payment(api, w, w['anna'], '11000.00', HV, '2025-03-05', assigned=(2025, 3))
    share = await _owner_payment(api, w, w['anna'], '1000.00', RN, '2025-07-05', assigned=(2025, 7))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    finalized_2025 = await _finalize_statement(api, run_2025)
    # 2025 credited the Hausgeld 11.000,00 and the share of 1.000,00 that covered the unpaid 1.000,00 of the Soll 12.000,00.
    assert _paid_of(finalized_2025, w['anna']) == '12000.00'
    _write_times(finalized={run_2025: FINALIZED}, booked={hausgeld: BOOKED_BEFORE, share: BOOKED_BEFORE})
    storno = await _reverse(api, share)
    _write_times(booked={storno: FEBRUARY})
    run_2026 = await _next_statement_run(api, w, 2026, amount='12000.00')
    # 2026 receives no payment and takes back the 1.000,00 that 2025 credited of the share: -1.000,00 (not floored to 0,00).
    assert await _paid(api, run_2026, w['anna']) == '-1000.00'
    ledger = (await api.get(f'/api/weg-settlements/{run_2026}/reserve-ledger')).json()
    anna = sorted((row['kind'], row['amount']) for row in ledger['entries']
                  if row.get('owner_profile_id') == w['anna'] and row['kind'] != 'PLANNED')
    # The Storno leaves the reserve (-1.000,00) and the cover of 2025 is undone (+1.000,00): the reserve keeps nothing.
    # Bank: 11.000,00 of Hausgeld kept; credited 12.000,00 - 1.000,00 = 11.000,00 and 0,00 in the reserve, once.
    assert anna == [('LATE_CASH', '-1000.00'), ('LATE_CASH', '1000.00')]
    assert (ledger['opening_balance'], ledger['closing_balance']) == ('0.00', '0.00')


@pytest.mark.asyncio
async def test_a_share_credited_in_full_to_a_seller_is_taken_back_from_her_and_given_back_to_the_reserve(client_a_admin, seed_data):
    api = client_a_admin
    # Anna sold on 30.06.2025: in 2026 she holds no unit and has no Soll, so 2026 credits her share in full.
    w = await _single_unit_weg(api, seed_data, period_start='2026-01-01', period_end='2026-12-31', plan_year=2026)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    share = await _owner_payment(api, w, w['anna'], '1000.00', RN, '2026-03-10', assigned=(2026, 3))
    run_2026 = await _draft_run(api, w, w['plan'], 2026)
    finalized_2026 = await _finalize_statement(api, run_2026)
    assert _paid_of(finalized_2026, w['anna']) == '1000.00'
    _write_times(finalized={run_2026: datetime(2027, 2, 1, 10, 0, tzinfo=UTC)},
                 booked={share: datetime(2027, 1, 10, 9, 0, tzinfo=UTC)})
    storno = await _reverse(api, share)
    _write_times(booked={storno: datetime(2027, 2, 10, 9, 0, tzinfo=UTC)})
    run_2027 = await _next_statement_run(api, w, 2027, amount='12000.00')
    # The share came back: Anna is on the statement of 2027 only for the take-back, -1.000,00; Bernd has paid nothing.
    assert w['anna'] in await _roster(api, run_2027)
    statement = await _compute_statement(api, run_2027)
    assert (statement[w['anna']]['paid'], statement[bernd]['paid']) == ('-1000.00', '0.00')
    ledger = (await api.get(f'/api/weg-settlements/{run_2027}/reserve-ledger')).json()
    anna = sorted((row['kind'], row['amount']) for row in ledger['entries']
                  if row.get('owner_profile_id') == w['anna'] and row['kind'] != 'PLANNED')
    # 2026 credited 1.000,00 and took it out of the reserve; 2027 takes the credit back and gives it back to the reserve,
    # where the Storno takes it out: the bank has 0,00 of the share, the credits net 0,00 and the reserve 0,00.
    assert anna == [('LATE_CASH', '-1000.00'), ('LATE_CASH', '1000.00')]
    assert (ledger['opening_balance'], ledger['closing_balance']) == ('0.00', '0.00')


# ---------------------------------------------------------------------------------------------------------------
# Consecutive years: a statement that took a credit back is reproduced by the statement that follows it
# ---------------------------------------------------------------------------------------------------------------
def _row_of(statement, owner):
    return next(row for row in statement['owner_results'] if row['owner_profile_id'] == owner)


def _takeback(payment_type, value_date, reversed_on, credited_year, amount):
    return {'payment_type': payment_type, 'value_date': value_date, 'reversed_on': reversed_on,
            'credited_start': f'{credited_year}-01-01', 'credited_end': f'{credited_year}-12-31', 'amount': amount}


@pytest.mark.asyncio
async def test_a_statement_that_took_a_credit_back_does_not_make_the_next_years_take_back_refuse(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2024-01-01', period_end='2024-12-31', plan_year=2024, amount='7200.00')
    anna = w['anna']
    # 2024: 12 x 600,00 = 7.200,00, finalized on 01.02.2025; the December payment is returned by a Storno booked 10.02.2025.
    p24 = await _payments_of_year(api, w, 2024)
    run_2024 = await _draft_run(api, w, w['plan'], 2024)
    assert _paid_of(await _finalize_statement(api, run_2024), anna) == '7200.00'
    _write_times(finalized={run_2024: FIN_2024}, booked={payment: BOOKED_2024 for payment in p24})
    first = await _reverse(api, p24[11])
    _write_times(booked={first: FEBRUARY_2025})
    # 2025: 12 x 600,00 received, the 600,00 of December 2024 taken back: 6.600,00, finalized on 01.02.2026.
    run_2025 = await _next_statement_run(api, w, 2025, amount='7200.00')
    p25 = await _payments_of_year(api, w, 2025)
    assert await _paid(api, run_2025, anna) == '6600.00'
    finalized_2025 = await _finalize_statement(api, run_2025)
    assert _row_of(finalized_2025, anna)['takebacks'] == [_takeback(HV, '2024-12-05', '2025-02-10', 2024, '-600.00')]
    _write_times(finalized={run_2025: FINALIZED}, booked={payment: BOOKED_BEFORE for payment in p25})
    # The December payment of 2025 is returned by a Storno booked 10.02.2026; 2026 receives January and February.
    second = await _reverse(api, p25[11])
    _write_times(booked={second: FEBRUARY})
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    for month in (1, 2):
        await _owner_payment(api, w, anna, '600.00', HV, f'2026-{month:02d}-05', assigned=(2026, month))
    # 2026 credits 1.200,00 - 600,00 = 600,00 (before: 422 weg_previous_year_payments_mismatch, 2025 "not reproducible").
    assert await _paid(api, run_2026, anna) == '600.00'
    finalized_2026 = await _finalize_statement(api, run_2026)
    assert _row_of(finalized_2026, anna)['takebacks'] == [_takeback(HV, '2025-12-05', '2026-02-10', 2025, '-600.00')]
    # By hand: 15.600,00 received (7.200,00 + 7.200,00 + 1.200,00), 1.200,00 returned: 14.400,00 = 7.200,00 + 6.600,00 + 600,00.
    assert [D(_paid_of(statement, anna)) for statement in (await _frozen_statement(api, run_2024), finalized_2025, finalized_2026)
            ] == [D('7200.00'), D('6600.00'), D('600.00')]
    # Each Storno is taken back once: 2027 receives 600,00 and takes nothing back.
    run_2027 = await _next_statement_run(api, w, 2027, amount='7200.00')
    await _owner_payment(api, w, anna, '600.00', HV, '2027-01-05', assigned=(2027, 1))
    assert await _paid(api, run_2027, anna) == '600.00'
    assert (await _compute_statement(api, run_2027))[anna].get('takebacks') is None


async def _frozen_statement(api, run):
    return (await api.get(f'/api/weg-settlements/{run}')).json()


@pytest.mark.asyncio
async def test_a_reserve_share_credit_taken_back_by_a_statement_does_not_make_the_next_years_take_back_refuse(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2024-01-01', period_end='2024-12-31', plan_year=2024, amount='12000.00')
    anna = w['anna']
    # Soll 12.000,00 a year; each year Hausgeld 11.000,00 leaves 1.000,00 unpaid and a share of 1.000,00 covers it: credited 12.000,00.
    hausgeld_2024 = await _owner_payment(api, w, anna, '11000.00', HV, '2024-03-05', assigned=(2024, 3))
    share_2024 = await _owner_payment(api, w, anna, '1000.00', RN, '2024-07-05', assigned=(2024, 7))
    run_2024 = await _draft_run(api, w, w['plan'], 2024)
    assert _paid_of(await _finalize_statement(api, run_2024), anna) == '12000.00'
    _write_times(finalized={run_2024: FIN_2024}, booked={hausgeld_2024: BOOKED_2024, share_2024: BOOKED_2024})
    first = await _reverse(api, share_2024)
    _write_times(booked={first: FEBRUARY_2025})
    run_2025 = await _next_statement_run(api, w, 2025, amount='12000.00')
    hausgeld_2025 = await _owner_payment(api, w, anna, '11000.00', HV, '2025-03-05', assigned=(2025, 3))
    share_2025 = await _owner_payment(api, w, anna, '1000.00', RN, '2025-07-05', assigned=(2025, 7))
    # 2025 credits 11.000,00 + the 1.000,00 its share covers - the 1.000,00 of the share of 2024 that comes back = 11.000,00.
    assert await _paid(api, run_2025, anna) == '11000.00'
    assert _paid_of(await _finalize_statement(api, run_2025), anna) == '11000.00'
    _write_times(finalized={run_2025: FINALIZED}, booked={hausgeld_2025: BOOKED_BEFORE, share_2025: BOOKED_BEFORE})
    second = await _reverse(api, share_2025)
    _write_times(booked={second: FEBRUARY})
    run_2026 = await _next_statement_run(api, w, 2026, amount='12000.00')
    await _owner_payment(api, w, anna, '12000.00', HV, '2026-03-05', assigned=(2026, 3))
    # 2026 credits 12.000,00 - 1.000,00 = 11.000,00; the bank kept 11.000,00 of Hausgeld in each of the three years.
    assert await _paid(api, run_2026, anna) == '11000.00'


@pytest.mark.asyncio
async def test_a_levy_payment_reversed_in_the_following_year_lowers_the_paid_levy_payments_of_that_year(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    anna = w['anna']
    levy = await _owner_payment(api, w, anna, '800.00', 'SONDERZAHLUNG', '2025-03-15', assigned=(2025, 3))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    finalized_2025 = await _finalize_statement(api, run_2025)
    assert (_row_of(finalized_2025, anna)['levy_paid'], _row_of(finalized_2025, anna)['paid']) == ('800.00', '0.00')
    _write_times(finalized={run_2025: FINALIZED}, booked={levy: BOOKED_BEFORE})
    frozen = await _frozen(api, run_2025)
    storno = await _reverse(api, levy)
    _write_times(booked={storno: FEBRUARY})
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    # The bank kept nothing of the 800,00 of the levy: 2025 credited it, 2026 takes it back, and the Hausgeld is untouched.
    statement = await _compute_statement(api, run_2026)
    assert (statement[anna]['levy_paid'], statement[anna]['paid']) == ('-800.00', '0.00')
    finalized_2026 = await _finalize_statement(api, run_2026)
    assert _row_of(finalized_2026, anna)['takebacks'] == [_takeback('SONDERZAHLUNG', '2025-03-15', '2026-02-10', 2025, '-800.00')]
    assert await _frozen(api, run_2025) == frozen


# ---------------------------------------------------------------------------------------------------------------
# A correction of the crediting year: the Storno still counts on its booking day
# ---------------------------------------------------------------------------------------------------------------
async def _returned_december_of_a_finalized_2025(api, seed_data):
    """2025 finalized on 01.02.2026 (7.200,00); the December payment returned on 10.02.2026; January and February 2026 received."""
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    payments = await _payments_of_2025(api, w)
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    assert _paid_of(await _finalize_statement(api, run_2025), w['anna']) == '7200.00'
    _write_times(finalized={run_2025: FINALIZED}, booked={payment: BOOKED_BEFORE for payment in payments})
    storno = await _reverse(api, payments[11])
    _write_times(booked={storno: FEBRUARY})
    for month in (1, 2):
        await _owner_payment(api, w, w['anna'], '600.00', HV, f'2026-{month:02d}-05', assigned=(2026, month))
    return w, run_2025


async def _correction_of(api, run):
    response = await api.post(f'/api/settlements/{run}/correction')
    assert response.status_code == 201, response.text
    return response.json()['id']


@pytest.mark.asyncio
async def test_a_correction_of_the_crediting_year_after_the_year_of_the_storno_is_finalized_credits_what_it_credited(
        client_a_admin, seed_data):
    api = client_a_admin
    w, run_2025 = await _returned_december_of_a_finalized_2025(api, seed_data)
    anna = w['anna']
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    finalized_2026 = await _finalize_statement(api, run_2026)
    assert _paid_of(finalized_2026, anna) == '600.00'
    frozen = (await _frozen(api, run_2025), await _frozen(api, run_2026))
    # Now 2025 is corrected. The Storno of 10.02.2026 counts on its booking day, in 2026, which took the 600,00 back: the
    # correction still credits the 7.200,00 (before: the pair netted inside 2025, 6.600,00 + 600,00 = 7.200,00 for the 7.800,00 kept).
    correction = await _correction_of(api, run_2025)
    assert await _paid(api, correction, anna) == '7200.00'
    corrected = await _finalize_statement(api, correction)
    assert _paid_of(corrected, anna) == '7200.00' and _row_of(corrected, anna).get('takebacks') is None
    assert D(_paid_of(corrected, anna)) + D(_paid_of(finalized_2026, anna)) == D('7800.00')
    # A correction changes no frozen payload, digest or PDF of a finalized statement, the one it replaces included.
    assert (await _frozen(api, run_2025), await _frozen(api, run_2026)) == frozen
    # A correction of 2026 reads the correction of 2025 and takes the 600,00 back once: 1.200,00 - 600,00.
    assert await _derived(api, await _correction_of(api, run_2026)) == {anna: '600.00'}


@pytest.mark.asyncio
async def test_a_correction_of_the_crediting_year_before_the_year_of_the_storno_is_calculated_leaves_the_storno_to_that_year(
        client_a_admin, seed_data):
    api = client_a_admin
    w, run_2025 = await _returned_december_of_a_finalized_2025(api, seed_data)
    anna = w['anna']
    correction = await _correction_of(api, run_2025)
    assert await _paid(api, correction, anna) == '7200.00'
    # While the correction is a draft the statement it replaces is still in force: 2026 calculated now takes the 600,00 back
    # from it, and the correction finalized afterwards credits the same 7.200,00 (not 8.400,00 credited for 7.800,00).
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    assert await _derived(api, run_2026) == {anna: '600.00'}
    corrected = await _finalize_statement(api, correction)
    _write_times(finalized={correction: CORRECTION})
    assert _paid_of(corrected, anna) == '7200.00'
    # 2026 is calculated after the correction: it takes the 600,00 back from the correction, once, and the years add up to the
    # 7.800,00 the bank kept: 7.200,00 + (1.200,00 - 600,00).
    assert await _derived(api, run_2026) == {anna: '600.00'}
    finalized_2026 = await _finalize_statement(api, run_2026)
    assert _row_of(finalized_2026, anna)['takebacks'] == [_takeback(HV, '2025-12-05', '2026-02-10', 2025, '-600.00')]
    assert D(_paid_of(corrected, anna)) + D(_paid_of(finalized_2026, anna)) == D('7800.00')


@pytest.mark.asyncio
async def test_a_storno_in_a_sibling_property_of_the_organization_changes_nothing_of_this_propertys_statement(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    sibling = await _single_unit_weg(api, seed_data, amount='7200.00')
    mine, theirs = await _payments_of_2025(api, w), await _payments_of_2025(api, sibling)
    runs = [await _draft_run(api, prop, prop['plan'], 2025) for prop in (w, sibling)]
    for run in runs:
        await _finalize_statement(api, run)
    _write_times(finalized={run: FINALIZED for run in runs}, booked={payment: BOOKED_BEFORE for payment in mine + theirs})
    storno = await _reverse(api, theirs[11])  # the December payment of the sibling property comes back on 10.02.2026
    _write_times(booked={storno: FEBRUARY})
    for prop in (w, sibling):
        for month in (1, 2):
            await _owner_payment(api, prop, prop['anna'], '600.00', HV, f'2026-{month:02d}-05', assigned=(2026, month))
    run_mine, run_theirs = [await _next_statement_run(api, prop, 2026, amount='7200.00') for prop in (w, sibling)]
    # This property: its owner alone is on the statement, 1.200,00 received, nothing taken back (a read without its property
    # filters would list the sibling's owner with a take-back of -600,00 here).
    assert await _roster(api, run_mine) == [w['anna']]
    statement = await _compute_statement(api, run_mine)
    assert list(statement) == [w['anna']] and statement[w['anna']]['paid'] == '1200.00'
    assert statement[w['anna']].get('takebacks') is None
    # The sibling property takes its own Storno back: 1.200,00 - 600,00.
    assert (await _compute_statement(api, run_theirs))[sibling['anna']]['paid'] == '600.00'


# ---------------------------------------------------------------------------------------------------------------
# Round 2: the roster of a correction, and a Storno booked inside the crediting year after an early finalization
# ---------------------------------------------------------------------------------------------------------------
def _paid_or_zero(statement, owner):
    """What a statement credits the owner; 0,00 when he is not on it."""
    return next((row['paid'] for row in statement['owner_results'] if row['owner_profile_id'] == owner), '0.00')


async def _bernd_paid_before_his_year_and_returned_after_it(api, seed_data):
    """Anna sells, Bernd owns from 01.01.2026. Bernd pays 600,00 with value date 20.12.2025, 2025 is finalized on 01.02.2026
    and credits him 600,00; the payment is returned by a Storno booked on 10.02.2026."""
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    payment = await _owner_payment(api, w, bernd, '600.00', HV, '2025-12-20', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    finalized_2025 = await _finalize_statement(api, run_2025)
    assert _paid_of(finalized_2025, bernd) == '600.00'
    _write_times(finalized={run_2025: FINALIZED}, booked={payment: BOOKED_BEFORE})
    storno = await _reverse(api, payment)
    _write_times(booked={storno: FEBRUARY})
    return w, bernd, run_2025


@pytest.mark.asyncio
@pytest.mark.parametrize('order', ['corrected-after-the-year-of-the-storno', 'corrected-before-the-year-of-the-storno'])
async def test_a_correction_of_the_crediting_year_lists_and_credits_a_payer_without_a_unit_whose_returned_payment_it_carries(
        client_a_admin, seed_data, order):
    api = client_a_admin
    w, bernd, run_2025 = await _bernd_paid_before_his_year_and_returned_after_it(api, seed_data)
    frozen_2025 = await _frozen(api, run_2025)
    if order == 'corrected-after-the-year-of-the-storno':
        run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
        finalized_2026 = await _finalize_statement(api, run_2026)
        correction = await _correction_of(api, run_2025)
        roster = await _roster(api, correction)
        corrected = await _finalize_statement(api, correction)
    else:
        correction = await _correction_of(api, run_2025)
        roster = await _roster(api, correction)
        corrected = await _finalize_statement(api, correction)
        _write_times(finalized={correction: CORRECTION})
        run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
        finalized_2026 = await _finalize_statement(api, run_2026)
    # By hand: Bernd paid 600,00 and got 600,00 back, so the bank kept 0,00 of it. 2026 takes the 600,00 back (it was credited
    # by 2025), and the statements in force credit him 600,00 - 600,00 = 0,00 together (before: -600,00, the correction of
    # 2025 did not list him and credited him nothing).
    assert _paid_of(finalized_2026, bernd) == '-600.00'
    assert D(_paid_or_zero(corrected, bernd)) + D(_paid_of(finalized_2026, bernd)) == D('0.00')
    assert roster == sorted([w['anna'], bernd])
    assert (_paid_of(corrected, bernd), _paid_of(corrected, w['anna'])) == ('600.00', '0.00')
    assert _row_of(corrected, bernd).get('takebacks') is None
    assert _row_of(finalized_2026, bernd)['takebacks'] == [_takeback(HV, '2025-12-20', '2026-02-10', 2025, '-600.00')]
    # The finalized statement of 2025 keeps payload, digest and PDF bytes.
    assert await _frozen(api, run_2025) == frozen_2025


@pytest.mark.asyncio
async def test_a_correction_does_not_list_a_payer_whose_returned_payment_no_finalized_statement_held(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    await _finalize_statement(api, run_2025)
    _write_times(finalized={run_2025: FINALIZED})
    # Bernd's payment of 20.12.2025 is booked on 01.03.2026, after the finalization, which never saw it (#1002), and returned
    # on 01.04.2026: nobody credited it, so a correction of 2025 does not list him and credits nothing for it.
    payment = await _owner_payment(api, w, bernd, '600.00', HV, '2025-12-20', assigned=(2025, 12))
    _write_times(booked={payment: datetime(2026, 3, 1, 9, 0, tzinfo=UTC)})
    storno = await _reverse(api, payment)
    _write_times(booked={storno: datetime(2026, 4, 1, 9, 0, tzinfo=UTC)})
    correction = await _correction_of(api, run_2025)
    assert await _roster(api, correction) == [w['anna']]
    assert list(await _compute_statement(api, correction)) == [w['anna']]


@pytest.mark.asyncio
@pytest.mark.parametrize('order', ['corrected-after-the-year-of-the-storno', 'corrected-before-the-year-of-the-storno'])
async def test_a_correction_of_the_crediting_year_credits_the_reserve_share_of_a_seller_in_full_and_the_reserve_loses_it_once(
        client_a_admin, seed_data, order):
    api = client_a_admin
    # Anna sold on 30.06.2025, before the plans of 2026 and 2027 were made, so she is no plan owner: in 2026 she holds no unit
    # and has no Soll, and 2026 credits her share of 1.000,00 in full. Only her payment brings her onto the statement.
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    share = await _owner_payment(api, w, anna, '1000.00', RN, '2026-03-10', assigned=(2026, 3))
    run_2026 = await _next_statement_run(api, w, 2026, amount='12000.00')
    assert _paid_of(await _finalize_statement(api, run_2026), anna) == '1000.00'
    _write_times(finalized={run_2026: datetime(2027, 2, 1, 10, 0, tzinfo=UTC)}, booked={share: datetime(2027, 1, 10, 9, 0, tzinfo=UTC)})
    storno = await _reverse(api, share)
    _write_times(booked={storno: datetime(2027, 2, 10, 9, 0, tzinfo=UTC)})
    frozen_2026 = await _frozen(api, run_2026)
    if order == 'corrected-after-the-year-of-the-storno':
        run_2027 = await _next_statement_run(api, w, 2027, amount='12000.00')
        finalized_2027 = await _finalize_statement(api, run_2027)
        correction = await _correction_of(api, run_2026)
        roster = await _roster(api, correction)
        ledger_of_the_correction = (await api.get(f'/api/weg-settlements/{correction}/reserve-ledger')).json()
        corrected = await _finalize_statement(api, correction)
    else:
        correction = await _correction_of(api, run_2026)
        roster = await _roster(api, correction)
        ledger_of_the_correction = (await api.get(f'/api/weg-settlements/{correction}/reserve-ledger')).json()
        corrected = await _finalize_statement(api, correction)
        _write_times(finalized={correction: datetime(2027, 2, 20, 10, 0, tzinfo=UTC)})
        run_2027 = await _next_statement_run(api, w, 2027, amount='12000.00')
        finalized_2027 = await _finalize_statement(api, run_2027)
    # By hand: 1.000,00 received and 1.000,00 returned, the bank kept 0,00 of the share. 2027 takes the credit back (-1.000,00)
    # and the statements in force credit Anna 1.000,00 - 1.000,00 = 0,00 together (before: -1.000,00, the correction of 2026 did
    # not list her).
    assert _paid_or_zero(finalized_2027, anna) == '-1000.00'
    assert D(_paid_or_zero(corrected, anna)) + D(_paid_or_zero(finalized_2027, anna)) == D('0.00')
    assert roster == sorted([anna, bernd]) and (_paid_of(corrected, anna), _paid_of(corrected, bernd)) == ('1000.00', '0.00')
    # The reserve loses the share once: whichever year's ledger is read, Anna's rows add up to 0,00 and it closes at 0,00 (a
    # second take-out for the carried credit would show -1.000,00).
    ledger_of_2027 = (await api.get(f'/api/weg-settlements/{run_2027}/reserve-ledger')).json()
    for ledger in (ledger_of_the_correction, ledger_of_2027):
        assert ledger['closing_balance'] == '0.00'
        assert sum((D(row['amount']) for row in ledger['entries']
                    if row.get('owner_profile_id') == anna and row['kind'] != 'PLANNED'), D('0.00')) == D('0.00')
    assert await _frozen(api, run_2026) == frozen_2026


# A Storno booked inside the crediting year after an early finalization is a pair of that year (nobody takes it back), and
# one booked on the first day of the next year in Berlin is taken back there. By hand, twelve payments of 600,00 in 2025,
# 2026 receives 600,00 in January and February: 1.200,00. The Berlin clock: 31.12.2025 23:30 is 22:30 UTC, 23:50 is 22:50 UTC,
# 01.01.2026 00:10 is 23:10 UTC on 31.12.
EARLY_CASES = {
    # finalized 20.12.2025, Storno 28.12.2025: the correction credits 11 x 600,00 = 6.600,00, 2026 takes nothing back.
    'storno-eight-days-after-the-finalization-inside-the-year': (
        datetime(2025, 12, 20, 10, 0, tzinfo=UTC), datetime(2025, 12, 28, 9, 0, tzinfo=UTC), '6600.00', '1200.00'),
    # finalized 31.12. 23:30 in Berlin, Storno 31.12. 23:50 in Berlin: the last day of the year, the same.
    'storno-twenty-minutes-later-on-the-last-day-in-berlin': (
        datetime(2025, 12, 31, 22, 30, tzinfo=UTC), datetime(2025, 12, 31, 22, 50, tzinfo=UTC), '6600.00', '1200.00'),
    # Storno 01.01. 00:10 in Berlin: booked in 2026, so 2026 takes the 600,00 back and the correction still credits 7.200,00.
    'storno-forty-minutes-later-on-the-first-day-in-berlin': (
        datetime(2025, 12, 31, 22, 30, tzinfo=UTC), datetime(2025, 12, 31, 23, 10, tzinfo=UTC), '7200.00', '600.00'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(EARLY_CASES))
async def test_a_storno_booked_after_an_early_finalization_is_taken_back_only_when_it_is_booked_after_the_period(
        client_a_admin, seed_data, case):
    finalized_at, storno_at, credited, paid_2026 = EARLY_CASES[case]
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    anna = w['anna']
    payments = await _payments_of_2025(api, w)
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    assert _paid_of(await _finalize_statement(api, run_2025), anna) == '7200.00'
    _write_times(finalized={run_2025: finalized_at}, booked={payment: datetime(2025, 12, 6, 9, 0, tzinfo=UTC) for payment in payments})
    storno = await _reverse(api, payments[11])
    _write_times(booked={storno: storno_at})
    for month in (1, 2):
        await _owner_payment(api, w, anna, '600.00', HV, f'2026-{month:02d}-05', assigned=(2026, month))
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    frozen_2025 = await _frozen(api, run_2025)
    # The statement of 2026 before any correction: it takes the 600,00 back only when the Storno was booked in 2026.
    assert await _derived(api, run_2026) == {anna: paid_2026}
    # The correction credits 11 x 600,00 when the Storno is a pair of 2025, and carries the payment when it is booked after.
    correction = await _correction_of(api, run_2025)
    assert await _paid(api, correction, anna) == credited
    corrected = await _finalize_statement(api, correction)
    assert _paid_of(corrected, anna) == credited
    # 2026 reads the correction the same way: it reproduces the figure the correction froze and takes back what is left.
    assert await _derived(api, run_2026) == {anna: paid_2026}
    finalized_2026 = await _finalize_statement(api, run_2026)
    # By hand, the bank: 7.200,00 + 1.200,00 received, 600,00 returned = 7.800,00, once.
    assert D(_paid_of(corrected, anna)) + D(_paid_of(finalized_2026, anna)) == D('7800.00')
    assert (_row_of(finalized_2026, anna).get('takebacks') is None) == (paid_2026 == '1200.00')
    assert await _frozen(api, run_2025) == frozen_2025


# ---------------------------------------------------------------------------------------------------------------
# A correction after a year counted by the assigned month carries nothing: the year after it is reproduced, not refused
# ---------------------------------------------------------------------------------------------------------------
FINALIZED_2027 = datetime(2027, 2, 1, 10, 0, tzinfo=UTC)
BOOKED_JANUARY_2027 = datetime(2027, 1, 10, 9, 0, tzinfo=UTC)
FEBRUARY_2027 = datetime(2027, 2, 10, 9, 0, tzinfo=UTC)
CORRECTION_2027 = datetime(2027, 2, 20, 10, 0, tzinfo=UTC)
# (what the correction of 2026 freezes, what 2027 credits when it receives 600,00 in January, what 2027 takes back), by hand
# from the bank statement: 2026 received 7.200,00 and had 600,00 returned, 2027 receives 600,00, so the bank kept 7.200,00.
YEAR_BEFORE_2026 = {
    # 2025 was counted by the assigned month: the transition decides, the pair nets (11 x 600,00 = 6.600,00) and nothing
    # was carried, so 2027 takes nothing back: 0,00 + 6.600,00 + 600,00 = 7.200,00.
    'assigned-month': ('6600.00', '600.00', None),
    # 2025 was counted by value date: the correction carries the returned payment (7.200,00) and 2027 takes the 600,00
    # back from it (600,00 - 600,00): 0,00 + 7.200,00 + 0,00 = 7.200,00.
    'value-date': ('7200.00', '0.00', '-600.00'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(YEAR_BEFORE_2026))
async def test_the_year_after_a_correction_of_a_returned_payment_is_calculated_after_any_kind_of_year_before_it(
        client_a_admin, seed_data, case):
    api = client_a_admin
    corrected, credited_2027, taken_back = YEAR_BEFORE_2026[case]
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    anna = w['anna']
    # 2025 has no payment and is finalized with 0,00; for the first case it is frozen as the engine of the assigned month did.
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    assert _paid_of(await _finalize_statement(api, run_2025), anna) == '0.00'
    if case == 'assigned-month':
        freeze_as_assigned_month_engine(run_2025, {anna: '0.00'})
    # 2026: 12 x 600,00 finalized with 7.200,00 on 01.02.2027; the December payment is returned on 10.02.2027.
    payments = await _payments_of_year(api, w, 2026)
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    assert await _paid(api, run_2026, anna) == '7200.00'
    assert _paid_of(await _finalize_statement(api, run_2026), anna) == '7200.00'
    _write_times(finalized={run_2026: FINALIZED_2027}, booked={payment: BOOKED_JANUARY_2027 for payment in payments})
    storno = await _reverse(api, payments[11])
    _write_times(booked={storno: FEBRUARY_2027})
    # 2026 is corrected on 20.02.2027.
    correction = await _correction_of(api, run_2026)
    assert await _paid(api, correction, anna) == corrected
    assert _paid_of(await _finalize_statement(api, correction), anna) == corrected
    _write_times(finalized={correction: CORRECTION_2027})
    # 2027 receives 600,00 in January. Before the fix the first case refused: 422 weg_previous_year_payments_mismatch
    # (`paid_advances`, 2026), the December payment of the replaced statement was read into the correction.
    run_2027 = await _next_statement_run(api, w, 2027, amount='7200.00')
    await _owner_payment(api, w, anna, '600.00', HV, '2027-01-05', assigned=(2027, 1))
    statement = await _compute_statement(api, run_2027)
    assert statement[anna]['paid'] == credited_2027
    assert [item['amount'] for item in statement[anna].get('takebacks') or []] == ([] if taken_back is None else [taken_back])
    assert D(corrected) + D(statement[anna]['paid']) == D('7200.00')


# ---------------------------------------------------------------------------------------------------------------
# The year before a corrected year is read as the calculation saw it, whatever happened to its own correction since
# ---------------------------------------------------------------------------------------------------------------
# The story of every case, by hand from the bank statement: Anna pays 600,00 in each month of 2026 (12 x 600,00 = 7.200,00)
# and the statement of 2026 is finalized with 7.200,00 on 01.02.2027; the December payment is returned by a Storno booked on
# 10.02.2027; 2026 is corrected and the correction is finalized on 20.02.2027; 2027 receives 600,00 in January. The bank
# kept 7.200,00 + 600,00 - 600,00 = 7.200,00, which the statements in force (the correction of 2026 and 2027) must add up to.
FIN_2025 = datetime(2026, 1, 31, 10, 0, tzinfo=UTC)
CORRECTION_2027_CREATED = datetime(2027, 2, 12, 10, 0, tzinfo=UTC)
# The correction of the year before (2025) is created and finalized before or after the correction of 2026 is finalized.
CREATED_BEFORE, FINALIZED_BEFORE = datetime(2027, 2, 5, 10, 0, tzinfo=UTC), datetime(2027, 2, 6, 10, 0, tzinfo=UTC)
CREATED_AFTER, FINALIZED_AFTER = datetime(2027, 2, 25, 10, 0, tzinfo=UTC), datetime(2027, 3, 1, 10, 0, tzinfo=UTC)
ORDERS = {  # (when the correction of 2025 is created, when it is finalized) against the finalization of the correction of 2026
    'never-corrected': (None, None),
    'finalized-before': ('before', 'before'),
    'created-before-never-finalized': ('before', None),
    'created-before-finalized-after': ('before', 'after'),
    'created-after': ('after', 'after'),
}


async def _returned_december_of_2026(api, seed_data, year_before, order):
    """Run the story above after `year_before` (None, 'value-date' or 'assigned-month': how the statement of 2025 was
    counted) and with the correction of 2025 in `order`. Returns Anna, what the correction of 2026 froze and her row of the
    statement of 2027 calculated afterwards. Every call asserts its status, so a refusal anywhere fails the test.

    The test database finalizes with the real clock, so the instants that decide are written into the rows afterwards, in
    the order the events happened.
    """
    created, finalized = order
    w = await _single_unit_weg(api, seed_data, amount='7200.00')
    anna = w['anna']
    run_2025 = None
    if year_before is not None:
        run_2025 = await _draft_run(api, w, w['plan'], 2025)
        assert _paid_of(await _finalize_statement(api, run_2025), anna) == '0.00'
        if year_before == 'assigned-month':
            freeze_as_assigned_month_engine(run_2025, {anna: '0.00'})
    payments = await _payments_of_year(api, w, 2026)
    run_2026 = await _next_statement_run(api, w, 2026, amount='7200.00')
    assert _paid_of(await _finalize_statement(api, run_2026), anna) == '7200.00'
    _write_times(finalized={run_2026: FINALIZED_2027, **({} if run_2025 is None else {run_2025: FIN_2025})},
                 booked={payment: BOOKED_JANUARY_2027 for payment in payments})
    storno = await _reverse(api, payments[11])
    _write_times(booked={storno: FEBRUARY_2027})
    corrected_2025 = None
    if created == 'before':
        corrected_2025 = await _correction_of(api, run_2025)
        if finalized == 'before':
            await _finalize_statement(api, corrected_2025)
    correction = await _correction_of(api, run_2026)
    frozen = _paid_of(await _finalize_statement(api, correction), anna)
    if created == 'after':
        corrected_2025 = await _correction_of(api, run_2025)
    if finalized == 'after':
        await _finalize_statement(api, corrected_2025)
    when = {'before': (CREATED_BEFORE, FINALIZED_BEFORE), 'after': (CREATED_AFTER, FINALIZED_AFTER)}
    _write_times(finalized={correction: CORRECTION_2027, **({} if finalized is None else {corrected_2025: when[finalized][1]})},
                 created={correction: CORRECTION_2027_CREATED, **({} if created is None else {corrected_2025: when[created][0]})})
    run_2027 = await _next_statement_run(api, w, 2027, amount='7200.00')
    await _owner_payment(api, w, anna, '600.00', HV, '2027-01-05', assigned=(2027, 1))
    return anna, frozen, (await _compute_statement(api, run_2027))[anna]


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', ['draft-left-open', 'draft-finalized-on-01-03-2027'])
async def test_a_returned_payment_is_taken_back_in_2027_when_the_year_before_had_a_draft_correction_while_2026_was_corrected(
        client_a_admin, seed_data, variant):
    # 2025 was counted by the assigned month. Its correction is created (the statement of 2025 is superseded at once) and is
    # a draft while 2026 is corrected, so the calculation of the correction of 2026 sees no statement of 2025 and carries the
    # December payment: 7.200,00. Whatever happens to the draft afterwards (left open, or finalized on 01.03.2027) 2027 reads
    # the year before as the calculation did: it takes the 600,00 back and credits 600,00 - 600,00 = 0,00 (before: no
    # take-back, 600,00 credited: 7.200,00 + 600,00 = 7.800,00 for the 7.200,00 the bank kept).
    order = ORDERS['created-before-never-finalized' if variant == 'draft-left-open' else 'created-before-finalized-after']
    anna, corrected_2026, row_2027 = await _returned_december_of_2026(client_a_admin, seed_data, 'assigned-month', order)
    assert corrected_2026 == '7200.00'
    assert row_2027['paid'] == '0.00'
    assert [item['amount'] for item in row_2027.get('takebacks') or []] == ['-600.00']
    assert D(corrected_2026) + D(row_2027['paid']) == D('7200.00')


# By hand, the figure the correction of 2026 freezes: it carries the returned December payment (11 + 1 payments of 600,00 =
# 7.200,00) unless the statement of 2025 that the calculation sees was counted by the assigned month: then the transition
# decides, the pair nets and 11 x 600,00 = 6.600,00 is frozen. The calculation sees the original of 2025 until its
# correction is created, no statement while that correction is a draft, and the correction once it is finalized.
GUARD_CASES = {('none', 'never-corrected'): '7200.00'}
GUARD_CASES.update({('value-date', order): '7200.00' for order in ORDERS})
GUARD_CASES.update({('assigned-month', 'never-corrected'): '6600.00', ('assigned-month', 'finalized-before'): '7200.00',
                    ('assigned-month', 'created-before-never-finalized'): '7200.00',
                    ('assigned-month', 'created-before-finalized-after'): '7200.00', ('assigned-month', 'created-after'): '6600.00'})


@pytest.mark.asyncio
@pytest.mark.parametrize('year_before, order', list(GUARD_CASES), ids=[f'{year}-{order}' for year, order in GUARD_CASES])
async def test_the_statements_in_force_add_up_to_what_the_bank_kept_in_every_order_of_the_correction_of_the_year_before(
        client_a_admin, seed_data, year_before, order):
    """The class: whether a correction carries a returned payment is decided from the year before as the calculation sees
    it, and the year after reproduces that decision afterwards. Whatever the order of the events, nothing refuses and the
    correction of 2026 plus 2027 give the 7.200,00 the bank kept, with the take-back exactly when the correction carried."""
    frozen_expected = GUARD_CASES[(year_before, order)]
    anna, frozen, row_2027 = await _returned_december_of_2026(
        client_a_admin, seed_data, None if year_before == 'none' else year_before, ORDERS[order])
    assert frozen == frozen_expected
    taken_back = [item['amount'] for item in row_2027.get('takebacks') or []]
    if frozen == '7200.00':
        assert (row_2027['paid'], taken_back) == ('0.00', ['-600.00'])
    else:
        assert (row_2027['paid'], taken_back) == ('600.00', [])
    assert D(frozen) + D(row_2027['paid']) == D('7200.00')
