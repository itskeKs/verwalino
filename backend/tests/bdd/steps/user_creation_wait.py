"""Trying many taken sign-in addresses one after the other (issues #562, #940)."""
import uuid
from datetime import datetime, timedelta, timezone

from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.user_invitation import discard_invitation

SIGNIN_ADDRESS_TAKEN = {"detail": "Diese E-Mail-Adresse kann nicht verwendet werden."}
# The documented wait after 20 refusals, the same for creating and inviting: ten minutes.
WAIT_MINUTES = 10


def free_address():
    return f"free-{uuid.uuid4().hex[:10]}@example.test"


def create_user(world, administrator, email):
    return world.send(administrator, "POST", "/api/users", json={
        "email": email, "password": "probed-address-password", "display_name": "Probe", "role": "CLERK",
    })


def invite_user(world, administrator, email):
    return world.send(administrator, "POST", "/api/users/invitations", json={"email": email, "role": "CLERK"})


def try_taken_addresses(world, prober, count, owner, attempt):
    staff = world.send(world.administrator_of(owner), "GET", "/api/users")
    assert staff.status_code == 200, world.describe_response()
    addresses = [user["email"] for user in staff.json()]
    return [attempt(world, prober, addresses[index % len(addresses)]) for index in range(count)]


def probe(world, monkeypatch, organization, count, owner, attempt):
    from app.core import rate_limit

    # A deterministic clock: the wait is observed without waiting.
    world.data["creation_clock"] = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(rate_limit, "utcnow", lambda: world.data["creation_clock"])
    world.data["probe_answers"] = try_taken_addresses(world, world.administrator_of(organization), count, owner, attempt)


@when(parsers.parse('the administrator of "{organization}" tries {count:d} times to create a user with an address of "{owner}"'))
def probe_taken_addresses(world, monkeypatch, organization, count, owner):
    probe(world, monkeypatch, organization, count, owner, create_user)


@when(parsers.parse('the administrator of "{organization}" tries {count:d} times to invite an address of "{owner}"'))
def probe_taken_invitations(world, monkeypatch, organization, count, owner):
    probe(world, monkeypatch, organization, count, owner, invite_user)


@given(parsers.parse('"{organization}" has a second administrator'))
def has_second_administrator(world, request, organization):
    from tests.bdd.steps.browser_common import signed_in_client

    email, password = f"second-admin-{uuid.uuid4().hex[:10]}@example.test", "second-administrator-password"
    created = world.send(world.administrator_of(organization), "POST", "/api/users", json={
        "email": email, "password": password, "display_name": "Second administrator", "role": "OWNER_ADMIN",
    })
    assert created.status_code == 201, world.describe_response()
    client = signed_in_client(world, email, password)
    request.addfinalizer(lambda: world.run(client.aclose()))
    world.data["second_administrator"] = client


@when(parsers.parse('the second administrator of "{organization}" tries {count:d} times to create a user with an address of "{owner}"'))
def second_administrator_probes(world, organization, count, owner):
    answers = try_taken_addresses(world, world.data["second_administrator"], count, owner, create_user)
    world.data["probe_answers"] += answers


@then(parsers.parse("the first {count:d} attempts are refused with the generic receipt"))
def first_attempts_refused_generically(world, count):
    answers = world.data["probe_answers"][:count]
    assert len(answers) == count
    assert [(answer.status_code, answer.json()) for answer in answers] == [(409, SIGNIN_ADDRESS_TAKEN)] * count


def assert_request_to_wait(answer):
    assert answer.status_code == 429, f"{answer.status_code}: {answer.text[:200]}"
    assert answer.json()["detail"].startswith("Zu viele"), answer.text
    assert answer.headers["Retry-After"] == str(WAIT_MINUTES * 60)


@then(parsers.parse("the remaining {count:d} attempts are refused with a request to wait"))
def remaining_attempts_wait(world, count):
    answers = world.data["probe_answers"][-count:]
    assert len(answers) == count
    for answer in answers:
        assert_request_to_wait(answer)


@then(parsers.parse('the administrator of "{organization}" has to wait before creating a user'))
def administrator_has_to_wait(world, organization):
    assert_request_to_wait(create_user(world, world.administrator_of(organization), free_address()))


@then(parsers.parse('the second administrator of "{organization}" has to wait before creating a user'))
def second_administrator_has_to_wait(world, organization):
    assert_request_to_wait(create_user(world, world.data["second_administrator"], free_address()))


@then(parsers.parse('the administrator of "{organization}" can create a user with a free address'))
def administrator_creates_user(world, organization):
    answer = create_user(world, world.administrator_of(organization), free_address())
    assert answer.status_code == 201, world.describe_response()


@then(parsers.parse('the second administrator of "{organization}" can create a user with a free address'))
def second_administrator_creates_user(world, organization):
    answer = create_user(world, world.data["second_administrator"], free_address())
    assert answer.status_code == 201, world.describe_response()


@then(parsers.parse('the administrator of "{organization}" can invite a free address'))
def administrator_invites(world, request, organization):
    email = f"free-{uuid.uuid4().hex[:10]}@example.test"
    request.addfinalizer(lambda: discard_invitation(email))
    answer = invite_user(world, world.administrator_of(organization), email)
    assert answer.status_code == 201, world.describe_response()


@when("the waiting period of the sign-in address attempts has elapsed")
def creation_wait_has_elapsed(world):
    world.data["creation_clock"] += timedelta(minutes=WAIT_MINUTES)
