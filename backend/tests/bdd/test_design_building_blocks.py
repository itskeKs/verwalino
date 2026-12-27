import asyncio
from pathlib import Path
import re

from playwright.async_api import expect
from pytest_bdd import given, scenarios, then

from tests.bdd.steps.browser_common import browser_step, choose, confirm_in_app
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_dunning import _april_notice

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/building-blocks.feature"))


@given("an issued reminder with a synthetic delivery history")
def reminder(world):
    notice = _april_notice(world, "2026-04-08")
    response = world.act("POST", f"/api/dunning/{notice['id']}/issue")
    assert response.status_code == 200, world.describe_response()
    world.data["notice"] = notice["id"]


@given("a rent change with a separate heating advance")
def rent_change(world):
    response = world.act("POST", f"/api/leases/{world.data['leases'][0]['id']}/rent-changes", json={
        "valid_from": "2026-06-01", "base_rent": "1300.00", "advance_payment": "150.00", "heating_advance_payment": "60.00"})
    assert response.status_code == 201, world.describe_response()


async def assert_touch_target(link):
    """A link in a stacked row keeps a 44 px target: the points 11.5 px above and below its text still hit it."""
    await link.evaluate("link => link.scrollIntoView({ block: 'center' })")
    hit = await link.evaluate("""link => {
      const box = link.getBoundingClientRect(), x = box.left + 4;
      const owns = y => link.contains(document.elementFromPoint(x, y));
      return [owns(box.top - 11.5), owns(box.bottom + 11.5), box.height];
    }""")
    assert hit[:2] == [True, True] and hit[2] + 23 >= 44, hit


@then("the shared building blocks fit and speak German")
@browser_step
async def blocks(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    failures = []

    async def check(name, checks="overflow tablefit touching textsize codes decimals"):
        failures.extend(f"{name}: {item}" for item in await audit(page, checks))

    async def stacks(cell, name):
        # A `wide` table stacks each record below 1024 px (`wide="xl"` below 1280 px), so the desktop run looks at 1000 px too.
        original = page.viewport_size
        for width in [original["width"], *([1000] if original["width"] >= 1024 else [])]:
            await page.set_viewport_size({**original, "width": width})
            await expect(cell).to_have_css("display", "block" if width < 1024 else "table-cell")
            if width == 1000:
                await check(f"{name} at {width}", "overflow tablefit touching")
        await page.set_viewport_size(original)

    month = page.get_by_role("combobox", name="Mietmonat")
    # Wait for the overview panels above the picker to settle before opening its anchored list.
    await page.wait_for_load_state("networkidle")
    await month.evaluate("element => element.scrollIntoView({block:'center'})")
    await page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    await month.press("Enter")
    await page.get_by_role("listbox").wait_for()
    await check("month")
    await page.get_by_role("option", name="Januar").click()
    await expect(month).to_have_text("Januar")
    # Force an order that differs from German numeric collation on every run.
    properties = [{**data["property"], "id": str(i), "name": name}
                  for i, name in enumerate(["Zentrum", "Ährenweg 10", "Ährenweg 2"])]
    await page.route("**/api/properties", lambda route: route.fulfill(json=properties))
    for path, label in [("/briefe", "Objekt *"), ("/versammlungen", "Objektfilter")]:
        await browser_world.visit(path)
        picker = page.get_by_role("combobox", name=label, exact=True)
        await picker.locator("..").locator("select option").nth(1).wait_for(state="attached")
        await picker.click()
        await page.get_by_role("listbox").wait_for()
        names = await page.locator(".ui-select-option").all_text_contents()
        assert names[1:] == ["Ährenweg 2", "Ährenweg 10", "Zentrum"]
        await check(path[1:])
        await page.keyboard.press("Escape")
    await page.unroute("**/api/properties")
    ready = asyncio.Event()

    async def empty(route):
        await ready.wait()
        await route.fulfill(json={"items": [], "next_cursor": None})

    await page.route("**/api/persons/page*", empty)
    await browser_world.visit("/personen")
    await page.get_by_text("Wird geladen …", exact=True).first.wait_for()
    await check("loading")
    ready.set()
    await page.get_by_text("Keine Personen vorhanden.", exact=True).wait_for()
    await check("empty")
    await page.unroute("**/api/persons/page*", empty)
    await page.reload()
    await page.locator("tbody tr").first.wait_for()
    await check("people")
    phone = page.viewport_size["width"] < 900
    if phone:
        await assert_touch_target(page.locator("tbody td a.link").first)
    search = page.get_by_role("searchbox", name="Personen suchen")
    await search.fill("Nichtvorhanden")
    await search.press("Enter")
    await page.get_by_text("Keine Personen für diese Suche gefunden.", exact=True).wait_for()
    await check("miss")
    await page.route("**/api/persons/page*", lambda route: route.abort())
    await search.fill("Ada")
    await search.press("Enter")
    await page.get_by_role("button", name="Erneut laden").wait_for()
    await expect(page.locator(".empty-hint")).to_have_count(0)
    await check("error")
    await page.unroute("**/api/persons/page*")
    retry = page.get_by_role("button", name="Erneut laden")
    await retry.click()
    await page.locator("tbody tr").first.wait_for()
    await browser_world.visit("/objekte")
    await page.get_by_role("link", name=data["property"]["name"]).first.wait_for()
    if phone:
        # The billing period must not touch the buttons below it.
        row = page.get_by_role("row").filter(has=page.get_by_role("link", name=data["property"]["name"])).first
        gap = await row.evaluate("""row => {
            const period = row.querySelector('td[data-header="Abrechnungszeitraum"]');
            const value = document.createRange();
            value.selectNodeContents(period);
            return row.querySelector('button').getBoundingClientRect().top - value.getBoundingClientRect().bottom;
        }""")
        assert gap >= 8, gap
    await browser_world.visit("/objekte/" + data["property"]["id"])
    await page.get_by_role("link", name="Wohnung 1").first.wait_for()
    await page.get_by_role("link", name="Wohnung 1").first.scroll_into_view_if_needed()
    await check("units")
    if phone:
        await assert_touch_target(page.get_by_role("link", name="Wohnung 1").first)
    await page.get_by_role("link", name="Wohnung 1").first.click()
    await page.get_by_text("Fläche", exact=True).first.wait_for()
    await expect(page.get_by_text("Fläche", exact=True).first.locator("..")).to_contain_text("70,00 m²")
    await check("unit detail", "decimals")
    # The rent history is a data table: it stacks on a phone instead of clipping its heating column.
    history = page.get_by_role("table", name=re.compile("^Miethistorie: "))
    await history.scroll_into_view_if_needed()
    await stacks(history.locator("tbody td").first, "rent history")
    await expect(history.locator("tbody tr").nth(1)).to_contain_text("60,00 €")
    await check("rent history")
    # Replay the booking response without posting a payment to the ledger.
    payment = {
        "id": "deposit", "property_id": data["property"]["id"], "bank_account_id": data["account"]["id"],
        "payment_type": "KAUTION", "amount": "1500.00", "direction": "IN", "value_date": "2026-03-02",
        "status": "booked", "account_type_warning": "DEPOSIT_ACCOUNT_TYPE_MISMATCH",
    }
    await page.route("**/api/payments/deposit", lambda route: route.fulfill(json=payment))
    await browser_world.visit("/zahlungen/deposit")
    warning = page.get_by_role("note").filter(has_text="Kautionszahlungen gehören auf ein Kautionskonto.")
    await expect(warning).to_be_visible()
    await check("warning")

    person = str(data["people"][0].id)
    recipient = {"person_id": person, "name": "Ada Beispiel", "email": "ada@example.test"}
    attempt = {**recipient, "id": "delivery", "status": "accepted",
               "created_at": "2026-04-08T10:00:00Z", "completed_at": "2026-04-08T10:00:01Z"}
    sent = []

    async def mail(route):
        if route.request.method == "POST":
            sent.append(route.request.post_data_json)
            await route.fulfill(json=attempt)
        else:
            await route.fulfill(json={"recipients": [recipient], "attempts": [attempt], "blocker": None})

    await page.route("**/api/mail/dunning/*", mail)
    await browser_world.visit("/mahnungen/" + data["notice"])
    arrears = page.get_by_role("heading", name="Rückstandsaufstellung").locator("..")
    amounts = arrears.locator("tbody tr").first.locator("td")
    await amounts.first.scroll_into_view_if_needed()
    await check("arrears")
    width = page.viewport_size["width"]
    for i in range(3):
        cell = amounts.nth(i)
        await expect(cell).to_have_css("text-align", "start" if width < 900 else "right")
        await expect(cell).to_have_css("padding-left", "12px")
        await expect(cell).to_have_css("white-space", "nowrap")
    if width == 1280:
        segments = page.get_by_role("heading", name="Zinsabschnitte").locator("..")
        await segments.locator("tbody td").first.wait_for()
        for i in range(1, 6):
            await expect(segments.locator("tbody tr").first.locator("td").nth(i)).to_have_css("white-space", "nowrap")
        original = page.viewport_size
        for size in (900, 1000, 1100):
            await page.set_viewport_size({**original, "width": size})
            await check(f"interest at {size}", "overflow tablefit")
        await page.set_viewport_size(original)
    await choose(page.get_by_role("combobox", name="E-Mail-Empfänger"), person)
    send = page.get_by_role("button", name="E-Mail-Versand bestätigen")
    await send.scroll_into_view_if_needed()
    await page.locator(".table-wrap").last.scroll_into_view_if_needed()
    await check("history")
    cell = page.get_by_role("region", name="E-Mail-Versand").locator("tbody td").first
    await stacks(cell, "history")
    await send.hover()
    await send.focus()
    await check("hover")
    await page.mouse.down()
    await check("pressed")
    await page.mouse.up()
    await page.get_by_role("dialog").wait_for()
    await check("confirm")
    await check("confirmation footer", "footer")
    await page.mouse.click(3, 3)
    await expect(page.get_by_role("dialog")).to_be_hidden()
    assert not sent
    await send.click()
    await confirm_in_app(page, "E-Mail versenden", accept=False)
    assert not sent
    await send.click()
    await confirm_in_app(page, "E-Mail versenden")
    await expect(send).to_be_enabled()
    assert len(sent) == 1
    assert not failures, "\n".join(failures)
