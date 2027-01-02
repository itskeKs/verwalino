"""Signing out ends the presented session on the server (issue #741, revision 0215).

The session cookie is a signed token. Before this change the sign-out only cleared the browser's cookie, so a copy of
the token stayed valid until its maximum age. The sign-out now records the token's id in `session_revocation` (kept
in the database until the token's own expiry) and `get_current_user` refuses a revoked token. Other sessions of the
same user are untouched: the user's `session_version` is not advanced, so password-change and deactivation behaviour
and the cooling-off rules that read it stay as they were.

Retention and cleanup (issue #976): a row is kept until the longest a token can verify (the 30-day ceiling of
`session_max_age_seconds`) after its issue, so an operator who raises the maximum age cannot revive a revoked token;
expired rows are removed in bounded batches after the sign-out's own transaction, never inside it.
"""

from __future__ import annotations

import ast
import importlib
import json
import logging
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg2
import pytest
import pytest_asyncio
from itsdangerous import TimestampSigner, URLSafeTimedSerializer
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.db import get_engine, override_engine
from app.core.security import create_session_token, decode_session_token
from tests.conftest import APP_RW_URL, MIGRATOR_SYNC_URL, _api_test_client
from tests.test_auth_hardening import temporary_auth_rows
from tests.test_auth_second_factor import _organization_deletion

PASSWORD = "testpass1234"
COOKIE = settings.session_cookie_name
# The documented ceiling of `session_max_age_seconds`, written out so that the tests do not read the implementation.
THIRTY_DAYS = 30 * 24 * 3600


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def people():
    """Two administrators of two throw-away organizations (A and B)."""
    rows = [
        {"email": f"signout-a-{uuid.uuid4()}@example.test", "role": "OWNER_ADMIN"},
        {"email": f"signout-b-{uuid.uuid4()}@example.test", "role": "OWNER_ADMIN"},
    ]
    with temporary_auth_rows(rows):
        yield rows


@pytest_asyncio.fixture
async def sign_in():
    """Sign a new client in through the real login route; every client is closed afterwards."""
    clients = []

    async def factory(person):
        client = _api_test_client()
        clients.append(client)
        answer = await client.post("/api/auth/login", json={"email": person["email"], "password": PASSWORD})
        assert answer.status_code == 200, answer.text
        assert COOKIE in client.cookies
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest_asyncio.fixture
async def holder():
    """Clients that present a copy of a cookie value, as a thief or a second browser tab would."""
    clients = []

    def factory(token):
        client = _api_test_client(cookies={COOKIE: token} if token is not None else {})
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


def db(sql, params=()):
    """Run a statement as the migrator (sees every organization) and return its rows."""
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else []


def revocations(person):
    return db(
        "SELECT user_id, token_digest, expires_at FROM public.session_revocation WHERE organization_id=%s ORDER BY created_at",
        (str(person["organization_id"]),),
    )


def signed_for(person, **claims):
    """A token for the person that only the signing secret can produce, with exactly the given claims."""
    payload = {"uid": str(person["user_id"]), "oid": str(person["organization_id"]), **claims}
    return URLSafeTimedSerializer(settings.session_secret).dumps(payload, salt="hv-session")


async def refused_everywhere(client):
    """The routes an authenticated request can reach all answer 401 (not a role or validation error)."""
    for path in ("/api/auth/session", "/api/users", "/api/organizations/me"):
        answer = await client.get(path)
        assert answer.status_code == 401, (path, answer.status_code, answer.text)


# ---------------------------------------------------------------------------
# The user check of the issue: copy the cookie, sign out, replay it
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_copied_session_token_is_refused_after_sign_out(people, sign_in, holder):
    client = await sign_in(people[0])
    token = client.cookies[COOKIE]
    thief = holder(token)
    assert (await thief.get("/api/auth/session")).status_code == 200  # the copy works while the session lives

    answer = await client.post("/api/auth/logout")

    assert answer.status_code == 204
    await refused_everywhere(thief)
    # The cookie is cleared in the signing-out browser as before.
    assert COOKIE not in client.cookies


@pytest.mark.asyncio
async def test_a_stolen_cookie_replayed_from_another_client_after_sign_out_is_refused_on_every_attempt(
    people, sign_in, holder
):
    client = await sign_in(people[0])
    token = client.cookies[COOKIE]
    await client.post("/api/auth/logout")
    for _ in range(3):
        await refused_everywhere(holder(token))


@pytest.mark.asyncio
async def test_a_second_session_of_the_same_user_stays_signed_in(people, sign_in):
    first = await sign_in(people[0])
    second = await sign_in(people[0])
    assert first.cookies[COOKIE] != second.cookies[COOKIE]

    assert (await first.post("/api/auth/logout")).status_code == 204

    assert (await second.get("/api/auth/session")).status_code == 200
    assert (await second.get("/api/users")).status_code == 200
    # The generation that password changes and deactivation advance is not touched.
    assert db('SELECT session_version FROM public."user" WHERE id=%s', (str(people[0]["user_id"]),)) == [(0,)]


@pytest.mark.asyncio
async def test_a_session_started_after_the_sign_out_works(people, sign_in):
    first = await sign_in(people[0])
    await first.post("/api/auth/logout")
    again = await sign_in(people[0])
    assert (await again.get("/api/auth/session")).status_code == 200


# ---------------------------------------------------------------------------
# Sign-out is idempotent and never fails for an unusable cookie
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_signing_out_twice_answers_204_both_times_and_records_one_revocation(people, sign_in, holder):
    client = await sign_in(people[0])
    token = client.cookies[COOKIE]
    second_call = holder(token)

    assert (await client.post("/api/auth/logout")).status_code == 204
    again = await second_call.post("/api/auth/logout")

    assert again.status_code == 204
    assert COOKIE in again.headers["set-cookie"] and "Max-Age=0" in again.headers["set-cookie"]
    assert len(revocations(people[0])) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["no cookie", "malformed", "wrong secret", "expired"])
async def test_signing_out_with_an_unusable_cookie_answers_204_clears_the_cookie_and_records_nothing(
    people, holder, kind
):
    person = people[0]
    if kind == "no cookie":
        token = None
    elif kind == "malformed":
        token = "not-a-token"
    elif kind == "wrong secret":
        token = URLSafeTimedSerializer("another-signing-secret").dumps(
            {"uid": str(person["user_id"]), "oid": str(person["organization_id"])}, salt="hv-session"
        )
    else:
        with patch.object(
            TimestampSigner, "get_timestamp", lambda self: int(time.time()) - THIRTY_DAYS - 1
        ):
            token = create_session_token(person["user_id"], person["organization_id"])

    answer = await holder(token).post("/api/auth/logout")

    assert answer.status_code == 204
    assert "Max-Age=0" in answer.headers["set-cookie"]
    assert revocations(person) == []


@pytest.mark.asyncio
async def test_signing_out_with_a_valid_token_of_a_user_that_no_longer_exists_answers_204(people, holder):
    person = people[0]
    token = create_session_token(uuid.uuid4(), person["organization_id"])

    answer = await holder(token).post("/api/auth/logout")

    assert answer.status_code == 204
    assert revocations(person) == []


# ---------------------------------------------------------------------------
# What is stored: a digest, until the token's own expiry
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_the_row_holds_a_digest_never_the_token_and_expires_with_the_token(people, sign_in):
    client = await sign_in(people[0])
    token = client.cookies[COOKIE]
    started = time.time()

    await client.post("/api/auth/logout")

    (user_id, digest, expires_at), = revocations(people[0])
    assert str(user_id) == str(people[0]["user_id"])
    assert len(bytes(digest)) == 32
    assert bytes(digest) not in (token.encode(), token.split(".")[0].encode())
    assert token.encode() not in bytes(digest)
    left = (expires_at - datetime.fromtimestamp(started, timezone.utc)).total_seconds()
    # The longest a token can verify under any permitted maximum age (30 days, not the current 7200 s) after its issue,
    # plus the fixed five-minute clock margin; the token was issued a moment before the sign-out.
    assert THIRTY_DAYS - 60 <= left <= THIRTY_DAYS + 300 + 1


@pytest.mark.asyncio
async def test_the_revocation_lives_in_the_database_and_survives_an_application_restart(people, sign_in, holder):
    client = await sign_in(people[0])
    token = client.cookies[COOKIE]
    await client.post("/api/auth/logout")

    # A restarted application has no memory of the sign-out: a new engine and nothing else carried over.
    old = get_engine()
    fresh = create_async_engine(APP_RW_URL, pool_pre_ping=True)
    override_engine(fresh)
    try:
        await old.dispose()
        await refused_everywhere(holder(token))
    finally:
        await fresh.dispose()
    assert len(revocations(people[0])) == 1


@pytest.mark.asyncio
async def test_a_token_issued_before_the_change_carries_no_id_and_is_still_revocable(people, holder):
    person = people[0]
    # Exactly what the application issued before the change: identities and the generation, no token id.
    legacy = signed_for(person)
    legacy_with_generation = signed_for(person, sv=0)
    assert legacy != legacy_with_generation
    for token in (legacy, legacy_with_generation):
        thief = holder(token)
        assert (await thief.get("/api/auth/session")).status_code == 200  # not signed out by the upgrade
        assert (await holder(token).post("/api/auth/logout")).status_code == 204
        await refused_everywhere(thief)
    # The two legacy tokens are different sessions: one sign-out each, two rows.
    assert len(revocations(person)) == 2


_URL_SAFE = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def other_texts_of_the_same_signature(token):
    """Texts that verify as the very same token although they are not its text: the signature is decoded leniently,
    so extra padding and the three other values of the last character (its two low bits are not part of the
    signature) are accepted too. Only the signature part of the cookie can vary: everything before it is signed."""
    last = token[-1]
    group = _URL_SAFE.index(last) & ~3
    variants = [token + "=", token + "==="]
    variants += [token[:-1] + _URL_SAFE[group + low] for low in range(4) if _URL_SAFE[group + low] != last]
    assert len(variants) == 5
    for variant in variants:
        assert variant != token and decode_session_token(variant) is not None  # the premise: it verifies
    return variants


@pytest_asyncio.fixture
async def token_of(people, sign_in):
    """A token of the first person in the given format: issued before this change (no id) or by this version."""

    async def make(kind):
        if kind == "issued":
            return (await sign_in(people[0])).cookies[COOKIE]
        return signed_for(people[0], **({"sv": 0} if kind == "legacy_with_generation" else {}))

    return make


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["legacy", "legacy_with_generation", "issued"])
async def test_a_signed_out_token_is_refused_in_every_text_that_verifies_as_the_same_signature(
    people, token_of, holder, kind
):
    token = await token_of(kind)
    variants = other_texts_of_the_same_signature(token)
    for variant in variants:
        assert (await holder(variant).get("/api/auth/session")).status_code == 200  # the same session while it lives

    assert (await holder(token).post("/api/auth/logout")).status_code == 204

    for text_of_the_token in (token, *variants):
        await refused_everywhere(holder(text_of_the_token))
    # Signing out again with any of those texts is the same session: no further row, however often it is repeated.
    for variant in variants:
        assert (await holder(variant).post("/api/auth/logout")).status_code == 204
    assert len(revocations(people[0])) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["legacy", "legacy_with_generation", "issued"])
async def test_signing_out_with_another_text_of_the_same_signature_ends_the_session_for_every_text(
    people, token_of, holder, kind
):
    token = await token_of(kind)
    variants = other_texts_of_the_same_signature(token)

    assert (await holder(variants[0]).post("/api/auth/logout")).status_code == 204

    for text_of_the_token in (token, *variants):
        await refused_everywhere(holder(text_of_the_token))
    assert (await holder(token).post("/api/auth/logout")).status_code == 204
    assert len(revocations(people[0])) == 1


@pytest.mark.parametrize("kind", ["legacy", "legacy_with_generation", "issued"])
def test_every_text_that_verifies_as_one_token_names_one_session(people, kind):
    """The identity of a session is the same for each text of its token, also for texts no browser would send
    (non-ASCII characters in the signature part are skipped by the lenient decoding as well)."""
    from app.core.security import read_session_token

    person = people[0]
    token = (
        create_session_token(person["user_id"], person["organization_id"])
        if kind == "issued"
        else signed_for(person, **({"sv": 0} if kind == "legacy_with_generation" else {}))
    )
    variants = [*other_texts_of_the_same_signature(token), token + "\u00e9", token[:-3] + "\u00e9" + token[-3:]]
    for variant in variants:
        assert decode_session_token(variant) is not None
    assert {read_session_token(text_of_the_token).digest for text_of_the_token in (token, *variants)} == {
        read_session_token(token).digest}
    # Another token of the same user is another session.
    other = (
        create_session_token(person["user_id"], person["organization_id"])
        if kind == "issued"
        else signed_for(people[1])
    )
    assert read_session_token(other).digest != read_session_token(token).digest


@pytest.mark.asyncio
async def test_a_forged_token_id_does_not_match_a_revoked_one(people, sign_in, holder):
    client = await sign_in(people[0])
    jti = decode_session_token(client.cookies[COOKIE])["jti"]
    await client.post("/api/auth/logout")
    # A different signed token that happens to carry the same id is the same session (the id is the identity) ...
    same = signed_for(people[0], jti=jti)
    await refused_everywhere(holder(same))
    # ... and one with another id is not affected.
    other = signed_for(people[0], jti="A" * 22)
    assert (await holder(other).get("/api/auth/session")).status_code == 200


# ---------------------------------------------------------------------------
# Cleanup of expired rows
# ---------------------------------------------------------------------------
# The bound of a sign-out that meets a large backlog (issue #976): it answers within a second and removes at most a
# thousand expired rows (the lifecycle guard trigger fires once per deleted row, 3.3 s for 100,000 of them).
SIGN_OUT_BOUND_SECONDS = 1.0
MAX_ROWS_REMOVED_PER_SIGN_OUT = 1000
LONG_AGO = "now() - interval '31 days'"  # past the ceiling plus margin: a row that has served its purpose


def insert_revocations(person, count, *, created=LONG_AGO, expires=LONG_AGO):
    """Rows as the migrator writes them (digests are distinct); the dates are SQL expressions."""
    db(
        "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at,created_at) "
        f"SELECT %s, %s, decode(md5(i::text),'hex') || decode(md5(i::text || 'x'),'hex'), {expires}, {created} "
        "FROM generate_series(1, %s) i",
        (str(person["organization_id"]), str(person["user_id"]), count),
    )


def count_revocations(person):
    return db(
        "SELECT count(*) FROM public.session_revocation WHERE organization_id=%s", (str(person["organization_id"]),)
    )[0][0]


def move_database_clock(seconds):
    """What `now()` moving on does to the rows: every timestamp is that much further in the past."""
    db(
        "UPDATE public.session_revocation SET created_at = created_at - make_interval(secs => %s), "
        "expires_at = expires_at - make_interval(secs => %s)",
        (seconds, seconds),
    )


@pytest.fixture
def time_passes(monkeypatch):
    """Let time pass for both clocks: the one a token ages by (signing and verification) and the database's."""
    passed = [0]

    def advance(seconds):
        passed[0] += seconds
        monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: int(time.time()) + passed[0])
        move_database_clock(seconds)

    return advance


@pytest.mark.asyncio
async def test_expired_rows_of_the_organization_are_removed_at_sign_out_and_live_ones_are_kept(people, sign_in):
    person, other = people
    for who, digest, expires, created in (
        (person, b"\x01" * 32, "now() - interval '3 hours'", LONG_AGO),
        (person, b"\x02" * 32, "now() - interval '1 second'", LONG_AGO),
        (person, b"\x03" * 32, "now() + interval '1 hour'", LONG_AGO),
        (other, b"\x04" * 32, "now() - interval '3 hours'", LONG_AGO),
    ):
        db(
            "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at,created_at) "
            f"VALUES (%s,%s,%s,{expires},{created})",
            (str(who["organization_id"]), str(who["user_id"]), psycopg2.Binary(digest)),
        )
    client = await sign_in(person)

    await client.post("/api/auth/logout")

    kept = sorted(bytes(row[1])[:1] for row in revocations(person))
    # The two expired rows are gone, the live one stays, and the sign-out added its own.
    assert len(kept) == 2 and b"\x03" in kept and b"\x01" not in kept and b"\x02" not in kept
    # Another organization's rows are neither read nor removed by this sign-out.
    assert len(revocations(other)) == 1


@pytest.mark.asyncio
async def test_a_sign_out_with_one_hundred_thousand_expired_rows_stays_within_its_bound(people, sign_in):
    """Before, the sign-out deleted every expired row in its own transaction: 3.3 s for 100,000 of them."""
    person = people[0]
    insert_revocations(person, 100_000)
    client = await sign_in(person)

    started = time.perf_counter()
    answer = await client.post("/api/auth/logout")
    elapsed = time.perf_counter() - started

    assert answer.status_code == 204
    assert elapsed < SIGN_OUT_BOUND_SECONDS, f"sign-out took {elapsed:.2f} s"
    removed = 100_000 + 1 - count_revocations(person)  # the sign-out's own row is among those left
    assert 1 <= removed <= MAX_ROWS_REMOVED_PER_SIGN_OUT, f"{removed} rows removed by one sign-out"


@pytest.mark.asyncio
async def test_the_backlog_drains_one_bounded_batch_per_run(people):
    from app.core.auth_db import REVOCATION_PURGE_BATCH, purge_expired_revocations

    person = people[0]
    insert_revocations(person, 3 * REVOCATION_PURGE_BATCH + 7)
    remaining = 3 * REVOCATION_PURGE_BATCH + 7

    for expected_removed in (REVOCATION_PURGE_BATCH, REVOCATION_PURGE_BATCH, REVOCATION_PURGE_BATCH, 7, 0):
        await purge_expired_revocations(person["organization_id"])
        assert count_revocations(person) == remaining - expected_removed
        remaining -= expected_removed
    assert REVOCATION_PURGE_BATCH <= MAX_ROWS_REMOVED_PER_SIGN_OUT


@pytest.mark.asyncio
async def test_the_cleanup_removes_only_its_own_organizations_rows(people):
    from app.core.auth_db import purge_expired_revocations

    person, other = people
    insert_revocations(person, 5)
    insert_revocations(other, 5)

    await purge_expired_revocations(person["organization_id"])

    assert count_revocations(person) == 0
    assert count_revocations(other) == 5


@pytest_asyncio.fixture(params=["pool timeout", "connect error", "database error"])
async def failing_cleanup(request):
    """Make the cleanup's own transaction fail the way it fails in operation, with the real exception of each cause:
    the pool has no connection left within its timeout, the database cannot be reached, the statement is refused.
    `named` is what an operator must read in the log line; `repair()` lets the next cleanup run normally again."""
    from app.core import auth_db

    patches = pytest.MonkeyPatch()
    engine = held = None
    if request.param == "database error":
        patches.setattr(auth_db, "_PURGE_EXPIRED_REVOCATIONS", text("SELECT 1/0"))
        named = "sqlalchemy.exc.DBAPIError"
    else:
        if request.param == "pool timeout":
            engine = create_async_engine(APP_RW_URL, pool_size=1, max_overflow=0, pool_timeout=0.2)
            held = await engine.connect()  # the only connection of the pool is in use
            named = "sqlalchemy.exc.TimeoutError"
        else:
            engine = create_async_engine(make_url(APP_RW_URL).set(port=1))  # nothing listens there
            named = "builtins.ConnectionRefusedError"
        patches.setattr(auth_db, "get_session_factory", lambda: async_sessionmaker(engine, expire_on_commit=False))

    try:
        yield SimpleNamespace(named=named, repair=patches.undo)
    finally:
        patches.undo()
        if held is not None:
            await held.close()
        if engine is not None:
            await engine.dispose()


@pytest.mark.asyncio
async def test_a_failing_cleanup_does_not_undo_or_fail_the_sign_out_and_the_next_sign_out_retries(
    people, sign_in, holder, failing_cleanup, caplog
):
    """The cleanup is a separate transaction after the revocation was committed; whatever makes it fail (issue #1233),
    nothing escapes the background task, one structured warning is written and the backlog waits for the next one."""
    person = people[0]
    insert_revocations(person, 3)  # finished rows the cleanup would remove
    client, next_client = await sign_in(person), await sign_in(person)
    token = client.cookies[COOKIE]

    with caplog.at_level("WARNING", logger="app.core.auth_db"):
        answer = await client.post("/api/auth/logout")

    assert answer.status_code == 204
    lines = [record for record in caplog.records if record.name == "app.core.auth_db"]
    assert len(lines) == 1 and lines[0].levelno == logging.WARNING and lines[0].exc_info is None
    assert lines[0].getMessage() == (
        f"Session revocation cleanup failed organization_id={person['organization_id']} error={failing_cleanup.named}"
    )
    assert count_revocations(person) == 3 + 1  # the sign-out's row stands, the backlog is untouched
    await refused_everywhere(holder(token))

    failing_cleanup.repair()
    assert (await next_client.post("/api/auth/logout")).status_code == 204
    assert count_revocations(person) == 2  # the finished rows are gone, the two sign-outs' rows stay


@pytest.mark.asyncio
async def test_a_programming_error_in_the_cleanup_is_not_swallowed(people, monkeypatch, caplog):
    """Only the failures a background purge can meet in operation are tolerated; a defect still surfaces."""
    from app.core import auth_db

    async def broken(session, organization_id):
        raise TypeError("a defect in the cleanup")

    monkeypatch.setattr(auth_db, "delete_expired_revocations", broken)

    with caplog.at_level("WARNING", logger="app.core.auth_db"), pytest.raises(TypeError):
        await auth_db.purge_expired_revocations(people[0]["organization_id"])

    assert [record for record in caplog.records if record.name == "app.core.auth_db"] == []


@pytest.mark.asyncio
async def test_the_cleanup_boundaries_are_strict_to_the_microsecond(people):
    """A row goes when its own expiry has passed AND a full ceiling plus margin has passed since it was recorded.
    Inside one transaction `now()` is one instant, so equality is exact."""
    from app.core.auth_db import delete_expired_revocations
    from app.core.security import REVOCATION_RETENTION

    person = people[0]
    keep = f"make_interval(secs => {int(REVOCATION_RETENTION.total_seconds())})"
    rows = {  # digest byte: (expires_at, created_at, goes?)
        1: ("now()", f"now() - {keep} - interval '1 hour'", False),  # expires exactly now: not yet expired
        2: ("now() - interval '1 microsecond'", f"now() - {keep} - interval '1 hour'", True),
        3: ("now() - interval '1 hour'", f"now() - {keep}", False),  # recorded exactly one retention ago
        4: ("now() - interval '1 hour'", f"now() - {keep} - interval '1 microsecond'", True),
        # Written before the retention was prolonged: its own, short expiry has passed, the sign-out is recent.
        5: ("now() - interval '1 hour'", "now() - interval '3 hours'", False),
    }
    engine = create_async_engine(APP_RW_URL)
    try:
        async with async_sessionmaker(engine)() as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_org_id', :org, true)"),
                                  {"org": str(person["organization_id"])})
            await session.execute(text("SELECT set_config('app.current_user_id', :user, true)"),
                                  {"user": str(person["user_id"])})
            for digest, (expires, created, _) in rows.items():
                await session.execute(text(
                    "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at,created_at) "
                    f"VALUES (:org, :user, :digest, {expires}, {created})"),
                    {"org": person["organization_id"], "user": person["user_id"], "digest": bytes([digest]) * 32})
            removed = await delete_expired_revocations(session, person["organization_id"])
            left = (await session.execute(text("SELECT get_byte(token_digest,0) FROM public.session_revocation"))
                    ).scalars().all()
    finally:
        await engine.dispose()

    assert sorted(left) == sorted(digest for digest, (_, _, goes) in rows.items() if not goes)
    assert removed == sum(1 for _, _, goes in rows.values() if goes)


# ---------------------------------------------------------------------------
# A revoked token stays refused when the maximum age is raised later (issue #976)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["issued", "legacy"])
@pytest.mark.parametrize(
    "raised_to, passes",
    [
        (86400, 2 * 3600 + 600),  # the issue: 7200 -> 86400, after the old row's expiry (7200 s + margin)
        (THIRTY_DAYS, THIRTY_DAYS - 3600),  # raised to the ceiling, the token still lives for an hour
    ],
)
async def test_a_revoked_token_stays_refused_after_the_maximum_age_is_raised_and_the_cleanup_ran(
    people, token_of, sign_in, holder, time_passes, monkeypatch, kind, raised_to, passes
):
    person = people[0]
    token = await token_of(kind)
    other_session = await sign_in(person)  # a second session of the same user, never signed out
    assert (await holder(token).get("/api/auth/session")).status_code == 200
    assert (await holder(token).post("/api/auth/logout")).status_code == 204

    time_passes(passes)
    # The cleanup runs with the sign-out of another session; under the old maximum age the token is long dead anyway.
    later = await sign_in(person)
    assert (await later.post("/api/auth/logout")).status_code == 204
    assert decode_session_token(token) is None
    monkeypatch.setattr(settings, "session_max_age_seconds", raised_to)

    # The premise: the token verifies again by its age alone, so only the revocation can refuse it.
    assert decode_session_token(token) is not None
    await refused_everywhere(holder(token))
    # The user's other session is untouched by all of it.
    assert (await other_session.get("/api/auth/session")).status_code == 200


@pytest.mark.asyncio
async def test_a_revocation_is_still_there_in_the_last_second_its_token_verifies(
    people, sign_in, holder, monkeypatch
):
    """The clock stands at exactly issue + ceiling: the token's age equals the raised maximum age, which still verifies."""
    person = people[0]
    client = await sign_in(person)
    token = client.cookies[COOKIE]
    issued = int(URLSafeTimedSerializer(settings.session_secret)
                 .loads(token, salt="hv-session", return_timestamp=True)[1].timestamp())
    assert (await client.post("/api/auth/logout")).status_code == 204

    last_second = issued + THIRTY_DAYS
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: last_second)
    move_database_clock(THIRTY_DAYS)
    monkeypatch.setattr(settings, "session_max_age_seconds", THIRTY_DAYS)
    later = await sign_in(person)
    assert (await later.post("/api/auth/logout")).status_code == 204

    assert decode_session_token(token) is not None  # age == maximum age: not expired
    await refused_everywhere(holder(token))
    # One second later it no longer verifies on its own, and the row has only the clock margin left.
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: last_second + 1)
    assert decode_session_token(token) is None
    assert len(revocations(person)) == 2


def test_the_maximum_age_cannot_be_set_above_the_ceiling_a_revocation_is_kept_for():
    from pydantic import ValidationError

    from app.core.config import Settings

    assert Settings(session_max_age_seconds=THIRTY_DAYS).session_max_age_seconds == THIRTY_DAYS
    with pytest.raises(ValidationError):
        Settings(session_max_age_seconds=THIRTY_DAYS + 1)


# ---------------------------------------------------------------------------
# Sign-out during a temporarily shortened maximum age (issue #1365)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["legacy", "legacy_with_generation", "issued"])
async def test_a_sign_out_during_a_temporarily_shortened_lifetime_keeps_the_session_refused_after_the_lifetime_is_restored(
    people, token_of, sign_in, holder, time_passes, monkeypatch, kind
):
    person = people[0]
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    token = await token_of(kind)
    other_session = await sign_in(person)
    assert (await holder(token).get("/api/auth/session")).status_code == 200
    assert (await other_session.get("/api/auth/session")).status_code == 200

    time_passes(3600)
    monkeypatch.setattr(settings, "session_max_age_seconds", 1800)
    assert decode_session_token(token) is None
    await refused_everywhere(holder(token))

    answer = await holder(token).post("/api/auth/logout")
    assert answer.status_code == 204
    assert "Max-Age=0" in answer.headers["set-cookie"]
    recorded = revocations(person)

    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    assert decode_session_token(token) is not None
    await refused_everywhere(holder(token))
    assert len(recorded) == 1
    assert str(recorded[0][0]) == str(person["user_id"])

    assert (await holder(token).post("/api/auth/logout")).status_code == 204
    assert revocations(person) == recorded
    fresh = await sign_in(person)
    assert (await fresh.get("/api/auth/session")).status_code == 200
    assert (await other_session.get("/api/auth/session")).status_code == 200


@pytest.mark.asyncio
async def test_signing_out_during_a_shortened_lifetime_ends_only_the_presented_session(
    people, sign_in, holder, time_passes, monkeypatch
):
    from app.core.security import read_session_token

    person, other = people
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    first, second = await sign_in(person), await sign_in(person)
    other_session = await sign_in(other)
    first_token, second_token = first.cookies[COOKIE], second.cookies[COOKIE]

    time_passes(3600)
    monkeypatch.setattr(settings, "session_max_age_seconds", 1800)
    assert decode_session_token(first_token) is None
    assert decode_session_token(second_token) is None
    assert (await first.post("/api/auth/logout")).status_code == 204

    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    await refused_everywhere(holder(first_token))
    assert (await second.get("/api/auth/session")).status_code == 200
    assert (await other_session.get("/api/auth/session")).status_code == 200
    (user_id, digest, _), = revocations(person)
    assert str(user_id) == str(person["user_id"])
    assert bytes(digest) != read_session_token(second_token).digest
    assert revocations(other) == []

    assert (await second.post("/api/auth/logout")).status_code == 204
    assert len(revocations(person)) == 2


@pytest.mark.asyncio
async def test_an_over_age_token_of_organization_b_is_signed_out_in_organization_b_only(
    people, sign_in, holder, time_passes, monkeypatch
):
    a_person, b_person = people
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    b_session = await sign_in(b_person)
    b_token = b_session.cookies[COOKIE]

    time_passes(3600)
    monkeypatch.setattr(settings, "session_max_age_seconds", 1800)
    a_session = await sign_in(a_person)
    assert decode_session_token(b_token) is None
    assert (await holder(b_token).post("/api/auth/logout")).status_code == 204

    (user_id, _, _), = revocations(b_person)
    assert str(user_id) == str(b_person["user_id"])
    assert revocations(a_person) == []
    assert (await a_session.get("/api/auth/session")).status_code == 200


@pytest.mark.asyncio
async def test_the_expiry_and_cleanup_of_a_revocation_made_during_a_shortened_lifetime_follow_the_ceiling(
    people, sign_in, holder, time_passes, monkeypatch
):
    from app.core.auth_db import delete_expired_revocations

    person = people[0]
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    token = (await sign_in(person)).cookies[COOKIE]
    _, issued = URLSafeTimedSerializer(settings.session_secret).loads(
        token, salt="hv-session", return_timestamp=True
    )

    time_passes(3600)
    monkeypatch.setattr(settings, "session_max_age_seconds", 1800)
    assert (await holder(token).post("/api/auth/logout")).status_code == 204
    (_, _, expires_at), = revocations(person)
    assert expires_at == issued + timedelta(seconds=THIRTY_DAYS + 300)

    engine = create_async_engine(APP_RW_URL)
    try:
        async with async_sessionmaker(engine)() as session, session.begin():
            await session.execute(
                text("SELECT set_config('app.current_org_id', :org, true)"),
                {"org": str(person["organization_id"])},
            )
            await session.execute(
                text("SELECT set_config('app.current_user_id', :user, true)"),
                {"user": str(person["user_id"])},
            )
            await delete_expired_revocations(session, person["organization_id"])
    finally:
        await engine.dispose()
    # The purge ran with the row's expiry 30 days ahead, so the row is still there.
    assert len(revocations(person)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["issued", "legacy"])
async def test_a_token_older_than_the_ceiling_is_signed_out_with_204_and_records_nothing(
    people, token_of, holder, monkeypatch, kind
):
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    token = await token_of(kind)
    _, issued = URLSafeTimedSerializer(settings.session_secret).loads(
        token, salt="hv-session", return_timestamp=True
    )
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: int(issued.timestamp()) + THIRTY_DAYS + 1)

    answer = await holder(token).post("/api/auth/logout")

    assert answer.status_code == 204
    assert "Max-Age=0" in answer.headers["set-cookie"]
    assert revocations(people[0]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["issued", "legacy"])
async def test_a_token_exactly_as_old_as_the_ceiling_can_still_be_signed_out(
    people, token_of, holder, monkeypatch, kind
):
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    token = await token_of(kind)
    _, issued = URLSafeTimedSerializer(settings.session_secret).loads(
        token, salt="hv-session", return_timestamp=True
    )
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: int(issued.timestamp()) + THIRTY_DAYS)

    answer = await holder(token).post("/api/auth/logout")

    assert answer.status_code == 204
    assert "Max-Age=0" in answer.headers["set-cookie"]
    assert len(revocations(people[0])) == 1


@pytest.mark.asyncio
async def test_a_token_older_than_the_lifetime_in_force_is_still_refused_on_every_route(
    people, token_of, holder, time_passes, monkeypatch
):
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    token = await token_of("issued")
    time_passes(3600)
    monkeypatch.setattr(settings, "session_max_age_seconds", 1800)

    await refused_everywhere(holder(token))
    assert (await holder(token).post("/api/auth/logout")).status_code == 204
    assert len(revocations(people[0])) == 1


# ---------------------------------------------------------------------------
# The two verification windows
# ---------------------------------------------------------------------------
@pytest.mark.no_db
@pytest.mark.parametrize(
    "lifetime, age, authenticates, signs_out",
    [
        (7200, -1, False, False),
        (7200, 0, True, True),
        (7200, 7200, True, True),
        (7200, 7201, False, True),
        (7200, THIRTY_DAYS, False, True),
        (7200, THIRTY_DAYS + 1, False, False),
        (1800, -1, False, False),
        (1800, 0, True, True),
        (1800, 1800, True, True),
        (1800, 1801, False, True),
        (1800, THIRTY_DAYS, False, True),
        (1800, THIRTY_DAYS + 1, False, False),
        (THIRTY_DAYS, -1, False, False),
        (THIRTY_DAYS, 0, True, True),
        (THIRTY_DAYS, THIRTY_DAYS, True, True),
        (THIRTY_DAYS, THIRTY_DAYS + 1, False, False),
    ],
)
def test_the_authentication_window_ends_at_the_lifetime_and_the_sign_out_horizon_at_the_ceiling(
    monkeypatch, lifetime, age, authenticates, signs_out
):
    from app.core.security import read_session_token, read_session_token_for_sign_out

    monkeypatch.setattr(settings, "session_max_age_seconds", lifetime)
    issued = int(time.time())
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued)
    token = create_session_token(uuid.uuid4(), uuid.uuid4())
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued + age)

    assert (read_session_token(token) is not None) == authenticates
    assert (decode_session_token(token) is not None) == authenticates
    assert (read_session_token_for_sign_out(token) is not None) == signs_out


@pytest.mark.no_db
@pytest.mark.parametrize(
    "kind",
    [
        "empty", "malformed", "truncated", "wrong secret", "wrong salt", "invalid uid", "invalid oid",
        "extra claim", "invalid jti", "negative sv", "boolean sv", "non-dict",
    ],
)
def test_unusable_tokens_name_no_session_under_either_window(monkeypatch, kind):
    from app.core.security import read_session_token, read_session_token_for_sign_out

    issued = int(time.time())
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued)
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    user, organization = uuid.uuid4(), uuid.uuid4()
    claims = {"uid": str(user), "oid": str(organization)}
    serializer = URLSafeTimedSerializer(settings.session_secret)
    tokens = {
        "empty": "",
        "malformed": "not-a-token",
        "truncated": create_session_token(user, organization).rpartition(".")[0],
        "wrong secret": URLSafeTimedSerializer("another-signing-secret").dumps(claims, salt="hv-session"),
        "wrong salt": serializer.dumps(claims, salt="another-salt"),
        "invalid uid": serializer.dumps({**claims, "uid": "not-a-uuid"}, salt="hv-session"),
        "invalid oid": serializer.dumps({**claims, "oid": 1}, salt="hv-session"),
        "extra claim": serializer.dumps({**claims, "extra": 1}, salt="hv-session"),
        "invalid jti": serializer.dumps({**claims, "jti": "short"}, salt="hv-session"),
        "negative sv": serializer.dumps({**claims, "sv": -1}, salt="hv-session"),
        "boolean sv": serializer.dumps({**claims, "sv": True}, salt="hv-session"),
        "non-dict": serializer.dumps([claims], salt="hv-session"),
    }

    assert read_session_token(tokens[kind]) is None
    assert decode_session_token(tokens[kind]) is None
    assert read_session_token_for_sign_out(tokens[kind]) is None


@pytest.mark.no_db
@pytest.mark.parametrize("kind", ["issued", "legacy"])
def test_both_windows_name_the_same_session(monkeypatch, kind):
    from app.core.security import read_session_token, read_session_token_for_sign_out

    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)
    issued = int(time.time())
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued)
    person = {"user_id": uuid.uuid4(), "organization_id": uuid.uuid4()}
    token = (
        create_session_token(person["user_id"], person["organization_id"], session_version=3)
        if kind == "issued"
        else signed_for(person, sv=3)
    )
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued + 100)

    authenticated = read_session_token(token)
    assert authenticated is not None
    assert read_session_token_for_sign_out(token) == authenticated


def _lifetime_reads(path):
    """Where a file names `session_max_age_seconds` in code: the enclosing function or class of each use, counted
    (an attribute read, a plain name, or the name as a string such as `getattr` takes)."""
    tree = ast.parse(path.read_text())
    reads = Counter()

    def walk(node, scope):
        for child in ast.iter_child_nodes(node):
            if (
                (isinstance(child, ast.Attribute) and child.attr == "session_max_age_seconds")
                or (isinstance(child, ast.Name) and child.id == "session_max_age_seconds")
                or (isinstance(child, ast.Constant) and child.value == "session_max_age_seconds")
            ):
                reads[scope] += 1
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk(child, child.name)
            else:
                walk(child, scope)

    walk(tree, "<module>")
    return dict(reads)


@pytest.mark.no_db
def test_only_the_known_places_read_the_session_lifetime():
    app = Path(__file__).resolve().parents[1] / "app"
    # Per allowed file, the exact functions (or class) that name the setting, once each.
    allowed = {
        "core/config.py": {"Settings": 1},  # The definition and its ceiling.
        "core/security.py": {"decode_session_token": 1, "read_session_token": 1},  # The authentication window.
        "api/auth.py": {"_set_session_cookie": 1},  # The Max-Age of the cookie set at sign-in.
    }
    unexpected = []
    for path in app.rglob("*.py"):
        relative = path.relative_to(app).as_posix()
        if relative in allowed:
            assert _lifetime_reads(path) == allowed[relative], f"{relative} reads session_max_age_seconds elsewhere"
            continue
        for line_number, line in enumerate(path.read_text().splitlines(), start=1):
            if "session_max_age_seconds" in line:
                unexpected.append(f"{relative}:{line_number}")
    assert not unexpected, f"New readers of session_max_age_seconds need a decision: {unexpected}"
    assert set(allowed) <= {path.relative_to(app).as_posix() for path in app.rglob("*.py")}


@pytest.mark.no_db
def test_logout_reads_the_session_through_the_sign_out_reader_of_the_ceiling_window():
    app = Path(__file__).resolve().parents[1] / "app"
    tree = ast.parse((app / "api" / "auth.py").read_text())
    (logout,) = [
        node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == "logout"
    ]
    named = {node.id for node in ast.walk(logout) if isinstance(node, ast.Name)} | {
        node.attr for node in ast.walk(logout) if isinstance(node, ast.Attribute)
    }
    assert "read_session_token_for_sign_out" in named
    assert not named & {"read_session_token", "decode_session_token"}


# ---------------------------------------------------------------------------
# Organization isolation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_sign_out_in_organization_b_leaves_organization_a_sessions_alone(people, sign_in):
    a_session = await sign_in(people[0])
    b_session = await sign_in(people[1])

    assert (await b_session.post("/api/auth/logout")).status_code == 204

    assert (await a_session.get("/api/auth/session")).status_code == 200
    assert revocations(people[0]) == []
    assert len(revocations(people[1])) == 1


@pytest.mark.asyncio
async def test_the_runtime_role_of_organization_b_cannot_read_insert_or_remove_organization_a_revocations(
    people, sign_in
):
    a_person, b_person = people
    a_session = await sign_in(a_person)
    await a_session.post("/api/auth/logout")
    (_, a_digest, _), = revocations(a_person)
    organization_a, organization_b = str(a_person["organization_id"]), str(b_person["organization_id"])

    async def as_runtime_of_b(statement, **params):
        engine = create_async_engine(APP_RW_URL)
        try:
            async with async_sessionmaker(engine)() as session, session.begin():
                await session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {"org": organization_b})
                await session.execute(
                    text("SELECT set_config('app.current_user_id', :user, true)"), {"user": str(b_person["user_id"])}
                )
                return await session.execute(text(statement), params)
        finally:
            await engine.dispose()

    # It cannot see the row, so it cannot learn whether a digest is revoked in organization A ...
    seen = await as_runtime_of_b("SELECT count(*) FROM public.session_revocation WHERE token_digest = :digest",
                                 digest=bytes(a_digest))
    assert seen.scalar_one() == 0
    # ... cannot remove it (not even an expired one would be visible) ...
    removed = await as_runtime_of_b("DELETE FROM public.session_revocation WHERE organization_id = :org", org=organization_a)
    assert removed.rowcount == 0
    assert len(revocations(a_person)) == 1
    # ... and cannot write a row for it.
    with pytest.raises(DBAPIError) as raised:
        await as_runtime_of_b(
            "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at) "
            "VALUES (:org, :user, :digest, now() + interval '1 hour')",
            org=organization_a, user=str(a_person["user_id"]), digest=b"\x09" * 32,
        )
    assert getattr(raised.value.orig, "sqlstate", None) == "42501"


@pytest.mark.asyncio
async def test_the_runtime_role_cannot_revoke_for_another_user_or_lift_a_live_revocation(people, sign_in):
    person = people[0]
    client = await sign_in(person)
    await client.post("/api/auth/logout")
    organization = str(person["organization_id"])

    async def as_runtime_of(acting_user, statement, **params):
        engine = create_async_engine(APP_RW_URL)
        try:
            async with async_sessionmaker(engine)() as session, session.begin():
                await session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {"org": organization})
                await session.execute(
                    text("SELECT set_config('app.current_user_id', :actor, true)"), {"actor": str(acting_user)}
                )
                return await session.execute(text(statement), params)
        finally:
            await engine.dispose()

    # A live revocation cannot be deleted by the runtime role, so no request path can sign a revoked token back in.
    lifted = await as_runtime_of(person["user_id"], "DELETE FROM public.session_revocation")
    assert lifted.rowcount == 0 and len(revocations(person)) == 1
    # Nor can the role record a revocation in the name of another user of the organization.
    with pytest.raises(DBAPIError) as raised:
        await as_runtime_of(
            uuid.uuid4(),
            "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at) "
            "VALUES (:org, :user, :digest, now() + interval '1 hour')",
            org=organization, user=str(person["user_id"]), digest=b"\x0a" * 32,
        )
    assert getattr(raised.value.orig, "sqlstate", None) == "42501"


# ---------------------------------------------------------------------------
# Lifecycle of the organization: cooling-off, erasure
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_signing_out_works_while_the_organization_is_in_its_cooling_off_period(people, sign_in, holder):
    client = await sign_in(people[0])
    token = client.cookies[COOKIE]
    with _organization_deletion(people[0]["organization_id"], "cooling_off"):
        answer = await client.post("/api/auth/logout")
        assert answer.status_code == 204
        assert len(revocations(people[0])) == 1
        # Reads stay allowed in cooling-off, so only the revocation can be what refuses the copy.
        await refused_everywhere(holder(token))


@pytest.mark.asyncio
async def test_signing_out_after_the_erasure_answers_204_and_writes_nothing(people, holder):
    person = people[0]
    token = create_session_token(person["user_id"], person["organization_id"])
    with _organization_deletion(person["organization_id"], "deleted_pending_retention"):
        answer = await holder(token).post("/api/auth/logout")
        assert answer.status_code == 204
        assert "Max-Age=0" in answer.headers["set-cookie"]
        assert revocations(person) == []


# ---------------------------------------------------------------------------
# What a request costs
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_the_revocation_check_rides_on_the_statement_that_already_reads_the_deletion_state(people, sign_in):
    client = await sign_in(people[0])
    seen: list[str] = []

    def record(connection, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        answer = await client.get("/api/auth/session")
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert answer.status_code == 200
    checks = [statement for statement in seen if "session_revocation" in statement]
    # One lookup by the table's primary key, inside the statement that already reads the deletion state and the factor.
    assert len(checks) == 1 and "organization_deletion" in checks[0] and "user_second_factor" in checks[0]


# ---------------------------------------------------------------------------
# The revision: registries, upgrade, downgrade
# ---------------------------------------------------------------------------
REVISION = "migrations.versions.0215_session_revocation"
_GUARD = "SELECT prosrc FROM pg_proc WHERE oid='public.organization_lifecycle_guard()'::regprocedure"
_ADMISSION = "SELECT prosrc FROM pg_proc WHERE oid='public.organization_import_admission(uuid,jsonb)'::regprocedure"


@contextmanager
def migration_transaction():
    """A rollback-only transaction of the migrator in which a revision's upgrade() and downgrade() can run."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as transaction:
            with Operations.context(MigrationContext.configure(connection)):
                yield connection
            transaction.rollback()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_the_retention_catalog_erases_revocations_with_the_organization(migrator_session):
    """A revocation is account state, not a record: it must not be retained (a retained row would also retain its user)."""
    row = (await migrator_session.execute(text(
        "SELECT disposition, pk FROM public.organization_retention_catalog() WHERE entity = 'session_revocation'"
    ))).one()
    assert row.disposition == "delete" and row.pk == ["organization_id", "token_digest"]


@pytest.mark.asyncio
async def test_the_runtime_role_may_only_read_insert_and_delete_and_every_row_policy_is_organization_scoped(
    migrator_session,
):
    policies = (await migrator_session.execute(text(
        "SELECT cmd, qual, with_check FROM pg_policies WHERE tablename = 'session_revocation' ORDER BY cmd"
    ))).all()
    assert [row.cmd for row in policies] == ["DELETE", "INSERT", "SELECT"]
    assert all("app.current_org_id" in (row.qual or row.with_check) for row in policies)
    privileges = (await migrator_session.execute(text(
        "SELECT privilege_type FROM information_schema.table_privileges "
        "WHERE table_name = 'session_revocation' AND grantee = 'app_rw'"
    ))).scalars().all()
    assert sorted(privileges) == ["DELETE", "INSERT", "SELECT"]
    assert (await migrator_session.execute(text(
        "SELECT NOT has_table_privilege(r, 'public.session_revocation', 'SELECT') "
        "FROM unnest(ARRAY['app_review']) r"
    ))).scalar_one()


@pytest.mark.asyncio
async def test_import_admission_ignores_revocation_rows(people, sign_in):
    """Everyone who signed out leaves a row, so rows must not make an organization non-empty for archive import."""
    person = people[0]
    client = await sign_in(person)
    await client.post("/api/auth/logout")
    assert len(revocations(person)) == 1
    organization, user = str(person["organization_id"]), str(person["user_id"])
    engine = create_async_engine(APP_RW_URL)
    try:
        async with async_sessionmaker(engine)() as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_org_id', :org, false)"), {"org": organization})
            await session.execute(text("SELECT set_config('app.current_user_id', :actor, false)"), {"actor": user})
            result = await session.scalar(
                text("SELECT public.organization_import_admission(:org, '{}'::jsonb)::text"), {"org": organization})
        assert json.loads(result)["empty"] is True
    finally:
        await engine.dispose()


def test_revision_0215_upgrade_and_downgrade_round_trip(run_migrations):
    migration = importlib.import_module(REVISION)
    assert migration.down_revision == "0214"
    exists = text("SELECT to_regclass('public.session_revocation') IS NOT NULL")
    with migration_transaction() as connection:
        assert connection.scalar(exists) is True
        guard, admission = connection.scalar(text(_GUARD)), connection.scalar(text(_ADMISSION))
        assert "session_revocation" in guard and "session_revocation" in admission
        migration.downgrade()
        assert connection.scalar(exists) is False
        downgraded_guard, downgraded_admission = connection.scalar(text(_GUARD)), connection.scalar(text(_ADMISSION))
        assert "session_revocation" not in downgraded_guard and "session_revocation" not in downgraded_admission
        # The earlier revisions' own exemptions and exclusions stay (0189, 0188).
        assert "TG_TABLE_NAME='user_second_factor' AND TG_OP<>'DELETE'" in downgraded_guard
        assert "'user_second_factor','user_recovery_code'" in downgraded_admission
        migration.upgrade()
        assert connection.scalar(exists) is True
        assert connection.scalar(text(_GUARD)) == guard
        assert connection.scalar(text(_ADMISSION)) == admission


def test_revision_0215_downgrade_refuses_to_resurrect_a_signed_out_session(run_migrations, seed_data):
    """Dropping the table while a revocation is live would make the signed-out token valid again; expired rows are no loss."""
    migration = importlib.import_module(REVISION)
    with migration_transaction() as connection:
        connection.execute(text(
            "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at) "
            "VALUES (:org, :user, :digest, now() + interval '1 hour')"
        ), {"org": str(seed_data["org_a_id"]), "user": str(seed_data["user_a_admin_id"]), "digest": b"\x0b" * 32})
        refused = connection.begin_nested()
        with pytest.raises(DBAPIError) as raised:
            migration.downgrade()
        assert "resurrect" in str(raised.value)
        refused.rollback()
        connection.execute(text("UPDATE public.session_revocation SET expires_at = now() - interval '1 hour'"))
        migration.downgrade()
        assert connection.scalar(text("SELECT to_regclass('public.session_revocation') IS NULL"))
