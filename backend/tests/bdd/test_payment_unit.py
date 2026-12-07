"""An owner payment names the unit it pays (#1124), through the real API."""
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.records import create_person
from tests.bdd.world import target_url

scenarios(str(Path(__file__).resolve().parents[3] / 'features/payment_unit.feature'))

ORGANIZATION = 'Verwaltung Alpha'
UNIT_REFUSAL = {'code': 'payment_unit_not_owned', 'message': 'Der Zahler war nie Eigentümer dieser Einheit.'}


@given('a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns '
       'the Stellplatz unit 3', target_fixture='weg')
def weg(world, seed_data):
    world.actor = world.administrator_of(ORGANIZATION)
    world.actor_organization = ORGANIZATION
    user = str(seed_data['user_a_admin_id'])
    home = create(world, '/api/properties', {'name': 'WEG Gartenstraße 5', 'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Gartenstraße', 'reason': 'Synthetic payment units',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic payment units'}]}}, keyed=True)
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
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic payment units'}, keyed=True)
    account = create(world, '/api/bank-accounts', {'property_id': home['id'], 'accounting_scope_id': scope['id'],
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG Giro'})
    return {'bank': account['id'], 'units': units, 'owners': owners, 'user': user}


@given(parsers.parse('Bernd Brandt transferred 60 euros on 2 March 2026 for "{purpose}"'), target_fixture='line')
def bernd_transfer(world, weg, purpose):
    content = ('Buchungstag;Wertstellung;Betrag;Name;Verwendungszweck\n'
               f'02.03.2026;02.03.2026;60,00;Bernd Brandt;{purpose}\n').encode()
    answer = world.act('POST', f"/api/bank-accounts/{weg['bank']}/imports", params={'dry_run': 'false'},
                       files={'file': ('hausgeld.csv', content, 'text/csv')})
    assert answer.status_code == 200, world.describe_response()
    rows = world.look(world.actor, f"/api/bank-accounts/{weg['bank']}/transactions").json()['items']
    return next(row['id'] for row in rows if row['purpose'] == purpose)


def hausgeld_line(weg, amount, unit):
    return {'payment_type': 'HAUSGELD_VORSCHUSS', 'amount': amount, 'period_year': 2026, 'period_month': 3,
            'owner_profile_id': weg['owners']['Bernd Brandt'], 'unit_id': weg['units'][unit]}


@when('the manager assigns 40 euros to unit 2 and 20 euros to unit 3 as Hausgeld for March 2026')
def assign_two_units(world, weg, line):
    answer = world.act('POST', f'/api/bank-transactions/{line}/assign', json={'lines': [
        hausgeld_line(weg, '40.00', '2'), hausgeld_line(weg, '20.00', '3')]})
    assert answer.status_code == 200, world.describe_response()


@then('the bank line is assigned and its two payments name unit 2 with 40 euros and unit 3 with 20 euros')
def two_payments_name_their_units(world, weg):
    result = world.response.json()
    assert result['status'] == 'ZUGEORDNET'
    assert sorted((p['unit_id'], Decimal(p['amount']), p['status'], p['direction']) for p in result['payments']) == sorted([
        (weg['units']['2'], Decimal('40.00'), 'booked', 'IN'), (weg['units']['3'], Decimal('20.00'), 'booked', 'IN')])
    stored = world.look(world.actor, f"/api/payments?owner_profile_id={weg['owners']['Bernd Brandt']}").json()
    assert {p['id']: p['unit_id'] for p in stored} == {p['id']: p['unit_id'] for p in result['payments']}
    weg['payments'] = {p['unit_id']: p['id'] for p in result['payments']}


@when('the manager reverses the payment for unit 2')
def reverse_unit_two(world, weg):
    answer = world.act('POST', f"/api/payments/{weg['payments'][weg['units']['2']]}/reverse")
    assert answer.status_code == 201, world.describe_response()


@then('the reversal names unit 2 as well')
def reversal_names_unit_two(world, weg):
    storno = world.response.json()
    assert (storno['unit_id'], storno['direction'], Decimal(storno['amount'])) == (weg['units']['2'], 'OUT', Decimal('40.00'))


def book_hausgeld(world, weg, **unit):
    created = world.act('POST', '/api/payments', json={'bank_account_id': weg['bank'], 'direction': 'IN', 'amount': '40.00',
        'value_date': '2026-03-02', 'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2026, 'period_month': 3,
        'owner_profile_id': weg['owners']['Bernd Brandt'], **unit})
    if created.status_code == 201:
        world.act('POST', f"/api/payments/{created.json()['id']}/book")


@when('the manager books a Hausgeld payment of 40 euros from Bernd Brandt for unit 1')
def book_for_unit_one(world, weg):
    book_hausgeld(world, weg, unit_id=weg['units']['1'])


@then('the payment is refused because Bernd Brandt never owned that unit and nothing is booked')
def refused_and_nothing_booked(world, weg):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()['detail'] == UNIT_REFUSAL
    assert world.look(world.actor, f"/api/payments?owner_profile_id={weg['owners']['Bernd Brandt']}").json() == []


@when('the manager books a Hausgeld payment of 40 euros from Bernd Brandt without a unit')
def book_without_unit(world, weg):
    book_hausgeld(world, weg)


@then('the booked payment names no unit')
def booked_without_unit(world, weg):
    payment, = world.look(world.actor, f"/api/payments?owner_profile_id={weg['owners']['Bernd Brandt']}").json()
    assert (payment['status'], payment['unit_id'], Decimal(payment['amount'])) == ('booked', None, Decimal('40.00'))


@given('a draft Hausgeld payment of 40 euros from Bernd Brandt for unit 1 that was stored without the check', target_fixture='draft')
def stored_draft_for_unit_one(world, weg):
    """The API refuses this draft (#1124), so it is written to the database: what an archive or a write around the API leaves."""
    if target_url():
        pytest.skip('Writes the draft to the local disposable database; an external installation offers no such access.')
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL

    identity = str(uuid.uuid4())
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        # The account is scoped: the insert is made as the administrator, whose grants let it prepare in that scope.
        cursor.execute("SELECT set_config('app.current_org_id', organization_id::text, true), "
                       "set_config('app.current_user_id', %s, true) FROM bank_account WHERE id = %s", (weg['user'], weg['bank']))
        cursor.execute(
            "INSERT INTO payment (id, organization_id, bank_account_id, property_id, direction, amount, value_date, "
            "payment_type, owner_profile_id, period_year, period_month, unit_id, status) "
            "SELECT %s, organization_id, id, property_id, 'IN', 40, '2026-03-02', 'HAUSGELD_VORSCHUSS', %s, 2026, 3, %s, 'draft' "
            "FROM bank_account WHERE id = %s",
            (identity, weg['owners']['Bernd Brandt'], weg['units']['1'], weg['bank']))
    return identity


@when('the manager books the draft')
def book_the_draft(world, draft):
    world.act('POST', f'/api/payments/{draft}/book')


@then('the draft is refused because Bernd Brandt never owned that unit and it stays a draft')
def refused_and_still_a_draft(world, weg, draft):
    assert world.response.status_code == 422, world.describe_response()
    assert world.response.json()['detail'] == UNIT_REFUSAL
    stored = world.look(world.actor, f'/api/payments/{draft}').json()
    assert (stored['status'], stored['booked_at'], stored['unit_id']) == ('draft', None, weg['units']['1'])
