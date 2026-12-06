"""M1 additive tests -- profile/vendor API endpoints + update endpoints for person/unit.

Tests the additively created endpoints:
  - POST/GET /api/owner-profiles
  - POST/GET /api/tenant-profiles
  - POST/GET /api/vendors
  - PUT /api/persons/{id}
  - PUT /api/units/{id}
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from tests.test_master_import import apply, body, inventory, preview
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client


# ---------------------------------------------------------------------------
# Person update
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_person_update(client_a_admin):
    # Create a person
    resp = await client_a_admin.post("/api/persons", json={
        "first_name": "Udo",
        "last_name": "Testmann",
    })
    assert resp.status_code == 201
    pid = resp.json()["id"]

    # Update
    resp = await client_a_admin.put(f"/api/persons/{pid}", json={
        "last_name": "Geaendert",
        "iban": "DE89370400440532013000",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["last_name"] == "Geaendert"
    assert data["iban"] == "DE89370400440532013000"
    assert data["first_name"] == "Udo"  # unchanged


# ---------------------------------------------------------------------------
# Unit update
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_unit_update(client_a_admin):
    # Create property
    resp = await client_a_admin.post("/api/properties", json={
        "name": "Test Haus Update",
        "management_type": "MIET",
        "mea_denominator": 1_000,
    })
    assert resp.status_code == 201
    prop_id = resp.json()["id"]

    # Create unit
    resp = await client_a_admin.post("/api/units", json={
        "property_id": prop_id,
        "number": "EG-99",
        "usage_type": "WOHNUNG",
        "area": "75.50",
    })
    assert resp.status_code == 201
    unit_id = resp.json()["id"]

    # Update
    resp = await client_a_admin.put(f"/api/units/{unit_id}", json={
        "number": "EG-99a",
        "area": "80.00",
        "mea": "250",  # a whole number; "250.000000" is no longer read (#1058)
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["number"] == "EG-99a"
    assert data["area"] == "80.00"
    assert Decimal(data["mea"]) == 250


@pytest.mark.asyncio
async def test_unit_update_rejects_a_number_over_50_characters(client_a_admin, client_b_admin):
    prop = await client_a_admin.post("/api/properties", json={
        "name": "Musterhaus",
        "management_type": "MIET",
    })
    assert prop.status_code == 201
    unit = await client_a_admin.post("/api/units", json={
        "property_id": prop.json()["id"],
        "number": "1",
        "usage_type": "WOHNUNG",
    })
    assert unit.status_code == 201
    path = f"/api/units/{unit.json()['id']}"
    number = "Ä" * 50

    refused = await client_a_admin.put(path, json={"number": number + "X"})
    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "code": "unit_number_too_long",
        "message": "Die Bezeichnung darf höchstens 50 Zeichen lang sein.",
    }
    assert (await client_a_admin.get(path)).json()["number"] == "1"

    foreign = await client_b_admin.put(path, json={"number": number + "X"})
    assert foreign.status_code == 404

    saved = await client_a_admin.put(path, json={"number": number})
    assert saved.status_code == 200
    assert saved.json()["number"] == number


@pytest.mark.asyncio
async def test_unit_area_accepts_a_decimal_comma_on_create_and_update(client_a_admin):
    property_id = await _new_unit_property(client_a_admin)
    created = await client_a_admin.post("/api/units", json={
        "property_id": property_id, "number": "Area", "usage_type": "WOHNUNG", "area": "75,50",
    })
    assert created.status_code == 201, created.text
    assert created.json()["area"] == "75.50"

    path = f"/api/units/{created.json()['id']}"
    updated = await client_a_admin.put(path, json={"area": "76,25", "heated_area": "70,00"})
    assert updated.status_code == 200, updated.text
    saved = (await client_a_admin.get(path)).json()
    assert (saved["area"], saved["heated_area"]) == ("76.25", "70.00")


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "bad"), [
    ("area", "abc"), ("area", "NaN"), ("area", "100000000,00"), ("heated_area", "75,501"),
])
async def test_invalid_unit_area_is_reported_without_saving(client_a_admin, field, bad):
    property_id = await _new_unit_property(client_a_admin)
    payload = {"property_id": property_id, "number": "Area", "usage_type": "WOHNUNG"}
    refused = await client_a_admin.post("/api/units", json={**payload, field: bad})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == f"invalid_unit_{field}"

    created = await client_a_admin.post("/api/units", json={**payload, "area": "70.00"})
    assert created.status_code == 201, created.text
    path = f"/api/units/{created.json()['id']}"
    refused = await client_a_admin.put(path, json={"location": "Should not save", field: bad})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == f"invalid_unit_{field}"
    saved = (await client_a_admin.get(path)).json()
    assert (saved["location"], saved["area"], saved["heated_area"]) == ("", "70.00", None)


UNIT_NUMBER_CONFLICT = {
    "code": "duplicate_unit_number",
    "message": "Eine Einheit mit dieser Nummer gibt es in diesem Objekt schon.",
}


async def _new_unit_property(client):
    response = await client.post("/api/properties", json={"name": "Musterhaus", "management_type": "MIET"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _post_unit(client, property_id, number):
    return await client.post("/api/units", json={
        "property_id": property_id, "number": number, "usage_type": "WOHNUNG",
    })


@pytest.mark.asyncio
async def test_a_propertys_units_are_listed_by_number_in_natural_order_on_every_read(client_a_admin):
    property_id = await _new_unit_property(client_a_admin)
    for number in ("WE 10", "G1", "2", "WE 2", "1", "10"):
        assert (await _post_unit(client_a_admin, property_id, number)).status_code == 201
    for _ in range(2):
        listed = await client_a_admin.get("/api/units", params={"property_id": property_id})
        assert listed.status_code == 200, listed.text
        assert [unit["number"] for unit in listed.json()] == ["1", "2", "10", "G1", "WE 2", "WE 10"]


@pytest.mark.asyncio
async def test_units_with_the_same_number_come_back_by_ascending_id(rent_world, rent_db):
    from sqlalchemy import text
    from app.repositories.unit_repo import UnitRepository
    from tests.test_csv_exports import tied_scan
    keys = sorted((uuid.uuid4() for _ in range(3)), reverse=True)  # inserted largest first
    for key in keys:
        await rent_db.execute(text("""INSERT INTO unit(id,organization_id,property_id,number,usage_type)
            VALUES (:id,:org,:property,'WE 3','WOHNUNG')"""), {"id": key, "org": rent_world["org"], "property": rent_world["property"]})
    # Rows come back in the order they were written, as a read without a unique last key may return them on any plan:
    # with the primary key index the unordered read happens to hand back tied rows by id and would pass too.
    await tied_scan(rent_db)
    listed = await UnitRepository(rent_db, rent_world["org"]).list_by_property(rent_world["property"])
    assert [unit.id for unit in listed if unit.number == "WE 3"] == sorted(keys)
    assert listed[0].number == "1"


@pytest.mark.asyncio
async def test_units_with_the_same_number_hand_the_spare_cents_to_the_smallest_ids_on_every_call(rent_world, rent_db):
    """Ties come back by ascending id, so `distribute_amount` (spare cents by input order, ADR-0005) is repeatable.

    The settlement, plan and addressee computations take the units of `SettlementRunRepository.units_for_property`
    in the order it returns them. This reads the repository order together with `distribute_amount`: a caller test
    would need a whole settlement fixture. The API refuses a second unit with a number (409); legacy rows can
    still hold one, inserted here directly.
    """
    from decimal import Decimal
    from sqlalchemy import text
    from app.engine.rounding import distribute_amount
    from app.repositories.settlement_repo import SettlementRunRepository
    from tests.test_csv_exports import tied_scan
    keys = sorted((uuid.uuid4() for _ in range(3)), reverse=True)  # inserted largest first
    for key in keys:
        await rent_db.execute(text("""INSERT INTO unit(id,organization_id,property_id,number,usage_type)
            VALUES (:id,:org,:property,'0','WOHNUNG')"""), {"id": key, "org": rent_world["org"], "property": rent_world["property"]})
    await tied_scan(rent_db)
    repository = SettlementRunRepository(rent_db, rent_world["org"])
    for _ in range(3):
        units = await repository.units_for_property(rent_world["property"])
        # The three legacy duplicates tie on the number and come first, by ascending id; the unit "1" follows.
        assert [unit.id for unit in units[:3]] == sorted(keys)
        assert units[3].id == rent_world["unit"]
        # 0,02 over four equal weights leaves two spare cents: they go to the first two units in the list.
        cents = distribute_amount(Decimal("0.02"), [Decimal(1)] * len(units))
        assert {unit.id for unit, cent in zip(units, cents) if cent} == set(sorted(keys)[:2])


def _assert_unit_number_conflict(response):
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == UNIT_NUMBER_CONFLICT


@pytest.mark.asyncio
@pytest.mark.parametrize("number", ["Wohnung 1", "wOHNUNG 1", "  Wohnung\t 1  ", "Wohnung １"])
async def test_unit_creation_rejects_an_equivalent_number_in_the_same_property(client_a_admin, number):
    property_id = await _new_unit_property(client_a_admin)
    original = await _post_unit(client_a_admin, property_id, "Wohnung 1")
    assert original.status_code == 201, original.text

    _assert_unit_number_conflict(await _post_unit(client_a_admin, property_id, number))
    units = await client_a_admin.get("/api/units", params={"property_id": property_id})
    assert units.json() == [original.json()]


@pytest.mark.asyncio
async def test_the_same_number_is_allowed_in_different_properties_and_organizations(client_a_admin, client_b_admin):
    for client in (client_a_admin, client_a_admin, client_b_admin):
        response = await _post_unit(client, await _new_unit_property(client), "Wohnung 1")
        assert response.status_code == 201, response.text


@pytest.mark.asyncio
async def test_only_one_concurrent_create_of_the_same_unit_number_succeeds(client_a_admin):
    property_id = await _new_unit_property(client_a_admin)
    responses = await asyncio.gather(
        _post_unit(client_a_admin, property_id, "Wohnung 1"),
        _post_unit(client_a_admin, property_id, " wohnung  1 "),
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    _assert_unit_number_conflict(next(response for response in responses if response.status_code == 409))


@pytest.mark.asyncio
async def test_unit_rename_rejects_an_existing_number_but_allows_its_own_number(client_a_admin):
    property_id = await _new_unit_property(client_a_admin)
    existing = await _post_unit(client_a_admin, property_id, "Wohnung 1")
    other = await _post_unit(client_a_admin, property_id, "Wohnung 2")
    assert existing.status_code == other.status_code == 201
    path = f"/api/units/{other.json()['id']}"

    refused = await client_a_admin.put(path, json={"number": " wohnung  1 ", "location": "Not saved"})
    _assert_unit_number_conflict(refused)
    assert (await client_a_admin.get(path)).json() == other.json()

    saved = await client_a_admin.put(path, json={"number": "wohnung 2", "location": "Südflügel"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["number"] == "wohnung 2"
    assert saved.json()["location"] == "Südflügel"


@pytest.mark.asyncio
@pytest.mark.parametrize("existing_property", [True, False], ids=["existing-unit", "same-csv"])
async def test_master_import_rolls_back_all_rows_on_a_duplicate_unit_number(client_a_admin, existing_property):
    rows = [
        {"kind": "property", "key": "P1", "name": "CSV-Musterhaus", "management_type": "MIET"},
        {"kind": "person", "key": "C1", "last_name": "Beispiel"},
        {"kind": "unit", "key": "U1", "property_key": "P1", "number": "Wohnung 1", "usage_type": "WOHNUNG"},
    ]
    target_property = "P1"
    if existing_property:
        target_property = await _new_unit_property(client_a_admin)
        original = await _post_unit(client_a_admin, target_property, "Wohnung 1")
        assert original.status_code == 201, original.text
    rows.append({
        **rows[-1], "key": "U2", "property_key": target_property, "number": " wohnung  1 ",
    })
    before = await inventory(client_a_admin)
    value = body(rows)
    projected = await preview(client_a_admin, value)
    assert projected["errors"] == []

    _assert_unit_number_conflict(await apply(client_a_admin, value, projected))
    assert await inventory(client_a_admin) == before


# ---------------------------------------------------------------------------
# Owner profile CRUD
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_owner_profile_crud(client_a_admin):
    # Create a person first
    resp = await client_a_admin.post("/api/persons", json={
        "first_name": "Eigent",
        "last_name": "Uemer",
    })
    assert resp.status_code == 201
    person_id = resp.json()["id"]

    # Create owner profile
    resp = await client_a_admin.post("/api/owner-profiles", json={
        "person_id": person_id,
        "notes": "Haupteigentuemer",
    })
    assert resp.status_code == 201
    profile = resp.json()
    assert profile["person_id"] == person_id
    assert profile["notes"] == "Haupteigentuemer"

    # List all
    resp = await client_a_admin.get("/api/owner-profiles")
    assert resp.status_code == 200
    profiles = resp.json()
    assert any(p["id"] == profile["id"] for p in profiles)

    # Filter by person
    resp = await client_a_admin.get(f"/api/owner-profiles?person_id={person_id}")
    assert resp.status_code == 200
    assert len(resp.json()) >= 1


# ---------------------------------------------------------------------------
# Tenant profile CRUD
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_tenant_profile_crud(client_a_admin):
    resp = await client_a_admin.post("/api/persons", json={
        "first_name": "Miet",
        "last_name": "Erin",
    })
    assert resp.status_code == 201
    person_id = resp.json()["id"]

    resp = await client_a_admin.post("/api/tenant-profiles", json={
        "person_id": person_id,
    })
    assert resp.status_code == 201
    profile = resp.json()
    assert profile["person_id"] == person_id

    resp = await client_a_admin.get("/api/tenant-profiles")
    assert resp.status_code == 200
    assert any(p["id"] == profile["id"] for p in resp.json())


# ---------------------------------------------------------------------------
# Vendor CRUD
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_vendor_crud(client_a_admin):
    resp = await client_a_admin.post("/api/persons", json={
        "first_name": "Dienst",
        "last_name": "Leister",
        "company_name": "Klempner GmbH",
    })
    assert resp.status_code == 201
    person_id = resp.json()["id"]

    resp = await client_a_admin.post("/api/vendors", json={
        "person_id": person_id,
        "tax_id": "12345/67890",
        "vat_id": "DE123456789",
    })
    assert resp.status_code == 201
    vendor = resp.json()
    assert vendor["person_id"] == person_id
    assert vendor["tax_id"] == "12345/67890"

    resp = await client_a_admin.get("/api/vendors")
    assert resp.status_code == 200
    assert any(v["id"] == vendor["id"] for v in resp.json())


# ---------------------------------------------------------------------------
# Tenant isolation: Org B cannot see Org A profiles
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_profile_tenant_isolation(client_a_admin, client_b_admin):
    # Create person + owner profile in org A
    resp = await client_a_admin.post("/api/persons", json={
        "first_name": "Iso",
        "last_name": "Lation",
    })
    person_id = resp.json()["id"]

    resp = await client_a_admin.post("/api/owner-profiles", json={
        "person_id": person_id,
    })
    assert resp.status_code == 201
    profile_id = resp.json()["id"]

    # Org B should not see it
    resp = await client_b_admin.get("/api/owner-profiles")
    assert resp.status_code == 200
    assert not any(p["id"] == profile_id for p in resp.json())


@pytest.mark.asyncio
async def test_t55_vendor_edit_end_and_identity(client_a_admin, client_a_readonly, client_b_admin):
    person = await client_a_admin.post('/api/persons', json={'last_name': 'T55 Werkstatt'})
    assert person.status_code == 201
    created = await client_a_admin.post('/api/vendors', json={'person_id': person.json()['id'], 'notes': 'Alt'})
    assert created.status_code == 201
    vendor = created.json()
    url = f"/api/vendors/{vendor['id']}"
    changed = await client_a_admin.put(url, json={'tax_id': 'TEST-55', 'notes': 'Neu', 'is_active': False})
    assert changed.status_code == 200, changed.text
    listed = await client_a_admin.get('/api/vendors', params={'person_id': person.json()['id']})
    saved = next(row for row in listed.json() if row['id'] == vendor['id'])
    assert saved['person_id'] == vendor['person_id']
    assert (saved['tax_id'], saved['notes'], saved['is_active']) == ('TEST-55', 'Neu', False)
    assert (await client_a_readonly.put(url, json={'notes': 'no'})).status_code == 403
    assert (await client_b_admin.put(url, json={'notes': 'no'})).status_code == 404
    assert (await client_a_admin.put(url, json={'person_id': person.json()['id']})).status_code == 422


@pytest.mark.asyncio
async def test_t55_management_mandate_edit_and_end(client_a_admin, client_a_readonly):
    created = await client_a_admin.post('/api/mandates', json={'mandate_type': 'MIET', 'label': 'T55 Alt', 'start_date': '2026-01-01'})
    assert created.status_code == 201, created.text
    original = created.json()
    url = f"/api/mandates/{original['id']}"
    changed = await client_a_admin.patch(url, json={'label': 'T55 Neu', 'end_date': '2026-10-31'})
    assert changed.status_code == 200, changed.text
    saved = (await client_a_admin.get(url)).json()
    assert saved['label'] == 'T55 Neu'
    assert saved['end_date'] == '2026-10-31'
    assert saved['start_date'] == original['start_date']
    assert (await client_a_admin.patch(url, json={'end_date': '2025-12-31'})).status_code == 422
    assert (await client_a_readonly.patch(url, json={'label': 'no'})).status_code == 403
    assert (await client_a_admin.get(url)).json() == saved


@pytest.mark.asyncio
async def test_t55_property_optional_building_fields_persist_and_clear(client_a_admin):
    created = await client_a_admin.post('/api/properties', json={'name': 'T55 Haus', 'management_type': 'MIET', 'construction_year': 1984, 'total_area': '1234.56'})
    assert created.status_code == 201, created.text
    prop = created.json()
    assert prop['construction_year'] == 1984
    assert prop['total_area'] == '1234.56'
    changed = await client_a_admin.put(f"/api/properties/{prop['id']}", json={'construction_year': 1990, 'total_area': '2345.67'})
    assert changed.status_code == 200, changed.text
    saved = (await client_a_admin.get(f"/api/properties/{prop['id']}")).json()
    assert (saved['construction_year'], saved['total_area']) == (1990, '2345.67')
    cleared = await client_a_admin.put(f"/api/properties/{prop['id']}", json={'construction_year': None, 'total_area': None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()['construction_year'] is None
    assert cleared.json()['total_area'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('fields', [{'construction_year': 0}, {'construction_year': 10000}, {'construction_year': True}, {'total_area': 'NaN'}, {'total_area': 'Infinity'}, {'total_area': '-1'}, {'total_area': '1.001'}, {'total_area': 1.5}])
async def test_t55_property_rejects_invalid_building_values(client_a_admin, fields):
    response = await client_a_admin.post('/api/properties', json={'name': 'T55 Ungültig', 'management_type': 'MIET', **fields})
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_t55_vendor_read_only_contact_grant_is_not_prepare(client_a_admin, client_a_clerk, seed_data):
    from tests.test_person_source_access import contact, audience
    from tests.test_property_source_enforcement import synthetic_enforcement
    person = await contact(client_a_admin)
    created = await client_a_admin.post('/api/vendors', json={'person_id': person, 'notes': 'Original source'})
    assert created.status_code == 201, created.text
    vendor_id = created.json()['id']
    async with synthetic_enforcement(seed_data):
        domain, grant_id = await audience(client_a_admin, person, seed_data['user_a_clerk_id'], ('read',))
        visible = await client_a_clerk.get('/api/vendors', params={'person_id': person})
        assert visible.status_code == 200 and len(visible.json()) == 1
        refused = await client_a_clerk.put(f'/api/vendors/{vendor_id}', json={'notes': 'Unauthorized'})
        assert refused.status_code == 404, refused.text
        assert (await client_a_admin.post(f'/api/person-data-domains/{domain}/grants/{grant_id}/revoke')).status_code == 204
        assert (await client_a_clerk.put(f'/api/vendors/{vendor_id}', json={'is_active': False})).status_code == 404
    saved = next(row for row in (await client_a_admin.get('/api/vendors', params={'person_id': person})).json() if row['id'] == vendor_id)
    assert saved['notes'] == 'Original source' and saved['is_active'] is True


@pytest.mark.asyncio
async def test_t55_bound_mandate_label_only_preserves_financial_period(rent_world, rent_db):
    import uuid
    from sqlalchemy import text
    w = rent_world
    async with api_client(w) as api:
        created = await api.post('/api/mandates', json={'mandate_type': 'MIET', 'label': 'T55 Gebunden', 'start_date': '2026-01-01'})
        assert created.status_code == 201, created.text
        mandate_id = created.json()['id']
    await rent_db.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,management_mandate_id,
        scope_type,label,valid_from,valid_to,whole_property,origin,created_by)
        VALUES (:id,:org,:property,:mandate,'MIET','T55 protected period','2026-01-01','2026-12-31',true,'REVIEWED',:admin)"""),
        {**w, 'id': uuid.uuid4(), 'mandate': uuid.UUID(mandate_id)})
    await rent_db.commit()
    async with api_client(w) as api:
        url = f'/api/mandates/{mandate_id}'
        renamed = await api.patch(url, json={'label': 'T55 Nur Name'})
        assert renamed.status_code == 200, renamed.text
        original = (await api.get(url)).json()
        refused = await api.patch(url, json={'end_date': '2026-10-31'})
        assert refused.status_code == 409, refused.text
        assert (await api.get(url)).json() == original


@pytest.mark.asyncio
async def test_t55_live_role_downgrade_blocks_property_and_mandate_edits(rent_world, rent_db):
    from sqlalchemy import text
    w = rent_world
    async with api_client(w) as api:
        created = await api.post('/api/mandates', json={'mandate_type': 'MIET', 'label': 'T55 Live', 'start_date': '2026-01-01'})
        assert created.status_code == 201, created.text
        url = f"/api/mandates/{created.json()['id']}"
        await rent_db.execute(text("UPDATE membership SET role='READ_ONLY' WHERE organization_id=:org AND user_id=:admin"), w)
        await rent_db.commit()
        assert (await api.patch(url, json={'label': 'No longer authorized'})).status_code == 403
        assert (await api.put(f"/api/properties/{w['property']}", json={'construction_year': 1984})).status_code == 403
        assert (await api.get(url)).json()['label'] == 'T55 Live'


@pytest.mark.asyncio
async def test_property_state_persists_clears_and_stays_organization_isolated(client_a_admin, client_b_admin):
    response = await client_a_admin.post('/api/properties', json={
        'name': 'Bayerisches Mietobjekt', 'management_type': 'MIET', 'federal_state': 'BY'})
    assert response.status_code == 201, response.text
    prop = response.json()
    assert prop['federal_state'] == 'BY'
    assert (await client_a_admin.get(f"/api/properties/{prop['id']}")).json()['federal_state'] == 'BY'
    for method in ('get', 'put'):
        kwargs = {'json': {'federal_state': 'HE'}} if method == 'put' else {}
        assert (await getattr(client_b_admin, method)(f"/api/properties/{prop['id']}", **kwargs)).status_code == 404
    changed = await client_a_admin.put(f"/api/properties/{prop['id']}", json={'federal_state': 'HE'})
    assert changed.json()['federal_state'] == 'HE'
    cleared = await client_a_admin.put(f"/api/properties/{prop['id']}", json={'federal_state': None})
    assert cleared.json()['federal_state'] is None
    legacy = await client_a_admin.post('/api/properties', json={'name': 'Nationwide', 'management_type': 'MIET'})
    assert legacy.json()['federal_state'] is None
    invalid = await client_a_admin.put(f"/api/properties/{prop['id']}", json={'federal_state': 'Bayern'})
    assert invalid.status_code == 422
    assert (await client_a_admin.get(f"/api/properties/{prop['id']}")).json()['federal_state'] is None
