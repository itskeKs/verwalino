"""A statement draft in an Abrechnungskreis with an unclassified account names the account when finalized (#553)."""
import asyncio
import hashlib

from playwright.async_api import expect
from pytest_bdd import given, then, when, parsers

from tests.bdd.steps.browser_common import browser_step
from tests.bdd.steps.browser_setup import create, rental
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401

ZERO_ADVANCES = {'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': 'MANUAL',
                 'advance_payments_total': '0.00', 'advance_payments_source': 'MANUAL'}


@given('a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis')
def blocked_draft(world, seed_data, period_data_cleanup):
    # The classified finance of this scenario is released at its end for the features that run after it.
    home = rental(world, seed_data)
    label = f"Girokonto {hashlib.sha256(world.data['scenario'].encode()).hexdigest()[:8]}"
    world.data['account'] = create(world, '/api/bank-accounts', {
        'property_id': home['id'], 'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': label})
    world.data['draft'] = create(world, '/api/settlements', {
        'property_id': home['id'], 'lease_agreement_id': world.data['leases'][0]['id'], 'accounting_scope_id': world.data['scope']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31', **{key: value for key, value in ZERO_ADVANCES.items() if 'total' in key}})


@when('the manager finalizes the statement draft')
def finalize_draft(world):
    world.act('POST', f"/api/settlements/{world.data['draft']['id']}/finalize", json={})


def statement(world):
    answer = world.act('GET', f"/api/settlements/{world.data['draft']['id']}")
    assert answer.status_code == 200, world.describe_response()
    return answer.json()


@then('the statement is still a draft')
def still_draft(world):
    run = statement(world)
    assert (run['status'], run['snapshot_sha256'], run['finalized_at']) == ('draft', None, None), run


@when('the administrator assigns the Abrechnungskreis of the rental property to the Girokonto')
def assign_scope(world):
    answer = world.act('POST', f"/api/accounting-scopes/{world.data['scope']['id']}/bindings", json={
        'resource_type': 'bank_account', 'resource_id': world.data['account']['id'], 'reason': 'Konto der Mietverwaltung'})
    assert answer.status_code == 201, world.describe_response()


@when('the manager confirms the data basis and finalizes the statement draft')
def confirm_and_finalize(world):
    world.run(attest_fixture(world.actor, 'settlement', world.data['draft']['id'], ZERO_ADVANCES))
    finalize_draft(world)


@then('the statement is finalized')
def finalized(world):
    assert world.response.status_code == 200, world.describe_response()
    assert statement(world)['status'] == 'finalized'


@when(parsers.parse('the manager chooses Finalisieren on the draft in the browser at {width:d} pixels'))
@browser_step
async def browser_finalize(browser_world, width):
    page = browser_world.page
    await page.set_viewport_size({'width': width, 'height': 800})
    await browser_world.visit(f"/abrechnungen/{browser_world.world.data['draft']['id']}")
    button = page.get_by_role('group', name='Abrechnung bearbeiten', exact=True).get_by_role('button', name='Finalisieren', exact=True)
    await expect(button).to_be_enabled()
    # The page asks before it finalizes; a browser dismisses that question unless it is answered.
    page.once('dialog', lambda dialog: asyncio.ensure_future(dialog.accept()))
    async with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/finalize')) as pending:
        await button.click()
    assert (await pending.value).status == 409


@then('the browser shows one refusal beside the buttons that names the Girokonto and the assignment')
@browser_step
async def browser_refusal(browser_world):
    page = browser_world.page
    alerts = page.get_by_role('alert')
    try:
        await expect(alerts).to_have_count(1)
        await expect(alerts).to_contain_text(f"Das Bankkonto „{browser_world.world.data['account']['label']}“ hat noch keinen Abrechnungskreis.")
        await expect(alerts).to_contain_text('unter „Bankkonten“ einen Abrechnungskreis zu')
        await expect(page.get_by_role('group', name='Abrechnung bearbeiten', exact=True).get_by_role('alert')).to_have_count(1)
        await expect(alerts.get_by_role('link')).to_have_attribute('href', '/bankkonten')
        await expect(alerts).to_be_in_viewport()
    except AssertionError as error:
        error.add_note(f"Alerts: {await alerts.all_text_contents()}")
        raise


@then('the draft still shows the status Entwurf')
@browser_step
async def browser_still_draft(browser_world):
    await expect(browser_world.page.get_by_role('heading', level=1)).to_contain_text('Entwurf')
