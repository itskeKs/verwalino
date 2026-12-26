"""Settings, users, permissions, data domains, source pages and the public sign-in pages: the design walk of group P6."""
import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from uuid import uuid4

from playwright.async_api import Error as PlaywrightError, expect
from pytest_bdd import given, parsers, scenarios, then

from tests.bdd.steps.browser_common import browser_step, button, sign_in_context
from tests.bdd.steps.browser_design_audit import audit
from tests.bdd.steps.browser_setup import create

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/p6.feature"))

CLERK_PASSWORD = "p6-design-walk-pass"


def long_word(stem, length=76, letter="x"):
    """A value of `length` characters without a space or a hyphen: the browser has no place to break it."""
    return (stem + letter * length)[:length]


def install_fake_mail(monkeypatch):
    """The mail server is a fake transport that the scenario installs itself: an invitation is accepted whether or not a Mailpit
    runs beside the suite (the browser job of CI starts none)."""
    from app.core.config import Settings, settings
    from tests.test_mail_service import FakeSMTP

    for name, field in Settings.model_fields.items():
        if name.startswith("smtp_") or name == "mail_allowlist":
            monkeypatch.setattr(settings, name, field.default)
    for name, value in (("smtp_host", "127.0.0.1"), ("smtp_port", 1025), ("smtp_from", "verwaltung@example.invalid"), ("smtp_security", "plain")):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(settings, "public_host", "design.example.test")
    FakeSMTP.messages, FakeSMTP.calls, FakeSMTP.error = [], [], None
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)


@given("the access records of the design walk carry long unbreakable texts")
def access_records(world, seed_data, request, monkeypatch):
    """Users and invitations with the longest name and address a careless entry gets, grants with a long reason (given, revoked and
    limited in time), and the saved AI settings with a model name that has no place to break."""
    from tests.bdd.steps.user_invitation import discard_invitation

    install_fake_mail(monkeypatch)
    data = world.data
    suffix = uuid4().hex[:8]
    colleague = create(world, "/api/users", {
        "email": f"{long_word('kollegin-', 52)}-{suffix}@{long_word('verwaltung', 40)}.example.test", "password": CLERK_PASSWORD,
        "display_name": long_word("Sachbearbeitung", 76), "role": "CLERK"})
    data["colleague"] = colleague
    invited = f"{long_word('eingeladen-', 52)}-{suffix}@{long_word('verwaltung', 40)}.example.test"
    request.addfinalizer(lambda: discard_invitation(invited))
    response = world.act("POST", "/api/users/invitations", json={"email": invited, "role": "READ_ONLY"})
    assert response.status_code == 201, world.describe_response()
    clerk, expires = str(seed_data["user_a_clerk_id"]), (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    scope = data["scope"]["id"]
    # One grant that was revoked, one that ends, and one without an end: the three states of the status column.
    revoked = create(world, f"/api/accounting-scopes/{scope}/grants", {
        "user_id": clerk, "capabilities": ["read"], "reason": long_word("Begruendung-widerrufen-", 76)}, keyed=True)
    assert world.act("POST", f"/api/accounting-scopes/{scope}/grants/{revoked['id']}/revoke").status_code == 204, world.describe_response()
    create(world, f"/api/accounting-scopes/{scope}/grants", {
        "user_id": clerk, "capabilities": ["read", "prepare", "confirm", "approve", "send", "export"],
        "reason": long_word("Begruendung-befristet-", 76), "expires_at": expires}, keyed=True)
    create(world, f"/api/accounting-scopes/{scope}/grants", {
        "user_id": colleague["id"], "capabilities": ["read"], "reason": long_word("Begruendung-unbefristet-", 76)}, keyed=True)
    domain = data["domain"]["id"]
    create(world, f"/api/person-data-domains/{domain}/grants", {
        "user_id": clerk, "capabilities": ["read", "prepare", "export"], "reason_code": "TEMPORARY_ACCESS", "expires_at": expires}, keyed=True)
    revoked = create(world, f"/api/person-data-domains/{domain}/grants", {
        "user_id": colleague["id"], "capabilities": ["read"], "reason_code": "REPLACEMENT"}, keyed=True)
    assert world.act("POST", f"/api/person-data-domains/{domain}/grants/{revoked['id']}/revoke").status_code == 204, world.describe_response()
    organization = world.act("GET", "/api/organizations/me").json()["id"]
    response = world.act("PUT", f"/api/organizations/{organization}/ai-settings", json={
        "provider": "openai", "api_key": "synthetic-design-walk-key", "model": long_word("modell-", 76), "document_model": long_word("lesemodell-", 76),
        "import_enabled": True, "qa_enabled": True, "monthly_limit_usd": "12.50", "confirmation": True})
    assert response.status_code == 200, world.describe_response()


@given("two legacy originals wait for their classification and one is classified")
def legacy_originals(world, seed_data):
    """Originals that were bound to a property before the source protection: the list of the originals to classify holds one, and the
    receipt of the other is the page `/altquellen/:reviewId`."""
    from tests.test_property_source_admission import setup
    from tests.test_property_source_binding import applied, approve_grant, bind

    api = world.actor
    classified = None
    for index in range(2):
        ids = world.run(setup(api, seed_data, authorized=False))
        ids["review_grant"] = world.run(approve_grant(api, seed_data, ids))
        world.run(applied(seed_data, ids))
        world.run(bind(seed_data, ids))
        if index:
            continue
        pending = world.look(api, "/api/property-source-classifications/pending/page").json()["items"]
        source = next(item for item in pending if item["document_id"] == str(ids["document"]))
        classified = create(world, "/api/property-source-classifications", {
            "document_id": source["document_id"], "property_id": source["property_id"], "content_sha256": source["content_sha256"],
            "source_context_digest": source["source_context_digest"], "decision": "ADMITTED",
            "reason": long_word("Pruefung-des-Originals-", 76)}, keyed=True)
    world.data["classification_review"] = classified


@given("the browser has no hyphenation dictionary")
def without_dictionary(browser_world):
    """Free text breaks because the page lets it, not because the browser can guess a place: the Linux Chromium of CI ships no
    dictionary, a Chromium on macOS hyphenates even a token of capitals. Switch hyphenation off on every machine."""
    browser_world.run(browser_world.page.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
      const style = document.createElement('style');
      style.textContent = '*, *::before, *::after { hyphens: manual !important }';
      document.head.append(style);
    })"""))


def stripped(names):
    """The checks of a page without the dialog footer, which only an open dialog has."""
    return names.removesuffix(" dialog footer")


@then(parsers.parse('the dialogs of the settings and user pages pass the design checks "{names}"'))
@browser_step
async def dialogs(browser_world, names):
    """The dialogs of the users page and the shell, with the refusals that a server or a form gives inside them."""
    page = browser_world.page
    failures = []

    async def check(state, checks=stripped(names)):
        await page.wait_for_load_state("networkidle")
        failures.extend(f"{state}: {item}" for item in await audit(page, checks))

    async def close():
        await page.keyboard.press("Escape")
        await expect(page.get_by_role("dialog")).to_be_hidden()

    await browser_world.visit("/users")
    await expect(button(page, "Organisation löschen")).to_be_visible()
    await button(page, "Organisation löschen").click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    await check("Organisation löschen", names)
    await close()

    # A refused password reset keeps the dialog open with the refusal at its top, above the field.
    reason = "Das Passwort ist zu einfach zu erraten und darf deshalb nicht verwendet werden."
    await page.route("**/api/users/*/reset-password", lambda route: route.fulfill(status=422, json={"detail": reason}))
    try:
        await button(page, "Passwort zurücksetzen").first.click()
        await page.get_by_label("Neues Passwort", exact=True).fill("synthetic-design-walk-pass")
        await page.get_by_role("dialog").get_by_role("button", name="Passwort zurücksetzen", exact=True).click()
        await expect(page.get_by_role("dialog").get_by_role("alert")).to_contain_text(reason)
        await check("Passwort zurücksetzen, refused", names)
    finally:
        await page.unroute("**/api/users/*/reset-password")
    await close()

    # A refused second-factor reset says so inside the dialog; the dialog stays open.
    await page.route("**/api/users/*/reset-second-factor", lambda route: route.fulfill(status=409, json={"detail": "Der zweite Faktor ist nicht eingerichtet."}))
    try:
        await button(page, "Zweiten Faktor zurücksetzen").first.click()
        await page.get_by_role("dialog").get_by_role("button", name="Zweiten Faktor zurücksetzen", exact=True).click()
        await expect(page.get_by_role("dialog").get_by_role("alert")).to_contain_text("Der zweite Faktor ist nicht eingerichtet.")
        await check("Zweiten Faktor zurücksetzen, refused", names)
    finally:
        await page.unroute("**/api/users/*/reset-second-factor")
    await close()

    # The edit dialog of the colleague asks for the confirmation of a deactivation before it saves.
    await button(page, "Benutzer bearbeiten").last.click()
    await page.get_by_role("checkbox", name="Aktiv", exact=True).uncheck()
    await expect(page.get_by_role("checkbox", name=re.compile("^Deaktivierung bestätigen"))).to_be_visible()
    await check("Benutzer bearbeiten, deactivation", names)
    await close()

    # The dialog of the shell: two passwords that differ are refused before anything is sent.
    await page.get_by_role("button", name="Passwort ändern", exact=True).click()
    await page.get_by_label("Aktuelles Passwort", exact=True).fill("synthetic-design-walk-pass")
    await page.get_by_label("Neues Passwort", exact=True).fill("synthetic-design-new-pass")
    await page.get_by_label("Neues Passwort bestätigen", exact=True).fill("synthetic-design-other-pass")
    await page.get_by_role("dialog").get_by_role("button", name="Passwort ändern", exact=True).click()
    await expect(page.get_by_role("dialog").get_by_role("alert")).to_be_visible()
    await check("Passwort ändern, refused", names)
    await close()

    # The problem report: the request id and its link wrap and the dialog scrolls inside 90 % of the height.
    await button(page, "Problem melden").click()
    await expect(page.get_by_role("dialog")).to_be_visible()
    await check("Problem melden", names)
    await close()
    assert not failures, "\n".join(failures)


# The pages with a list of the group and the endpoint of that list.
LISTS = (
    ("/users", "users/page"), ("/berechtigungen/teamrechte", "accounting-scopes/page"),
    ("/kontaktdaten-rechte", "person-data-domains/page"), ("/gebaeudedaten-rechte", "property-data-domains/page"),
    ("/berechtigungen/pruefungen/mandate", "mandate-quarantine/page"), ("/berechtigungen/pruefungen/mahnungen", "dunning-quarantine/page"),
    ("/berechtigungen/pruefungen/quellen", "property-source-admission-reviews/pending/page"),
    ("/altquellen", "property-source-classifications/pending/page"),
)


@then(parsers.parse('the lists of the group show their loading, empty and failed states within the design checks "{names}"'))
@browser_step
async def list_states(browser_world, names):
    """Each list in the three states a user meets besides the filled one: while it loads, when the server refuses it and when it
    is empty. The state is one line or one notice inside the card, in the rhythm of the page."""
    page = browser_world.page
    failures = []
    for path, endpoint in LISTS:
        pattern = re.compile(rf"/api/{endpoint}(?:\?.*)?$")
        release = asyncio.Event()

        # A request that the next visit cancels has no route to answer any more: that is no failure of the page.
        async def fail(route):
            with suppress(PlaywrightError):
                await route.fulfill(status=503, json={"detail": "Abruf fehlgeschlagen."})

        async def slow(route):
            await release.wait()
            with suppress(PlaywrightError):
                await route.fulfill(json={"items": [], "next_cursor": None})

        async def empty(route):
            with suppress(PlaywrightError):
                await route.fulfill(json={"items": [], "next_cursor": None})

        for state, handler, waited in (
            ("refused", fail, page.get_by_text("Abruf fehlgeschlagen.", exact=True).first),
            ("loading", slow, page.get_by_text("Wird geladen …", exact=True).first),
            ("empty", empty, page.locator("main .empty-hint").first),
        ):
            await page.route(pattern, handler)
            try:
                await browser_world.visit(path)
                await expect(waited).to_be_visible()
                await page.wait_for_load_state("networkidle") if state != "loading" else None
                failures.extend(f"{path} {state}: {item}" for item in await audit(page, names))
            finally:
                release.set()
                await page.unroute(pattern, handler)
                release.clear()
    assert not failures, "\n".join(failures)


@then(parsers.parse('the second-factor enrolment shows its steps, its refusal and its recovery codes within the design checks "{names}"'))
@browser_step
async def enrolment_states(browser_world, names):
    """The three steps after the intro of the enrolment, on the settings page and on the page that asks a new account for it: the
    key and the QR code beside the code field, the refusal of a wrong code, and the ten recovery codes in the width of the card."""
    page = browser_world.page
    failures = []
    secret = "JBSWY3DPEHPK3PXP" * 3
    codes = [f"{index:02d}{letter * 8}-{letter * 8}" for index, letter in enumerate("ABCDEFGHIJ")]

    def answer(status, body):
        async def reply(route):
            await route.fulfill(status=status, json=body)
        return reply

    async def walk(path, checks, gate=None):
        await page.route("**/api/auth/second-factor", answer(200, {"enrolled": False}))
        await page.route("**/api/auth/second-factor/enrolment", answer(200, {
            "secret": secret, "otpauth_uri": f"otpauth://totp/Verwalino:design%40example.test?secret={secret}&issuer=Verwalino"}))
        if gate:
            await page.route("**/api/auth/session", answer(200, gate))
        try:
            await browser_world.visit(path)
            await button(page, "Zweiten Faktor einrichten").click()
            code = page.get_by_label("Aktueller 6-stelliger Code", exact=True)
            await expect(code).to_be_visible()
            await expect(page.get_by_alt_text("QR-Code für die Authenticator-App")).to_be_visible()
            await page.wait_for_load_state("networkidle")
            failures.extend(f"{path} key: {item}" for item in await audit(page, checks))
            await code.fill("123456")
            await page.route("**/api/auth/second-factor/enrolment/confirm", answer(422, {"detail": "Der Code ist nicht gültig. Bitte prüfen Sie die Uhrzeit Ihres Geräts."}))
            await button(page, "Zweiten Faktor bestätigen").click()
            await expect(page.get_by_role("alert")).to_be_visible()
            failures.extend(f"{path} refused: {item}" for item in await audit(page, checks))
            await page.unroute("**/api/auth/second-factor/enrolment/confirm")
            await page.route("**/api/auth/second-factor/enrolment/confirm", answer(200, {"recovery_codes": codes}))
            await button(page, "Zweiten Faktor bestätigen").click()
            await expect(page.get_by_test_id("second-factor-recovery")).to_be_visible()
            await page.wait_for_load_state("networkidle")
            failures.extend(f"{path} recovery codes: {item}" for item in await audit(page, checks))
        finally:
            await page.unroute_all(behavior="ignoreErrors")

    await walk("/einstellungen", names)
    await walk("/zweiter-faktor", " ".join(check for check in names.split() if check != "frame"), {"second_factor_enrolment_required": True})
    assert not failures, "\n".join(failures)


@then("the settings and the permission area keep their rhythm, tabs, words and explanations")
@browser_step
async def settings_details(browser_world):
    page = browser_world.page
    # The cards of the settings page are 24 px apart and no card touches the next.
    await browser_world.visit("/einstellungen")
    await expect(page.get_by_role("heading", name="Einstellungen", exact=True)).to_be_visible()
    gaps = await page.evaluate("""() => {
      const cards = [...document.querySelectorAll('main .card')].filter(card => card.getBoundingClientRect().height > 0 && !card.parentElement.closest('.card'));
      return cards.slice(1).map((card, index) => Math.round(card.getBoundingClientRect().top - cards[index].getBoundingClientRect().bottom));
    }""")
    assert gaps and all(gap == 24 for gap in gaps), f"the cards of the settings are not 24 px apart: {gaps}"
    # The long model name of the saved AI settings has no place to break, and the list still shows it whole.
    selector = page.get_by_role("combobox", name="Dokumente einlesen")
    await selector.click()
    options = page.get_by_role("listbox").get_by_role("option")
    await expect(options.first).to_be_visible()
    clipped = await options.evaluate_all("rows => rows.filter(row => row.scrollWidth > row.clientWidth + 1).map(row => row.textContent)")
    assert not clipped, f"the list of models clips {clipped}"
    await page.keyboard.press("Escape")

    # The tabs of the permission area are 44 px targets.
    await browser_world.visit("/berechtigungen")
    for name in ("Übersicht", "Teamrechte", "Bestand prüfen", "Offene Prüfungen"):
        box = await page.get_by_role("link", name=name, exact=True).bounding_box()
        assert box and round(box["height"]) >= 44, f"the tab {name} is {box} high"
    # A scope shows the word of its management type, never the code.
    await browser_world.visit("/berechtigungen/teamrechte")
    await expect(page.locator("main table").first).to_be_visible()
    assert not re.search(r"\bMIET\b", await page.locator("main").inner_text()), "a raw scope code reached the screen"

    # The import of an organization says why it cannot start before an archive is chosen.
    await browser_world.visit("/users")
    importer = page.get_by_role("button", name="Daten importieren", exact=True)
    if await importer.count():
        await expect(importer).to_be_disabled()
        await expect(page.get_by_text("Wählen Sie zuerst ein Exportarchiv aus.", exact=True)).to_be_visible()


@then(parsers.parse('a clerk sees one refusal and no administrator control on the pages for administrators within the design checks "{names}"'))
@browser_step
async def clerk_refusals(browser_world, names):
    """A clerk reaches the pages of the group by address: each answers with the one warning, no table, no field and no button."""
    size = browser_world.page.viewport_size
    context, page = await sign_in_context(browser_world, "clerk@alpha.de", "testpass1234")
    failures = []
    try:
        await page.set_viewport_size(size)
        for path in (
            "/users", "/berechtigungen", "/berechtigungen/teamrechte", "/berechtigungen/bestand", "/berechtigungen/pruefungen",
            "/berechtigungen/pruefungen/mandate", "/berechtigungen/pruefungen/mahnungen", "/kontaktdaten-rechte", "/gebaeudedaten-rechte",
        ):
            await page.goto(path)
            refusal = page.get_by_role("note").filter(has_text="Zugriff nur für Inhaber/Admin.")
            await expect(refusal).to_have_count(1)
            main = page.locator("main")
            assert not await main.locator("table, input, select, textarea, button").count(), f"{path}: the clerk is offered a control"
            await page.wait_for_load_state("networkidle")
            failures.extend(f"{path}: {item}" for item in await audit(page, names))
    finally:
        await context.close()
    assert not failures, "\n".join(failures)


@then(parsers.parse('the public pages show every refusal and receipt in one notice within the card and pass the design checks "{names}"'))
@browser_step
async def public_states(browser_world, names):
    """Refusals and receipts of the public pages: one notice inside the card, under the heading, that takes the focus."""
    page = browser_world.page
    failures = []

    async def check(state, notice):
        await expect(notice).to_have_count(1)
        await expect(notice).to_be_focused()
        inside = await notice.evaluate("el => !!el.closest('.public-auth')")
        assert inside, f"{state}: the message is outside the card"
        await page.wait_for_load_state("networkidle")
        failures.extend(f"{state}: {item}" for item in await audit(page, names))

    def answer(status, body):
        async def reply(route):
            await route.fulfill(status=status, json=body)
        return reply

    async def signed_out(path, *gates):
        await page.route("**/api/auth/session", answer(401, {}))
        for pattern, status, body in gates:
            await page.route(pattern, answer(status, body))
        await browser_world.visit(path)

    try:
        # Login: a wrong password, and a server that cannot be reached.
        await signed_out("/login", ("**/api/auth/login", 401, {"detail": "Invalid credentials"}))
        await page.get_by_label("E-Mail", exact=True).fill("kollegin@example.test")
        await page.get_by_label("Passwort", exact=True).fill("synthetic-design-walk-pass")
        await page.get_by_role("button", name="Anmelden", exact=True).click()
        await check("login, wrong password", page.get_by_role("alert"))
        await page.unroute("**/api/auth/login")
        await page.route("**/api/auth/login", lambda route: route.abort())
        await page.get_by_role("button", name="Anmelden", exact=True).click()
        await check("login, server unreachable", page.get_by_role("alert").filter(has_text="Der Server ist nicht erreichbar."))
        await page.unroute("**/api/auth/login")

        # Password reset: two passwords that differ are refused before anything is sent.
        await page.unroute("**/api/auth/session")
        await signed_out("/passwort-zuruecksetzen?token=design-walk-token")
        await page.get_by_label("Neues Passwort", exact=True).fill("synthetic-design-new-pass")
        await page.get_by_label("Passwort wiederholen", exact=True).fill("synthetic-design-other-pass")
        await page.get_by_role("button", name="Passwort speichern", exact=True).click()
        await check("reset, passwords differ", page.get_by_role("alert"))

        # Invitation: the same refusal, and a link that the server refuses.
        await page.unroute("**/api/auth/session")
        await signed_out("/einladung?token=design-walk-token", ("**/api/auth/invitation/accept", 403, {"detail": "Die Einladung ist abgelaufen oder wurde bereits verwendet."}))
        await page.get_by_label("Passwort", exact=True).fill("synthetic-design-new-pass")
        await page.get_by_label("Passwort wiederholen", exact=True).fill("synthetic-design-new-pass")
        await page.get_by_role("button", name="Passwort festlegen").click()
        await check("invitation, refused link", page.get_by_role("alert"))
    finally:
        await page.unroute_all(behavior="ignoreErrors")
    assert not failures, "\n".join(failures)
