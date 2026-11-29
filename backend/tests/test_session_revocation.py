"""Signing out ends the presented session on the server (issue #741, revision 0215).

The session cookie is a signed token. Before this change the sign-out only cleared the browser's cookie, so a copy of
the token stayed valid until its maximum age. The sign-out now records the token's id in `session_revocation` (kept
in the database until the token's own expiry) and `get_current_user` refuses a revoked token. Other sessions of the
same user are untouched: the user's `session_version` is not advanced, so password-change and deactivation behaviour
and the cooling-off rules that read it stay as they were.
"""

from __future__ import annotations

import importlib
import json
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch

import psycopg2
import pytest
import pytest_asyncio
from itsdangerous import TimestampSigner, URLSafeTimedSerializer
from sqlalchemy import create_engine, event, text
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
            TimestampSigner, "get_timestamp", lambda self: int(time.time()) - settings.session_max_age_seconds - 600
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
    # The token's remaining life (the maximum age) plus a fixed clock margin, never less than the token lives.
    assert settings.session_max_age_seconds - 10 <= left <= settings.session_max_age_seconds + 600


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
@pytest.mark.asyncio
async def test_expired_rows_of_the_organization_are_removed_at_sign_out_and_live_ones_are_kept(people, sign_in):
    person, other = people
    for who, digest, expires in (
        (person, b"\x01" * 32, "now() - interval '3 hours'"),
        (person, b"\x02" * 32, "now() - interval '1 second'"),
        (person, b"\x03" * 32, "now() + interval '1 hour'"),
        (other, b"\x04" * 32, "now() - interval '3 hours'"),
    ):
        db(
            "INSERT INTO public.session_revocation(organization_id,user_id,token_digest,expires_at) "
            f"VALUES (%s,%s,%s,{expires})",
            (str(who["organization_id"]), str(who["user_id"]), psycopg2.Binary(digest)),
        )
    client = await sign_in(person)

    await client.post("/api/auth/logout")

    kept = sorted(bytes(row[1])[:1] for row in revocations(person))
    # The two expired rows are gone, the live one stays, and the sign-out added its own.
    assert len(kept) == 2 and b"\x03" in kept and b"\x01" not in kept and b"\x02" not in kept
    # Another organization's rows are neither read nor removed by this sign-out.
    assert len(revocations(other)) == 1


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
