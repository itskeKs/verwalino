"""The user check of issue #1260 (refund lines) through real HTTP, PDF output and the statement page.

The years are relative to the clock (last year, this year): a refund is booked and a Storno is booked now, so they fall into the
statement of the current year whenever the scenario runs. The exact dates of the owner's examples (refund of 05.03.2027 for the year
2026, Storno of 14.02.2027) are pinned by the guard rows 14s, 14c, 21r, 21p, 21q, 21n, 21o and 21kr of `tests/weg_record_rows.py`, which
write the booking times themselves.

By hand (Hausgeld 600,00 € a month): in the first scenario Anna paid 7.200,00 € last year (finalized) and 1.200,00 € at the start of this
year; a refund of 100,00 € dated 20.12. of last year is booked now, after last year was finalized. This year's statement counts
1.200,00 € - 100,00 € = 1.100,00 € and names it: „Hausgeld, Rückzahlung vom 20.12.<last year> (Abrechnung 01.01.<last year> bis
31.12.<last year> bereits abgeschlossen): 100,00 €“ (the PDF: „−100,00 EUR“); the two years together credit 7.200,00 € + 1.100,00 € = 8.300,00 € = 8.400,00 €
received - 100,00 € refunded. In the second one last year was refunded 100,00 € on 10.11. before it was finalized (7.100,00 €), and the
refund is reversed now: this year counts 1.200,00 € + 100,00 € = 1.300,00 €, 7.100,00 € + 1.300,00 € = 8.400,00 €, and it says
„Hausgeld, Rückzahlung vom 10.11.<last year>, storniert am <today>, wieder gutgeschrieben 100,00 €“ under „Zurückgenommene Rückzahlungen“.
"""
import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import resize_window
from tests.bdd.steps.browser_setup import create
from tests.bdd.test_weg_storno_takeback import _anna, _book, _draft, _frozen, _values, storno_weg
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup  # noqa: F401
from tests.test_reserve_ledger import pdf_text

FEATURE = str(Path(__file__).resolve().parents[3] / 'features/weg_refund_lines.feature')
pytestmark = pytest.mark.usefixtures('period_data_cleanup')

scenarios(FEATURE)

# The texts of the owner decision on #651. The PDF writes its amounts as „EUR“ and keeps the minus sign U+2212; the page writes „€“ and,
# by the owner decision on #1401, the refund as its word and the unsigned amount: an amount with a direction never carries a minus.
LATE_REFUND = 'Hausgeld, Rückzahlung vom 20.12.{y} (Abrechnung 01.01.{y} bis 31.12.{y} bereits abgeschlossen): {sign}{amount},00 {unit}'
GIVEN_BACK = 'Hausgeld, Rückzahlung vom 10.11.{y}, storniert am {day}, wieder gutgeschrieben {amount},00 {unit}'
REFUND_PARAGRAPH = ('Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach '
                    'storniert wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die '
                    'abgeschlossene Abrechnung bleibt unverändert.')
LATE_PARAGRAPH = ('Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, zählt sie einmal in dieser '
                  'Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.')


def _refund(world, w, amount, value_date, year, month):
    """An outgoing Hausgeld payment of the owner (a refund), booked."""
    payment = create(world, '/api/payments', {
        'bank_account_id': w['bank'], 'owner_profile_id': w['anna'], 'direction': 'OUT', 'amount': amount,
        'value_date': value_date, 'payment_type': 'HAUSGELD_VORSCHUSS', 'period_year': year, 'period_month': month})
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, response.text
    return payment['id']


def _finalize_last_year(world, w, paid):
    w['last_run'] = _draft(world, w, w['last'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['last_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['last_run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    assert _anna(response.json(), w)['paid'] == paid
    w['last_credit'] = Decimal(_anna(response.json(), w)['paid'])
    w['frozen'] = _frozen(world, w['last_run'])


def _day(day):
    return day.strftime('%d.%m.%Y')


@given('Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month', target_fixture='refund_weg')
def refund_weg(world, seed_data):
    return storno_weg(world, seed_data)


@given('Anna has paid the 600 euros of every month of last year and the annual settlement of last year is finalized')
def last_year_finalized(world, refund_weg):
    w = refund_weg
    w['payments'] = [_book(world, w, '600.00', f"{w['last']}-{month:02d}-05", w['last'], month) for month in range(1, 13)]
    _finalize_last_year(world, w, '7200.00')


@given(parsers.parse('Anna has paid the 600 euros of every month of last year, was refunded {amount:d} euros of Hausgeld on '
                     '10 November of last year and the annual settlement of last year is finalized'))
def last_year_with_a_refund_finalized(world, refund_weg, amount):
    w = refund_weg
    w['payments'] = [_book(world, w, '600.00', f"{w['last']}-{month:02d}-05", w['last'], month) for month in range(1, 13)]
    w['refund'] = _refund(world, w, f'{amount}.00', f"{w['last']}-11-10", w['last'], 11)
    _finalize_last_year(world, w, f'{7200 - amount}.00')


@given('Anna has paid 600 euros of Hausgeld twice at the start of this year')
def this_year_payments(world, refund_weg):
    w = refund_weg
    for month in (1, 2):
        _book(world, w, '600.00', f"{w['this']}-01-01", w['this'], month)


@when(parsers.parse('a refund of {amount:d} euros of Hausgeld, dated 20 December of last year, is booked after that annual settlement '
                    'was finalized'))
def book_late_refund(world, refund_weg, amount):
    w = refund_weg
    _refund(world, w, f'{amount}.00', f"{w['last']}-12-20", w['last'], 12)


@when(parsers.parse('the refund of {amount:d} euros is reversed with a Storno'))
def reverse_refund(world, refund_weg, amount):
    w = refund_weg
    response = world.act('POST', f"/api/payments/{w['refund']}/reverse", json={'note': 'Refund paid back'})
    assert response.status_code == 201, response.text
    w['storno_day'] = datetime.now(ZoneInfo('Europe/Berlin')).date()       # the day the Storno was booked: the Berlin day of now


@then(parsers.parse('the draft annual settlement of this year shows paid Hausgeld of {paid:d} euros for Anna'))
def draft_this_year(world, refund_weg, paid):
    w = refund_weg
    w['this_run'] = _draft(world, w, w['this'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['this_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['this_run']}/compute", json=values)
    assert response.status_code == 200, response.text
    w['this_paid'] = Decimal(_anna(response.json(), w)['paid'])
    assert w['this_paid'] == Decimal(paid)


@then(parsers.parse('the two years together credit {credited:d} euros for 8400 euros received and 100 euros refunded'))
def both_years_late_refund(refund_weg, credited):
    w = refund_weg
    assert w['last_credit'] + w['this_paid'] == Decimal(credited) == 12 * 600 + 2 * 600 - 100


@then('the two years together credit 8400 euros for 8400 euros received and 100 euros refunded and returned')
def both_years_given_back(refund_weg):
    w = refund_weg
    assert w['last_credit'] + w['this_paid'] == Decimal('8400.00') == 12 * 600 + 2 * 600 - 100 + 100


@then('the finalized annual settlement of last year keeps its digest, figures and PDF')
def last_year_unchanged(world, refund_weg):
    w = refund_weg
    assert _frozen(world, w['last_run']) == w['frozen']


@when('I finalize the annual settlement of this year')
def finalize_this_year(world, refund_weg):
    w = refund_weg
    if 'this_run' not in w:
        w['this_run'] = _draft(world, w, w['this'])
    values = _values(w)
    world.run(attest_fixture(world.actor, 'settlement', w['this_run'], values))
    response = world.act('POST', f"/api/weg-settlements/{w['this_run']}/finalize", json=values)
    assert response.status_code == 200, response.text
    w['statement'] = response.json()


def _pdf_text(world, w):
    return ' '.join(pdf_text(world.look(world.actor, f"/api/weg-settlements/{w['this_run']}/pdf").content).split())


@then('its statement and PDF name the refund of 20 December, last year as the closed year and minus 100 euros once')
def statement_names_the_late_refund(world, refund_weg):
    w = refund_weg
    last, anna = w['last'], _anna(w['statement'], w)
    assert anna['late_bookings'] == [{
        'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': f'{last}-12-20', 'closed': {'start': f'{last}-01-01', 'end': f'{last}-12-31'},
        'amount': '-100.00'}]
    assert 'takebacks' not in anna and 'refund_takebacks' not in anna
    text = _pdf_text(world, w)
    assert text.count(LATE_REFUND.format(y=last, sign='\u2212', amount=100, unit='EUR')) == 1
    assert text.count('Nachträglich gebuchte Zahlungen') == 1 and text.count(LATE_PARAGRAPH) == 1
    assert 'Zurückgenommene Rückzahlungen' not in text and 'Zurückgenommene Gutschriften' not in text
    assert _frozen(world, w['last_run'])[2] == w['frozen'][2]
    assert 'Rückzahlung' not in ' '.join(pdf_text(w['frozen'][2]).split())


@then('its statement and PDF name the refund of 10 November, the day of the Storno and the 100 euros given back once')
def statement_names_the_refund_given_back(world, refund_weg):
    w = refund_weg
    last, anna = w['last'], _anna(w['statement'], w)
    assert anna['refund_takebacks'] == [{
        'payment_type': 'HAUSGELD_VORSCHUSS', 'value_date': f'{last}-11-10', 'reversed_on': w['storno_day'].isoformat(), 'amount': '100.00'}]
    assert 'takebacks' not in anna and 'late_bookings' not in anna
    text = _pdf_text(world, w)
    assert text.count(GIVEN_BACK.format(y=last, day=_day(w['storno_day']), amount=100, unit='EUR')) == 1
    assert text.count('Zurückgenommene Rückzahlungen') == 1 and text.count(REFUND_PARAGRAPH) == 1
    assert 'Zurückgenommene Gutschriften' not in text and 'Nachträglich gebuchte Zahlungen' not in text
    assert _frozen(world, w['last_run'])[2] == w['frozen'][2]


@then('its statement and PDF name no refund and no refund paragraph')
def statement_names_no_refund(world, refund_weg):
    w = refund_weg
    anna = _anna(w['statement'], w)
    assert not {'takebacks', 'refund_takebacks', 'late_bookings'} & set(anna)
    text = _pdf_text(world, w)
    assert 'Rückzahlung' not in text and 'Zurückgenommene' not in text and 'Nachträglich gebuchte Zahlungen' not in text


@then("on the statement page Anna's Hausgeld gezahlt is 1.220,00 and both refund lines are named without horizontal scrolling")
def statement_page(browser_world, refund_weg):
    from playwright.async_api import expect
    b, w = browser_world, refund_weg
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
            # the source note and what follows it (the refunds, the late payments, the ownership) are in view on the phone too
            await region.get_by_text('Eigentümerzuordnung im Abrechnungszeitraum:').scroll_into_view_if_needed()
            if phase:
                directory = Path(__file__).resolve().parents[3] / 'docs/assets/design/weg-refund-lines'
                directory.mkdir(parents=True, exist_ok=True)
                await b.page.screenshot(path=str(directory / f'{phase}-{width}.png'))
        for width in (1280, 360):
            await resize_window(b.page, width, 1000)
            region = b.page.get_by_role('region', name=region_name, exact=True)
            row = region.locator('dl > div').filter(has=b.page.get_by_text('Hausgeld gezahlt', exact=True))
            await expect(row).to_have_text(re.compile(r'^Hausgeld gezahlt\s*1\.220,00\s*€\s*$'))
            await expect(region).to_contain_text('Zurückgenommene Rückzahlungen')
            await expect(region).to_contain_text(REFUND_PARAGRAPH)
            await expect(region).to_contain_text(GIVEN_BACK.format(y=last, day=_day(w['storno_day']), amount=120, unit='€'))
            await expect(region).to_contain_text('Nachträglich gebuchte Zahlungen')
            await expect(region).to_contain_text(LATE_PARAGRAPH)
            await expect(region).to_contain_text(LATE_REFUND.format(y=last, sign='', amount=100, unit='€'))
            assert await b.page.locator('main').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Main content overflows'
    b.run(check())
