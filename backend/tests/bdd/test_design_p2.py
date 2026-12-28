"""Payment, bank and reminder states beyond the initial routes."""
import asyncio
import hashlib
import re
from pathlib import Path

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_bank import return_to_transactions, review_transaction, statement, transaction, unbroken_receipt_texts
from tests.bdd.steps.browser_common import browser_step, button, choose, confirm_in_app, field, fill_date, ledger
from tests.bdd.steps.browser_design_audit import audit, capture
from tests.bdd.steps.browser_dunning import confirm_batch, preview_batch
from tests.bdd.steps.browser_setup import create, create_scope, unbroken

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p2.feature"))

# Public synthetic test vectors of the SEPA export tests, no credentials.
TENANT_IBAN = "DE89370400440532013000"
CREDITOR_ID = "DE98ZZZ09999999999"


def wide_reference(world):
    """The longest mandate reference (35 characters) in the widest capitals, with the scenario's four characters at the end:
    a reference is unique in the organization, and every scenario of a run registers one."""
    return "W" * 31 + hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:4].upper()


@given("a direct-debit mandate whose reference is 35 wide capitals")
def wide_mandate(world):
    data = world.data
    person = data["people"][0]
    # A debtor name holds 70 characters at most in the file (`Nm`): the long name keeps its start.
    response = world.act("PUT", f"/api/persons/{person.id}", json={
        "last_name": person.name[:70], "street": "Sonnenweg 5", "zip_code": "12345", "city": "Teststadt", "iban": TENANT_IBAN})
    assert response.status_code == 200, world.describe_response()
    account = f"/api/payments/sepa/accounts/{data['account']['id']}"
    response = world.act("PUT", account + "/creditor", json={
        "creditor_id": CREDITOR_ID, "name": "Synthetic Vermietung", "country": "DE", "town": "Teststadt", "bank_authorized": True})
    assert response.status_code == 200, world.describe_response()
    response = world.act("POST", account + "/mandates", json={
        "tenant_profile_id": data["tenants"][0]["id"], "reference": wide_reference(world), "signed_on": "2025-12-01",
        "sequence_type": "FRST", "last_used_on": None, "debtor_country": "DE", "confirmed_iban": TENANT_IBAN,
        "original_reference": "Synthetic paper original", "mandate_confirmed": True})
    assert response.status_code == 201, world.describe_response()


@given(parsers.parse("the payment design walk has {count:d} payments and transactions"))
def payment_records(world, count):
    data = world.data
    for month in range(1, count + 1):
        data["payment"] = create(world, "/api/payments", {
            "accounting_scope_id": data["scope"]["id"], "bank_account_id": data["account"]["id"],
            "lease_agreement_id": data["leases"][0]["id"], "tenant_profile_id": data["tenants"][0]["id"],
            "payment_type": "KALTMIETE", "direction": "IN", "amount": "700.00",
            "value_date": f"2026-{month:02}-01", "period_year": 2026, "period_month": month,
            **({"note": unbroken("Notiz", hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8])} if data.get("unbroken") else {}),
        })
    csv = b"\n".join(statement(world).splitlines()[:count + 1]) + b"\n"
    response = world.act("POST", f"/api/bank-accounts/{data['account']['id']}/imports",
                         params={"dry_run": "false"}, files={"file": ("receipts.csv", csv, "text/csv")})
    assert response.status_code == 200, world.describe_response()


@given('bank accounts labelled "Hausgeldkonto" and "Mietkautionskonto"')
def ordinary_accounts(world):
    data = world.data
    for label, kind, iban in (("Hausgeldkonto", "LAUFEND", "DE75512108001245126199"), ("Mietkautionskonto", "KAUTION", None)):
        create(world, "/api/bank-accounts", {
            "property_id": data["property"]["id"], "accounting_scope_id": data["scope"]["id"],
            "account_type": kind, "label": label, "iban": iban, "bank_name": "Commerzbank"})


@then('the account list keeps the ordinary labels "Hausgeldkonto" and "Mietkautionskonto" whole')
@browser_step
async def ordinary_labels_whole(browser_world):
    """The columns of the account list share the card at 1280 px (the list is stacked below that); a word of an ordinary label
    never breaks inside the word beside names of 72 characters."""
    page = browser_world.page
    await browser_world.visit("/bankkonten")
    for label in ("Hausgeldkonto", "Mietkautionskonto"):
        # Every scenario of a run leaves its two accounts in the list.
        cells = page.get_by_role("cell").filter(has_text=re.compile(f"^{label}$"))
        await cells.first.wait_for()
        lines = await cells.evaluate_all("""elements => elements.map(element => {
            const range = document.createRange();
            range.selectNodeContents(element);
            return new Set([...range.getClientRects()].map(box => Math.round(box.top))).size;
        })""")
        assert lines and set(lines) == {1}, f"{label} breaks inside the word at {page.viewport_size['width']} px: lines per account {lines}"


@given("two ended bank accounts and a reversed rent payment")
def ended_and_reversed(world, request):
    data = world.data
    payment = create(world, "/api/payments", {
        "accounting_scope_id": data["scope"]["id"], "bank_account_id": data["account"]["id"],
        "lease_agreement_id": data["leases"][0]["id"], "tenant_profile_id": data["tenants"][0]["id"],
        "payment_type": "KALTMIETE", "direction": "IN", "amount": "700.00",
        "value_date": "2026-01-01", "period_year": 2026, "period_month": 1,
    })
    for action, status in (("book", 200), ("reverse", 201)):
        response = world.act("POST", f"/api/payments/{payment['id']}/{action}")
        assert response.status_code == status, world.describe_response()
    data["payment"] = payment
    # January is open again: a reminder for it stands for the third title with a badge beside it.
    response = world.act("POST", "/api/dunning/tenant", json={
        "tenant_profile_id": data["tenants"][0]["id"], "lease_agreement_id": data["leases"][0]["id"], "accounting_scope_id": data["scope"]["id"],
        "period_start": "2026-01-01", "period_end": "2026-01-31", "reference_date": "2026-03-01", "override_fee": "0.00",
    })
    assert response.status_code == 201, world.describe_response()
    data["notice"] = response.json()
    suffix = hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8]
    # A short name shares its line with the badge; a name of 72 characters leaves the badge the next line.
    for label in ("Altkonto", unbroken("Altkonto", suffix)):
        account = create(world, "/api/bank-accounts", {
            "property_id": data["property"]["id"], "accounting_scope_id": data["scope"]["id"],
            "account_type": "LAUFEND", "label": label, "iban": "DE75512108001245126199"})
        response = world.act("PATCH", f"/api/bank-accounts/{account['id']}", json={"is_active": False})
        assert response.status_code == 200, world.describe_response()
        # The accounts of a run stay in the list: the design checks of the other routes meet no ended one.
        request.addfinalizer(lambda url=f"/api/bank-accounts/{account['id']}": world.act("PATCH", url, json={"is_active": True}))


# For every badge of the selection: its distance from the element or text before it, on the same line or on the line below.
BADGES = """elements => elements.map(badge => {
  let previous = badge.previousSibling;
  while (previous && !previous.textContent.trim()) previous = previous.previousSibling;
  let box;
  if (previous.nodeType === Node.TEXT_NODE) {
    const range = document.createRange();
    range.setStart(previous, 0);
    range.setEnd(previous, previous.textContent.trimEnd().length);
    box = [...range.getClientRects()].at(-1);
  } else box = previous.getBoundingClientRect();
  const own = badge.getBoundingClientRect();
  const below = own.top >= box.bottom - 0.5;
  return { text: badge.textContent, below, lines: badge.getClientRects().length,
    gap: Math.round((below ? own.top - box.bottom : own.left - box.right) * 10) / 10,
    centre: below ? 0 : Math.round(Math.abs(own.top + own.bottom - box.top - box.bottom) / 2 * 10) / 10 };
})"""


def apart(badges, expected):
    assert [badge["text"] for badge in badges] == expected, badges
    wrong = [badge for badge in badges if badge["gap"] < 7.5 or badge["centre"] > 1 or badge["lines"] != 1]
    assert not wrong, f"badges touch or leave the line: {wrong}"


@then("the badges of the ended accounts, the reversed payment and the reminder stand 8 px apart")
@browser_step
async def badges_apart(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit(f"/bankkonten?property_id={data['property']['id']}")
    badges = page.locator("td:first-child .badge")
    await expect(badges).to_have_count(2)
    apart(await badges.evaluate_all(BADGES), ["Beendet", "Beendet"])
    await capture(page, "p2-ended-accounts")
    await browser_world.visit("/zahlungen/" + data["payment"]["id"])
    heading = page.get_by_role("heading", level=1, name="Zahlung Gebucht Storniert", exact=True)
    await expect(heading).to_be_visible()
    apart(await heading.locator(".badge").evaluate_all(BADGES), ["Gebucht", "Storniert"])
    await capture(page, "p2-reversed-payment")
    await browser_world.visit("/mahnungen/" + data["notice"]["id"])
    badge = page.get_by_role("heading", level=1).locator(".badge")
    await expect(badge).to_have_count(1)
    apart(await badge.evaluate_all(BADGES), ["Entwurf"])
    await capture(page, "p2-draft-reminder")


# The longest IBAN the field takes (34 characters).
LONG_IBAN = "XX00123456789012345678901234567890"

# The text lines of an element, and the groups of its text that a line break cuts.
TEXT_LINES = """element => {
  const tops = new Set(), cut = [];
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  for (let node; (node = walker.nextNode());) for (const group of node.data.matchAll(/\\S+/g)) {
    const range = document.createRange();
    range.setStart(node, group.index);
    range.setEnd(node, group.index + group[0].length);
    const lines = new Set([...range.getClientRects()].map(box => Math.round(box.top)));
    if (lines.size > 1) cut.push(group[0]);
    for (const top of lines) tops.add(top);
  }
  return { lines: tops.size, cut };
}"""


@given("that account holds an IBAN of 34 characters")
def long_iban(world):
    response = world.act("PATCH", f"/api/bank-accounts/{world.data['account']['id']}", json={"iban": LONG_IBAN})
    assert response.status_code == 200, world.describe_response()


@then("the IBAN of the account list wraps only between groups and stands on one line from 1280 px")
@browser_step
async def iban_together(browser_world):
    page = browser_world.page
    await browser_world.visit(f"/bankkonten?property_id={browser_world.world.data['property']['id']}")
    cell = page.locator("td").filter(has_text=re.compile("^XX00 1234"))
    await expect(cell).to_have_count(1)
    measured = await cell.evaluate(TEXT_LINES)
    assert not measured["cut"], measured
    if page.viewport_size["width"] >= 1280:
        assert measured["lines"] == 1, f"the IBAN takes {measured['lines']} lines"
    await check(page, "tablefit bounds words", "long-iban")


@then("the IBAN of an import preview wraps only between groups and stands on one line from 1280 px where there is room")
@browser_step
async def preview_iban_together(browser_world):
    page = browser_world.page
    await browser_world.visit(f"/bankkonten/{browser_world.world.data['account']['id']}/umsaetze?import=1")
    # The second file's long ordinary words leave the IBAN no spare room at 1280 px: it wraps between its groups there
    # instead of widening the table past its card.
    for name, amount, purpose, room in (
        (browser_world.world.data["people"][0].name, "850,00", "Warmmiete Januar 2026", True),
        ("Wohnungseigentümergemeinschaft Sonnenhof", "-1234567,89", "Sonderumlage Dachsanierung Wohnungseigentümergemeinschaft", False),
    ):
        csv = f"Buchungstag;Wertstellung;Betrag;Name;IBAN;Verwendungszweck\n02.01.2026;03.01.2026;{amount};{name};{LONG_IBAN};{purpose}\n"
        await page.locator('input[type="file"]').set_input_files({"name": "iban.csv", "mimeType": "text/csv", "buffer": csv.encode()})
        await button(page, "Vorschau erstellen").click()
        await expect(page.locator("td").filter(has_text=purpose)).to_have_count(1)
        cell = page.locator("td").filter(has_text=re.compile("^XX00 1234"))
        await expect(cell).to_have_count(1)
        measured = await cell.evaluate(TEXT_LINES)
        assert not measured["cut"], measured
        if room and page.viewport_size["width"] >= 1280:
            assert measured["lines"] == 1, f"the IBAN of the preview takes {measured['lines']} lines"
        await check(page, "tablefit bounds words", "long-iban-preview")


# 30 characters, the longest word the lists keep whole.
LONGEST_WORD = "Wohngebäudeversicherungsprämie"


def account_list_of(world, seed_data, kind, property_name, label, bank, scope_label=None):
    """A property of its own with one account: the account list filtered by the property holds exactly these words."""
    name = f"{property_name} {hashlib.sha256(world.data['scenario'].encode()).hexdigest()[:8]}"
    user_id = str(seed_data["user_a_admin_id"])
    world.data["property"] = create(world, "/api/properties", {
        "name": name, "management_type": "MIET", "street": "Sonnenweg 5", "zip_code": "12345", "city": "Teststadt",
        "data_audience": {"label": name, "reason": "Synthetic browser acceptance", "grants": [{
            "user_id": user_id, "capabilities": ["read", "prepare"], "reason": "Synthetic browser acceptance"}]},
    }, keyed=True)
    scope = scope_label and create_scope(world, user_id, scope_label)["id"]
    create(world, "/api/bank-accounts", {
        "property_id": world.data["property"]["id"], "accounting_scope_id": scope, "account_type": "LAUFEND",
        "label": label, "iban": LONG_IBAN, "bank_name": bank})
    world.data.setdefault("account_lists", {})[kind] = world.data["property"]["id"]


@given("an account without an Abrechnungskreis at a property with a word of 30 characters in its name")
def unfiled_beside_long_name(world, seed_data):
    account_list_of(world, seed_data, "unfiled", "Wohnungseigentümergemeinschaft Sonnenhof", "Mietkautionskonto", "Raiffeisenbank Musterstadt")


@given("an account whose property, Abrechnungskreis, label and bank are words of 30 characters")
def longest_words(world, seed_data):
    account_list_of(world, seed_data, "longest", LONGEST_WORD, LONGEST_WORD, LONGEST_WORD, scope_label=LONGEST_WORD)


@then("the account lists beside long names stay inside their cards with every word whole and the unfiled account keeps the IBAN on one line from 1280 px")
@browser_step
async def account_lists_inside(browser_world):
    page = browser_world.page
    for kind, property_id in browser_world.world.data["account_lists"].items():
        await browser_world.visit(f"/bankkonten?property_id={property_id}")
        cell = page.locator("td").filter(has_text=re.compile("^XX00 1234"))
        await expect(cell).to_have_count(1)
        measured = await cell.evaluate(TEXT_LINES)
        assert not measured["cut"], measured
        # Beside four words of 30 characters the IBAN has to wrap; that list still has to stay inside its card.
        if kind == "unfiled" and page.viewport_size["width"] >= 1280:
            assert measured["lines"] == 1, f"the IBAN takes {measured['lines']} lines"
        await check(page, "tablefit bounds words", f"account-list-{kind}")


@given("a WEG property for the reminder fees")
def weg_property(world, seed_data):
    suffix = hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8]
    name = f"WEG Sonnenhof {suffix}"
    world.data["property"] = create(world, "/api/properties", {
        "name": name, "management_type": "WEG", "street": "Sonnenweg 5", "zip_code": "12345", "city": "Teststadt",
        "data_audience": {"label": name, "reason": "Synthetic browser acceptance", "grants": [{
            "user_id": str(seed_data["user_a_admin_id"]), "capabilities": ["read", "prepare"], "reason": "Synthetic browser acceptance"}]},
    }, keyed=True)


@then(parsers.parse("the save buttons of the reminder settings and the owner fees are {size}"))
@browser_step
async def save_buttons(browser_world, size):
    page = browser_world.page
    widths = """element => {
      const form = element.closest('form').getBoundingClientRect(), own = element.getBoundingClientRect();
      return { form: Math.round(form.width), own: Math.round(own.width), inset: Math.round(own.left - form.left) };
    }"""

    async def measure(name):
        control = button(page, name)
        await expect(control).to_be_visible()
        box = await control.evaluate(widths)
        assert box["inset"] == 0, f"{name} leaves the left edge of its form: {box}"
        if size == "as wide as their form":
            assert box["own"] == box["form"], f"{name} is not full width: {box}"
        else:
            assert box["own"] < box["form"] / 2, f"{name} is stretched: {box}"

    await browser_world.visit("/mahnungen")
    await page.get_by_text("Mahneinstellungen", exact=True).click()
    await measure("Mahneinstellungen speichern")
    await capture(page, "p2-dunning-settings")
    await browser_world.visit("/objekte/" + browser_world.world.data["property"]["id"])
    await measure("Mahngebühren speichern")
    await capture(page, "p2-weg-fees")


@then("the heading and the list keep their place while the account loads")
@browser_step
async def account_load_keeps_place(browser_world):
    page = browser_world.page
    account = browser_world.world.data["account"]
    release = asyncio.Event()

    async def hold(route):
        await release.wait()
        await route.continue_()

    await page.route(f"**/api/bank-accounts/{account['id']}", hold)
    await browser_world.visit(f"/bankkonten/{account['id']}/umsaetze")
    heading = page.get_by_role("heading", level=1)
    await expect(heading).to_have_text("Umsätze")
    queue = page.get_by_role("heading", level=2, name="Umsätze", exact=True)
    queue_before = (await queue.bounding_box())["y"] if await queue.count() else None
    heading_before = (await heading.bounding_box())["y"]
    release.set()
    await expect(heading).to_have_text(f"Umsätze – {account['label']}")
    await expect(queue).to_be_visible()
    await page.wait_for_load_state("networkidle")
    assert abs((await heading.bounding_box())["y"] - heading_before) <= 1, "the heading moved"
    if queue_before is not None:
        moved = (await queue.bounding_box())["y"] - queue_before
        assert abs(moved) <= 1, f"the list was shown before the account and moved by {moved} px"
    await capture(page, "p2-statement-loaded")


# Narrow the element step by step: at no width may „€“ leave its digits, or „)“ its „€“. Cells of a table are not running text.
LONE_SIGN = """element => {
  const found = new Set(), style = element.getAttribute('style');
  const measure = () => {
    const chars = [];
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode());) {
      if (node.parentElement.closest('table, select, option, .sr-only')) continue;
      for (let i = 0; i < node.data.length; i++) chars.push([node, i]);
    }
    const text = index => chars[index][0].data[chars[index][1]];
    const top = index => {
      const range = document.createRange();
      range.setStart(chars[index][0], chars[index][1]);
      range.setEnd(chars[index][0], chars[index][1] + 1);
      return range.getClientRects()[0]?.top;
    };
    chars.forEach((_, index) => {
      if (text(index) !== '€' || top(index) === undefined) return;
      let digit = index - 1;
      while (/\\s/.test(text(digit))) digit--;
      const line = chars.slice(Math.max(0, index - 24), index + 2).map((c, i) => c[0].data[c[1]]).join('');
      if (Math.abs(top(index) - top(digit)) > 4) found.add('„€“ alone after ' + line);
      if (index + 1 < chars.length && text(index + 1) === ')' && Math.abs(top(index + 1) - top(index)) > 4) found.add('„)“ alone after ' + line);
    });
  };
  const natural = Math.floor(element.getBoundingClientRect().width);
  for (let width = natural; width >= 150; width -= 3) {
    element.style.width = width + 'px';
    element.style.maxWidth = width + 'px';
    measure();
  }
  style === null ? element.removeAttribute('style') : element.setAttribute('style', style);
  return { natural, found: [...found] };
}"""


async def no_lone_sign(locator, state):
    await expect(locator).to_be_visible()
    await expect(locator).to_contain_text("€")
    measured = await locator.evaluate(LONE_SIGN)
    assert measured["natural"] > 150 and not measured["found"], f"{state}: {measured}"


@then("no line of the statement preview, the suggestion, the split dialog and the receipt holds a lone currency sign")
@browser_step
async def lone_signs(browser_world):
    page = browser_world.page
    account = browser_world.world.data["account"]
    await browser_world.visit(f"/bankkonten/{account['id']}/umsaetze?import=1")
    await field(page, "Kontoauszug").set_input_files({"name": "receipts.csv", "mimeType": "text/csv", "buffer": statement(browser_world.world)})
    await button(page, "Vorschau erstellen").click()
    await no_lone_sign(page.get_by_role("region", name="Kontoauszug importieren", exact=True), "preview")
    await browser_world.visit(f"/bankkonten/{account['id']}/umsaetze")
    dossier = await review_transaction(page, transaction(browser_world, "Warmmiete Februar 2026"))
    await expect(dossier).to_contain_text("offen:")
    await no_lone_sign(dossier, "suggestion")
    await button(dossier, "Aufteilen").click()
    await expect(page.get_by_role("dialog")).to_contain_text("Restbetrag")
    await no_lone_sign(page.get_by_role("dialog"), "split dialog")
    await page.keyboard.press("Escape")
    await return_to_transactions(page)
    dossier = await review_transaction(page, transaction(browser_world, "Warmmiete Januar 2026"))
    await button(dossier, "Vorschlag übernehmen").click()
    receipt = page.get_by_role("status").filter(has_text="Umsatz zugeordnet.")
    await no_lone_sign(receipt, "receipt")


async def check(page, names, state):
    await page.wait_for_load_state("networkidle")
    checks = names + (" dialog footer" if await page.get_by_role("dialog").count() else "")
    failures = await audit(page, checks)
    assert not failures, f"{state}: " + "\n".join(failures)
    await capture(page, f"p2-{state}")


@then(parsers.parse('the payment actions and results pass "{names}"'))
@browser_step
async def payment_actions(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit("/zahlungen")
    await button(page, "SEPA-Lastschrift öffnen").click()
    await browser_world.select("SEPA-Bankkonto *", data["account"]["id"])
    await browser_world.scope()
    await button(page, "SEPA-Konfiguration laden").click()
    await expect(field(page, "Monat *")).to_contain_text("Bitte ausdrücklich wählen")
    # The mandate list holds the mandate, whose reference is part of its buttons' names.
    reference = wide_reference(browser_world.world)
    await button(page, f"Mandat widerrufen {reference}").wait_for()
    await expect(button(page, f"Historie speichern {reference}")).to_have_text("Historie speichern")
    await check(page, names, "sepa")
    # A collection date before the rent month is refused by the server (the client words a validation refusal in German). The
    # refusal sits above the long panel, the button below it: the click has to bring the refusal into view, or it seems to do nothing.
    await choose(field(page, "Monat *"), label="Dezember")
    await field(page, "Jahr *").fill("2026")
    await fill_date(field(page, "Einzugsdatum *"), "2026-01-30")
    await field(page, "Nachrichten-ID *").fill("MSG-DESIGN-P2")
    await fill_date(field(page, "Vorabankündigung erfolgt am *"), "2026-01-15")
    await field(page, "Ankündigungsfrist in Tagen *").fill("14")
    await page.get_by_role("checkbox", name=re.compile("^Die tatsächliche Vorabankündigung")).check()
    await page.get_by_role("checkbox", name=re.compile("^Bankprofil pain")).check()
    await button(page, "SEPA-Vorschau erstellen").click()
    refusal = page.get_by_role("alert").filter(has_text="Eingaben unvollständig oder ungültig")
    await expect(refusal).to_be_in_viewport()
    await choose(field(page, "Monat *"), label="Januar")
    await page.get_by_role("checkbox", name=re.compile("^Die tatsächliche Vorabankündigung")).check()
    await button(page, "SEPA-Vorschau erstellen").click()
    await page.get_by_role("heading", name="SEPA-Vorschau", exact=True).wait_for()
    await expect(page.get_by_role("table", name="SEPA-Vorschau").get_by_text(reference, exact=True)).to_be_visible()
    await check(page, names, "sepa-preview")
    await browser_world.visit("/zahlungen/" + data["payment"]["id"])
    for action in ("Entwurf verwerfen", "Buchen", "Stornieren"):
        await button(page, "Stornieren (Gegenbuchung)" if action == "Stornieren" else action).click()
        await page.get_by_role("dialog").wait_for()
        await check(page, names, action.split()[0].lower())
        await confirm_in_app(page, action, accept=action == "Buchen")
    await browser_world.row("Status", "Gebucht")
    await check(page, names, "booked")
    # As in the foundation walk, a read-only response supplies the imported draft.
    # Cancel its confirmation so this fixture can never submit a release.
    payout = {
        "id": "payout", "property_id": data["property"]["id"], "bank_account_id": data["account"]["id"],
        "bank_transaction_id": "import", "payment_type": "RUECKLAGENENTNAHME", "amount": "1250.00",
        "direction": "OUT", "value_date": "2026-03-02", "status": "draft",
    }
    await page.route("**/api/payments/payout", lambda route: route.fulfill(json=payout))
    await browser_world.visit("/zahlungen/payout")
    await button(page, "Zuordnung lösen").click()
    await page.get_by_role("dialog").wait_for()
    await check(page, names, "release")
    await confirm_in_app(page, "Zuordnung lösen", accept=False)
    await ledger(browser_world)
    await check(page, names, "rent")
    # An overpaid account: a credit is the word and the unsigned amount, in the balance, the due part and the list.
    credit = "-144.60"

    async def overpaid(route):
        body = await (await route.fetch()).json()
        item = {"period_year": 2026, "period_month": 1, "payment_type": "KALTMIETE", "soll": "0.00", "ist": "144.60",
                "open_amount": credit, "is_due": True, "due_date": "2026-01-03"}
        notice = {"id": "00000000-0000-0000-0000-000000000001", "issue_date": "2026-03-02", "level": 1,
                  "fee_amount": "5.00", "interest_amount": "1.23"}
        body.update(balance=credit, due_balance=credit, not_yet_due_balance="0.00", open_items=[item, *body["open_items"][1:]],
                    dunning_notices=[notice])
        await route.fulfill(json=body)

    await page.route(re.compile(r"/api/payments/mietkonto/lease/"), overpaid)
    await ledger(browser_world)
    await expect(page.get_by_text("Guthaben 144,60 €", exact=True)).to_have_count(3)
    await expect(page.get_by_text("-144,60", exact=False)).to_have_count(0)
    await check(page, names, "rent-credit")
    await page.unroute(re.compile(r"/api/payments/mietkonto/lease/"), overpaid)
    await browser_world.visit("/offene-posten")
    await browser_world.scope()
    await fill_date(field(page, "Zeitraum von *"), "2026-01-01")
    await fill_date(field(page, "Zeitraum bis *"), "2026-12-31")
    await button(page, "Offene Posten laden").click()
    await page.locator("tbody tr").first.wait_for()
    await check(page, names, "open-items")

    async def open_credit(route):
        rows = await (await route.fetch()).json()
        rows[0]["items"] = [{**rows[0]["items"][0], "ist": "844.60", "open_amount": credit}]
        await route.fulfill(json=rows)

    await page.route(re.compile(r"/api/payments/open-items\?"), open_credit)
    await button(page, "Offene Posten laden").click()
    await expect(page.get_by_text("Zeitraumsaldo: Guthaben 144,60 €", exact=True).first).to_be_visible()
    await expect(page.get_by_text("-144,60", exact=False)).to_have_count(0)
    await check(page, names, "open-items-credit")


@then(parsers.parse('the reminder selection and confirmation pass "{names}"'))
@browser_step
async def reminder_selection(browser_world, names):
    await preview_batch(browser_world)
    await check(browser_world.page, names, "batch")
    await confirm_batch(browser_world)
    await check(browser_world.page, names, "batch-dialog")


@then(parsers.parse('the draft confirmations pass "{names}"'))
@browser_step
async def reminder_confirmations(browser_world, names):
    page = browser_world.page
    recipient = {"person_id": str(browser_world.world.data["people"][0].id),
                 "name": "Erika Mustermann", "email": "erika@example.test"}
    attempts = [{**recipient, "id": str(i), "status": "failed", "created_at": f"2026-03-0{i}T10:00:00Z",
                 "completed_at": f"2026-03-0{i}T10:00:01Z"} for i in (2, 3)]
    await page.route("**/api/mail/dunning/*", lambda route: route.fulfill(
        json={"recipients": [recipient], "attempts": attempts, "blocker": None}))
    await browser_world.visit(browser_world.world.data["notice_url"])
    for action in ("Entwurf verwerfen", "Mahnung ausgeben"):
        await button(page, action).click()
        await page.get_by_role("dialog").wait_for()
        await check(page, names, "notice-" + action.split()[0].lower())
        await confirm_in_app(page, action, accept=action == "Mahnung ausgeben")
    await expect(page.get_by_role("region", name="E-Mail-Versand").locator("tbody tr")).to_have_count(2)


@then(parsers.parse('the issued reminder with dispatch history passes "{names}"'))
@browser_step
async def issued_reminder(browser_world, names):
    await check(browser_world.page, names, "issued")


@then(parsers.parse('the bank review and split dialog pass "{names}"'))
@browser_step
async def bank_review(browser_world, names):
    page = browser_world.page
    await browser_world.visit(f"/bankkonten/{browser_world.world.data['account']['id']}/umsaetze")
    await button(page, "Kontoauszug importieren").click()
    world = browser_world.world
    # A file name is a free text too: the chosen file shows it.
    name = unbroken("Auszug", "", length=70) + ".csv" if world.data.get("unbroken") else "receipts.csv"
    await field(page, "Kontoauszug").set_input_files({"name": name, "mimeType": "text/csv", "buffer": statement(world)})
    await button(page, "Vorschau erstellen").click()
    await button(page, "Übernehmen").wait_for()
    await check(page, names, "import-preview")
    await browser_world.visit(f"/bankkonten/{browser_world.world.data['account']['id']}/umsaetze")
    dossier = await review_transaction(page, transaction(browser_world, "Warmmiete Februar 2026"))
    await check(page, names, "review")
    if browser_world.world.data.get("unbroken"):
        await return_to_transactions(page)
        purpose = unbroken_receipt_texts(browser_world.world)[1]
        dossier = await review_transaction(page, transaction(browser_world, purpose))
        await check(page, names, "review-unbroken")
        await return_to_transactions(page)
        dossier = await review_transaction(page, transaction(browser_world, "Warmmiete Februar 2026"))
    await button(dossier, "Aufteilen").click()
    await page.get_by_role("dialog").wait_for()
    await check(page, names, "split")
    await page.keyboard.press("Escape")


@then(parsers.parse('the assigned and ignored transactions pass "{names}"'))
@browser_step
async def bank_results(browser_world, names):
    page = browser_world.page
    for status, purpose in (("ZUGEORDNET", "Warmmiete Januar 2026"), ("IGNORIERT", "Nichtmiete ignorieren")):
        await choose(field(page, "Status"), status)
        await transaction(browser_world, purpose).wait_for()
        await check(page, names, status.lower())
