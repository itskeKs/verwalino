import uuid

from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.records import PROPERTY, kind_named


@given(parsers.parse('the manager has {collection} named "{names}"'))
def create_named_records(world, collection, names):
    kind = kind_named(collection)
    # Isolate these records from other scenarios without changing the sort key.
    search = uuid.uuid4().hex
    world.data["page_search"] = search
    for name in names.split(", "):
        body = {kind.name_field: name}
        if kind == PROPERTY:
            body.update(city=search, management_type="WEG")
        else:
            body.update(first_name=search)
        assert world.act("POST", kind.path, json=body).status_code == 201, world.describe_response()


@when(parsers.parse('the manager reads those {collection} two at a time'))
def read_pages(world, collection):
    kind = kind_named(collection)
    params = {"q": world.data["page_search"], "limit": 2}
    pages = []
    for _ in range(3):
        response = world.act("GET", f"{kind.path}/page", params=params)
        assert response.status_code == 200, world.describe_response()
        page = response.json()
        pages.append([item[kind.name_field] for item in page["items"]])
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]
    world.data["pages"] = pages
    world.data["next_cursor"] = page["next_cursor"]


@then(parsers.parse('the pages contain "{first}" then "{second}" then "{third}"'))
def check_pages(world, first, second, third):
    assert world.data["pages"] == [names.split(", ") for names in (first, second, third)]
    assert world.data["next_cursor"] is None
