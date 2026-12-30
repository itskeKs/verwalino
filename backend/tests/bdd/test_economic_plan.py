"""Resolved Hausgeld dates through the real API and owner-notice PDF."""
from calendar import monthrange
from datetime import date, timedelta
import os
import re
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, when, then, parsers, scenarios

from tests.bdd.steps.browser_common import expect_date, fill_date
from tests.settlement_period_support import create, period_property
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup
from tests.financial_coverage_helpers import attest_fixture
from tests.test_reserve_ledger import pdf_text

scenarios(str(Path(__file__).resolve().parents[3] / 'features/economic_plan.feature'))


def month_params(month):
    year, number = map(int, month.split('-'))
    return {'period_start': f'{month}-01', 'period_end': f'{month}-{monthrange(year, number)[1]}'}


MONTHS = {name: number for number, name in enumerate(
    ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
     'November', 'December'], start=1)}


@given(parsers.parse('a finalized plan with annual Hausgeld of {amount:d} euros for one owner'))
def annual_plan(world, period_data_cleanup, amount):
    world.actor = world.administrator_of('Verwaltung Alpha')
    data = world.run(period_property(world.actor, month=1))
    plan = world.run(create(world.actor, '/api/economic-plans', {
        'property_id': data['property']['id'], 'plan_year': 2026}))
    inputs = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Garten',
        'planned_amount': f'{amount}.00'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data['hausgeld'] = {**data, 'plan': answer.json()}


@when("the manager reads the unit's full-year ledger for 2026")
def annual_unit_ledger(world):
    data = world.data['hausgeld']
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
        'period_start': '2026-01-01', 'period_end': '2026-12-31',
        'economic_plan_id': data['plan']['id']})
    assert answer.status_code == 200, world.describe_response()


@then('the total expected Hausgeld is 1000 euros')
def annual_hausgeld_total(world):
    assert world.response.json()['soll_total'] == '1000.00'


@then('the first four monthly installments are 83.34 euros and the remaining eight are 83.33 euros')
def annual_hausgeld_installments(world):
    assert [(item['period_year'], item['period_month'], item['soll'])
        for item in world.response.json()['open_items']] == [
            (2026, month, '83.34' if month <= 4 else '83.33') for month in range(1, 13)]


@then('the PDF shows 83.34 euros for January to April and 83.33 euros for May to December')
def annual_plan_pdf_installments(world):
    assert '83,34 EUR (Jan–Apr) 83,33 EUR (Mai–Dez)' in ' '.join(world.data['short_plan']['pdf'].split())


def pdf_sentences(world):
    """The PDF text on one line, a line break after a hyphen or dash taken back (`cent-` `genau`)."""
    return re.sub(r'(?<=[–-]) ', '', ' '.join(world.data['short_plan']['pdf'].split()))


@then('the sentence under the table names both amounts and does not call the installments equal')
def annual_plan_pdf_sentence(world):
    text = pdf_sentences(world)
    sentence = text[text.index('verteilt und in'):text.index('Die Zuführung zur')]
    assert 'unterscheiden sich die Raten um einen Cent und die ersten Monate tragen den überschüssigen Cent' in sentence
    assert '83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez)' in sentence
    assert 'gleiche' not in text


@then('the PDF shows twelve equal installments of 100 euros and its sentence calls them equal')
def equal_plan_pdf_sentence(world):
    text = pdf_sentences(world)
    assert '1.200,00 EUR 100,00 EUR' in text
    assert ('12 gleiche Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der 12 Raten ergibt exakt '
            'den Jahresvorschuss)') in text
    assert 'unterscheiden sich' not in text


def finalize_short_plan(world, start, end):
    world.actor = world.administrator_of('Verwaltung Alpha')
    data = world.run(period_property(world.actor, month=1))
    plan = world.run(create(world.actor, '/api/economic-plans', {
        'property_id': data['property']['id'], 'plan_year': 2026,
        'period_start': start, 'period_end': end}))
    inputs = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Garten',
        'planned_amount': '3000.00'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data['hausgeld'] = {**data, 'plan': answer.json()}


@given('a finalized plan from 1 July 2026 to 30 September 2026 with planned costs of 3000 euros for one owner')
def short_plan(world, period_data_cleanup):
    finalize_short_plan(world, '2026-07-01', '2026-09-30')


@given('a finalized plan from 15 July 2026 to 10 September 2026 with planned costs of 3000 euros for one owner')
def mid_month_plan(world, period_data_cleanup):
    finalize_short_plan(world, '2026-07-15', '2026-09-10')


@given(parsers.parse('the unit is sold with effect from {day:d} {month} 2026'))
def unit_sold(world, day, month):
    data = world.data['hausgeld']
    first = date(2026, MONTHS[month], day)
    old = world.act('GET', f"/api/ownership?unit_id={data['unit']['id']}").json()[0]
    answer = world.act('PATCH', f"/api/ownership/{old['id']}", json={'valid_to': (first - timedelta(days=1)).isoformat()})
    assert answer.status_code == 200, world.describe_response()
    person = world.run(create(world.actor, '/api/persons', {'last_name': 'Kaeufer'}))
    buyer = world.run(create(world.actor, '/api/owner-profiles', {'person_id': person['id']}))
    world.run(create(world.actor, '/api/ownership', {
        'unit_id': data['unit']['id'], 'owner_profile_id': buyer['id'], 'valid_from': first.isoformat()}))
    data['buyer'] = buyer


@when('the manager opens the plan page and its PDF')
def open_short_plan(world):
    plan = world.data['hausgeld']['plan']['id']
    page = world.act('GET', f'/api/economic-plans/{plan}')
    assert page.status_code == 200, world.describe_response()
    pdf = world.act('GET', f'/api/economic-plans/{plan}/pdf')
    assert pdf.status_code == 200, world.describe_response()
    world.data['short_plan'] = {'lines': page.json()['lines'], 'pdf': pdf_text(pdf.content)}


@then('both show a monthly Hausgeld of 1000 euros')
def short_plan_monthly(world):
    shown = world.data['short_plan']
    advances = [line for line in shown['lines'] if line['line_type'] == 'OWNER_ADVANCE']
    assert [(line['planned_amount'], line['monthly_amount']) for line in advances] == [('3000.00', '1000.00')]
    assert '3.000,00 EUR 1.000,00 EUR' in shown['pdf']


@when("the manager reads the unit's ledger from 15 July 2026 to 10 September 2026")
def mid_month_unit_ledger(world):
    data = world.data['hausgeld']
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
        'period_start': '2026-07-15', 'period_end': '2026-09-10',
        'economic_plan_id': data['plan']['id']})
    assert answer.status_code == 200, world.describe_response()


@then('the ledger names only the buyer as owner')
def ledger_names_the_buyer(world):
    data = world.data['hausgeld']
    assert [(o['owner_profile_id'], o['valid_to']) for o in world.response.json()['owners']] == [(data['buyer']['id'], None)]


@when("the manager reads the unit's ledger for 2026")
def unit_year_ledger(world):
    data = world.data['hausgeld']
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
        'period_start': '2026-01-01', 'period_end': '2026-12-31', 'economic_plan_id': data['plan']['id']})
    assert answer.status_code == 200, world.describe_response()


@then('the ledger names the seller until 15 July 2026 and the buyer from 16 July 2026')
def ledger_names_both(world):
    data = world.data['hausgeld']
    assert [(o['owner_profile_id'], o['valid_from'], o['valid_to']) for o in world.response.json()['owners']] == [
        (data['owner']['id'], '2020-01-01', '2026-07-15'), (data['buyer']['id'], '2026-07-16', None)]


@then(parsers.parse('the unit owes {first} to {last} at 400 euros each, {total:d} euros in total'))
def owes_months(world, first, last, total):
    ledger = world.response.json()
    assert [(item['period_month'], item['soll']) for item in ledger['open_items']] == [
        (month, '400.00') for month in range(MONTHS[first], MONTHS[last] + 1)]
    assert ledger['soll_total'] == f'{total}.00'


@then(parsers.parse('the installment of {month} is due on {due}'))
def installment_due(world, month, due):
    item = next(item for item in world.response.json()['open_items'] if item['period_month'] == MONTHS[month])
    assert item['due_date'] == due


@when(parsers.parse('the manager creates an owner notice for the unit from {first} to {last} as of {cutoff}'))
def unit_notice(world, first, last, cutoff):
    data = world.data['hausgeld']
    world.act('POST', '/api/dunning/owner', json={
        'period_start': first, 'period_end': last, 'unit_id': data['unit']['id'],
        'economic_plan_id': data['plan']['id'], 'reference_date': cutoff})


@then(parsers.parse('the notice is refused because the owners changed on {day}'))
def owners_changed(world, day):
    assert world.response.status_code == 422, world.describe_response()
    detail = world.response.json()['detail']
    assert detail == {'code': 'dunning_unit_owners_changed', 'message': (
        f"Im gewählten Zeitraum wechselten die Eigentümer der Einheit {world.data['hausgeld']['unit']['number']} am {day}. "
        'Bitte wählen Sie einen Zeitraum davor oder danach.')}, detail


@then(parsers.parse('the notice lists {first} to {last} and demands {total:d} euros'))
def notice_lists_months(world, first, last, total):
    assert world.response.status_code == 201, world.describe_response()
    notice = world.response.json()
    assert [item['period_month'] for item in notice['included_items']] == list(range(MONTHS[first], MONTHS[last] + 1))
    assert notice['principal_amount'] == f'{total}.00'


@when('the manager reads the Hausgeld booking offer of the plan')
def hausgeld_offer(world):
    answer = world.act('GET', f"/api/economic-plans/{world.data['hausgeld']['plan']['id']}/hausgeld-booking")
    assert answer.status_code == 200, world.describe_response()


@then('the booking offers the unit once a month with 400 euros, owed by the seller from January to July and by the buyer '
      'from August to December')
def offer_follows_the_due_dates(world):
    data = world.data['hausgeld']
    offered = [(row['unit_id'], row['period_month'], row['amount'], row['debtor_ids']) for row in world.response.json()]
    assert offered == [(data['unit']['id'], month, '400.00', [data['owner']['id'] if month <= 7 else data['buyer']['id']])
                       for month in range(1, 13)]


@when("the manager reads the unit's ledger from 1 July 2026 to 30 September 2026")
def short_plan_ledger(world):
    data = world.data['hausgeld']
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
        'period_start': '2026-07-01', 'period_end': '2026-09-30',
        'economic_plan_id': data['plan']['id']})
    assert answer.status_code == 200, world.describe_response()


@then('the total expected Hausgeld is 3000 euros')
def short_plan_total(world):
    assert world.response.json()['soll_total'] == '3000.00'


@then('the three monthly installments are 1000 euros each')
def short_plan_installments(world):
    assert [(item['period_year'], item['period_month'], item['soll'])
        for item in world.response.json()['open_items']] == [(2026, month, '1000.00') for month in (7, 8, 9)]


@given(parsers.parse('a finalized plan with monthly Hausgeld of 600 euros and due day {day}'))
def resolved_plan(world, period_data_cleanup, day):
    world.actor = world.administrator_of('Verwaltung Alpha')
    data = world.run(period_property(world.actor, month=1))
    body = {'property_id': data['property']['id'], 'plan_year': 2026}
    if day != 'default':
        body['monthly_due_day'] = int(day)
    plan = world.run(create(world.actor, '/api/economic-plans', body))
    inputs = {'planned_costs': [{'category_code': 'GARTENPFLEGE', 'label': 'Garten',
        'planned_amount': '7200.00'}], 'reserve_contribution_total': '0.00'}
    world.run(attest_fixture(world.actor, 'economic_plan', plan['id'], inputs))
    answer = world.act('POST', f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    world.data['hausgeld'] = {**data, 'plan': answer.json()}


@when(parsers.parse("the manager reads the unit's {month} ledger on {cutoff}"))
def unit_ledger(world, month, cutoff):
    data = world.data['hausgeld']
    answer = world.act('GET', f"/api/payments/mietkonto/unit/{data['unit']['id']}", params={
        **month_params(month), 'economic_plan_id': data['plan']['id'], 'as_of': cutoff})
    assert answer.status_code == 200, world.describe_response()


@then(parsers.parse('the 600 euros are not yet due and the due date is {due}'))
def not_due(world, due):
    result = world.response.json()
    assert result['balance'] == result['not_yet_due_balance'] == '600.00'
    assert result['due_balance'] == '0.00'
    assert result['open_items'][0]['due_date'] == due
    assert result['open_items'][0]['is_due'] is False


@then(parsers.parse('the 600 euros are due with the same due date {due}'))
def due_now(world, due):
    result = world.response.json()
    assert result['balance'] == result['due_balance'] == '600.00'
    assert result['not_yet_due_balance'] == '0.00'
    assert result['open_items'][0]['due_date'] == due
    assert result['open_items'][0]['is_due'] is True


@then(parsers.parse('an owner notice for {month} on {cutoff} names the due date {due}'))
def owner_notice(world, month, cutoff, due):
    data = world.data['hausgeld']
    answer = world.act('POST', '/api/dunning/owner', json={**month_params(month),
        'unit_id': data['unit']['id'], 'economic_plan_id': data['plan']['id'],
        'reference_date': cutoff})
    assert answer.status_code == 201, world.describe_response()
    notice = answer.json()
    assert notice['included_items'][0]['due_date'] == due
    answer = world.act('POST', f"/api/dunning/{notice['id']}/issue")
    assert answer.status_code == 200, world.describe_response()
    answer = world.act('GET', f"/api/dunning/{notice['id']}/pdf")
    assert answer.status_code == 200, world.describe_response()
    assert '.'.join(reversed(due.split('-'))) in pdf_text(answer.content)


@when(parsers.parse('the manager records a due day and opens the unit ledger at {width:d} pixels'))
def open_unit_browser(browser_world, width, tmp_path):
    b = browser_world
    data = b.world.data['hausgeld']
    directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/hausgeld-due' if os.getenv('VERWALINO_CAPTURE_DESIGN') == '1' else tmp_path
    directory.mkdir(parents=True, exist_ok=True)

    async def run():
        page = b.page
        await page.set_viewport_size({'width': width, 'height': 1000})
        await b.visit('/wirtschaftsplaene')
        await page.get_by_role('button', name='+ Neuer Wirtschaftsplan', exact=True).click()
        await b.select('WEG-Objekt *', data['property']['id'])
        await page.get_by_label('Wirtschaftsjahr *', exact=True).fill('2026')
        await expect_date(page.get_by_label('Zeitraum bis *', exact=True), '2026-12-31')
        due = page.get_by_label('Fälligkeitstag (monatl.)', exact=True)
        await expect(due).to_have_value('1')
        await due.fill('29')
        assert not await due.evaluate('el => el.checkValidity()')
        await due.fill('28')
        assert await due.evaluate('el => el.checkValidity()')
        await due.fill('3')
        await page.screenshot(path=str(directory / f'after-create-{width}.png'), full_page=True)
        await page.get_by_role('button', name='Anlegen', exact=True).click()
        await expect(page.get_by_text('Fälligkeit: jeweils zum 3. des Monats', exact=True)).to_be_visible()
        await b.visit(f"/wirtschaftsplaene/{data['plan']['id']}")
        await expect(page.get_by_text('Fälligkeit: jeweils zum 3. des Monats', exact=True)).to_be_visible()
        await page.screenshot(path=str(directory / f'after-plan-{width}.png'), full_page=True)
        await b.visit('/mietkonto')
        await b.select('Ansicht', 'unit')
        await b.select('Einheit *', data['unit']['id'])
        await b.select('Wirtschaftsplan (für Soll)', data['plan']['id'])
        await fill_date(page.get_by_label('Zeitraum von *', exact=True), '2026-01-01')
        await fill_date(page.get_by_label('Zeitraum bis *', exact=True), '2026-12-31')
        await fill_date(page.get_by_label('Fällig am *', exact=True), '2026-07-02')
        await page.get_by_role('button', name='Abrufen', exact=True).click()
        await b.row('Saldo', '7.200,00 €')
        await b.row('davon fällig', 'Rückstand 3.600,00 €')
        await b.row('noch nicht fällig', '3.600,00 €')
        row = page.get_by_role('row').filter(has=page.get_by_text('Juli 2026', exact=True))
        await expect(row).to_contain_text('noch nicht fällig')
        await expect(row).to_contain_text('Fällig am 03.07.2026')
        await page.get_by_role('heading', name='Kontoauszug', exact=True).evaluate("el => el.scrollIntoView({block:'start'})")
        assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        await page.screenshot(path=str(directory / f'after-ledger-{width}.png'), full_page=True)
    b.run(run())


@then('the full-year balance stays 7200 euros while July changes from future to due')
def owner_browser_due(browser_world):
    b = browser_world

    async def run():
        page = b.page
        await fill_date(page.get_by_label('Fällig am *', exact=True), '2026-07-04')
        await expect(page.get_by_role('rowheader', name='Saldo', exact=True)).to_have_count(0)
        await page.get_by_role('button', name='Abrufen', exact=True).click()
        await b.row('Saldo', '7.200,00 €')
        await b.row('davon fällig', 'Rückstand 4.200,00 €')
        await b.row('noch nicht fällig', '3.000,00 €')
        row = page.get_by_role('row').filter(has=page.get_by_text('Juli 2026', exact=True))
        await expect(row.get_by_text('fällig', exact=True)).to_be_visible()
        await expect(row).to_contain_text('Fällig am 03.07.2026')
        assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    b.run(run())
