"""Property report journeys through the HTTP API."""
from decimal import Decimal
import csv
import io

from pytest_bdd import given, parsers, then, when
from playwright.async_api import expect

from tests.bdd.steps.browser_common import browser_step, button, field
from tests.bdd.steps.browser_setup import bank_account, create, rental
from tests.bdd.steps.records import PROPERTY, record_of, create_person


@given('Gartenstraße 5 has a finalized asset report for 2026 with a declared bank balance of 500 euros')
def recipient_asset_report(world, seed_data):
    user = str(seed_data['user_a_admin_id'])
    home = create(world, '/api/properties', {
        'name': 'Gartenstraße 5', 'management_type': 'WEG',
        'data_audience': {'label': 'Gartenstraße 5', 'reason': 'Synthetic recipient check',
                          'grants': [{'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'export'],
                                      'reason': 'Synthetic recipient check'}]},
    }, keyed=True)
    unit = create(world, '/api/units', {
        'property_id': home['id'], 'number': '1', 'usage_type': 'WOHNUNG',
    })
    person = create_person(world, 'Verwaltung Alpha', 'Anna Berg')
    owner = create(world, '/api/owner-profiles', {'person_id': person.id})
    create(world, '/api/ownership', {
        'unit_id': unit['id'], 'owner_profile_id': owner['id'], 'valid_from': '2026-01-01',
    })
    scope = create(world, '/api/accounting-scopes', {
        'property_id': home['id'], 'scope_type': 'WEG', 'label': 'WEG Gartenstraße 5',
        'valid_from': '2026-01-01', 'valid_to': '2026-12-31', 'whole_property': True,
    }, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {
        'user_id': user, 'capabilities': ['read', 'prepare', 'approve', 'confirm', 'export'],
        'reason': 'Synthetic recipient check',
    }, keyed=True)
    bank = create(world, '/api/bank-accounts', {
        'property_id': home['id'], 'accounting_scope_id': scope['id'],
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Girokonto',
    })
    report = create(world, '/api/weg-settlements/asset-reports', {
        'property_id': home['id'], 'accounting_scope_id': scope['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31',
    })
    values = {'reserve_opening_balance': '0.00', 'reserve_override_reason': 'Synthetic opening balance checked',
              'receivables': [], 'payables': [],
              'bank_balances': [{'bank_account_id': bank['id'], 'label': 'Girokonto',
                                 'account_type': 'LAUFEND', 'balance': '500.00'}]}
    create(world, '/api/financial-input-coverage', {
        'subject_kind': 'settlement', 'subject_id': report['id'], 'values': values,
        'confirmed_complete': True, 'reason': 'Synthetic period records checked', 'source_document_ids': [],
    })
    response = world.act('POST', f"/api/weg-settlements/asset-reports/{report['id']}/finalize", json=values)
    assert response.status_code == 200, world.describe_response()
    world.data['recipient_report'] = response.json()


@when('the administrator downloads that asset report twice')
def download_recipient_asset_report(world):
    path = f"/api/weg-settlements/asset-reports/{world.data['recipient_report']['id']}/pdf"
    responses = [world.act('GET', path) for _ in range(2)]
    assert all(response.status_code == 200 for response in responses), world.describe_response()
    assert responses[0].content == responses[1].content
    world.data['recipient_pdf'] = responses[0].content


@then('the report explains administrator statements without development notes')
def recipient_explanations(world):
    from io import BytesIO
    import pdfplumber
    from tests.test_pdf_rendering import AUTHOR_MARKERS

    with pdfplumber.open(BytesIO(world.data['recipient_pdf'])) as pdf:
        text = ' '.join(' '.join(page.extract_text().split()) for page in pdf.pages)
    for marker in AUTHOR_MARKERS:
        assert marker not in text, marker
    for phrase in ('Gartenstraße 5', '31.12.2026', '500,00 EUR', '(Verwalter-Angabe)',
                   'manuelle Angaben der Verwaltung', 'kein automatischer Buchungssaldo'):
        assert phrase in text, phrase


@then('downloading leaves the finalized report unchanged')
def recipient_original_unchanged(world):
    original = world.data['recipient_report']
    response = world.act('GET', f"/api/weg-settlements/{original['id']}")
    assert response.status_code == 200, world.describe_response()
    assert response.json() == original


@when(parsers.parse('the user opens the Anlage V {view} for the property of "{organization}"'))
def open_foreign_anlage_v(world, view, organization):
    home = record_of(world, organization, PROPERTY)
    assert view in {'summary', 'download'}
    world.act('GET', '/api/reports/property-year/anlage-v' + ('.csv' if view == 'download' else ''),
              params={'property_id': home.id, 'year': 2026})


@given('a rental property with booked rent, advances and confirmed water costs')
def rental_year(world, seed_data):
    rental(world, seed_data)
    account = bank_account(world)
    world.data['report_account'] = account
    for kind, amount in [('KALTMIETE', '1234.56'), ('NK_VORAUSZAHLUNG', '150.00')]:
        payment = create(world, '/api/payments', {
            'bank_account_id': account['id'],
            'lease_agreement_id': world.data['leases'][0]['id'],
            'tenant_profile_id': world.data['tenants'][0]['id'],
            'payment_type': kind, 'direction': 'IN', 'amount': amount,
            'value_date': '2026-06-01', 'period_year': 2026, 'period_month': 6,
        })
        response = world.act('POST', f"/api/payments/{payment['id']}/book")
        assert response.status_code == 200, world.describe_response()
    response = world.act('GET', '/api/cost-categories')
    assert response.status_code == 200, world.describe_response()
    category = next(row for row in response.json() if row['code'] == 'KALTWASSER')
    cost = create(world, '/api/cost-entries', {
        'property_id': world.data['property']['id'], 'accounting_scope_id': world.data['scope']['id'],
        'cost_category_id': category['id'], 'cost_category_plan_version': category['plan_version'],
        'invoice_date': '2026-06-01', 'service_period_from': '2026-01-01',
        'service_period_to': '2026-12-31', 'gross_amount': '100.03',
        'tenant_apportionable': 'UMLAGEFAEHIG', 'source': 'MANUAL',
    })
    response = world.act('POST', f"/api/cost-entries/{cost['id']}/confirm")
    assert response.status_code == 200, world.describe_response()
    world.data['report_query'] = {'property_id': world.data['property']['id'], 'year': 2026,
                                 'accounting_scope_id': world.data['scope']['id']}


@when('the landlord opens the Anlage V summary for that year')
def open_anlage_v(world):
    response = world.act('GET', '/api/reports/property-year/anlage-v', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    world.data['anlage_v'] = response.json()


@given('a WEG with 24000 euros Hausgeld and an 8000 euro repair paid from the reserve in 2026')
def reserve_paid_repair_year(world, seed_data):
    from tests.bdd.test_maintenance_reserve_ledger import reserve_scenario
    from tests.test_reserve_ledger import payment, reserve_evidence

    w = reserve_scenario(world, seed_data)
    response = world.act('GET', '/api/cost-categories')
    assert response.status_code == 200, world.describe_response()
    category = next(row for row in response.json() if row['code'] == 'INSTANDSETZUNG')
    cost = create(world, '/api/cost-entries', {
        'property_id': w['property'], 'accounting_scope_id': w['scope'],
        'cost_category_id': category['id'], 'cost_category_plan_version': category['plan_version'],
        'invoice_date': '2026-06-01', 'service_period_from': '2026-01-01',
        'service_period_to': '2026-12-31', 'gross_amount': '8000.00',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG', 'source': 'MANUAL',
    })
    response = world.act('POST', f"/api/cost-entries/{cost['id']}/confirm")
    assert response.status_code == 200, world.describe_response()
    w['ce_garten'] = cost['id']
    world.run(payment(world.actor, w, '24000.00', kind='HAUSGELD_VORSCHUSS', when='2026-06-01'))
    evidence = world.run(reserve_evidence(world.actor, w))
    world.run(payment(world.actor, w, '8000.00', kind='RUECKLAGENENTNAHME', direction='OUT',
                      when='2026-06-01', evidence=evidence))
    world.data['report_query'] = {'property_id': w['property'], 'year': 2026,
                                 'accounting_scope_id': w['scope']}
    response = world.act('GET', f"/api/accounting-scopes/{w['scope']}")
    assert response.status_code == 200, world.describe_response()
    world.data['scope'] = response.json()
    world.data['property'] = {'id': w['property']}


@when('the landlord asks for the Anlage V summary and its CSV of that WEG for that year')
def ask_anlage_v_of_weg(world):
    world.data['anlage_v_refusals'] = [
        world.act('GET', '/api/reports/property-year/anlage-v' + suffix, params=world.data['report_query'])
        for suffix in ('', '.csv')]


@then('both are refused in German because Anlage V is the form of an owner who lets a unit')
def anlage_v_refused_for_weg(world):
    for response in world.data['anlage_v_refusals']:
        assert response.status_code == 422, world.describe_response()
        assert response.json() == {'detail': (
            'Die Anlage V ist das Steuerformular eines Eigentümers, der seine Einheit vermietet, '
            'nicht der Gemeinschaft. Für ein WEG-Objekt wird sie nicht angeboten.')}


@then('the year overview shows 24000 euros income, 8000 euros expenses and 16000 euros balance')
def reserve_paid_repair_totals(world):
    response = world.act('GET', '/api/reports/property-year', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    overview = response.json()
    assert (overview['income_total'], overview['expense_total'], overview['balance']) == (
        '24000.00', '8000.00', '16000.00')
    assert next(row['amount'] for row in overview['income']
                if row['payment_type'] == 'RUECKLAGENENTNAHME') == '-8000.00'


@then('the reserve payout stays separate as pass-through in the overview CSV')
def reserve_payout_pass_through(world):
    response = world.act('GET', '/api/reports/property-year.csv', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    rows = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig')), delimiter=';'))
    payout = next(row for row in rows if row[3] == 'RUECKLAGENENTNAHME')
    assert (payout[2], payout[-1]) == ('Durchlaufend', '-8000,00')


@given('a booked deposit of 2250 euros and a tenant backpayment of 75 euros')
def deposit_and_backpayment(world):
    deposit_account = bank_account(world, deposit=True)
    for kind, amount, account in [('KAUTION', '2250.00', deposit_account),
                                  ('NACHZAHLUNG', '75.00', world.data['report_account'])]:
        payment = create(world, '/api/payments', {
            'bank_account_id': account['id'], 'lease_agreement_id': world.data['leases'][0]['id'],
            'tenant_profile_id': world.data['tenants'][0]['id'], 'payment_type': kind,
            'direction': 'IN', 'amount': amount, 'value_date': '2026-06-01',
            'period_year': 2026, 'period_month': 6,
        })
        response = world.act('POST', f"/api/payments/{payment['id']}/book")
        assert response.status_code == 200, world.describe_response()


@then('the year overview and CSV show 1459.56 euros income excluding the deposit')
def deposit_excluded_from_headline(world):
    response = world.act('GET', '/api/reports/property-year', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    body = response.json()
    assert body['income_total'] == '1459.56'
    assert body['balance'] == '1359.53'
    assert next(row['amount'] for row in body['income'] if row['payment_type'] == 'KAUTION') == '2250.00'
    response = world.act('GET', '/api/reports/property-year.csv', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    rows = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig')), delimiter=';'))
    assert next(row[-1] for row in rows if row[2] == 'Einnahmen gesamt') == '1459,56'
    assert next(row[-1] for row in rows if row[3] == 'KAUTION') == '2250,00'


@then('the deposit stays separate and the backpayment is included in levies')
def deposit_and_backpayment_mapping(world):
    summary = world.data['anlage_v']
    assert next(row['amount'] for row in summary['lines'] if row['key'] == 'levies') == '225.00'
    assert [(row['code'], row['amount']) for row in summary['unmapped']] == [('KAUTION', '2250.00')]
    response = world.act('GET', '/api/reports/property-year/anlage-v.csv', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    rows = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig')), delimiter=';'))
    assert next(row[-1] for row in rows if row[4] == 'Jahresübersicht gesamt' and row[2] == 'Einnahmen') == '1459,56'


@then('rent, advances and water costs appear on their Anlage V lines')
def mapped_lines(world):
    lines = {row['key']: row['amount'] for row in world.data['anlage_v']['lines']}
    assert (lines['rent'], lines['levies'], lines['water']) == ('1234.56', '150.00', '100.03')


@then('mapped and unassigned amounts match the property year overview')
def matching_totals(world):
    response = world.act('GET', '/api/reports/property-year', params=world.data['report_query'])
    assert response.status_code == 200, world.describe_response()
    overview = response.json()
    summary = world.data['anlage_v']
    for reconciliation, total in zip(summary['reconciliation'], [overview['income_total'], overview['expense_total']]):
        section = reconciliation['section']
        mapped = sum((Decimal(row['amount']) for row in summary['lines'] if row['section'] == section), Decimal(0))
        assert mapped + Decimal(reconciliation['unmapped_total']) == Decimal(total)
        assert reconciliation['difference'] == '0.00'


@when('the landlord displays the property year overview in the browser')
@browser_step
async def display_year(browser_world):
    await browser_world.visit('/berichte')
    await browser_world.select('Objekt *', browser_world.world.data['property']['id'])
    await field(browser_world.page, 'Jahr *').fill('2026')
    await browser_world.scope()
    await button(browser_world.page, 'Übersicht anzeigen').click()


@then('the Anlage V mapping and reconciliation are readable on wide and narrow screens')
@browser_step
async def readable_mapping(browser_world):
    page = browser_world.page
    panel = page.get_by_role('region', name='Anlage V', exact=True)
    for width in (1280, 360):
        await page.set_viewport_size({'width': width, 'height': 900})
        await expect(panel.get_by_role('heading', name='Anlage V', exact=True)).to_be_visible()
        await expect(panel.get_by_role('table', name='Anlage V Einnahmen').get_by_role('cell', name='1.234,56 €', exact=True)).to_be_visible()
        await expect(panel.get_by_role('table', name='Anlage V Werbungskosten').get_by_role('cell', name='100,03 €', exact=True)).to_be_visible()
        await expect(panel.get_by_text('Keine nicht zugeordneten Beträge vorhanden.', exact=True)).to_be_visible()
        reconciliation = panel.get_by_role('table', name='Abgleich mit der Jahresübersicht')
        assert await reconciliation.get_by_role('cell', name='0,00 €', exact=True).count() == 4
        bounds = await panel.evaluate('(node) => ({left: node.getBoundingClientRect().left, right: node.getBoundingClientRect().right})')
        assert bounds['left'] >= 0 and bounds['right'] <= width


@then('the overview shows its income and expense tables and no Anlage V panel on wide and narrow screens')
@browser_step
async def overview_without_anlage_v(browser_world):
    page = browser_world.page
    overview = page.get_by_role('region', name='Jahresübersicht', exact=True)
    await expect(overview).to_be_visible()
    for width in (1280, 360):
        await page.set_viewport_size({'width': width, 'height': 900})
        await expect(overview.get_by_role('table', name='Einnahmen', exact=True)).to_contain_text('24.000,00 €')
        await expect(overview.get_by_role('table', name='Ausgaben', exact=True)).to_contain_text('8.000,00 €')
        await expect(overview.get_by_role('button', name='CSV herunterladen', exact=True)).to_be_visible()
        await expect(page.get_by_role('region', name='Anlage V', exact=True)).to_have_count(0)
        await expect(page.get_by_role('link', name='Anlage V als CSV herunterladen', exact=True)).to_have_count(0)
        assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


@then('the landlord can download the Anlage V CSV')
@browser_step
async def download_mapping(browser_world):
    page = browser_world.page
    async with page.expect_download() as pending:
        await page.get_by_role('link', name='Anlage V als CSV herunterladen', exact=True).click()
    download = await pending.value
    assert download.suggested_filename == 'anlage-v-2026.csv'
    assert await download.failure() is None


@given('the journey 5 rental receipts through 31 October 2026 and a separate 2250 euro deposit')
def journey_five_receipts(world, seed_data):
    rental(world, seed_data, count=2)
    account = bank_account(world)
    deposit_account = bank_account(world, deposit=True)
    for tenant, months, rent, advance in [(0, range(1, 11), '750.00', '150.00'),
                                          (1, range(3, 11), '600.00', '120.00')]:
        for month in months:
            for kind, amount in [('KALTMIETE', '650.00' if tenant == 0 and month == 4 else rent),
                                 ('NK_VORAUSZAHLUNG', advance)]:
                book_report_payment(world, account, kind, amount, tenant=tenant, month=month)
    book_report_payment(world, deposit_account, 'KAUTION', '2250.00')
    world.data['report_query'] = {'property_id': world.data['property']['id'], 'year': 2026,
                                 'accounting_scope_id': world.data['scope']['id']}


def book_report_payment(world, account, kind, amount, *, tenant=0, month=1):
    payment = create(world, '/api/payments', {
        'bank_account_id': account['id'], 'lease_agreement_id': world.data['leases'][tenant]['id'],
        'tenant_profile_id': world.data['tenants'][tenant]['id'], 'payment_type': kind,
        'direction': 'IN', 'amount': amount, 'value_date': f'2026-{month:02d}-01',
        'period_year': 2026, 'period_month': month,
    })
    response = world.act('POST', f"/api/payments/{payment['id']}/book")
    assert response.status_code == 200, world.describe_response()


@given('confirmed electricity costs of 10 times 60 euros and insurance of 312 euros')
def journey_five_expenses(world):
    response = world.act('GET', '/api/cost-categories')
    assert response.status_code == 200, world.describe_response()
    categories = {row['code']: row for row in response.json()}
    for code, count, amount in [('ALLGEMEINSTROM', 10, '60.00'), ('GEBAEUDEVERSICHERUNG', 1, '312.00')]:
        category = categories[code]
        for month in range(1, count + 1):
            cost = create(world, '/api/cost-entries', {
                'property_id': world.data['property']['id'],
                'accounting_scope_id': world.data['scope']['id'],
                'cost_category_id': category['id'], 'cost_category_plan_version': category['plan_version'],
                'invoice_date': f'2026-{month:02d}-01',
                'service_period_from': '2026-01-01', 'service_period_to': '2026-12-31',
                'gross_amount': amount, 'tenant_distribution_key': 'WOHNFLAECHE',
                'tenant_apportionable': 'UMLAGEFAEHIG', 'source': 'MANUAL',
            })
            response = world.act('POST', f"/api/cost-entries/{cost['id']}/confirm")
            assert response.status_code == 200, world.describe_response()


async def _resize_annual_overview(page, width):
    await page.set_viewport_size({'width': width, 'height': 1000})
    # Wait for the primary navigation to unmount. Mobile shortcuts remain visible.
    navigation = page.get_by_role('navigation', name='Hauptnavigation', exact=True)
    if width == 360:
        await expect(navigation).to_have_count(0)
    else:
        await expect(navigation).to_be_visible()


@then('the overview shows 14660 euros income and the separate deposit on desktop and at 360 px')
@browser_step
async def journey_five_headline(browser_world):
    import os
    from pathlib import Path

    page = browser_world.page
    overview = page.get_by_role('region', name='Jahresübersicht', exact=True)
    await expect(overview).to_be_visible()
    await expect(page.get_by_role('region', name='Anlage V', exact=True).get_by_role('table', name='Abgleich mit der Jahresübersicht')).to_be_visible()
    if os.environ.get('VERWALINO_CAPTURE_DESIGN') == '1':
        directory = Path(__file__).resolve().parents[4] / 'docs/assets/design'
        for width in (1280, 360):
            await _resize_annual_overview(page, width)
            await page.screenshot(path=str(directory / f'reports-income-{width}.png'), full_page=True, animations='disabled')
    for width in (1280, 360):
        await _resize_annual_overview(page, width)
        await expect(overview.locator('dl')).to_contain_text('14.660,00 €')
        await expect(overview.get_by_role('table', name='Einnahmen', exact=True)).to_contain_text('2.250,00 €')
        panel = page.get_by_role('region', name='Anlage V', exact=True)
        await expect(panel.get_by_role('table', name='Anlage V Einnahmen')).to_contain_text('12.200,00 €')
        await expect(panel.get_by_role('table', name='Anlage V Einnahmen')).to_contain_text('2.460,00 €')
        await expect(panel.get_by_role('table', name='Abgleich mit der Jahresübersicht')).to_contain_text('14.660,00 €')
        assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


@then('both CSV exports show 14660 euros income and the overview CSV includes the expenses and balance')
@browser_step
async def journey_five_csv(browser_world):
    page = browser_world.page
    for name, label, column in [('CSV herunterladen', 'Einnahmen gesamt', 2),
                                ('Anlage V als CSV herunterladen', 'Jahresübersicht gesamt', 4)]:
        async with page.expect_download() as pending:
            await page.get_by_role('button' if column == 2 else 'link', name=name, exact=True).click()
        download = await pending.value
        assert await download.failure() is None
        from pathlib import Path
        rows = list(csv.reader(io.StringIO(Path(await download.path()).read_text(encoding='utf-8-sig')), delimiter=';'))
        assert next(row[-1] for row in rows if row[column] == label) == '14660,00'
        if column == 2:
            assert {row[4]: row[5:] for row in rows if row[2] == 'Ausgaben'} == {
                'Allgemeinstrom / Beleuchtung': ['UMLAGEFAEHIG', '600,00'],
                'Gebaeudeversicherung': ['UMLAGEFAEHIG', '312,00'],
            }
            assert {row[2]: row[-1] for row in rows if row[2] in ('Ausgaben gesamt', 'Saldo')} == {
                'Ausgaben gesamt': '912,00', 'Saldo': '13748,00',
            }


@then('all annual expense columns are reachable without horizontal page scrolling')
@browser_step
async def journey_five_expense_table(browser_world):
    page = browser_world.page
    overview = page.get_by_role('region', name='Jahresübersicht', exact=True)
    table = overview.get_by_role('table', name='Ausgaben', exact=True)
    headers = table.get_by_role('columnheader')
    await expect(headers).to_have_text(['Kategorie', 'Code', 'Umlagefähigkeit', 'Betrag (EUR)'])
    electricity = table.get_by_role('row').filter(has=page.get_by_role('cell', name='ALLGEMEINSTROM', exact=True))
    insurance = table.get_by_role('row').filter(has=page.get_by_role('cell', name='GEBAEUDEVERSICHERUNG', exact=True))
    await expect(table.locator('tbody tr')).to_have_count(2)
    await expect(electricity.get_by_role('cell')).to_have_text([
        'Allgemeinstrom / Beleuchtung', 'ALLGEMEINSTROM', 'Voll umlagefaehig', '600,00 €',
    ])
    await expect(insurance.get_by_role('cell')).to_have_text([
        'Gebaeudeversicherung', 'GEBAEUDEVERSICHERUNG', 'Voll umlagefaehig', '312,00 €',
    ])
    await expect(overview.locator('dd')).to_have_text(['14.660,00 €', '912,00 €', '13.748,00 €'])

    main = page.locator('main')
    heading = page.get_by_role('heading', name='Objekt-Jahresübersicht', exact=True)
    controls = page.locator('form').filter(has=button(page, 'Übersicht anzeigen'))
    for width in (360, 1280):
        await _resize_annual_overview(page, width)
        bounds = await main.evaluate("""main => ({
            client: main.clientWidth, scroll: main.scrollWidth,
            document: document.documentElement.scrollWidth, viewport: innerWidth
        })""")
        assert bounds['scroll'] <= bounds['client'] and bounds['document'] <= width, bounds
        heading_left = (await heading.bounding_box())['x']
        controls_left = (await controls.bounding_box())['x']
        container = table.locator('..')
        scroll_range = await container.evaluate('el => el.scrollWidth - el.clientWidth')
        assert (scroll_range > 0) == (width == 360), (width, scroll_range)
        if width == 360:
            # Centre the table first: a wheel event near the viewport's bottom edge does not scroll it.
            await container.evaluate("el => el.scrollIntoView({block: 'center'})")
            await container.hover()
            await page.mouse.wheel(scroll_range, 0)
            await expect(headers.last).to_be_in_viewport(ratio=0.99)

        for column in range(4):
            header = headers.nth(column)
            await header.scroll_into_view_if_needed()
            await expect(header).to_be_in_viewport(ratio=0.99)
            await expect(electricity.get_by_role('cell').nth(column)).to_be_in_viewport(ratio=0.99)
            await expect(insurance.get_by_role('cell').nth(column)).to_be_in_viewport(ratio=0.99)

        if width == 360:
            assert await container.evaluate('el => el.scrollLeft') > 0
        assert (await heading.bounding_box())['x'] == heading_left
        assert (await controls.bounding_box())['x'] == controls_left
        assert await main.evaluate('el => el.scrollLeft') == 0
        await container.evaluate('el => { el.scrollLeft = 0; }')
