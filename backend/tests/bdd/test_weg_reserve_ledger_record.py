"""Bind the user checks of #1120 through the HTTP API: the reserve ledger of a statement follows its payment record.

By hand (one owner holds the whole WEG, no reserve part in the plan, so a Hausgeld payment carries no reserve cash): 2025 with a
Hausgeld of 11.000,00 € and a Rücklagenanteil of 1.000,00 € against a Soll of 12.000,00 € credits the share in full (paid
12.000,00 €) and takes it out of the reserve again (split -1.000,00 €): closing 0,00 €. The share reversed on 10.02.2026 is taken
back by 2026: its Storno lists -1.000,00 € and what 2025 took out comes back (+1.000,00 €, „Rücklagenanteil zurückgenommen“); 2026
with 12.000,00 € Hausgeld credits 11.000,00 € and closes at 0,00 €. With a Soll of 11.500,00 € the share covers 500,00 € (paid
11.500,00 €), 500,00 € leave the reserve and 500,00 € stay: 2025' closes at 500,00 €, while 2026, finalized on 0,00 €, stays
as it is; 2027 opens at 0,00 € + 500,00 € (2025') + 0,00 € (2026) = 500,00 €, of it 500,00 € more than 2026 closed with.
"""
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_setup import create
from tests.bdd.test_weg_standing_statement import correction_of, coverage, draft_statement, finalized_plan, one_owner_property
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.weg_record_clock import at, clock as clock  # noqa: F401

pytestmark = pytest.mark.usefixtures('period_data_cleanup')
scenarios(str(Path(__file__).resolve().parents[3] / 'features/weg_reserve_ledger_record.feature'))


def pay(world, w, kind, amount, value_date):
    payment = create(world, '/api/payments', {'bank_account_id': w['bank'], 'direction': 'IN', 'owner_profile_id': w['owner'],
        'amount': amount, 'value_date': value_date, 'payment_type': kind,
        'period_year': int(value_date[:4]), 'period_month': int(value_date[5:7])})
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, world.describe_response()
    return payment['id']


def finalize(world, w, run):
    world.run(attest_fixture(world.actor, 'settlement', run, coverage(w)))
    response = world.act('POST', f'/api/weg-settlements/{run}/finalize', json=coverage(w))
    assert response.status_code == 200, world.describe_response()


def calculate(world, w, run):
    world.run(attest_fixture(world.actor, 'settlement', run, coverage(w)))
    response = world.act('POST', f'/api/weg-settlements/{run}/compute', json=coverage(w))
    assert response.status_code == 200, world.describe_response()
    return response.json()


def ledger_of(world, run):
    response = world.act('GET', f'/api/weg-settlements/{run}/reserve-ledger')
    assert response.status_code == 200, world.describe_response()
    return response.json()


def paid_of(statement, w):
    return next(row['paid'] for row in statement['owner_results'] if row['owner_profile_id'] == w['owner'])


@given(parsers.parse('a WEG with one owner whose Wirtschaftsplan 2025 and 2026 each have a Hausgeld-Soll of {soll:d} euros'),
       target_fixture='weg')
def weg_with_plans(world, seed_data, clock, soll):
    clock(at('2025-01-05'))
    w = one_owner_property(world, seed_data)
    w['plan_2025'] = finalized_plan(world, w, 2025, costs=f'{soll}.00')
    w['plan_2026'] = finalized_plan(world, w, 2026, costs=f'{soll}.00')
    return w


@given(parsers.parse('in 2025 the owner paid {hausgeld:d} euros Hausgeld and a Rücklagenanteil of {share:d} euros and the '
                     'Jahresabrechnung 2025 is finalized'))
def year_2025(world, weg, clock, hausgeld, share):
    clock(at('2025-06-01'))
    pay(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2025-06-01')
    clock(at('2025-11-20'))
    weg['share'] = pay(world, weg, 'RUECKLAGENANTEIL', f'{share}.00', '2025-11-20')
    clock(at('2026-01-20'))
    weg['run_2025'] = draft_statement(world, weg, 2025, weg['plan_2025'])
    finalize(world, weg, weg['run_2025'])


@when(parsers.parse('the Rücklagenanteil is reversed on 10.02.2026 and the owner pays {hausgeld:d} euros Hausgeld in 2026'))
def reversed_and_2026(world, weg, clock, hausgeld):
    clock(at('2026-02-10T13:00'))
    response = world.act('POST', f"/api/payments/{weg['share']}/reverse", json={'note': 'Synthetic'})
    assert response.status_code == 201, world.describe_response()
    weg['storno'] = response.json()['id']
    clock(at('2026-03-01'))
    pay(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2026-03-01')


@when('the Jahresabrechnung 2026 is calculated')
def calculate_2026(world, weg, clock):
    clock(at('2026-03-20'))
    weg['run_2026'] = draft_statement(world, weg, 2026, weg['plan_2026'])
    weg['statement_2026'] = calculate(world, weg, weg['run_2026'])


@then(parsers.parse('its reserve development lists the Storno with minus {minus:d} euros and the row "{text}" with {plus:d} euros'))
def taken_back_rows(world, weg, minus, text, plus):
    rows = [row for row in ledger_of(world, weg['run_2026'])['entries'] if row['kind'] not in ('PLANNED',) and row['amount'] != '0.00']
    storno = [row for row in rows if row.get('payment_id') == weg['storno']]
    taken_back = [row for row in rows if (row.get('reason') or '').startswith(text)]
    assert [row['amount'] for row in storno] == [f'-{minus}.00']
    assert [(row['amount'], row['movement_id']) for row in taken_back] == [(f'{plus}.00', weg['storno'])]
    assert taken_back[0]['reason'] == f'{text} (Zahlung vom 20.11.2025)'
    assert len(rows) == 2           # nothing else: no re-cover of 2025 (the row of the old ledger is gone)


@then(parsers.parse('the reserve of 2026 closes at {closing:d} euros and the paid Hausgeld of 2026 is {paid:d} euros'))
def closing_2026(world, weg, closing, paid):
    assert ledger_of(world, weg['run_2026'])['closing_balance'] == f'{closing}.00'
    assert paid_of(weg['statement_2026'], weg) == f'{paid}.00'


@given(parsers.parse('the owner pays {hausgeld:d} euros Hausgeld in 2026 and the Jahresabrechnung 2026 is finalized with a reserve '
                     'closing at {closing:d} euros'))
def year_2026_finalized(world, weg, clock, hausgeld, closing):
    clock(at('2026-03-01'))
    pay(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2026-03-01')
    clock(at('2026-12-20'))
    weg['run_2026'] = draft_statement(world, weg, 2026, weg['plan_2026'])
    finalize(world, weg, weg['run_2026'])
    assert ledger_of(world, weg['run_2026'])['closing_balance'] == f'{closing}.00'


@when(parsers.parse('the Wirtschaftsplan 2025 is corrected to a Hausgeld-Soll of {soll:d} euros and the corrected '
                    'Jahresabrechnung 2025 is finalized'))
def correct_2025(world, weg, clock, soll):
    clock(at('2027-01-05'))
    corrected = finalized_plan(world, weg, 2025, costs=f'{soll}.00', correction_of=weg['plan_2025'])
    weg['run_2025c'] = correction_of(world, weg['run_2025'])
    response = world.act('PATCH', f"/api/weg-settlements/{weg['run_2025c']}/economic-plan", json={
        'expected_plan_id': weg['plan_2025'], 'successor_id': corrected, 'confirmed': True, 'reason': 'Reviewed corrected plan'})
    assert response.status_code == 200, world.describe_response()
    clock(at('2027-01-06'))
    weg['statement_2025c'] = calculate(world, weg, weg['run_2025c'])
    finalize(world, weg, weg['run_2025c'])


@when(parsers.parse('the owner pays {hausgeld:d} euros Hausgeld in 2027 and the Jahresabrechnung 2027 is calculated'))
def calculate_2027(world, weg, clock, hausgeld):
    clock(at('2027-01-10'))
    weg['plan_2027'] = finalized_plan(world, weg, 2027, costs='12000.00')
    clock(at('2027-03-01'))
    pay(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2027-03-01')
    clock(at('2027-03-20'))
    weg['run_2027'] = draft_statement(world, weg, 2027, weg['plan_2027'])
    weg['statement_2027'] = calculate(world, weg, weg['run_2027'])


@then(parsers.parse('the corrected Jahresabrechnung 2025 shows {paid:d} euros paid and a reserve closing at {closing:d} euros'))
def corrected_2025(world, weg, paid, closing):
    assert paid_of(weg['statement_2025c'], weg) == f'{paid}.00'
    assert ledger_of(world, weg['run_2025c'])['closing_balance'] == f'{closing}.00'


@then(parsers.parse('the reserve of 2027 opens at {opening:d} euros with the line "{text}" of {difference:d} euros and closes at '
                    '{closing:d} euros'))
def opening_2027(world, weg, opening, text, difference, closing):
    ledger = ledger_of(world, weg['run_2027'])
    assert (ledger['opening_balance'], ledger['opening_corrections'], ledger['closing_balance']) == (
        f'{opening}.00', f'{difference}.00', f'{closing}.00')
    lines = {line['line_type']: line for line in weg['statement_2027']['lines'] if line['addressee_owner_profile_id'] is None}
    assert lines['RESERVE_OPENING']['amount'] == f'{opening}.00'
    assert text in (lines['RESERVE_OPENING']['note'] or '')


@then(parsers.parse('the Jahresabrechnung 2026 still shows a reserve closing at {closing:d} euros'))
def closing_2026_unchanged(world, weg, closing):
    ledger = ledger_of(world, weg['run_2026'])
    assert (ledger['frozen'], ledger['closing_balance']) == (True, f'{closing}.00')


# -- a Vermögensbericht of 2027 without Jahresabrechnung (review round 1 of PR #1182): its ledger comes from the record and opens at
# the same 0,00 + 500,00 (2025') + 0,00 (2026) = 500,00 €, 500,00 € more than 2026 closed with; its opening line names them.
@when(parsers.parse('the owner pays {hausgeld:d} euros Hausgeld in 2027 and the Vermögensbericht 2027 is calculated'))
def calculate_report_2027(world, weg, clock, hausgeld):
    clock(at('2027-01-10'))
    weg['plan_2027'] = finalized_plan(world, weg, 2027, costs='12000.00')
    clock(at('2027-03-01'))
    pay(world, weg, 'HAUSGELD_VORSCHUSS', f'{hausgeld}.00', '2027-03-01')
    clock(at('2027-03-20'))
    weg['report_2027'] = create(world, '/api/weg-settlements/asset-reports', {
        **weg['basis'], 'period_start': '2027-01-01', 'period_end': '2027-12-31'})['id']
    values = {'bank_balances': [{'bank_account_id': weg['bank'], 'label': 'WEG Giro', 'account_type': 'LAUFEND', 'balance': '0.00'}],
              'receivables': [], 'payables': []}
    world.run(attest_fixture(world.actor, 'settlement', weg['report_2027'], values))
    response = world.act('POST', f"/api/weg-settlements/asset-reports/{weg['report_2027']}/compute", json=values)
    assert response.status_code == 200, world.describe_response()
    weg['report_statement_2027'] = response.json()


@then(parsers.parse('the line "{label}" of the Vermögensbericht 2027 shows {amount:d} euros with the note "{note}"'))
def report_opening_line(world, weg, label, amount, note):
    lines = [line for line in weg['report_statement_2027']['lines'] if line['line_type'] == 'RESERVE_OPENING']
    assert [(line['label'], line['amount'], line['note']) for line in lines] == [(label, f'{amount}.00', note)]
    ledger = ledger_of(world, weg['report_2027'])
    assert (ledger['opening_balance'], ledger['opening_corrections']) == (f'{amount}.00', '500.00')


# -- on the statement page: the two user checks of the issue, read in the browser at both widths -------------------
import os

from playwright.async_api import expect

from tests.bdd.steps.browser_common import browser_step

ROOT = Path(__file__).resolve().parents[3]


@given(parsers.parse('the synthetic WEG of the user check "{check}" with its Jahresabrechnung {year:d} calculated'),
       target_fixture='weg')
def user_check_weg(world, seed_data, clock, check, year):
    w = weg_with_plans(world, seed_data, clock, 12000)
    year_2025(world, w, clock, 11000, 1000)
    if check == 'Rücklagenanteil reversed after its year':
        reversed_and_2026(world, w, clock, 12000)
        calculate_2026(world, w, clock)
    else:
        assert check == 'correction after the next year', check
        year_2026_finalized(world, w, clock, 12000, 0)
        correct_2025(world, w, clock, 11500)
        calculate_2027(world, w, clock, 12000)
    assert w[f'run_{year}']
    return w


@when(parsers.parse('the manager opens the Jahresabrechnung {year:d} and looks for "{row}" at 1280 and 360 pixels'))
@browser_step
async def open_statement(browser_world, weg, year, row):
    page = browser_world.page
    for width in (1280, 360):
        await page.set_viewport_size({'width': width, 'height': 1000})
        await browser_world.visit(f"/weg-abrechnungen/{weg[f'run_{year}']}")
        ledger = page.get_by_role('region', name='Rücklagenbuch', exact=True)
        paid = page.get_by_role('region', name='Hausgeld-Abgleich · Anna Berg', exact=True)
        await expect(ledger.get_by_text('Endbestand', exact=True)).to_be_visible()
        await expect(paid).to_be_visible()
        assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
            # Before the change the page lacks the row the user check looks for: the same pictures are the "before" ones.
            state = 'after' if await ledger.get_by_text(row).count() else 'before'
            directory = ROOT / 'docs/assets/design/weg-reserve-ledger-record'
            directory.mkdir(parents=True, exist_ok=True)
            # The page scrolls inside the app shell, so a card taller than the window would be cut off: make the window tall enough.
            tallest = max([(await ledger.bounding_box())['height'], (await paid.bounding_box())['height']])
            await page.set_viewport_size({'width': width, 'height': int(tallest) + 400})
            await ledger.screenshot(path=directory / f'{state}-{year}-ledger-{width}.png', animations='disabled')
            await paid.screenshot(path=directory / f'{state}-{year}-paid-{width}.png', animations='disabled')


@then(parsers.parse('the Rücklagenbuch shows "{row}" with {amount} and the Endbestand {closing}'))
@browser_step
async def ledger_on_page(browser_world, row, amount, closing):
    ledger = browser_world.page.get_by_role('region', name='Rücklagenbuch', exact=True)
    await expect(ledger.locator('dl > div, tbody > tr').filter(has_text=row)).to_contain_text(amount)
    await expect(ledger.locator('dl > div').filter(has_text='Endbestand')).to_contain_text(closing)


@then('the source note of the paid Hausgeld names the booking of a payment after the close of its year')
@browser_step
async def source_note_on_page(browser_world):
    paid = browser_world.page.get_by_role('region', name='Hausgeld-Abgleich · Anna Berg', exact=True)
    await expect(paid).to_contain_text('Eine Zahlung, die erst nach dem Abschluss ihres Jahres gebucht wurde, zählt einmal in der ersten '
                                       'noch nicht finalisierten Abrechnung; der Storno einer bereits abgerechneten Zahlung zählt in '
                                       'der Abrechnung des Jahres, in dem er gebucht wurde.')


@given(parsers.parse('the synthetic WEG of the user check "{check}" with its Vermögensbericht {year:d} calculated'),
       target_fixture='weg')
def user_check_report(world, seed_data, clock, check, year):
    assert (check, year) == ('correction after the next year', 2027), (check, year)
    w = weg_with_plans(world, seed_data, clock, 12000)
    year_2025(world, w, clock, 11000, 1000)
    year_2026_finalized(world, w, clock, 12000, 0)
    correct_2025(world, w, clock, 11500)
    calculate_report_2027(world, w, clock, 12000)
    return w


def assets_card(page):
    return page.locator('.card').filter(has=page.get_by_role('heading', name='Vermögensaufstellung', exact=True))


@when(parsers.parse('the manager opens the Vermögensbericht {year:d} at 1280 and 360 pixels'))
@browser_step
async def open_report(browser_world, weg, year):
    page = browser_world.page
    for width in (1280, 360):
        await page.set_viewport_size({'width': width, 'height': 1000})
        await browser_world.visit(f"/vermoegensberichte/{weg[f'report_{year}']}")
        card = assets_card(page)
        await expect(card.locator('tbody > tr').filter(has_text='Endbestand')).to_be_visible()
        assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
            # Before the change the opening line has the bare note: the same pictures are the "before" ones.
            state = 'after' if await card.get_by_text('darin Anpassung', exact=False).count() else 'before'
            directory = ROOT / 'docs/assets/design/weg-reserve-ledger-record'
            directory.mkdir(parents=True, exist_ok=True)
            await page.set_viewport_size({'width': width, 'height': int((await card.bounding_box())['height']) + 400})
            await card.screenshot(path=directory / f'{state}-{year}-asset-report-{width}.png', animations='disabled')


@then(parsers.parse('its line "{label}" shows {amount} with the note "{note}"'))
@browser_step
async def report_line_on_page(browser_world, label, amount, note):
    row = assets_card(browser_world.page).locator('tbody > tr').filter(has_text=note)
    await expect(row).to_contain_text(label)
    await expect(row).to_contain_text(amount)
