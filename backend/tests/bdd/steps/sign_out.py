"""Steps for the sign-out feature (issue #741).

The signed-in user is the throw-away identity of ``tests/test_auth_password.py`` (step "a user who is signed in"),
so signing out never touches a shared seed user. A "copy" and a "second device" are further clients: the copy carries
the cookie of the first device, the second device signs in on its own.
"""

from __future__ import annotations

import httpx
from pytest_bdd import given, then, when

from tests.bdd.steps.password import CURRENT_PASSWORD
from tests.bdd.steps.second_factor import finish_sign_in
from tests.bdd.world import target_url


def _new_device(world, request, cookies=None):
    """A client of its own (its own cookie jar), closed when the scenario ends."""
    if target_url():
        device = httpx.AsyncClient(base_url=target_url(), timeout=60)
    else:
        from tests.conftest import _api_test_client

        device = _api_test_client()
    for cookie in (cookies.jar if cookies is not None else ()):
        device.cookies.set(cookie.name, cookie.value)
    request.addfinalizer(lambda: world.run(device.aclose()))
    return device


@given("a copy of the user's session was made")
def session_copied(world, request):
    world.data["copy"] = _new_device(world, request, world.actor.cookies)
    assert world.look(world.data["copy"], "/api/auth/session").status_code == 200


@given("the user is also signed in on a second device")
def signed_in_on_a_second_device(world, request):
    device = _new_device(world, request)
    answer = world.send(device, "POST", "/api/auth/login", json={"email": world.data["email"], "password": CURRENT_PASSWORD})
    answer = finish_sign_in(world, device, answer)
    assert answer.status_code == 200, world.describe_response()
    assert world.look(device, "/api/auth/session").status_code == 200
    world.data["second_device"] = device


@when("the user signs out")
def user_signs_out(world):
    answer = world.act("POST", "/api/auth/logout")
    assert answer.status_code == 204, world.describe_response()


@when("the user signs out on the first device")
def user_signs_out_on_the_first_device(world):
    user_signs_out(world)


@then("the copy of the session is refused")
def copy_is_refused(world):
    answer = world.look(world.data["copy"], "/api/auth/session")
    assert answer.status_code == 401, f"Expected the copied session to be refused; it answered {answer.status_code}"


@then("the first device is no longer signed in")
def first_device_is_signed_out(world):
    answer = world.look(world.actor, "/api/auth/session")
    assert answer.status_code == 401, f"Expected the first device to be signed out; it answered {answer.status_code}"


@then("the second device is still signed in")
def second_device_is_still_signed_in(world):
    answer = world.look(world.data["second_device"], "/api/auth/session")
    assert answer.status_code == 200, f"Expected the second device to stay signed in; it answered {answer.status_code}"
