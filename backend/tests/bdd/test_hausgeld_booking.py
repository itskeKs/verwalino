"""Booking the monthly Hausgeld of a finalized plan, one row per unit and month, through the real API (#186, #1126)."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person
from tests.bdd.test_weg_settlement import create_balance_world
from tests.bdd.test_weg_unit_account import book, create_brandt_world, finalize_brandt_plan

scenarios(str(Path(__file__).resolve().parents[3] / 'features/hausgeld_booking.feature'))


def offer(world, plan):
    answer = world.act('GET', f'/api/economic-plans/{plan}/hausgeld-booking')
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


def of_unit(rows, unit):
    """The offered rows of one unit by month: there is exactly one row per unit and month."""
    mine = [row for row in rows if row['unit_id'] == unit]
    assert len({row['period_month'] for row in mine}) == len(mine), 'a unit is offered once a month'
    return {row['period_month']: row for row in mine}


def booking_body(hausgeld, rows):
    return {'bank_account_id': hausgeld['bank'], 'rows': rows}


def post_booking(world, hausgeld, rows):
    return world.act('POST', f"/api/economic-plans/{hausgeld['plan']}/hausgeld-booking", json=booking_body(hausgeld, rows))


def requested(unit, payer, month, amount, value_date=None):
    return {'unit_id': unit, 'owner_profile_id': payer, 'period_year': 2026, 'period_month': month, 'amount': amount,
            'value_date': value_date or f'2026-{month:02d}-01'}


@given('Gartenstraße 5 has a finalized plan for 2026 with a monthly Hausgeld of 600 euros for Anna Berg',
       target_fixture='hausgeld')
def anna_plan(world, seed_data):
    return create_balance_world(world, seed_data)


@given('the second flat of Gartenstraße 5 belongs to Karl Weiß until 30 June 2026 and to Lena Roth from 1 July 2026',
       target_fixture='hausgeld')
def karl_and_lena(world, seed_data):
    w = create_balance_world(world, seed_data, second_owner='Karl Weiß', scope_start='2020-01-01')
    old = world.act('GET', f"/api/ownership?unit_id={w['units'][1]}").json()[0]
    answer = world.act('PATCH', f"/api/ownership/{old['id']}", json={'valid_to': '2026-06-30'})
    assert answer.status_code == 200, world.describe_response()
    person = create_person(world, 'Verwaltung Alpha', 'Lena Roth')
    buyer = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': w['units'][1], 'owner_profile_id': buyer['id'],
        'valid_from': '2026-07-01'})
    w['buyer'] = buyer['id']
    return w


@given('a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns '
       'the Stellplatz unit 3', target_fixture='hausgeld')
def brandt_weg(world, seed_data):
    return create_brandt_world(world, seed_data)


@given('the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st')
def brandt_plan(world, hausgeld):
    finalize_brandt_plan(world, hausgeld)


@when('the manager books all twelve months of unit 1 paid by Anna Berg from the bank account with January on 5 January')
def book_year(world, hausgeld):
    anna, unit = hausgeld['owners'][0], hausgeld['units'][0]
    rows = [requested(unit, anna, month, '600.00', '2026-01-05' if month == 1 else None) for month in range(1, 13)]
    answer = post_booking(world, hausgeld, rows)
    assert answer.status_code == 201, world.describe_response()


def booked_of_anna(world, hausgeld):
    answer = world.act('GET', '/api/payments', params={'owner_profile_id': hausgeld['owners'][0],
        'payment_type': 'HAUSGELD_VORSCHUSS', 'status': 'booked'})
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


@then('twelve booked payments of Anna Berg for unit 1 and 2026 exist with a total of 7200 euros')
def twelve_payments(world, hausgeld):
    payments = booked_of_anna(world, hausgeld)
    assert sorted((p['period_year'], p['period_month']) for p in payments) == [(2026, m) for m in range(1, 13)]
    assert {p['unit_id'] for p in payments} == {hausgeld['units'][0]}
    assert sum(Decimal(p['amount']) for p in payments) == Decimal('7200.00')


@then('the January payment has the value date 5 January 2026')
def january_value_date(world, hausgeld):
    january = next(p for p in booked_of_anna(world, hausgeld) if p['period_month'] == 1)
    assert january['value_date'] == '2026-01-05'


@then('the Hausgeld booking offers no open month of unit 1 any more')
def nothing_open(world, hausgeld):
    unit_one = of_unit(offer(world, hausgeld['plan']), hausgeld['units'][0])
    assert sorted(unit_one) == list(range(1, 13)) and all(row['booked'] for row in unit_one.values())


@when('the manager opens the Hausgeld booking of the plan', target_fixture='offered')
def open_booking(world, hausgeld):
    return offer(world, hausgeld['plan'])


@then('unit 2 is offered once a month with 400 euros, owed by Karl Weiß from January to June and by Lena Roth from July '
      'to December')
def transfer_offer(offered, hausgeld):
    karl, lena = hausgeld['owners'][1], hausgeld['buyer']
    unit_two = of_unit(offered, hausgeld['units'][1])
    assert sorted(unit_two) == list(range(1, 13))
    assert {row['amount'] for row in unit_two.values()} == {'400.00'}
    assert {month: row['debtor_ids'] for month, row in unit_two.items()} == {
        **{month: [karl] for month in range(1, 7)}, **{month: [lena] for month in range(7, 13)}}
    unit_one = of_unit(offered, hausgeld['units'][0])
    assert {row['amount'] for row in unit_one.values()} == {'600.00'} and len(unit_one) == 12
    assert not any(row['booked'] for row in offered)


@given('a draft Hausgeld payment of 600 euros for Anna Berg for February 2026 exists')
def february_draft(world, hausgeld):
    answer = world.act('POST', '/api/payments', json={
        'bank_account_id': hausgeld['bank'], 'direction': 'IN', 'amount': '600.00', 'value_date': '2026-02-05',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': hausgeld['owners'][0],
        'period_year': 2026, 'period_month': 2})
    assert answer.status_code == 201, world.describe_response()
    assert answer.json()['status'] == 'draft'


@given('a draft Hausgeld payment of 600 euros for Anna Berg dated 2 March 2026 without a period exists')
def march_draft_without_a_period(world, hausgeld):
    answer = world.act('POST', '/api/payments', json={
        'bank_account_id': hausgeld['bank'], 'direction': 'IN', 'amount': '600.00', 'value_date': '2026-03-02',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': hausgeld['owners'][0]})
    assert answer.status_code == 201, world.describe_response()
    assert (answer.json()['status'], answer.json()['period_year'], answer.json()['period_month']) == ('draft', None, None)


@then(parsers.parse('{month} 2026 of unit 1 is shown as a draft and no other month is'))
def a_month_is_a_draft(offered, hausgeld, month):
    unit_one = hausgeld['units'][0]
    assert {row['period_month'] for row in offered if row['unit_id'] == unit_one and row['draft']} == {
        {'February': 2, 'March': 3}[month]}
    assert not any(row['draft'] for row in offered if row['unit_id'] != unit_one)
    assert not any(row['booked'] for row in offered)


@then('booking February 2026 of unit 1 paid by Anna Berg is refused and nothing is booked')
def february_is_refused(world, hausgeld):
    answer = post_booking(world, hausgeld, [requested(hausgeld['units'][0], hausgeld['owners'][0], 2, '600.00')])
    assert answer.status_code == 409, world.describe_response()
    assert answer.json()['detail']['code'] == 'HAUSGELD_MONTH_DRAFT'
    assert booked_of_anna(world, hausgeld) == []


@then('booking March 2026 of unit 1 paid by Anna Berg is refused with the sentence for a draft without a month and '
      'nothing is booked')
def march_is_refused_without_a_promise(world, hausgeld):
    answer = post_booking(world, hausgeld, [requested(hausgeld['units'][0], hausgeld['owners'][0], 3, '600.00')])
    assert answer.status_code == 409, world.describe_response()
    detail = answer.json()['detail']
    assert detail['code'] == 'HAUSGELD_MONTH_DRAFT'
    # The draft names no month, so booked as it is it would not settle March: the sentence must not send the user to book it.
    assert detail['message'] == (
        'Für Einheit 1 gibt es zum Monat 03/2026 einen Zahlungsentwurf ohne Monat: Er wurde diesem Monat nur nach seiner '
        'Wertstellung zugeordnet, weil „Periode Jahr“ und „Periode Monat“ nicht beide ausgefüllt sind. Bei der Buchung gleicht die Zahlung '
        'zuerst aus, was der Eigentümer aus Rückzahlungen noch schuldet, und dann die älteste offene Forderung. Öffnen Sie den Entwurf unter „Zahlungen“, tragen Sie über „Bearbeiten“ Monat und '
        'Jahr ein und buchen Sie ihn dort, oder verwerfen Sie ihn und buchen Sie den Monat hier.')
    assert booked_of_anna(world, hausgeld) == []


@given('a draft Hausgeld payment of 400 euros from Karl Weiß for unit 2 for September 2026 dated 5 September exists',
       target_fixture='karls_draft')
def karls_september_draft(world, hausgeld):
    answer = world.act('POST', '/api/payments', json={
        'bank_account_id': hausgeld['bank'], 'direction': 'IN', 'amount': '400.00', 'value_date': '2026-09-05',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'owner_profile_id': hausgeld['owners'][1], 'unit_id': hausgeld['units'][1],
        'period_year': 2026, 'period_month': 9})
    assert answer.status_code == 201, world.describe_response()
    return answer.json()


@then('no month of unit 2 is shown as a draft')
def no_draft_for_unit_two(offered, hausgeld):
    assert not any(row['draft'] for row in offered)


@then("Lena Roth books September 2026 of unit 2 at 400 euros and when Karl Weiß's draft is booked September stays paid once")
def september_is_paid_once(world, hausgeld, karls_draft):
    unit_two, lena = hausgeld['units'][1], hausgeld['buyer']
    answer = post_booking(world, hausgeld, [requested(unit_two, lena, 9, '400.00')])
    assert answer.status_code == 201, world.describe_response()
    booked = world.act('POST', f"/api/payments/{karls_draft['id']}/book")
    assert booked.status_code == 200, world.describe_response()
    account = world.act('GET', f'/api/payments/mietkonto/unit/{unit_two}', params={
        'period_start': '2026-09-01', 'period_end': '2026-09-30', 'economic_plan_id': hausgeld['plan'],
        'accounting_scope_id': hausgeld['scope'], 'as_of': '2026-12-31'})
    assert account.status_code == 200, world.describe_response()
    claim = [item for item in account.json()['open_items'] if item['soll'] != '0.00']
    assert [(item['soll'], item['ist'], item['open_amount']) for item in claim] == [('400.00', '400.00', '0.00')]
    assert of_unit(offer(world, hausgeld['plan']), unit_two)[9]['booked'] is True
    again = post_booking(world, hausgeld, [requested(unit_two, lena, 9, '400.00')])
    assert again.status_code == 409 and again.json()['detail']['code'] == 'HAUSGELD_MONTH_BOOKED', world.describe_response()


@given('Gartenstraße 5 has a finalized plan for 2026 with a yearly Hausgeld of 12000 euros, 1000 euros of it for the reserve',
       target_fixture='hausgeld')
def plan_with_reserve(world, seed_data):
    # Anna Berg holds 600 and Berta Vollständig 400 of 1000 shares: 7200 and 4800 euros a year, 600 and 400 a month.
    return create_balance_world(world, seed_data, planned_cost='11000.00', planned_reserve='1000.00')


@when('the manager books all twelve months of both units from the bank account, each paid by its owner')
def book_both_units(world, hausgeld):
    rows = []
    for row in offer(world, hausgeld['plan']):
        assert len(row['debtor_ids']) == 1, 'each unit has one owner all year'
        rows.append(requested(row['unit_id'], row['debtor_ids'][0], row['period_month'], row['amount'], row['value_date']))
    assert len(rows) == 24
    answer = post_booking(world, hausgeld, rows)
    assert answer.status_code == 201, world.describe_response()


def reserve_ledger(world, hausgeld):
    answer = world.act('GET', f"/api/weg-settlements/{hausgeld['run']}/reserve-ledger")
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


@then('the Rücklagenbuch of the 2026 statement shows an Ist of 1000 euros against a Soll of 1000 euros')
def ist_equals_soll(world, hausgeld):
    ledger = reserve_ledger(world, hausgeld)
    assert (ledger['planned_contributions_total'], ledger['contributions_total']) == ('1000.00', '1000.00')


@then('the twelve bookings of Berta Vollständig carry 400 euros into the reserve, four of 33.34 euros and eight of 33.33 euros')
def second_owner_reserve(world, hausgeld):
    berta = [row for row in reserve_ledger(world, hausgeld)['entries']
             if row['kind'] == 'CONTRIBUTION' and row.get('payment_id') and row['owner_profile_id'] == hausgeld['owners'][1]]
    assert [row['amount'] for row in sorted(berta, key=lambda row: row['date'])] == ['33.34'] * 4 + ['33.33'] * 8
    assert sum(Decimal(row['amount']) for row in berta) == Decimal('400.00')


# The WEG of #1051: Anna Albers alone in unit 1, Bernd and Carla Brandt in unit 2, Bernd alone in unit 3 (40 / 40 / 20 euros a month).
BRANDT_DEBTORS = {'1': {'Anna Albers'}, '2': {'Bernd Brandt', 'Carla Brandt'}, '3': {'Bernd Brandt'}}


@then('unit 2 is offered for January to December with 40 euros each and unit 3 with 20 euros each')
def brandt_offer(offered, hausgeld):
    for unit, amount in (('1', '40.00'), ('2', '40.00'), ('3', '20.00')):
        rows = of_unit(offered, hausgeld['units'][unit])
        assert sorted(rows) == list(range(1, 13)), unit
        assert {row['amount'] for row in rows.values()} == {amount}, unit
        assert {frozenset(row['debtor_ids']) for row in rows.values()} == {
            frozenset(hausgeld['owners'][name] for name in BRANDT_DEBTORS[unit])}, unit
    assert not any(row['booked'] or row['draft'] for row in offered)


@when('the manager books January to March of unit 2 at 40 euros each paid by Carla Brandt')
def carla_books_unit_two(world, hausgeld):
    rows = [requested(hausgeld['units']['2'], hausgeld['owners']['Carla Brandt'], month, '40.00') for month in (1, 2, 3)]
    answer = post_booking(world, hausgeld, rows)
    assert answer.status_code == 201, world.describe_response()


@then('three booked payments of Carla Brandt for unit 2 exist with a total of 120 euros')
def carla_payments(world, hausgeld):
    answer = world.act('GET', '/api/payments', params={'owner_profile_id': hausgeld['owners']['Carla Brandt'],
        'payment_type': 'HAUSGELD_VORSCHUSS', 'status': 'booked'})
    assert answer.status_code == 200, world.describe_response()
    payments = answer.json()
    assert sorted(p['period_month'] for p in payments) == [1, 2, 3]
    assert {(p['unit_id'], p['amount']) for p in payments} == {(hausgeld['units']['2'], '40.00')}
    assert sum(Decimal(p['amount']) for p in payments) == Decimal('120.00')


@then('the Hausgeld account of unit 2 shows nothing open from January to March')
def unit_two_account(world, hausgeld):
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{hausgeld['units']['2']}", params={
        'period_start': '2026-01-01', 'period_end': '2026-03-31', 'economic_plan_id': hausgeld['plan'],
        'accounting_scope_id': hausgeld['scope'], 'as_of': '2026-12-31'})
    assert answer.status_code == 200, world.describe_response()
    assert {item['period_month']: item['open_amount'] for item in answer.json()['open_items']} == {
        1: '0.00', 2: '0.00', 3: '0.00'}


@then('the Hausgeld booking offers April to December of unit 2 with 40 euros each and unit 3 with 20 euros each for all '
      'twelve months')
def april_to_december(world, hausgeld):
    rows = offer(world, hausgeld['plan'])
    unit_two = of_unit(rows, hausgeld['units']['2'])
    assert {month for month, row in unit_two.items() if row['booked']} == {1, 2, 3}
    open_months = {month: row['amount'] for month, row in unit_two.items() if not row['booked']}
    assert open_months == {month: '40.00' for month in range(4, 13)}
    unit_three = of_unit(rows, hausgeld['units']['3'])
    assert not any(row['booked'] for row in unit_three.values())
    assert {row['amount'] for row in unit_three.values()} == {'20.00'} and len(unit_three) == 12


@when('the manager books March of unit 2 at 40 euros paid by Anna Albers', target_fixture='refusal')
def anna_pays_unit_two(world, hausgeld):
    return post_booking(world, hausgeld, [requested(hausgeld['units']['2'], hausgeld['owners']['Anna Albers'], 3, '40.00')])


@then('the booking is refused with „Anna Albers schuldet das Hausgeld der Einheit 2 für März 2026 nicht.“ and nothing is '
      'booked')
def refused_payer(world, hausgeld, refusal):
    assert refusal.status_code == 422, world.describe_response()
    assert refusal.json()['detail'] == {'code': 'hausgeld_payer_not_debtor',
        'message': 'Anna Albers schuldet das Hausgeld der Einheit 2 für März 2026 nicht.'}
    answer = world.act('GET', '/api/payments', params={'bank_account_id': hausgeld['bank'], 'payment_type': 'HAUSGELD_VORSCHUSS'})
    assert answer.status_code == 200 and answer.json() == [], world.describe_response()


@given('Bernd Brandt paid 40 euros for March 2026 without a unit and Carla Brandt paid 20 euros for March 2026 without a unit')
def march_without_unit(world, hausgeld):
    book(world, hausgeld, 'Bernd Brandt', '40.00', month=3)
    book(world, hausgeld, 'Carla Brandt', '20.00', month=3)


@given('Bernd Brandt paid 40 euros for March 2026 without a unit and Carla Brandt paid nothing')
def bernd_alone_without_unit(world, hausgeld):
    book(world, hausgeld, 'Bernd Brandt', '40.00', month=3)


@then('March 2026 is booked for unit 2 and for unit 3 and no other month of them is')
def march_booked_for_both(offered, hausgeld):
    for unit in ('2', '3'):
        rows = of_unit(offered, hausgeld['units'][unit])
        assert {month for month, row in rows.items() if row['booked']} == {3}, unit
    assert not any(row['booked'] for row in offered if row['unit_id'] == hausgeld['units']['1'])


@then('March 2026 is offered for unit 2 with 20 euros and is booked for unit 3')
def march_open_for_unit_two(offered, hausgeld):
    march_two = of_unit(offered, hausgeld['units']['2'])[3]
    assert (march_two['booked'], march_two['amount']) == (False, '20.00')
    assert of_unit(offered, hausgeld['units']['3'])[3]['booked'] is True
    assert not any(row['booked'] for row in offered if row['unit_id'] == hausgeld['units']['2'])
