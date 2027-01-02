"""Every list and picker of people shows what it is ordered by (#1538).

`person_names.json` holds people of every kind (companies, a company name of blanks, missing name parts) with the name the
pages show, in the order of that name. The formatter of the pages reads the same file (frontend/src/lib/personName.test.ts).
"""
import ast
import json
import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import column, select, text, values, String, Integer

from app.main import app
from app.repositories.person_repo import person_addressee, person_name
from tests.test_letters import TEMPLATE
from tests.test_ownership_change import client_a_admin as owner_client, ownership_world  # noqa: F401
from tests.test_rent_changes import rent_db  # noqa: F401
from tests.test_sepa_export import IBAN, creditor, mandate

TESTS = Path(__file__).parent
APP = TESTS.parent / "app"
PEOPLE = json.loads((TESTS / "person_names.json").read_text(encoding="utf-8"))
LABELS = [person["label"] for person in PEOPLE]
# A letter and the debtor of a SEPA file need a name of their own: „Özdemir KG“ has no contact and lives in another house.
CONTACTLESS = "Özdemir KG"
AT_HOME = [label for label in LABELS if label != CONTACTLESS]
YEAR = {"period_start": "2026-01-01", "period_end": "2026-12-31"}


# --- One name -------------------------------------------------------------------------------------------------------------

@pytest.mark.no_db
@pytest.mark.parametrize("person", PEOPLE, ids=LABELS)
def test_a_person_is_called_by_the_company_with_its_contact_or_by_the_name(person):
    assert person_name(SimpleNamespace(**person)).label == person["label"]


@pytest.mark.no_db
@pytest.mark.parametrize("company, first, last, addressee", [
    ("Müller Hausbau GmbH", "Zacharias", "Zimmer", "Müller Hausbau GmbH"), ("Özdemir KG", "", "", "Özdemir KG"),
    (" \u00a0 ", "Berta", "Ohm", "Berta Ohm"), (None, "", "Zimmermann", "Zimmermann"), (None, None, None, "")])
def test_a_letter_is_addressed_to_the_company_or_the_person(company, first, last, addressee):
    assert person_addressee(SimpleNamespace(company_name=company, first_name=first, last_name=last)) == addressee


@pytest.mark.asyncio
async def test_the_database_builds_the_same_name_and_key(rent_db):  # noqa: F811
    rows = values(column("n", Integer), column("company_name", String), column("first_name", String),
                  column("last_name", String), name="people").data(
        [(n, person["company_name"], person["first_name"], person["last_name"]) for n, person in enumerate(PEOPLE)])
    found = (await rent_db.execute(select(*person_name(rows.c)).order_by(rows.c.n))).all()
    assert [tuple(row) for row in found] == [tuple(person_name(SimpleNamespace(**person))) for person in PEOPLE]


# --- Every list of people --------------------------------------------------------------------------------------------------

async def _get(api, path, **params):
    response = await api.get(path, params=params)
    assert response.status_code == 200, f"{path}: {response.text}"
    return response.json()


async def _post(api, path, body, status=201):
    response = await api.post(path, json=body)
    assert response.status_code == status, f"{path}: {response.text}"
    return response.json()


async def _pages(api, path):
    """The rows of every page of two, walked by the cursors to the end."""
    rows, cursor = [], None
    while True:
        page = await _get(api, path, limit=2, **({"cursor": cursor} if cursor else {}))
        rows += page["items"]
        cursor = page["next_cursor"]
        if not cursor:
            return rows


@pytest.fixture
async def world(ownership_world, owner_client, rent_db):  # noqa: F811
    """The people of `person_names.json` as tenant, owner and vendor each; every id runs against the order of the names."""
    w, count = ownership_world, len(PEOPLE)
    ids = {key: str(uuid.uuid4()) for key in ("home", "other_home", "weg", "bank")}

    def against():
        return sorted((str(uuid.uuid4()) for _ in range(count)), reverse=True)

    kinds = ("person", "tenant", "owner", "vendor", "unit", "lease", "weg_unit", "history")
    rows = [{"org": str(w["org_a_id"]), "iban": IBAN, "number": str(n + 1), **ids, **PEOPLE[n],
             "house": ids["other_home"] if LABELS[n] == CONTACTLESS else ids["home"], **dict(zip(kinds, own, strict=True))}
            for n, own in enumerate(zip(*(against() for _ in kinds), strict=True))]
    for name, kind in (("home", "MIET"), ("other_home", "MIET"), ("weg", "WEG")):
        await rent_db.execute(text("INSERT INTO property(id,organization_id,name,management_type,street,zip_code,city) "
                                   "VALUES (:id,:org,'Namenshaus',:kind,'Testweg 1','12345','Teststadt')"),
                              {"id": ids[name], "org": rows[0]["org"], "kind": kind})
    await rent_db.execute(text("INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban) "
                               "VALUES (:bank,:org,:home,'LAUFEND','Mietkonto',:iban)"), rows[0])
    for statement in (
            "INSERT INTO person(id,organization_id,company_name,first_name,last_name,iban,street,zip_code,city) "
            "VALUES (:person,:org,:company_name,:first_name,:last_name,:iban,'Testweg 1','12345','Teststadt')",
            "INSERT INTO tenant_profile(id,organization_id,person_id) VALUES (:tenant,:org,:person)",
            "INSERT INTO owner_profile(id,organization_id,person_id) VALUES (:owner,:org,:person)",
            "INSERT INTO vendor(id,organization_id,person_id) VALUES (:vendor,:org,:person)",
            "INSERT INTO unit(id,organization_id,property_id,number,usage_type) VALUES (:unit,:org,:house,:number,'WOHNUNG')",
            "INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea) VALUES (:weg_unit,:org,:weg,:number,'WOHNUNG',1)",
            "INSERT INTO lease_agreement(id,organization_id,unit_id,tenant_profile_id,valid_from,base_rent,advance_payment,deposit) "
            "VALUES (:lease,:org,:unit,:tenant,'2026-01-01',700,150,300)",
            "INSERT INTO ownership_history(id,organization_id,unit_id,owner_profile_id,valid_from) "
            "VALUES (:history,:org,:weg_unit,:owner,'2020-01-01')"):
        await rent_db.execute(text(statement), rows)
    await rent_db.commit()
    names = {row[kind]: row["label"] for row in rows for kind in ("person", "tenant", "owner", "vendor", "lease")}
    return SimpleNamespace(api=owner_client, db=rent_db, rows=rows, names=names, org=rows[0]["org"], **ids)


def _by(key, path, **params):
    """A list whose rows name a person by an id: the page shows the name of that person as `/api/persons` answers it."""
    async def shown(w):
        people = {row["id"]: person_name(SimpleNamespace(**row)).label for row in await _get(w.api, "/api/persons")}
        person_of = {row[kind]: row["person"] for row in w.rows for kind in ("person", "tenant", "owner", "vendor", "lease")}
        rows = await (_pages(w.api, path) if path.endswith("/page") else _get(w.api, path, **params))
        return [people[person_of[row[key]]] for row in rows if row[key] in w.names]
    return shown


async def _owner_page(w):
    return [row["display_name"] for row in await _pages(w.api, "/api/owner-profiles/page") if row["id"] in w.names]


async def _deposits(w):
    return [row["tenant_name"] for row in await _get(w.api, "/api/payments/deposits")]


async def _reminder_candidates(w):
    body = {**YEAR, "reference_date": "2026-12-31", "threshold": "0.00", "grace_days": 0}
    return [row["person_name"] for row in (await _post(w.api, "/api/dunning/batch/preview", body, 200))["candidates"]]


async def _bank_suggestions(w):
    await w.db.execute(text(
        "INSERT INTO bank_transaction(id,organization_id,bank_account_id,booking_date,value_date,amount,counterparty_name,"
        "counterparty_iban,purpose,import_hash,status) VALUES (:id,:org,:bank,'2026-06-03','2026-06-03',850,'Niemand',:iban,"
        "'Warmmiete Juni 2026',:hash,'NEU')"), {**w.rows[0], "id": uuid.uuid4(), "hash": uuid.uuid4().hex})
    await w.db.commit()
    found, = (await _get(w.api, "/api/bank-transactions", bank_account_id=w.bank))["items"]
    return [row["target_name"] for row in found["suggestions"]]


async def _sepa(w):
    """The tenants of the picker and the rows of the preview; the file keeps the contact's name and the order of the ids."""
    account = f"/api/payments/sepa/accounts/{w.bank}"
    response = await w.api.put(f"{account}/creditor", json=creditor())
    assert response.status_code == 200, response.text
    for row in w.rows:
        if row["house"] == w.home:
            await _post(w.api, f"{account}/mandates", mandate({"tenant": row["tenant"]}, reference=f"NAME-{row['number']}"))
    picker = [row["name"] for row in (await _get(w.api, account))["tenants"]]
    preview = await _post(w.api, "/api/payments/sepa/preview", {
        "bank_account_id": w.bank, "accounting_scope_id": None, "year": 2026, "month": 10, "collection_date": "2026-10-30",
        "message_id": "NAMES-OCT", "pre_notification_on": "2026-10-15", "notice_period_days": 14, "shorter_period_agreed": False,
        "pre_notification_confirmed": True, "bank_profile_confirmed": True}, 200)
    assert [row["name"] for row in preview["rows"]] == picker
    return picker


async def _letters(w):
    """The recipients of one run. A letter is addressed to the company, so the contact's name is not in its list."""
    template = await _post(w.api, "/api/letters/templates", TEMPLATE)
    await _post(w.api, "/api/letters/issue", {
        "template_id": template["id"], "property_id": w.home, "as_of": "2026-06-01", "request_id": str(uuid.uuid4())})
    return [row["recipient_name"] for row in await _get(w.api, "/api/letters/documents", property_id=w.home)]


async def _invitation(w):
    """The recipients of the e-mail and the owners it lacks an address of."""
    await w.db.execute(text("UPDATE person SET street='' WHERE organization_id=:org"), {"org": w.org})
    await w.db.commit()
    meeting = await _post(w.api, "/api/meetings", {
        "property_id": w.weg, "meeting_date": (date.today() + timedelta(days=30)).isoformat(), "meeting_type": "ORDENTLICH",
        "location": "Saal", "invitation_text": "Einladung"})
    mail = await _get(w.api, f"/api/mail/invitation/{meeting['id']}")
    recipients = [row["name"] for row in mail["recipients"]]
    assert [row["name"] for row in mail["blocker"]["owners"]] == recipients
    return recipients


async def _input_owners(w):
    run = uuid.uuid4()
    await w.db.execute(text("INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,"
                            "engine_version) VALUES (:run,:org,:weg,'WEG_JAHRESABRECHNUNG','2026-01-01','2026-12-31','draft','test')"),
                       {"run": run, "org": w.org, "weg": w.weg})
    await w.db.commit()
    return [w.names[owner] for owner in await _get(w.api, f"/api/weg-settlements/{run}/input-owners")]


async def _data_domains(w):
    """A data domain of every person; its list calls it by the contact."""
    for row in w.rows:
        response = await w.api.post("/api/person-data-domains", headers={"Idempotency-Key": str(uuid.uuid4())},
                                    json={"person_id": row["person"], "reason_code": "INITIAL_SETUP"})
        assert response.status_code == 201, response.text
    return [row["label"] for row in await _pages(w.api, "/api/person-data-domains/page") if row["person_id"] in w.names]


ADDRESSEES = [person_addressee(SimpleNamespace(**person)) for person in PEOPLE if person["label"] in AT_HOME]
# Every list that shows people by name: how to read the names it shows, and the names of `person_names.json` it holds.
LISTS = {
    "/api/persons": (_by("id", "/api/persons"), LABELS),
    "/api/persons/page": (_by("id", "/api/persons/page"), LABELS),
    "/api/tenant-profiles": (_by("id", "/api/tenant-profiles"), LABELS),
    "/api/owner-profiles": (_by("id", "/api/owner-profiles"), LABELS),
    "/api/owner-profiles/page": (_owner_page, LABELS),
    "/api/person-data-domains/page": (_data_domains, LABELS),
    "/api/vendors": (_by("id", "/api/vendors"), LABELS),
    "/api/leases": (_by("id", "/api/leases"), LABELS),
    "/api/payments/open-items": (_by("lease_agreement_id", "/api/payments/open-items", **YEAR), LABELS),
    "/api/payments/deposits": (_deposits, LABELS),
    "/api/dunning/batch/preview": (_reminder_candidates, LABELS),
    "/api/bank-transactions": (_bank_suggestions, AT_HOME),
    "/api/payments/sepa/accounts/{bank_id}": (_sepa, AT_HOME),
    "/api/letters/documents": (_letters, ADDRESSEES),
    "/api/weg-settlements/{run_id}/input-owners": (_input_owners, LABELS),
    "/api/mail/{kind}/{document_id}": (_invitation, LABELS),
}
# Lists whose world is built elsewhere: the test that reads them with a company among the people.
ELSEWHERE = {"/api/special-levies": "test_special_levy.py::test_coowners_of_a_unit_come_by_name"}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LISTS)
async def test_every_list_of_people_is_ordered_by_the_name_it_shows(world, path):
    read, expected = LISTS[path]
    assert await read(world) == expected


# --- No list beside them ---------------------------------------------------------------------------------------------------

HELPERS = {"person_name", "person_name_key", "person_name_order", "tenant_name_order", "in_name_order", "ids_in_name_order"}
# Each function that orders people or names them: the list of `LISTS` that shows it, or why it is in none.
NAMED = {
    "api/leases.py::list_leases": "/api/leases",
    "api/owner_profiles.py::list_owner_profiles": "/api/owner-profiles",
    "api/owner_profiles.py::page_owners": "/api/owner-profiles/page",
    "api/payments.py::all_lease_open_items": "/api/payments/open-items",
    "api/person_data_domains.py::page_domains": "/api/person-data-domains/page",
    "api/persons.py::list_persons": "/api/persons",
    "api/persons.py::page_persons": "/api/persons/page",
    "api/tenant_profiles.py::list_tenant_profiles": "/api/tenant-profiles",
    "api/vendors.py::list_vendors": "/api/vendors",
    "api/weg_settlements.py::input_owners": "/api/weg-settlements/{run_id}/input-owners",
    "repositories/special_levy_repo.py::SpecialLevyRepository.allocations": "/api/special-levies",
    "services/access_coverage_labels.py::_named": "names the entries of an access stand, which run by kind and id",
    "services/access_coverage_labels.py::_person": "names the entries of an access stand, which run by kind and id",
    "services/bank_import_service.py::BankImportService._suggestions": "/api/bank-transactions",
    "services/document_mail_service.py::DocumentMailService.recipient": "/api/mail/{kind}/{document_id}",
    "services/document_mail_service.py::DocumentMailService.resolve": "/api/mail/{kind}/{document_id}",
    "services/dunning_batch_service.py::DunningBatchService.preview": "/api/dunning/batch/preview",
    "services/letter_service.py::LetterService._documents": "/api/letters/documents",
    "services/meeting_service.py::MeetingService._invitation_owners": "/api/mail/{kind}/{document_id}",
    "services/meeting_service.py::MeetingService.invitation_blocker": "/api/mail/{kind}/{document_id}",
    "services/payment_service.py::PaymentService.deposits": "/api/payments/deposits",
    "services/person_data_domain_service.py::<module>": "/api/person-data-domains/page",
    "services/sepa_service.py::SepaService.account": "/api/payments/sepa/accounts/{bank_id}",
    "services/sepa_service.py::SepaService.prepare": "/api/payments/sepa/accounts/{bank_id}",
    "repositories/lease_agreement_repo.py::tenant_name_order": "the definition for a lease",
    "repositories/owner_profile_repo.py::OwnerProfileRepository.ids_in_name_order": "the definition for owner ids",
    "repositories/reserve_ledger_repo.py::ReserveLedgerRepository.display_entries": "names the owner of an entry; the ledger runs by date",
    "services/letter_service.py::LetterService.variables": "landlords of a letter or contract: test_letters.py::test_coowners_stand_in_a_lease_contract_as_landlords_by_name",
}
# Functions that read the name columns themselves, with the reason. A name for a list comes from `person_name`.
BY_HAND = {
    "api/owner_profiles.py::page_owners": "columns of the search",
    "api/persons.py::page_persons": "columns of the search",
    "api/persons.py::update_person": "writes the columns",
    "api/persons.py::_to_out": "the person itself",
    "core/scrub.py::scrub": "names of log fields",
    "engine/dsgvo.py::is_anonymized": "erasure",
    "services/dsgvo_service.py::DsgvoService.export_person_data": "the person itself",
    "services/master_creation_service.py::create_person": "writes the columns",
    "services/master_import_service.py::<module>": "columns of the import file",
    "services/master_import_service.py::parse_csv": "columns of the import file",
    "services/master_import_service.py::MasterImportService.apply": "writes the columns",
    "services/organization_deletion_service.py::<module>": "erasure",
    "services/organization_deletion_service.py::run_deletion": "erasure",
    "services/organization_deletion_service.py::payload_scrubber": "erasure",
    "services/bank_import_service.py::BankImportService._suggestions": "the account holder a receipt is compared with",
    "services/letter_service.py::LetterService.variables": "the landlords' columns for `person_addressee`",
    "services/sepa_service.py::_name": "the debtor of the SEPA file and of the mandate's fingerprint",
    # The addressee of a document or the person in a refusal, one at a time and no list: #1222.
    "repositories/weg_payment_year_repo.py::WegPaymentYearRepository.payment_record": "refusal, #1222",
    "services/document_addressees.py::document_addressees": "document, #1222",
    "services/dunning_service.py::DunningService._person_name": "document, #1222",
    "services/dunning_service.py::DunningService._owner_persons": "document, #1222",
    "services/dunning_service.py::DunningService.resolve_person_name": "document, #1222",
    "services/hausgeld_booking_service.py::HausgeldBookingService.book": "refusal, #1222",
    "services/render_names.py::_person_full_name": "document, #1222",
    "services/weg_settlement_service.py::WegSettlementService._owner_name": "refusal, #1222",
    "services/weg_settlement_service.py::WegSettlementService.reject_paid_amount": "refusal, #1222",
    "services/weg_statement_resolution.py::WegStatementResolutionService._recipients_on": "refusal, #1222",
}
COLUMNS = re.compile(r"\b(first_name|last_name|company_name)\b")


def _sites(source, file):
    """(functions that call a helper, functions that read a name column) of one file, as `file::Class.function`."""
    named, by_hand = set(), set()

    def walk(node, names):
        for child in ast.iter_child_nodes(node):
            inner = [*names, child.name] if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else names
            site = f"{file}::{'.'.join(names) or '<module>'}"
            if isinstance(node, ast.Expr) and isinstance(child, ast.Constant):
                continue  # a docstring
            if isinstance(child, ast.Attribute) and COLUMNS.fullmatch(child.attr) or (
                    isinstance(child, ast.Constant) and isinstance(child.value, str) and COLUMNS.search(child.value)):
                by_hand.add(site)
            if isinstance(child, ast.Call) and ast.unparse(child.func).split(".")[-1] in HELPERS:
                named.add(site)
            walk(child, inner)

    walk(ast.parse(source), [])
    return named, by_hand


def _app_sites():
    named, by_hand = set(), set()
    for path in sorted(APP.rglob("*.py")):
        file = str(path.relative_to(APP))
        if file.startswith("models/") or file == "repositories/person_repo.py":
            continue
        found = _sites(path.read_text(encoding="utf-8"), file)
        named |= found[0]
        by_hand |= found[1]
    return named, by_hand


@pytest.mark.no_db
def test_each_function_that_orders_or_names_people_is_in_a_list_the_guard_reads():
    assert _app_sites()[0] == set(NAMED)
    assert {path for path in NAMED.values() if path.startswith("/")} == set(LISTS) | set(ELSEWHERE)
    for place in ELSEWHERE.values():
        file, test = place.split("::")
        assert f"def {test}(" in (TESTS / file).read_text(encoding="utf-8")


@pytest.mark.no_db
def test_nothing_else_builds_a_name_or_an_order_from_the_name_columns():
    assert _app_sites()[1] == set(BY_HAND)


@pytest.mark.no_db
@pytest.mark.parametrize("source, found", [
    ("def rows():\n    return select(T).order_by(person_name_order(T.person_id))", (True, False)),
    ("def rows():\n    return select(T).order_by(german_order(Person.last_name))", (False, True)),
    ("def rows(p):\n    return f'{p.first_name} {p.last_name}'", (False, True)),
    ("def rows():\n    return text('SELECT p.last_name FROM person p')", (False, True)),
    ("def rows():\n    'Orders by last_name.'\n    return select(T).order_by(T.day)", (False, False))])
def test_the_scan_sees_a_new_list_of_people(source, found):
    assert tuple(bool(sites) for sites in _sites(source, "x.py")) == found


# A row of an answer that refers to a person by one of these fields shows its name on the page.
REFERENCES = {"person_id", "tenant_profile_id", "owner_profile_id", "lease_agreement_id", "vendor_id", "tenant_name",
              "owner_name", "person_name", "recipient_name", "target_name", "last_name", "lease_label"}
# Arrays of such rows that are not lists by name: what orders them.
NOT_BY_NAME = {
    "/api/accounting-scopes/{scope_id} units": "units",
    "/api/attachments items": "newest first",
    "/api/bank-transactions items.suggestions.lines": "payment type and unit",
    "/api/bank-transactions/{transaction_id}/assign payments": "the lines as assigned",
    "/api/cost-entries": "date",
    "/api/dunning": "date",
    "/api/economic-plans addressees": "frozen with the plan, as those of an annual statement",
    "/api/economic-plans lines": "frozen with the plan",
    "/api/leases/{lease_id}/rent-changes": "start",
    "/api/ownership": "start",
    "/api/payments": "date",
    "/api/payments/mietkonto/unit/{unit_id} owners": "start",
    "/api/settlements": "creation",
    "/api/settlements/batch errors": "the leases as requested",
    "/api/settlements/batch skipped": "the leases as requested",
    "/api/tasks items": "due date",
    "/api/weg-settlements owner_results": "frozen with the statement",
    "/api/weg-settlements/{run_id}/paid-advances-derived": "looked up by owner",
}


def _arrays_of_people():
    """The typed arrays of all answers whose rows refer to a person, as `route field.field`.

    Every route that answers a list of its own counts. An array inside an object counts at the first route that answers it,
    and a write only where no read answers such rows.
    """
    spec = app.openapi()
    schemas = spec["components"]["schemas"]

    def resolved(schema):
        return schemas[schema["$ref"].split("/")[-1]] if "$ref" in schema else schema

    def parts(schema):
        return schema.get("anyOf", []) + schema.get("allOf", [])

    def fields(schema):
        schema = resolved(schema)
        return set(schema.get("properties", ())).union(*map(fields, parts(schema)))

    def arrays(schema, trail, seen):
        if schema.get("$ref") in seen:
            return
        seen, schema = seen | {schema.get("$ref", trail)}, resolved(schema)
        for part in parts(schema):
            yield from arrays(part, trail, seen)
        if schema.get("type") == "array":
            if fields(schema["items"]) & REFERENCES:
                yield trail, schema["items"].get("$ref")
            yield from arrays(schema["items"], trail, seen)
        for name, part in schema.get("properties", {}).items():
            yield from arrays(part, (*trail, name), seen)

    def answers(read):
        for path in sorted(spec["paths"]):
            for method, operation in spec["paths"][path].items():
                for code, response in operation["responses"].items() if (method == "get") == read else ():
                    if code.startswith("2"):
                        schema = response.get("content", {}).get("application/json", {}).get("schema", {})
                        yield from ((path, *found) for found in arrays(schema, (), frozenset()))

    found, inside = {}, set()
    for path, trail, rows in answers(read=True):
        if trail not in ((), ("items",)):
            if (rows, trail[-1]) in inside:
                continue
            inside.add((rows, trail[-1]))
        found[" ".join(filter(None, [path, ".".join(trail)]))] = rows
    found |= {" ".join(filter(None, [path, ".".join(trail)])): rows for path, trail, rows in answers(read=False)
              if rows not in found.values()}
    return set(found)


@pytest.mark.no_db
def test_each_typed_list_that_refers_to_people_is_read_by_the_guard_or_says_its_order():
    by_name = {path for path in _arrays_of_people() - set(NOT_BY_NAME)}
    assert by_name == {
        "/api/persons", "/api/persons/page items", "/api/tenant-profiles", "/api/owner-profiles", "/api/owner-profiles/page items",
        "/api/vendors", "/api/leases", "/api/payments/open-items", "/api/payments/deposits", "/api/dunning/batch/preview candidates",
        "/api/bank-transactions items.suggestions", "/api/special-levies allocations", "/api/person-data-domains/page items"}
    assert set(NOT_BY_NAME) <= _arrays_of_people()
