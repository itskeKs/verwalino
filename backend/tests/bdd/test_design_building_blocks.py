import asyncio
from pathlib import Path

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


@then("the shared building blocks fit and speak German")
@browser_step
async def blocks(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    failures = []

    async def check(name, checks="overflow tablefit touching textsize codes decimals"):
        failures.extend(f"{name}: {item}" for item in await audit(page, checks))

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
    for path, label in [("/briefe", "Objekt *"), ("/versammlungen", "Objektfilter")]:
        await browser_world.visit(path)
        picker = page.get_by_role("combobox", name=label, exact=True)
        await picker.locator("..").locator("select option").nth(1).wait_for(state="attached")
        await picker.click()
        await page.get_by_role("listbox").wait_for()
        names = await page.locator(".ui-select-option").all_text_contents()
        assert len(names) >= 2
        assert await page.evaluate("""values => values.every((value, i) => !i ||
          value.localeCompare(values[i-1], 'de', {numeric: true}) >= 0)""", names[1:])
        await check(path[1:])
        await page.keyboard.press("Escape")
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
    await browser_world.visit("/objekte/" + data["property"]["id"])
    await page.get_by_role("link", name="Wohnung 1").first.wait_for()
    await page.get_by_role("link", name="Wohnung 1").first.scroll_into_view_if_needed()
    await check("units")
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
    await choose(page.get_by_role("combobox", name="E-Mail-Empfänger"), person)
    send = page.get_by_role("button", name="E-Mail-Versand bestätigen")
    await send.scroll_into_view_if_needed()
    await page.locator(".table-wrap").last.scroll_into_view_if_needed()
    await check("history")
    cell = page.get_by_role("region", name="E-Mail-Versand").locator("tbody td").first
    await expect(cell).to_have_css("display", "block" if page.viewport_size["width"] < 900 else "table-cell")
    await send.hover()
    await send.focus()
    await check("hover")
    await page.mouse.down()
    await check("pressed")
    await page.mouse.up()
    await page.get_by_role("dialog").wait_for()
    await check("confirm")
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
