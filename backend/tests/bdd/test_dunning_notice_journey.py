"""Bind the responsive dunning notice journey to the shared browser steps."""
import os
from pathlib import Path
import re

from playwright.async_api import expect
from pytest_bdd import scenarios, given, when, then, parsers

from tests.bdd.steps.browser_common import browser_step, button, choose, expect_date, field, fill_date, month_year, native, submit, value_cell
from tests.bdd.steps.browser_setup import bank_account, create, rental, sparkasse_rental
from tests.bdd.test_weg_settlement import create_balance_world
from tests.bdd.test_weg_settlement import dated_owners as create_dated_owners

scenarios(str(Path(__file__).resolve().parents[3] / "features" / "journeys" / "dunning_notice.feature"))


@given('Karl Weiß owns unit 2 until June and Lena Roth owns it from July', target_fixture='dated_owners')
def dated_owners(world, seed_data):
    return create_dated_owners(world, seed_data)


async def create_and_open(browser, kind):
    pattern = re.compile(r'/api/dunning/[0-9a-f-]+$')
    async with browser.page.expect_response(lambda response: response.request.method == 'GET' and pattern.search(response.url)) as first_read:
        notice = await submit(browser, 'Entwurf anlegen', f'/api/dunning/{kind}')
    response = await first_read.value
    assert response.status == 200, f'First draft detail read: {response.status} {await response.text()}'
    assert (await response.json())['id'] == notice['id']
    await expect(button(browser.page, 'Mahnung ausgeben')).to_be_visible()
    await expect(browser.page.get_by_text('Entwurf', exact=True).first).to_be_visible()
    return notice


@when("the manager creates one notice of unit 2 for Karl's months and one for Lena's months of the 2026 plan as of 15 January 2027")
def create_dated_owner_drafts(browser_world, dated_owners):
    b, w = browser_world, dated_owners

    async def create_both():
        notices = []
        # One notice per group of owners of unit 2: Karl's first half year, Lena's second one (#1127).
        for months, (start, end) in [(list(range(1, 7)), ('2026-01-01', '2026-06-30')),
                                     (list(range(7, 13)), ('2026-07-01', '2026-12-31'))]:
            await b.visit('/mahnungen')
            await button(b.page, '+ Neue Mahnung').click()
            await choose(field(b.page, 'Empfängertyp *'), 'owner')
            await b.select('WEG-Objekt *', w['property'])
            await b.select('Einheit *', w['units'][1])
            await b.select('Wirtschaftsplan', w['plan'])
            for label, value in [('Zeitraum von *', start), ('Zeitraum bis *', end), ('Stichtag', '2027-01-15')]:
                await fill_date(field(b.page, label), value)
            await b.page.get_by_label('Abrechnungskreis suchen', exact=True).fill('WEG Gartenstraße')
            await b.select('Abrechnungskreis', w['scope'])
            notice = await create_and_open(b, 'owner')
            assert notice['unit_id'] == w['units'][1]
            assert notice['principal_amount'] == '2400.00'
            assert [row['period_month'] for row in notice['included_items']] == months
            for width in (1280, 360):
                await b.page.set_viewport_size({'width': width, 'height': 900})
                await b.row('Hauptforderung (Rückstand)', '2.400,00 €')
                table = b.page.locator('.card').filter(has=b.page.get_by_role('heading', name='Rückstandsaufstellung', exact=True)).get_by_role('table')
                await expect(table.locator('tbody tr')).to_have_count(6)
                for month in months:
                    await expect(value_cell(table, month_year(month, 2026))).to_be_visible()
            notices.append(notice)
            await b.page.set_viewport_size({'width': 1440, 'height': 1000})
        return notices

    w['drafts'] = b.run(create_both())


@then('each draft opens immediately with only its six monthly advances and no duplicate')
def dated_drafts_without_duplicates(world, dated_owners):
    w = dated_owners
    for notice in w['drafts']:
        rows = world.act('GET', '/api/dunning')
        assert rows.status_code == 200, rows.text
        assert [row['id'] for row in rows.json() if row['unit_id'] == notice['unit_id'] and row['id'] == notice['id']] == [notice['id']]
    assert len({notice['id'] for notice in w['drafts']}) == 2
    listed = world.act('GET', '/api/dunning').json()
    assert sorted(row['addressee'] for row in listed if row['unit_id'] == w['units'][1]) == ['Karl Weiß', 'Lena Roth']


@given("Anna Berg's 2026 plan charges 600 EUR in July due on 3 July", target_fixture='july_plan')
def july_plan(world, seed_data):
    return create_balance_world(world, seed_data, monthly_due_day=3)


@when(parsers.parse("the manager submits Anna's July notice as of 2 July 2026 at {width:d} px"))
def submit_early_owner_notice(browser_world, july_plan, width):
    b, w = browser_world, july_plan
    w['selections'] = {
        'WEG-Objekt *': w['property'], 'Einheit *': w['units'][0], 'Wirtschaftsplan': w['plan'],
        'Zeitraum von *': '2026-07-01', 'Zeitraum bis *': '2026-07-31', 'Stichtag': '2026-07-02',
    }

    async def submit_early():
        await b.page.set_viewport_size({'width': width, 'height': 800})
        await b.visit('/mahnungen')
        await button(b.page, '+ Neue Mahnung').click()
        await choose(field(b.page, 'Empfängertyp *'), 'owner')
        for label, value in w['selections'].items():
            if label in {'Einheit *', 'WEG-Objekt *', 'Wirtschaftsplan'}:
                await b.select(label, value)
            else:
                await fill_date(field(b.page, label), value)
        await b.page.get_by_label('Abrechnungskreis suchen', exact=True).fill('WEG Gartenstraße')
        await b.select('Abrechnungskreis', w['scope'])
        await button(b.page, 'Entwurf anlegen').scroll_into_view_if_needed()
        return await submit(b, 'Entwurf anlegen', '/api/dunning/owner', status=422)

    w['refusal'] = b.run(submit_early())


@then('the German refusal is fully in view without manual scrolling, the selections remain and no draft is created')
def early_owner_notice_is_refused(browser_world, world, july_plan):
    b, w = browser_world, july_plan

    detail = 'Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum zum Stichtag keine überfälligen Beträge.'
    assert w['refusal'] == {'detail': detail}

    async def check_form():
        await expect(b.page.get_by_text(detail, exact=True)).to_be_in_viewport(ratio=1)
        await expect(await native(b.page.get_by_role('combobox', name='Empfängertyp *', exact=True))).to_have_value('owner')
        await expect(await native(b.page.get_by_role('combobox', name='Abrechnungskreis', exact=True))).to_have_value(w['scope'])
        for label, value in w['selections'].items():
            if label in {'Einheit *', 'WEG-Objekt *', 'Wirtschaftsplan'}:
                await expect(await native(b.page.get_by_role('combobox', name=label, exact=True))).to_have_value(value)
            else:
                await expect_date(field(b.page, label), value)

    rows = world.act('GET', '/api/dunning')
    assert rows.status_code == 200 and [row for row in rows.json() if row['unit_id'] == w['units'][0]] == [], rows.text
    b.run(check_form())


@when('the manager changes only the reference date to 4 July 2026 and resubmits')
def retry_owner_notice(browser_world, july_plan):
    b = browser_world

    async def retry():
        await fill_date(field(b.page, 'Stichtag'), '2026-07-04')
        return await create_and_open(b, 'owner')

    july_plan['draft'] = b.run(retry())


@then('exactly one owner draft opens with 600 EUR principal for the charge due on 3 July')
def july_owner_draft_is_correct(browser_world, world, july_plan):
    notice = july_plan['draft']
    browser_world.run(browser_world.row('Hauptforderung (Rückstand)', '600,00 €'))
    rows = world.act('GET', '/api/dunning')
    assert rows.status_code == 200 and [row['id'] for row in rows.json() if row['unit_id'] == july_plan['units'][0]] == [notice['id']], rows.text
    draft = world.act('GET', f"/api/dunning/{notice['id']}")
    assert draft.status_code == 200, draft.text
    saved = draft.json()
    assert (saved['status'], saved['principal_amount']) == ('draft', '600.00')
    item, = saved['included_items']
    assert (item['due_date'], item['open_amount']) == ('2026-07-03', '600.00')


@when('the manager creates an ordinary January tenant notice as of 2 March 2026')
def create_ordinary_tenant(browser_world):
    b = browser_world

    async def create_notice():
        await b.visit('/mahnungen')
        await button(b.page, '+ Neue Mahnung').click()
        await b.select('Mieter *', b.world.data['tenants'][0]['id'])
        await b.select('Mietvertrag *', b.world.data['leases'][0]['id'])
        for label, value in [('Zeitraum von *', '2026-01-01'), ('Zeitraum bis *', '2026-01-31'), ('Stichtag', '2026-03-02')]:
            await fill_date(field(b.page, label), value)
        await b.scope()
        return await create_and_open(b, 'tenant')

    b.world.data['immediate_tenant_draft'] = b.run(create_notice())


@then('the tenant draft opens immediately with 700 EUR principal and no duplicate')
def tenant_draft_without_duplicate(browser_world, world):
    notice = world.data['immediate_tenant_draft']
    assert notice['principal_amount'] == '700.00'
    assert notice['tenant_profile_id'] == world.data['tenants'][0]['id']
    browser_world.run(browser_world.row('Hauptforderung (Rückstand)', '700,00 €'))
    rows = world.act('GET', '/api/dunning', params={'tenant_profile_id': notice['tenant_profile_id']})
    assert rows.status_code == 200 and [row['id'] for row in rows.json()] == [notice['id']], rows.text


@when(parsers.parse('the manager submits a June tenant notice without an accounting scope at {width:d} px'))
@browser_step
async def submit_without_scope(browser_world, width):
    b = browser_world
    data = b.world.data
    await b.page.set_viewport_size({'width': width, 'height': 800})
    await b.visit('/mahnungen')
    await button(b.page, '+ Neue Mahnung').click()
    await b.select('Mieter *', data['tenants'][0]['id'])
    await b.select('Mietvertrag *', data['leases'][0]['id'])
    dates = {'Zeitraum von *': '2026-06-01', 'Zeitraum bis *': '2026-06-30', 'Stichtag': '2026-07-15'}
    for label, value in dates.items():
        await fill_date(field(b.page, label), value)
    data['dunning_fields'] = {
        'Empfängertyp *': 'tenant',
        'Mieter *': data['tenants'][0]['id'],
        'Mietvertrag *': data['leases'][0]['id'],
        **dates,
        'Karenzzeit (Tage)': await field(b.page, 'Karenzzeit (Tage)').input_value(),
        'Mahngebühr (abweichend)': await field(b.page, 'Mahngebühr (abweichend)').input_value(),
        'Abrechnungskreis': '',
    }
    await expect(await native(field(b.page, 'Abrechnungskreis'))).to_have_value('')
    await button(b.page, 'Entwurf anlegen').scroll_into_view_if_needed()
    await submit(b, 'Entwurf anlegen', '/api/dunning/tenant', status=409)


@then('the form explains the accounting scope requirement in German and no draft exists')
def scope_refusal_without_draft(browser_world, world):
    rows = world.act('GET', '/api/dunning', params={'tenant_profile_id': world.data['tenants'][0]['id']})
    assert rows.status_code == 200 and rows.json() == [], rows.text
    browser_world.run(expect(scope_refusal(browser_world.page)).to_be_visible())


def scope_refusal(page):
    return page.get_by_text(
        'Wählen Sie einen eindeutigen Abrechnungskreis und prüfen Sie noch nicht zugeordnete Daten, '
        'bevor Sie die Zahlungen berechnen.', exact=True)


@then('the explanation is fully in view without manual scrolling and the form keeps its values')
@browser_step
async def visible_scope_refusal(browser_world):
    b = browser_world
    await expect(scope_refusal(b.page)).to_be_in_viewport(ratio=1)
    for label, value in b.world.data['dunning_fields'].items():
        if label in {'Empfängertyp *', 'Mieter *', 'Mietvertrag *', 'Abrechnungskreis'}:
            await expect(await native(b.page.get_by_role('combobox', name=label, exact=True))).to_have_value(value)
        elif label in {'Zeitraum von *', 'Zeitraum bis *', 'Stichtag'}:
            await expect_date(field(b.page, label), value)
        else:
            await expect(field(b.page, label)).to_have_value(value)


@when('the manager selects the first accounting scope and submits the same notice')
@browser_step
async def retry_with_scope(browser_world):
    await browser_world.scope()
    # June rent of 850 EUR was paid 100 EUR into the first scope's account and 900 EUR into the second one's.
    await submit(browser_world, 'Entwurf anlegen', '/api/dunning/tenant', status=422)


@then('the form reports that nothing is overdue for June and no draft exists')
def june_is_paid(browser_world, world):
    rows = world.act('GET', '/api/dunning', params={'tenant_profile_id': world.data['tenants'][0]['id']})
    assert rows.status_code == 200 and rows.json() == [], rows.text
    browser_world.run(expect(browser_world.page.get_by_text(
        'Auf dem Mietkonto des ausgewählten Mietvertrags gibt es zum Stichtag keine überfälligen Beträge außerhalb der Karenzzeit, die im gewählten Zeitraum fällig geworden sind.', exact=True)).to_be_visible())


@when('the manager asks for July instead and submits the notice')
@browser_step
async def retry_for_july(browser_world):
    for label, value in (('Zeitraum von *', '2026-07-01'), ('Zeitraum bis *', '2026-07-31')):
        await fill_date(field(browser_world.page, label), value)
    browser_world.world.data['scoped_tenant_draft'] = await create_and_open(browser_world, 'tenant')


@then('exactly one tenant draft exists and opens with 850 EUR principal')
def scoped_tenant_principal(browser_world, world):
    browser_world.run(browser_world.row('Hauptforderung (Rückstand)', '850,00 €'))
    notice = world.data['scoped_tenant_draft']
    assert notice['principal_amount'] == '850.00'
    rows = world.act('GET', '/api/dunning', params={'tenant_profile_id': world.data['tenants'][0]['id']})
    assert rows.status_code == 200 and [row['id'] for row in rows.json()] == [notice['id']], rows.text


@given("the standard first dunning fee is 2.50 EUR without automatic interest")
def set_nonzero_fee(world, reset_dunning_settings):
    response = world.act("PUT", "/api/dunning/settings", json={
        "fee_level_1": "2.50", "fee_level_2": "2.50", "fee_level_3": "2.50",
        "default_interest_enabled": False,
    })
    assert response.status_code == 200, world.describe_response()


async def open_fee_form(browser, width):
    await browser.page.set_viewport_size({"width": width, "height": 900})
    await browser.visit("/mahnungen")
    await button(browser.page, "+ Neue Mahnung").click()


async def submit_fee(browser, kind, fee, tmp_path):
    page = browser.page
    await field(page, "Mahngebühr (abweichend)").fill(fee)
    async with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/api/dunning/{kind}")) as pending:
        await button(page, "Entwurf anlegen").click()
    response = await pending.value
    if response.status == 201:
        await browser.row("Mahngebühr", "0,00 €")
        await page.get_by_role("rowheader", name="Mahngebühr", exact=True).scroll_into_view_if_needed()
    else:
        await expect(page.get_by_role("alert")).to_be_visible()
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") == "1":
        await page.screenshot(path=str(tmp_path / f"fee-{kind}-{page.viewport_size['width']}.png"), full_page=True)
    assert response.status == 201, await response.text()
    browser.world.data["zero_fee_notice"] = (await response.json())["id"]


@when(parsers.parse('the manager creates the January tenant notice with "{fee}" fee at {width:d} px'))
@browser_step
async def zero_fee_tenant(browser_world, fee, width, tmp_path):
    b = browser_world
    await open_fee_form(b, width)
    await b.select("Mieter *", b.world.data["tenants"][0]["id"])
    await b.select("Mietvertrag *", b.world.data["leases"][0]["id"])
    for label, value in [("Zeitraum von *", "2026-01-01"), ("Zeitraum bis *", "2026-01-31"), ("Stichtag", "2026-03-02")]:
        await fill_date(field(b.page, label), value)
    await b.scope()
    await submit_fee(b, "tenant", fee, tmp_path)


@when(parsers.parse("""the manager creates Anna's July owner notice with "{fee}" fee at {width:d} px"""))
@browser_step
async def zero_fee_owner(browser_world, july_plan, fee, width, tmp_path):
    b, w = browser_world, july_plan
    await open_fee_form(b, width)
    await choose(field(b.page, "Empfängertyp *"), "owner")
    await b.select("WEG-Objekt *", w["property"])
    await b.select("Einheit *", w["units"][0])
    await b.select("Wirtschaftsplan", w["plan"])
    for label, value in [("Zeitraum von *", "2026-07-01"), ("Zeitraum bis *", "2026-07-31"), ("Stichtag", "2026-07-04")]:
        await fill_date(field(b.page, label), value)
    await field(b.page, "Abrechnungskreis suchen").fill("WEG Gartenstraße")
    await b.select("Abrechnungskreis", w["scope"])
    await submit_fee(b, "owner", fee, tmp_path)


@then(parsers.parse("the notice has {principal:d} EUR principal, no fee, no interest and {total:d} EUR total"))
def zero_fee_saved(world, principal, total):
    response = world.act("GET", f"/api/dunning/{world.data['zero_fee_notice']}")
    assert response.status_code == 200, world.describe_response()
    notice = response.json()
    assert (notice["principal_amount"], notice["fee_amount"], notice["interest_amount"], notice["total_amount"]) == (
        f"{principal}.00", "0.00", "0.00", f"{total}.00",
    )


def tenant_notice_maker(world):
    data = world.data

    def notice(period_start, period_end, reference_date):
        response = world.act("POST", "/api/dunning/tenant", json={
            "tenant_profile_id": data["tenants"][0]["id"],
            "lease_agreement_id": data["leases"][0]["id"],
            "accounting_scope_id": data["scope"]["id"],
            "period_start": period_start, "period_end": period_end,
            "reference_date": reference_date})
        assert response.status_code == 201, world.describe_response()
        return response.json()

    return notice


@given("a tenant whose January 2026 rent was reminded and then paid in full")
def reminded_and_paid_january(world, seed_data):
    rental(world, seed_data, advance="0.00")
    account = bank_account(world)
    data = world.data
    notice = tenant_notice_maker(world)

    first = notice("2026-01-01", "2026-01-31", "2026-02-20")
    assert (first["level"], first["fee_amount"], first["total_amount"]) == (1, "0.00", "700.00")
    issued = world.act("POST", f"/api/dunning/{first['id']}/issue")
    assert issued.status_code == 200, world.describe_response()
    payment = create(world, "/api/payments", {
        "accounting_scope_id": data["scope"]["id"],
        "bank_account_id": account["id"],
        "tenant_profile_id": data["tenants"][0]["id"],
        "lease_agreement_id": data["leases"][0]["id"],
        "amount": "700.00", "direction": "IN", "value_date": "2026-02-21",
        "payment_type": "KALTMIETE", "period_year": 2026, "period_month": 1,
    })
    assert world.act("POST", f"/api/payments/{payment['id']}/book").status_code == 200
    data["escalation_notice"] = notice


@when("the manager creates a notice for the March 2026 arrears as of 20 April 2026")
def march_arrears_notice(world):
    world.data["march_notice"] = world.data["escalation_notice"]("2026-03-01", "2026-03-31", "2026-04-20")


@then("the notice is a level 1 reminder with 0.00 fee and 700.00 total")
def march_notice_is_first_reminder(world):
    notice = world.data["march_notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (1, "0.00", "700.00")


@when("the manager issues the notice and creates another one on 5 May 2026")
def issue_and_create_second_notice(world):
    data = world.data
    issued = world.act("POST", f"/api/dunning/{data['march_notice']['id']}/issue")
    assert issued.status_code == 200, world.describe_response()
    data["second_notice"] = data["escalation_notice"]("2026-03-01", "2026-03-31", "2026-05-05")


@then("the second notice is a level 2 dunning with 2.50 fee and 702.50 total")
def second_notice_escalates(world):
    notice = world.data["second_notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (2, "2.50", "702.50")


@given("a tenant whose January and February 2026 rent were each reminded once in their own notice")
def reminded_january_and_february_separately(world, seed_data):
    rental(world, seed_data, advance="0.00")
    bank_account(world)
    notice = tenant_notice_maker(world)
    for period_start, period_end, reference_date in [
        ("2026-01-01", "2026-01-31", "2026-02-20"), ("2026-02-01", "2026-02-28", "2026-03-20"),
    ]:
        reminder = notice(period_start, period_end, reference_date)
        assert (reminder["level"], reminder["fee_amount"], reminder["total_amount"]) == (1, "0.00", "700.00")
        issued = world.act("POST", f"/api/dunning/{reminder['id']}/issue")
        assert issued.status_code == 200, world.describe_response()
    world.data["escalation_notice"] = notice


@when("the manager creates a notice for the January and February 2026 arrears as of 25 March 2026")
def january_and_february_notice(world):
    world.data["combined_notice"] = world.data["escalation_notice"]("2026-01-01", "2026-02-28", "2026-03-25")


@then("the combined notice is a level 2 dunning with 2.50 fee and 1402.50 total")
def combined_notice_is_level_two(world):
    notice = world.data["combined_notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (2, "2.50", "1402.50")


@given("Anna Beispiel paid 800 EUR of 900 EUR for April 2026 at Musterhaus")
def musterhaus(world, seed_data):
    sparkasse_rental(world, seed_data, property_name="Musterhaus")
    for kind, amount in (("KALTMIETE", "650.00"), ("NK_VORAUSZAHLUNG", "150.00")):
        payment = create(world, "/api/payments", {
            "accounting_scope_id": world.data["scope"]["id"],
            "bank_account_id": world.data["account"]["id"], "tenant_profile_id": world.data["tenants"][0]["id"],
            "lease_agreement_id": world.data["leases"][0]["id"], "amount": amount,
            "direction": "IN", "value_date": "2026-04-07", "payment_type": kind,
            "period_year": 2026, "period_month": 4,
        })
        assert world.act("POST", f"/api/payments/{payment['id']}/book").status_code == 200


@when(parsers.parse("the manager reviews Anna's April open items at {width:d} px"))
@browser_step
async def review_april(browser_world, width):
    page = browser_world.page
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit("/offene-posten")
    await fill_date(field(page, "Zeitraum von *"), "2026-04-01")
    await fill_date(field(page, "Zeitraum bis *"), "2026-04-30")
    await browser_world.scope()
    await button(page, "Offene Posten laden").click()


async def april_item(browser, *, returned=False):
    page = browser.page
    await expect(page.get_by_text("Zeitraumsaldo: Offen 100,00 €", exact=True)).to_be_visible()
    await expect(page.get_by_role("heading", name=re.compile("Anna Beispiel.*Musterhaus.*Wohnung 1"))).to_be_visible()
    await expect_date(field(page, "Zeitraum von *"), "2026-04-01")
    await expect_date(field(page, "Zeitraum bis *"), "2026-04-30")
    await expect(await native(page.get_by_role("combobox", name="Abrechnungskreis", exact=True))).to_have_value(browser.world.data["scope"]["id"])
    link = page.get_by_role("link", name="Mahnentwurf vorbereiten")
    if returned:
        await expect(link).to_be_focused()
        await expect(link).to_be_in_viewport()
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    return link


@then("the period balance is 100 EUR and cancelling preparation restores the filtered item")
@browser_step
async def cancel_april(browser_world):
    link = await april_item(browser_world)
    await link.press("Enter")
    await expect(field(browser_world.page, "Stichtag")).to_be_visible()
    await expect(browser_world.page.get_by_role("heading", name="Auswahl aus den offenen Posten")).to_be_visible()
    await browser_world.page.reload()
    await expect(await native(browser_world.page.get_by_role("combobox", name="Mietvertrag *", exact=True))).to_have_value(browser_world.world.data["leases"][0]["id"])
    await browser_world.page.go_back()
    await april_item(browser_world, returned=True)
    await browser_world.page.keyboard.press("Enter")
    await fill_date(field(browser_world.page, "Stichtag"), "2026-11-01")
    await button(browser_world.page, "Abbrechen").click()
    await april_item(browser_world, returned=True)


@when("the manager prepares Anna's April draft as of 1 November 2026")
@browser_step
async def draft_april(browser_world):
    page = browser_world.page
    await page.keyboard.press("Enter")
    data = browser_world.world.data
    await expect(await native(page.get_by_role("combobox", name="Mieter *", exact=True))).to_have_value(data["tenants"][0]["id"])
    await expect(await native(page.get_by_role("combobox", name="Mietvertrag *", exact=True))).to_have_value(data["leases"][0]["id"])
    await expect(await native(page.get_by_role("combobox", name="Abrechnungskreis", exact=True))).to_have_value(data["scope"]["id"])
    await expect_date(field(page, "Zeitraum von *"), "2026-04-01")
    await expect_date(field(page, "Zeitraum bis *"), "2026-04-30")
    recipient = await page.get_by_role("combobox", name="Empfängertyp *", exact=True).bounding_box()
    tenant = await page.get_by_role("combobox", name="Mieter *", exact=True).bounding_box()
    assert recipient and tenant
    if page.viewport_size["width"] >= 1024:
        assert recipient["y"] == tenant["y"] and recipient["x"] < tenant["x"], (recipient, tenant)
    else:
        assert recipient["x"] == tenant["x"] and recipient["y"] < tenant["y"], (recipient, tenant)
    await fill_date(field(page, "Stichtag"), "2026-11-01")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    notice = await create_and_open(browser_world, "tenant")
    assert notice["tenant_profile_id"] == data["tenants"][0]["id"]
    assert notice["accounting_scope_id"] == data["scope"]["id"]
    assert notice["interest_snapshot"]["reference_date"] == "2026-11-01"
    data["april_draft"] = notice["id"]


@then("the saved draft shows 100 EUR overdue principal separately from interest after reload")
@browser_step
async def saved_april(browser_world):
    page = browser_world.page
    await page.reload()
    await expect(page.get_by_role("heading").get_by_text("Entwurf", exact=True)).to_be_visible()
    await browser_world.row("Hauptforderung (Rückstand)", "100,00 €")
    await expect(page.get_by_role("row", name=re.compile(r"^Verzugszinsen \d+,\d{2} €"))).to_be_visible()
    selection = page.locator("section").filter(has=page.get_by_role("heading", name="Auswahl beim Anlegen"))
    for text in ("Musterhaus", "Wohnung 1", browser_world.world.data["scope"]["label"],
                 "01.04.2026", "30.04.2026", "01.11.2026"):
        await expect(selection).to_contain_text(text)
    await browser_world.row("Empfänger", "Mieter: Anna Beispiel")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@then("the manager can return to Anna's April item")
@browser_step
async def return_april(browser_world):
    await browser_world.page.get_by_role("link", name="Zurück zu den offenen Posten").click()
    await april_item(browser_world, returned=True)


@then("Anna has only one reminder draft")
def only_april_draft(world):
    rows = world.act("GET", "/api/dunning", params={"tenant_profile_id": world.data["tenants"][0]["id"]})
    assert rows.status_code == 200 and [(row["id"], row["status"]) for row in rows.json()] == [
        (world.data["april_draft"], "draft")
    ], rows.text
