"""Details of the shared building blocks (#1401): stacked rows, links, dialogs, filters, captions and small places."""
import hashlib
from pathlib import Path
import re

from playwright.async_api import expect
from pytest import approx
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, choose, field, fill_date, resize_window
from tests.bdd.steps.browser_setup import bank_account, create, rental

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/shared-details.feature"))

LONG_ACCOUNT = "Mietkonto Sonnenhof Vorderhaus und Seitenflügel " * 3
# Two ordinary words of 30 characters, the widest a stacked cell has to hold.
LONG_WORDS = ("Wohngebäudeversicherungsprämie", "Wohnungseigentümergemeinschaft")
BARE_LINK_PAGES = ("/gebaeudedaten-rechte", "/kontaktdaten-rechte", "/berechtigungen/bestand", "/users", "/einstellungen", "/altquellen")


@given("the records of the shared details exist")
def shared_detail_records(world, seed_data):
    rental(world, seed_data)
    bank_account(world)
    data = world.data
    suffix = hashlib.sha256(data["scenario"].encode()).hexdigest()[:8]
    data["suffix"] = suffix
    word, city = LONG_WORDS
    person = create(world, "/api/persons", {"last_name": f"{word} {suffix}", "company_name": word, "city": city})
    domain = create(world, "/api/person-data-domains", {"person_id": person["id"], "reason_code": "INITIAL_SETUP"}, keyed=True)
    create(world, f"/api/person-data-domains/{domain['id']}/grants", {
        "user_id": data["user_id"], "capabilities": ["read", "prepare", "export"], "reason_code": "TEAM_ACCESS",
    }, keyed=True)
    create(world, "/api/payments", {
        "accounting_scope_id": data["scope"]["id"], "bank_account_id": data["account"]["id"],
        "lease_agreement_id": data["leases"][0]["id"], "tenant_profile_id": data["tenants"][0]["id"],
        "payment_type": "KALTMIETE", "direction": "IN", "amount": "700.00",
        "value_date": "2026-01-01", "period_year": 2026, "period_month": 1,
    })
    # A 120-character account name, and a scope whose closed field shows about 60 characters with its type and period.
    create(world, "/api/bank-accounts", {
        "property_id": data["property"]["id"], "accounting_scope_id": data["scope"]["id"], "account_type": "LAUFEND",
        "label": f"{LONG_ACCOUNT[:111]} {suffix}",
        "iban": "DE89370400440532013000",
    })
    data["long_scope"] = create(world, "/api/accounting-scopes", {
        "property_id": data["property"]["id"], "scope_type": "MIET", "label": f"Kreis Vorderhaus {suffix}",
        "valid_from": "2025-01-01", "valid_to": "2025-12-31", "whole_property": True,
    }, keyed=True)
    create(world, f"/api/accounting-scopes/{data['long_scope']['id']}/grants", {
        "user_id": data["user_id"], "capabilities": ["read", "prepare", "export"], "reason": "Synthetic browser acceptance",
    }, keyed=True)
    response = world.act("POST", f"/api/leases/{data['leases'][0]['id']}/rent-changes", json={
        "valid_from": "2026-06-01", "base_rent": "1300.00", "advance_payment": "150.00", "heating_advance_payment": "60.00"})
    assert response.status_code == 201, world.describe_response()


async def own_rows(page, suffix):
    rows = page.locator(".app-main tbody tr").filter(has_text=suffix)
    await rows.first.wait_for()
    return rows


async def settle(page):
    await page.wait_for_load_state("networkidle")
    await page.evaluate("document.fonts.ready")


@then(parsers.parse('the stacked rows of "{path}" are compact'))
@browser_step
async def compact_rows(browser_world, path):
    page = browser_world.page
    suffix = browser_world.world.data["suffix"]
    await browser_world.visit(path)
    if path == "/personen":
        search = page.get_by_role("searchbox", name="Personen suchen")
        await search.fill(suffix)
        await search.press("Enter")
    rows = await own_rows(page, suffix)
    await settle(page)
    measured = await rows.evaluate_all("""rows => rows.map(row => {
        const box = row.getBoundingClientRect();
        return {
          display: getComputedStyle(row).display,
          height: box.height,
          perLine: Math.max(...Object.values([...row.cells].reduce((lines, cell) => {
            const top = Math.round(cell.getBoundingClientRect().top);
            lines[top] = (lines[top] ?? 0) + 1;
            return lines;
          }, {}))),
          buttons: [...row.querySelectorAll('.btn, button:not([class])')].map(button => button.getBoundingClientRect().width / box.width),
        };
    })""")
    assert measured
    if path == "/personen":
        # A word of 30 characters takes one line: a narrower column breaks it in the middle.
        lines = await rows.evaluate_all("""(rows, words) => rows.flatMap(row => {
            const found = [];
            const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
            for (let node; (node = walker.nextNode());) {
              for (const word of words) {
                const at = node.textContent.indexOf(word);
                if (at < 0) continue;
                const range = document.createRange();
                range.setStart(node, at);
                range.setEnd(node, at + word.length);
                found.push([word, new Set([...range.getClientRects()].filter(r => r.width).map(r => Math.round(r.top))).size]);
              }
            }
            return found;
        })""", list(LONG_WORDS))
        assert len(lines) == 3 and all(count == 1 for _, count in lines), lines
    for row in measured:
        assert row["display"] == "grid", row
        assert row["height"] <= 340, row
        assert row["perLine"] >= 3, row
        assert row["buttons"] and all(share <= 0.6 for share in row["buttons"]), row


@then("the stacked rows of the properties start at the text edge of the card")
@browser_step
async def rows_at_text_edge(browser_world):
    page = browser_world.page
    suffix = browser_world.world.data["suffix"]
    await browser_world.visit("/objekte")
    search = page.get_by_role("searchbox", name="Objekte suchen")
    await search.fill(suffix)
    await search.press("Enter")
    rows = await own_rows(page, suffix)
    await settle(page)
    edges = await rows.first.evaluate("""row => {
        const card = row.closest('.card');
        const style = getComputedStyle(card);
        const walker = document.createTreeWalker(row.cells[0], NodeFilter.SHOW_TEXT);
        const node = walker.nextNode();
        const range = document.createRange();
        range.selectNodeContents(node);
        const main = document.querySelector('.app-main');
        return {
          text: range.getClientRects()[0].left,
          card: card.getBoundingClientRect().left + card.clientLeft + parseFloat(style.paddingLeft),
          border: card.getBoundingClientRect().left + card.clientLeft,
          tint: row.getBoundingClientRect().left,
          overflow: main.scrollWidth - main.clientWidth,
        };
    }""")
    assert abs(edges["text"] - edges["card"]) <= 1, edges
    assert edges["tint"] - edges["border"] >= 3.5, edges
    assert edges["overflow"] <= 1, edges


@then("every stacked cell of the rent history holds its text")
@browser_step
async def rent_history_holds_text(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit(f"/objekte/{data['property']['id']}/einheiten/{data['units'][0]['id']}")
    history = page.get_by_role("table", name=re.compile("^Miethistorie: "))
    await history.wait_for()
    await settle(page)
    cells = await page.locator(".app-main td").evaluate_all("""cells => cells.filter(cell => getComputedStyle(cell).display === 'block')
        .filter(cell => cell.scrollWidth > cell.clientWidth + 0.5)
        .map(cell => [cell.dataset.label || cell.dataset.header, cell.scrollWidth, cell.clientWidth])""")
    assert not cells, cells


@then("the key and value tables of the permission pages keep their labels on one line")
@browser_step
async def key_value_labels(browser_world):
    page = browser_world.page
    seen = 0
    for path in ("/berechtigungen", "/berechtigungen/bestand"):
        await browser_world.visit(path)
        await page.locator('.app-main .data-table th[scope="row"]').first.wait_for()
        await settle(page)
        measured = await page.evaluate("""() => [...document.querySelectorAll('.app-main .data-table:not(:has(> thead)) > tbody > tr')]
          .filter(row => row.querySelector(':scope > th[scope="row"]:first-child + td:last-child'))
          .map(row => {
            const [label, value] = row.cells;
            const range = document.createRange();
            range.selectNodeContents(label);
            return {
              label: label.innerText,
              lines: new Set([...range.getClientRects()].filter(r => r.width).map(r => Math.round(r.top))).size,
              value: value.getBoundingClientRect().width,
            };
          })""")
        seen += len(measured)
        for row in measured:
            assert row["value"] >= 120, (path, row)
            assert row["value"] <= 500 or row["lines"] == 1, (path, row)
    assert seen


@then("a filled badge keeps an edge on a hovered row")
@browser_step
async def badge_edge(browser_world):
    page = browser_world.page
    suffix = browser_world.world.data["suffix"]
    await browser_world.visit("/zahlungen")
    row = (await own_rows(page, suffix)).first
    badge = row.locator(".badge").first
    await badge.wait_for()
    edge = "badge => getComputedStyle(badge).boxShadow"
    resting = await badge.evaluate(edge)
    await row.hover()
    assert await badge.evaluate(edge) != "none"
    # The edge shows at rest too, so nothing moves or appears on hover.
    assert await badge.evaluate(edge) == resting


def primary_colour(page):
    return page.evaluate("""() => {
        const probe = document.body.appendChild(document.createElement('i'));
        probe.style.color = 'hsl(var(--primary))';
        const colour = getComputedStyle(probe).color;
        probe.remove();
        return colour;
    }""")


@then("the bare links of the settings and permission pages are underlined in the link colour")
@browser_step
async def bare_links(browser_world):
    page = browser_world.page
    found = {}
    for path in BARE_LINK_PAGES:
        await browser_world.visit(path)
        await page.locator(".app-main h1").first.wait_for()
        await settle(page)
        ink = await primary_colour(page)
        links = await page.evaluate("""() => [...document.querySelectorAll('.app-main a[href]:not([class]):not([role])')]
          .filter(a => !a.closest('nav, [role=navigation], td'))
          .map(a => ({text: a.innerText.trim(), line: getComputedStyle(a).textDecorationLine, colour: getComputedStyle(a).color}))""")
        for link in links:
            assert "underline" in link["line"] and link["colour"] == ink, (path, link)
            found[link["text"]] = path
    for text in ("Kontaktdaten-Rechte vorbereiten", "Bereits zugeordnete Altquellen prüfen", "Berechtigungen verwalten", "Altquellen prüfen"):
        assert text in found, (text, found)


@then("the links of list cells are bold in the link colour")
@browser_step
async def cell_links(browser_world):
    page = browser_world.page
    await browser_world.visit("/berechtigungen/teamrechte")
    link = page.locator(".app-main td a:not([class])").first
    await link.wait_for()
    await settle(page)
    look = "a => [getComputedStyle(a).color, getComputedStyle(a).fontWeight, getComputedStyle(a).textDecorationLine]"
    colour, weight, line = await link.evaluate(look)
    assert (colour, weight, line) == (await primary_colour(page), "600", "none")
    await link.hover()
    assert (await link.evaluate(look))[2] == "underline"


DISTANCES = """dialog => {
  const heading = dialog.querySelector('.dialog-heading');
  const body = dialog.querySelector('.dialog-body');
  const footer = dialog.querySelector('.dialog-footer');
  const title = heading.lastElementChild.getBoundingClientRect();
  return {
    under: body ? body.firstElementChild.getBoundingClientRect().top - title.bottom : null,
    above: footer ? footer.getBoundingClientRect().top - (body ? body.getBoundingClientRect().bottom : title.bottom) : null,
  };
}"""


@then("the task dialog keeps 8 pixels under its description and a confirmation 16 above its footer")
@browser_step
async def dialog_distances(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit("/aufgaben")
    await page.get_by_role("button", name="Aufgabe anlegen", exact=True).first.click()
    dialog = page.get_by_role("dialog", name="Aufgabe anlegen")
    await dialog.wait_for()
    await settle(page)
    task = await dialog.evaluate(DISTANCES)
    assert task["under"] == approx(8, abs=1), task
    await page.keyboard.press("Escape")
    await browser_world.visit(f"/personen/{data['people'][0].id}")
    await page.get_by_role("button", name="Löschung beantragen (Art. 17)").click()
    confirmation = page.get_by_role("dialog", name="Löschung beantragen?")
    await confirmation.wait_for()
    measured = await confirmation.evaluate(DISTANCES)
    assert measured["under"] is None, measured
    assert measured["above"] == approx(16, abs=1), measured
    await confirmation.get_by_role("button", name="Abbrechen", exact=True).click()



@then("the scrollbar of the task dialog stays clear of its fields")
@browser_step
async def scrollbar_clear(browser_world):
    page = browser_world.page
    width = page.viewport_size["width"]
    await resize_window(page, width, 600)
    await browser_world.visit("/aufgaben")
    await page.get_by_role("button", name="Aufgabe anlegen", exact=True).first.click()
    dialog = page.get_by_role("dialog", name="Aufgabe anlegen")
    await dialog.wait_for()
    await settle(page)
    measured = await dialog.evaluate("""dialog => {
        const body = dialog.querySelector('.dialog-body');
        const right = body.getBoundingClientRect().right - (body.offsetWidth - body.clientWidth);
        return {
          scrolls: body.scrollHeight > body.clientHeight,
          close: [...body.querySelectorAll('input, textarea, button')]
            .map(e => e.getBoundingClientRect()).filter(r => r.width).filter(r => r.right > right - 8 + 0.5).map(r => right - r.right),
          sideways: body.scrollWidth - body.clientWidth,
        };
    }""")
    assert measured["scrolls"] or width == 360, measured
    assert not measured["close"], measured
    assert measured["sideways"] <= 0, measured


@then("the payment filters share one row or fill it")
@browser_step
async def filters(browser_world):
    page = browser_world.page
    width = page.viewport_size["width"]
    await browser_world.visit("/zahlungen")
    await own_rows(page, browser_world.world.data["suffix"])
    await settle(page)
    measured = await page.locator(".compact-filter").evaluate_all("""filters => filters.map(filter => {
        const box = filter.getBoundingClientRect();
        return {top: Math.round(box.top), width: box.width, row: filter.parentElement.getBoundingClientRect().width};
    })""")
    assert len(measured) >= 3
    if width >= 900:
        assert len({filter["top"] for filter in measured}) == 1, measured
        assert all(filter["width"] <= 330.5 for filter in measured), measured
    else:
        assert all(abs(filter["width"] - filter["row"]) <= 1 for filter in measured), measured


@then("a long scope name is readable in its closed field")
@browser_step
async def long_scope(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit("/kautionen")
    await page.get_by_label("Abrechnungskreis suchen", exact=True).fill(data["suffix"])
    picker = page.get_by_role("combobox", name="Abrechnungskreis", exact=True)
    await choose(picker, data["long_scope"]["id"])
    await settle(page)
    measured = await picker.evaluate("""button => {
        const value = button.querySelector('.ui-select-value');
        return {height: button.getBoundingClientRect().height, clipped: [value.scrollWidth - value.clientWidth, value.scrollHeight - value.clientHeight]};
    }""")
    width = page.viewport_size["width"]
    if width >= 900:
        assert measured["height"] == 44, measured
    else:
        sideways, below = measured["clipped"]
        assert sideways <= 0 and below <= 1, measured
        # Only on the narrowest phone is the name too long for one line.
        assert width > 360 or measured["height"] > 44, measured


@then("a refused amount has the error colour around it")
@browser_step
async def refused_amount(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit("/zahlungen")
    await page.get_by_role("button", name="+ Neue Zahlung").click()
    form = page.locator("form").filter(has=page.get_by_role("button", name="Anlegen", exact=True))
    await choose(form.get_by_role("combobox", name="Bankkonto *"), data["account"]["id"])
    await form.get_by_role("button", name="Anlegen", exact=True).click()
    await expect(form.get_by_role("alert")).to_have_text("Bitte wählen Sie einen Eintrag aus.")
    await expect(tenant).to_be_focused()
    await expect(tenant).to_have_attribute("aria-invalid", "true")
    await expect(tenant).to_be_in_viewport(ratio=1)
    await expect(form.get_by_role("alert")).to_be_in_viewport(ratio=1)
    await choose(tenant, data["tenants"][0]["id"])
    amount = field(form, "Betrag *")
    # The buttons stand far below the caption: the missing tenant is marked, named and in view after the press, and nothing is sent.
    tenant = form.get_by_role("combobox", name="Mieter *", exact=True)
    await field(form, "Betrag *").fill("700,00")
    await expect(amount).to_be_focused()
    await expect(amount).to_be_in_viewport(ratio=1)
    await fill_date(field(form, "Wertstellungsdatum *"), "2026-03-01")
    await amount.fill("1,2,3")
    await form.get_by_role("button", name="Anlegen", exact=True).click()
    await expect(amount).to_have_attribute("aria-invalid", "true")
    destructive = await page.evaluate("""() => {
        const probe = document.body.appendChild(document.createElement('i'));
        probe.style.color = 'hsl(var(--destructive))';
        const colour = getComputedStyle(probe).color;
        probe.remove();
        return colour;
    }""")
    await page.mouse.move(0, 0)
    await expect(amount).to_have_css("border-top-color", destructive)
    await amount.hover()
    await expect(amount).to_have_css("border-top-color", destructive)


@then("the new scope form shows one caption per choice, in one line with its neighbour")
@browser_step
async def one_caption(browser_world):
    page = browser_world.page
    await browser_world.visit("/berechtigungen/teamrechte")
    form = page.locator("form").filter(has=page.get_by_role("button", name="Bereich verbindlich anlegen"))
    await form.wait_for()
    await settle(page)
    captions = await form.evaluate("""form => [...form.querySelectorAll('legend, label')]
        .filter(e => e.getClientRects().length && !e.querySelector('input[type=checkbox]'))
        .map(e => ([...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim()))""")
    assert "Objekte durchsuchen" not in captions and "Mandat (optional) suchen" not in captions, captions
    assert captions.count("Objekt") == 1 and captions.count("Mandat (optional)") == 1, captions
    for name in ("Objekte durchsuchen", "Mandat (optional) suchen"):
        await expect(form.get_by_role("searchbox", name=name)).to_have_count(1)
    for name in ("Objekt", "Mandat (optional)"):
        await expect(form.get_by_role("combobox", name=name, exact=True)).to_have_count(1)
    measured = await form.evaluate("""form => {
        const top = e => e.getBoundingClientRect().top;
        const legend = form.querySelector('.property-selector > legend');
        const caption = [...form.querySelectorAll('label')].find(l => l.textContent.startsWith('Bezeichnung'));
        const search = form.querySelector('.property-selector input[type=search]');
        const choice = form.querySelector('.property-selector .ui-select-trigger');
        const input = caption.querySelector('input');
        return {
          captions: [top(legend), top(caption)], inputs: [top(search), top(input)],
          toSearch: top(search) - legend.getBoundingClientRect().bottom,
          toChoice: top(choice) - search.getBoundingClientRect().bottom,
        };
    }""")
    assert measured["toSearch"] == approx(6, abs=1) and measured["toChoice"] == approx(8, abs=1), measured
    if page.viewport_size["width"] >= 900:
        assert abs(measured["captions"][0] - measured["captions"][1]) <= 0.5, measured
        assert abs(measured["inputs"][0] - measured["inputs"][1]) <= 0.5, measured


@then("the menu of further areas fits without a scrollbar at 800 and 900 pixels height")
@browser_step
async def further_areas(browser_world):
    page = browser_world.page
    for height in (800, 900):
        await resize_window(page, 1280, height)
        await browser_world.visit("/bankkonten")
        await page.locator(".app-desktop-nav .navigation-more > summary").click()
        panel = page.locator(".app-desktop-nav .navigation-groups")
        await panel.wait_for()
        measured = await panel.evaluate("panel => [panel.scrollHeight, panel.clientHeight, panel.getBoundingClientRect().bottom, innerHeight]")
        assert measured[0] <= measured[1] and measured[2] <= measured[3], (height, measured)


@then("with every group open it ends inside the window and leaves the header in place")
@browser_step
async def every_group_open(browser_world):
    page = browser_world.page
    for height in (720, 900):
        await resize_window(page, 1280, height)
        await browser_world.visit("/users")
        await page.locator(".app-desktop-nav .navigation-more > summary").click()
        panel = page.locator(".app-desktop-nav .navigation-groups")
        for group in await panel.locator(".navigation-group").all():
            if await group.get_attribute("open") is None:
                await group.locator("summary").click()
        topbar = page.locator(".app-topbar")
        before = (await topbar.bounding_box())["y"]
        # The focus scrolls its target into view: a panel reaching below the window would move the whole shell up with it.
        await panel.locator("a").last.focus()
        measured = await panel.evaluate("panel => [panel.scrollHeight - panel.clientHeight, panel.getBoundingClientRect().bottom, innerHeight]")
        assert measured[1] <= measured[2], (height, measured)
        assert (await topbar.bounding_box())["y"] == before, height


@then("the cards of the settings page have the same width")
@browser_step
async def settings_cards(browser_world):
    page = browser_world.page
    await browser_world.visit("/einstellungen")
    await page.get_by_role("heading", name="Zweiter Faktor").wait_for()
    await settle(page)
    widths = await page.locator(".app-main .card").evaluate_all(
        "cards => cards.filter(card => !card.parentElement.closest('.card')).map(card => Math.round(card.getBoundingClientRect().width))")
    assert len(widths) >= 3 and len(set(widths)) == 1, widths
