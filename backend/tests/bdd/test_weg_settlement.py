"""The issue #204 hand calculation through real HTTP and PDF output."""
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, when, then, scenario, scenarios, parsers

from tests.weg_statement import statement_block
from tests.bdd.steps.browser_common import assert_touch_target, capture_amount_form, choose, fill_date, hung_table, native, pressed_box, resize_window, confirm_in_app, value_cell
from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.cost_payment import pay_cost
from tests.bdd.steps.records import create_person
from tests.financial_coverage_helpers import attest_fixture
from tests.test_reserve_ledger import pdf_text
from tests.bdd.world import target_url
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

FEATURE = str(Path(__file__).resolve().parents[3] / 'features/weg_settlement.feature')
# Each scenario creates a property of its own; together they exceed the hosted allowance of 20, so the
# records are released after every scenario instead of once per feature.
pytestmark = pytest.mark.usefixtures('period_data_cleanup')


@pytest.mark.skipif(bool(target_url()), reason='ASGI response-start observation needs the in-process app and test DB')
@scenario(FEATURE, 'Saved WEG drafts are readable as soon as their success response starts')
def test_saved_weg_drafts_are_readable_as_soon_as_their_success_response_starts():
    pass


scenarios(FEATURE)
scenarios(str(Path(__file__).resolve().parents[3] / "features/journeys/weg_unit_statement.feature"))


@when('I save ten 600 euro Hausgeld drafts dated 5 January 2026 and a new plan and annual settlement')
def immediately_readable_saves(world, weg_balance, app_rw_session, seed_data):
    from sqlalchemy import text
    from tests.write_response_support import create_visible_draft

    w = weg_balance
    world.run(app_rw_session.execute(text("SELECT set_config('app.current_org_id', :org, true)"),
                                     {'org': str(seed_data['org_a_id'])}))
    world.run(app_rw_session.execute(text("SELECT set_config('app.current_user_id', :actor, true)"),
                                     {'actor': str(seed_data['user_a_admin_id'])}))
    for _ in range(10):
        world.run(create_visible_draft(world.actor, app_rw_session, '/api/payments', {
            'bank_account_id': w['bank'],
            'owner_profile_id': w['owners'][0], 'direction': 'IN', 'amount': '600.00',
            'value_date': '2026-01-05', 'payment_type': 'HAUSGELD_VORSCHUSS'}, 'payment'))
    period = {'property_id': w['property'], 'accounting_scope_id': w['scope'],
              'period_start': '2026-01-01', 'period_end': '2026-12-31'}
    world.run(create_visible_draft(world.actor, app_rw_session, '/api/economic-plans',
                                  {**period, 'plan_year': 2026}, 'economic_plan'))
    world.run(create_visible_draft(world.actor, app_rw_session, '/api/weg-settlements',
                                  {**period, 'economic_plan_id': w['plan']}, 'settlement_run'))
    w['immediate_saves'] = 12


@then('every new detail is readable before its save response is cleaned up')
def all_saves_readable(weg_balance):
    assert weg_balance['immediate_saves'] == 12


@when('I save ten Hausgeld payments and a plan and annual settlement through the UI')
def saved_details_browser(browser_world, world, weg_balance):
    import re
    from playwright.async_api import expect

    b, w = browser_world, weg_balance
    details = []

    async def save_and_read(prefix):
        pattern = re.compile(rf'{prefix}/[0-9a-f-]+$')
        async with b.page.expect_response(lambda response: response.request.method == 'GET'
                                         and pattern.search(response.url)) as first_detail:
            await b.page.get_by_role('button', name='Anlegen', exact=True).click()
        response = await first_detail.value
        details.append(response.status)
        assert response.status == 200, await response.text()
        return (await response.json())['id']

    async def payments_and_plan():
        for _ in range(10):
            await b.visit('/zahlungen')
            await b.page.get_by_role('button', name='+ Neue Zahlung', exact=True).click()
            await b.select('Bankkonto *', w['bank'])
            await b.select('Zahlungstyp *', 'HAUSGELD_VORSCHUSS')
            await b.select('Eigentümer *', w['owners'][0])
            await b.page.get_by_label('Betrag *', exact=True).fill('600.00')
            await fill_date(b.page.get_by_label('Wertstellungsdatum *', exact=True), '2026-01-05')
            await save_and_read('/api/payments')
            await expect(b.page.get_by_role('button', name='Buchen', exact=True)).to_be_visible()
            await expect(b.page.get_by_role('heading', name='Zahlung Entwurf')).to_be_visible()
            await expect(b.page.get_by_role('row', name='Betrag 600,00 €', exact=True)).to_be_visible()

        await b.visit('/wirtschaftsplaene')
        await b.page.get_by_role('button', name='+ Neuer Wirtschaftsplan', exact=True).click()
        await b.select('WEG-Objekt *', w['property'])
        await b.page.get_by_label('Wirtschaftsjahr *', exact=True).fill('2026')
        await b.select('Abrechnungskreis', w['scope'])
        await fill_date(b.page.get_by_label('Zeitraum von *', exact=True), '2026-01-01')
        await fill_date(b.page.get_by_label('Zeitraum bis *', exact=True), '2026-12-31')
        plan = await save_and_read('/api/economic-plans')
        await expect(b.page.get_by_role('heading', name='Wirtschaftsplan 2026 Entwurf')).to_be_visible()
        return plan

    plan = b.run(payments_and_plan())
    # Finalization is a prerequisite for the settlement, not the UI behavior
    # under test. Reuse the existing domain fixture and real API.
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': '12000.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan, values))
    finalized = world.act('POST', f'/api/economic-plans/{plan}/finalize', json=values)
    assert finalized.status_code == 200, finalized.text

    async def settlement():
        await b.visit('/weg-abrechnungen')
        await b.page.get_by_role('button', name='+ Neue WEG-Abrechnung', exact=True).click()
        await b.select('WEG-Objekt *', w['property'])
        await b.select('Wirtschaftsplan (Soll) *', plan)
        await save_and_read('/api/weg-settlements')
        await expect(b.page.get_by_role('heading', name='WEG-Jahresabrechnung Entwurf')).to_be_visible()

    b.run(settlement())
    w['first_ui_details'] = details


@then('all first detail requests succeeded and every payment offered booking')
def first_ui_details(weg_balance):
    assert weg_balance['first_ui_details'] == [200] * 12


@given("Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros", target_fixture='weg_balance')
def weg_balance(world, seed_data):
    return create_balance_world(world, seed_data)


@given("Anna-Katharina Freifrau von Hohenzollern-Sigmaringen has Anna's WEG plan and costs", target_fixture='weg_balance')
def long_owner_balance(world, seed_data):
    return create_balance_world(world, seed_data, owner_name='Anna-Katharina Freifrau von Hohenzollern-Sigmaringen')


@given("Anna Berg's WEG has a second owner with a long unbroken name and a long receipt filename", target_fixture='weg_balance')
def long_review_world(world, seed_data):
    return create_balance_world(world, seed_data, second_owner='Berta ' + 'W' * 45, receipt_name='R' * 76 + '.pdf')


def create_balance_world(world, seed_data, *, cost_period_end='2026-12-31', owner_name='Anna Berg', second_owner='Berta Vollständig',
                         scope_start='2026-01-01', monthly_due_day=1, actual_cost='10666.67',
                         planned_cost='12000.00', planned_reserve='0.00', receipt_name=None):
    world.actor = world.administrator_of('Verwaltung Alpha')
    world.actor_organization = 'Verwaltung Alpha'
    user = str(seed_data['user_a_admin_id'])
    home = create(world, '/api/properties', {'name': 'WEG Gartenstraße 5',
        'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Gartenstraße', 'reason': 'Synthetic settlement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic settlement'}]}}, keyed=True)
    owners, units = [], []
    for number, mea, name in [('1', '600', owner_name), ('2', '400', second_owner)]:
        unit = create(world, '/api/units', {'property_id': home['id'], 'number': number,
            'usage_type': 'WOHNUNG', 'mea': mea, 'area': '100'})
        units.append(unit['id'])
        person = create_person(world, 'Verwaltung Alpha', name)
        owner = create(world, '/api/owner-profiles', {'person_id': person.id})
        create(world, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'],
            'valid_from': '2020-01-01'})
        owners.append(owner['id'])
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Gartenstraße', 'valid_from': scope_start, 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic settlement'}, keyed=True)
    basis = {'property_id': home['id'], 'accounting_scope_id': scope['id']}
    account = create(world, '/api/bank-accounts', {**basis, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG Giro'})
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'GARTENPFLEGE')
    cost = create(world, '/api/cost-entries', {**basis, 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': None if receipt_name else 'RE-GARTEN',
        'invoice_date': '2026-02-01', 'service_period_from': '2026-01-01',
        'service_period_to': cost_period_end, 'gross_amount': actual_cost,
        'owner_distribution_key': 'MEA',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL'})
    if receipt_name:
        from tests.declaration_fixtures import make_text_pdf
        receipt = world.act('POST', '/api/invoice-documents/upload', data={'cost_entry_id': cost['id']},
                            files={'file': (receipt_name, make_text_pdf('Gartenpflege 10666,67 EUR'), 'application/pdf')})
        assert receipt.status_code == 201, receipt.text
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    pay_cost(world, account['id'], cost['id'], actual_cost, '2026-02-03')  # charged in the year it was paid (#903)
    plan = create(world, '/api/economic-plans', {**basis, 'plan_year': 2026,
        'period_start': '2026-01-01', 'period_end': '2026-12-31', 'monthly_due_day': monthly_due_day})
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': planned_cost, 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': planned_reserve}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
    response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    run = create(world, '/api/weg-settlements', {**basis, 'economic_plan_id': plan['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    world.data['levy_basis'] = basis
    return {'run': run['id'], 'property': home['id'], 'bank': account['id'], 'owners': owners,
            'units': units, 'plan': plan['id'], 'scope': scope['id'], 'second_owner_name': second_owner}


def unit_ledger(world, w, unit):
    response = world.look(world.actor, f'/api/payments/mietkonto/unit/{unit}?'
        f"period_start=2026-01-01&period_end=2026-12-31&economic_plan_id={w['plan']}&accounting_scope_id={w['scope']}")
    assert response.status_code == 200, response.text
    return response.json()


@given('Anna has booked 6600 euros of Hausgeld without an assigned year')
def yearless_hausgeld(world, weg_balance):
    w = weg_balance
    for owner, amount in zip(w['owners'], ('6600.00', '4800.00')):
        payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN',
            'owner_profile_id': owner, 'amount': amount, 'value_date': '2026-12-01',
            'payment_type': 'HAUSGELD_VORSCHUSS'})
        response = world.act('POST', f"/api/payments/{payment['id']}/book")
        assert response.status_code == 200, response.text
    w['ledger_before'] = unit_ledger(world, w, w['units'][0])
    assert {key: w['ledger_before'][key] for key in ('soll_total', 'ist_total', 'balance')} == {
        'soll_total': '7200.00', 'ist_total': '6600.00', 'balance': '600.00'}
    w['payments_before'] = world.act('GET', '/api/payments').json()


@given('a successor owns unit 2 from July after the plan was finalized and all costs belong to January through June',
       target_fixture='weg_balance')
def payment_only_successor(world, seed_data):
    w = create_balance_world(world, seed_data, cost_period_end='2026-06-30')
    record_sale_of_unit_2(world, w)
    return w


def record_sale_of_unit_2(world, w):
    """Berta's ownership of unit 2 ends 30.06.2026, Clara owns it from 01.07.2026."""
    response = world.act('GET', f"/api/ownership?unit_id={w['units'][1]}")
    assert response.status_code == 200, response.text
    old = next(row for row in response.json() if row['owner_profile_id'] == w['owners'][1])
    response = world.act('PATCH', f"/api/ownership/{old['id']}", json={'valid_to': '2026-06-30'})
    assert response.status_code == 200, response.text
    person = create_person(world, 'Verwaltung Alpha', 'Clara Nachfolgerin')
    owner = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': w['units'][1], 'owner_profile_id': owner['id'],
        'valid_from': '2026-07-01'})
    w['successor'] = owner['id']
    w['owners'].append(owner['id'])


@given('the successor has booked 1900 euros for December 2026 with a January 2027 value date')
def cross_year_successor_payment(world, weg_balance):
    w = weg_balance
    payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN',
        'owner_profile_id': w['successor'], 'amount': '1900.00', 'value_date': '2027-01-05',
        'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2026, 'period_month': 12})
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, response.text
    w['ledger_before'] = unit_ledger(world, w, w['units'][1])
    # Unit 2 owes 400 a month for the twelve months, 4800 in all; the 1900 of the successor are paid for December, the
    # claim of her own group, and exceed it: the unit's balance is 4800 - 1900.
    assert {key: w['ledger_before'][key] for key in ('soll_total', 'ist_total', 'balance')} == {
        'soll_total': '4800.00', 'ist_total': '1900.00', 'balance': '2900.00'}
    w['payments_before'] = world.act('GET', '/api/payments').json()


@given('Anna has booked 6600 euros of Hausgeld and the second owner has paid in full')
def paid_hausgeld(world, weg_balance):
    w = weg_balance
    for owner, amount in zip(w['owners'], ('6600.00', '4800.00')):
        payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN',
            'owner_profile_id': owner, 'amount': amount, 'value_date': '2026-12-01',
            'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2026})
        response = world.act('POST', f"/api/payments/{payment['id']}/book")
        assert response.status_code == 200, response.text
    w['payments_before'] = world.act('GET', '/api/payments').json()


@when('I finalize their WEG annual settlement')
def finalize_balance(world, weg_balance):
    w = weg_balance
    # A manual figure cannot invent a payment or change the resulting balance.
    values = {'paid_advances': [{'owner_profile_id': owner, 'paid_total': '99999.00'} for owner in w['owners']]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


@then("Anna's resolved Spitze is minus 800 euros and her Hausgeld arrears are 600 euros")
def anna_spitze(weg_balance):
    w = weg_balance
    owner = next(row for row in w['statement']['owner_results'] if row['owner_profile_id'] == w['owners'][0])
    assert owner['plan_soll'] == '7200.00' and owner['paid'] == '6600.00'
    assert owner['abrechnungsspitze'] == '-800.00' and owner['account_balance'] == '600.00'
    w['anna'] = owner


@then("Anna's resulting payment is a 200 euro credit")
def anna_payment(weg_balance):
    assert weg_balance['anna']['payment_amount'] == '-200.00'


@then("the fully paid owner's payment equals the resolved Spitze")
def full_payment(weg_balance):
    owner = next(row for row in weg_balance['statement']['owner_results'] if row['owner_profile_id'] == weg_balance['owners'][1])
    assert owner['account_balance'] == '0.00'
    assert owner['payment_amount'] == owner['abrechnungsspitze']


@then('the PDF explains the plan, booked payments, arrears and resulting payment')
def balance_pdf(world, weg_balance):
    response = world.look(world.actor, f"/api/weg-settlements/{weg_balance['run']}/pdf")
    assert response.status_code == 200, response.text
    content = pdf_text(response.content)
    for expected in ('Abrechnungsspitze der Einheit (vorläufig)', 'Abrechnungsspitze erhalten (vorläufig)',
                     'Eigentümer am 31.12.2026', 'Hausgeld-Soll laut Wirtschaftsplan',
                     'Hausgeld gezahlt', 'Rückstand / Guthaben aus Hausgeld', 'Zahlbetrag',
                     '-800,00', '7.200,00', '6.600,00', '600,00', '-200,00'):
        assert expected in content
    # No resolution is linked to the statement (#900): the Spitze is provisional, not „beschlossen“.
    assert 'beschlossen am' not in content and 'Abrechnungsspitze (beschlossen' not in content


@then('finalization has not changed the booked Hausgeld payments')
def unchanged_payments(world, weg_balance):
    assert world.act('GET', '/api/payments').json() == weg_balance['payments_before']


@then("the unit's ledger is unchanged by finalization")
def unchanged_unit_ledger(world, weg_balance):
    w = weg_balance
    assert unit_ledger(world, w, w['units'][1] if 'successor' in w else w['units'][0]) == w['ledger_before']


@then("the finalized statement and PDF show the successor's Hausgeld gezahlt as 0 euros and her Rückstand as 2400 euros "
      "with unit and ownership dates")
def successor_unpaid(world, weg_balance):
    w = weg_balance
    result = world.look(world.actor, f"/api/weg-settlements/{w['run']}").json()
    owner = next((row for row in result['owner_results'] if row['owner_profile_id'] == w['successor']), None)
    assert owner is not None, 'The finalized statement omitted the successor, who owned the unit from July'
    # Received on 05.01.2027, the 1900 euros are not a payment of 2026, whatever month they are assigned to.
    # Unit 2's costs (4266.67) and Hausgeld Soll (4800.00) are one Spitze of -533.33, which Clara receives as owner on 31.12.
    assert {key: owner[key] for key in ('owner_cost_total', 'plan_soll', 'abrechnungsspitze',
                                      'paid', 'account_balance', 'payment_amount')} == {
        'owner_cost_total': '4266.67', 'plan_soll': '2400.00', 'abrechnungsspitze': '-533.33',
        'paid': '0.00', 'account_balance': '2400.00', 'payment_amount': '1866.67'}
    assert owner['ownership_periods'] == [{'unit_number': '2', 'valid_from': '2026-07-01', 'valid_to': '2026-12-31'}]
    originals = {row['owner_profile_id']: row for row in result['owner_results'] if row['owner_profile_id'] != w['successor']}
    for oid, cost, plan, spitze in zip(w['owners'][:2], ('6400.00', '0.00'), ('7200.00', '2400.00'), ('-800.00', '0.00')):
        assert originals[oid]['owner_cost_total'] == cost
        assert originals[oid]['plan_soll'] == plan and originals[oid]['abrechnungsspitze'] == spitze
        assert originals[oid]['paid'] == '0.00'
    response = world.look(world.actor, f"/api/weg-settlements/{w['run']}/pdf")
    assert response.status_code == 200, response.text
    content = pdf_text(response.content)
    assert 'Clara Nachfolgerin' in content
    block = content.split('Clara Nachfolgerin', 1)[1]
    end = min((block.index(name) for name in ('Anna Berg', 'Berta Vollständig') if name in block), default=len(block))
    block = block[:end]
    for expected in ('Hausgeld gezahlt', '0,00', '2.400,00', '-533,33', '1.866,67', 'Zahlbetrag', 'Eigentümer am 31.12.2026',
                     'Einheit 2: 01.07.2026 bis 31.12.2026'):
        assert expected in block
    assert '1.900,00' not in block


@then('the Abrechnungsspitze of unit 2 is minus 533,33 euros and belongs to the successor, not to its seller')
def unit_spitze_belongs_to_the_successor(weg_balance):
    w = weg_balance
    seller, successor = owner_row(w['statement'], w['owners'][1]), owner_row(w['statement'], w['successor'])
    assert [(u['unit_number'], u['key_date'], u['abrechnungsspitze'], u['amount']) for u in successor['units']] == [
        ('2', '2026-12-31', '-533.33', '-533.33')]
    # Berta sold on 30.06.: no Spitze, her own Hausgeld block only (2400 euros of Soll, none paid).
    assert (seller['units'], seller['abrechnungsspitze'], seller['payment_amount']) == ([], '0.00', '2400.00')


@then('the PDF names the value date as the basis of the paid Hausgeld')
def pdf_names_value_date(world, weg_balance):
    response = world.look(world.actor, f"/api/weg-settlements/{weg_balance['run']}/pdf")
    assert response.status_code == 200, response.text
    content = pdf_text(response.content)
    assert 'Wertstellung' in content and 'Periodenzuordnung' not in content


@then("Clara's Einzelabrechnung shows Hausgeld gezahlt 0,00 and Rückstand 2.400,00 and names the value date "
      "without horizontal scrolling")
def value_date_browser(browser_world, weg_balance):
    import os
    import re
    from playwright.async_api import expect
    b = browser_world
    # VERWALINO_CAPTURE_DESIGN=1 refreshes the "after" captures of DESIGN.md, =before the "before" ones.
    phase = {'1': 'after', 'before': 'before'}.get(os.environ.get('VERWALINO_CAPTURE_DESIGN', ''))
    region_name = 'Hausgeld-Abgleich · Clara Nachfolgerin'
    async def check():
        await b.visit(f"/weg-abrechnungen/{weg_balance['run']}")
        for width in (1280, 360):
            await resize_window(b.page, width, 1000)
            region = b.page.get_by_role('region', name=region_name, exact=True)
            await expect(region).to_be_visible()
            await region.scroll_into_view_if_needed()
            if phase:
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-value-date'
                directory.mkdir(parents=True, exist_ok=True)
                await b.page.screenshot(path=str(directory / f'{phase}-{width}.png'))
        for width in (1280, 360):
            await resize_window(b.page, width, 1000)
            region = b.page.get_by_role('region', name=region_name, exact=True)
            # Clara's Zahlbetrag is the Spitze of unit 2 she receives (-533,33) plus her arrears (2.400,00) (#899).
            for label, value in (('Hausgeld-Soll laut Wirtschaftsplan', '2.400,00'), ('Hausgeld gezahlt', '0,00'),
                                 ('Rückstand / Guthaben aus Hausgeld', 'Rückstand 2.400,00'), ('Zahlbetrag', 'Zahlung 1.866,67')):
                row = region.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_have_text(re.compile(rf'^{re.escape(label)}\s*{re.escape(value)}\s*€\s*$'))
                assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')
            # the source note of a statement of m4.19.0 (#1120): payments with their value date in the period count
            await expect(region).to_contain_text('mit Wertstellung im Abrechnungszeitraum')
            await expect(region).not_to_contain_text('Periodenzuordnung')
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
    b.run(check())


@when('I compute the 2027 WEG annual settlement of the same property')
def compute_next_year(world, weg_balance):
    w = weg_balance
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': '12000.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    basis = world.data['levy_basis']
    plan = create(world, '/api/economic-plans', {**basis, 'plan_year': 2027,
        'period_start': '2027-01-01', 'period_end': '2027-12-31'})
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
    response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    run = create(world, '/api/weg-settlements', {**basis, 'economic_plan_id': plan['id'],
        'period_start': '2027-01-01', 'period_end': '2027-12-31'})
    roster = world.act('POST', f"/api/weg-settlements/{run['id']}/paid-advances-derived")
    assert roster.status_code == 200, roster.text
    values = {'paid_advances': [{'owner_profile_id': row['owner_profile_id'], 'paid_total': '0.00'}
                                for row in roster.json()]}
    world.run(attest_fixture(world.actor, 'settlement', run['id'], values))
    response = world.act('POST', f"/api/weg-settlements/{run['id']}/compute", json=values)
    assert response.status_code == 200, response.text
    w['statement_2027'] = response.json()


@then("the successor's 2027 statement shows Hausgeld gezahlt 1900 euros against a plan Soll of 4800 euros")
def successor_2027_statement(weg_balance):
    w = weg_balance
    owner = statement_block(w['statement_2027'], w['successor'])
    # Unit 2 (400 of 1000 MEA) has 4800 euros of the 12000 euro plan; Clara owns it all of 2027.
    assert (owner['plan_soll'], owner['paid'], owner['account_balance']) == ('4800.00', '1900.00', '2900.00')


@then('the 2026 and 2027 statements together credit exactly the 1900 euros received')
def two_years_credit_what_was_received(weg_balance):
    w = weg_balance
    credited = sum((Decimal(statement_block(w[key], w['successor'])['paid']) for key in ('statement', 'statement_2027')),
                   Decimal('0.00'))
    assert credited == Decimal('1900.00')


@then('the Einzelabrechnung shows all four amounts and the payment without horizontal scrolling')
def balance_browser(browser_world, weg_balance):
    import os
    from playwright.async_api import expect
    b = browser_world
    console_errors = []
    async def check():
        b.page.on('console', lambda message: console_errors.append(message.text) if message.type == 'error' else None)
        await b.visit(f"/weg-abrechnungen/{weg_balance['run']}")
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            if width == 360:
                await expect(b.page.locator("aside")).to_have_count(0)
            region = b.page.get_by_role('region', name='Hausgeld-Abgleich · Anna Berg', exact=True)
            await expect(region).to_be_visible()
            for label, value in (
                ('Abrechnungsspitze erhalten (vorläufig)', 'Guthaben 800,00'),
                ('Hausgeld-Soll laut Wirtschaftsplan', '7.200,00'), ('Hausgeld gezahlt', '6.600,00'),
                ('Rückstand / Guthaben aus Hausgeld', 'Rückstand 600,00'), ('Zahlbetrag', 'Guthaben 200,00')):
                row = region.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_contain_text(value)
                shown = await row.locator('dd').inner_text()
                assert '-' not in shown and '\u2212' not in shown  # a direction is a word, not a minus (#1401)
                assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')
            await expect(region).to_contain_text('Guthaben zugunsten des Eigentümers')
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
            await region.scroll_into_view_if_needed()
            if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-owner-balance'
                directory.mkdir(parents=True, exist_ok=True)
                await b.page.screenshot(path=str(directory / f'after-{width}.png'))
        async with b.page.expect_popup() as opened:
            await b.page.get_by_role('button', name='PDF herunterladen', exact=True).click()
        popup = await opened.value
        await popup.wait_for_load_state()
        assert f"/{weg_balance['run']}/pdf" in popup.url
        await popup.close()
        assert not console_errors, console_errors
    b.run(check())


async def assert_statement_badge(page):
    assert await page.locator('h1 .badge').evaluate('''el => {
        const style = getComputedStyle(el);
        return (style.letterSpacing === 'normal' || parseFloat(style.letterSpacing) >= 0)
            && style.whiteSpace === 'normal' && el.scrollWidth <= el.clientWidth + 1;
    }'''), 'Statement badge inherits tight heading tracking or cannot wrap between words'


async def assert_weg_review_layout(page, width):
    await assert_statement_badge(page)
    assert await page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
    overflow = await page.locator('main').evaluate("""main => [...main.querySelectorAll('*')]
        .filter(el => !el.matches('.ui-select-carrier, .ui-date-carrier') || getComputedStyle(el).visibility !== 'hidden')
        .filter(el => !el.matches('.ui-select-value') || getComputedStyle(el).textOverflow !== 'ellipsis'
            || getComputedStyle(el).overflowX !== 'hidden' || el.title !== el.textContent)
        .filter(el => !el.matches('thead, .sr-only'))
        .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1 && !HUNG)
        .map(el => [el.tagName, el.className, el.clientWidth, el.scrollWidth])""".replace("HUNG", hung_table()))
    assert not overflow, overflow
    grid = page.locator('.weg-review')
    assert await grid.evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == (2 if width >= 1024 else 1)
    for link in await page.locator('.settlement-state a, .weg-resolution a').all():
        assert await link.evaluate("""el => {
            const style = getComputedStyle(el);
            return style.textDecorationLine.includes('underline') && style.display === 'flex';
        }"""), 'Resolution link must be underlined on its own line'
    coverage = '[aria-label="Datengrundlage bestätigen"]'
    for block in await page.locator(f'.weg-review, [aria-label="Finanzvorgang korrigieren"], {coverage}, '
                                    f'{coverage} > div, {coverage} > label:has(input), .form-grid:has(+ {coverage})').all():
        # The last block of a section (its action row) has no neighbour below to keep a gap from.
        assert await block.evaluate("""el => !el.nextElementSibling ||
            el.nextElementSibling.getBoundingClientRect().top - el.getBoundingClientRect().bottom >= 8
        """), 'Missing vertical gap after ' + (await block.get_attribute('class') or await block.inner_text())
    # 44 px touch target: a checkbox or radio is measured on its label, the area a press toggles it from.
    # A link in a table cell or in the value of a key/value list is text; its phone target belongs to the table rules.
    for control in await page.locator('main :is(button, input, select, textarea, a:not(td a, dd a)):visible').all():
        assert await control.evaluate(f'el => {pressed_box()}.height >= 43.9'), 'Control below 44 px: ' + await control.evaluate('el => el.outerHTML.slice(0, 200)')
    for cell in await page.locator('main table td:visible').all():
        assert await cell.get_attribute('data-label') or await cell.get_attribute('data-header'), 'Missing mobile cell label'
        if width == 360:
            assert (await cell.text_content() or '').strip(), 'Mobile cell label without a value'
            assert await cell.evaluate("el => getComputedStyle(el, '::before').content !== 'none'")
            assert await cell.evaluate("el => getComputedStyle(el, '::before').fontFamily.includes('Source Sans 3')")
    for amount in await page.locator('.weg-owner-balance dd:visible, td:is([data-label="Betrag"], [data-header="Betrag"]):visible, td[data-label="Gesamt"]:visible, td:is([data-label="Datum"], [data-header="Datum"]):visible').all():
        assert await amount.evaluate('''el => {
            const range = document.createRange(); range.selectNodeContents(el);
            return new Set(Array.from(range.getClientRects(), rect => rect.top)).size <= 1;
        }'''), 'An amount or date wraps'


async def assert_review_focus(element):
    from playwright.async_api import expect
    await expect(element).to_be_focused()
    assert await element.evaluate('''el => {
        const style = getComputedStyle(el);
        const probe = document.createElement('span'); probe.style.color = 'hsl(var(--ring))';
        el.append(probe); const expected = getComputedStyle(probe).color; probe.remove();
        const top = el.closest('main').getBoundingClientRect().top;
        const boxed = el.matches(':is(.btn, button):not(.link, .link-button, .today-back)');
        const edge = el.getBoundingClientRect().top - parseFloat(style.outlineWidth) - parseFloat(style.outlineOffset);
        return edge >= top && style.outlineStyle === 'solid' && style.outlineWidth === '3px'
            && style.outlineOffset === (boxed ? '-3px' : '3px') && style.outlineColor === (boxed ? style.color : expected);
    }'''), 'Focus outline is clipped, missing or uses another token'


@then("I review Anna's selected unit, return from evidence, switch units and reload at desktop and phone widths")
def selected_unit_review(browser_world, weg_balance):
    from playwright.async_api import expect
    b, w = browser_world, weg_balance

    async def check():
        page = b.page
        await b.visit(f"/weg-abrechnungen/{w['run']}")
        anna = page.get_by_role('button', name='Einheit 1 · Anna Berg', exact=True)
        berta = page.get_by_role('button', name=f"Einheit 2 · {w['second_owner_name']}", exact=True)
        context = page.get_by_role('region', name='Abrechnungskontext', exact=True)
        for width in (1440, 1024, 360):
            await page.set_viewport_size({'width': width, 'height': 900})
            await expect(page.locator('.weg-owner-statement [aria-label^="Abrechnungsspitze Einheit"]')).to_have_count(0)
            await anna.focus()
            await page.keyboard.press('Enter')
            await assert_review_focus(page.get_by_role('heading', name='Anna Berg', exact=True))
            for value in ('WEG Gartenstraße 5', '01.01.2026 bis 31.12.2026', 'Einheit 1', 'Anna Berg', 'Finalisiert'):
                await expect(context).to_contain_text(value)
            unit = page.get_by_role('region', name='Abrechnungsspitze Einheit 1')
            owner = page.get_by_role('region', name='Hausgeld-Abgleich · Anna Berg')
            for region, label, amount in (
                (unit, 'Kosten der Einheit (Ist)', '6.400,00 €'),
                (unit, 'abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan', '7.200,00 €'),
                (unit, 'Abrechnungsspitze der Einheit (vorläufig)', 'Guthaben 800,00 €'),
                (owner, 'Hausgeld des Eigentümers gezahlt · Anna Berg · alle Einheiten', '6.600,00 €'),
                (owner, 'Saldo aus Hausgeld des Eigentümers · Anna Berg · alle Einheiten', 'Rückstand 600,00 €'),
                (owner, 'Zahlbetrag des Eigentümers · Anna Berg · alle Einheiten', 'Guthaben 200,00 €'),
            ):
                await expect(region.locator('dl > div').filter(has=page.get_by_text(label, exact=True))).to_contain_text(amount)
            evidence = page.get_by_role('button', name='Kostenaufstellung ansehen', exact=True)
            await evidence.focus()
            await page.keyboard.press('Enter')
            await assert_review_focus(page.get_by_role('heading', name='Kostenaufstellung · Anna Berg · alle Einheiten', exact=True))
            await expect(page.locator('td[data-label="Betrag"]').filter(has_text='6.400,00 €').first).to_be_visible()
            await assert_weg_review_layout(page, width)
            await page.get_by_role('button', name='Zurück zur Einzelabrechnung', exact=True).focus()
            await page.keyboard.press('Enter')
            await assert_review_focus(evidence)
            await page.get_by_role('button', name='Zurück zur Auswahl', exact=True).focus()
            await page.keyboard.press('Enter')
            await assert_review_focus(anna)
            await page.get_by_role('button', name='Rücklage des Objekts', exact=True).click()
            await expect(context.locator('dd').filter(has_text='—')).to_have_count(2)
            await page.get_by_role('button', name='Kostenaufstellung ansehen', exact=True).click()
            await expect(page.get_by_text('Gespeicherte Positionen der Rücklage.', exact=True)).to_be_visible()
            await assert_weg_review_layout(page, width)
            await page.get_by_role('link', name='Zum Beschluss', exact=True).click()
            await assert_review_focus(page.locator('.weg-resolution'))
            await page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
            await berta.click()
            await expect(context).to_contain_text('Einheit 2')
            await page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
            await anna.click()
            await page.reload()
            await expect(context).to_contain_text('Anna Berg')
            await expect(context).to_contain_text('Einheit 1')
            await page.get_by_role('link', name='← Alle WEG-Abrechnungen').click()
            row = page.get_by_role('row').filter(has_text='WEG Gartenstraße 5')
            await expect(row).to_be_visible()
            await expect(row).not_to_contain_text('Einheit 1')
            await expect(row).not_to_contain_text('Anna Berg')
            await expect(row.locator('td[data-label="Σ Abrechnungsspitze"]')).to_be_visible()
            await row.get_by_role('link', name='Details').click()
            await expect(context).to_contain_text('Anna Berg')
            await page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
    b.run(check())


@then("the selected draft and its released receipt fit a 360 pixel phone")
def long_selected_review(browser_world, weg_balance):
    from playwright.async_api import expect
    b, w = browser_world, weg_balance

    async def check():
        page = b.page
        await b.visit(f"/weg-abrechnungen/{w['run']}")
        await page.set_viewport_size({'width': 360, 'height': 900})
        opener = page.get_by_role('button', name=f"Einheit 2 · {w['second_owner_name']}", exact=True)
        await expect(opener).to_be_visible()
        assert await opener.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        await opener.click()
        await expect(page.get_by_role('region', name='Abrechnungskontext')).to_contain_text(w['second_owner_name'])
        await page.get_by_role('button', name='Freigegebene Belege auswählen', exact=True).click()
        filename = 'R' * 76 + '.pdf'
        source = page.get_by_role('checkbox', name=f'{filename} · Version 1')
        await expect(source).to_be_visible()
        assert await page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth')
        await assert_touch_target(source)
        for selector in ('.weg-owner-statement', '.financial-source-row', '.settlement-context'):
            for element in await page.locator(selector).all():
                assert await element.evaluate('el => el.scrollWidth <= el.clientWidth + 1'), selector
        await assert_weg_review_layout(page, 360)
        context = page.get_by_role('region', name='Abrechnungskontext')
        await expect(context).to_contain_text('Entwurf')
        finalize = page.get_by_role('button', name='Finalisieren', exact=True)
        await finalize.focus()
        await page.keyboard.press('Enter')
        await expect(page.get_by_role('dialog')).to_contain_text('Gebuchte Zahlungen bleiben unverändert.')
        await confirm_in_app(page, 'Finalisieren', accept=False)
        await expect(context).to_contain_text(w['second_owner_name'])
        await expect(context).to_contain_text('Entwurf')
        await page.get_by_placeholder('700,00', exact=True).fill('abc')
        await page.get_by_role('button', name='Berechnen', exact=True).click()
        await assert_review_focus(page.locator('.weg-action-error'))
        await page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
    b.run(check())


@given('Karl Weiß owns unit 2 until June and Lena Roth owns it from July', target_fixture='dated_owners')
def dated_owners(world, seed_data):
    w = create_balance_world(world, seed_data, second_owner='Karl Weiß', scope_start='2020-01-01')
    old = world.act('GET', f"/api/ownership?unit_id={w['units'][1]}").json()[0]
    response = world.act('PATCH', f"/api/ownership/{old['id']}", json={'valid_to': '2026-06-30'})
    assert response.status_code == 200, response.text
    person = create_person(world, 'Verwaltung Alpha', 'Lena Roth')
    buyer = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': w['units'][1], 'owner_profile_id': buyer['id'],
        'valid_from': '2026-07-01'})
    w['buyer'] = buyer['id']
    return w


@when('I finalize the asset report for their whole year')
def dated_asset_report(world, dated_owners):
    w = dated_owners
    report = create(world, '/api/weg-settlements/asset-reports', {'property_id': w['property'],
        'accounting_scope_id': w['scope'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    values = {'bank_balances': [{'bank_account_id': w['bank'], 'label': 'Giro',
        'account_type': 'LAUFEND', 'balance': '0.00'}], 'receivables': [], 'payables': []}
    world.run(attest_fixture(world.actor, 'settlement', report['id'], values))
    response = world.act('POST', f"/api/weg-settlements/asset-reports/{report['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['report'] = report['id']
    previous = create(world, '/api/weg-settlements/asset-reports', {'property_id': w['property'],
        'accounting_scope_id': w['scope'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    world.run(attest_fixture(world.actor, 'settlement', previous['id'], values))
    response = world.act('POST', f"/api/weg-settlements/asset-reports/{previous['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['previous_report'] = previous['id']
    plan = create(world, '/api/economic-plans', {'property_id': w['property'], 'accounting_scope_id': w['scope'],
        'plan_year': 2027, 'period_start': '2027-01-01', 'period_end': '2027-12-31'})
    plan_values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': '12000.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], plan_values))
    response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=plan_values)
    assert response.status_code == 200, response.text
    w['next_plan'] = plan['id']

    import os
    directory = os.environ.get('VERWALINO_207_SCREENSHOTS')
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        for label, path in [('plan', f"economic-plans/{w['plan']}"),
                            ('report', f"weg-settlements/asset-reports/{w['report']}")]:
            Path(directory, label + '.pdf').write_bytes(world.look(world.actor, '/api/' + path + '/pdf').content)


@then('the plan names Karl at the year start and the report names Lena at the year end')
def dated_document_recipients(world, dated_owners):
    w = dated_owners
    for path, name, key_date in [(f"economic-plans/{w['plan']}", 'Karl Weiß', '2026-01-01'),
                                  (f"weg-settlements/asset-reports/{w['report']}", 'Lena Roth', '2026-12-31'),
                                  (f"economic-plans/{w['next_plan']}", 'Lena Roth', '2027-01-01'),
                                  (f"weg-settlements/asset-reports/{w['previous_report']}", 'Karl Weiß', '2025-12-31')]:
        data = world.look(world.actor, '/api/' + path.replace('weg-settlements/asset-reports/', 'weg-settlements/')).json()
        recipients = [a for a in data['addressees'] if a['unit_id'] == w['units'][1]]
        assert len(recipients) == 1
        assert recipients[0]['owner_name'] == name and recipients[0]['key_date'] == key_date
        content = pdf_text(world.look(world.actor, f'/api/{path}/pdf').content)
        assert name in content
        assert 'Eigentümer am ' + '.'.join(reversed(key_date.split('-'))) in content
        assert ('Lena Roth' if name == 'Karl Weiß' else 'Karl Weiß') not in content


@then('the unit owes twelve monthly Hausgeld advances of 400 euros, six while Karl owns it and six while Lena does')
def dated_unit_ledger(world, dated_owners):
    w = dated_owners
    ledger = unit_ledger(world, w, w['units'][1])
    assert ledger['soll_total'] == '4800.00'
    assert [r['period_month'] for r in ledger['open_items']] == list(range(1, 13))
    assert all(r['soll'] == '400.00' for r in ledger['open_items'])
    assert [(o['owner_profile_id'], o['valid_to']) for o in ledger['owners']] == [(w['owners'][1], '2026-06-30'), (w['buyer'], None)]


@then('their issued dunning notices each request only their six unpaid advances')
def dated_owner_dunning(world, dated_owners):
    w = dated_owners
    # One notice per group of owners of the unit (#788, #1127): a period over the sale is refused, so each notice takes the
    # months its owners owed.
    for months, (start, end) in [(list(range(1, 7)), ('2026-01-01', '2026-06-30')),
                                 (list(range(7, 13)), ('2026-07-01', '2026-12-31'))]:
        notice = create(world, '/api/dunning/owner', {
            'unit_id': w['units'][1], 'economic_plan_id': w['plan'],
            'accounting_scope_id': w['scope'], 'period_start': start,
            'period_end': end, 'reference_date': '2027-01-15'})
        assert notice['principal_amount'] == '2400.00'
        assert [r['period_month'] for r in notice['included_items']] == months
        assert all(r['open_amount'] == '400.00' for r in notice['included_items'])
        issued = world.act('POST', f"/api/dunning/{notice['id']}/issue")
        assert issued.status_code == 200, issued.text
        assert issued.json()['status'] == 'issued'
        assert issued.json()['principal_amount'] == '2400.00'


@then('the annual settlement still lists both ownership periods')
def dated_annual_periods(world, dated_owners):
    w = dated_owners
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'} for oid in [*w['owners'], w['buyer']]]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    run = response.json()
    for oid, start, end in [(w['owners'][1], '2026-01-01', '2026-06-30'),
                             (w['buyer'], '2026-07-01', '2026-12-31')]:
        block = statement_block(run, oid)
        assert block['unit_number'] == '2' and block['period'] == {'start': start, 'end': end}


@given(parsers.parse('Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and {costs:d} euro costs'),
       target_fixture='dated_soll')
def dated_plan_soll_world(world, seed_data, costs):
    user = str(seed_data['user_a_admin_id'])
    world.actor = world.administrator_of('Verwaltung Alpha')
    world.actor_organization = 'Verwaltung Alpha'
    home = create(world, '/api/properties', {'name': 'WEG Lindweg 1',
        'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Lindweg', 'reason': 'Synthetic settlement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic settlement'}]}}, keyed=True)
    unit = create(world, '/api/units', {'property_id': home['id'], 'number': '1',
        'usage_type': 'WOHNUNG', 'mea': '1000', 'area': '100'})
    anna_person = create_person(world, 'Verwaltung Alpha', 'Anna Alt')
    anna = create(world, '/api/owner-profiles', {'person_id': anna_person.id})
    create(world, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': anna['id'],
        'valid_from': '2020-01-01'})
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Lindweg', 'valid_from': '2026-01-01', 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic settlement'}, keyed=True)
    basis = {'property_id': home['id'], 'accounting_scope_id': scope['id']}
    account = create(world, '/api/bank-accounts', {**basis, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG Giro'})
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'GARTENPFLEGE')
    cost = create(world, '/api/cost-entries', {**basis, 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': 'RE-LINDWEG',
        'invoice_date': '2026-02-01', 'service_period_from': '2026-01-01',
        'service_period_to': '2026-12-31', 'gross_amount': f'{costs}.00',
        'owner_distribution_key': 'MEA',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL'})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    pay_cost(world, account['id'], cost['id'], f'{costs}.00', '2026-02-03')  # charged in the year it was paid (#903)
    plan = create(world, '/api/economic-plans', {**basis, 'plan_year': 2026,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': '12000.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
    response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
    assert response.status_code == 200, response.text
    old = world.act('GET', f"/api/ownership?unit_id={unit['id']}").json()[0]
    response = world.act('PATCH', f"/api/ownership/{old['id']}", json={'valid_to': '2026-06-30'})
    assert response.status_code == 200, response.text
    bernd_person = create_person(world, 'Verwaltung Alpha', 'Bernd Neu')
    bernd = create(world, '/api/owner-profiles', {'person_id': bernd_person.id})
    create(world, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': bernd['id'],
        'valid_from': '2026-07-01'})
    run = create(world, '/api/weg-settlements', {**basis, 'economic_plan_id': plan['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    return {'run': run['id'], 'property': home['id'], 'unit': unit['id'], 'bank': account['id'], 'anna': anna['id'],
            'bernd': bernd['id'], 'owners': [anna['id'], bernd['id']], 'plan': plan['id'], 'scope': scope['id']}


@when('I compute their WEG annual settlement')
def compute_dated_soll(world, dated_soll):
    w = dated_soll
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'} for oid in w['owners']]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/compute", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


def dated_owner(dated_soll, key):
    return statement_block(dated_soll['statement'], dated_soll[key])


@then("Anna's Hausgeld Soll is 6000 euros and she has no Abrechnungsspitze")
def anna_dated_soll(dated_soll):
    owner = dated_owner(dated_soll, 'anna')
    # Anna sold on 30.06.: she bears no cost of the unit and receives none of its Spitze (#899).
    assert (owner['owner_cost_total'], owner['plan_soll'], owner['abrechnungsspitze'], owner.get('unit')) == (
        '0.00', '6000.00', '0.00', None)


@then("Bernd's Hausgeld Soll is 6000 euros and his Abrechnungsspitze is 0 euros")
def bernd_dated_soll(dated_soll):
    owner = dated_owner(dated_soll, 'bernd')
    assert (owner['owner_cost_total'], owner['plan_soll'], owner['abrechnungsspitze']) == (
        '12000.00', '6000.00', '0.00')
    assert owner['unit']['unit_number'] == '1' and owner['unit']['abrechnungsspitze'] == '0.00'


@then(parsers.parse("Anna has no Abrechnungsspitze and Bernd's is {spitze:d} euros for unit 1"))
def sold_unit_spitze(dated_soll, spitze):
    expected = f'{spitze}.00'
    anna, bernd = dated_owner(dated_soll, 'anna'), dated_owner(dated_soll, 'bernd')
    assert (anna['abrechnungsspitze'], anna.get('unit')) == ('0.00', None)
    assert bernd['abrechnungsspitze'] == expected
    # One amount for the unit, the owner on the key date, the last day of the statement year (31.12.2026).
    assert bernd['unit'] == {
        'unit_id': bernd['unit_id'], 'since': '2026-07-01',
        'unit_number': '1', 'key_date': '2026-12-31', 'cost_total': f'{12000 + spitze}.00', 'plan_reserve_soll': '0.00',
        'plan_advance': '12000.00', 'levy_soll': '0.00', 'abrechnungsspitze': expected}
    assert dated_soll['statement']['balance'] == expected


@then("Anna's Hausgeld Soll and Bernd's are 6000 euros each")
def both_dated_soll(dated_soll):
    assert [dated_owner(dated_soll, key)['plan_soll'] for key in ('anna', 'bernd')] == ['6000.00', '6000.00']


@when("I finalize their sold unit's WEG annual settlement")
def finalize_sold_unit(world, dated_soll):
    w = dated_soll
    for owner, month in zip(w['owners'], ('06', '12')):
        payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN',
            'owner_profile_id': owner, 'amount': '6000.00', 'value_date': f'2026-{month}-01',
            'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2026})
        assert world.act('POST', f"/api/payments/{payment['id']}/book").status_code == 200
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '99999.00'} for oid in w['owners']]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


@then("Bernd's Einzelabrechnung shows the unit's Spitze of 1.500,00 provisional on the key date 31.12.2026 and Anna's none "
      "without horizontal scrolling")
def sold_unit_browser(browser_world, dated_soll):
    import os
    import re
    from playwright.async_api import expect
    b, w = browser_world, dated_soll
    # VERWALINO_CAPTURE_DESIGN=1 refreshes the "after" captures of DESIGN.md, =before the "before" ones.
    phase = {'1': 'after', 'before': 'before'}.get(os.environ.get('VERWALINO_CAPTURE_DESIGN', ''))
    async def check():
        await b.visit(f"/weg-abrechnungen/{w['run']}")
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            bernd = b.page.get_by_role('region', name='Hausgeld-Abgleich · Bernd Neu', exact=True)
            await expect(bernd).to_be_visible()
            if phase:
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-unit-spitze'
                directory.mkdir(parents=True, exist_ok=True)
                for owner, name in (('bernd', 'Bernd Neu'), ('anna', 'Anna Alt')):
                    card = b.page.get_by_role('heading', name=name, exact=True).locator('..')
                    height = await card.evaluate('el => Math.ceil(el.getBoundingClientRect().height) + 200')
                    await b.page.set_viewport_size({'width': width, 'height': max(1000, height)})
                    await card.screenshot(path=str(directory / f'{phase}-{owner}-{width}.png'))
                await b.page.set_viewport_size({'width': width, 'height': 1000})
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            await b.page.get_by_role('button', name='Einheit 1 · Bernd Neu', exact=True).click()
            unit = b.page.get_by_role('region', name='Abrechnungsspitze Einheit 1', exact=True)
            await expect(unit).to_have_count(1)
            await expect(unit).to_contain_text('Einheit 1: Eigentümer am 31.12.2026')
            for label, value in (('Kosten der Einheit (Ist)', '13.500,00'),
                                 ('abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan', '12.000,00'),
                                 ('Abrechnungsspitze der Einheit (vorläufig)', 'Nachzahlung 1.500,00')):
                row = unit.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_have_text(re.compile(rf'^{re.escape(label)}\s*{re.escape(value)}\s*€\s*$'))
                assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')
            await b.page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
            bernd = b.page.get_by_role('region', name='Hausgeld-Abgleich · Bernd Neu', exact=True)
            for label, value in (('Abrechnungsspitze erhalten (vorläufig)', 'Nachzahlung 1.500,00'),
                                 ('Hausgeld-Soll laut Wirtschaftsplan', '6.000,00'), ('Hausgeld gezahlt', '6.000,00'),
                                 ('Zahlbetrag', 'Zahlung 1.500,00')):
                row = bernd.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_have_text(re.compile(rf'^{re.escape(label)}\s*{re.escape(value)}\s*€\s*$'))
                assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')
            anna = b.page.get_by_role('region', name='Hausgeld-Abgleich · Anna Alt', exact=True)
            await expect(anna.get_by_text('Abrechnungsspitze erhalten (vorläufig)', exact=True)).to_have_count(0)
            for label, value in (('Hausgeld-Soll laut Wirtschaftsplan', '6.000,00'), ('Hausgeld gezahlt', '6.000,00'),
                                 ('Zahlbetrag', '0,00')):
                row = anna.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_have_text(re.compile(rf'^{re.escape(label)}\s*{re.escape(value)}\s*€\s*$'))
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
    b.run(check())


# ---------------------------------------------------------------------------
# #901: the Abrechnungsspitze goes to the owners of the unit on the day of the resolution
# ---------------------------------------------------------------------------
def bernd_ends_ownership(world, w):
    row = next(r for r in world.act('GET', f"/api/ownership?unit_id={w['unit']}").json() if r['owner_profile_id'] == w['bernd'])
    response = world.act('PATCH', f"/api/ownership/{row['id']}", json={'valid_to': '2027-02-28'})
    assert response.status_code == 200, response.text


@when('Bernd ends his ownership on 28 February 2027 and Clara Roth owns the unit from 1 March 2027')
def clara_buys(world, dated_soll):
    w = dated_soll
    bernd_ends_ownership(world, w)
    person = create_person(world, 'Verwaltung Alpha', 'Clara Roth')
    clara = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': w['unit'], 'owner_profile_id': clara['id'], 'valid_from': '2027-03-01'})
    w['clara'] = clara['id']


@when('Bernd ends his ownership on 28 February 2027 and Clara Roth owns the unit from 1 March 2027 with a share of 50')
def clara_buys_with_a_stale_share(world, dated_soll):
    w = dated_soll
    bernd_ends_ownership(world, w)
    person = create_person(world, 'Verwaltung Alpha', 'Clara Roth')
    clara = create(world, '/api/owner-profiles', {'person_id': person.id})
    w['clara_row'] = create(world, '/api/ownership', {'unit_id': w['unit'], 'owner_profile_id': clara['id'],
                                                       'valid_from': '2027-03-01', 'mea_share': '50'})
    w['clara'] = clara['id']


@when("I correct Clara's share of the unit to 100")
def correct_claras_share(world, dated_soll):
    w = dated_soll
    row = w['clara_row']
    response = world.act('POST', f"/api/ownership/{row['id']}/correction",
                         json={'valid_from': row['valid_from'], 'mea_share': '100'})
    assert response.status_code == 201, response.text


@when('Bernd ends his ownership on 28 February 2027 and no new owner is entered')
def nobody_follows(world, dated_soll):
    bernd_ends_ownership(world, dated_soll)


@when("the owners' meeting on 20 April 2027 accepted the annual settlement 2026 of their unit")
def meeting_of_their_unit(world, dated_soll):
    w = dated_soll
    meeting = held_meeting(world, w['property'], '2027-04-20')
    agenda = create(world, f'/api/meetings/{meeting}/agenda', {'meeting_id': meeting, 'title': 'Jahresabrechnung 2026'})
    w['accepted'] = meeting_resolution(world, meeting, 'ANGENOMMEN',
        'Die Jahresabrechnung 2026 und die Abrechnungsspitzen werden beschlossen.', agenda['id'])


@then("Clara's Einzelabrechnung shows no Abrechnungsspitze until the resolution is linked")
def clara_has_nothing_before_the_link(world, dated_soll):
    w = dated_soll
    statement = world.act('GET', f"/api/weg-settlements/{w['run']}").json()
    # Provisional (#899): Bernd, the owner of 31 December 2026, receives it; Clara is not in the statement.
    assert w['clara'] not in {o['owner_profile_id'] for o in statement['owner_results']}
    assert owner_row(statement, w['bernd'])['abrechnungsspitze'] == '1500.00'
    assert 'Clara' not in statement_pdf_text(world, w)
    w['unlinked'] = statement


@when('I link the accepted resolution of the meeting on 20 April 2027 to their statement')
def link_their_resolution(world, dated_soll):
    w = dated_soll
    response = world.act('PUT', f"/api/weg-settlements/{w['run']}/resolution", json={'resolution_id': w['accepted']})
    assert response.status_code == 200, response.text
    w['linked'] = response.json()


@then('Clara receives the Abrechnungsspitze of unit 1 of 1500 euros on 20.04.2027 and Bernd and Anna receive none')
def clara_receives_the_spitze(world, dated_soll):
    w = dated_soll
    linked = w['linked']
    assert (linked['resolution_id'], linked['resolution_date']) == (w['accepted'], '2027-04-20')
    clara = owner_row(linked, w['clara'])
    assert (clara['abrechnungsspitze'], clara['payment_amount']) == ('1500.00', '1500.00')
    assert [(u['unit_number'], u['key_date'], u['abrechnungsspitze'], u['amount']) for u in clara['units']] == [
        ('1', '2027-04-20', '1500.00', '1500.00')]
    for key in ('bernd', 'anna'):
        owner = owner_row(linked, w[key])
        # Their own Hausgeld blocks stay: Soll 6000 euros each.
        assert (owner['abrechnungsspitze'], owner['units'], owner['plan_soll']) == ('0.00', [], '6000.00')
    # The finalized statement keeps its lines, digest and totals; only the link and who receives the Spitze are new.
    unchanged = ('resolution_id', 'resolution_date', 'owner_results')
    assert {k: v for k, v in linked.items() if k not in unchanged} == {k: v for k, v in w['unlinked'].items() if k not in unchanged}
    content = statement_pdf_text(world, w)
    clara_part = content[content.index('Clara Roth'):]
    for expected in ('Einheit 1: Eigentümer am 20.04.2027',
                     'Abrechnungsspitze erhalten (beschlossen am 20.04.2027) 1.500,00 EUR'):
        assert expected in clara_part, expected
    assert 'vorläufig' not in content


@then('linking the resolution to their statement is refused with a German message and the statement is unchanged')
def link_without_an_owner_refused(world, dated_soll):
    w = dated_soll
    before = world.act('GET', f"/api/weg-settlements/{w['run']}").json()
    response = world.act('PUT', f"/api/weg-settlements/{w['run']}/resolution", json={'resolution_id': w['accepted']})
    assert (response.status_code, response.json()) == (422, {'detail': 'Für Einheit 1 fehlt ein Eigentümer mit Namen am '
        '20.04.2027. Bitte tragen Sie den Eigentümer in der Eigentümer-Historie der Einheit ein und ordnen Sie den '
        'Beschluss danach zu.'})
    assert world.act('GET', f"/api/weg-settlements/{w['run']}").json() == before
    assert before['resolution_id'] is None


@then('linking the resolution to their statement is refused naming Clara Roth, unit 1 and 20.04.2027 and the statement is unchanged')
def link_with_a_stale_share_refused(world, dated_soll):
    w = dated_soll
    before = world.act('GET', f"/api/weg-settlements/{w['run']}").json()
    response = world.act('PUT', f"/api/weg-settlements/{w['run']}/resolution", json={'resolution_id': w['accepted']})
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['unit_number'], detail['owner_profile_id'], detail['span_start'], detail['span_end']) == (
        'weg_sole_owner_share_mismatch', '1', w['clara'], '2027-04-20', '2027-04-20')
    for expected in ('Clara Roth', 'Einheit 1', '20.04.2027', 'statt leer, 1 oder 100', 'Ordnen Sie den Beschluss danach zu'):
        assert expected in detail['message'], expected
    assert world.act('GET', f"/api/weg-settlements/{w['run']}").json() == before
    assert before['resolution_id'] is None


@then("on the statement page I link the resolution and Clara's card shows the Spitze of unit 1 on 20.04.2027 and "
      "Bernd's and Anna's none without horizontal scrolling")
def recipients_on_the_page(browser_world, dated_soll):
    import os
    import re
    from playwright.async_api import expect
    b, w = browser_world, dated_soll
    # VERWALINO_CAPTURE_DESIGN=1 refreshes the "after" captures of DESIGN.md, =before the "before" ones.
    phase = {'1': 'after', 'before': 'before'}.get(os.environ.get('VERWALINO_CAPTURE_DESIGN', ''))
    directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-spitze-resolution-day'

    async def capture(width):
        directory.mkdir(parents=True, exist_ok=True)
        await b.page.wait_for_load_state('networkidle')  # the reserve ledger above the cards loads on its own
        for key, name in (('bernd', 'Bernd Neu'), ('clara', 'Clara Roth')):
            card = b.page.get_by_role('heading', name=name, exact=True).locator('..')
            if await card.count():
                # A viewport as tall as the card keeps the sticky header off the capture (as for #899).
                height = await card.evaluate('el => Math.ceil(el.getBoundingClientRect().height) + 400')
                await b.page.set_viewport_size({'width': width, 'height': max(1000, height)})
                await card.screenshot(path=str(directory / f'{phase}-{key}-{width}.png'), animations='disabled')
        await b.page.set_viewport_size({'width': width, 'height': 1000})

    async def row_of(part, label, value):
        row = part.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
        await expect(row).to_have_text(re.compile(rf'^{re.escape(label)}\s*{re.escape(value)}\s*€\s*$'))
        assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')

    async def check():
        await b.visit(f"/weg-abrechnungen/{w['run']}")
        section = b.page.get_by_role('region', name='Beschluss der Eigentümerversammlung', exact=True)
        choice = section.get_by_label('Beschluss einmalig zuordnen')
        await choose(choice, value=w['accepted'])
        await section.get_by_role('button', name='Beschluss zuordnen', exact=True).click()
        await expect(section).to_contain_text('Die Abrechnungsspitze ist am 20.04.2027 beschlossen.')
        if phase == 'before':
            # The page as it was before the change: after the link Bernd, the owner of the key date, still receives it.
            for width in (1280, 360):
                await b.page.set_viewport_size({'width': width, 'height': 1000})
                await capture(width)
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            clara = b.page.get_by_role('region', name='Hausgeld-Abgleich · Clara Roth', exact=True)
            await expect(clara).to_be_visible()
            await b.page.get_by_role('button', name='Einheit 1 · Clara Roth', exact=True).click()
            unit = b.page.get_by_role('region', name='Abrechnungsspitze Einheit 1')
            await expect(unit).to_have_count(1)  # only Clara receives the unit's Spitze
            await expect(unit).to_contain_text('Einheit 1: Eigentümer am 20.04.2027')
            for label, value in (('Kosten der Einheit (Ist)', '13.500,00'),
                                 ('abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan', '12.000,00'),
                                 ('Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)', 'Nachzahlung 1.500,00')):
                await row_of(unit, label, value)
            await b.page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
            await row_of(clara, 'Abrechnungsspitze erhalten (beschlossen am 20.04.2027)', 'Nachzahlung 1.500,00')
            await row_of(clara, 'Zahlbetrag', 'Zahlung 1.500,00')
            await expect(clara).not_to_contain_text('Hausgeld gezahlt')
            for name in ('Bernd Neu', 'Anna Alt'):
                # Their own blocks stay (Soll and booked Hausgeld 6.000,00 each), nothing of the Spitze.
                owner = b.page.get_by_role('region', name=f'Hausgeld-Abgleich · {name}', exact=True)
                await expect(owner.get_by_text('Abrechnungsspitze erhalten', exact=False)).to_have_count(0)
                for label, value in (('Hausgeld-Soll laut Wirtschaftsplan', '6.000,00'), ('Hausgeld gezahlt', '6.000,00'),
                                     ('Zahlbetrag', '0,00')):
                    await row_of(owner, label, value)
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
            if phase == 'after':
                await capture(width)
    b.run(check())


@then('both document pages show their dated addressees at desktop and phone widths')
def dated_document_browser(browser_world, dated_owners):
    import os
    from playwright.async_api import expect
    b, w = browser_world, dated_owners
    async def check():
        for label, path, name, day in [('plan', f"/wirtschaftsplaene/{w['plan']}", 'Karl Weiß', '01.01.2026'),
                                        ('report', f"/vermoegensberichte/{w['report']}", 'Lena Roth', '31.12.2026')]:
            for width in (1280, 360):
                await b.page.set_viewport_size({'width': width, 'height': 1000})
                await b.visit('/wirtschaftsplaene' if label == 'plan' else '/vermoegensberichte')
                await b.page.locator(f'a[href="{path}"]').click()
                await expect(b.page.get_by_role('heading', name='Übersicht', exact=True)).to_be_visible()
                await b.page.wait_for_timeout(400)
                directory = os.environ.get('VERWALINO_207_SCREENSHOTS')
                if directory:
                    Path(directory).mkdir(parents=True, exist_ok=True)
                    await b.page.screenshot(path=str(Path(directory) / f'{label}-{width}.png'), full_page=True)
                region = b.page.get_by_role('region', name='Dokumentempfänger')
                await expect(region).to_contain_text(name)
                await expect(region).to_contain_text('Eigentümer am ' + day)
                assert await region.evaluate('(e) => e.scrollWidth <= e.clientWidth')
    b.run(check())
@when(parsers.parse('I prepare their {state} WEG annual settlement'))
def prepare_long_statement(world, weg_balance, state):
    assert state in ('computed', 'finalized')
    values = {'paid_advances': [{'owner_profile_id': owner, 'paid_total': amount}
                              for owner, amount in zip(weg_balance['owners'], ('6600.00', '4800.00'))]}
    world.run(attest_fixture(world.actor, 'settlement', weg_balance['run'], values))
    action = 'compute' if state == 'computed' else 'finalize'
    response = world.act('POST', f"/api/weg-settlements/{weg_balance['run']}/{action}", json=values)
    assert response.status_code == 200, response.text
    weg_balance.update(statement=response.json(), display_state=state)


@then("the long owner's statement and whole snapshot hash fit desktop and a 360 pixel phone")
def long_statement_browser(browser_world, world, weg_balance):
    import os
    from playwright.async_api import expect

    b, w = browser_world, weg_balance
    name = 'Anna-Katharina Freifrau von Hohenzollern-Sigmaringen'
    failures = []
    console_errors = []

    async def check():
        b.page.on('console', lambda message: console_errors.append(message.text) if message.type == 'error' else None)
        await b.visit(f"/weg-abrechnungen/{w['run']}")
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            if width == 360:
                await expect(b.page.locator("aside")).to_have_count(0)
            heading = b.page.get_by_role('heading', name=name, exact=True)
            await expect(heading).to_be_visible()
            card = heading.locator('..')
            await expect(card.locator('td[data-label="Betrag"]').filter(has_text='6.400,00 €').first).to_be_visible()
            await expect(card.get_by_role('region', name=f'Hausgeld-Abgleich · {name}')).to_contain_text('7.200,00')
            if w['statement']['snapshot_sha256']:
                digest = b.page.locator('code').filter(has_text=w['statement']['snapshot_sha256'])
                await expect(digest).to_be_visible()
                assert await digest.evaluate('''el => {
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    const card = el.closest('.ui-notice').getBoundingClientRect();
                    return Array.from(range.getClientRects()).every(r => r.left >= card.left && r.right <= card.right);
                }'''), 'Snapshot hash extends beyond its card'
            if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-statements'
                directory.mkdir(parents=True, exist_ok=True)
                if w['display_state'] == 'finalized':
                    await digest.locator('..').locator('..').screenshot(path=str(directory / f'hash-after-{width}.png'))
                height = await card.evaluate('el => Math.ceil(el.getBoundingClientRect().height) + 200')
                await b.page.set_viewport_size({'width': width, 'height': max(1000, height)})
                await card.screenshot(path=str(directory / f"{w['display_state']}-after-{width}.png"))
                await b.page.set_viewport_size({'width': width, 'height': 1000})
            if not await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'):
                failures.append(f'{width}: main content overflows')
            for table in await card.locator('table').all():
                if not await table.locator('..').evaluate("el => el.scrollWidth <= el.clientWidth + 1"):
                    failures.append(f'{width}: statement overflows its container')
                amount = value_cell(table, '6.400,00 €').last
                if await amount.evaluate('''el => {
                    const text = document.createTreeWalker(el, NodeFilter.SHOW_TEXT).nextNode();
                    return new Set(Array.from(text.textContent, (_, i) => {
                        const range = document.createRange();
                        range.setStart(text, i); range.setEnd(text, i + 1);
                        return range.getBoundingClientRect().top;
                    })).size > 1;
                }'''):
                    failures.append(f'{width}: amount breaks across lines')
                assert await amount.evaluate('''el => {
                    const cell = el.getBoundingClientRect(), container = el.closest('table').parentElement.getBoundingClientRect();
                    return cell.left >= container.left && cell.right <= container.right + 1;
                }'''), 'Full amount cannot be reached inside the statement card'
            if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1' and width == 360:
                await b.page.set_viewport_size({'width': width, 'height': max(1000, height)})
                await card.screenshot(path=str(directory / f"{w['display_state']}-amount-after-{width}.png"))
                await b.page.set_viewport_size({'width': width, 'height': 1000})
        assert not failures, failures
        assert not console_errors and not b.errors, (console_errors, b.errors)

    b.run(check())
    assert world.look(world.actor, f"/api/weg-settlements/{w['run']}").json() == w['statement']


@given('Anna, Karl and Lena have booked their twelve, six and six monthly Hausgeld payments')
def dated_paid_hausgeld(world, dated_owners):
    w = dated_owners
    for owner, months, amount in [(w['owners'][0], range(1, 13), '600.00'),
                                  (w['owners'][1], range(1, 7), '400.00'),
                                  (w['buyer'], range(7, 13), '400.00')]:
        for month in months:
            payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN',
                'owner_profile_id': owner, 'amount': amount, 'value_date': f'2026-{month:02d}-05',
                'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': 2026, 'period_month': month})
            response = world.act('POST', f"/api/payments/{payment['id']}/book")
            assert response.status_code == 200, response.text


@when('I take over their paid Hausgeld from the booked figures')
def take_over_dated_payments(world, dated_owners):
    w = dated_owners
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/paid-advances-derived")
    assert response.status_code == 200, response.text
    w['derived'] = response.json()


@then('Anna, Karl and Lena have paid 7200, 2400 and 2400 euros')
def exact_dated_payments(world, dated_owners):
    w = dated_owners
    assert {r['owner_profile_id']: r['paid_total'] for r in w['derived']} == {
        w['owners'][0]: '7200.00', w['owners'][1]: '2400.00', w['buyer']: '2400.00'}
    assert set(world.act('GET', f"/api/weg-settlements/{w['run']}/input-owners").json()) == {
        row['owner_profile_id'] for row in w['derived']}


@then("clearing Lena's paid amount asks for her missing Hausgeld in German")
def missing_lena_payment(world, dated_owners):
    w = dated_owners
    values = {'paid_advances': w['derived']}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    body = {'paid_advances': [{**row, 'paid_total': ''} if row['owner_profile_id'] == w['buyer'] else row
                             for row in w['derived']]}
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/compute", json=body)
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert isinstance(detail, dict), detail
    assert detail['code'] == 'financial_inputs_incomplete'
    assert detail['blockers'][0]['code'] == 'owner_payment_coverage_missing'
    assert detail['owner_profile_id'] == w['buyer'] and detail['field'] == 'paid_total'
    assert 'Lena Roth' in detail['message'] and 'Hausgeld' in detail['message']


@then("the paid Hausgeld prefill and Lena's missing amount are visible on desktop and phone")
def paid_hausgeld_browser(browser_world, world, dated_owners, tmp_path):
    import os
    from playwright.async_api import expect
    b, w = browser_world, dated_owners
    # Coverage is a prerequisite; the UI action under test is prefill and compute.
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': amount} for oid, amount in
        [(w['owners'][0], '7200.00'), (w['owners'][1], '2400.00'), (w['buyer'], '2400.00')]]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))

    async def check():
        if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
            # Before the assertions, so that a run on the previous frontend (which shows 7200.00) still captures both widths.
            for width in (1280, 360):
                await b.page.set_viewport_size({'width': width, 'height': 1000})
                await b.visit(f"/weg-abrechnungen/{w['run']}")
                await b.page.get_by_role('button', name='Aus Zahlenstand übernehmen').click()
                await expect(b.page.get_by_role('textbox', name='Tatsächlich gezahltes Hausgeld · Anna Berg')).not_to_have_value('')
                form = b.page.locator('fieldset.card').filter(
                    has=b.page.get_by_role('heading', name='Berechnung & begründete Rücklagenwerte', exact=True))
                await capture_amount_form(b.page, 'weg-settlement', width, form)
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            await b.visit(f"/weg-abrechnungen/{w['run']}")
            await b.page.get_by_role('button', name='Aus Zahlenstand übernehmen').click()
            for name, amount in [('Anna Berg', '7.200,00'), ('Karl Weiß', '2.400,00'), ('Lena Roth', '2.400,00')]:
                await expect(b.page.get_by_role('textbox', name=f'Tatsächlich gezahltes Hausgeld · {name}')).to_have_value(amount)
            await b.page.get_by_role('textbox', name='Tatsächlich gezahltes Hausgeld · Lena Roth').fill('')
            await b.page.get_by_role('button', name='Berechnen', exact=True).click()
            alert = b.page.get_by_role('alert').filter(has_text='Lena Roth')
            await expect(alert).to_be_visible()
            await alert.scroll_into_view_if_needed()
            directory = Path(os.environ.get('VERWALINO_183_SCREENSHOTS', str(tmp_path)))
            directory.mkdir(parents=True, exist_ok=True)
            await b.page.screenshot(path=str(directory / f'paid-hausgeld-{width}.png'), full_page=True)
        await expect(alert).to_contain_text('Lena Roth')
        await expect(alert).to_contain_text('Hausgeld')
    b.run(check())


@given('the WEG plan has 7000 euros of costs and 6000 euros of reserve for owners with 600 and 400 MEA',
       target_fixture='weg_balance')
def planned_reserve_balance(world, seed_data):
    return create_balance_world(world, seed_data, actual_cost='7000.00',
                                planned_cost='7000.00', planned_reserve='6000.00')


@given('a WEG with one unit and one owner has Gebäudeversicherung of 3650 euros for July 2024 through June 2025 paid on 15 July 2024',
       target_fixture='cross_year_weg')
def cross_year_insurance_weg(world, seed_data):
    user = str(seed_data['user_a_admin_id'])
    world.actor = world.administrator_of('Verwaltung Alpha')
    world.actor_organization = 'Verwaltung Alpha'
    home = create(world, '/api/properties', {'name': 'WEG Bergstraße 3',
        'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Bergstraße', 'reason': 'Synthetic settlement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic settlement'}]}}, keyed=True)
    unit = create(world, '/api/units', {'property_id': home['id'], 'number': '1',
        'usage_type': 'WOHNUNG', 'mea': '1000', 'area': '100'})
    person = create_person(world, 'Verwaltung Alpha', 'Theo Einfach')
    owner = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'],
        'valid_from': '2020-01-01'})
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Bergstraße', 'valid_from': '2024-01-01', 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic settlement'}, keyed=True)
    basis = {'property_id': home['id'], 'accounting_scope_id': scope['id']}
    account = create(world, '/api/bank-accounts', {**basis, 'account_type': 'LAUFEND',
        'iban': 'DE89370400440532013000', 'label': 'Girokonto'})
    world_data = {'owner': owner['id'], 'basis': basis, 'bank': account['id']}
    insurance = add_cost(world, world_data, 'GEBAEUDEVERSICHERUNG', '3650.00', invoice='2024-07-01',
                         service=('2024-07-01', '2025-06-30'), number='RE-VERSICHERUNG')
    pay_cost(world, account['id'], insurance, '3650.00', '2024-07-15')
    runs = {}
    for year in (2024, 2025):
        plan = create(world, '/api/economic-plans', {**basis, 'plan_year': year,
            'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
        values = {'planned_costs': [{'category_code': 'GEBAEUDEVERSICHERUNG', 'label': 'Gebäudeversicherung',
            'planned_amount': '3650.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
        world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
        response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
        assert response.status_code == 200, response.text
        run = create(world, '/api/weg-settlements', {**basis, 'economic_plan_id': plan['id'],
            'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
        runs[year] = run['id']
    return {**world_data, 'runs': runs, 'declarations': []}


def add_cost(world, w, code, amount, *, invoice, service, number):
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == code)
    cost = create(world, '/api/cost-entries', {**w['basis'], 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': number,
        'invoice_date': invoice, 'service_period_from': service[0], 'service_period_to': service[1],
        'gross_amount': amount, 'owner_distribution_key': 'MEA',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL'})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    return cost['id']


@given('the WEG has Heizung zentral of 7665 euros for October 2024 through September 2025')
def cross_year_heating(world, cross_year_weg):
    add_cost(world, cross_year_weg, 'HEIZUNG_ZENTRAL', '7665.00', invoice='2025-10-15',
             service=('2024-10-01', '2025-09-30'), number='RE-HEIZUNG')


@given('the WEG has Gartenpflege of 480 euros invoiced on 28 December 2024 without a bank line')
def unpaid_garden(world, cross_year_weg):
    cross_year_weg['garden'] = add_cost(world, cross_year_weg, 'GARTENPFLEGE', '480.00', invoice='2024-12-28',
                                        service=('2024-12-28', '2024-12-28'), number='RE-GARTEN-2024')


def compute_year(world, w, year):
    values = {'paid_advances': [{'owner_profile_id': w['owner'], 'paid_total': '0.00'}],
              'cost_payments': w['declarations']}
    world.run(attest_fixture(world.actor, 'settlement', w['runs'][year], values))
    return world.act('POST', f"/api/weg-settlements/{w['runs'][year]}/compute", json=values)


@when('I compute the WEG annual settlements for 2024 and 2025')
def compute_cross_year_settlements(world, cross_year_weg):
    for year in (2024, 2025):
        response = compute_year(world, cross_year_weg, year)
        assert response.status_code == 200, response.text
        cross_year_weg[f'statement_{year}'] = response.json()


@when('I compute the 2024 WEG annual settlement')
def compute_2024_settlement(world, cross_year_weg):
    response = compute_year(world, cross_year_weg, 2024)
    cross_year_weg['response'] = response
    if response.status_code == 200:
        cross_year_weg['statement_2024'] = response.json()


@when('I declare the Gartenpflege paid on 30 December 2024 from the Girokonto and compute again')
def declare_garden_paid(world, cross_year_weg):
    w = cross_year_weg
    w['declarations'] = [{'cost_entry_id': w['garden'], 'paid_on': '2024-12-30', 'bank_account_id': w['bank']}]
    w['response'] = compute_year(world, w, 2024)
    assert w['response'].status_code == 200, w['response'].text
    w['statement_2024'] = w['response'].json()


@when('I declare the Gartenpflege as not paid in the year and compute again')
def declare_garden_unpaid(world, cross_year_weg):
    w = cross_year_weg
    w['declarations'] = [{'cost_entry_id': w['garden'], 'paid_on': None, 'bank_account_id': None}]
    w['response'] = compute_year(world, w, 2024)
    assert w['response'].status_code == 200, w['response'].text
    w['statement_2024'] = w['response'].json()


@then('the calculation is refused naming the Gartenpflege invoice RE-GARTEN-2024')
def refused_naming_invoice(cross_year_weg):
    response = cross_year_weg['response']
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert detail['code'] == 'financial_inputs_incomplete'
    assert 'RE-GARTEN-2024' in detail['message'] and '28.12.2024' in detail['message']
    assert 'Gemeinschaftskonto' in detail['message'] and 'nicht gezahlt' in detail['message']
    assert [(b['code'], b['cost_entry_id']) for b in detail['blockers']] == [
        ('cost_payment_missing', cross_year_weg['garden'])]


def statement_lines(w, year, code):
    lines = w[f'statement_{year}']['lines']
    return [row for row in lines if row['line_type'] == 'COST' and row['cost_category_code'] == code]


@then(parsers.parse('the 2024 settlement charges {first:d} euros of Gesamtkosten and the 2025 settlement charges {second:d} euros'))
def cross_year_total_costs(world, cross_year_weg, first, second):
    assert cross_year_weg['statement_2024']['total_cost'] == f'{first}.00'
    assert cross_year_weg['statement_2025']['total_cost'] == f'{second}.00'


@then(parsers.parse('the 2024 settlement charges {total:d} euros of Gesamtkosten'))
def cross_year_one_total(cross_year_weg, total):
    assert cross_year_weg['statement_2024']['total_cost'] == f'{total}.00'


@then(parsers.parse("the owner's share is {first:d} euros in the 2024 settlement and {second:d} euros in the 2025 settlement"))
def cross_year_owner_share(world, cross_year_weg, first, second):
    w = cross_year_weg
    for year, amount in ((2024, first), (2025, second)):
        owner = statement_block(w[f'statement_{year}'], w['owner'])
        assert owner['owner_cost_total'] == f'{amount}.00'


@then(parsers.parse('both settlements together charge exactly {total:d} euros'))
def cross_year_sum_exact(world, cross_year_weg, total):
    got = sum((Decimal(cross_year_weg[f'statement_{year}']['total_cost']) for year in (2024, 2025)), Decimal('0.00'))
    assert got == Decimal(total)


@then(parsers.parse('the 2024 settlement charges Gebäudeversicherung {insurance:d} and Heizung zentral {heating:d} euros'))
def cross_year_2024_lines(cross_year_weg, insurance, heating):
    assert [row['amount'] for row in statement_lines(cross_year_weg, 2024, 'GEBAEUDEVERSICHERUNG')] == [f'{insurance}.00']
    assert [row['amount'] for row in statement_lines(cross_year_weg, 2024, 'HEIZUNG_ZENTRAL')] == [f'{heating}.00']
    assert statement_lines(cross_year_weg, 2024, 'GEBAEUDEVERSICHERUNG')[0]['note'] == 'gezahlt am 15.07.2024'


@then(parsers.parse('the 2025 settlement charges no Gebäudeversicherung and Heizung zentral {heating:d} euros'))
def cross_year_2025_lines(cross_year_weg, heating):
    assert statement_lines(cross_year_weg, 2025, 'GEBAEUDEVERSICHERUNG') == []
    assert [row['amount'] for row in statement_lines(cross_year_weg, 2025, 'HEIZUNG_ZENTRAL')] == [f'{heating}.00']


@then(parsers.parse('both settlements together charge {total:d} euros'))
def cross_year_together(cross_year_weg, total):
    got = sum((Decimal(cross_year_weg[f'statement_{year}']['total_cost']) for year in (2024, 2025)), Decimal('0.00'))
    assert got == Decimal(total)


@when('the manager computes the 2024 statement and declares the Gartenpflege paid on 30 December 2024')
def declare_in_browser(browser_world, cross_year_weg):
    import re
    import os
    from playwright.async_api import expect
    b, w = browser_world, cross_year_weg
    console_errors = []

    async def save_coverage():
        await b.page.get_by_role('checkbox', name=re.compile('^Alle angezeigten Beträge')).check()
        await b.page.get_by_role('button', name='Datengrundlage speichern', exact=True).click()
        await expect(b.page.get_by_role('status').filter(has_text='Prüfung gespeichert')).to_be_visible()

    async def capture(locator, name):
        if os.environ.get('VERWALINO_CAPTURE_DESIGN') != '1':
            return
        directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-cost-payments'
        directory.mkdir(parents=True, exist_ok=True)
        width = b.page.viewport_size['width']
        await locator.scroll_into_view_if_needed()
        await locator.screenshot(path=str(directory / f'{name}-{width}.png'))

    async def run():
        # The refusal of the first calculation is the expected 422 of the cost without a payment record.
        b.page.on('console', lambda message: console_errors.append(message.text)
                  if message.type == 'error' and '422' not in message.text else None)
        await b.visit(f"/weg-abrechnungen/{w['runs'][2024]}")
        await b.page.get_by_role('textbox', name='Tatsächlich gezahltes Hausgeld · Theo Einfach').fill('0,00')
        await b.page.get_by_label('Grundlage der Prüfung').fill('Kontoauszüge 2024 vollständig geprüft')
        await save_coverage()
        await b.page.get_by_role('button', name='Berechnen', exact=True).click()
        card = b.page.get_by_role('region', name='Zahlung der Kosten klären')
        await expect(card).to_be_visible()
        await expect(b.page.get_by_text('RE-GARTEN-2024', exact=False).first).to_be_visible()
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            await capture(card, 'declaration-open')
        await b.page.set_viewport_size({'width': 1280, 'height': 1000})
        await choose(card.get_by_role('combobox', name=re.compile('^Zahlung · Gartenpflege')), 'paid')
        await fill_date(card.get_by_label(re.compile('^Zahlungsdatum · Gartenpflege')), '2024-12-30')
        await choose(card.get_by_role('combobox', name=re.compile('^Gemeinschaftskonto · Gartenpflege')), label='Girokonto')
        await save_coverage()
        await b.page.get_by_role('button', name='Berechnen', exact=True).click()
        await expect(b.page.get_by_text('laut Erklärung gezahlt am 30.12.2024')).to_be_visible()
        await expect(b.page.get_by_text('gezahlt am 15.07.2024', exact=True)).to_be_visible()
        await expect(b.page.get_by_text('Kosten werden im Jahr der Zahlung berücksichtigt')).to_be_visible()
        await expect(b.page.get_by_text('6.062,00 €').first).to_be_visible()
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            if width == 360:
                await expect(b.page.locator('aside')).to_have_count(0)
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
            await capture(card, 'declaration-chosen')
            await capture(b.page.locator('table').filter(has=b.page.locator('th', has_text='Schlüssel')).first, 'statement')

    b.run(run())
    assert not console_errors, console_errors


@then('the declaration card and the statement with its payment notes fit desktop and a 360 pixel phone')
def declaration_fits(browser_world):
    pass


@then('both owners have zero Spitze with reserve Soll of 3600 and 2400 euros and Hausgeld Soll of 7800 and 5200 euros')
def planned_reserve_has_no_spitze(world, weg_balance):
    w = weg_balance
    for owner_id, reserve, advance in zip(w['owners'], ('3600.00', '2400.00'), ('7800.00', '5200.00')):
        result = next(o for o in w['statement']['owner_results'] if o['owner_profile_id'] == owner_id)
        assert result['abrechnungsspitze'] == '0.00'
        assert result['plan_soll'] == advance
        line = next(ln for ln in w['statement']['lines']
                    if ln['line_type'] == 'RESERVE_SOLL' and ln['addressee_owner_profile_id'] == owner_id)
        assert line['amount'] == reserve
    response = world.act('GET', f"/api/weg-settlements/{w['run']}/pdf")
    assert response.status_code == 200
    # The planned reserve is part of the unit's Spitze (#899): it is named in the unit block of each owner.
    content = pdf_text(response.content)
    assert content.count('zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)') == 2
    assert content.count('Abrechnungsspitze der Einheit (vorläufig)') == 2


def draft_plan_of_co_owned_units(world, seed_data, bernd_share, carla_share):
    """Two units of 500 MEA, Bernd and Carla co-owning unit 2, 1000 euros of costs and a draft plan."""
    user = str(seed_data['user_a_admin_id'])
    world.actor = world.administrator_of('Verwaltung Alpha')
    world.actor_organization = 'Verwaltung Alpha'
    home = create(world, '/api/properties', {'name': 'WEG Birkenweg 7',
        'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Birkenweg', 'reason': 'Synthetic settlement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic settlement'}]}}, keyed=True)
    units = {number: create(world, '/api/units', {'property_id': home['id'], 'number': number,
        'usage_type': 'WOHNUNG', 'mea': '500', 'area': '100'}) for number in ('1', '2')}
    owners, entries = {}, {}
    for name, number, share in (('Anna Alt', '1', None), ('Bernd Bunt', '2', bernd_share),
                                ('Carla Clever', '2', carla_share)):
        person = create_person(world, 'Verwaltung Alpha', name)
        owner = create(world, '/api/owner-profiles', {'person_id': person.id})
        body = {'unit_id': units[number]['id'], 'owner_profile_id': owner['id'], 'valid_from': '2020-01-01'}
        entries[name.split()[0]] = create(world, '/api/ownership', {**body, 'mea_share': share} if share else body)
        owners[name.split()[0]] = owner['id']
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Birkenweg', 'valid_from': '2026-01-01', 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic settlement'}, keyed=True)
    basis = {'property_id': home['id'], 'accounting_scope_id': scope['id']}
    account = create(world, '/api/bank-accounts', {**basis, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'WEG Giro'})
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'GARTENPFLEGE')
    cost = create(world, '/api/cost-entries', {**basis, 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': 'RE-BIRKENWEG',
        'invoice_date': '2026-02-01', 'service_period_from': '2026-01-01',
        'service_period_to': '2026-12-31', 'gross_amount': '1000.00',
        'owner_distribution_key': 'MEA',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL'})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    pay_cost(world, account['id'], cost['id'], '1000.00', '2026-02-03')  # charged in the year it was paid (#903)
    plan = create(world, '/api/economic-plans', {**basis, 'plan_year': 2026,
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
        'planned_amount': '1000.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
    return {'owners': owners, 'plan': plan['id'], 'entries': entries, 'unit_2': units['2']['id'],
            'basis': basis, 'values': values}


@given(parsers.parse('Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of {bernd_share} and {carla_share}, '
                     'both units of 500 MEA with 1000 euros of costs by MEA'), target_fixture='co_owned')
def co_owned_units_world(world, seed_data, bernd_share, carla_share):
    w = draft_plan_of_co_owned_units(world, seed_data, bernd_share, carla_share)
    world.run(attest_fixture(world.actor, 'economic_plan', w['plan'], w['values']))
    response = world.act('POST', f"/api/economic-plans/{w['plan']}/finalize", json=w['values'])
    assert response.status_code == 200, response.text
    run = create(world, '/api/weg-settlements', {**w['basis'], 'economic_plan_id': w['plan'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    world.data['levy_basis'] = w['basis']
    return {**w, 'run': run['id']}


@given(parsers.parse('Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of {bernd_share} and {carla_share}, '
                     'both units of 500 MEA with a draft Wirtschaftsplan of 1000 euros'), target_fixture='co_owned')
def co_owned_plan_world(world, seed_data, bernd_share, carla_share):
    return draft_plan_of_co_owned_units(world, seed_data, bernd_share, carla_share)


def compute_co_owned(world, w):
    values = {'paid_advances': [{'owner_profile_id': oid, 'paid_total': '0.00'} for oid in w['owners'].values()]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    return world.act('POST', f"/api/weg-settlements/{w['run']}/compute", json=values)


@when('I compute the WEG annual settlement of the co-owned units')
def compute_co_owned_units(world, co_owned):
    response = compute_co_owned(world, co_owned)
    assert response.status_code == 200, response.text
    co_owned['statement'] = response.json()


@when('I try to compute the WEG annual settlement of the co-owned units')
def try_compute_co_owned_units(world, co_owned):
    co_owned['response'] = compute_co_owned(world, co_owned)


@then('the calculation is refused in German, names unit 2 and points to correcting its shares')
def co_owned_refusal_points_to_correction(co_owned):
    response = co_owned['response']
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['unit_number'], detail['share_sum']) == ('weg_co_owner_shares_mismatch', '2', '80')
    assert 'Einheit 2' in detail['message'] and '„Korrigieren“' in detail['message']


@when(parsers.parse("I correct {name}'s share of unit 2 to {share}"))
def correct_share(world, co_owned, name, share):
    entry = co_owned['entries'][name]
    response = world.act('POST', f"/api/ownership/{entry['id']}/correction",
                         json={'valid_from': entry['valid_from'], 'mea_share': share})
    assert response.status_code == 201, response.text
    co_owned['entries'][name] = response.json()


@when(parsers.parse("Bernd's ownership of unit 2 ends on {day} {month} 2026"))
def bernds_ownership_ends(world, co_owned, day, month):
    end_ownership(world, co_owned, 'Bernd', iso_day(f'{day} {month} 2026'))


def end_ownership(world, co_owned, name, last_day):
    response = world.act('PATCH', f"/api/ownership/{co_owned['entries'][name]['id']}", json={'valid_to': last_day})
    assert response.status_code == 200, response.text
    co_owned['entries'][name] = response.json()


def sole_owner_refusal(co_owned, owner, name, unit, start, end):
    response = co_owned['response']
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['unit_number'], detail['owner_profile_id'], detail['span_start'], detail['span_end']) == (
        'weg_sole_owner_share_mismatch', unit, co_owned['owners'][owner], start, end)
    for expected in (name, f'Einheit {unit}', f'{end[8:]}.{end[5:7]}.{end[:4]}', 'statt leer, 1 oder 100', '„Korrigieren“'):
        assert expected in detail['message']


@then('the calculation is refused in German, names Carla, unit 2 and the days from 01.12.2026 to the key date 31.12.2026')
def gap_reaching_the_key_date_refusal(co_owned):
    sole_owner_refusal(co_owned, 'Carla', 'Carla Clever', '2', '2026-12-01', '2026-12-31')


@then('the calculation is refused in German, names Anna, unit 1 and the whole year up to the key date 31.12.2026')
def stale_sole_owner_share_refusal(co_owned):
    sole_owner_refusal(co_owned, 'Anna', 'Anna Alt', '1', '2026-01-01', '2026-12-31')


@when(parsers.parse("I correct Anna's share of unit 1 to {share}"))
def correct_annas_share(world, co_owned, share):
    entry = co_owned['entries']['Anna']
    response = world.act('POST', f"/api/ownership/{entry['id']}/correction",
                         json={'valid_from': entry['valid_from'], 'mea_share': share})
    assert response.status_code == 201, response.text
    co_owned['entries']['Anna'] = response.json()


@then("the history of unit 2 shows Carla's two earlier entries as corrected, with who corrected them and when")
def history_shows_the_correction(world, co_owned):
    response = world.act('GET', '/api/ownership', params={'unit_id': co_owned['unit_2']})
    assert response.status_code == 200, response.text
    rows = [row for row in response.json() if row['owner_profile_id'] == co_owned['owners']['Carla']]
    current = [row for row in rows if row['corrected_at'] is None]
    earlier = [row for row in rows if row['corrected_at']]
    assert [Decimal(row['mea_share']) for row in current] == [50]
    assert sorted(Decimal(row['mea_share']) for row in earlier) == [30, 50]  # the mistaken entry and the first one
    assert all(row['corrected_by_name'] for row in earlier)
    assert len(response.json()) == 4  # Bernd and Carla's three entries


@then("Anna's unit costs 500 euros and Bernd and Carla's unit costs 500 euros once")
def co_owned_cost_shares(co_owned):
    owners, run = co_owned['owners'], co_owned['statement']
    assert len(run['block_results']) == 2
    assert statement_block(run, owners['Anna'])['owner_cost_total'] == '500.00'
    joint = statement_block(run, owners['Bernd'])
    assert joint is statement_block(run, owners['Carla'])
    assert joint['owner_cost_total'] == '500.00'


@then('the calculation is refused in German because the shares of unit 2 do not add up')
def co_owned_refusal(co_owned):
    response = co_owned['response']
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['unit_number'], detail['share_sum']) == ('weg_co_owner_shares_mismatch', '2', '0.9')
    assert 'Einheit 2' in detail['message'] and 'statt 1 oder 100' in detail['message']


def plan_request(world, w, action):
    world.run(attest_fixture(world.actor, 'economic_plan', w['plan'], w['values']))
    return world.act('POST', f"/api/economic-plans/{w['plan']}/{action}", json=w['values'])


@when('I try to compute the Wirtschaftsplan of the co-owned units')
def try_compute_plan(world, co_owned):
    co_owned['response'] = plan_request(world, co_owned, 'compute')


@when('I compute the Wirtschaftsplan of the co-owned units')
def compute_plan(world, co_owned):
    response = plan_request(world, co_owned, 'compute')
    assert response.status_code == 200, response.text
    co_owned['planned'] = response.json()


@when('I try to finalize the Wirtschaftsplan of the co-owned units')
def try_finalize_plan(world, co_owned):
    co_owned['response'] = plan_request(world, co_owned, 'finalize')


@then('the Wirtschaftsplan is refused in German, names unit 2 and the sum 80 and points to correcting its shares')
def plan_refusal_points_to_correction(co_owned):
    response = co_owned['response']
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert (detail['code'], detail['unit_number'], detail['date'], detail['share_sum']) == (
        'weg_co_owner_shares_mismatch', '2', '2026-01-01', '80')
    assert 'Einheit 2' in detail['message'] and 'zusammen 80 statt 1 oder 100' in detail['message']
    assert '„Korrigieren“' in detail['message'] and 'Wirtschaftsplan' in detail['message']


@then('the Wirtschaftsplan is still a draft')
def plan_is_still_a_draft(world, co_owned):
    page = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()
    assert (page['status'], page['finalized_at']) == ('draft', None)


@then('no Hausgeld was calculated for its owners')
def plan_has_no_owner_advances(world, co_owned):
    page = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()
    assert not [line for line in page['lines'] if line['line_type'] == 'OWNER_ADVANCE']


@then("Anna's yearly Hausgeld is 500 euros and Bernd's and Carla's are 250 euros each")
def plan_advances_of_the_co_owners(world, co_owned):
    page = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()
    advances = {line['owner_profile_id']: line['planned_amount']
                for line in page['lines'] if line['line_type'] == 'OWNER_ADVANCE'}
    assert advances == {co_owned['owners']['Anna']: '500.00', co_owned['owners']['Bernd']: '250.00',
                        co_owned['owners']['Carla']: '250.00'}


@then('the plan records the plan engine version m4.4.0')
def plan_engine_version(co_owned):
    assert co_owned['planned']['engine_version'] == 'm4.4.0'


@then('the Wirtschaftsplan shows no amounts, also when it is opened again')
def plan_shows_no_amounts(world, co_owned):
    for _opened in range(2):
        page = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()
        assert (page['status'], page['lines'], page['addressees']) == ('draft', [], [])


@then('the Wirtschaftsplan still offers its costs for editing')
def plan_still_offers_its_costs(world, co_owned):
    page = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()
    assert [Decimal(row['planned_amount']) for row in page['draft_inputs']['planned_costs']] == [Decimal('1000')]


@when('I finalize the Wirtschaftsplan of the co-owned units')
def finalize_plan_of_co_owned(world, co_owned):
    response = plan_request(world, co_owned, 'finalize')
    assert response.status_code == 200, response.text
    co_owned['frozen'] = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()


@when('I try to compute and to finalize the finalized Wirtschaftsplan')
def try_compute_and_finalize_finalized(world, co_owned):
    co_owned['responses'] = [world.act('POST', f"/api/economic-plans/{co_owned['plan']}/{action}", json=co_owned['values'])
                             for action in ('compute', 'finalize')]


@then('both are refused because the Wirtschaftsplan is finalized')
def both_refused_as_finalized(co_owned):
    assert [response.status_code for response in co_owned['responses']] == [409, 409]


@then('the finalized Wirtschaftsplan is unchanged')
def finalized_plan_is_unchanged(world, co_owned):
    page = world.act('GET', f"/api/economic-plans/{co_owned['plan']}").json()
    assert page['status'] == 'finalized' and page == co_owned['frozen']

# ---------------------------------------------------------------------------
# #405: a special levy is an additional Soll of the owner
# ---------------------------------------------------------------------------
MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
          'November', 'December')


def iso_day(text):
    day, month, year = text.split()
    return f'{int(year):04d}-{MONTHS.index(month) + 1:02d}-{int(day):02d}'


def book_payment(world, w, owner, amount, payment_type, value_date, **period):
    payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN',
        'owner_profile_id': owner, 'amount': amount, 'value_date': value_date,
        'payment_type': payment_type, **period})
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, response.text


def owner_row(statement, owner):
    return next(row for row in statement['owner_results'] if row['owner_profile_id'] == owner)


def levy_figure(statement, owner, key='levy_soll'):
    """The owner's levy figure; a statement without levy figures reports none, which is zero."""
    return Decimal(statement_block(statement, owner).get(key) or '0.00')


def levy_soll(statement, owner):
    return levy_figure(statement, owner)


@given('the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros', target_fixture='weg_balance')
def roof_repair_balance(world, seed_data):
    return create_balance_world(world, seed_data, actual_cost='12000.00', planned_cost='7000.00')


@given('Anna and Berta have paid their Hausgeld in full')
def hausgeld_in_full(world, weg_balance):
    w = weg_balance
    for owner, amount in zip(w['owners'], ('4200.00', '2800.00')):
        book_payment(world, w, owner, amount, 'HAUSGELD_VORSCHUSS', '2026-12-01', period_year=2026)


@given(parsers.parse('a resolved special levy of {amount:d} euros is due on {due}'))
def resolved_levy(world, amount, due):
    basis = world.data['levy_basis']
    meeting = create(world, '/api/meetings', {'property_id': basis['property_id'], 'meeting_date': '2026-02-10',
        'meeting_type': 'ORDENTLICH', 'location': 'Gemeinschaftsraum'})
    agenda = create(world, f"/api/meetings/{meeting['id']}/agenda", {'meeting_id': meeting['id'], 'title': 'Dachreparatur'})
    assert world.act('POST', f"/api/meetings/{meeting['id']}/hold").status_code == 200
    resolution = create(world, '/api/meetings/resolutions', {'meeting_id': meeting['id'], 'agenda_item_id': agenda['id'],
        'wording': f'Dachreparatur durch Sonderumlage von {amount} € finanzieren.',
        'votes_yes': 2, 'votes_no': 0, 'votes_abstain': 0, 'result': 'ANGENOMMEN'})
    world.data['levy'] = create(world, '/api/special-levies', {**basis, 'amount': f'{amount}.00',
        'due_date': iso_day(due), 'resolution_id': resolution['id']})


@given(parsers.parse('Anna has paid {anna:d} euros of the levy and Berta {berta:d} euros'))
def levy_payments(world, weg_balance, anna, berta):
    w = weg_balance
    for owner, amount in zip(w['owners'], (anna, berta)):
        if amount:
            book_payment(world, w, owner, f'{amount}.00', 'SONDERZAHLUNG', '2026-03-05', period_year=2026, period_month=3)


@given(parsers.parse('Anna has paid {amount:d} euros of the levy assigned to {month} {year:d} with value date {value_date}'))
def levy_payment_by_value_date(world, weg_balance, amount, month, year, value_date):
    w = weg_balance
    book_payment(world, w, w['owners'][0], f'{amount}.00', 'SONDERZAHLUNG', iso_day(value_date),
                 period_year=year, period_month=MONTHS.index(month) + 1)


@given("Berta's ownership entry was corrected to start on 1 June 2019")
def berta_entry_corrected(world, weg_balance):
    w = weg_balance
    rows = world.act('GET', '/api/ownership', params={'unit_id': w['units'][1]}).json()
    entry = next(row for row in rows if row['owner_profile_id'] == w['owners'][1])
    response = world.act('POST', f"/api/ownership/{entry['id']}/correction",
                         json={'valid_from': '2019-06-01', 'mea_share': entry['mea_share']})
    assert response.status_code == 201, response.text


@when('I compute the WEG annual settlement with the levy')
def compute_with_levy(world, weg_balance):
    w = weg_balance
    values = {'paid_advances': [{'owner_profile_id': owner, 'paid_total': '0.00'} for owner in w['owners']]}
    world.run(attest_fixture(world.actor, 'settlement', w['run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['run']}/compute", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


@then(parsers.parse("Anna's Spitze is {anna} euros and Berta's is {berta} euros"))
def levy_spitzen(weg_balance, anna, berta):
    w = weg_balance
    assert [statement_block(w['statement'], owner)['abrechnungsspitze'] for owner in w['owners']] == [
        f'{Decimal(anna):.2f}', f'{Decimal(berta):.2f}']
    # The owners' Spitzen add up to the run's total: costs - plan Soll - levies.
    assert Decimal(w['statement']['balance']) == Decimal(anna) + Decimal(berta)


@then(parsers.parse('their levy Soll is {anna_soll} and {berta_soll} euros and paid {anna_paid} and {berta_paid} euros'))
def levy_figures(weg_balance, anna_soll, berta_soll, anna_paid, berta_paid):
    w = weg_balance
    assert [levy_figure(w['statement'], owner) for owner in w['owners']] == [Decimal(anna_soll), Decimal(berta_soll)]
    assert [levy_figure(w['statement'], owner, 'levy_paid') for owner in w['owners']] == [
        Decimal(anna_paid), Decimal(berta_paid)]


@then(parsers.parse("Anna's payment is {anna} euros and Berta's is {berta} euros"))
def levy_payment_amounts(weg_balance, anna, berta):
    w = weg_balance
    assert [statement_block(w['statement'], owner)['payment_amount'] for owner in w['owners']] == [
        f'{Decimal(anna):.2f}', f'{Decimal(berta):.2f}']


@then('the PDF shows the levy Soll and payment of Anna and Berta')
def levy_pdf(world, weg_balance):
    w = weg_balance
    w['pdf'] = world.look(world.actor, f"/api/weg-settlements/{w['run']}/pdf").content
    content = pdf_text(w['pdf'])
    for expected in ('Sonderumlage-Soll', 'Sonderumlage gezahlt', 'Rückstand / Guthaben aus Sonderumlage',
                     '3.000,00', '2.000,00', 'Sonderumlage: Soll aus den beschlossenen Sonderumlagen'):
        assert expected in content
    w['frozen'] = world.look(world.actor, f"/api/weg-settlements/{w['run']}").json()


@when('Anna pays another 100 euros of the levy')
def levy_late_payment(world, weg_balance):
    w = weg_balance
    book_payment(world, w, w['owners'][0], '100.00', 'SONDERZAHLUNG', '2026-04-02', period_year=2026, period_month=4)


@then('the finalized statement, its digest and its PDF are unchanged')
def levy_statement_frozen(world, weg_balance):
    w = weg_balance
    reloaded = world.look(world.actor, f"/api/weg-settlements/{w['run']}").json()
    assert reloaded['owner_results'] == w['frozen']['owner_results']
    assert reloaded['snapshot_sha256'] == w['frozen']['snapshot_sha256']
    assert world.look(world.actor, f"/api/weg-settlements/{w['run']}/pdf").content == w['pdf']


@then(parsers.parse('the levy Soll is 3000 euros for Anna, {berta:d} euros for Berta and {clara:d} euros for her successor Clara'))
def levy_follows_the_due_date_owner(weg_balance, berta, clara):
    w = weg_balance
    anna_id, berta_id, clara_id = w['owners']
    assert [levy_soll(w['statement'], owner) for owner in (anna_id, berta_id, clara_id)] == [
        Decimal('3000.00'), Decimal(berta), Decimal(clara)]


@then('the levy Soll is 500 euros for Anna and 500 euros jointly for Bernd and Carla')
def co_owners_share_the_levy(co_owned):
    owners, run = co_owned['owners'], co_owned['statement']
    assert levy_soll(run, owners['Anna']) == 500
    joint = statement_block(run, owners['Bernd'])
    assert joint is statement_block(run, owners['Carla'])
    assert joint['levy_soll'] == '500.00'


@then('the levy Soll is 3000 euros for Anna and 2000 euros once for Berta')
def corrected_entry_counts_once(weg_balance):
    w = weg_balance
    assert [levy_soll(w['statement'], owner) for owner in w['owners']] == [Decimal('3000.00'), Decimal('2000.00')]
    assert sum(levy_soll(w['statement'], owner) for owner in w['owners']) == Decimal('5000.00')


@then("Anna's statement shows the special levy block without horizontal scrolling")
def levy_block_browser(browser_world, weg_balance):
    import os
    from playwright.async_api import expect

    b = browser_world
    console_errors = []

    async def check():
        b.page.on('console', lambda message: console_errors.append(message.text) if message.type == 'error' else None)
        await b.visit(f"/weg-abrechnungen/{weg_balance['run']}")
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            region = b.page.get_by_role('region', name='Hausgeld-Abgleich · Anna Berg', exact=True)
            await expect(region).to_be_visible()
            for label, value in (
                ('Abrechnungsspitze erhalten (vorläufig)', '0,00'), ('Sonderumlage-Soll', '3.000,00'),
                ('Sonderumlage gezahlt', '3.000,00'), ('Rückstand / Guthaben aus Sonderumlage', '0,00'),
                ('Zahlbetrag', '0,00')):
                row = region.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_contain_text(value)
                assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
            if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-special-levy'
                directory.mkdir(parents=True, exist_ok=True)
                card = region.locator('..')
                height = await card.evaluate('el => Math.ceil(el.getBoundingClientRect().height) + 200')
                await b.page.set_viewport_size({'width': width, 'height': max(1000, height)})
                await card.screenshot(path=str(directory / f'after-{width}.png'))
                await b.page.set_viewport_size({'width': width, 'height': 1000})
        assert not console_errors and not b.errors, (console_errors, b.errors)

    b.run(check())


@given('the sale of unit 2 from Berta to Clara from July is recorded afterwards')
def sale_recorded_after_the_levy(world, weg_balance):
    record_sale_of_unit_2(world, weg_balance)


@given('Clara has paid 2000 euros of the levy in October')
def successor_levy_payment(world, weg_balance):
    w = weg_balance
    book_payment(world, w, w['successor'], '2000.00', 'SONDERZAHLUNG', '2026-10-05', period_year=2026, period_month=10)


# ---------------------------------------------------------------------------
# #900: the accepted resolution of the owners' meeting is linked to the finalized statement; only then is the
# Abrechnungsspitze „beschlossen“, on the day of the resolution
# ---------------------------------------------------------------------------
def held_meeting(world, property_id, day):
    meeting = create(world, '/api/meetings', {'property_id': property_id, 'meeting_date': day,
        'meeting_type': 'ORDENTLICH', 'location': 'Gemeinschaftsraum'})
    assert world.act('POST', f"/api/meetings/{meeting['id']}/hold").status_code == 200
    return meeting['id']


def meeting_resolution(world, meeting, result, wording, agenda_item=None):
    return create(world, '/api/meetings/resolutions', {'meeting_id': meeting, 'agenda_item_id': agenda_item,
        'wording': wording, 'votes_yes': 2, 'votes_no': 0 if result == 'ANGENOMMEN' else 2, 'votes_abstain': 0,
        'result': result})['id']


def statement_pdf_text(world, w):
    response = world.look(world.actor, f"/api/weg-settlements/{w['run']}/pdf")
    assert response.status_code == 200, response.text
    # Long labels and sentences may wrap in the PDF: compare with single spaces.
    return ' '.join(pdf_text(response.content).split())


@given("the owners' meeting on 20 April 2027 accepted the annual settlement 2026 and rejected another motion")
def resolving_meeting(world, weg_balance, seed_data):
    w = weg_balance
    meeting = held_meeting(world, w['property'], '2027-04-20')
    agenda = create(world, f'/api/meetings/{meeting}/agenda', {'meeting_id': meeting, 'title': 'Jahresabrechnung 2026'})
    w['accepted'] = meeting_resolution(world, meeting, 'ANGENOMMEN',
        'Die Jahresabrechnung 2026 und die Abrechnungsspitzen werden beschlossen.', agenda['id'])
    w['rejected'] = meeting_resolution(world, meeting, 'ABGELEHNT', 'Die Hausgeldvorschüsse werden erhöht.')
    user = str(seed_data['user_a_admin_id'])
    neighbour = create(world, '/api/properties', {'name': 'WEG Nachbarhaus 7', 'management_type': 'WEG',
        'mea_denominator': 1000, 'data_audience': {'label': 'Nachbarhaus', 'reason': 'Synthetic settlement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic settlement'}]}}, keyed=True)
    w['elsewhere'] = meeting_resolution(world, held_meeting(world, neighbour['id'], '2027-04-20'), 'ANGENOMMEN',
        'Die Jahresabrechnung 2026 des Nachbarhauses wird beschlossen.')


@then('the statement and its PDF do not say that the Abrechnungsspitze is beschlossen')
def statement_not_resolved(world, weg_balance):
    w = weg_balance
    statement = world.act('GET', f"/api/weg-settlements/{w['run']}").json()
    assert (statement['resolution_id'], statement['resolution_date']) == (None, None)
    content = statement_pdf_text(world, w)
    assert 'Abrechnungsspitze erhalten (vorläufig)' in content
    assert 'beschlossen am' not in content and 'Abrechnungsspitze (beschlossen' not in content
    w['unlinked'] = statement


@when('I try to link the rejected resolution and an accepted resolution of another property')
def refused_resolution_links(world, weg_balance):
    w = weg_balance
    w['refused'] = [world.act('PUT', f"/api/weg-settlements/{w['run']}/resolution", json={'resolution_id': w[key]})
                    for key in ('rejected', 'elsewhere')]


@then('both links are refused with a German message and the statement has no resolution')
def resolution_links_refused(world, weg_balance):
    w = weg_balance
    assert [(r.status_code, r.json()) for r in w['refused']] == [
        (422, {'detail': 'Die Abrechnungsspitze braucht einen angenommenen Beschluss.'}),
        (404, {'detail': 'Beschluss in diesem Objekt nicht gefunden.'})]
    assert world.act('GET', f"/api/weg-settlements/{w['run']}").json() == w['unlinked']


@when('I link the accepted resolution of the meeting on 20 April 2027 to the statement')
def link_accepted_resolution(world, weg_balance):
    w = weg_balance
    response = world.act('PUT', f"/api/weg-settlements/{w['run']}/resolution", json={'resolution_id': w['accepted']})
    assert response.status_code == 200, response.text
    w['linked'] = response.json()


@then('the statement and its PDF say that the Abrechnungsspitze is beschlossen am 20.04.2027')
def statement_resolved(world, weg_balance):
    w = weg_balance
    assert (w['linked']['resolution_id'], w['linked']['resolution_date']) == (w['accepted'], '2027-04-20')
    content = statement_pdf_text(world, w)
    for expected in ('Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)',
                     'Abrechnungsspitze erhalten (beschlossen am 20.04.2027)',
                     'und ist am 20.04.2027 beschlossen (§ 28 Abs. 2 WEG)', '-800,00', '-200,00'):
        assert expected in content, expected
    assert 'vorläufig' not in content


@then('the link has not changed the finalized figures, digest and lines of the statement')
def link_keeps_the_statement(world, weg_balance):
    w = weg_balance
    reloaded = world.act('GET', f"/api/weg-settlements/{w['run']}").json()
    assert reloaded == w['linked']
    link_fields = ('resolution_id', 'resolution_date', 'owner_results')
    assert {k: v for k, v in reloaded.items() if k not in link_fields} == {
        k: v for k, v in w['unlinked'].items() if k not in link_fields}
    # The owners keep their figures; the unit blocks name the day of the resolution as their key date (#901).
    def figures(statement, key_date):
        return [{**o, 'units': [{**u, 'key_date': key_date} for u in o['units']]} for o in statement['owner_results']]
    assert figures(reloaded, None) == figures(w['unlinked'], None)
    assert {u['key_date'] for o in reloaded['owner_results'] for u in o['units']} == {'2027-04-20'}


@then("on the statement page I link the accepted resolution and Anna's Spitze reads beschlossen am 20.04.2027 "
      "without horizontal scrolling")
def link_resolution_on_the_page(browser_world, weg_balance):
    import os
    from playwright.async_api import expect
    b, w = browser_world, weg_balance
    # VERWALINO_CAPTURE_DESIGN=1 refreshes the "after" captures of DESIGN.md, =before the "before" ones.
    phase = {'1': 'after', 'before': 'before'}.get(os.environ.get('VERWALINO_CAPTURE_DESIGN', ''))
    directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-statement-resolution'

    async def capture(state, width, parts=('beschluss', 'anna')):
        directory.mkdir(parents=True, exist_ok=True)
        await b.page.wait_for_load_state('networkidle')  # the reserve ledger above the cards loads on its own
        located = {'beschluss': b.page.get_by_role('region', name='Beschluss der Eigentümerversammlung'),
                   'anna': b.page.get_by_role('heading', name='Anna Berg', exact=True).locator('..')}
        for name in parts:
            if await located[name].count():
                # A viewport as tall as the part keeps the sticky header off the capture (as for #899).
                height = await located[name].evaluate('el => Math.ceil(el.getBoundingClientRect().height) + 400')
                await b.page.set_viewport_size({'width': width, 'height': max(1000, height)})
                await located[name].screenshot(path=str(directory / f'{state}-{name}-{width}.png'), animations='disabled')
        await b.page.set_viewport_size({'width': width, 'height': 1000})

    async def check():
        await b.visit(f"/weg-abrechnungen/{w['run']}")
        anna = b.page.get_by_role('region', name='Hausgeld-Abgleich · Anna Berg', exact=True)
        await expect(anna).to_contain_text('Abrechnungsspitze erhalten (vorläufig)')
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            if phase == 'before':
                await capture('before', width)
            elif phase == 'after':
                await capture('choice', width, parts=('beschluss',))
        await b.page.set_viewport_size({'width': 1280, 'height': 1000})
        section = b.page.get_by_role('region', name='Beschluss der Eigentümerversammlung', exact=True)
        await expect(b.page.get_by_text('Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.', exact=True).first).to_be_visible()
        choice = section.get_by_label('Beschluss einmalig zuordnen')
        # Only the accepted resolution of this property is offered, with the day of the resolution.
        await expect((await native(choice)).locator('option')).to_have_count(2)
        offered = await (await native(choice)).locator('option').nth(1).inner_text()
        assert offered.startswith('20.04.2027 · ') and 'Die Jahresabrechnung 2026 und die Abrechnungsspitzen' in offered
        await choose(choice, value=w['accepted'])
        await section.get_by_role('button', name='Beschluss zuordnen', exact=True).click()
        await expect(section).to_contain_text('Die Abrechnungsspitze ist am 20.04.2027 beschlossen.')
        await expect(section.get_by_role('button', name='Beschluss zuordnen')).to_have_count(0)
        for width in (1280, 360):
            await b.page.set_viewport_size({'width': width, 'height': 1000})
            await assert_statement_badge(b.page)
            await b.page.get_by_role('button', name='Einheit 1 · Anna Berg', exact=True).click()
            unit = b.page.get_by_role('region', name='Abrechnungsspitze Einheit 1', exact=True)
            for part, label, value in ((unit, 'Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)', 'Guthaben 800,00'),
                                       (anna, 'Abrechnungsspitze erhalten (beschlossen am 20.04.2027) · Anna Berg · alle Einheiten', 'Guthaben 800,00')):
                row = part.locator('dl > div').filter(has=b.page.get_by_text(label, exact=True))
                await expect(row).to_contain_text(value)
                assert await row.evaluate('(el) => el.scrollWidth <= el.clientWidth')
            await expect(anna).not_to_contain_text('vorläufig')
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
            if phase == 'after':
                await capture('after', width)
            await b.page.get_by_role('button', name='Zurück zur Auswahl', exact=True).click()
    b.run(check())
