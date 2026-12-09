"""The user check of issue #916 through real HTTP, PDF output and the statement page.

The years are relative to the clock (last year, this year): the Storno is booked now, so it falls into the statement of
the current year whenever the scenario runs. The exact dates of the owner's example (finalization 01.02.2026, Storno of
10.02.2026) are pinned in `tests/test_weg_late_storno_statement.py`, which writes the booking times itself.
"""
import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pytest_bdd import given, scenarios, then, when

from tests.bdd.steps.browser_common import resize_window
from tests.bdd.steps.browser_setup import create
from tests.bdd.steps.cost_payment import pay_cost
from tests.bdd.steps.records import create_person
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.test_reserve_ledger import pdf_text

FEATURE = str(Path(__file__).resolve().parents[3] / 'features/weg_storno_takeback.feature')
pytestmark = pytest.mark.usefixtures('period_data_cleanup')

scenarios(FEATURE)


def _this_year():
    return datetime.now(ZoneInfo('Europe/Berlin')).year


def _book(world, w, amount, value_date, year, month):
    payment = create(world, '/api/payments', {
        'bank_account_id': w['bank'], 'owner_profile_id': w['anna'], 'direction': 'IN', 'amount': amount,
        'value_date': value_date, 'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': year, 'period_month': month})
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, response.text
    return payment['id']


def _values(w):
    values = {'paid_advances': [{'owner_profile_id': w['anna'], 'paid_total': '0.00'}]}
    return values


def _draft(world, w, year):
    basis = {'property_id': w['property'], 'accounting_scope_id': w['scope']}
    return create(world, '/api/weg-settlements', {
        **basis, 'economic_plan_id': w['plans'][year], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})['id']


def _anna(statement, w):
    return next(row for row in statement['owner_results'] if row['owner_profile_id'] == w['anna'])


@given('Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month', target_fixture='storno_weg')
def storno_weg(world, seed_data):
    this, last = _this_year(), _this_year() - 1
    world.actor = world.administrator_of('Verwaltung Alpha')
    world.actor_organization = 'Verwaltung Alpha'
    user = str(seed_data['user_a_admin_id'])
    home = create(world, '/api/properties', {'name': 'WEG Lindenhof 3', 'management_type': 'WEG', 'mea_denominator': 1000,
        'data_audience': {'label': 'Lindenhof', 'reason': 'Synthetic settlement',
            'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                        'reason': 'Synthetic settlement'}]}}, keyed=True)
    unit = create(world, '/api/units', {'property_id': home['id'], 'number': '1', 'usage_type': 'WOHNUNG',
                                        'mea': '1000', 'area': '100'})
    person = create_person(world, 'Verwaltung Alpha', 'Anna Berg')
    owner = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {'unit_id': unit['id'], 'owner_profile_id': owner['id'], 'valid_from': '2020-01-01'})
    scope = create(world, '/api/accounting-scopes', {'property_id': home['id'], 'scope_type': 'WEG',
        'label': 'WEG Lindenhof', 'valid_from': f'{last}-01-01', 'whole_property': True}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {'user_id': user,
        'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'], 'reason': 'Synthetic settlement'}, keyed=True)
    basis = {'property_id': home['id'], 'accounting_scope_id': scope['id']}
    account = create(world, '/api/bank-accounts', {**basis, 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000',
                                                   'label': 'WEG Giro'})
    category = next(row for row in world.act('GET', '/api/cost-categories').json() if row['code'] == 'GARTENPFLEGE')
    cost = create(world, '/api/cost-entries', {**basis, 'cost_category_id': category['id'],
        'cost_category_plan_version': category['plan_version'], 'document_number': 'RE-GARTEN',
        'invoice_date': f'{last}-02-01', 'service_period_from': f'{last}-01-01', 'service_period_to': f'{last}-12-31',
        'gross_amount': '7200.00', 'owner_distribution_key': 'MEA', 'tenant_apportionable': 'NICHT_UMLAGEFAEHIG',
        'source': 'MANUAL'})
    assert world.act('POST', f"/api/cost-entries/{cost['id']}/confirm").status_code == 200
    pay_cost(world, account['id'], cost['id'], '7200.00', f'{last}-02-03')
    plans = {}
    for year in (last, this):
        plan = create(world, '/api/economic-plans', {**basis, 'plan_year': year,
            'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31', 'monthly_due_day': 1})
        values = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Bewirtschaftung',
            'planned_amount': '7200.00', 'cost_group': 'UMLAGEFAEHIG'}], 'reserve_contribution_total': '0.00'}
        world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], values))
        response = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=values)
        assert response.status_code == 200, response.text
        plans[year] = plan['id']
    return {'property': home['id'], 'scope': scope['id'], 'bank': account['id'], 'anna': owner['id'], 'plans': plans,
            'last': last, 'this': this}


@given('Anna has paid the 600 euros of every month of last year and the annual settlement of last year is finalized')
def last_year_finalized(world, storno_weg):
    w = storno_weg
    w['payments'] = [_book(world, w, '600.00', f"{w['last']}-{month:02d}-05", w['last'], month) for month in range(1, 13)]
    w['last_run'] = _draft(world, w, w['last'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['last_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['last_run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    assert _anna(response.json(), w)['paid'] == '7200.00'
    w['last_credit'] = Decimal(_anna(response.json(), w)['paid'])
    w['frozen'] = _frozen(world, w['last_run'])


def _frozen(world, run):
    detail = world.look(world.actor, f'/api/weg-settlements/{run}').json()
    pdf = world.look(world.actor, f'/api/weg-settlements/{run}/pdf').content
    return detail['snapshot_sha256'], detail['owner_results'], pdf


@given('Anna has paid 600 euros of Hausgeld twice at the start of this year')
def this_year_payments(world, storno_weg):
    w = storno_weg
    for month in (1, 2):
        _book(world, w, '600.00', f"{w['this']}-01-01", w['this'], month)


@when('the December payment of last year is reversed with a Storno')
def reverse_december(world, storno_weg):
    response = world.act('POST', f"/api/payments/{storno_weg['payments'][11]}/reverse", json={'note': 'Returned direct debit'})
    assert response.status_code == 201, response.text
    storno_weg['storno_day'] = datetime.now(ZoneInfo('Europe/Berlin')).date()     # the day the Storno was booked: the Berlin day of now


@then('the draft annual settlement of this year shows paid Hausgeld of 600 euros for Anna')
def draft_this_year(world, storno_weg):
    w = storno_weg
    w['this_run'] = _draft(world, w, w['this'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['this_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['this_run']}/compute", json=values)
    assert response.status_code == 200, response.text
    w['this_paid'] = Decimal(_anna(response.json(), w)['paid'])
    assert w['this_paid'] == Decimal('600.00')


@then('the two years together credit 7800 euros for 8400 euros received and 600 euros returned')
def both_years(storno_weg):
    w = storno_weg
    received, returned = Decimal('8400.00'), Decimal('600.00')
    assert w['last_credit'] + w['this_paid'] == received - returned == Decimal('7800.00')


@then('the finalized annual settlement of last year keeps its digest, figures and PDF')
def last_year_unchanged(world, storno_weg):
    w = storno_weg
    assert _frozen(world, w['last_run']) == w['frozen']


@when('I finalize the annual settlement of this year')
def finalize_this_year(world, storno_weg):
    w = storno_weg
    if 'this_run' not in w:
        w['this_run'] = _draft(world, w, w['this'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['this_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['this_run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


@then('its statement and PDF name the December payment, last year as the year that credited it, the day of the Storno and the '
      '600 euros taken back')
def statement_names_takeback(world, storno_weg):
    w = storno_weg
    last, day = w['last'], w['storno_day']
    takebacks = _anna(w['statement'], w)['takebacks']
    assert takebacks == [{'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': f'{last}-12-05', 'reversed_on': day.isoformat(),
                          'credited': [{'start': f'{last}-01-01', 'end': f'{last}-12-31'}], 'amount': '600.00'}]
    text = ' '.join(pdf_text(world.look(world.actor, f"/api/weg-settlements/{w['this_run']}/pdf").content).split())
    assert (f'Hausgeld, Zahlung vom 05.12.{last}: gutgeschrieben in der Abrechnung 01.01.{last} bis 31.12.{last}, '
            f'storniert am {day:%d.%m.%Y}, zurückgenommen 600,00 EUR') in text


@then("on the statement page Anna's Hausgeld gezahlt is 600,00 and the credit taken back is named without horizontal scrolling")
def statement_page(browser_world, storno_weg):
    from playwright.async_api import expect
    b, w = browser_world, storno_weg
    last = w['last']
    # VERWALINO_CAPTURE_DESIGN=1 refreshes the "after" captures of DESIGN.md, =before the "before" ones.
    phase = {'1': 'after', 'before': 'before'}.get(os.environ.get('VERWALINO_CAPTURE_DESIGN', ''))
    region_name = 'Hausgeld-Abgleich · Anna Berg'

    async def check():
        await b.visit(f"/weg-abrechnungen/{w['this_run']}")
        for width in (1280, 360):
            await resize_window(b.page, width, 1000)
            region = b.page.get_by_role('region', name=region_name, exact=True)
            await expect(region).to_be_visible()
            await region.scroll_into_view_if_needed()
            # the source note and what follows it (the credits taken back, the ownership) are in view on the phone too
            await region.get_by_text('Eigentümerzuordnung im Abrechnungszeitraum:').scroll_into_view_if_needed()
            if phase:
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-storno-takeback'
                directory.mkdir(parents=True, exist_ok=True)
                await b.page.screenshot(path=str(directory / f'{phase}-{width}.png'))
        for width in (1280, 360):
            await resize_window(b.page, width, 1000)
            region = b.page.get_by_role('region', name=region_name, exact=True)
            row = region.locator('dl > div').filter(has=b.page.get_by_text('Hausgeld gezahlt', exact=True))
            await expect(row).to_have_text(re.compile(r'^Hausgeld gezahlt\s*600,00\s*€\s*$'))
            await expect(region).to_contain_text('Zurückgenommene Gutschriften')
            await expect(region).to_contain_text(
                f'Hausgeld, Zahlung vom 05.12.{last}: gutgeschrieben in der Abrechnung 01.01.{last} bis 31.12.{last}, '
                f"storniert am {w['storno_day']:%d.%m.%Y}, zurückgenommen 600,00 €")
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
    b.run(check())
