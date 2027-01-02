"""Shared synthetic browser prerequisites, created only through the API World."""
import hashlib
from uuid import uuid4

from pytest_bdd import given

from tests.bdd.steps.browser_common import browser_step
from tests.bdd.steps.records import create_bank_account as create_bank_account, create_person


def create(world, path, payload, *, keyed=False):
    headers = {"Idempotency-Key": str(uuid4())} if keyed else {}
    response = world.act("POST", path, json=payload, headers=headers)
    assert response.status_code == 201, world.describe_response()
    return response.json()


UNBROKEN_LENGTH = 72


def unbroken(stem, suffix, *, length=UNBROKEN_LENGTH, word=None):
    """A name of `length` characters without a space, hyphen or slash, as a long compound name or a SEPA reference reads.

    The scenario's suffix leads, so a search for the name still finds only this scenario's record. With a `word`, the name ends
    in a space and that ordinary long word: the cell holds an unbreakable string and a word that must stay whole."""
    text = suffix + stem + "Sonnenhofstrasse" * 8
    return f"{text[:length - len(word) - 1]} {word}" if word else text[:length]


# The ordinary long words of the records (a name, a compound noun) by the stem of their long name. The unbreakable string comes first
# and keeps more than 30 characters, so a column has to take in a string that may break and a word that may not. Each word is as long
# as its column of the tables at 1280 px takes together with the words of the other columns.
ORDINARY_WORDS = {
    "Mietobjekt": "Musterhaus", "Mietkreis": "Mietverwaltung", "Konto": "Mietkautionskonto", "Bank": "Commerzbank",
    "Ada": "Schwarzenberger", "Berta": "Schwarzenberger", "Clara": "Schwarzenberger", "Gegenpartei": "Schwarzenberger",
    "RF18": "Wohngebäudeversicherungsprämie",
}


def long_names(world):
    return bool(world.data.get("unbroken"))


def ordinary_word(world, stem):
    return ORDINARY_WORDS.get(stem) if world.data.get("ordinary") else None


@given("the names, labels and texts of the records are 70 characters long without a space")
def unbroken_records(world):
    world.data["unbroken"] = True


@given("each of those names ends in an ordinary long word")
def ordinary_words(world):
    world.data["ordinary"] = True


def rental(world, seed_data, *, count=1, advance="150.00", deposit=None, property_name=None):
    world.actor = world.administrator_of("Verwaltung Alpha")
    world.actor_organization = "Verwaltung Alpha"
    user_id = str(seed_data["user_a_admin_id"])
    # Long but stable names exercise real option labels and table rows.
    suffix = hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8]
    property_name = property_name or (unbroken("Mietobjekt", suffix, word=ordinary_word(world, "Mietobjekt")) if long_names(world)
                                      else f"Mietobjekt am langen Sonnenhof mit Vorderhaus und Seitenflügel {suffix}")
    home = create(world, "/api/properties", {
        "name": property_name, "management_type": "MIET", "street": "Sonnenweg 5", "zip_code": "12345", "city": "Teststadt",
        "data_audience": {"label": property_name, "reason": "Synthetic browser acceptance", "grants": [{"user_id": user_id, "capabilities": ["read", "prepare", "approve", "export"], "reason": "Synthetic browser acceptance"}]},
    }, keyed=True)
    world.data.update(property=home, tenants=[], leases=[], units=[], people=[])
    for index in range(count):
        # A unit number holds 50 characters at most.
        number = unbroken(f"Wohnung{index + 1}", suffix, length=50) if long_names(world) else f"Wohnung {index + 1}"
        unit = create(world, "/api/units", {"property_id": home["id"], "number": number, "usage_type": "WOHNUNG", "area": "70"})
        person = create_person(world, "Verwaltung Alpha", unbroken(('Ada', 'Berta', 'Clara')[index], suffix, word=ordinary_word(world, ('Ada', 'Berta', 'Clara')[index])) if long_names(world)
                               else f"{('Ada', 'Berta', 'Clara')[index]} Synthetisch {suffix}")
        domain = create(world, "/api/person-data-domains", {"person_id": person.id, "reason_code": "INITIAL_SETUP"}, keyed=True)
        create(world, f"/api/person-data-domains/{domain['id']}/grants", {
            "user_id": user_id, "capabilities": ["read", "prepare", "export"], "reason_code": "TEAM_ACCESS",
        }, keyed=True)
        world.data["domain"] = domain
        tenant = create(world, "/api/tenant-profiles", {"person_id": person.id})
        lease = create(world, "/api/leases", {
            "unit_id": unit["id"], "tenant_profile_id": tenant["id"], "valid_from": "2026-01-01",
            "base_rent": "700.00", "advance_payment": advance, "deposit": deposit,
        })
        world.data["units"].append(unit)
        world.data["people"].append(person)
        world.data["tenants"].append(tenant)
        world.data["leases"].append(lease)
    # The scope pickers search a label and list fifty matches a page, ordered by label and then by random id.
    # A label shared by every scenario (the nightly's installation keeps them all) leaves the scenario's own
    # scope on a later page, so it carries the scenario's suffix like its property and people.
    scope = create_scope(world, user_id, unbroken("Mietkreis", suffix, word=ordinary_word(world, "Mietkreis")) if long_names(world) else f"Mietkreis Sonnenhof {suffix}")
    world.data.update(scope=scope, user_id=user_id)
    return home


def create_scope(world, user_id, label):
    scope = create(world, "/api/accounting-scopes", {
        "property_id": world.data["property"]["id"], "scope_type": "MIET", "label": label,
        "valid_from": "2026-01-01", "valid_to": "2026-12-31", "whole_property": True,
    }, keyed=True)
    create(world, f"/api/accounting-scopes/{scope['id']}/grants", {
        "user_id": user_id, "capabilities": ["read", "prepare", "approve", "confirm", "export"], "reason": "Synthetic browser acceptance",
    }, keyed=True)
    return scope


def bank_account(world, *, deposit=False):
    suffix = hashlib.sha256(world.data["scenario"].encode()).hexdigest()[:8]
    label = "Kautionskonto" if deposit else "Mietkonto Sonnenhof"
    account = create(world, "/api/bank-accounts", {
        "property_id": world.data["property"]["id"], "accounting_scope_id": world.data["scope"]["id"],
        "account_type": "KAUTION" if deposit else "LAUFEND",
        "label": unbroken("Konto", suffix, word=ordinary_word(world, "Konto")) if long_names(world) else label,
        "iban": "DE02120300000000202051",
        **({"bank_name": unbroken("Bank", suffix, word=ordinary_word(world, "Bank"))} if long_names(world) else {}),
    })
    world.data["account"] = account
    return account


@given("a rental bank account ready for a statement")
def statement_account(world, seed_data):
    rental(world, seed_data)
    bank_account(world)


@given("Anna Beispiel's rental account and the January to October Sparkasse statement")
def sparkasse_rental(world, seed_data, *, property_name=None):
    rental(world, seed_data, advance="150.00", property_name=property_name)
    person = world.data["people"][0]
    response = world.act("PUT", f"/api/persons/{person.id}", json={
        "first_name": "Anna", "last_name": "Beispiel", "iban": "DE89370400440532013000",
    })
    assert response.status_code == 200, world.describe_response()
    response = world.act("PATCH", f"/api/leases/{world.data['leases'][0]['id']}", json={"base_rent": "750.00"})
    assert response.status_code == 200, world.describe_response()
    account = bank_account(world)
    response = world.act("PATCH", f"/api/bank-accounts/{account['id']}", json={"iban": "DE75512108001245126199"})
    assert response.status_code == 200, world.describe_response()
    world.data["account"] = response.json()


@given("the browser has no hyphenation dictionary")
@browser_step
async def without_dictionary(browser_world):
    """Free text breaks because the page lets it, not because the browser can guess a place.

    A Chromium on macOS hyphenates even a token of capitals under `hyphens: auto` (headings), so a long name in a heading
    passes there and widens the page on the Linux Chromium of CI, which ships no dictionary. Switch hyphenation off on every
    machine: the checks then see what CI sees.
    """
    await browser_world.page.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
      const style = document.createElement('style');
      style.textContent = '*, *::before, *::after { hyphens: manual !important }';
      document.head.append(style);
    })""")
