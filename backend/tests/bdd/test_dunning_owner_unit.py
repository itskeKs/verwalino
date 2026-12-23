"""Bind features/dunning_owner_unit.feature: one owner notice per unit, addressed to all its owners (#1127)."""
import io
import json
import os
import uuid
from pathlib import Path

import pdfplumber
import pytest
from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps.browser_common import browser_step, button, choose, field, fill_date, native, submit
from tests.bdd.world import target_url
from tests.financial_coverage_helpers import attest_fixture
from tests.settlement_period_support import create
from tests.settlement_period_support import period_data_cleanup as period_data_cleanup

ROOT = Path(__file__).resolve().parents[3]
scenarios(str(ROOT / "features" / "dunning_owner_unit.feature"))

MONTHS = {"January": 1, "February": 2, "March": 3, "April": 4}
ADDRESS = {"street": "Dachweg 1", "zip_code": "10115", "city": "Berlin"}


def iso(day, month, year):
    return f"{int(year):04d}-{MONTHS[month]:02d}-{int(day):02d}"


@given(
    "a WEG with the units 1, 2 and 3 of the owners Anna Albers, Bernd Brandt with Carla Brandt, and Bernd Brandt, "
    "with a Hausgeld of 40.00, 40.00 and 20.00 euros a month in 2026")
def weg(world, period_data_cleanup):
    world.actor = world.administrator_of("Verwaltung Alpha")
    prop = world.run(create(world.actor, "/api/properties", {
        "name": "Gartenstraße 7", "management_type": "WEG", "fiscal_year_start_month": 1, "mea_denominator": 1000}))
    owners = {}
    for first, last in (("Anna", "Albers"), ("Bernd", "Brandt"), ("Carla", "Brandt")):
        person = world.run(create(world.actor, "/api/persons", {"first_name": first, "last_name": last, **ADDRESS}))
        owners[first] = world.run(create(world.actor, "/api/owner-profiles", {"person_id": person["id"]}))
    units = {}
    for number, mea, holders in (("1", "400", ("Anna",)), ("2", "400", ("Bernd", "Carla")), ("3", "200", ("Bernd",))):
        unit = world.run(create(world.actor, "/api/units", {
            "property_id": prop["id"], "number": number, "usage_type": "WOHNUNG", "area": "70", "mea": mea}))
        for holder in holders:
            world.run(create(world.actor, "/api/ownership", {
                "unit_id": unit["id"], "owner_profile_id": owners[holder]["id"], "valid_from": "2020-01-01",
                "mea_share": "50" if len(holders) > 1 else "1"}))
        units[number] = unit["id"]
    plan = world.run(create(world.actor, "/api/economic-plans", {"property_id": prop["id"], "plan_year": 2026}))
    inputs = {"planned_costs": [{"category_code": "GARTENPFLEGE", "label": "Garten", "planned_amount": "1200.00"}],
              "reserve_contribution_total": "0.00"}
    world.run(attest_fixture(world.actor, "economic_plan", plan["id"], inputs))
    answer = world.act("POST", f"/api/economic-plans/{plan['id']}/finalize", json=inputs)
    assert answer.status_code == 200, world.describe_response()
    account = world.run(create(world.actor, "/api/bank-accounts", {
        "property_id": prop["id"], "account_type": "LAUFEND", "iban": "DE89370400440532013000", "label": "Hausgeld"}))
    world.data["unit_weg"] = {"owners": owners, "units": units, "plan": plan["id"], "account": account["id"],
                              "property": prop["id"]}


def pay(world, owner, amount, month):
    data = world.data["unit_weg"]
    payment = world.run(create(world.actor, "/api/payments", {
        "bank_account_id": data["account"], "direction": "IN", "amount": amount, "value_date": f"2026-{month:02d}-05",
        "payment_type": "HAUSGELD_VORSCHUSS", "owner_profile_id": data["owners"][owner]["id"],
        "unit_id": data["units"]["2"], "period_year": 2026, "period_month": month}))
    booked = world.act("POST", f"/api/payments/{payment['id']}/book")
    assert booked.status_code == 200, world.describe_response()


@given("Bernd paid 40.00 euros of Hausgeld for March 2026 naming unit 2")
def bernd_paid_march(world):
    pay(world, "Bernd", "40.00", 3)


@when("Carla paid 40.00 euros of Hausgeld for January 2026 and 40.00 euros for February 2026 naming unit 2")
def carla_paid(world):
    pay(world, "Carla", "40.00", 1)
    pay(world, "Carla", "40.00", 2)


def make_notice(world, unit, start, end, reference):
    data = world.data["unit_weg"]
    return world.act("POST", "/api/dunning/owner", json={
        "unit_id": data["units"][unit], "economic_plan_id": data["plan"], "period_start": start, "period_end": end,
        "reference_date": reference})


NOTICE = parsers.parse(
    "the manager creates a notice for unit {unit} from {d1:d} {m1} to {d2:d} {m2} {year:d} as of {day:d} {month} {year2:d}")


@when(NOTICE)
def create_notice(world, unit, d1, m1, d2, m2, year, day, month, year2):
    answer = make_notice(world, unit, iso(d1, m1, year), iso(d2, m2, year), iso(day, month, year2))
    assert answer.status_code == 201, world.describe_response()
    world.data["notice"] = answer.json()


@given(parsers.parse(
    "the notice for unit {unit} from {d1:d} {m1} to {d2:d} {m2} {year:d} as of {day:d} {month} {year2:d} was issued"))
def issued_notice(world, unit, d1, m1, d2, m2, year, day, month, year2):
    answer = make_notice(world, unit, iso(d1, m1, year), iso(d2, m2, year), iso(day, month, year2))
    assert answer.status_code == 201, world.describe_response()
    issued = world.act("POST", f"/api/dunning/{answer.json()['id']}/issue")
    assert issued.status_code == 200, world.describe_response()
    assert (issued.json()["level"], issued.json()["principal_amount"]) == (1, "80.00"), issued.json()


@when("the manager issues the notice")
def issue(world):
    world.act("POST", f"/api/dunning/{world.data['notice']['id']}/issue")


@then(parsers.parse("the notice is a level {level:d} {kind} with {fee} fee and {total} total"))
def level_fee_total(world, level, kind, fee, total):
    notice = world.data["notice"]
    assert (notice["level"], notice["fee_amount"], notice["total_amount"]) == (level, fee, total), notice


@then(parsers.parse('the notice is addressed to "{names}"'))
def addressee(world, names):
    notice = world.data["notice"]
    assert notice["addressee"] == names and notice["owner_profile_id"] is None, notice


@then("the notice lists the Hausgeld of January and February only")
def lists_january_and_february(world):
    items = world.data["notice"]["included_items"]
    assert [(item["payment_type"], item["period_month"], item["open_amount"]) for item in items] == [
        ("HAUSGELD_VORSCHUSS", 1, "40.00"), ("HAUSGELD_VORSCHUSS", 2, "40.00")], items
    assert world.data["notice"]["principal_amount"] == "80.00"


@then(parsers.parse(
    "the issue is refused because the notice demands {was} euros for the Hausgeld of January 2026 but {now} euros are open"))
def refused(world, was, now):
    assert world.response.status_code == 409, world.describe_response()
    detail = world.response.json()["detail"]
    amount = lambda value: value.replace(".", ",")  # noqa: E731
    assert detail == {"code": "dunning_principal_changed", "message": (
        "Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: "
        f"Sie fordert für Hausgeldvorschuss 01/2026 {amount(was)} €, im Eigentümerkonto sind dafür {amount(now)} € offen. "
        "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.")}, detail


@then("the notice is still a draft")
def still_a_draft(world):
    answer = world.act("GET", f"/api/dunning/{world.data['notice']['id']}")
    assert answer.json()["status"] == "draft", answer.text


# -- in the browser ------------------------------------------------------------------------------
def capture_directory():
    """With VERWALINO_CAPTURE_DESIGN=1 the folder of the pictures of DESIGN.md (section "Owner notice per unit"), else None."""
    if os.environ.get("VERWALINO_CAPTURE_DESIGN") != "1":
        return None
    directory = ROOT / "docs/assets/design/dunning-unit"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


async def capture(page, name):
    """The content of the page as `<name>-<width>.png`; `name` starts with the state the picture shows (before or after).

    The page scrolls inside its frame, so the viewport is made tall for the picture (as `capture_amount_form` does), the
    picture is cut below the last element and the viewport is put back.
    """
    if not (directory := capture_directory()):
        return
    await page.wait_for_load_state("networkidle")
    before = page.viewport_size
    await page.set_viewport_size({"width": before["width"], "height": 3200})
    try:
        await page.evaluate("() => { window.scrollTo(0, 0); document.querySelectorAll('main').forEach(el => el.scrollTo(0, 0)); }")
        bottom = await page.evaluate(
            "() => { let low = 0; for (const el of document.querySelectorAll('main *')) {"
            " if (getComputedStyle(el).position === 'fixed') continue;"
            " const box = el.getBoundingClientRect(); if (box.height > 0) low = Math.max(low, box.bottom); } return Math.ceil(low); }")
        await page.screenshot(path=directory / f"{name}-{before['width']}.png",
                              clip={"x": 0, "y": 0, "width": before["width"], "height": min(3200, max(bottom + 24, 700))})
    finally:
        await page.set_viewport_size(before)


def capture_letter(letter, name, width, page=0):
    """A page of the issued letter (the first unless `page` says another), rendered `width` px wide, as `<name>-<width>.png`."""
    if directory := capture_directory():
        letter.pages[page].to_image(width=width).save(directory / f"{name}-{width}.png")


def letter_of(world, notice_id):
    """The issued letter as the API serves it (pdfplumber document, its whole text)."""
    answer = world.act("GET", f"/api/dunning/{notice_id}/pdf")
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("application/pdf"), world.describe_response()
    letter = pdfplumber.open(io.BytesIO(answer.content))
    return letter, "\n".join(page.extract_text() or "" for page in letter.pages)


async def months_of(page, expected):
    """The months of the Rückstandsaufstellung of a notice page, and nothing else."""
    table = page.locator(".card").filter(has=page.get_by_role("heading", name="Rückstandsaufstellung", exact=True)).get_by_role("table")
    await expect(table.locator("tbody tr")).to_have_count(len(expected))
    for month in expected:
        await expect(table.get_by_role("cell", name=f"2026/{month:02d}", exact=True)).to_be_visible()


@when(parsers.parse(
    "the manager fills in the form of a notice for unit {unit} from {d1:d} {m1} to {d2:d} {m2} {year:d} as of {day:d} {month} "
    "{year2:d} at {width:d} px"))
@browser_step
async def fill_in_form(browser_world, unit, d1, m1, d2, m2, year, day, month, year2, width):
    page, world = browser_world.page, browser_world.world
    data = world.data["unit_weg"]
    world.data["unit_form"] = {"width": width, "unit": data["units"][unit]}
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit("/mahnungen")
    await button(page, "+ Neue Mahnung").click()
    await choose(field(page, "Empfängertyp *"), "owner")
    # The units are those of the chosen WEG-Objekt: none to choose before it.
    await expect(page.get_by_role("combobox", name="Einheit *", exact=True)).to_be_disabled()
    await browser_world.select("WEG-Objekt *", data["property"])
    await browser_world.select("Einheit *", data["units"][unit])
    await browser_world.select("Wirtschaftsplan", data["plan"])
    for label, value in (("Zeitraum von *", iso(d1, m1, year)), ("Zeitraum bis *", iso(d2, m2, year)),
                         ("Stichtag", iso(day, month, year2))):
        await fill_date(field(page, label), value)


@then("the form offers the units of the WEG and no single owner")
@browser_step
async def form_offers_units(browser_world):
    page, world = browser_world.page, browser_world.world
    unit = page.get_by_role("combobox", name="Einheit *", exact=True)
    assert await (await native(unit)).locator("option").all_text_contents() == ["-- Einheit wählen --", "Einheit 1", "Einheit 2", "Einheit 3"]
    await expect(await native(unit)).to_have_value(world.data["unit_form"]["unit"])
    await expect(page.get_by_role("combobox", name="Eigentümer *", exact=True)).to_have_count(0)
    await capture(page, "after-form")


@when("the manager creates the notice in the form")
@browser_step
async def create_in_form(browser_world):
    world = browser_world.world
    notice = await submit(browser_world, "Entwurf anlegen", "/api/dunning/owner")
    world.data["notice"] = notice
    await expect(button(browser_world.page, "Mahnung ausgeben")).to_be_visible()


@then(parsers.parse('the draft is addressed to "{names}" and demands {total} for January and February only'))
@browser_step
async def draft_is_addressed(browser_world, names, total):
    page, world = browser_world.page, browser_world.world
    notice = world.data["notice"]
    assert (notice["unit_id"], notice["owner_profile_id"], notice["addressee"], notice["status"]) == (
        world.data["unit_form"]["unit"], None, names, "draft"), notice
    await browser_world.row("Empfänger", f"Eigentümer: {names}")
    await browser_world.row("Hauptforderung (Rückstand)", total)
    await months_of(page, (1, 2))
    await capture(page, "after-draft")


@then(parsers.parse('the list shows the notice under "{names}" as issued at level {level:d}'))
@browser_step
async def list_shows_notice(browser_world, names, level):
    page = browser_world.page
    await browser_world.visit("/mahnungen")
    row = page.get_by_role("row").filter(has=page.get_by_role("cell", name=names, exact=True))
    await expect(row).to_have_count(1)
    for text in ("Eigentümer", "Ausgestellt", f"Stufe {level}", "80,00 €"):
        await expect(row).to_contain_text(text)
    await capture(page, "after-list")


@then(parsers.parse('the letter of the issued notice names "{names}" and demands {total}'))
def letter_names_owners(world, names, total):
    letter, text = letter_of(world, world.data["notice"]["id"])
    with letter:
        assert names in text and total.replace(" €", "") in text, text
        capture_letter(letter, "after-pdf", world.data["unit_form"]["width"])


@given(parsers.parse('Carla Brandt lives at "{street}, {zip_code} {city}" and Bernd Brandt at "Dachweg 1, 10115 Berlin"'))
def carla_lives_elsewhere(world, street, zip_code, city):
    data = world.data["unit_weg"]
    moved = world.act("PUT", f"/api/persons/{data['owners']['Carla']['person_id']}",
                      json={"street": street, "zip_code": zip_code, "city": city})
    assert moved.status_code == 200, world.describe_response()


@when("the manager creates the notice of the owners at different addresses in the form")
@browser_step
async def create_for_different_addresses(browser_world):
    page, world = browser_world.page, browser_world.world
    if os.environ.get("VERWALINO_CAPTURE_STATE") == "before":
        # The state before #1134: the notice is refused, the sentence stands above the form.
        await button(page, "Entwurf anlegen").click()
        await expect(page.get_by_role("alert")).to_contain_text("haben verschiedene Anschriften")
        await capture(page, "before-refusal")
        raise AssertionError("A notice for owners at different postal addresses is refused (the state before #1134)")
    world.data["notice"] = await submit(browser_world, "Entwurf anlegen", "/api/dunning/owner")
    await expect(button(page, "Mahnung ausgeben")).to_be_visible()


@then(parsers.parse(
    'the letter of the issued notice has two copies, each a level {level:d} reminder of {total} naming "{names}": '
    'one to "{first}" and one to "{second}"'))
def letter_has_two_copies(world, level, total, names, first, second):
    notice = world.data["notice"]
    answer = world.act("GET", f"/api/dunning/{notice['id']}/pdf")
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("application/pdf"), world.describe_response()
    with pdfplumber.open(io.BytesIO(answer.content)) as letter:
        copies = [" ".join((page.extract_text() or "").split()) for page in letter.pages]
        assert len(copies) == 2, copies
        for copy, address, other in zip(copies, (first, second), (second, first)):
            assert address in copy and other not in copy, copy
            assert f"Sehr geehrte/r {names}," in copy and f"Mahnstufe {level} (Zahlungserinnerung)" in copy, copy
            assert f"Gesamtbetrag {total.replace('€', 'EUR')}" in copy, copy
        if "unit_form" in world.data:
            for index in (0, 1):
                capture_letter(letter, f"after-addresses-pdf-{index + 1}", world.data["unit_form"]["width"], index)


def insert_legacy_notices(world, seed_data):
    """A draft and an issued notice of the time before the unit decision, as `test_dunning_unit.legacy_notice` writes them.

    Each names Carla Brandt alone and demands her former share of unit 2's January and February, 20,00 EUR each: the
    items carry the property, as every owner notice of that time did, and the issued one holds no frozen names.
    """
    from tests.conftest import MIGRATOR_SYNC_URL
    import psycopg2
    data = world.data["unit_weg"]
    items = [{"payment_type": "HAUSGELD_VORSCHUSS", "period_year": 2026, "period_month": month, "soll": "20.00", "ist": "0.00",
              "open_amount": "20.00", "due_date": due, "_dunning_property_id": data["property"]}
             for month, due in ((1, "2026-01-02"), (2, "2026-02-02"))]
    notices = {}
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        for status in ("draft", "issued"):
            issued = status == "issued"
            notices[status] = str(uuid.uuid4())
            cursor.execute(
                "INSERT INTO dunning_notice(id,organization_id,owner_profile_id,level,issue_date,due_date,principal_amount,"
                "fee_amount,total_amount,included_items,status" + (",issued_at,issued_by" if issued else "") + ") "
                "VALUES (%s,%s,%s,1,'2026-04-15','2026-04-29',40,0,40,%s::jsonb,%s" + (",now(),%s" if issued else "") + ")",
                (notices[status], str(seed_data["org_a_id"]), data["owners"]["Carla"]["id"], json.dumps(items), status,
                 *((str(seed_data["user_a_admin_id"]),) if issued else ())))
    world.data["legacy"] = notices


@given("a draft and an issued notice that name Carla Brandt alone and demand 20.00 euros each for January and February 2026 of unit 2")
def legacy_notices(world, seed_data):
    if target_url():
        pytest.skip("Writes the notices of the time before the unit decision with the migrator of the local disposable database.")
    insert_legacy_notices(world, seed_data)


@when(parsers.parse("the manager opens the draft that names Carla Brandt alone at {width:d} px"))
@browser_step
async def open_legacy_draft(browser_world, width):
    page, world = browser_world.page, browser_world.world
    world.data["unit_form"] = {"width": width}
    await page.set_viewport_size({"width": width, "height": 900})
    await browser_world.visit(f"/mahnungen/{world.data['legacy']['draft']}")
    await expect(button(page, "Mahnung ausgeben")).to_be_visible()


@then(parsers.parse('the draft is read under "{names}" and demands {total} for January and February only'))
@browser_step
async def legacy_draft_is_read(browser_world, names, total):
    page = browser_world.page
    await browser_world.row("Empfänger", f"Eigentümer: {names}")
    await browser_world.row("Hauptforderung (Rückstand)", total)
    await months_of(page, (1, 2))
    await capture(page, "before-draft")


@then(parsers.parse("the letter of the issued notice that names Carla Brandt alone names no other owner and demands {total}"))
def legacy_letter(world, total):
    letter, text = letter_of(world, world.data["legacy"]["issued"])
    with letter:
        assert "Carla Brandt" in text and "Bernd" not in text and total.replace(" €", "") in text, text
        capture_letter(letter, "before-pdf", world.data["unit_form"]["width"])
