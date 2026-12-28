"""Bounded keyset selectors retain duplicate names and reject cursor misuse."""
import random
import uuid

import pytest
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import text

from app.core.config import settings
from app.core.tenant import AuthContext
from app.models.person import Person
from app.repositories.pagination import PageQuery, page_rows

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("collection, field, names, fillers", [
    ("persons", "last_name", ["Adler", "Ärmel", "Oswald", "Özdemir", "Zimmermann"], ["Bauer"] * 47),
    ("properties", "name", ["Adlerhof", "Ärmelweg", "Oswaldstraße", "Özdemirplatz", "Zimmermannhaus"],
     [f"Baumhaus {i:02}" for i in range(1, 48)]),
])
async def test_default_page_ends_at_oswald_and_appends_the_last_two(client_a_admin, collection, field, names, fillers):
    search = uuid.uuid4().hex
    path = f"/api/{collection}"
    ids = set()
    for index, name in enumerate(fillers + names):
        body = {field: name, "city": search}
        if collection == "persons":
            body["first_name"] = f"Anna {index + 1:02}" if index < 47 else "Anna"
            body["company_name"] = search
        else:
            body["management_type"] = "MIET"
        response = await client_a_admin.post(path, json=body)
        assert response.status_code == 201, response.text
        ids.add(response.json()["id"])
    response = await client_a_admin.get(f"{path}/page", params={"q": search})
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["next_cursor"]
    response = await client_a_admin.get(f"{path}/page", params={"q": search, "cursor": first["next_cursor"]})
    assert response.status_code == 200, response.text
    second = response.json()
    assert second["next_cursor"] is None
    assert [row[field] for row in first["items"]] == names[:2] + fillers + names[2:3]
    assert [row[field] for row in second["items"]] == names[3:]
    assert {row["id"] for row in first["items"] + second["items"]} == ids


@pytest.mark.parametrize("names, expected", [
    (["Zimmermann", "Özdemir", "Oswald", "Ärmel", "Adler"],
     [["Adler", "Ärmel"], ["Oswald", "Özdemir"], ["Zimmermann"]]),
    (["Müller"] * 5, [["Müller", "Müller"], ["Müller", "Müller"], ["Müller"]]),
])
async def test_person_pages_follow_german_order_and_break_ties_by_id(migrator_session, seed_data, names, expected):
    auth = AuthContext(seed_data["user_a_admin_id"], seed_data["org_a_id"], "OWNER_ADMIN")
    search = uuid.uuid4().hex
    people = [Person(organization_id=auth.organization_id, first_name=search, last_name=name) for name in names]
    migrator_session.add_all(people)
    await migrator_session.flush()
    cursor = None
    ids = []
    for index, expected_names in enumerate(expected):
        rows, cursor = await page_rows(
            migrator_session, auth, Person, Person.last_name, [Person.first_name], PageQuery(2, search, cursor)
        )
        assert [row.last_name for row in rows] == expected_names
        assert bool(cursor) == (index < len(expected) - 1)
        ids.extend(row.id for row in rows)
    if len(set(names)) == 1:
        assert ids == sorted(person.id for person in people)


async def test_person_page_rejects_a_cursor_signed_for_the_previous_order(client_a_admin, seed_data):
    signer = URLSafeTimedSerializer(settings.session_secret, salt="hv-selector-page-v1")
    cursor = signer.dumps({
        "scope": [str(seed_data["org_a_id"]), str(seed_data["user_a_admin_id"]), "person", "", ""],
        "order": "oswald",
        "id": str(uuid.uuid4()),
    })
    response = await client_a_admin.get("/api/persons/page", params={"cursor": cursor})
    assert response.status_code == 422
    assert response.json()["detail"] == "Die Liste kann an dieser Stelle nicht fortgesetzt werden. Bitte laden Sie die Liste neu."


async def _pages(client, path, search, limit):
    """The rows of every page of `path` matching `search`, followed by their cursors to the end."""
    rows, cursor = [], None
    while True:
        response = await client.get(path, params={
            "q": search, "limit": limit, **({"cursor": cursor} if cursor else {})})
        assert response.status_code == 200, response.text
        page = response.json()
        rows.extend(page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            return rows


@pytest.mark.parametrize("path", ["/api/persons/page", "/api/owner-profiles/page"])
@pytest.mark.parametrize("limit", [1, 2, 3])
async def test_pages_of_people_put_a_company_under_its_name(client_a_admin, path, limit):
    search = uuid.uuid4().hex
    created = {}
    # Two contacts of one company: they follow each other by the contact's name. A company name of blanks is none.
    for company, first, last in [("Müller Hausbau GmbH", "Zacharias", "Zimmer"), (None, "Anna", "Müller"),
                                 (None, "Bernd", "Adler"), ("adler & söhne KG", "Yvonne", "Young"),
                                 ("Müller Hausbau GmbH", "Berta", "Busch"), (" \u00a0 ", "Berta", "Ohm")]:
        response = await client_a_admin.post("/api/persons", json={
            "first_name": f"{first} {search}", "last_name": last, "company_name": company})
        assert response.status_code == 201, response.text
        person = response.json()["id"]
        if path == "/api/owner-profiles/page":
            response = await client_a_admin.post("/api/owner-profiles", json={"person_id": person})
            assert response.status_code == 201, response.text
        created[response.json()["id"]] = (company, last)

    rows = await _pages(client_a_admin, path, search, limit)

    # Every person once: no page repeats or loses one.
    assert sorted(row["id"] for row in rows) == sorted(created)
    assert [created[row["id"]] for row in rows] == [
        (None, "Adler"), ("adler & söhne KG", "Young"), (None, "Müller"), ("Müller Hausbau GmbH", "Busch"),
        ("Müller Hausbau GmbH", "Zimmer"), (" \u00a0 ", "Ohm")]


async def test_the_cursor_of_the_longest_names_is_accepted(client_a_admin):
    search = uuid.uuid4().hex
    letters = random.Random(1538)
    ids = []
    for _ in range(2):
        # Letters in no pattern: a cursor is compressed, and one letter 255 times would say nothing about its length.
        first, last, company = ("".join(letters.choices("abcdefghijklmnopqrstuvwxyzÄÖÜäöüß", k=255)) for _ in range(3))
        response = await client_a_admin.post("/api/persons", json={
            "first_name": search + first[len(search):], "last_name": last, "company_name": company})
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])

    assert sorted(row["id"] for row in await _pages(client_a_admin, "/api/persons/page", search, 1)) == sorted(ids)


@pytest.mark.parametrize("path, table", [("/api/persons/page", "person"), ("/api/owner-profiles/page", "owner_profile"),
                                         ("/api/person-data-domains/page", "person_data_domain")])
async def test_a_page_of_people_rejects_a_cursor_signed_before_companies_stood_under_their_name(
        client_a_admin, seed_data, path, table):
    signer = URLSafeTimedSerializer(settings.session_secret, salt="hv-selector-page-v2")
    cursor = signer.dumps({
        "scope": [str(seed_data["org_a_id"]), str(seed_data["user_a_admin_id"]), table, "", ""],
        "order": "Oswald",
        "id": str(uuid.uuid4()),
    })
    response = await client_a_admin.get(path, params={"cursor": cursor})
    assert response.status_code == 422
    assert response.json()["detail"] == "Die Liste kann an dieser Stelle nicht fortgesetzt werden. Bitte laden Sie die Liste neu."


async def test_property_pages_preserve_equal_names_and_scope(client_a_admin, client_a_clerk, client_b_admin, migrator_session, seed_data):
    prefix = f"Paging-{uuid.uuid4()}"
    expected = []
    for i in range(55):
        ident = uuid.uuid4()
        expected.append(ident)
        await migrator_session.execute(text("INSERT INTO property(id,organization_id,name,street,zip_code,city,management_type) VALUES (:id,:org,:name,'','','','MIET')"), {"id": ident, "org": seed_data["org_a_id"], "name": prefix})
    await migrator_session.commit()
    result = await client_a_admin.get('/api/properties/page', params={"q": prefix})
    assert result.status_code == 200, result.text
    first = result.json()
    assert len(first['items']) == 50 and first['next_cursor']
    result = await client_a_admin.get('/api/properties/page', params={"q": prefix, "cursor": first['next_cursor']})
    assert result.status_code == 200, result.text
    second = result.json()
    assert len(second['items']) == 5 and second['next_cursor'] is None
    assert [item['id'] for item in first['items']+second['items']] == sorted(map(str, expected))
    for client, params in (
        (client_b_admin, {"q": prefix, "cursor": first['next_cursor']}),
        (client_a_clerk, {"q": prefix, "cursor": first['next_cursor']}),
        (client_a_admin, {"q": "changed", "cursor": first['next_cursor']}),
        (client_a_admin, {"q": prefix, "cursor": first['next_cursor']+'x'}),
        (client_a_admin, {"q": prefix, "limit": 201}),
    ):
        assert (await client.get('/api/properties/page', params=params)).status_code == 422
    assert (await client_b_admin.get('/api/properties/page', params={"q": prefix})).json()['items'] == []


@pytest.mark.parametrize('path', ['persons', 'users', 'units'])
async def test_selector_contract_and_invalid_cursor(client_a_admin, path):
    result = await client_a_admin.get(f'/api/{path}/page', params={"limit": 1})
    assert result.status_code == 200, result.text
    assert len(result.json()['items']) <= 1
    assert 'next_cursor' in result.json()
    assert (await client_a_admin.get(f'/api/{path}/page', params={"cursor": "invalid"})).status_code == 422
