"""The reserve part of booked Hausgeld: a payment of exactly one instalment carries the plan's reserve instalment (#1156).

A Hausgeld payment pays the instalment of one month, and the plan splits its yearly reserve into instalments of its own
(`distribute_amount`, the first cents of the remainder to the first months: 1.000,00 € is 83,34 € for January to April and
83,33 € for May to December). A payment of exactly the Hausgeld instalment of its month carries exactly that month's reserve
instalment into the Rücklage, so twelve bookings of the twelve instalments carry the yearly reserve to the cent:
4 x 83,34 € + 8 x 83,33 € = 1.000,00 €. Before, every payment used the ratio of the whole year, rounded each month alone to
83,33 € and lost 0,04 €: twelve times 83,33 € = 999,96 €. Any other amount keeps the ratio of the whole year, rounded once.

Every expected figure is worked out by hand from the plan (annual advance, reserve, months), never from the code.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from tests.test_m4_weg import (
    _book_payment, _create_and_finalize_plan, _finalize_single_run, _owner_payment, _sell_unit, _seed_weg,
    _single_unit_weg,
)

JAN_TO_APR = ['83.34'] * 4
MAY_TO_DEC = ['83.33'] * 8


async def book_months(api, plan, bank, *, owners=None, months=None, amount=None):
    """Book the offered months through „Hausgeld buchen“, with the plan's due dates and, without `amount`, its amounts.

    Each offered month of a unit is paid by its debtor `owners` names (any debtor without `owners`); a month none of them
    owes is left out. The rows are the ones requested: their `owner_profile_id` is the payer."""
    offer = (await api.get(f'/api/economic-plans/{plan}/hausgeld-booking')).json()
    rows = [{'unit_id': row['unit_id'], 'owner_profile_id': payer, 'period_year': row['period_year'],
             'period_month': row['period_month'], 'amount': amount or row['amount'], 'value_date': row['value_date']}
            for row in offer if not row['booked'] and (months is None or row['period_month'] in months)
            for payer in [next((owner for owner in row['debtor_ids'] if owners is None or owner in owners), None)]
            if payer is not None]
    response = await api.post(f'/api/economic-plans/{plan}/hausgeld-booking', json={'bank_account_id': bank, 'rows': rows})
    assert response.status_code == 201, response.text
    return rows


async def reserve_ledger(api, w, plan, *, start=None, end=None):
    response = await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': start or w.get('period_start', '2025-01-01'), 'period_end': end or w.get('period_end', '2025-12-31')})
    assert response.status_code == 201, response.text
    response = await api.get(f"/api/weg-settlements/{response.json()['id']}/reserve-ledger")
    assert response.status_code == 200, response.text
    return response.json()


def shares(ledger, owner=None):
    """The reserve part of every booked payment, by value date: (date, amount) of the CONTRIBUTION entries of payments."""
    return sorted((row['date'], row['amount']) for row in ledger['entries'] if row['kind'] == 'CONTRIBUTION'
                  and row.get('payment_id') and (owner is None or row['owner_profile_id'] == owner))


def total(rows):
    return sum((Decimal(amount) for _, amount in rows), Decimal('0.00'))


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_twelve_monthly_bookings_carry_the_whole_yearly_reserve_into_the_reserve(client_a_admin, seed_data):
    # Jahresvorschuss 12.000,00 € = Bewirtschaftung 11.000,00 € + Rücklagenzuführung 1.000,00 €, one owner: 1.000,00 € a month,
    # of it 1.000,00 / 12 = 83,333... € for the reserve: 83,34 € for January to April and 83,33 € for May to December.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00')
    offered = await book_months(api, w['plan'], w['bank'])
    assert [row['amount'] for row in offered] == ['1000.00'] * 12
    ledger = await reserve_ledger(api, w, w['plan'])
    assert [amount for _, amount in shares(ledger)] == JAN_TO_APR + MAY_TO_DEC
    assert ledger['planned_contributions_total'] == '1000.00'
    assert ledger['contributions_total'] == ledger['closing_balance'] == '1000.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_several_owners_each_carry_their_own_yearly_reserve_into_the_reserve(client_a_admin, seed_data):
    # Unit 1 (MEA 600): advance 4.800,00 € = 400,00 € a month, reserve 600,00 € = 50,00 € a month, nothing to round.
    # Unit 2 (MEA 400): advance 3.200,00 €, 3.200 / 12 = 266,666... €: 266,67 € for January to August and 266,66 € for
    # September to December; reserve 400,00 €, 400 / 12 = 33,333... €: 33,34 € for January to April, 33,33 € after.
    api = client_a_admin
    w = _seed_weg(seed_data)
    plan = await _create_and_finalize_plan(api, w, reserve='1000.00')
    offered = await book_months(api, plan, w['bank_giro'])
    assert sorted({row['amount'] for row in offered if row['owner_profile_id'] == w['owner_b']}) == ['266.66', '266.67']
    ledger = await reserve_ledger(api, w, plan)
    assert [amount for _, amount in shares(ledger, w['owner_a'])] == ['50.00'] * 12
    assert [amount for _, amount in shares(ledger, w['owner_b'])] == ['33.34'] * 4 + ['33.33'] * 8
    assert (total(shares(ledger, w['owner_a'])), total(shares(ledger, w['owner_b']))) == (Decimal('600.00'), Decimal('400.00'))
    assert ledger['contributions_total'] == ledger['planned_contributions_total'] == '1000.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_storno_takes_back_exactly_the_reserve_part_it_booked_and_the_new_booking_restores_it(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00')
    await book_months(api, w['plan'], w['bank'])
    january = next(p for p in (await api.get('/api/payments', params={'owner_profile_id': w['anna'],
        'payment_type': 'HAUSGELD_VORSCHUSS', 'status': 'booked'})).json() if p['period_month'] == 1)
    response = await api.post(f"/api/payments/{january['id']}/reverse", json={'note': 'Synthetic wrong account'})
    assert response.status_code == 201, response.text
    ledger = await reserve_ledger(api, w, w['plan'])
    # January's 83,34 € leaves again, to the cent: 1.000,00 - 83,34 = 916,66.
    assert ('2025-01-01', '-83.34') in shares(ledger)
    assert ledger['contributions_total'] == '916.66'
    await book_months(api, w['plan'], w['bank'], months={1})
    ledger = await reserve_ledger(api, w, w['plan'])
    assert ledger['contributions_total'] == '1000.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_other_amounts_than_the_instalment_keep_the_ratio_of_the_whole_year_and_a_refund_of_an_instalment_is_exact(
        client_a_admin, seed_data):
    # The ratio of the whole year is 1.000,00 / 12.000,00 = 1/12, rounded once, half a cent up. A part of an instalment, an
    # overpayment, a lump sum and a refund of another amount take it; so a lump sum of the whole year carries the whole reserve.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00')
    for amount, when, direction in [('500.00', '2025-01-02', 'IN'), ('500.00', '2025-01-20', 'IN'),
                                    ('2000.00', '2025-02-01', 'IN'), ('1000.00', '2025-03-01', 'OUT'),
                                    ('100.00', '2025-05-01', 'IN'), ('100.00', '2025-05-15', 'OUT'),
                                    ('12000.00', '2025-12-01', 'IN')]:
        await _book_payment(api, w, w['anna'], amount, 'HAUSGELD_VORSCHUSS', when, direction=direction)
    ledger = await reserve_ledger(api, w, w['plan'])
    assert shares(ledger) == [
        ('2025-01-02', '41.67'),    # 500,00 / 12 = 41,6667
        ('2025-01-20', '41.67'),    # together the 83,34 € of January's instalment
        ('2025-02-01', '166.67'),   # 2.000,00 / 12 = 166,6667
        ('2025-03-01', '-83.34'),   # a refund of exactly March's instalment takes back exactly its 83,34 €
        ('2025-05-01', '8.33'),     # 100,00 / 12 = 8,3333
        ('2025-05-15', '-8.33'),    # the refund of the same amount takes back what the payment carried
        ('2025-12-01', '1000.00'),  # 12.000,00 / 12, the lump sum of the year carries the whole reserve
    ]


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_co_owners_each_carry_their_own_yearly_reserve_into_the_reserve(client_a_admin, seed_data):
    # Anna and Carla own the unit 50 : 50: Hausgeld 6.000,00 € and reserve 500,00 € a year each, 500,00 € a month each, of
    # which 500 / 12 = 41,666... €: 41,67 € for January to August and 41,66 € for September to December, 500,00 € in the year.
    # The ratio of the whole year would give 41,67 € twelve times, 500,04 € for each and 1.000,08 € for the unit.
    # The booking offers the unit once a month, 1.000,00 €, and the full amount comes from one co-owner (#1126): here each of
    # them pays his half, Anna 500,00 € of every month first, which leaves 500,00 € of every month open for Carla.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00', co_owner=True)
    offer = (await api.get(f"/api/economic-plans/{w['plan']}/hausgeld-booking")).json()
    assert [(row['unit_id'], row['amount']) for row in offer] == [(w['unit'], '1000.00')] * 12
    first = await book_months(api, w['plan'], w['bank'], owners={w['anna']}, amount='500.00')
    second = await book_months(api, w['plan'], w['bank'], owners={w['carla']})
    assert [row['amount'] for row in first + second] == ['500.00'] * 24
    assert [row['owner_profile_id'] for row in first + second] == [w['anna']] * 12 + [w['carla']] * 12
    ledger = await reserve_ledger(api, w, w['plan'])
    for owner in (w['anna'], w['carla']):
        assert [amount for _, amount in shares(ledger, owner)] == ['41.67'] * 8 + ['41.66'] * 4
        assert total(shares(ledger, owner)) == Decimal('500.00')
    assert ledger['contributions_total'] == ledger['planned_contributions_total'] == '1000.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_unit_that_changes_owner_carries_the_instalments_of_the_plan_whoever_pays(client_a_admin, seed_data):
    # Anna owns the unit until 30 June, Bernd from 1 July; the unit's instalments are the same for both:
    # Anna 4 x 83,34 + 2 x 83,33 = 500,02 €, Bernd 6 x 83,33 = 499,98 €, together 1.000,00 €.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00')
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await book_months(api, w['plan'], w['bank'])
    ledger = await reserve_ledger(api, w, w['plan'])
    assert total(shares(ledger, w['anna'])) == Decimal('500.02')
    assert total(shares(ledger, bernd)) == Decimal('499.98')
    assert ledger['contributions_total'] == '1000.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_plan_of_three_months_carries_its_reserve_in_three_instalments(client_a_admin, seed_data):
    # July to September: advance 3.100,00 € = 1.033,34 + 1.033,33 + 1.033,33, reserve 100,00 € = 33,34 + 33,33 + 33,33.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, period_start='2025-07-01', period_end='2025-09-30',
                               amount='3000.00', reserve='100.00')
    offered = await book_months(api, w['plan'], w['bank'])
    assert [row['amount'] for row in offered] == ['1033.34', '1033.33', '1033.33']
    ledger = await reserve_ledger(api, w, w['plan'])
    assert shares(ledger) == [('2025-07-01', '33.34'), ('2025-08-01', '33.33'), ('2025-09-01', '33.33')]
    assert ledger['contributions_total'] == ledger['planned_contributions_total'] == '100.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_plan_without_reserve_carries_nothing_and_leaves_no_payment_unassigned(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='12000.00', reserve='0.00')
    await book_months(api, w['plan'], w['bank'])
    ledger = await reserve_ledger(api, w, w['plan'])
    assert shares(ledger) == [(f'2025-{month:02d}-01', '0.00') for month in range(1, 13)]
    assert not any(row['kind'] == 'UNASSIGNED' for row in ledger['entries'])
    assert ledger['contributions_total'] == ledger['planned_contributions_total'] == '0.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_payment_of_a_month_outside_the_plan_keeps_the_ratio_of_the_whole_year(client_a_admin, seed_data):
    # December 2024 is no instalment of the plan 2025: 1.000,00 x 1.000,00 / 12.000,00 = 83,33 (arrears paid in January).
    # A payment without a month pays the month of its value date: 5 March is the March instalment, 83,34 €.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00')
    await _owner_payment(api, w, w['anna'], '1000.00', 'HAUSGELD_VORSCHUSS', '2025-01-10', assigned=(2024, 12))
    await _owner_payment(api, w, w['anna'], '1000.00', 'HAUSGELD_VORSCHUSS', '2025-03-05')
    ledger = await reserve_ledger(api, w, w['plan'])
    assert shares(ledger) == [('2025-01-10', '83.33'), ('2025-03-05', '83.34')]
    assert not any(row['kind'] == 'UNASSIGNED' for row in ledger['entries'])


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_finalized_statement_keeps_the_reserve_it_froze(client_a_admin, seed_data):
    # The ledger of a finalized statement is read from its snapshot, never derived again: what the Jahresabrechnung froze with
    # its twelve bookings is what it shows afterwards, also when a payment is booked or stornoed later.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, amount='11000.00', reserve='1000.00')
    await book_months(api, w['plan'], w['bank'])
    statement = await _finalize_single_run(api, w, [w['anna']])
    frozen = (await api.get(f"/api/weg-settlements/{statement['id']}/reserve-ledger")).json()
    assert frozen['frozen'] and frozen['contributions_total'] == frozen['closing_balance'] == '1000.00'
    assert [amount for _, amount in shares(frozen)] == JAN_TO_APR + MAY_TO_DEC
    await _book_payment(api, w, w['anna'], '100.00', 'HAUSGELD_VORSCHUSS', '2025-12-20')
    assert (await api.get(f"/api/weg-settlements/{statement['id']}/reserve-ledger")).json() == frozen
