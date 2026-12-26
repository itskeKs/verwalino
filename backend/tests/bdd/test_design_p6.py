"""Settings, users, permissions, data domains, source pages and the public sign-in pages: the design walk of group P6."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from pytest_bdd import given, scenarios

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
