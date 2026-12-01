"""Trying many taken sign-in addresses one after the other (issues #562, #940)."""
import uuid
from datetime import datetime, timedelta, timezone

from pytest_bdd import parsers, then, when

from tests.bdd.steps.user_invitation import discard_invitation

SIGNIN_ADDRESS_TAKEN = {"detail": "Diese E-Mail-Adresse kann nicht verwendet werden."}
# The documented wait after 20 refusals, the same for creating and inviting: ten minutes.
WAIT_MINUTES = 10


def create_user(world, administrator, email):
    return world.send(administrator, "POST", "/api/users", json={
        "email": email, "password": "probed-address-password", "display_name": "Probe", "role": "CLERK",
    })


def invite_user(world, administrator, email):
    return world.send(administrator, "POST", "/api/users/invitations", json={"email": email, "role": "CLERK"})


def probe(world, monkeypatch, organization, count, owner, attempt):
    from app.core import rate_limit

    # A deterministic clock: the wait is observed without waiting.
    world.data["creation_clock"] = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(rate_limit, "utcnow", lambda: world.data["creation_clock"])
    staff = world.send(world.administrator_of(owner), "GET", "/api/users")
    assert staff.status_code == 200, world.describe_response()
    addresses = [user["email"] for user in staff.json()]
    prober = world.administrator_of(organization)
    world.data["probe_answers"] = [attempt(world, prober, addresses[index % len(addresses)]) for index in range(count)]


@when(parsers.parse('the administrator of "{organization}" tries {count:d} times to create a user with an address of "{owner}"'))
def probe_taken_addresses(world, monkeypatch, organization, count, owner):
    probe(world, monkeypatch, organization, count, owner, create_user)


@when(parsers.parse('the administrator of "{organization}" tries {count:d} times to invite an address of "{owner}"'))
def probe_taken_invitations(world, monkeypatch, organization, count, owner):
    probe(world, monkeypatch, organization, count, owner, invite_user)


@then(parsers.parse("the first {count:d} attempts are refused with the generic receipt"))
def first_attempts_refused_generically(world, count):
    answers = world.data["probe_answers"][:count]
    assert len(answers) == count
    assert [(answer.status_code, answer.json()) for answer in answers] == [(409, SIGNIN_ADDRESS_TAKEN)] * count


@then(parsers.parse("the remaining {count:d} attempts are refused with a request to wait"))
def remaining_attempts_wait(world, count):
    answers = world.data["probe_answers"][-count:]
    assert len(answers) == count
    for answer in answers:
        assert answer.status_code == 429, f"{answer.status_code}: {answer.text[:200]}"
        assert answer.json()["detail"].startswith("Zu viele"), answer.text
        assert answer.headers["Retry-After"] == str(WAIT_MINUTES * 60)


@then(parsers.parse('the administrator of "{organization}" can create a user with a free address'))
def administrator_creates_user(world, organization):
    answer = create_user(world, world.administrator_of(organization), f"free-{uuid.uuid4().hex[:10]}@example.test")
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
