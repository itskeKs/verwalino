"""Real upload/review/publication with the existing fake-provider worker seam."""
import json
import re
import uuid
from pathlib import Path
from playwright.async_api import expect
from pytest_bdd import given, parsers, when, then

from tests.bdd.steps.browser_common import native
from tests.bdd.steps.browser_setup import create
from tests.declaration_fixtures import DeclarationProcessingGate
from tests.offline_declaration_import import fictional_provider, process_queued_imports  # noqa: F401

ROOT = Path(__file__).resolve().parents[4]


# The journey's two choices; the offline worker must find them in the saved settings, not here.
READING_MODEL, EXTRACTION_MODEL = 'gpt-5.4-mini', 'gpt-5.6-luna'
PROVIDER_MODELS = [{'id': model, 'evaluated': False, 'price_known': True} for model in (EXTRACTION_MODEL, READING_MODEL, 'gpt-5.4-nano')]
DESKTOP, PHONE = {'width': 1440, 'height': 1000}, {'width': 360, 'height': 800}


async def _fits_the_width(page):
    assert not await page.evaluate('document.documentElement.scrollWidth > document.documentElement.clientWidth'), 'horizontal scrolling'


def _proposed(card, label):
    """The value of one row of a card's proposal. The passages among the card's sources can quote the same words."""
    return card.locator(f"dl.declaration-rule-details dt:text-is('{label}') + dd")


@given("the organization enables declaration import with its synthetic AI key")
def declaration_settings(world):
    # By the API: the scenarios that only need an enabled import do not exercise the settings screen.
    org = world.act('GET', '/api/organizations/me').json()['id']
    world.data['declaration_org'] = org
    response = world.act('PUT', f'/api/organizations/{org}/ai-settings', json={
        'api_key':'synthetic-journey-key', 'model':EXTRACTION_MODEL, 'document_model':READING_MODEL, 'import_enabled':True,
        'confirmation':True,
    })
    assert response.status_code == 200, world.describe_response()


@when("the administrator chooses different models for reading documents and extracting information in the settings")
def choose_declaration_models(browser_world):
    b = browser_world
    b.world.data['declaration_org'] = b.world.act('GET', '/api/organizations/me').json()['id']
    async def run():
        async def provider_models(route):
            await route.fulfill(status=200, content_type='application/json', body=json.dumps({'models': PROVIDER_MODELS}))
        # The model list is the provider's answer: there is no provider in this journey.
        await b.page.route('**/ai-settings/models', provider_models)
        await b.visit('/einstellungen')
        await b.page.get_by_label('API-Schlüssel', exact=True).fill('synthetic-journey-key')
        await b.page.get_by_label(re.compile('Wir haben den Anbieter selbst gewählt')).check()
        await b.page.get_by_role('button', name='Modelle laden', exact=True).click()
        await b.select('Dokumente einlesen', READING_MODEL)
        await b.select('Informationen extrahieren', EXTRACTION_MODEL)
        # The label also names the inbox and, where the installation processes them, invoices; the local stack does not.
        await b.page.get_by_label(re.compile('^Teilungserklärungen importieren')).check()
        async with b.page.expect_response(lambda r: r.request.method == 'PUT' and r.url.endswith('/ai-settings')) as saved:
            await b.page.get_by_role('button', name='KI-Einstellungen speichern', exact=True).click()
        assert (await saved.value).status == 200, await (await saved.value).text()
        await expect(b.page.get_by_text('KI-Einstellungen gespeichert.')).to_be_visible()
    b.run(run())


@then("the settings show both choices after a reload")
def declaration_models_after_reload(browser_world):
    b = browser_world
    saved = b.world.act('GET', f"/api/organizations/{b.world.data['declaration_org']}/ai-settings").json()
    assert (saved['document_model'], saved['model']) == (READING_MODEL, EXTRACTION_MODEL)
    async def run():
        for viewport in (DESKTOP, PHONE):
            await b.page.set_viewport_size(viewport)
            await b.page.reload()
            await expect(await native(b.page.get_by_label('Dokumente einlesen', exact=True))).to_have_value(READING_MODEL)
            await expect(await native(b.page.get_by_label('Informationen extrahieren', exact=True))).to_have_value(EXTRACTION_MODEL)
            await _fits_the_width(b.page)
        await b.page.set_viewport_size(DESKTOP)
    b.run(run())


@given("WEG Lindenallee 12 exists without a confirmed MEA scale")
def existing_lindenallee(world):
    prop = create(world, "/api/properties", {
        "name": "WEG Lindenallee 12", "management_type": "WEG", "street": "Lindenallee 12",
        "zip_code": "01234", "city": "Musterstadt",
    })
    assert (prop["mea_scale_status"], prop["mea_denominator"]) == ("LEGACY_UNCONFIRMED", None)
    world.data["declaration_target"] = prop["id"]


@when("the manager uploads the fictional Lindenallee declaration for that property")
@when("the manager uploads the fictional Lindenallee declaration in the browser")
def upload_declaration(browser_world):
    b = browser_world
    async def run():
        target = b.world.data.get("declaration_target")
        await b.visit(f"/objekte/{target}" if target else "/objekte")
        await b.page.get_by_role('link', name=re.compile('Teilungserklärung')).click()
        await expect(b.page.get_by_label('PDF-Dateien auswählen')).to_be_enabled()
        await b.page.get_by_label('PDF-Dateien auswählen').set_input_files(str(ROOT / 'docs/acceptance/data/teilungserklaerung-lindenallee-12.pdf'))
        async with b.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/documents')) as uploaded:
            await b.page.get_by_role('button',name='Ausgewählte PDFs hochladen',exact=True).click()
        result = await uploaded.value
        assert result.status == 201, await result.text()
        async with b.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/start')) as started:
            await b.page.get_by_role('button',name='Import starten',exact=True).click()
        result = await started.value
        assert result.status == 200, await result.text()
        data = await result.json()
        b.world.data['declaration_import'] = data['id']
    b.run(run())


@when("the offline worker processes the scan with a passage missing from the cited page")
def extract_without_passage(world, browser_storage):
    extract_declaration(world, browser_storage, core_answer="passage-not-on-page")


@when("the offline worker finishes processing the slow scan on its first attempt")
@when(parsers.parse('the offline worker processes the scan with core answer "{core_answer}"'))
def extract_declaration(world, browser_storage, core_answer=None):
    from sqlalchemy import select
    from app.core.db import get_worker_tenant_session
    from app.core.storage import LocalFsDocumentStore
    from app.models.declaration_import import DeclarationExtractionRun
    import_id = world.data['declaration_import']
    organization_id = uuid.UUID(world.data['declaration_org'])

    async def run():
        gate = DeclarationProcessingGate()
        # The same function the user check runs by hand; the scan has no text layer, so its page is read slowly.
        processed = await process_queued_imports(
            organization_id, store=LocalFsDocumentStore(browser_storage), gate=gate, core_answer=core_answer,
        )
        assert gate.released_in_time, 'the lease was not renewed while the page was being read'
        assert [result.code for result in processed.results] == ['PROCESSED', 'IDLE']
        world.data['offline_run'] = processed
        async with get_worker_tenant_session(organization_id) as session:
            runs = await session.scalars(select(DeclarationExtractionRun.status).where(
                DeclarationExtractionRun.import_id == uuid.UUID(import_id),
            ))
            assert runs.all() == ['SUCCEEDED']

    world.run(run())
    state = world.act('GET', f'/api/declaration-imports/{import_id}')
    assert state.json()['status']=='NEEDS_REVIEW', state.text


@then("page reading used only the chosen reading model and extraction only the chosen extraction model")
def models_used_per_stage(world):
    processed = world.data['offline_run']
    (records,) = processed.imports
    document_id = world.act('GET', f"/api/declaration-imports/{world.data['declaration_import']}/documents").json()[0]['id']
    # The models come from the saved settings, which the browser step saved; the scan has one page.
    assert (records.reading_model, records.extraction_model) == (READING_MODEL, EXTRACTION_MODEL)
    assert [(read.model, read.document_key, read.pdf_page) for read in records.reads] == [(READING_MODEL, document_id, 1)]
    assert {model for _method, model, _pages in records.calls} == {EXTRACTION_MODEL}
    assert {method for method, _model, _pages in records.calls} >= {'inventory', 'extract_core', 'extract_rules', 'reconcile'}
    # Extraction reads the transcript of that page: it is the only page any call names.
    assert {pages for _method, _model, pages in records.calls if pages} == {((document_id, 1),)}
    run = world.act('GET', f"/api/declaration-imports/{world.data['declaration_import']}").json()['runs'][0]
    assert [(stage['stage'], stage['model']) for stage in run['stages']] == [('READING', READING_MODEL), ('EXTRACTION', EXTRACTION_MODEL)]


@then("the import shows the consumption of both stages")
def declaration_cost_view(browser_world):
    b = browser_world
    async def run():
        await expect(b.page.get_by_role('heading', name='Teilungserklärung prüfen', exact=True)).to_be_visible(timeout=30_000)
        view = b.page.get_by_role('region', name='Verbrauch je Importlauf', exact=True)
        for viewport in (DESKTOP, PHONE):
            await b.page.set_viewport_size(viewport)
            for stage, model in (('Dokumente einlesen', READING_MODEL), ('Informationen extrahieren', EXTRACTION_MODEL)):
                block = view.get_by_role('group', name=stage, exact=True)
                await expect(block).to_contain_text(model)
                await expect(block).to_contain_text('Eingabetoken')
                await expect(block).to_contain_text('Geschätzte Kosten')
            await expect(view.get_by_role('group', name='Gesamt', exact=True)).to_contain_text('Laufzeit')
            await _fits_the_width(b.page)
        await b.page.set_viewport_size(DESKTOP)
    b.run(run())


@then(parsers.parse('the review shows "{notice}" in full above the budget at 1280 and 360 pixels'))
def missing_shares(browser_world, notice):
    b = browser_world

    async def run():
        hints = b.page.get_by_role("region", name="Hinweise zum Import", exact=True)
        line = hints.get_by_role("listitem").filter(has_text=notice)
        budget = b.page.get_by_role("region", name="Verbrauch je Importlauf", exact=True)
        for width in (1280, 360):
            await b.page.set_viewport_size({"width": width, "height": 800})
            await expect(line).to_be_in_viewport(ratio=1, timeout=30_000)
            await expect(budget).to_be_visible()
            assert (await line.bounding_box())["y"] < (await budget.bounding_box())["y"]
            assert await line.evaluate("""el => {
                const main = el.closest('main');
                return el.scrollWidth <= el.clientWidth && main.scrollWidth <= main.clientWidth + 1;
            }""")
            await _fits_the_width(b.page)

    b.run(run())


@then("the review shows the three units with their locations, kinds and shares and no missing-units notice")
def complete_units(browser_world):
    b = browser_world

    async def run():
        for title, kind, share in [
            ("Einheit 1 · Erdgeschoss", "Wohnung", "450 / 1.000"),
            ("Einheit 2 · Obergeschoss", "Wohnung", "450 / 1.000"),
            ("Einheit G1 · Garage / Hof", "Stellplatz", "100 / 1.000"),
        ]:
            heading = b.page.get_by_role("heading", name=title, exact=True)
            card = b.page.locator("article.declaration-candidate", has=heading)
            await expect(card).to_have_count(1, timeout=30_000)
            for label, value in (("Nutzungsart", kind), ("Miteigentumsanteil", share)):
                await expect(_proposed(card, label)).to_have_text(value)
                await expect(_proposed(card, label)).to_be_visible()
        await expect(b.page.get_by_text(re.compile("Es fehlen Einheiten|Es wurden keine Einheiten erkannt"))).to_have_count(0)

    b.run(run())


@then("apartment 2 has one location with both passages and no conflict")
def equivalent_locations(browser_world):
    b = browser_world

    async def run():
        heading = b.page.get_by_role("heading", name="Einheit 2 · Obergeschoss", exact=True)
        card = b.page.locator("article.declaration-candidate", has=heading)
        await expect(_proposed(card, "Lage")).to_have_text("Obergeschoss")
        sources = card.get_by_role("region", name="Belege")
        # The stand-in answer cites one passage of the page for each spelling; each stands once among the sources.
        for quote in ("Obergeschoss", "2 Wohnung / Obergeschoß"):
            await expect(sources.get_by_text(quote, exact=True)).to_be_visible()
        await expect(card.locator(".declaration-issues")).to_have_count(0)

    b.run(run())


async def _expect_approval_ready(page, import_id):
    prepare = page.get_by_role('button', name='Übernahme vorbereiten', exact=True)
    try:
        await expect(prepare).to_be_enabled()
    except AssertionError as error:
        # This journey uses a fictional scan and the offline provider. Keep the
        # failure note to approval state, never the complete preview or source.
        state = {}
        try:
            response = await page.request.get(f'/api/declaration-imports/{import_id}/approval-preview', timeout=5_000)
            state['preview_status'] = response.status
            if response.status == 200:
                preview = await response.json()
                state.update(
                    draft_revision=preview['draft_revision'],
                    can_approve=preview['can_approve'],
                    pending_count=len(preview['pending_candidate_ids']),
                    blocker_codes=sorted({issue['code'] for issue in preview['issues'] if issue['severity'] == 'BLOCKER'}),
                    issues=sorted([{'code': issue['code'], 'severity': issue['severity']} for issue in preview['issues']],
                                  key=lambda issue: (issue['severity'], issue['code'])),
                )
        except Exception as diagnostic_error:
            state['preview_error'] = type(diagnostic_error).__name__
        try:
            response = await page.request.get(f'/api/declaration-imports/{import_id}/candidates', timeout=5_000)
            state['candidates_status'] = response.status
            if response.status == 200:
                candidates = await response.json()
                state['accepted_critical_evidence_counts'] = sorted(
                    len(candidate['evidence']) for candidate in candidates
                    if candidate['review_status'] in {'ACCEPTED', 'CORRECTED'} and candidate['risk_class'] == 'CRITICAL'
                )
        except Exception as diagnostic_error:
            state['candidates_error'] = type(diagnostic_error).__name__
        try:
            state['visible_pending_count'] = await page.locator('[aria-label="Prüfstatus: Offen"]:visible').count()
            state['review_errors'] = await page.locator('.declaration-review-page [role="alert"]:visible').all_text_contents()
        except Exception as diagnostic_error:
            state['visible_review_error'] = type(diagnostic_error).__name__
        error.add_note('Declaration approval state: ' + json.dumps(state, ensure_ascii=False, sort_keys=True))
        raise
    return prepare


@then("the approval names apartment 2 and its heading leads to the right card")
def cited_apartment(browser_world):
    b = browser_world

    async def run():
        title = "Einheit 2 · Obergeschoss"
        await expect(b.page.get_by_role("heading", name="Teilungserklärung prüfen", exact=True)).to_be_visible(timeout=30_000)
        approval = b.page.get_by_role("region", name="Übernahme", exact=True)
        heading = b.page.get_by_role("heading", name=title, exact=True)
        line = approval.get_by_role("listitem")
        await expect(line).to_have_text(f"{title}: Das belegte Zitat wurde auf der angegebenen Seite nicht gefunden.")
        await expect(approval.get_by_role("button", name="Übernahme vorbereiten")).to_be_disabled()
        for width, action in [(1280, "Enter"), (360, "Space")]:
            await b.page.set_viewport_size({"width": width, "height": 800})
            await line.get_by_role("button", name=title, exact=True).focus()
            await b.page.keyboard.press(action)
            await expect(heading).to_be_focused()
            await expect(heading).to_be_in_viewport(ratio=1)
            assert await heading.evaluate("""el => {
                const box = el.getBoundingClientRect();
                const main = el.closest('main');
                return box.top >= main.getBoundingClientRect().top && main.scrollWidth <= main.clientWidth + 1;
            }""")
            await _fits_the_width(b.page)
        card = b.page.locator("article.declaration-candidate", has=heading)
        await expect(card).to_contain_text("Bitte vergleichen Sie den Wert mit der Seite")

    b.run(run())


@then("the approval asks for confirmation of the MEA denominator")
def pending_scale(browser_world):
    b = browser_world

    async def run():
        await expect(b.page.get_by_role("heading", name="Teilungserklärung prüfen", exact=True)).to_be_visible(timeout=30_000)
        approval = b.page.get_by_role("region", name="Übernahme", exact=True)
        await expect(approval.get_by_role("button", name="Übernahme vorbereiten")).to_be_disabled()
        line = approval.get_by_role("listitem").filter(has_text="MEA-Skala bestätigen")
        await expect(line.get_by_role("button", name="MEA-Nenner", exact=True)).to_be_visible()
        await expect(line).to_contain_text("Bitte akzeptieren oder korrigieren Sie den Vorschlag „MEA-Nenner“")
        await b.page.set_viewport_size({"width": 360, "height": 800})
        await _fits_the_width(b.page)

    b.run(run())


@then("the existing property has a confirmed MEA denominator of 1000")
def confirmed_scale(world):
    assert world.data["declaration_property"] == world.data["declaration_target"]
    result = world.act("GET", f"/api/properties/{world.data['declaration_target']}")
    assert result.status_code == 200, world.describe_response()
    prop = result.json()
    assert (prop["mea_scale_status"], prop["mea_denominator"]) == ("CONFIRMED", 1000)


@when("the manager reviews and confirms the declaration in the browser")
def review_declaration(browser_world):
    b = browser_world
    async def run():
        await expect(b.page.get_by_role('heading',name='Teilungserklärung prüfen',exact=True)).to_be_visible(timeout=20_000)
        pending = b.page.locator('article.declaration-candidate').filter(has=b.page.locator('[aria-label="Prüfstatus: Offen"]'))
        await expect(pending.first).to_be_visible()
        while await pending.count():
            count = await pending.count()
            await pending.first.get_by_role('button',name='Akzeptieren',exact=True).click()
            await expect(pending).to_have_count(count-1)
        prepare = await _expect_approval_ready(b.page, b.world.data['declaration_import'])
        await prepare.click()
        audience = b.page.get_by_label('Für mich Lesen, Bearbeiten, Freigeben und Exportieren vorbereiten')
        if b.world.data.get("declaration_target"):
            await expect(audience).to_have_count(0)
        else:
            await audience.check()
            await b.page.get_by_label('Begründung',exact=True).fill('Fiktive Teilungserklärung geprüft und für die Abnahme übernommen.')
        async with b.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/approve')) as approved:
            await b.page.get_by_role('button',name='Endgültig übernehmen',exact=True).click()
        result=await approved.value
        assert result.status==200, await result.text()
        b.world.data['declaration_property']=(await result.json())['property_id']
        await expect(b.page.get_by_role('heading',name='WEG Lindenallee 12',exact=True)).to_be_visible()
    b.run(run())


@then("the created property contains units 1, 2 and G1 with all 1000 shares")
def declaration_result(browser_world, tmp_path):
    b=browser_world
    response=b.world.act('GET',f"/api/units?property_id={b.world.data['declaration_property']}")
    assert response.status_code==200, b.world.describe_response()
    units=response.json()
    assert {u['number']: (u['location'], u['usage_type']) for u in units} == {
        '1': ('Erdgeschoss', 'WOHNUNG'), '2': ('Obergeschoss', 'WOHNUNG'), 'G1': ('Garage / Hof', 'STELLPLATZ'),
    }
    assert {u['number']:int(__import__('decimal').Decimal(u['mea'])) for u in units} == {'1':450,'2':450,'G1':100}
    assert sum(__import__('decimal').Decimal(u['mea']) for u in units)==1000
    async def run():
        for width in (1280,360):
            await b.page.set_viewport_size({'width':width,'height':1000})
            await expect(b.page.get_by_text('G1',exact=True).first).to_be_visible()
            await b.page.screenshot(path=str(tmp_path/f'declaration-property-{width}.png'),full_page=True)
    b.run(run())
