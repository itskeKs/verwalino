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

UTC = timezone.utc
FINALIZED = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
BOOKED_BEFORE = datetime(2026, 1, 10, 9, 0, tzinfo=UTC)
FEBRUARY = datetime(2026, 2, 10, 9, 0, tzinfo=UTC)  # 10:00 on 10.02.2026 in Berlin
D = Decimal


def _write_times(*, finalized=None, booked=None):
    """Set `finalized_at` of statements and `booked_at` of payments: {id: datetime} each (the clock of the test is today's)."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("ALTER TABLE settlement_run DISABLE TRIGGER USER")
        cursor.execute("ALTER TABLE payment DISABLE TRIGGER USER")
        for run, at in (finalized or {}).items():
            cursor.execute("UPDATE settlement_run SET finalized_at=%s WHERE id=%s", (at, run))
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
