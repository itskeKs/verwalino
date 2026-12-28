"""Exercise the actual cascade, dialog and scroll containers at both widths."""
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import (
    browser_step, button, choose, expect_date, field, fill_date, pick_date, resize_window,
)
from tests.bdd.steps.browser_setup import rental
from tests.settlement_period_support import finalized_plan, period_property
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

scenarios(str(Path(__file__).resolve().parents[3] / "features/date_field.feature"))


@given("a finalized annual plan is ready for date field checks")
def date_plan(world, period_data_cleanup):
    data = world.run(period_property(world.actor, month=1))
    world.data["date_plan"] = world.run(finalized_plan(world.actor, data, "2026-01-01", "2026-12-31"))


async def same_style(control, neighbour):
    measure = """el => {
        const s = getComputedStyle(el);
        return [s.fontFamily, s.fontSize, s.lineHeight, s.borderRadius, s.border,
                el.getBoundingClientRect().height];
    }"""
    await expect(control).to_be_visible()
    await expect(neighbour).to_be_visible()
    assert await control.evaluate(measure) == await neighbour.evaluate(measure)


@then(parsers.parse("meeting and rent account dates match their neighbours at {width:d} pixels"))
@browser_step
async def form_dates(browser_world, width):
    page = browser_world.page
    await resize_window(page, width, 800 if width == 360 else 900)
    await browser_world.visit("/versammlungen")
    await button(page, "+ Neue Versammlung").click()
    await same_style(field(page, "Datum *"), field(page, "Ort"))
    await browser_world.visit("/mietkonto")
    for caption in ("Zeitraum von *", "Zeitraum bis *", "Fällig am *"):
        await same_style(field(page, caption), page.get_by_role("combobox", name="Ansicht", exact=True))


async def on_screen(calendar):
    await expect(calendar).to_be_visible()
    assert await calendar.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return r.left >= 7.5 && r.top >= 7.5 && r.right <= innerWidth - 7.5 && r.bottom <= innerHeight - 7.5;
    }""")


@then("the task calendar stays on screen and Escape leaves the task open")
@browser_step
async def task_calendar(browser_world):
    page = browser_world.page
    await browser_world.visit("/aufgaben")
    await button(page, "Aufgabe anlegen").click()
    dialog = page.get_by_role("dialog", name="Aufgabe anlegen")
    due = field(dialog, "Fällig am")
    await same_style(due, field(dialog, "Titel *"))
    await pick_date(due, "2027-03-05")
    await expect_date(due, "2027-03-05")
    await due.press("Alt+ArrowDown")
    calendar = dialog.get_by_role("dialog", name="Datum wählen")
    await on_screen(calendar)
    await page.keyboard.press("Escape")
    await expect(calendar).to_have_count(0)
    await expect(due).to_be_focused()


@then("the Hausgeld calendar flips, follows the row and closes out of view")
@browser_step
async def table_calendar(browser_world):
    page = browser_world.page
    plan = browser_world.world.data["date_plan"]
    await browser_world.visit(f"/wirtschaftsplaene/{plan['id']}")
    await button(page, "Hausgeld buchen").click()
    table = page.locator("#hausgeld-booking")
    dates = table.locator('input[aria-label^="Wertstellung "]')
    await same_style(dates.first, table.locator('input[aria-label^="Betrag "]').first)
    calendar = page.get_by_role("dialog", name="Datum wählen")
    for edge in ("end", "start"):
        target = dates.nth(4)
        await target.evaluate("el => el.scrollIntoView({block:'center', inline:'nearest'})")
        # Give the table a short scrollport so both placements are reproducible
        # even when the document ends just below the table.
        await target.evaluate("""(el, edge) => {
            const pane = el.closest('table').parentElement;
            pane.style.marginBottom = '100vh';
            pane.style.maxHeight = '240px';
            pane.style.overflowY = 'auto';
            pane.scrollTop = 0;
            pane.scrollIntoView({block: edge});
            pane.scrollTop = el.getBoundingClientRect().top - pane.getBoundingClientRect().top - 100;
        }""", edge)
        await target.press("Alt+ArrowDown")
        await on_screen(calendar)
        await choose(calendar.get_by_role("combobox", name="Monat"), label="September")
        await expect(calendar.get_by_role("grid")).to_have_accessible_name("September 2026")
        above = edge == "end"
        for offset in (0, 20):
            await target.evaluate("(el, dy) => { el.closest('table').parentElement.scrollTop += dy; }", offset)
            await page.wait_for_function("""above => {
                const f = document.querySelectorAll('#hausgeld-booking input[aria-label^="Wertstellung "]')[4].getBoundingClientRect();
                const c = document.querySelector('.ui-date-calendar')?.getBoundingClientRect();
                return c && Math.abs((above ? f.top - c.bottom : c.top - f.bottom) - 8) < 1;
            }""", arg=above)
        await target.evaluate("el => { el.closest('table').parentElement.scrollTop = 0; }")
        await expect(calendar).to_have_count(0)


@given("a rental property is ready for invoice date checks")
def cost_property(world, seed_data):
    rental(world, seed_data)


@when(parsers.parse("the manager saves a new cost without an invoice date at {width:d} pixels"))
@browser_step
async def cost_without_invoice_date(browser_world, width):
    page = browser_world.page
    await resize_window(page, width, 800 if width == 360 else 900)
    await browser_world.visit("/kosten")
    await button(page, "+ Neue Kostenposition").click()
    await browser_world.select("Objekt *", browser_world.world.data["property"]["id"])
    await choose(page.get_by_role("combobox", name="Kategorie *", exact=True), index=1)
    await fill_date(field(page, "Leistungszeitraum von *"), "2026-07-01")
    await fill_date(field(page, "Leistungszeitraum bis *"), "2026-07-31")
    await field(page, "Bruttobetrag *").fill("60,00")
    await browser_world.scope()
    await expect_date(field(page, "Rechnungsdatum *"), "")
    await button(page, "Speichern").click()


@then(parsers.parse('"Rechnungsdatum *" shows "{message}"'))
@browser_step
async def required_invoice_date(browser_world, message):
    invoice = field(browser_world.page, "Rechnungsdatum *")
    await expect(invoice).to_be_focused()
    await expect(invoice).to_have_attribute("aria-invalid", "true")
    await expect(invoice).to_have_accessible_description(message)
    await expect(browser_world.page.get_by_text(message, exact=True)).to_be_visible()


@then(parsers.parse('entering "{typed}" and leaving the invoice date displays "01.07.2026"'))
@browser_step
async def normalize_invoice_date(browser_world, typed):
    invoice = field(browser_world.page, "Rechnungsdatum *")
    await invoice.fill(typed)
    await invoice.press("Tab")
    await expect_date(invoice, "2026-07-01")
    await expect(invoice).not_to_have_attribute("aria-invalid", "true")


@then(parsers.parse("the payment calendar stays below the app header and above its caption at {width:d} pixels"))
@browser_step
async def calendar_below_header(browser_world, width):
    page = browser_world.page
    await resize_window(page, width, 640)
    await browser_world.visit("/zahlungen")
    # The total of the list stands above the form and appears with the loaded list. Arriving later, it pushes the field down,
    # out of the window, and the calendar closes.
    await expect(page.get_by_label("Listensaldo", exact=True)).to_be_visible()
    await button(page, "+ Neue Zahlung").click()
    due = field(page, "Wertstellungsdatum *")
    await due.wait_for()
    # The longest month name, so that the header select has to show it whole.
    await due.fill("01.09.2026")
    # A field at the lower edge of the window: the calendar has to open upwards.
    await due.evaluate("el => el.scrollIntoView({block: 'end'})")
    await due.focus()
    await due.press("Alt+ArrowDown")
    calendar = page.get_by_role("dialog", name="Datum wählen")
    await expect(calendar).to_be_visible()
    boxes = await due.evaluate("""el => {
        const range = document.createRange();
        const label = el.closest('label');
        range.selectNodeContents(label.firstChild);
        const calendar = document.querySelector('.ui-date-calendar').getBoundingClientRect();
        return {
          header: document.querySelector('.app-topbar').getBoundingClientRect().bottom,
          top: calendar.top, bottom: calendar.bottom,
          field: el.getBoundingClientRect().top, caption: range.getBoundingClientRect().top,
        };
    }""")
    assert boxes["top"] >= boxes["header"], boxes
    assert boxes["bottom"] <= boxes["field"], boxes
    assert boxes["bottom"] <= boxes["caption"] - 8 + 0.5, boxes
    header = await calendar.locator(".ui-date-header .ui-select-value").evaluate_all("""values => values.map(value => ({
        text: value.textContent, cut: value.scrollWidth - value.clientWidth,
        lines: Math.round(value.getBoundingClientRect().height / parseFloat(getComputedStyle(value).lineHeight)),
    }))""")
    assert [entry["text"] for entry in header] == ["September", "2026"], header
    for entry in header:
        assert entry["cut"] <= 0 and entry["lines"] == 1, header
    await page.keyboard.press("Escape")


@then("a hovered calendar button stays inside the focus ring of its field")
@browser_step
async def icon_inside_ring(browser_world):
    page = browser_world.page
    due = field(page, "Wertstellungsdatum *")
    await due.focus()
    icon = due.locator("..").locator("button.ui-date-icon")
    measure = """button => {
        const input = button.parentElement.querySelector('input').getBoundingClientRect();
        const box = button.getBoundingClientRect();
        const style = getComputedStyle(button);
        const painted = [box.left + parseFloat(style.borderLeftWidth), box.top + parseFloat(style.borderTopWidth),
          box.right - parseFloat(style.borderRightWidth), box.bottom - parseFloat(style.borderBottomWidth)];
        const ring = [input.left + 3, input.top + 3, input.right - 3, input.bottom - 3];
        return {painted, ring, glyph: input.right - button.querySelector('svg').getBoundingClientRect().right};
    }"""
    before = await icon.evaluate(measure)
    await icon.hover()
    after = await icon.evaluate(measure)
    painted, ring = after["painted"], after["ring"]
    assert painted[1] >= ring[1] - 0.5 and painted[2] <= ring[2] + 0.5 and painted[3] <= ring[3] + 0.5, after
    # The icon keeps its place at the text inset.
    assert abs(after["glyph"] - 13) <= 0.5 and after["glyph"] == before["glyph"], (before, after)
