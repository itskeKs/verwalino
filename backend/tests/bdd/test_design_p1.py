"""Master data and declaration import design walk."""
import re
from pathlib import Path
from uuid import uuid4

from playwright.async_api import expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, button, choose, confirm_in_app, field, value_cell
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_rent import deposit_overview
from tests.bdd.steps.browser_setup import create

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p1.feature"))


@given("the rental unit and tenant are selected for the design walk")
def rental_records(world):
    world.data.update(unit=world.data["units"][0], person=str(world.data["people"][0].id))


@given("two documents are attached to the property, the unit and the person")
def attached_documents(world):
    """A list of one entry has no gap between entries to check; two entries per page put the gap under the design checks."""
    data = world.data
    pdf = b"%PDF-1.4\n% Synthetic document for the design walk\n%%EOF\n"
    for parent in ({}, {"unit_id": data["unit"]["id"]}, {"person_id": data["person"]}):
        for number in (1, 2):
            response = world.act("POST", "/api/attachments", data={"property_id": data["property"]["id"], **parent},
                                 files={"file": (f"Beleg-{number}.pdf", pdf + str(number).encode(), "application/pdf")})
            assert response.status_code == 201, world.describe_response()


@then("the master data rows remain visible while scrolling")
@browser_step
async def check_rows(browser_world):
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit(f"/personen/{data['person']}")
    await page.get_by_role("button", name="Löschung beantragen (Art. 17)").click()
    failures = await audit(page, "dialog footer rhythm touching overflow")
    assert not failures, failures
    await confirm_in_app(page, "Löschung beantragen", accept=False)
    await unobscured(page.get_by_role("rowheader", name="Vorname", exact=True))
    await browser_world.visit(f"/objekte/{data['property']['id']}/einheiten/{data['unit']['id']}")
    await unobscured(page.get_by_role("rowheader", name="Fläche", exact=True))
    await unobscured(value_cell(page, data["people"][0].name).first)
    await page.get_by_role("button", name="+ Mietvertrag", exact=True).click()
    # The form preselects the organization's first tenant, and a shared installation keeps the tenants of earlier runs.
    tenant = page.get_by_role("combobox", name="Mieter *", exact=True)
    await choose(tenant, label=data["people"][0].name)
    await expect(tenant).to_contain_text(data["people"][0].name)


@then("a refused unit save shows its reason in view above the buttons")
@browser_step
async def refused_unit_save(browser_world):
    """A refusal without a field stands in the form above its buttons, so the press that caused it shows it without scrolling."""
    page = browser_world.page
    reason = "Bitte bestätigen Sie die MEA-Skala des Objekts, bevor Sie MEA-Anteile speichern."

    async def refuse(route):
        await route.fulfill(status=409, json={"detail": reason})

    created = re.compile(r"/api/units$")
    await page.route(created, refuse)
    await browser_world.visit(f"/objekte/{browser_world.world.data['property']['id']}")
    await button(page, "+ Neue Einheit").click()
    await field(page, "Nummer *").fill("99")
    await button(page, "Speichern").click()
    await expect(page.get_by_role("alert").filter(has_text=reason)).to_be_in_viewport(ratio=1)
    await page.unroute(created)


@then("a second press and a taken unit number keep what they ask for in view")
@browser_step
async def asked_for_stays_in_view(browser_world):
    """The form stands above the table, so a second press on a row's button comes from below its first field, and a refused
    number from the buttons at its end."""
    page = browser_world.page
    data = browser_world.world.data
    await browser_world.visit(f"/objekte/{data['property']['id']}")
    row = page.get_by_role("row").filter(has=page.get_by_role("link", name=data["unit"]["number"], exact=True))
    edit = button(row, "Bearbeiten")
    number = field(page, "Nummer *")
    await edit.click()
    await edit.click()
    await expect(number).to_be_focused()
    await expect(number).to_be_in_viewport(ratio=1)
    await button(page, "Abbrechen").click()
    await button(page, "+ Neue Einheit").click()
    await number.fill(data["unit"]["number"])
    await button(page, "Speichern").click()
    await expect(page.get_by_role("alert")).to_be_in_viewport(ratio=1)
    await expect(number).to_be_focused()
    await expect(number).to_be_in_viewport(ratio=1)


@then("the boxes of the page choices share the left edge of the fields")
@browser_step
async def choices_hang(browser_world):
    page = browser_world.page

    async def same_edge(box, edge):
        await expect(box).to_be_visible()
        await expect(edge).to_be_visible()
        edges = [(await box.bounding_box())["x"], (await edge.bounding_box())["x"]]
        assert abs(edges[0] - edges[1]) <= 1, f"{page.url}: box at {edges[0]}, the edge of its card at {edges[1]}"

    await browser_world.visit("/objekte")
    await button(page, "+ Neues Objekt").click()
    await same_edge(page.get_by_role("checkbox", name="Datenbereich anlegen"), field(page, "Name *"))
    await browser_world.visit(f"/objekte/{browser_world.world.data['property']['id']}")
    await same_edge(page.get_by_role("checkbox", name="Archivierte anzeigen", exact=True),
                    page.get_by_role("heading", name="Dokumente", exact=True))


async def unobscured(cell):
    await expect(cell).to_be_visible()
    assert await cell.evaluate("""cell => {
        cell.scrollIntoView({block:'center', behavior:'instant'});
        const r = cell.getBoundingClientRect();
        return cell.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
    }""")


@then("the ready declaration summary passes the dialog checks")
@browser_step
async def check_summary(browser_world):
    page = browser_world.page
    pending = page.locator("article.declaration-candidate").filter(
        has=page.locator('[aria-label="Prüfstatus: Offen"]'))
    await expect(pending.first).to_be_visible()
    while await pending.count():
        count = await pending.count()
        await pending.first.get_by_role("button", name="Akzeptieren", exact=True).click()
        await expect(pending).to_have_count(count - 1)
    opener = page.get_by_role("button", name="Übernahme vorbereiten", exact=True)
    await opener.click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    failures = await audit(page, "dialog footer font colour radius height rhythm touching equal bounds overflow textsize codes decimals")
    assert not failures, failures
    await page.keyboard.press("Escape")
    await expect(opener).to_be_focused()


def long_text(kind, length, word=None):
    """Free text without a place to break (no space, no hyphen) as long as a careless entry gets; the kind says where it shows.

    With a `word` the text ends in a space and that ordinary long word: a cell then holds a string that may break and a word that must stay whole."""
    filler = kind + "ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 6
    text = f"{filler[:length - len(word) - 1]} {word}" if word else filler[:length]
    assert len(text) == length and length >= 40
    return text


# One long value for every kind of free text of the master data pages. A limit of the field caps it: a unit number holds 50
# characters, the reading period of a meter 50, the notes of a vendor 1000.
LONG = {
    "property": long_text("OBJEKT", 95), "street": long_text("STRASSE", 60), "city": long_text("STADT", 60, "Schwarzenberger"),
    "unit": long_text("WOHNUNG", 50), "location": long_text("LAGE", 80), "part": long_text("GEBAEUDETEIL", 70, "Wohngebäudeversicherungsprämie"),
    "tenant": long_text("MIETER", 80, "Schwarzenberger"), "company": long_text("FIRMA", 90, "Mietkautionskonto"), "phone": long_text("TELEFON", 40),
    "email": long_text("mieter", 60) + "@" + long_text("beispiel", 40).lower() + ".invalid", "bank": long_text("BANK", 80),
    "notes": long_text("NOTIZ", 100), "mandate": long_text("MANDAT", 90, "Instandhaltungsrücklage"),
    "title": long_text("UNTERLAGE", 80), "file": long_text("DATEI", 66) + ".pdf", "meter": long_text("ZAEHLER", 90), "meter place": long_text("KELLER", 80),
    "period": long_text("ABLESUNG", 50),
}


@given("the records of the master data pages carry long unbreakable texts")
def long_records(world):
    """The property, its unit, the tenant, a vendor note, the mandate with a document, attachments and a meter of every list and detail
    page of the master data: `tablefit`, `bounds` and `words` measure them at 1280, 1024 and 360 px."""
    data = world.data
    property_id, unit_id, person_id = data["property"]["id"], data["unit"]["id"], str(data["people"][0].id)

    def change(method, path, body):
        response = world.act(method, path, json=body)
        assert response.status_code == 200, world.describe_response()

    change("PUT", f"/api/properties/{property_id}", {"name": LONG["property"], "street": LONG["street"], "city": LONG["city"]})
    change("PUT", f"/api/units/{unit_id}", {"number": LONG["unit"], "location": LONG["location"], "building_part": LONG["part"]})
    change("PUT", f"/api/persons/{person_id}", {
        "last_name": LONG["tenant"], "first_name": LONG["street"][:40], "company_name": LONG["company"], "email": LONG["email"],
        "phone": LONG["phone"], "street": LONG["street"], "city": LONG["city"], "bank_name": LONG["bank"], "iban": "DE89370400440532013000"})
    create(world, "/api/vendors", {"person_id": person_id, "notes": LONG["notes"]})
    change("PATCH", f"/api/mandates/{data['mandate']['id']}", {"label": LONG["mandate"]})
    pdf = b"%PDF-1.4\n% Synthetic document for the design walk\n%%EOF\n"
    # The rental scope replaced the scope of the mandate in the records; a document of the mandate belongs to the scope of the mandate.
    scope = world.act("GET", "/api/accounting-scopes/page", params={"management_mandate_id": data["mandate"]["id"]}).json()["items"][0]
    user = world.look(world.actor, "/api/auth/session").json()["user_id"]
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {"user_id": user, "capabilities": ["read", "prepare"],
                                                                 "reason": "Synthetic design walk"}, keyed=True)
    response = world.act("POST", f"/api/mandates/{data['mandate']['id']}/documents", data={
        "doc_type": "SONSTIGES", "title": LONG["title"], "accounting_scope_id": scope["id"], "scope_reason": "Synthetic design walk"},
        files={"file": (LONG["file"], pdf, "application/pdf")})
    assert response.status_code == 201, world.describe_response()
    for parent in ({}, {"unit_id": unit_id}, {"person_id": person_id}):
        response = world.act("POST", "/api/attachments", data={"property_id": property_id, "title": LONG["title"], **parent},
                             files={"file": (LONG["file"], pdf + b"1", "application/pdf")})
        assert response.status_code == 201, world.describe_response()
    for parent in ({}, {"unit_id": unit_id}):
        meter = create(world, "/api/meters", {"property_id": property_id, "meter_number": LONG["meter"], "meter_type": "KALTWASSER",
                                              "location": LONG["meter place"], **parent})
        create(world, f"/api/meters/{meter['id']}/readings", {"reading_date": "2026-01-01", "value": "12.5", "period": LONG["period"]})


@then(parsers.parse('the long texts of the master data pages pass the design checks "{names}"'))
@browser_step
async def long_texts_fit(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    failures = []

    async def check(where, ready):
        await expect(ready).to_be_visible()
        await page.wait_for_load_state("networkidle")
        failures.extend(f"{where}: {item}" for item in await audit(page, names))

    await browser_world.visit("/objekte")
    await check("/objekte", page.locator(".app-main td a", has_text=LONG["property"]).first)
    await browser_world.visit(f"/objekte/{data['property']['id']}")
    await check("/objekte/:propertyId", page.locator(".app-main td", has_text=LONG["location"]).first)
    await browser_world.visit(f"/objekte/{data['property']['id']}/einheiten/{data['unit']['id']}")
    await check("/objekte/:propertyId/einheiten/:unitId", page.locator(".app-main td", has_text=LONG["meter"]).first)
    await page.get_by_role("button", name="Verlauf anzeigen").first.click()
    await check("/objekte/:propertyId/einheiten/:unitId (Verlauf)", page.locator(".app-main td", has_text=LONG["period"]).first)
    await browser_world.visit("/personen")
    await check("/personen", page.locator(".app-main td", has_text=LONG["company"]).first)
    await browser_world.visit(f"/personen/{data['person']}")
    await check("/personen/:personId", page.locator(".app-main td", has_text=LONG["notes"]).first)
    await browser_world.visit("/mandate")
    await check("/mandate", page.locator(".app-main td", has_text=LONG["mandate"]).first)
    await browser_world.visit(f"/mandate/{data['mandate']['id']}")
    await check("/mandate/:mandateId", page.locator(".app-main td", has_text=LONG["title"]).first)
    await deposit_overview(browser_world)
    await check("/kautionen", page.locator(".app-main td", has_text=LONG["property"]).first)
    assert not failures, "\n".join(failures)


@given("the document of the draft carries a long title")
def long_document_title(world):
    data = world.data
    response = world.act("PATCH", f"/api/declaration-imports/{data['source_draft']['id']}/documents/{data['source_document']['id']}",
                         json={"title": LONG["title"]})
    assert response.status_code == 200, world.describe_response()


def long_issue(candidate_id, severity):
    return {"id": str(uuid4()), "code": "design", "severity": severity, "message": long_text("HINWEIS", 90), "resolution_status": "OPEN",
            "candidate_id": candidate_id}


def long_candidate(document_id, kind, proposed):
    """A proposal as the review page gets it, its source quote and its hint carrying the long texts."""
    identifier = str(uuid4())
    return {"id": identifier, "stable_key": identifier, "candidate_type": kind, "subject_key": identifier, "field_key": None, "operation": "CREATE",
            "previous_value_json": None, "proposed_value_json": proposed, "corrected_value_json": None, "confidence": "0.90",
            "risk_class": "LOW", "requires_individual_review": True, "review_status": "PENDING",
            "review_comment": None,
            "evidence": [{"id": str(uuid4()), "document_id": document_id, "field_path": None, "pdf_page": 3, "printed_page": None,
                          "section_ref": None, "quote": LONG["notes"]}],
            "issues": [long_issue(identifier, "WARNING")]}


def long_rule(document_id):
    source = {"id": str(uuid4()), "document_id": document_id, "document_title": LONG["title"], "pdf_page": 3, "printed_page": "12",
              "section": LONG["location"], "quote": LONG["notes"]}
    return {"id": str(uuid4()), "kind": "RULE", "topic": "COST_ALLOCATION", "title": LONG["mandate"], "summary": LONG["notes"],
            "status": "EFFECTIVE", "scope": {"additional_scope": [LONG["part"]]}, "effect": {"allocation_formula": LONG["file"]},
            "sources": [source], "score": 1, "relations": []}


@then(parsers.parse('the long texts of the declaration pages pass the design checks "{names}"'))
@browser_step
async def long_declaration_texts_fit(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    import_id, document_id, property_id = data["source_draft"]["id"], data["source_document"]["id"], data["source_property"]["id"]
    failures = []

    async def check(where, ready, settle=True):
        await expect(ready).to_be_visible()
        # The dialog of a source holds the page of the original in a frame that never lets the network rest.
        await (page.wait_for_load_state("networkidle") if settle else page.wait_for_timeout(500))
        failures.extend(f"{where}: {item}" for item in await audit(page, names))

    # The import page: the title of the uploaded document and its status line.
    await browser_world.visit(f"/teilungserklaerung/import/{import_id}")
    await check("/teilungserklaerung/import/:importId", page.locator("article.declaration-document-item").first)

    # The review: proposals of three kinds whose texts have no place to break, a hint of the import and the blocking hints.
    candidates = [
        long_candidate(document_id, "UNIT_CREATE", {"number": LONG["unit"], "location": LONG["location"], "building_part": LONG["part"]}),
        long_candidate(document_id, "PROPERTY_FIELD", {"field": "name", "value": LONG["property"]}),
        long_candidate(document_id, "RULE", {"title": LONG["mandate"], "summary": LONG["notes"], "effect": {"allocation_formula": LONG["file"]}}),
    ]
    preview = {"import_id": import_id, "draft_revision": 1, "can_approve": False, "import_mode": "EXISTING_PROPERTY",
               "pending_candidate_ids": [], "issues": [long_issue(None, "BLOCKER"), long_issue(None, "WARNING")]}
    await page.route(re.compile(rf"/api/declaration-imports/{import_id}/candidates$"), lambda route: route.fulfill(json=candidates))
    await page.route(re.compile(rf"/api/declaration-imports/{import_id}/approval-preview$"), lambda route: route.fulfill(json=preview))
    await browser_world.visit(f"/teilungserklaerung/import/{import_id}/review")
    await check("/teilungserklaerung/import/:importId/review", page.locator("article.declaration-candidate").first)

    # The knowledge of the property: the document, a rule with its sources, the hits of a search and the source dialog.
    rule = long_rule(document_id)
    overview = {"property_id": property_id, "document_relations": [], "rules_by_topic": {"COST_ALLOCATION": [rule]}, "open_rule_topics": [],
                "documents": [{"id": document_id, "doc_type": "DECLARATION", "title": LONG["title"], "document_date": "2026-01-01",
                               "deed_reference": LONG["bank"], "page_count": 5, "archived_at": None}]}
    hits = {"property_id": property_id, "normalized_query": "heizkosten", "limit": 20, "include_history": False, "hits": [rule]}
    await page.route(re.compile(rf"/api/properties/{property_id}/knowledge(\?.*)?$"), lambda route: route.fulfill(json=overview))
    await page.route(re.compile(rf"/api/properties/{property_id}/knowledge/search\?.*"), lambda route: route.fulfill(json=hits))
    await browser_world.visit(f"/objekte/{property_id}/wissen")
    await check("/objekte/:propertyId/wissen", page.locator(".knowledge-rule").first)
    await page.get_by_label("Gebäudewissen durchsuchen").fill("Heizkosten")
    await check("/objekte/:propertyId/wissen (Suche)", page.locator(".knowledge-hit-list li").first)
    await page.locator(".knowledge-hit-list li").first.get_by_role("button").first.click()
    await check("/objekte/:propertyId/wissen (Quelle)", page.get_by_role("dialog").first, settle=False)
    assert not failures, "\n".join(failures)


@given("the owners of the WEG carry long names")
def long_owner_names(world):
    """The ownership table of a unit shows the name of every owner, the current one and the previous one; the page of a person shows the units
    the person owns, each with the name of its property beside the dates."""
    weg = world.data["weg"]
    response = world.act("PUT", f"/api/properties/{weg['property']}", json={"name": LONG["property"]})
    assert response.status_code == 200, world.describe_response()
    profiles = {profile["id"]: profile["person_id"] for profile in world.act("GET", "/api/owner-profiles").json()}
    for key, kind in (("owner_a", "tenant"), ("owner_b", "company")):
        person = world.act("GET", f"/api/persons/{profiles[str(weg[key])]}").json()
        response = world.act("PUT", f"/api/persons/{person['id']}", json={**person, "first_name": LONG["street"][:40], "last_name": LONG[kind]})
        assert response.status_code == 200, world.describe_response()
        world.data[f"{key}_person"] = person["id"]


@then(parsers.parse('the long texts of the ownership page pass the design checks "{names}"'))
@browser_step
async def long_owner_texts_fit(browser_world, names):
    page = browser_world.page
    data = browser_world.world.data
    weg = data["weg"]
    failures = []
    for path, text in ((f"/objekte/{weg['property']}/einheiten/{weg['u1']}", LONG["company"]), (f"/personen/{data['owner_b_person']}", LONG["property"])):
        await browser_world.visit(path)
        await expect(page.locator(".app-main td", has_text=text).first).to_be_visible()
        await page.wait_for_load_state("networkidle")
        failures.extend(f"{path}: {item}" for item in await audit(page, names))
    assert not failures, "\n".join(failures)
