"""A wrong tenant statement draft is deleted for good, and the period can be started again (#556)."""
import asyncio
import re

from playwright.async_api import expect
from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.browser_common import browser_step, german_date
from tests.bdd.steps.browser_setup import create, rental
from tests.bdd.steps.records import create_bank_account
from tests.financial_coverage_helpers import attest_fixture

ZERO_ADVANCES = {'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': 'MANUAL',
                 'advance_payments_total': '0.00', 'advance_payments_source': 'MANUAL'}
PERIOD = {'period_start': '2026-01-01', 'period_end': '2026-12-31'}


def new_draft(world, lease):
    # No Abrechnungskreis: the draft is not bound to one and can disappear.
    return world.act('POST', '/api/settlements', json={
        'property_id': world.data['property']['id'], 'lease_agreement_id': lease['id'], **PERIOD, **ZERO_ADVANCES})


def statements(world):
    answer = world.act('GET', '/api/settlements', params={'property_id': world.data['property']['id']})
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


@given('a rental property whose two tenancies each have a statement draft for 2026')
def two_drafts(world, seed_data):
    rental(world, seed_data, count=2)
    world.data['drafts'] = []
    for lease in world.data['leases']:
        answer = new_draft(world, lease)
        assert answer.status_code == 201, world.describe_response()
        world.data['drafts'].append(answer.json())


@given("the data basis of the first tenancy's draft was confirmed")
def confirmed_basis(world):
    world.run(attest_fixture(world.actor, 'settlement', world.data['drafts'][0]['id'], ZERO_ADVANCES))


@given("the data basis of the first tenancy's draft was confirmed and the draft was calculated")
def confirmed_and_calculated(world):
    confirmed_basis(world)
    answer = world.act('POST', f"/api/settlements/{world.data['drafts'][0]['id']}/compute", json={})
    assert answer.status_code == 200, world.describe_response()


@given("a payment names the first tenancy's draft")
def payment_names_draft(world):
    account = create_bank_account(world, 'Verwaltung Alpha', 'Konto Nachzahlung', property_id=world.data['property']['id'])
    create(world, '/api/payments', {
        'bank_account_id': account.id, 'direction': 'IN', 'amount': '100.00', 'value_date': '2026-02-01',
        'payment_type': 'NACHZAHLUNG', 'tenant_profile_id': world.data['tenants'][0]['id'],
        'lease_agreement_id': world.data['leases'][0]['id'], 'period_year': 2026,
        'settlement_run_id': world.data['drafts'][0]['id']})


@when("the manager deletes the draft of the first tenancy")
def delete_first(world):
    world.act('DELETE', f"/api/settlements/{world.data['drafts'][0]['id']}")


@then("the first tenancy's draft is gone and the second tenancy's draft is unchanged")
def first_gone(world):
    assert world.response.status_code == 204, world.describe_response()
    first, second = world.data['drafts']
    assert world.act('GET', f"/api/settlements/{first['id']}").status_code == 404, world.describe_response()
    listed = {run['id']: run for run in statements(world)}
    assert first['id'] not in listed
    assert (listed[second['id']]['status'], listed[second['id']]['period_start']) == ('draft', '2026-01-01'), listed


@when('the manager creates the statement for the first tenancy and 2026 again')
def create_again(world):
    world.data['again'] = new_draft(world, world.data['leases'][0])


@then('the first tenancy has a new draft for 2026')
def new_first_draft(world):
    answer = world.data['again']
    assert answer.status_code == 201, answer.text
    assert answer.json()['id'] != world.data['drafts'][0]['id']
    listed = {run['id']: run for run in statements(world)}
    assert listed[answer.json()['id']]['status'] == 'draft'


@then('the manager is told that the payment keeps the draft')
def refused_with_reason(world):
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()['detail']
    assert detail['code'] == 'SETTLEMENT_DELETE_HAS_PAYMENT'
    assert 'verweist eine Zahlung' in detail['message'], detail


@then("the new draft's data basis can be confirmed and the draft calculated")
def calculated_again(world):
    run = world.data['again'].json()['id']
    world.run(attest_fixture(world.actor, 'settlement', run, ZERO_ADVANCES))
    answer = world.act('POST', f'/api/settlements/{run}/compute', json={})
    assert answer.status_code == 200, world.describe_response()


@then("the first tenancy's draft is still there")
def first_still_there(world):
    answer = world.act('GET', f"/api/settlements/{world.data['drafts'][0]['id']}")
    assert answer.status_code == 200, world.describe_response()
    assert answer.json()['status'] == 'draft'


def first_tenant(world):
    return world.data['people'][0].name


@when(parsers.parse("the manager opens the first tenancy's draft in the browser at {width:d} pixels and chooses Entwurf löschen"))
@browser_step
async def browser_delete(browser_world, width):
    page = browser_world.page
    await page.set_viewport_size({'width': width, 'height': 800})
    await browser_world.visit(f"/abrechnungen/{browser_world.world.data['drafts'][0]['id']}")
    button = page.get_by_role('button', name='Entwurf löschen', exact=True)
    await expect(button).to_be_enabled()
    asked = browser_world.world.data['asked'] = []

    async def accept(dialog):
        asked.append(dialog.message)
        await dialog.accept()
    page.once('dialog', lambda dialog: asyncio.ensure_future(accept(dialog)))
    async with page.expect_response(lambda r: r.request.method == 'DELETE' and '/api/settlements/' in r.url) as pending:
        await button.click()
    assert (await pending.value).status == 204


@then('the browser asked for a confirmation that names the tenant and the period of the draft')
def browser_asked(world):
    assert len(world.data['asked']) == 1, world.data['asked']
    question = world.data['asked'][0]
    assert first_tenant(world) in question and f"{german_date('2026-01-01')} bis {german_date('2026-12-31')}" in question, question
    assert 'endgültig löschen' in question, question


@then('the browser reports the deletion above the statement list, which no longer shows the first tenancy')
@browser_step
async def browser_list(browser_world):
    page = browser_world.page
    world = browser_world.world
    await expect(page).to_have_url(re.compile(r"/abrechnungen$"))
    status = page.get_by_role('status')
    await expect(status).to_contain_text('wurde gelöscht')
    await expect(status).to_contain_text(first_tenant(world))
    rows = page.get_by_role('row')
    await expect(rows.filter(has_text=world.data['people'][1].name)).to_have_count(1)
    await expect(rows.filter(has_text=first_tenant(world))).to_have_count(0)
    # The page is a list, not an error page.
    await expect(page.get_by_role('heading', level=1)).to_be_visible()


@when("the manager opens the first tenancy's draft in the browser at 360 pixels")
@browser_step
async def browser_open_narrow(browser_world):
    page = browser_world.page
    await page.set_viewport_size({'width': 360, 'height': 800})
    await browser_world.visit(f"/abrechnungen/{browser_world.world.data['drafts'][0]['id']}")


@then('the page says why the draft stays and offers no deletion')
@browser_step
async def browser_reason(browser_world):
    page = browser_world.page
    await expect(page.get_by_text('verweist eine Zahlung', exact=False)).to_be_visible()
    await expect(page.get_by_role('button', name='Entwurf löschen', exact=True)).to_have_count(0)
    await expect(page.get_by_role('heading', level=1)).to_contain_text('Entwurf')
