"""The user check of issue #1002 (late bookings) through real HTTP, PDF output and the statement page.

The years are relative to the clock (last year, this year): the November payment is booked now, after the annual settlement of last
year was finalized, so it falls into the statement of the current year whenever the scenario runs. The exact dates of the issue
(2025 finalized on 15.02.2026, the payment of 20.11.2025 booked on 01.03.2026) are pinned by the guard row 21 of
`tests/weg_record_rows.py`, which writes the booking times itself.

By hand: Anna pays 600,00 € of Hausgeld in every month of last year but November (6.600,00 €, finalized), 1.200,00 € at the start of
this year, and the November payment of 600,00 € (value date 20.11. of last year) is booked after that. This year's statement credits
1.800,00 € = 1.200,00 € + 600,00 €, so the two years together credit 8.400,00 € for the 8.400,00 € the bank received, and it names the
payment: „Hausgeld, Zahlung vom 20.11.<last year> (Abrechnung 01.01.<last year> bis 31.12.<last year> bereits abgeschlossen): 600,00 €“.
"""
import os
import re
from decimal import Decimal
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from tests.bdd.steps.browser_common import resize_window
from tests.bdd.test_weg_storno_takeback import _anna, _book, _draft, _frozen, _values, storno_weg
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.test_reserve_ledger import pdf_text

FEATURE = str(Path(__file__).resolve().parents[3] / 'features/weg_late_booking.feature')
pytestmark = pytest.mark.usefixtures('period_data_cleanup')

scenarios(FEATURE)

LINE = 'Hausgeld, Zahlung vom 20.11.{y} (Abrechnung 01.01.{y} bis 31.12.{y} bereits abgeschlossen): 600,00 {unit}'
# One sentence that is true of every line, also of a prepayment that an older statement left to a later year and of a payment that it
# holds in part: it states only that what the closed statement does not contain counts once in this one.
PARAGRAPH = ('Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, zählt sie einmal in dieser '
             'Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.')


@given('Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month', target_fixture='late_weg')
def late_weg(world, seed_data):
    return storno_weg(world, seed_data)


@given('Anna has paid the 600 euros of every month of last year but November and the annual settlement of last year is finalized')
def last_year_finalized(world, late_weg):
    w = late_weg
    w['payments'] = [_book(world, w, '600.00', f"{w['last']}-{month:02d}-05", w['last'], month) for month in range(1, 13) if month != 11]
    w['last_run'] = _draft(world, w, w['last'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['last_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['last_run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    assert _anna(response.json(), w)['paid'] == '6600.00'
    w['last_credit'] = Decimal(_anna(response.json(), w)['paid'])
    w['frozen'] = _frozen(world, w['last_run'])


@given('Anna has paid 600 euros of Hausgeld twice at the start of this year')
def this_year_payments(world, late_weg):
    w = late_weg
    for month in (1, 2):
        _book(world, w, '600.00', f"{w['this']}-01-01", w['this'], month)


@when('the November payment of last year is booked after that annual settlement was finalized')
def book_november(world, late_weg):
    w = late_weg
    _book(world, w, '600.00', f"{w['last']}-11-20", w['last'], 11)


@then('the draft annual settlement of this year shows paid Hausgeld of 1800 euros for Anna')
def draft_this_year(world, late_weg):
    w = late_weg
    w['this_run'] = _draft(world, w, w['this'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['this_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['this_run']}/compute", json=values)
    assert response.status_code == 200, response.text
    w['this_paid'] = Decimal(_anna(response.json(), w)['paid'])
    assert w['this_paid'] == Decimal('1800.00')


@then('the two years together credit 8400 euros for 8400 euros received')
def both_years(late_weg):
    w = late_weg
    assert w['last_credit'] + w['this_paid'] == Decimal('11') * 600 + 2 * 600 + 600 == Decimal('8400.00')


@then('the finalized annual settlement of last year keeps its digest, figures and PDF')
def last_year_unchanged(world, late_weg):
    w = late_weg
    assert _frozen(world, w['last_run']) == w['frozen']


@when('I finalize the annual settlement of this year')
def finalize_this_year(world, late_weg):
    w = late_weg
    if 'this_run' not in w:
        w['this_run'] = _draft(world, w, w['this'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['this_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['this_run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


@then('its statement and PDF name the November payment, last year as the closed year and the 600 euros once')
def statement_names_the_late_payment(world, late_weg):
    w = late_weg
    last = w['last']
    assert _anna(w['statement'], w)['late_bookings'] == [{
        'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': f'{last}-11-20', 'closed': {'start': f'{last}-01-01', 'end': f'{last}-12-31'},
        'amount': '600.00'}]
    assert 'takebacks' not in _anna(w['statement'], w)
    text = ' '.join(pdf_text(world.look(world.actor, f"/api/weg-settlements/{w['this_run']}/pdf").content).split())
    assert text.count(LINE.format(y=last, unit='EUR')) == 1
    assert text.count('Nachträglich gebuchte Zahlungen') == 1 and text.count(PARAGRAPH) == 1
    assert _frozen(world, w['last_run'])[2] == w['frozen'][2]
    assert 'Nachträglich gebuchte Zahlungen' not in ' '.join(pdf_text(w['frozen'][2]).split())


@then("on the statement page Anna's Hausgeld gezahlt is 1.800,00 and the late payment is named without horizontal scrolling")
def statement_page(browser_world, late_weg):
    from playwright.async_api import expect
    b, w = browser_world, late_weg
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
            # the source note and what follows it (the late payments, the ownership) are in view on the phone too
            await region.get_by_text('Eigentümerzuordnung im Abrechnungszeitraum:').scroll_into_view_if_needed()
            if phase:
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-late-booking'
                directory.mkdir(parents=True, exist_ok=True)
                await b.page.screenshot(path=str(directory / f'{phase}-{width}.png'))
        for width in (1280, 360):
            await resize_window(b.page, width, 1000)
            region = b.page.get_by_role('region', name=region_name, exact=True)
            row = region.locator('dl > div').filter(has=b.page.get_by_text('Hausgeld gezahlt', exact=True))
            await expect(row).to_have_text(re.compile(r'^Hausgeld gezahlt\s*1\.800,00\s*€\s*$'))
            await expect(region).to_contain_text('Nachträglich gebuchte Zahlungen')
            await expect(region).to_contain_text(PARAGRAPH)
            await expect(region).to_contain_text(LINE.format(y=last, unit='€'))
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
    b.run(check())
