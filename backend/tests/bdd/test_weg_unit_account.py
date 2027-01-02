"""The Hausgeld account is kept per unit (#1125), through the real API."""
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person
from tests.financial_coverage_helpers import attest_fixture

scenarios(str(Path(__file__).resolve().parents[3] / 'features/weg_unit_account.feature'))

ORGANIZATION = 'Verwaltung Alpha'
MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November',
          'December']
COUNTS = {'two': 2, 'four': 4}


def iso(text, default_year=2026):
    """"15 July 2026" (the year may be left out) as 2026-07-15."""
    day, month, *year = text.split()
    return f"{int(year[0]) if year else default_year}-{MONTHS.index(month) + 1:02d}-{int(day):02d}"


def create_brandt_world(world, seed_data):
    """The WEG of #1051: Anna Albers alone in unit 1, Bernd and Carla Brandt (50 : 50) in unit 2, Bernd alone in unit 3."""
    world.actor = world.administrator_of(ORGANIZATION)
    world.actor_organization = ORGANIZATION
    user = str(seed_data['user_a_admin_id'])
    home = create(world, '/api/properties', {'name': 'WEG Gartenstraße 5', 'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Gartenstraße', 'reason': 'Synthetic unit account',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic unit account'}]}}, keyed=True)
    units = {number: create(world, '/api/units', {'property_id': home['id'], 'number': number, 'usage_type': usage,
        'mea': mea, 'area': '100'})['id'] for number, usage, mea in (('1', 'WOHNUNG', '400'), ('2', 'WOHNUNG', '400'),
        ('3', 'STELLPLATZ', '200'))}
    owners = {name: create(world, '/api/owner-profiles', {'person_id': create_person(world, ORGANIZATION, name).id})['id']
              for name in ('Anna Albers', 'Bernd Brandt', 'Carla Brandt')}
    for unit, name, share in (('1', 'Anna Albers', None), ('2', 'Bernd Brandt', '50'), ('2', 'Carla Brandt', '50'),
                              ('3', 'Bernd Brandt', None)):
        create(world, '/api/ownership', {'unit_id': units[unit], 'owner_profile_id': owners[name],
            'valid_from': '2020-01-01', **({'mea_share': share} if share else {})})
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Gartenstraße', 'valid_from': '2026-01-01', 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic unit account'}, keyed=True)
    account = create(world, '/api/bank-accounts', {'property_id': home['id'], 'accounting_scope_id': scope['id'],
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG Giro'})
    return {'property': home['id'], 'scope': scope['id'], 'bank': account['id'], 'units': units, 'owners': owners,
            'user': user}


@given('a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns '
       'the Stellplatz unit 3', target_fixture='weg')
def weg(world, seed_data):
    return create_brandt_world(world, seed_data)


def finalize_brandt_plan(world, weg, annual="1200.00"):
    """The Wirtschaftsplan 2026 of 1.200,00 EUR by MEA, Hausgeld 40,00 / 40,00 / 20,00 EUR a month, due on the 1st."""
    basis = {'property_id': weg['property'], 'accounting_scope_id': weg['scope']}
    plan = create(world, '/api/economic-plans', {**basis, 'plan_year': 2026, 'period_start': '2026-01-01',
        'period_end': '2026-12-31', 'monthly_due_day': 1})
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung', 'planned_amount': annual,
        'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert answer.status_code == 200, world.describe_response()
    weg['plan'] = plan['id']


@given('the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st')
def finalized_plan(world, weg):
    finalize_brandt_plan(world, weg)


def book(world, weg, who, amount, *, payment_type='HAUSGELD_VORSCHUSS', month=None, value_date=None, unit=None):
    payment = {'bank_account_id': weg['bank'], 'direction': 'IN', 'amount': amount, 'payment_type': payment_type,
               'owner_profile_id': weg['owners'][who],
               'value_date': value_date or f"2026-{month:02d}-02", **({'unit_id': weg['units'][unit]} if unit else {}),
               **({'period_year': 2026, 'period_month': month} if month else {})}
    created = create(world, '/api/payments', payment)
    answer = world.act('POST', f"/api/payments/{created['id']}/book")
    assert answer.status_code == 200, world.describe_response()
    return created['id']


@given(parsers.parse('Bernd Brandt paid 40 euros for March 2026 naming unit 2 and Carla Brandt paid nothing'))
def bernd_names_unit_two(world, weg):
    book(world, weg, 'Bernd Brandt', '40.00', month=3, unit='2')


@given('Bernd Brandt paid 40 euros for January 2026 without a unit and Carla Brandt paid 20 euros for January 2026 without a unit')
def january_without_unit(world, weg):
    book(world, weg, 'Bernd Brandt', '40.00', month=1)
    book(world, weg, 'Carla Brandt', '20.00', month=1)


@given('Bernd Brandt paid 60 euros for March 2026 without a unit and Carla Brandt paid nothing')
def sixty_without_unit(world, weg):
    book(world, weg, 'Bernd Brandt', '60.00', month=3)


@given('Bernd Brandt paid 40 euros for March 2026 without a unit and the manager reversed that payment')
def paid_and_reversed(world, weg):
    payment = book(world, weg, 'Bernd Brandt', '40.00', month=3)
    answer = world.act('POST', f'/api/payments/{payment}/reverse')
    assert answer.status_code == 201, world.describe_response()


def special_levy(world, weg, due_date):
    """A levy of 1.000,00 EUR by MEA with its own meeting and Beschluss."""
    meeting = create(world, '/api/meetings', {'property_id': weg['property'], 'meeting_date': '2026-05-15',
        'meeting_type': 'ORDENTLICH', 'location': 'Gemeinschaftsraum Gartenstraße 5'})
    for title in ('Begrüßung', 'Bericht der Verwaltung', 'Dachreparatur'):
        agenda = create(world, f"/api/meetings/{meeting['id']}/agenda", {'meeting_id': meeting['id'], 'title': title})
    assert world.act('POST', f"/api/meetings/{meeting['id']}/hold").status_code == 200
    resolution = create(world, '/api/meetings/resolutions', {'meeting_id': meeting['id'], 'agenda_item_id': agenda['id'],
        'wording': 'Dachreparatur durch Sonderumlage von 1.000,00 € finanzieren.',
        'votes_yes': 2, 'votes_no': 0, 'votes_abstain': 0, 'result': 'ANGENOMMEN'})
    create(world, f"/api/meetings/resolutions/{resolution['id']}/register", {})
    create(world, '/api/special-levies', {'property_id': weg['property'], 'accounting_scope_id': weg['scope'],
        'amount': '1000.00', 'due_date': due_date, 'resolution_id': resolution['id']})


@given(parsers.parse('a special levy of 1000 euros due on {day} is allocated by MEA'))
def levy(world, weg, day):
    special_levy(world, weg, iso(day))


@given('a second special levy of 1000 euros due on 1 September 2026 is allocated by MEA')
def second_levy(world, weg):
    special_levy(world, weg, '2026-09-01')


@given('Bernd Brandt paid 400 euros Sonderzahlung for June 2026 without a unit and Carla Brandt paid 200 euros')
def levy_paid(world, weg):
    book(world, weg, 'Bernd Brandt', '400.00', payment_type='SONDERZAHLUNG', month=6, value_date='2026-06-03')
    book(world, weg, 'Carla Brandt', '200.00', payment_type='SONDERZAHLUNG', month=6, value_date='2026-06-03')


@given('Bernd Brandt paid 400 euros Sonderzahlung on 15 July 2026 without a period and without a unit')
def levy_paid_late_by_bernd(world, weg):
    book(world, weg, 'Bernd Brandt', '400.00', payment_type='SONDERZAHLUNG', value_date='2026-07-15')


@given(parsers.parse('Bernd Brandt paid 400 euros Sonderzahlung on {day} without a period and without a unit and Carla Brandt '
                     'paid 200 euros the same way'))
def levy_paid_late(world, weg, day):
    book(world, weg, 'Bernd Brandt', '400.00', payment_type='SONDERZAHLUNG', value_date=iso(day))
    book(world, weg, 'Carla Brandt', '200.00', payment_type='SONDERZAHLUNG', value_date=iso(day))


@given('Bernd Brandt paid 500 euros Sonderzahlung on 15 July 2026 without a period and without a unit')
def levy_paid_late_more(world, weg):
    book(world, weg, 'Bernd Brandt', '500.00', payment_type='SONDERZAHLUNG', value_date='2026-07-15')


@given('Bernd Brandt paid 400 euros Sonderzahlung on 15 July 2026 without a period and without a unit and the manager '
       'reversed that payment')
def levy_paid_late_and_reversed(world, weg):
    payment = book(world, weg, 'Bernd Brandt', '400.00', payment_type='SONDERZAHLUNG', value_date='2026-07-15')
    answer = world.act('POST', f'/api/payments/{payment}/reverse')
    assert answer.status_code == 201, world.describe_response()


def overdue_items(world, weg, day):
    """The number of overdue items the Fristenmonitor counts for the Abrechnungskreis on `day`."""
    answer = world.act('GET', '/api/fristen', params={'reference_date': day, 'accounting_scope_id': weg['scope']})
    assert answer.status_code == 200, world.describe_response()
    row = next(item for item in answer.json() if item['kind'] == 'OFFENE_POSTEN')
    if row['status'] == 'OK':
        return 0
    assert row['status'] == 'OVERDUE', row
    return int(row['detail'].split()[0])


@given(parsers.parse('the Fristenmonitor of {day} reports a positive open-item count marked as overdue'), target_fixture='overdue_before')
def overdue_before(world, weg, day):
    count = overdue_items(world, weg, iso(day))
    assert count > 0
    return count


@when(parsers.parse('the manager opens the Hausgeld account of unit {unit} from {start} to {end}'), target_fixture='account')
def open_account(world, weg, unit, start, end):
    first, last = iso(start), iso(end)
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{weg['units'][unit]}", params={
        'period_start': first, 'period_end': last, 'economic_plan_id': weg['plan'], 'accounting_scope_id': weg['scope'],
        'as_of': '2026-12-31'})
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


def open_of(account, *, payment_type='HAUSGELD_VORSCHUSS'):
    return {item['period_month']: Decimal(item['open_amount']) for item in account['open_items']
            if item['payment_type'] == payment_type}


@then('the account names Bernd Brandt and Carla Brandt as its owners')
def names_owners(account, weg):
    assert {owner['owner_profile_id'] for owner in account['owners']} == {
        weg['owners']['Bernd Brandt'], weg['owners']['Carla Brandt']}
    assert all(owner['valid_from'] == '2020-01-01' and owner['valid_to'] is None for owner in account['owners'])


@then('the account shows 40 euros open for January and for February and nothing open for March')
def unit_two_open(account):
    assert open_of(account) == {1: Decimal('40.00'), 2: Decimal('40.00'), 3: Decimal('0.00')}
    assert {Decimal(item['soll']) for item in account['open_items']} == {Decimal('40.00')}


@then('the account shows 20 euros open for each of January, February and March')
def unit_three_open(account):
    assert open_of(account) == {1: Decimal('20.00'), 2: Decimal('20.00'), 3: Decimal('20.00')}


@then(parsers.parse('the account shows nothing open for January and a Soll of {soll} euros'))
def nothing_open_with_soll(account, soll):
    assert open_of(account) == {1: Decimal('0.00')}
    assert [Decimal(item['soll']) for item in account['open_items']] == [Decimal(soll)]


@then('the account shows 10 euros open for March')
def ten_open(account):
    assert open_of(account) == {3: Decimal('10.00')}


@then('the account shows a credit of 10 euros for March')
def ten_credit(account):
    assert open_of(account) == {3: Decimal('-10.00')}


@then('the account shows 40 euros open for March')
def forty_open(account):
    assert open_of(account) == {3: Decimal('40.00')}


@then('the account shows 20 euros open for March')
def twenty_open(account):
    assert open_of(account) == {3: Decimal('20.00')}


@then(parsers.parse('the levy of the account is settled with {amount} euros'))
def levy_settled(account, amount):
    levies = [item for item in account['open_items'] if item['payment_type'] == 'SONDERZAHLUNG']
    assert [(item['soll'], item['ist'], item['open_amount']) for item in levies] == [(f'{amount}.00',) * 2 + ('0.00',)]


@then('the account holds no credit that names no period')
def no_credit_without_period(account):
    assert [item for item in account['open_items'] if item['period_year'] is None] == []


@then('the account has a settled levy and a separate credit of 50 euros')
def levy_with_surplus(account):
    # Only the open amount goes to the levy, the excess has no period.
    levies = [item for item in account['open_items'] if item['payment_type'] == 'SONDERZAHLUNG' and item['period_year']]
    assert [(item['soll'], item['ist'], item['open_amount']) for item in levies] == [('200.00', '200.00', '0.00')]
    separate_credit(account, 50)


@then('the levy of the account is open with 200 euros')
def levy_open(account):
    levies = [item for item in account['open_items'] if item['payment_type'] == 'SONDERZAHLUNG']
    assert [(item['soll'], item['ist'], item['open_amount']) for item in levies] == [('200.00', '0.00', '200.00')]


@then(parsers.parse('the Fristenmonitor of {day} counts {count} overdue items fewer'))
def overdue_after(world, weg, overdue_before, day, count):
    # The levies of the units 2 and 3 are settled; the levy of unit 1 (Anna Albers) and every month of Hausgeld stay.
    assert overdue_before > COUNTS[count]
    assert overdue_items(world, weg, iso(day)) == overdue_before - COUNTS[count]


@then(parsers.parse('both levies of the account are settled with {amount} euros'))
def both_levies_settled(account, amount):
    levies = [item for item in account['open_items'] if item['payment_type'] == 'SONDERZAHLUNG']
    assert [(item['period_month'], item['soll'], item['ist'], item['open_amount']) for item in levies] == [
        (6, f'{amount}.00', f'{amount}.00', '0.00'), (9, f'{amount}.00', f'{amount}.00', '0.00')]


@given(parsers.parse('Bernd Brandt transferred 60 euros on 2 March 2026 for "{purpose}"'), target_fixture='line')
def bernd_transfer(world, weg, purpose):
    content = ('Buchungstag;Wertstellung;Betrag;Name;Verwendungszweck\n'
               f'02.03.2026;02.03.2026;60,00;Bernd Brandt;{purpose}\n').encode()
    answer = world.act('POST', f"/api/bank-accounts/{weg['bank']}/imports", params={'dry_run': 'false'},
                       files={'file': ('hausgeld.csv', content, 'text/csv')})
    assert answer.status_code == 200, world.describe_response()
    rows = world.look(world.actor, f"/api/bank-accounts/{weg['bank']}/transactions").json()['items']
    return next(row['id'] for row in rows if row['purpose'] == purpose)


@when('the manager looks at the suggestion for the bank line', target_fixture='suggestion')
def look_at_suggestion(world, weg, line):
    answer = world.look(world.actor, f"/api/bank-transactions?bank_account_id={weg['bank']}&status=NEU")
    assert answer.status_code == 200, answer.text
    rows = answer.json()['items']
    suggestions = next(row for row in rows if row['id'] == line)['suggestions']
    assert len(suggestions) == 1, suggestions
    return suggestions[0]


@then('the suggestion names unit 2 with 40 euros and unit 3 with 20 euros')
def suggestion_names_units(weg, suggestion):
    assert sorted((l['unit_id'], l['amount'], l['owner_profile_id']) for l in suggestion['lines']) == sorted([
        (weg['units']['2'], '40.00', weg['owners']['Bernd Brandt']), (weg['units']['3'], '20.00', weg['owners']['Bernd Brandt'])])
    assert suggestion['unallocated_amount'] == '0.00'


@when('the manager accepts the suggestion as it stands')
def accept_suggestion(world, line, suggestion):
    lines = [{'payment_type': l['payment_type'], 'amount': l['amount'], 'period_year': l['period_year'],
              'period_month': l['period_month'], 'owner_profile_id': l['owner_profile_id'], 'unit_id': l['unit_id']}
             for l in suggestion['lines']]
    answer = world.act('POST', f'/api/bank-transactions/{line}/assign', json={'lines': lines})
    assert answer.status_code == 200, world.describe_response()


@then('the booked payments name unit 2 with 40 euros and unit 3 with 20 euros')
def booked_payments_name_units(world, weg):
    payments = world.response.json()['payments']
    assert sorted((p['unit_id'], p['amount'], p['status']) for p in payments) == sorted([
        (weg['units']['2'], '40.00', 'booked'), (weg['units']['3'], '20.00', 'booked')])


def pay_through(world, weg, unit, last, amount):
    rows = [{'unit_id': weg['units'][unit], 'owner_profile_id': weg['owners']['Bernd Brandt'],
             'period_year': 2026, 'period_month': month, 'amount': amount, 'value_date': f'2026-{month:02d}-01'}
            for month in range(1, last + 1)]
    answer = world.act('POST', f"/api/economic-plans/{weg['plan']}/hausgeld-booking",
                       json={'bank_account_id': weg['bank'], 'rows': rows})
    assert answer.status_code == 201, world.describe_response()


@given('the Hausgeld of units 2 and 3 has been paid through October')
def paid_before_levies(world, weg):
    # Earlier Hausgeld would otherwise compete with the levies.
    pay_through(world, weg, '2', 10, '40.00')
    pay_through(world, weg, '3', 10, '20.00')


@given('the Hausgeld of unit 3 has been paid through July')
def paid_through_july(world, weg):
    pay_through(world, weg, '3', 7, '20.00')


@given('the annual plan of 2400 euros leaves June as the first unpaid month of unit 3')
def june_first(world, weg):
    # 2400 × 200/1000 ÷ 12 = 40 per month on the Stellplatz.
    finalize_brandt_plan(world, weg, '2400.00')
    pay_through(world, weg, '3', 5, '40.00')


@given(parsers.parse('Bernd Brandt paid {amount:d} euros without a period for unit 3 on {day}'))
def named_receipt(world, weg, amount, day):
    book(world, weg, 'Bernd Brandt', f'{amount}.00', unit='3', payment_type='SONDERZAHLUNG', value_date=iso(day))


@then(parsers.parse('the June and July levies show {june:d} and {july:d} euros open'))
def levy_balances(account, june, july):
    assert [(i['period_month'], Decimal(i['soll']), Decimal(i['ist']), Decimal(i['open_amount']))
            for i in account['open_items'] if i['payment_type'] == 'SONDERZAHLUNG' and i['period_year']] == [
        (6, 200, 200 - june, june), (7, 200, 200 - july, july)]


@then(parsers.parse('the account holds a single credit of {amount:d} euros without a period'))
def separate_credit(account, amount):
    assert [(Decimal(i['ist']), Decimal(i['open_amount'])) for i in account['open_items']
            if i['period_year'] is None] == [(amount, -amount)]


def levy_notice(world, weg):
    return world.act('POST', '/api/dunning/owner', json={
        'unit_id': weg['units']['3'], 'economic_plan_id': weg['plan'], 'accounting_scope_id': weg['scope'],
        'period_start': '2026-06-01', 'period_end': '2026-07-31', 'reference_date': '2026-08-15'})


@then('no overdue amount can be dunned for unit 3')
def no_notice(world, weg):
    answer = levy_notice(world, weg)
    assert answer.status_code == 422, world.describe_response()
    assert 'keine überfälligen Beträge' in answer.json()['detail']


@then('a notice for unit 3 demands 50 euros for June and 200 euros for July')
def partial_notice(world, weg):
    answer = levy_notice(world, weg)
    assert answer.status_code == 201, world.describe_response()
    assert [(i['payment_type'], i['period_month'], i['open_amount']) for i in answer.json()['included_items']] == [
        ('SONDERZAHLUNG', 6, '50.00'), ('SONDERZAHLUNG', 7, '200.00')]


@then('June shows 40 euros paid for Hausgeld and 60 euros paid toward the levy with 140 euros open')
def mixed_june(account):
    assert {i['payment_type']: (Decimal(i['ist']), Decimal(i['open_amount'])) for i in account['open_items']} == {
        'HAUSGELD_VORSCHUSS': (40, 0), 'SONDERZAHLUNG': (60, 140)}
