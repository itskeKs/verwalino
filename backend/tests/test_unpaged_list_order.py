"""Unpaged lists answer names in German order and unit numbers in natural order (#1538)."""
import uuid

import pytest
from sqlalchemy import select

from app.core.db import get_tenant_session
from app.models.approved_fact_source import ApprovedFactSource
from app.models.person import Person
from app.models.property_document import PropertyDocument
from app.models.property_document_relation import PropertyDocumentRelation
from app.models.property_rule import PropertyRuleSource
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.repositories.person_repo import PersonRepository
from app.repositories.property_knowledge_query_repo import PropertyKnowledgeQueryRepository
from tests.test_rent_changes import rent_db  # noqa: F401
from tests.test_reserve_ledger import ledger_of, reserve_world

# Byte order would give Adler, Oswald, Zimmermann, Ärmel, Özdemir.
SORTED = ["Adler", "Ärmel", "Oswald", "Özdemir", "Zimmermann"]
MIXED = ["Zimmermann", "Özdemir", "Oswald", "Ärmel", "Adler"]
# Last names that differ only in case, in an umlaut or in ß and ss are one name, and the first name decides:
# adler = Adler, Schafer = Schäfer = SCHÄFER, Strasse = Straße. „ae“, „oe“ and „ue“ are two letters: Mueller and
# Schaefer are names of their own. People who tie on both names come by the plain spelling first.
PEOPLE = [("anton", "Adler"), ("Bernd", "Adler"), ("clara", "adler"), ("Doris", "ADLER"), ("Otto", "Ärmel"),
          ("Karl", "Mueller"), ("Anna", "Müller"), ("zoe", "Müller"), ("Paul", "Ober"), ("Emre", "Öztürk"),
          ("Tom", "Schaefer"), ("Anna", "Schafer"), ("Anna", "Schäfer"), ("Ute", "Schafer"), ("Vera", "SCHÄFER"),
          ("Ida", "Straße"), ("Jan", "Strasse"), ("Anna", "Zimmermann")]
# A company (#1538) with its contact and two people, named as a list that shows the company names them. By what is shown
# the companies stand under their own names; by the contact (Young, Zimmer) they stand last.
COMPANIES = [("Müller Hausbau GmbH", "Zacharias", "Zimmer"), (None, "Anna", "Müller"), (None, "Bernd", "Adler"),
             ("adler & söhne KG", "Yvonne", "Young")]
BY_SHOWN_NAME = ["Bernd Adler", "adler & söhne KG", "Anna Müller", "Müller Hausbau GmbH"]
BY_CONTACT = ["Bernd Adler", "Anna Müller", "adler & söhne KG", "Müller Hausbau GmbH"]


async def _post(client, path, body):
    response = await client.post(path, json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _listed(client, path, ids, **params):
    """The names of the rows of `ids`, in the order the list answers them."""
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    rows = body if isinstance(body, list) else body["items"]
    return [ids[row["id"]] for row in rows if row["id"] in ids]


async def _property(client, name="Sortierhaus", management_type="MIET"):
    return (await _post(client, "/api/properties", {"name": name, "management_type": management_type}))["id"]


@pytest.mark.asyncio
async def test_properties_mandates_bank_accounts_and_meters_come_in_german_order(client_a_admin):
    marker = uuid.uuid4().hex[:8]
    home = await _property(client_a_admin)
    properties, mandates, accounts, meters = {}, {}, {}, {}
    for name in MIXED:
        label = f"{name} {marker}"
        properties[await _property(client_a_admin, label)] = name
        mandates[(await _post(client_a_admin, "/api/mandates", {
            "mandate_type": "MIET", "label": label, "start_date": "2026-01-01"}))["id"]] = name
        accounts[(await _post(client_a_admin, "/api/bank-accounts", {
            "property_id": home, "account_type": "RUECKLAGE", "label": label}))["id"]] = name
        meters[(await _post(client_a_admin, "/api/meters", {
            "property_id": home, "meter_number": label, "meter_type": "Kaltwasser"}))["id"]] = name

    assert await _listed(client_a_admin, "/api/properties", properties) == SORTED
    assert await _listed(client_a_admin, "/api/mandates", mandates) == SORTED
    assert await _listed(client_a_admin, "/api/bank-accounts", accounts) == SORTED
    assert await _listed(client_a_admin, "/api/meters", meters) == SORTED
    assert await _listed(client_a_admin, "/api/meters", meters, property_id=home) == SORTED


@pytest.mark.asyncio
async def test_last_names_that_differ_only_in_case_umlauts_or_sharp_s_are_ordered_by_first_name(client_a_admin):
    home = await _property(client_a_admin)
    people, tenants, leases = {}, {}, {}
    for number, (first, last) in enumerate(PEOPLE[1::2][::-1] + PEOPLE[::2], 1):
        person = (await _post(client_a_admin, "/api/persons", {"first_name": first, "last_name": last}))["id"]
        tenant = (await _post(client_a_admin, "/api/tenant-profiles", {"person_id": person}))["id"]
        unit = (await _post(client_a_admin, "/api/units", {
            "property_id": home, "number": str(number), "usage_type": "WOHNUNG"}))["id"]
        lease = (await _post(client_a_admin, "/api/leases", {
            "unit_id": unit, "tenant_profile_id": tenant, "valid_from": "2026-01-01",
            "base_rent": "100.00", "advance_payment": "10.00"}))["id"]
        people[person] = tenants[tenant] = leases[lease] = (first, last)

    assert await _listed(client_a_admin, "/api/persons", people) == PEOPLE
    assert await _listed(client_a_admin, "/api/tenant-profiles", tenants) == PEOPLE
    assert await _listed(client_a_admin, "/api/leases", leases) == PEOPLE


@pytest.mark.asyncio
async def test_units_of_the_whole_organization_come_in_natural_order(client_a_admin):
    home = await _property(client_a_admin)
    units = {(await _post(client_a_admin, "/api/units", {
        "property_id": home, "number": number, "usage_type": "WOHNUNG"}))["id"]: number
        for number in ("10", "2", "1")}

    assert await _listed(client_a_admin, "/api/units", units) == ["1", "2", "10"]


@pytest.mark.asyncio
async def test_units_of_the_reserve_correction_come_in_natural_order(client_a_admin, seed_data):
    world = await reserve_world(client_a_admin, seed_data)
    units = {(await _post(client_a_admin, "/api/units", {
        "property_id": world["property"], "number": number, "usage_type": "WOHNUNG"}))["id"]: number
        for number in ("110", "102", "21")}

    options = (await ledger_of(client_a_admin, world["run"]))["contribution_headroom"]
    assert [units[row["unit_id"]] for row in options if row["unit_id"] in units] == ["21", "102", "110"]


@pytest.mark.asyncio
async def test_lease_lists_of_the_payment_views_follow_the_tenants_names(client_a_admin):
    home = await _property(client_a_admin)
    leases = {}
    for number, name in enumerate(MIXED, 1):
        person = (await _post(client_a_admin, "/api/persons", {"last_name": name}))["id"]
        profile = (await _post(client_a_admin, "/api/tenant-profiles", {"person_id": person}))["id"]
        unit = (await _post(client_a_admin, "/api/units", {
            "property_id": home, "number": str(number), "usage_type": "WOHNUNG"}))["id"]
        lease = (await _post(client_a_admin, "/api/leases", {
            "unit_id": unit, "tenant_profile_id": profile, "valid_from": "2026-01-01",
            "base_rent": "100.00", "advance_payment": "10.00", "deposit": "300.00"}))["id"]
        leases[lease] = name

    year = {"period_start": "2026-01-01", "period_end": "2026-12-31"}
    for path, params in (("/api/payments/deposits", {}), ("/api/payments/open-items", year)):
        response = await client_a_admin.get(path, params=params)
        assert response.status_code == 200, response.text
        rows = response.json()
        assert [leases[row["lease_agreement_id"]] for row in rows if row["lease_agreement_id"] in leases] == SORTED, path


@pytest.mark.asyncio
async def test_owners_and_mail_recipients_are_ordered_by_name(client_a_admin, rent_db, seed_data):  # noqa: F811
    people = {}
    for name in MIXED:
        people[uuid.UUID((await _post(client_a_admin, "/api/persons", {"last_name": name}))["id"])] = name
    owners = {uuid.UUID((await _post(client_a_admin, "/api/owner-profiles", {"person_id": str(person)}))["id"]): name
              for person, name in people.items()}
    org = seed_data["org_a_id"]

    found = await OwnerProfileRepository(rent_db, org).ids_in_name_order(list(owners))
    assert [owners[owner] for owner in found] == SORTED

    rows = (await rent_db.scalars(select(Person).where(Person.id.in_(people)))).all()
    ordered = await PersonRepository(rent_db, org).in_name_order(rows)
    assert [people[person.id] for person in ordered] == SORTED


async def _company_world(client):
    """One profile of each kind and one lease with a deposit for each of `COMPANIES`, every id with its shown name."""
    home = await _property(client)
    world = {kind: {} for kind in ("persons", "tenant-profiles", "owner-profiles", "vendors", "leases")}
    for number, (company, first, last) in enumerate(COMPANIES, 1):
        shown = company or f"{first} {last}"
        person = (await _post(client, "/api/persons", {
            "first_name": first, "last_name": last, "company_name": company}))["id"]
        world["persons"][person] = shown
        profiles = {kind: (await _post(client, f"/api/{kind}", {"person_id": person}))["id"]
                    for kind in ("tenant-profiles", "owner-profiles", "vendors")}
        for kind, profile in profiles.items():
            world[kind][profile] = shown
        unit = (await _post(client, "/api/units", {
            "property_id": home, "number": str(number), "usage_type": "WOHNUNG"}))["id"]
        world["leases"][(await _post(client, "/api/leases", {
            "unit_id": unit, "tenant_profile_id": profiles["tenant-profiles"], "valid_from": "2026-01-01",
            "base_rent": "100.00", "advance_payment": "10.00", "deposit": "300.00"}))["id"]] = shown
    return world


@pytest.mark.asyncio
async def test_a_company_stands_under_its_name_in_the_lists_that_show_it(client_a_admin, rent_db, seed_data):  # noqa: F811
    world = await _company_world(client_a_admin)

    assert await _listed(client_a_admin, "/api/persons", world["persons"]) == BY_SHOWN_NAME
    assert await _listed(client_a_admin, "/api/vendors", world["vendors"]) == BY_SHOWN_NAME
    deposits = (await client_a_admin.get("/api/payments/deposits")).json()
    assert [row["tenant_name"] for row in deposits if row["lease_agreement_id"] in world["leases"]] == BY_SHOWN_NAME

    # The recipients of a document and the owners of an invitation are named by their company.
    people = {uuid.UUID(person): shown for person, shown in world["persons"].items()}
    rows = (await rent_db.scalars(select(Person).where(Person.id.in_(people)))).all()
    ordered = await PersonRepository(rent_db, seed_data["org_a_id"]).in_name_order(rows)
    assert [people[person.id] for person in ordered] == BY_SHOWN_NAME


@pytest.mark.asyncio
async def test_a_list_that_shows_the_contact_only_keeps_the_company_under_its_contact(
        client_a_admin, rent_db, seed_data):  # noqa: F811
    world = await _company_world(client_a_admin)

    for kind in ("tenant-profiles", "owner-profiles", "leases"):
        assert await _listed(client_a_admin, f"/api/{kind}", world[kind]) == BY_CONTACT, kind
    response = await client_a_admin.get("/api/payments/open-items",
                                        params={"period_start": "2026-01-01", "period_end": "2026-12-31"})
    assert response.status_code == 200, response.text
    assert [world["leases"][row["lease_agreement_id"]] for row in response.json()
            if row["lease_agreement_id"] in world["leases"]] == BY_CONTACT

    org = seed_data["org_a_id"]
    owners = {uuid.UUID(owner): shown for owner, shown in world["owner-profiles"].items()}
    found = await OwnerProfileRepository(rent_db, org).ids_in_name_order(list(owners))
    assert [owners[owner] for owner in found] == BY_CONTACT
    people = {uuid.UUID(person): shown for person, shown in world["persons"].items()}
    rows = (await rent_db.scalars(select(Person).where(Person.id.in_(people)))).all()
    ordered = await PersonRepository(rent_db, org).in_name_order(rows, shows_company=False)
    assert [people[person.id] for person in ordered] == BY_CONTACT


def _copy(row, **changes):
    """A new row like `row`, without its generated columns."""
    skipped = {"id", "created_at", "updated_at", "search_vector"}
    values = {column.key: getattr(row, column.key) for column in type(row).__mapper__.column_attrs if column.key not in skipped}
    return type(row)(**values | changes)


@pytest.mark.asyncio
async def test_sources_and_relations_of_the_building_knowledge_follow_the_titles_of_their_documents(approved_knowledge_graph):
    graph = approved_knowledge_graph
    async with get_tenant_session(graph.organization_id) as session:
        async def one(model, *conditions):
            return (await session.scalars(select(model).where(model.property_id == graph.property_id, *conditions))).one()

        main = await one(PropertyDocument, PropertyDocument.title == "Teilungserklärung")
        passage = await one(PropertyRuleSource, PropertyRuleSource.property_rule_id == graph.heating_rule_id)
        fact = await one(ApprovedFactSource, ApprovedFactSource.field_key == "street", ApprovedFactSource.status == "EFFECTIVE")
        relation = await one(PropertyDocumentRelation, PropertyDocumentRelation.status == "SUPERSEDED")
        # The order of the ids is neither the order of the titles nor their byte order.
        added = dict(zip(sorted(uuid.uuid4() for _ in range(3)), ("Zusatz", "Ortsplan", "Änderung")))
        for number, title in added.items():
            session.add(_copy(main, id=number, title=title, content_sha256=f"{number.int:064x}", storage_uri=f"test/{number}.pdf"))
        await session.flush()
        for number in added:
            session.add_all([_copy(passage, property_document_id=number, pdf_page=page) for page in (3, 1)])
            session.add(_copy(fact, property_document_id=number))
            session.add(_copy(relation, target_document_id=number, status="EFFECTIVE"))
        await session.flush()

        repo = PropertyKnowledgeQueryRepository(session, graph.organization_id)
        passages = [(title, source.pdf_page)
                    for source, title in await repo.list_rule_sources(graph.property_id, graph.heating_rule_id)]
        facts = [title for _, title in await repo.list_fact_sources(
            graph.property_id, subject_kind=fact.subject_kind, subject_id=fact.subject_id, field_key=fact.field_key,
            value_fingerprint=fact.value_fingerprint, status=fact.status)]
        relations = await repo.list_document_relations(graph.property_id, ("EFFECTIVE",))
        related = [added.get(row.target_document_id) for row in relations if row.source_document_id == main.id]
        await session.rollback()

    assert passages == [
        ("Änderung", 1), ("Änderung", 3), ("Ortsplan", 1), ("Ortsplan", 3), ("Teilungserklärung", 2), ("Zusatz", 1), ("Zusatz", 3)]
    assert facts == ["Änderung", "Nachtrag", "Ortsplan", "Zusatz"]
    assert related == ["Änderung", "Ortsplan", "Zusatz"]
