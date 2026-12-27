"""Regression tests for runtime authentication hardening."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager, contextmanager
from io import StringIO

import pytest
import psycopg2
import httpx
from itsdangerous import URLSafeTimedSerializer

from app.core.config import settings
from app.core import security
from app.core.security import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    create_session_token,
    decode_session_token,
    hash_password,
    validate_new_password,
)


INVALID_CREDENTIALS = (401, {"detail": "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut."})


def test_temporary_auth_rows_rolls_back_and_closes_after_partial_setup_error(monkeypatch):
    class Cursor:
        def __init__(self):
            self.calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, *_args):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("partial setup failure")

    class Connection:
        def __init__(self):
            self.cursor_instance = Cursor()
            self.rollback_calls = 0
            self.closed = False

        def cursor(self):
            return self.cursor_instance

        def commit(self):
            pass

        def rollback(self):
            self.rollback_calls += 1

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(psycopg2, "connect", lambda *_: connection)
    with pytest.raises(RuntimeError, match="partial setup failure"):
        with temporary_auth_rows([{"email": "partial@example.test"}]):
            pass
    assert connection.rollback_calls >= 1
    assert connection.closed


def test_temporary_auth_rows_rolls_back_and_closes_after_cleanup_error(monkeypatch):
    class Cursor:
        def __init__(self):
            self.delete_phase = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, *_args):
            if query.startswith("DELETE"):
                raise RuntimeError("cleanup failure")

    class Connection:
        def __init__(self):
            self.cursor_instance = Cursor()
            self.rollback_calls = 0
            self.closed = False

        def cursor(self):
            return self.cursor_instance

        def commit(self):
            pass

        def rollback(self):
            self.rollback_calls += 1

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(psycopg2, "connect", lambda *_: connection)
    with pytest.raises(RuntimeError, match="cleanup failure"):
        with temporary_auth_rows([{"email": "cleanup@example.test"}]):
            pass
    assert connection.rollback_calls >= 1
    assert connection.closed


@contextmanager
def temporary_auth_rows(rows: list[dict]):
    """Create committed rows visible to the app, and remove them in FK order."""
    from tests.conftest import MIGRATOR_SYNC_URL

    connection = psycopg2.connect(MIGRATOR_SYNC_URL)
    created_organization_ids: list[uuid.UUID] = []
    created_user_ids: list[uuid.UUID] = []
    created_membership_user_ids: list[uuid.UUID] = []
    try:
        with connection.cursor() as cursor:
            for row in rows:
                row["organization_id"] = uuid.uuid4()
                row["user_id"] = uuid.uuid4()
                password_hash = row.get("password_hash")
                if password_hash is None:
                    password_hash = hash_password("testpass1234")
                cursor.execute(
                    "INSERT INTO public.organization (id, name) VALUES (%s, %s)",
                    (str(row["organization_id"]), f"Auth test {row['organization_id']}"),
                )
                created_organization_ids.append(row["organization_id"])
                cursor.execute(
                    'INSERT INTO public."user" (id, organization_id, email, password_hash, display_name, is_active) '
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        str(row["user_id"]),
                        str(row["organization_id"]),
                        row["email"],
                        password_hash,
                        "Auth test",
                        row.get("is_active", True),
                    ),
                )
                created_user_ids.append(row["user_id"])
                if row.get("membership", True):
                    cursor.execute(
                        "INSERT INTO public.membership (id, organization_id, user_id, role) "
                        "VALUES (%s, %s, %s, %s)",
                        (
                            str(uuid.uuid4()),
                            str(row["organization_id"]),
                            str(row["user_id"]),
                            row.get("role", "CLERK"),
                        ),
                    )
                    created_membership_user_ids.append(row["user_id"])
        connection.commit()
        yield rows
    except BaseException:
        connection.rollback()
        raise
    finally:
        try:
            with connection.cursor() as cursor:
                for user_id in reversed(created_membership_user_ids):
                    cursor.execute("DELETE FROM public.membership WHERE user_id = %s", (str(user_id),))
                for user_id in reversed(created_user_ids):
                    cursor.execute("DELETE FROM public.user_second_factor WHERE user_id = %s", (str(user_id),))
                    cursor.execute("DELETE FROM public.user_recovery_code WHERE user_id = %s", (str(user_id),))
                    cursor.execute('DELETE FROM public."user" WHERE id = %s', (str(user_id),))
                for organization_id in reversed(created_organization_ids):
                    cursor.execute("DELETE FROM public.audit_event WHERE organization_id = %s", (str(organization_id),))
                    cursor.execute(
                        "DELETE FROM public.organization WHERE id = %s", (str(organization_id),)
                    )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def test_session_token_contains_only_uuid_identities_and_a_random_token_id():
    token = create_session_token(uuid.uuid4(), uuid.uuid4())
    payload = decode_session_token(token)
    assert payload is not None
    # Who (two ids) and which session (an opaque random id, 128 bits); never a role or any other claim.
    assert set(payload) == {"uid", "oid", "jti"}
    uuid.UUID(payload["uid"])
    uuid.UUID(payload["oid"])
    assert len(payload["jti"]) == 22
    assert decode_session_token("not-a-valid-token") is None


def test_every_session_token_has_its_own_id_even_for_the_same_user_in_the_same_second():
    user, organization = uuid.uuid4(), uuid.uuid4()
    ids = {decode_session_token(create_session_token(user, organization))["jti"] for _ in range(50)}
    assert len(ids) == 50


@pytest.mark.parametrize("jti", [1, None, "", "short", "x" * 23, "A" * 21 + "!", ["A" * 22]])
def test_decode_session_token_rejects_a_malformed_token_id(jti):
    signed = URLSafeTimedSerializer(settings.session_secret).dumps(
        {"uid": str(uuid.uuid4()), "oid": str(uuid.uuid4()), "jti": jti}, salt="hv-session"
    )
    assert decode_session_token(signed) is None


def test_decode_session_token_still_accepts_the_tokens_issued_before_the_token_id_existed():
    serializer = URLSafeTimedSerializer(settings.session_secret)
    identities = {"uid": str(uuid.uuid4()), "oid": str(uuid.uuid4())}
    for claims in (identities, {**identities, "sv": 3}):
        decoded = decode_session_token(serializer.dumps(claims, salt="hv-session"))
        assert decoded == claims


def test_decode_session_token_rejects_signed_payload_with_non_string_identities():
    signed_payload = URLSafeTimedSerializer(settings.session_secret).dumps(
        {"uid": 1, "oid": str(uuid.uuid4())}, salt="hv-session"
    )
    assert decode_session_token(signed_payload) is None


def test_new_password_policy_has_explicit_bounds():
    assert MIN_PASSWORD_LENGTH == 12
    assert MAX_PASSWORD_LENGTH == 128
    validate_new_password("a" * MIN_PASSWORD_LENGTH)
    validate_new_password("a" * MAX_PASSWORD_LENGTH)
    with pytest.raises(ValueError):
        validate_new_password("short")
    with pytest.raises(ValueError):
        validate_new_password("a" * (MAX_PASSWORD_LENGTH + 1))


def test_normalize_email_has_single_canonical_form_and_bounds():
    assert security.MAX_EMAIL_LENGTH == 320
    assert security.normalize_email("  Admin@Example.Test ") == "admin@example.test"
    for invalid in (None, 1, "   ", "a" * (security.MAX_EMAIL_LENGTH + 1)):
        with pytest.raises(ValueError):
            security.normalize_email(invalid)


def test_admin_cli_rejects_invalid_password_before_connecting(monkeypatch):
    from app import admin_cli

    monkeypatch.setattr(
        "sys.argv", ["admin_cli", "--org", "Example", "--email", "admin@example.test", "--password", "short"]
    )
    monkeypatch.setattr(admin_cli.psycopg2, "connect", lambda *_: pytest.fail("must not connect"))
    with pytest.raises(SystemExit):
        admin_cli.main()


def test_admin_cli_rejects_invalid_email_before_connecting(monkeypatch):
    from app import admin_cli

    monkeypatch.setattr(
        "sys.argv", ["admin_cli", "--org", "Example", "--email", "   ", "--password", "this-password-is-valid"]
    )
    monkeypatch.setattr(admin_cli.psycopg2, "connect", lambda *_: pytest.fail("must not connect"))
    with pytest.raises(SystemExit):
        admin_cli.main()


def test_admin_cli_normalizes_email_before_query_and_insert(monkeypatch):
    from app import admin_cli

    class Cursor:
        def __init__(self):
            self.calls: list[tuple[str, tuple]] = []
            self.lookup_count = 0

        def execute(self, query, params):
            self.calls.append((query, params))

        def fetchone(self):
            self.lookup_count += 1
            return None

    class Connection:
        def __init__(self):
            self.cursor_instance = Cursor()

        def cursor(self):
            return self.cursor_instance

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    connection = Connection()
    monkeypatch.setattr(
        "sys.argv",
        [
            "admin_cli",
            "--org",
            "Example",
            "--email",
            "  ADMIN@Example.Test ",
            "--password",
            "this-password-is-valid",
        ],
    )
    monkeypatch.setattr(admin_cli.psycopg2, "connect", lambda *_: connection)
    admin_cli.main()
    email_params = [
        params
        for query, params in connection.cursor_instance.calls
        if 'public."user"' in query or 'bootstrap_organization_admin' in query
    ]
    assert len(email_params) == 2
    assert all("admin@example.test" in params for params in email_params)


def test_admin_cli_detects_legacy_email_with_global_canonical_lookup(monkeypatch):
    from app import admin_cli

    class Cursor:
        def __init__(self):
            self.calls: list[tuple[str, tuple]] = []

        def execute(self, query, params):
            self.calls.append((query, params))

        def fetchone(self):
            return ("existing-id",)

    class Connection:
        def __init__(self):
            self.cursor_instance = Cursor()
            self.rollback_calls = 0

        def cursor(self):
            return self.cursor_instance

        def rollback(self):
            self.rollback_calls += 1

        def close(self):
            pass

    connection = Connection()
    monkeypatch.setattr(
        "sys.argv",
        [
            "admin_cli",
            "--org",
            "Existing organization",
            "--email",
            "legacy@example.test",
            "--password",
            "this-password-is-valid",
        ],
    )
    monkeypatch.setattr(admin_cli.psycopg2, "connect", lambda *_: connection)
    admin_cli.main()

    lookup_query, lookup_params = connection.cursor_instance.calls[1]
    assert "pg_catalog.lower(pg_catalog.btrim(email))" in lookup_query
    assert "organization_id" not in lookup_query
    assert lookup_params == ("legacy@example.test",)
    assert connection.rollback_calls == 1


def test_admin_cli_reads_newline_terminated_password_from_stdin(monkeypatch):
    from app import admin_cli

    class Cursor:
        def execute(self, *_args):
            pass

        def fetchone(self):
            return ("existing",)

    class Connection:
        def __init__(self):
            self.cursor_instance = Cursor()

        def cursor(self):
            return self.cursor_instance

        def rollback(self):
            pass

        def close(self):
            pass

    connection = Connection()
    monkeypatch.setattr(
        "sys.argv", ["admin_cli", "--org", "Example", "--email", "admin@example.test", "--password-stdin"]
    )
    assert all("this-password-is-valid" not in argument for argument in __import__("sys").argv)
    monkeypatch.setattr("sys.stdin", StringIO("this-password-is-valid\n"))
    monkeypatch.setattr(admin_cli.psycopg2, "connect", lambda *_: connection)
    admin_cli.main()


def test_admin_cli_rejects_stdin_without_newline_before_connecting(monkeypatch):
    from app import admin_cli

    monkeypatch.setattr(
        "sys.argv", ["admin_cli", "--org", "Example", "--email", "admin@example.test", "--password-stdin"]
    )
    monkeypatch.setattr("sys.stdin", StringIO("this-password-is-valid"))
    monkeypatch.setattr(admin_cli.psycopg2, "connect", lambda *_: pytest.fail("must not connect"))
    with pytest.raises(SystemExit):
        admin_cli.main()


def test_login_request_strips_and_bounds_email():
    from app.api.auth import LoginRequest

    assert LoginRequest(email="  ADMIN@example.test ", password="short").email == "admin@example.test"
    with pytest.raises(ValueError):
        LoginRequest(email="a" * 321, password="short")
    with pytest.raises(ValueError):
        LoginRequest(email="   ", password="short")


@pytest.mark.asyncio
async def test_login_normalizes_email_and_returns_current_session(client_unauth, seed_data):
    response = await client_unauth.post(
        "/api/auth/login",
        json={"email": "  ADMIN@ALPHA.DE ", "password": "testpass1234"},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "OWNER_ADMIN"
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=lax" in response.headers["set-cookie"]

    session = await client_unauth.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json()["role"] == "OWNER_ADMIN"


@pytest.mark.asyncio
async def test_session_rejects_signed_payload_with_non_string_identity(client_a_admin, seed_data):
    malformed = URLSafeTimedSerializer(settings.session_secret).dumps(
        {"uid": 1, "oid": str(seed_data["org_a_id"])}, salt="hv-session"
    )
    client_a_admin.cookies.set(settings.session_cookie_name, malformed)
    response = await client_a_admin.get("/api/auth/session")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_login_rejects_empty_and_oversized_email_before_lookup(client_unauth):
    for email in ("   ", "a" * 321):
        response = await client_unauth.post(
            "/api/auth/login", json={"email": email, "password": "testpass1234"}
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_login_failures_have_identical_public_response(client_unauth, monkeypatch, seed_data):
    from app.api import auth as auth_api

    original_verify = auth_api.verify_password
    verified_hashes: list[str] = []

    def spy_verify(password: str, password_hash: str) -> bool:
        verified_hashes.append(password_hash)
        return original_verify(password, password_hash)

    monkeypatch.setattr(auth_api, "verify_password", spy_verify)
    responses = []
    for email, password in (("missing@example.test", "wrongpassword"), ("admin@alpha.de", "wrongpassword")):
        response = await client_unauth.post("/api/auth/login", json={"email": email, "password": password})
        responses.append((response.status_code, response.json()))
    assert responses == [INVALID_CREDENTIALS] * 2
    assert verified_hashes.count(auth_api._DUMMY_PASSWORD_HASH) == 1


@pytest.mark.asyncio
async def test_login_sensitive_failures_have_one_public_response(client_unauth):
    # A second active account for one canonical address cannot be created
    # across organizations at all (issue #134, uq_user_signin_email), so the
    # ambiguous-lookup class no longer exists; every remaining sensitive
    # failure still answers with the identical public receipt.
    rows = [
        {"email": f"inactive-{uuid.uuid4().hex}@example.test", "is_active": False},
        {"email": f"memberless-{uuid.uuid4().hex}@example.test", "membership": False},
        {"email": f"valid-{uuid.uuid4().hex}@example.test", "password": "wrong-password"},
        {"email": f"invalid-hash-{uuid.uuid4().hex}@example.test", "password_hash": "not-an-argon2-hash"},
    ]
    with temporary_auth_rows(rows):
        responses = []
        for row in rows:
            response = await client_unauth.post(
                "/api/auth/login",
                json={"email": row["email"], "password": row.get("password", "testpass1234")},
            )
            responses.append((response.status_code, response.json()))
        assert responses == [INVALID_CREDENTIALS] * len(rows)


@pytest.mark.asyncio
async def test_role_in_cookie_is_not_trusted(client_a_admin):
    token = create_session_token(uuid.uuid4(), uuid.uuid4())
    client_a_admin.cookies.set("hv_session", token)
    response = await client_a_admin.get("/api/auth/session")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_session_rejects_known_user_with_wrong_organization(client_a_admin, seed_data):
    token = create_session_token(seed_data["user_a_admin_id"], seed_data["org_b_id"])
    client_a_admin.cookies.set(settings.session_cookie_name, token)
    response = await client_a_admin.get("/api/auth/session")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_legacy_role_cookie_is_rejected(client_a_admin, seed_data):
    legacy_token = URLSafeTimedSerializer(settings.session_secret).dumps(
        {
            "uid": str(seed_data["user_a_admin_id"]),
            "oid": str(seed_data["org_a_id"]),
            "role": "OWNER_ADMIN",
        },
        salt="hv-session",
    )
    client_a_admin.cookies.set(settings.session_cookie_name, legacy_token)
    response = await client_a_admin.get("/api/users")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_membership_role_change_is_visible_on_next_request(
    client_a_admin, seed_data
):
    before = await client_a_admin.get("/api/users")
    assert before.status_code == 200
    from tests.conftest import MIGRATOR_SYNC_URL

    connection = psycopg2.connect(MIGRATOR_SYNC_URL)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE public.membership SET role = 'READ_ONLY' "
                "WHERE user_id = %s AND organization_id = %s",
                (str(seed_data["user_a_admin_id"]), str(seed_data["org_a_id"])),
            )
        connection.commit()
        session_response = await client_a_admin.get("/api/auth/session")
        assert session_response.status_code == 200
        assert session_response.json()["role"] == "READ_ONLY"
        response = await client_a_admin.post(
            "/api/users",
            json={"email": "blocked@example.test", "password": "this-password-is-valid", "role": "CLERK"},
        )
        assert response.status_code == 403
    finally:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE public.membership SET role = 'OWNER_ADMIN' "
                "WHERE user_id = %s AND organization_id = %s",
                (str(seed_data["user_a_admin_id"]), str(seed_data["org_a_id"])),
            )
        connection.commit()
        connection.close()


@pytest.mark.asyncio
async def test_session_is_invalid_immediately_after_user_deactivation(seed_data):
    from tests.conftest import MIGRATOR_SYNC_URL, _api_test_client

    # A durable invalidation must not revoke the shared seed's later test cookies.
    rows = [{"email": f"deactivation-{uuid.uuid4()}@example.test", "role": "OWNER_ADMIN"}]
    with temporary_auth_rows(rows):
        user = rows[0]
        token = create_session_token(user["user_id"], user["organization_id"])
        async with _api_test_client(cookies={settings.session_cookie_name: token}) as client:
            with psycopg2.connect(MIGRATOR_SYNC_URL) as connection:
                with connection.cursor() as cursor:
                    cursor.execute('UPDATE public."user" SET is_active = false WHERE id = %s', (str(user["user_id"]),))
            response = await client.get("/api/auth/session")
            assert response.status_code == 401
            with psycopg2.connect(MIGRATOR_SYNC_URL) as connection:
                with connection.cursor() as cursor:
                    cursor.execute('UPDATE public."user" SET is_active = true WHERE id = %s', (str(user["user_id"]),))
            # Reactivation must not resurrect the old cookie either.
            assert (await client.get("/api/auth/session")).status_code == 401


@pytest.mark.asyncio
async def test_user_create_enforces_new_password_bounds(client_a_admin):
    created_user_ids: list[str] = []
    try:
        for length, expected_status in ((11, 422), (12, 201), (128, 201), (129, 422)):
            response = await client_a_admin.post(
                "/api/users",
                json={
                    "email": f"password-{length}-{uuid.uuid4().hex}@example.test",
                    "password": "a" * length,
                    "role": "CLERK",
                },
            )
            assert response.status_code == expected_status
            if expected_status == 201:
                created_user_ids.append(response.json()["id"])
    finally:
        if created_user_ids:
            from tests.conftest import MIGRATOR_SYNC_URL

            connection = psycopg2.connect(MIGRATOR_SYNC_URL)
            try:
                with connection.cursor() as cursor:
                    for user_id in created_user_ids:
                        cursor.execute("DELETE FROM public.membership WHERE user_id = %s", (user_id,))
                        cursor.execute('DELETE FROM public."user" WHERE id = %s', (user_id,))
                connection.commit()
            finally:
                connection.close()


@pytest.mark.asyncio
async def test_user_create_stores_canonical_email_and_rejects_same_org_variant(client_a_admin):
    created_user_ids: list[str] = []
    raw_email = f"  Admin-{uuid.uuid4().hex}@Example.Test "
    canonical_email = raw_email.strip().lower()
    try:
        created = await client_a_admin.post(
            "/api/users",
            json={"email": raw_email, "password": "this-password-is-valid", "role": "CLERK"},
        )
        assert created.status_code == 201
        assert created.json()["email"] == canonical_email
        created_user_ids.append(created.json()["id"])

        duplicate = await client_a_admin.post(
            "/api/users",
            json={"email": canonical_email.upper(), "password": "this-password-is-valid", "role": "CLERK"},
        )
        assert duplicate.status_code == 409
    finally:
        if created_user_ids:
            from tests.conftest import MIGRATOR_SYNC_URL

            connection = psycopg2.connect(MIGRATOR_SYNC_URL)
            try:
                with connection.cursor() as cursor:
                    for user_id in created_user_ids:
                        cursor.execute("DELETE FROM public.membership WHERE user_id = %s", (user_id,))
                        cursor.execute('DELETE FROM public."user" WHERE id = %s', (user_id,))
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.close()


@pytest.mark.asyncio
async def test_user_create_rejects_normalized_legacy_email_without_a_server_error(seed_data):
    from app.main import app
    from tests.conftest import MIGRATOR_SYNC_URL

    legacy_user_id = uuid.uuid4()
    canonical_email = f"legacy-{uuid.uuid4().hex}@example.test"
    legacy_email = f"  {canonical_email.upper()} "
    connection = psycopg2.connect(MIGRATOR_SYNC_URL)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO public."user" (id, organization_id, email, password_hash, display_name) '
                "VALUES (%s, %s, %s, %s, %s)",
                (
                    str(legacy_user_id),
                    str(seed_data["org_a_id"]),
                    legacy_email,
                    hash_password("testpass1234"),
                    "Legacy user",
                ),
            )
        connection.commit()

        token = create_session_token(seed_data["user_a_admin_id"], seed_data["org_a_id"])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
            cookies={settings.session_cookie_name: token},
        ) as client:
            response = await client.post(
                "/api/users",
                json={
                    "email": canonical_email,
                    "password": "this-password-is-valid",
                    "role": "CLERK",
                },
            )
        assert response.status_code == 409
        assert response.json() == {"detail": "Diese E-Mail-Adresse kann nicht verwendet werden."}
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM public.membership WHERE user_id = %s", (str(legacy_user_id),))
                cursor.execute('DELETE FROM public."user" WHERE id = %s', (str(legacy_user_id),))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


@pytest.mark.asyncio
async def test_user_create_rejects_another_organizations_email_with_the_generic_receipt(seed_data):
    # A sign-in address belongs to exactly one organization (issue #134): the
    # admin of organization B reusing organization A's address is refused with
    # the same generic receipt as an own-organization duplicate, so login and
    # password reset of the legitimate account keep working.
    from app.main import app

    token = create_session_token(seed_data["user_b_admin_id"], seed_data["org_b_id"])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        cookies={settings.session_cookie_name: token},
    ) as client:
        response = await client.post(
            "/api/users",
            json={
                "email": "admin@alpha.de",
                "password": "this-password-is-valid",
                "role": "CLERK",
            },
        )
        assert response.status_code == 409
        assert response.json() == {"detail": "Diese E-Mail-Adresse kann nicht verwendet werden."}

        login = await client.post(
            "/api/auth/login", json={"email": "admin@alpha.de", "password": "testpass1234"}
        )
        assert login.status_code == 200


# Issue #562: an administrator whose creations keep being refused as taken is
# probing for sign-in addresses; the bound is 20 refusals within 10 minutes.
SIGNIN_ADDRESS_TAKEN = {"detail": "Diese E-Mail-Adresse kann nicht verwendet werden."}
USER_CREATION_WAIT = {"detail": "Zu viele abgelehnte Versuche, einen Benutzer anzulegen. Bitte versuchen Sie es später erneut."}
REFUSALS_BEFORE_WAIT = 20
WAIT_SECONDS = 10 * 60


def _free_address():
    return f"colleague-{uuid.uuid4().hex[:12]}@example.test"


async def _create_user(client, email, role="CLERK"):
    return await client.post(
        "/api/users", json={"email": email, "password": "this-password-is-valid", "role": role}
    )


async def _own_address(client):
    users = (await client.get("/api/users")).json()
    return next(user["email"] for user in users if user["role"] == "OWNER_ADMIN")


@pytest.mark.asyncio
async def test_user_creation_waits_after_twenty_refusals_and_resumes_after_ten_minutes(
    client_b_admin, seed_data, throttle_clock
):
    own = await _own_address(client_b_admin)
    refusals = [
        await _create_user(client_b_admin, own if index % 2 else " ADMIN@alpha.de ")
        for index in range(REFUSALS_BEFORE_WAIT)
    ]
    # Below the bound every refusal is the unchanged generic receipt, and an
    # address of another organization looks exactly like an own duplicate.
    assert [response.status_code for response in refusals] == [409] * REFUSALS_BEFORE_WAIT
    assert {response.content for response in refusals} == {refusals[0].content}
    assert refusals[0].json() == SIGNIN_ADDRESS_TAKEN
    assert all("retry-after" not in response.headers for response in refusals)

    # The wait does not depend on the address: taken here, taken elsewhere or free.
    free = _free_address()
    waits = [await _create_user(client_b_admin, address) for address in (free, "admin@alpha.de", own)]
    assert [response.status_code for response in waits] == [429] * 3
    assert {response.content for response in waits} == {waits[0].content}
    assert waits[0].json() == USER_CREATION_WAIT
    assert {response.headers["retry-after"] for response in waits} == {str(WAIT_SECONDS)}
    assert free not in [user["email"] for user in (await client_b_admin.get("/api/users")).json()]

    throttle_clock.advance(10)
    assert (await _create_user(client_b_admin, free)).status_code == 201
    # A fresh window: the count starts again from zero.
    assert (await _create_user(client_b_admin, own)).status_code == 409


@pytest.mark.asyncio
async def test_successful_creations_neither_count_nor_clear_the_refusals(client_b_admin, seed_data, throttle_clock):
    refused = [await _create_user(client_b_admin, "admin@alpha.de") for _ in range(REFUSALS_BEFORE_WAIT - 1)]
    assert {response.status_code for response in refused} == {409}
    # More successes than the bound would trip the wait if they counted, and
    # clear the nineteen refusals if success reset the count.
    created = [await _create_user(client_b_admin, _free_address()) for _ in range(REFUSALS_BEFORE_WAIT + 2)]
    assert {response.status_code for response in created} == {201}
    assert (await _create_user(client_b_admin, "admin@alpha.de")).status_code == 409
    assert (await _create_user(client_b_admin, _free_address())).status_code == 429


@pytest.mark.asyncio
async def test_a_mistyped_colleague_address_is_never_throttled(client_a_admin, seed_data, throttle_clock):
    own = await _own_address(client_a_admin)
    for _ in range(3):
        assert [(await _create_user(client_a_admin, own)).status_code for _ in range(2)] == [409, 409]
        assert (await _create_user(client_a_admin, _free_address())).status_code == 201
        throttle_clock.advance(12 * 60)


@asynccontextmanager
async def _second_administrator(client, organization_id):
    """A second OWNER_ADMIN of the organization of `client`, as its own signed-in client."""
    from app.main import app
    from tests.conftest import _make_session_cookie

    colleague = await _create_user(client, _free_address(), role="OWNER_ADMIN")
    assert colleague.status_code == 201, colleague.text
    token = _make_session_cookie(uuid.UUID(colleague.json()["id"]), organization_id)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        cookies={settings.session_cookie_name: token},
    ) as second_admin:
        yield second_admin


@pytest.mark.asyncio
async def test_the_wait_belongs_to_the_acting_organization_alone(client_a_admin, client_b_admin, seed_data, throttle_clock):
    async with _second_administrator(client_b_admin, seed_data["org_b_id"]) as second_admin:
        for _ in range(REFUSALS_BEFORE_WAIT):
            assert (await _create_user(client_b_admin, "admin@alpha.de")).status_code == 409
        assert (await _create_user(client_b_admin, _free_address())).status_code == 429

        # Another organization is not slowed down, and its refusals count for itself.
        assert (await _create_user(client_a_admin, _free_address())).status_code == 201
        assert (await _create_user(client_a_admin, "admin@beta.de")).status_code == 409
        # A colleague of the waiting administrator is: further administrator accounts do not
        # multiply the bound (issue #974).
        assert (await _create_user(second_admin, _free_address())).status_code == 429


@pytest.mark.asyncio
async def test_two_administrators_of_one_organization_share_the_bound(client_b_admin, seed_data, throttle_clock):
    async with _second_administrator(client_b_admin, seed_data["org_b_id"]) as second_admin:
        own = await _own_address(client_b_admin)
        first = [await _create_user(client_b_admin, "admin@alpha.de") for _ in range(12)]
        second = [await _create_user(second_admin, "admin@alpha.de") for _ in range(REFUSALS_BEFORE_WAIT - 12)]
        # Twenty refusals in all, whoever made them: each is the generic receipt, no wait before the 21st.
        assert {response.status_code for response in first + second} == {409}
        assert all("retry-after" not in response.headers for response in first + second)

        # Both wait now, whatever the address is: free, taken elsewhere or taken here.
        waits = [
            await _create_user(client, address)
            for client in (client_b_admin, second_admin)
            for address in (_free_address(), "admin@alpha.de", own)
        ]
        assert [response.status_code for response in waits] == [429] * 6
        assert {response.content for response in waits} == {waits[0].content}
        assert waits[0].json() == USER_CREATION_WAIT
        assert {response.headers["retry-after"] for response in waits} == {str(WAIT_SECONDS)}

        throttle_clock.advance(10)
        assert (await _create_user(second_admin, _free_address())).status_code == 201
        assert (await _create_user(client_b_admin, _free_address())).status_code == 201


@pytest.mark.asyncio
async def test_a_wait_of_the_administrator_does_not_use_up_the_organizations_count(
    client_b_admin, seed_data, throttle_clock
):
    async with _second_administrator(client_b_admin, seed_data["org_b_id"]) as second_admin:
        # The organization's window opens at the first refusal and is over before the
        # administrator's own one is, so that the administrator is waiting while the
        # organization's count is nearly empty: 5 refusals in its new window.
        assert (await _create_user(second_admin, "admin@alpha.de")).status_code == 409
        throttle_clock.advance(9)
        assert [(await _create_user(client_b_admin, "admin@alpha.de")).status_code for _ in range(15)] == [409] * 15
        throttle_clock.advance(2)
        assert [(await _create_user(client_b_admin, "admin@alpha.de")).status_code for _ in range(5)] == [409] * 5

        # The waiting administrator keeps asking: these answers are no refusals of a taken address.
        assert {(await _create_user(client_b_admin, _free_address())).status_code for _ in range(30)} == {429}

        # So the colleague still has the organization's remaining 15 refusals, and only those.
        remaining = [(await _create_user(second_admin, "admin@alpha.de")).status_code for _ in range(16)]
        assert remaining == [409] * 15 + [429]


@pytest.mark.asyncio
async def test_a_wait_of_the_organization_does_not_use_up_the_administrators_count(
    client_b_admin, seed_data, throttle_clock
):
    async with _second_administrator(client_b_admin, seed_data["org_b_id"]) as second_admin:
        for _ in range(REFUSALS_BEFORE_WAIT):
            assert (await _create_user(second_admin, "admin@alpha.de")).status_code == 409
        throttle_clock.advance(9)
        # The organization waits one more minute; an administrator who keeps asking meanwhile is no probe.
        assert {(await _create_user(client_b_admin, _free_address())).status_code for _ in range(10)} == {429}
        throttle_clock.advance(1)
        refusals = [(await _create_user(client_b_admin, "admin@alpha.de")).status_code for _ in range(REFUSALS_BEFORE_WAIT + 1)]
        assert refusals == [409] * REFUSALS_BEFORE_WAIT + [429]


@pytest.mark.asyncio
async def test_the_wait_without_a_lockout_ends_with_the_failure_window(client_b_admin, seed_data, throttle_clock):
    from datetime import timedelta
    from app.core.rate_limit import key_hash
    from tests.conftest import MIGRATOR_SYNC_URL

    # An over-full window without a lock, as an interrupted request leaves it.
    digest = key_hash("user_create_refusal", "email", f"{seed_data['user_b_admin_id']}@user-create.invalid")
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO auth_throttle(key_kind,key_hash,window_start,failures,updated_at) VALUES ('email',%s,%s,%s,%s)",
            (digest, throttle_clock.now - timedelta(minutes=4), REFUSALS_BEFORE_WAIT, throttle_clock.now),
        )
    wait = await _create_user(client_b_admin, _free_address())
    assert wait.status_code == 429
    assert wait.headers["retry-after"] == str(6 * 60)
    throttle_clock.advance(6)
    assert (await _create_user(client_b_admin, _free_address())).status_code == 201


@pytest.mark.asyncio
async def test_a_burst_of_refused_creations_exceeding_the_pool_neither_deadlocks_nor_stalls_others(
    client_a_admin, client_b_admin, seed_data, throttle_clock
):
    import asyncio
    import time
    from app.core.db import get_engine

    # More concurrent creations than the pool has connections: a request that
    # holds its connection and the organization's exclusive lock must never wait
    # for a second connection, or the others wait for that lock until it times out.
    pool = get_engine().pool
    burst = 2 * (pool.size() + pool._max_overflow) + 10

    async def timed(call):
        started = time.monotonic()
        response = await call
        return response, time.monotonic() - started

    async def other_organization():
        await asyncio.sleep(0.3)
        return await timed(client_a_admin.get("/api/users"))

    started = time.monotonic()
    *answers, (other, other_seconds) = await asyncio.gather(
        *[timed(_create_user(client_b_admin, "admin@alpha.de")) for _ in range(burst)],
        other_organization(),
    )
    seconds = time.monotonic() - started

    responses = [response for response, _ in answers]
    assert sorted(response.status_code for response in responses) == (
        [409] * REFUSALS_BEFORE_WAIT + [429] * (burst - REFUSALS_BEFORE_WAIT)
    ), {(response.status_code, response.text[:80]) for response in responses}
    refused = [response for response in responses if response.status_code == 409]
    assert len({response.content for response in refused}) == 1
    assert refused[0].json() == SIGNIN_ADDRESS_TAKEN
    # The test database cancels a lock wait after five seconds.
    assert seconds < 4, seconds
    assert other.status_code == 200
    assert other_seconds < 4, other_seconds


# Issue #940: the invitation route is the second place where an administrator can
# try sign-in addresses of the whole instance. It answers a taken address like the
# creation does and counts its refusals into the same count per administrator.
USER_INVITE_WAIT = {"detail": "Zu viele abgelehnte Versuche, einen Benutzer einzuladen. Bitte versuchen Sie es später erneut."}


async def _invite(client, email, role="CLERK"):
    return await client.post("/api/users/invitations", json={"email": email, "role": role})


async def _invited_addresses(client):
    return [item["email"] for item in (await client.get("/api/users/invitations")).json()]


# Successful invitations stay pending in the organization until the module ends and
# test_user_invitation.py expects organization B to have none: the tests that invite
# successfully act as the administrator of organization A and probe with addresses of B.
@pytest.fixture(scope="module", autouse=True)
def discard_invitations_when_the_module_ends():
    """The invitations these tests commit are synthetic and leave with the module (#425).

    The 0184 downgrade refuses to discard an invitation, so the whole-chain downgrade rehearsals that run later in
    the same session (``test_m7_dunning.py``, ``test_session_review_access.py``) would fail on them. Only the rows
    committed while this module runs go: one that was there before it started belongs to someone else."""
    from tests.conftest import discarding_new_user_invitations

    with discarding_new_user_invitations():
        yield


def test_a_module_cleanup_discards_only_the_invitations_committed_while_it_ran(seed_data):
    from tests.conftest import MIGRATOR_SYNC_URL, discard_user_invitations, discarding_new_user_invitations

    earlier, later = (f"{name}-{uuid.uuid4().hex[:8]}@example.test" for name in ("earlier", "later"))

    def commit(address):
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO user_invitation(organization_id,email,role,invited_by,token_hash,expires_at) "
                "VALUES (%s,%s,'CLERK',%s,sha256(convert_to(%s,'UTF8')),now()+interval '72 hours')",
                (str(seed_data["org_a_id"]), address, str(seed_data["user_a_admin_id"]), address),
            )

    def present():
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT email FROM user_invitation WHERE email=ANY(%s)", ([earlier, later],))
            return {row[0] for row in cursor}

    commit(earlier)
    try:
        with discarding_new_user_invitations():
            commit(later)
            assert present() == {earlier, later}
        assert present() == {earlier}
    finally:
        discard_user_invitations(earlier, later)


def _in_mode(monkeypatch, confirmed_second_factor, seed_data, mode):
    monkeypatch.setattr(settings, "deployment_mode", mode)
    confirmed_second_factor(seed_data["org_a_id"], seed_data["user_a_admin_id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["selfhost", "hosted"])
async def test_invitation_waits_after_twenty_refusals_and_resumes_after_ten_minutes(
    client_a_admin, seed_data, throttle_clock, signup_mail, monkeypatch, confirmed_second_factor, mode
):
    _in_mode(monkeypatch, confirmed_second_factor, seed_data, mode)
    own = await _own_address(client_a_admin)
    refusals = [
        await _invite(client_a_admin, own if index % 2 else " ADMIN@beta.de ")
        for index in range(REFUSALS_BEFORE_WAIT)
    ]
    # Below the bound every refusal is the generic sentence of the user creation, and
    # an address of another organization looks exactly like one of the own organization.
    assert [response.status_code for response in refusals] == [409] * REFUSALS_BEFORE_WAIT
    assert {response.content for response in refusals} == {refusals[0].content}
    assert refusals[0].json() == SIGNIN_ADDRESS_TAKEN
    assert all("retry-after" not in response.headers for response in refusals)

    # The wait does not depend on the address: free, taken elsewhere or taken here.
    free = _free_address()
    waits = [await _invite(client_a_admin, address) for address in (free, "admin@beta.de", own)]
    assert [response.status_code for response in waits] == [429] * 3
    assert {response.content for response in waits} == {waits[0].content}
    assert waits[0].json() == USER_INVITE_WAIT
    assert {response.headers["retry-after"] for response in waits} == {str(WAIT_SECONDS)}
    assert free not in await _invited_addresses(client_a_admin)
    assert signup_mail.messages == []

    throttle_clock.advance(10)
    assert (await _invite(client_a_admin, free)).status_code == 201
    assert len(signup_mail.messages) == 1
    # A fresh window: the count starts again from zero.
    assert (await _invite(client_a_admin, "admin@beta.de")).status_code == 409


@pytest.mark.asyncio
async def test_a_refused_invitation_uses_up_neither_the_ip_nor_the_recipient_window(
    client_a_admin, seed_data, throttle_clock, signup_mail, monkeypatch, confirmed_second_factor
):
    # Hosted mode allows 10 invitations per IP and 15 minutes: refusals send no mail
    # and must not spend that budget, or the wait would start at 11, not at 21.
    _in_mode(monkeypatch, confirmed_second_factor, seed_data, "hosted")
    refusals = [await _invite(client_a_admin, "admin@beta.de") for _ in range(REFUSALS_BEFORE_WAIT)]
    assert {response.status_code for response in refusals} == {409}
    assert (await _invite(client_a_admin, _free_address())).status_code == 429
    throttle_clock.advance(10)
    assert [(await _invite(client_a_admin, _free_address())).status_code for _ in range(10)] == [201] * 10
    assert (await _invite(client_a_admin, _free_address())).status_code == 429


@pytest.mark.asyncio
async def test_invitation_and_creation_refusals_fill_one_count(client_b_admin, seed_data, throttle_clock, signup_mail):
    for index in range(REFUSALS_BEFORE_WAIT):
        attempt = _create_user if index % 2 else _invite
        assert (await attempt(client_b_admin, "admin@alpha.de")).status_code == 409
    # Mixing the two routes does not double the bound: each of them waits now.
    created = await _create_user(client_b_admin, _free_address())
    invited = await _invite(client_b_admin, _free_address())
    assert (created.status_code, created.json()) == (429, USER_CREATION_WAIT)
    assert (invited.status_code, invited.json()) == (429, USER_INVITE_WAIT)
    assert created.headers["retry-after"] == invited.headers["retry-after"] == str(WAIT_SECONDS)


@pytest.mark.asyncio
async def test_successful_invitations_neither_count_nor_clear_the_refusals(
    client_a_admin, seed_data, throttle_clock, signup_mail
):
    refused = [await _invite(client_a_admin, "admin@beta.de") for _ in range(REFUSALS_BEFORE_WAIT - 1)]
    assert {response.status_code for response in refused} == {409}
    # Three successes would trip the wait if they counted, and clear the nineteen
    # refusals if a success reset the count.
    assert [(await _invite(client_a_admin, _free_address())).status_code for _ in range(3)] == [201] * 3
    assert (await _invite(client_a_admin, "admin@beta.de")).status_code == 409
    assert (await _invite(client_a_admin, _free_address())).status_code == 429


@pytest.mark.asyncio
async def test_a_mistyped_colleague_address_never_throttles_an_invitation(
    client_a_admin, seed_data, throttle_clock, signup_mail
):
    own = await _own_address(client_a_admin)
    for _ in range(3):
        assert [(await _invite(client_a_admin, own)).status_code for _ in range(2)] == [409, 409]
        assert (await _invite(client_a_admin, _free_address())).status_code == 201
        throttle_clock.advance(12 * 60)


@pytest.mark.asyncio
async def test_other_refusals_of_an_invitation_do_not_count(client_a_admin, seed_data, throttle_clock, signup_mail):
    pending = _free_address()
    assert (await _invite(client_a_admin, pending)).status_code == 201
    # A pending invitation of the own organization says nothing about other
    # organizations: it never counts, however often it is tried.
    duplicates = [await _invite(client_a_admin, pending) for _ in range(REFUSALS_BEFORE_WAIT + 2)]
    assert {response.status_code for response in duplicates} == {409}
    assert {response.json()["detail"] for response in duplicates} == {"Für diese Adresse besteht bereits eine offene Einladung."}
    assert (await _invite(client_a_admin, _free_address())).status_code == 201


@pytest.mark.asyncio
async def test_the_invitation_wait_belongs_to_the_acting_organization_alone(
    client_a_admin, client_b_admin, seed_data, throttle_clock, signup_mail
):
    async with _second_administrator(client_b_admin, seed_data["org_b_id"]) as second_admin:
        for _ in range(REFUSALS_BEFORE_WAIT):
            assert (await _invite(client_b_admin, "admin@alpha.de")).status_code == 409
        assert (await _invite(client_b_admin, _free_address())).status_code == 429

        # Another organization is not slowed down, and its refusals count for itself.
        assert (await _invite(client_a_admin, _free_address())).status_code == 201
        assert (await _invite(client_a_admin, "admin@beta.de")).status_code == 409
        # A colleague of the waiting administrator is: the bound is the organization's (issue #974).
        assert (await _invite(second_admin, _free_address())).status_code == 429


@pytest.mark.asyncio
async def test_creating_and_inviting_administrators_of_one_organization_fill_one_count(
    client_b_admin, seed_data, throttle_clock, signup_mail
):
    async with _second_administrator(client_b_admin, seed_data["org_b_id"]) as second_admin:
        invited = [await _invite(client_b_admin, "admin@alpha.de") for _ in range(12)]
        created = [await _create_user(second_admin, "admin@alpha.de") for _ in range(REFUSALS_BEFORE_WAIT - 12)]
        assert {response.status_code for response in invited + created} == {409}
        # The 21st attempt of either form by either administrator waits, in the wording of its form.
        answers = [
            (await _invite(second_admin, _free_address())),
            (await _create_user(client_b_admin, _free_address())),
        ]
        assert [(response.status_code, response.json()) for response in answers] == [
            (429, USER_INVITE_WAIT), (429, USER_CREATION_WAIT),
        ]
        assert {response.headers["retry-after"] for response in answers} == {str(WAIT_SECONDS)}


@pytest.mark.asyncio
async def test_a_burst_of_refused_invitations_exceeding_the_pool_neither_deadlocks_nor_stalls_others(
    client_a_admin, client_b_admin, seed_data, throttle_clock, signup_mail
):
    import asyncio
    import time
    from app.core.db import get_engine

    # More concurrent invitations than the pool has connections: a request that
    # holds its connection and the organization's exclusive lock must never wait
    # for a second connection (issue #562).
    pool = get_engine().pool
    burst = 2 * (pool.size() + pool._max_overflow) + 10

    async def timed(call):
        started = time.monotonic()
        response = await call
        return response, time.monotonic() - started

    async def other_organization():
        await asyncio.sleep(0.3)
        return await timed(client_a_admin.get("/api/users"))

    started = time.monotonic()
    *answers, (other, other_seconds) = await asyncio.gather(
        *[timed(_invite(client_b_admin, "admin@alpha.de")) for _ in range(burst)],
        other_organization(),
    )
    seconds = time.monotonic() - started

    responses = [response for response, _ in answers]
    assert sorted(response.status_code for response in responses) == (
        [409] * REFUSALS_BEFORE_WAIT + [429] * (burst - REFUSALS_BEFORE_WAIT)
    ), {(response.status_code, response.text[:80]) for response in responses}
    refused = [response for response in responses if response.status_code == 409]
    assert {response.content for response in refused} == {refused[0].content}
    assert refused[0].json() == SIGNIN_ADDRESS_TAKEN
    # The test database cancels a lock wait after five seconds.
    assert seconds < 4, seconds
    assert other.status_code == 200
    assert other_seconds < 4, other_seconds


# Issue #969: what an organization is told about an invitation depends on its own invitations of
# the address alone. A recipient still gets at most three invitation mails an hour across all
# organizations; an organization that would send a fourth is answered like an accepted invitation,
# and only the mail is held back.
MAILS_PER_HOUR = 3
OWN_ADDRESS_BOUND = {"detail": "Zu viele Einladungen für diese Adresse. Bitte versuchen Sie es später erneut."}


def _mails_to(signup_mail, address):
    return [message for message in signup_mail.messages if address in message[2]]


def _link_token(signup_mail, address):
    import re
    from email import policy
    from email.parser import BytesParser
    from urllib.parse import parse_qs, urlsplit

    message = BytesParser(policy=policy.default).parsebytes(_mails_to(signup_mail, address)[-1][0])
    body = message.get_body(preferencelist=("plain",)).get_content()
    link = re.search(r"https://signup.example.test/einladung\?token=\S+", body)[0]
    return parse_qs(urlsplit(link).query)["token"][0]


async def _resend(client, invitation):
    return await client.post(f"/api/users/invitations/{invitation['id']}/resend")


def _look(response):
    """What an answer shows apart from the values that differ per invitation."""
    return response.status_code, sorted(response.headers), sorted(response.json())


async def _pending(client):
    return {item["email"]: item for item in (await client.get("/api/users/invitations")).json()}


@pytest.mark.asyncio
async def test_an_organization_cannot_tell_that_another_organization_invited_an_address(
    client_a_admin, client_b_admin, seed_data, throttle_clock, signup_mail
):
    from datetime import datetime, timedelta

    shared, nobody = _free_address(), _free_address()
    first = await _invite(client_a_admin, shared)
    assert first.status_code == 201
    for _ in range(MAILS_PER_HOUR - 1):
        assert (await _resend(client_a_admin, first.json())).status_code == 200
    assert len(_mails_to(signup_mail, shared)) == MAILS_PER_HOUR

    # B invites the address that A has used up and one that nobody invited: the answers
    # are the same, with no wait, and the recipient gets no fourth mail within the hour.
    seen, baseline = await _invite(client_b_admin, shared), await _invite(client_b_admin, nobody)
    assert (seen.status_code, baseline.status_code) == (201, 201)
    assert _look(seen) == _look(baseline)
    assert "retry-after" not in seen.headers
    assert len(_mails_to(signup_mail, shared)) == MAILS_PER_HOUR
    assert len(_mails_to(signup_mail, nobody)) == 1

    # What B's own list shows is the same too: the row, its fields and its validity.
    pending = await _pending(client_b_admin)
    listed = [pending[shared], pending[nobody]]
    assert {tuple(sorted(item)) for item in listed} == {tuple(sorted(seen.json()))}
    assert {item["role"] for item in listed} == {"CLERK"}
    assert all(item["last_sent_at"] is not None for item in listed)
    for item in listed:
        validity = datetime.fromisoformat(item["expires_at"]) - datetime.fromisoformat(item["created_at"])
        assert abs(validity - timedelta(hours=72)) < timedelta(seconds=1)

    # B's resends behave the same as well: its own bound of three sends per address and hour
    # (the invitation and two resends) is all it ever meets, and A's sends are no part of it.
    resent = {
        address: [await _resend(client_b_admin, invitation) for _ in range(MAILS_PER_HOUR)]
        for address, invitation in ((shared, seen.json()), (nobody, baseline.json()))
    }
    for answers in resent.values():
        assert [response.status_code for response in answers] == [200, 200, 429]
        assert answers[2].json() == OWN_ADDRESS_BOUND
    assert len(_mails_to(signup_mail, shared)) == MAILS_PER_HOUR
    assert len(_mails_to(signup_mail, nobody)) == MAILS_PER_HOUR


@pytest.mark.asyncio
async def test_one_organization_cannot_block_another_organizations_invitation_beyond_the_mails(
    client_a_admin, client_b_admin, client_unauth, seed_data, throttle_clock, signup_mail, monkeypatch
):
    import secrets
    from types import SimpleNamespace
    from app.api import user_invitations

    # The tokens the route mints, to follow the one of an invitation whose mail is held back.
    minted = []
    monkeypatch.setattr(user_invitations, "secrets", SimpleNamespace(
        token_hex=lambda size: minted.append(secrets.token_hex(size)) or minted[-1]
    ))
    address = _free_address()
    blocking = await _invite(client_b_admin, address)
    for _ in range(MAILS_PER_HOUR - 1):
        assert (await _resend(client_b_admin, blocking.json())).status_code == 200
    assert len(_mails_to(signup_mail, address)) == MAILS_PER_HOUR

    # A is told nothing: it invites, lists and resends like for any address, and its own bound
    # (the invitation and two resends) is not used up by B's sends. Only the mail stays back.
    invited = await _invite(client_a_admin, address)
    assert invited.status_code == 201
    assert [(await _resend(client_a_admin, invited.json())).status_code for _ in range(MAILS_PER_HOUR)] == [200, 200, 429]
    assert address in await _pending(client_a_admin)
    assert len(_mails_to(signup_mail, address)) == MAILS_PER_HOUR
    held_token = minted[-1]  # the link of the last invitation whose mail was held back

    # An hour after the third mail the recipient may get the next one: A's resend sends it, and
    # its link replaces the one of the invitation whose mail was held back (that one reached nobody).
    throttle_clock.advance(61)
    assert (await _resend(client_a_admin, invited.json())).status_code == 200
    assert len(_mails_to(signup_mail, address)) == MAILS_PER_HOUR + 1
    link_token = _link_token(signup_mail, address)
    assert link_token != held_token
    old = await client_unauth.post("/api/auth/invitation/accept", json={"token": held_token, "password": "InviteePassword789!"})
    assert old.status_code == 403
    new = await client_unauth.post("/api/auth/invitation/accept", json={"token": link_token, "password": "InviteePassword789!"})
    assert new.status_code == 204


@pytest.mark.asyncio
async def test_a_recipient_gets_three_invitation_mails_an_hour_across_organizations(
    client_a_admin, client_b_admin, seed_data, throttle_clock, signup_mail
):
    address = _free_address()
    from_a = await _invite(client_a_admin, address)
    from_b = await _invite(client_b_admin, address)
    assert (await _resend(client_a_admin, from_a.json())).status_code == 200
    assert len(_mails_to(signup_mail, address)) == MAILS_PER_HOUR

    # Every further send of either organization is accepted and holds its mail back ...
    assert (await _resend(client_b_admin, from_b.json())).status_code == 200
    assert (await _resend(client_a_admin, from_a.json())).status_code == 200
    throttle_clock.advance(30)
    assert (await _resend(client_b_admin, from_b.json())).status_code == 200
    assert len(_mails_to(signup_mail, address)) == MAILS_PER_HOUR

    # ... and does not prolong the hold: an hour after the third mail, not after the last
    # request, the next send mails again.
    throttle_clock.advance(31)
    assert (await _resend(client_a_admin, from_a.json())).status_code == 200
    assert len(_mails_to(signup_mail, address)) == MAILS_PER_HOUR + 1


@pytest.mark.asyncio
async def test_production_cookie_attributes_are_set_and_cleared(client_unauth, monkeypatch, seed_data):
    monkeypatch.setattr(settings, "session_cookie_name", "__Host-hv_session")
    monkeypatch.setattr(settings, "session_cookie_secure", True)
    monkeypatch.setattr(settings, "session_max_age_seconds", 7200)

    login = await client_unauth.post(
        "/api/auth/login", json={"email": "admin@alpha.de", "password": "testpass1234"}
    )
    assert login.status_code == 200
    set_cookie = login.headers["set-cookie"].lower()
    for expected in ("__host-hv_session=", "httponly", "secure", "samesite=lax", "path=/", "max-age=7200"):
        assert expected in set_cookie
    assert "domain=" not in set_cookie

    logout = await client_unauth.post("/api/auth/logout")
    assert logout.status_code == 204
    clear_cookie = logout.headers["set-cookie"].lower()
    for expected in ("__host-hv_session=", "httponly", "secure", "samesite=lax", "path=/", "max-age=0", "expires="):
        assert expected in clear_cookie


@pytest.fixture
def throttle_clock(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.core import rate_limit

    class Clock:
        now = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)

        def advance(self, minutes):
            self.now += timedelta(minutes=minutes)

    clock = Clock()
    monkeypatch.setattr(rate_limit, "utcnow", lambda: clock.now)
    return clock


async def _login(client, email="admin@alpha.de", password="wrong-password", **kwargs):
    return await client.post("/api/auth/login", json={"email": email, "password": password}, **kwargs)


def _public_response(response):
    return response.status_code, response.content, response.headers.raw


@pytest.mark.asyncio
async def test_repeated_wrong_passwords_lock_out_even_a_correct_password(client_unauth, seed_data):
    # No service imports: this must fail against an unthrottled login.
    from app.core.deployment_policy import get_deployment_policy

    count = 5 if get_deployment_policy().rate_limit_profile == "strict" else 10
    for _ in range(count):
        assert (await _login(client_unauth)).status_code == 401
    assert (await _login(client_unauth, password="testpass1234")).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,ip_limit,email_limit,lock_minutes", [("selfhost", 20, 10, 15), ("hosted", 10, 5, 30)])
async def test_profile_limits_email_and_ip_independently(client_unauth, seed_data, monkeypatch, throttle_clock, mode, ip_limit, email_limit, lock_minutes):
    from app.core.config import Settings
    from app.core.rate_limit import key_hash
    from tests.conftest import MIGRATOR_SYNC_URL

    monkeypatch.setenv("HV_DEPLOYMENT_MODE", mode)
    monkeypatch.setattr(settings, "deployment_mode", Settings(_env_file=None).deployment_mode)
    for index in range(email_limit):
        # Distinct direct peers prevent the IP threshold from masking email limits.
        from app.main import app
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(f"192.0.2.{index + 1}", 123)), base_url="http://test") as client:
            assert (await _login(client, email=" ADMIN@ALPHA.DE ")).status_code == 401
    assert (await _login(client_unauth, password="testpass1234")).status_code == 401
    throttle_clock.advance(lock_minutes)
    assert (await _login(client_unauth, password="testpass1234")).status_code == 200

    for index in range(ip_limit):
        assert (await _login(client_unauth, email=f"unknown-{index}@example.test")).status_code == 401
    assert (await _login(client_unauth, email="other@example.test")).status_code == 401
    assert (await _login(client_unauth, password="testpass1234")).status_code == 401
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT failures,locked_until FROM auth_throttle WHERE key_kind='ip' AND key_hash=%s", (key_hash("login", "ip", "127.0.0.1"),))
        failures, until = cursor.fetchone()
        assert failures == ip_limit + 2
        assert until == throttle_clock.now + __import__("datetime").timedelta(minutes=lock_minutes)
    throttle_clock.advance(lock_minutes)
    assert (await _login(client_unauth, password="testpass1234")).status_code == 200


@pytest.mark.asyncio
async def test_success_without_failures_does_not_start_the_ip_failure_window(client_unauth, seed_data, monkeypatch, throttle_clock):
    from app.api import auth as auth_api
    from app.core.deployment_policy import get_deployment_policy

    monkeypatch.setattr(auth_api, "verify_password", lambda password, _: password == "testpass1234")
    rules = get_deployment_policy().rate_limit_rules
    assert (await _login(client_unauth, password="testpass1234")).status_code == 200
    throttle_clock.advance(rules.window_minutes - 1)
    assert (await _login(client_unauth, email="first-failure@example.test")).status_code == 401
    throttle_clock.advance(1)
    for index in range(rules.ip_failures - 1):
        assert (await _login(client_unauth, email=f"missing-{index}@example.test")).status_code == 401
    assert (await _login(client_unauth, password="testpass1234")).status_code == 401


@pytest.mark.asyncio
async def test_success_resets_only_email_and_failure_window_expires(client_unauth, seed_data, throttle_clock):
    from app.core.deployment_policy import get_deployment_policy
    from tests.conftest import MIGRATOR_SYNC_URL

    rules = get_deployment_policy().rate_limit_rules
    for _ in range(rules.email_failures - 1):
        await _login(client_unauth)
    throttle_clock.advance(rules.window_minutes)
    await _login(client_unauth)
    assert (await _login(client_unauth, password="testpass1234")).status_code == 200
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT key_kind,failures FROM auth_throttle")
        assert cursor.fetchall() == [("ip", 1)]
    for _ in range(rules.email_failures - 1):
        await _login(client_unauth)
    assert (await _login(client_unauth, password="testpass1234")).status_code == 200


@pytest.mark.asyncio
async def test_lockout_survives_new_app_and_session_and_escalates_to_cap(client_unauth, seed_data, monkeypatch, throttle_clock):
    from datetime import timedelta
    from fastapi import FastAPI
    from app.api.auth import router
    from app.core.rate_limit import key_hash
    from tests.conftest import MIGRATOR_SYNC_URL

    monkeypatch.setattr(settings, "deployment_mode", "hosted")
    for minutes in (30, 60, 120, 240, 480, 960, 1440, 1440):
        for _ in range(5):
            await _login(client_unauth)
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT locked_until FROM auth_throttle WHERE key_kind='email' AND key_hash=%s", (key_hash("login", "email", "admin@alpha.de"),))
            assert cursor.fetchone() == (throttle_clock.now + timedelta(minutes=minutes),)
        fresh_app = FastAPI()
        fresh_app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh_app), base_url="http://test") as restarted:
            assert (await _login(restarted, password="testpass1234")).status_code == 401
        throttle_clock.advance(minutes)
    assert (await _login(client_unauth, password="testpass1234")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("trusted", [False, True])
async def test_forwarded_ip_is_used_only_by_trusted_proxy_middleware(seed_data, trusted):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    from app.main import app
    from app.core.rate_limit import key_hash
    from tests.conftest import MIGRATOR_SYNC_URL

    wrapped = ProxyHeadersMiddleware(app, trusted_hosts=["192.0.2.1"] if trusted else [])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped, client=("192.0.2.1", 123)), base_url="http://test") as client:
        await _login(client, headers={"X-Forwarded-For": "203.0.113.5, 192.0.2.1"})
    expected_ip = "203.0.113.5" if trusted else "192.0.2.1"
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT key_hash FROM auth_throttle WHERE key_kind='ip'")
        assert bytes(cursor.fetchone()[0]) == key_hash("login", "ip", expected_ip)


@pytest.mark.asyncio
async def test_locked_unknown_and_wrong_password_responses_are_byte_identical(client_unauth, seed_data, monkeypatch, throttle_clock, caplog):
    from app.api import auth as auth_api
    from app.core.deployment_policy import get_deployment_policy
    from app.core.rate_limit import key_hash, logger

    # Alembic fileConfig disables loggers imported before migration rehearsals.
    monkeypatch.setattr(logger, "disabled", False)
    # Hold correlation metadata fixed while comparing credential outcomes.
    headers = {"X-Request-ID": "credential-failure-equivalence"}
    hashes = []
    original = auth_api.verify_password

    def spy(password, hashed):
        hashes.append(hashed)
        return original(password, hashed)

    monkeypatch.setattr(auth_api, "verify_password", spy)
    unknown = await _login(client_unauth, email="absent@example.test", headers=headers)
    wrong = await _login(client_unauth, headers=headers)
    assert _public_response(unknown) == _public_response(wrong)
    assert len(hashes) == 2
    assert hashes[0] == auth_api._DUMMY_PASSWORD_HASH
    assert hashes[1] != auth_api._DUMMY_PASSWORD_HASH
    for _ in range(get_deployment_policy().rate_limit_rules.email_failures - 1):
        await _login(client_unauth)
    locked = await _login(client_unauth, password="testpass1234", headers=headers)
    assert hashes[-1] == auth_api._DUMMY_PASSWORD_HASH
    assert len(hashes) == get_deployment_policy().rate_limit_rules.email_failures + 2
    assert _public_response(locked) == _public_response(wrong)
    assert "retry-after" not in locked.headers and "set-cookie" not in locked.headers
    message = next(record.getMessage() for record in caplog.records if record.name == "app.core.rate_limit")
    assert key_hash("login", "email", "admin@alpha.de").hex() in message
    assert "request_id=" in message and "admin@alpha.de" not in message and "127.0.0.1" not in message


@pytest.mark.asyncio
async def test_cleanup_removes_only_stale_rows_and_storage_contains_only_hashes(client_unauth, monkeypatch, throttle_clock):
    from app.core import rate_limit
    from tests.conftest import MIGRATOR_SYNC_URL

    await _login(client_unauth, email="stale@example.test")
    throttle_clock.advance(24 * 60 + 1)
    monkeypatch.setattr(rate_limit, "cleanup_due", lambda: True)
    await _login(client_unauth, email="  NEW@Example.Test ")
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT key_kind,key_hash,failures FROM auth_throttle ORDER BY key_kind")
        rows = cursor.fetchall()
        import hmac
        pepper = hmac.digest(settings.session_secret.encode(), b"verwalino-auth-throttle", "sha256")
        assert [(kind, bytes(digest), failures) for kind, digest, failures in rows] == [
            ("email", hmac.digest(pepper, b"login:new@example.test", "sha256"), 1),
            ("ip", hmac.digest(pepper, b"login:127.0.0.1", "sha256"), 1),
        ]
        cursor.execute("SELECT row_to_json(t)::text FROM auth_throttle t")
        stored = str(cursor.fetchall())
        assert "new@example.test" not in stored and "127.0.0.1" not in stored


@pytest.mark.asyncio
async def test_login_throttle_locks_and_key_forms_are_canonical(app_rw_session):
    from app.core.rate_limit import check_and_record, key_hash
    from app.core.deployment_policy import get_deployment_policy

    rules = get_deployment_policy().rate_limit_rules
    keys = {"email": " Scope@Example.Test ", "ip": "2001:0db8:0:0:0:0:0:1"}
    for _ in range(rules.email_failures):
        attempt = await check_and_record(app_rw_session, "login", keys, rules)
        await attempt.record_failure()
    locked = await check_and_record(app_rw_session, "login", keys, rules)
    assert locked.allowed is False
    assert key_hash("login", "ip", keys["ip"]) == key_hash("login", "ip", "2001:db8::1")
    assert key_hash("login", "email", keys["email"]) == key_hash("login", "email", "scope@example.test")


@pytest.mark.asyncio
async def test_throttle_table_has_only_narrow_runtime_grants(migrator_session):
    from sqlalchemy import text

    grants = (await migrator_session.execute(text("""SELECT grantee,privilege_type,is_grantable
        FROM information_schema.table_privileges WHERE table_schema='public'
        AND table_name='auth_throttle' AND grantee<>'app_migrator' ORDER BY grantee,privilege_type"""))).all()
    assert grants == [("app_rw", command, "NO") for command in ("DELETE", "INSERT", "SELECT", "UPDATE")]
    assert not await migrator_session.scalar(text("SELECT has_table_privilege('app_review','auth_throttle','SELECT')"))


def test_throttle_migration_roundtrip_preserves_schema_and_refuses_retained_state(run_migrations):
    from alembic.operations import Operations
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import DBAPIError
    from tests.conftest import MIGRATOR_SYNC_URL

    migration = ScriptDirectory("migrations").get_revision("0142").module
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as transaction:
            connection.execute(text("DELETE FROM auth_throttle"))
            def snapshot():
                return connection.execute(text("""SELECT column_name,data_type,is_nullable,column_default
                    FROM information_schema.columns WHERE table_name='auth_throttle' ORDER BY ordinal_position""")).all()
            before = snapshot()
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
                assert connection.scalar(text("SELECT to_regclass('public.auth_throttle')")) is None
                migration.upgrade()
                assert snapshot() == before
                connection.execute(text("""INSERT INTO auth_throttle(key_kind,key_hash,window_start,failures,updated_at)
                    VALUES ('email',sha256('synthetic'::bytea),now(),1,now())"""))
                with pytest.raises(DBAPIError, match="Cannot discard retained auth throttle state"):
                    with connection.begin_nested():
                        migration.downgrade()
                assert connection.scalar(text("SELECT count(*) FROM auth_throttle")) == 1
            transaction.rollback()
    finally:
        engine.dispose()


@pytest.mark.parametrize("mode", ["selfhost", "hosted"])
@pytest.mark.parametrize("still_at_limit", [False, True])
def test_success_refund_retracts_only_a_provisional_ip_lock(mode, still_at_limit):
    from datetime import datetime, timedelta, timezone
    from app.core.config import DeploymentMode
    from app.core.deployment_policy import DeploymentPolicy
    from app.core.rate_limit import _refund_ip_reservation

    rules = DeploymentPolicy.for_mode(DeploymentMode(mode)).rate_limit_rules
    now = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)
    reserved = {"key_kind": "ip", "failures": 1, "window_start": now,
                "locked_until": None, "lockouts": 1,
                "last_lockout_at": now - timedelta(minutes=rules.lockout_minutes)}
    current = {**reserved, "failures": rules.ip_failures + int(still_at_limit),
               "locked_until": now + timedelta(minutes=rules.lockout_minutes),
               "lockouts": 2 if mode == "hosted" else 1, "last_lockout_at": now}
    before = dict(current)
    _refund_ip_reservation(current, reserved, rules)
    assert current["failures"] == before["failures"] - 1
    if still_at_limit:
        assert current["locked_until"] == before["locked_until"]
        assert current["lockouts"] == before["lockouts"]
        assert current["last_lockout_at"] == before["last_lockout_at"]
    else:
        assert current["locked_until"] is None
        assert current["lockouts"] == reserved["lockouts"]
        assert current["last_lockout_at"] == reserved["last_lockout_at"]


@pytest.mark.parametrize("mode", ["selfhost", "hosted"])
@pytest.mark.parametrize("kind", ["email", "ip"])
@pytest.mark.parametrize("expired_lock", [False, True])
def test_failure_finalization_starts_a_fresh_window_after_expiry(mode, kind, expired_lock):
    from datetime import datetime, timedelta, timezone
    from app.core.config import DeploymentMode
    from app.core.deployment_policy import DeploymentPolicy
    from app.core.rate_limit import _finalize_failure

    rules = DeploymentPolicy.for_mode(DeploymentMode(mode)).rate_limit_rules
    now = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)
    limit = rules.email_failures if kind == "email" else rules.ip_failures
    row = {"key_kind": kind, "failures": limit + 1,
           "window_start": now - timedelta(minutes=rules.window_minutes),
           "locked_until": now - timedelta(milliseconds=1) if expired_lock else None,
           "lockouts": 1 if expired_lock else 0,
           "last_lockout_at": now - timedelta(minutes=rules.lockout_minutes, milliseconds=1) if expired_lock else None}
    assert _finalize_failure(row, rules, now) is False
    assert row["failures"] == 1
    assert row["window_start"] == now
    assert row["locked_until"] is None


@pytest.mark.parametrize("mode", ["selfhost", "hosted"])
@pytest.mark.parametrize("kind", ["email", "ip"])
@pytest.mark.parametrize("over_limit", [False, True])
def test_admission_refuses_reservations_above_each_key_limit(mode, kind, over_limit):
    from datetime import datetime, timezone
    from app.core.config import DeploymentMode
    from app.core.deployment_policy import DeploymentPolicy
    from app.core.rate_limit import ThrottleAttempt

    rules = DeploymentPolicy.for_mode(DeploymentMode(mode)).rate_limit_rules
    limit = rules.email_failures if kind == "email" else rules.ip_failures
    attempt = ThrottleAttempt(None, "login", [
        {"key_kind": kind, "failures": limit + int(over_limit), "locked_until": None},
    ], rules, datetime.now(timezone.utc), "boundary-test")
    assert attempt.allowed is not over_limit


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["selfhost", "hosted"])
async def test_concurrent_burst_never_checks_more_real_hashes_than_the_email_limit(seed_data, monkeypatch, throttle_clock, mode):
    import asyncio
    from app.api import auth as auth_api
    from app.main import app
    from app.core.deployment_policy import get_deployment_policy

    monkeypatch.setattr(settings, "deployment_mode", mode)
    original = auth_api.verify_password
    real_hash_checks = []

    def verify(password, password_hash):
        if password_hash != auth_api._DUMMY_PASSWORD_HASH:
            real_hash_checks.append(password)
        return original(password, password_hash)

    monkeypatch.setattr(auth_api, "verify_password", verify)
    limit = get_deployment_policy().rate_limit_rules.email_failures
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        responses = await asyncio.gather(*(
            _login(client, password=f"guess-{index}-xxxxxxxx") for index in range(4 * limit)
        ))
    assert all((response.status_code, response.json()) == INVALID_CREDENTIALS for response in responses)
    assert all("retry-after" not in response.headers and "set-cookie" not in response.headers for response in responses)
    assert 0 < len(real_hash_checks) <= limit


@pytest.mark.asyncio
async def test_concurrent_failures_do_not_lose_counts_or_bypass_lockout(seed_data, monkeypatch):
    import asyncio
    from app.api import auth as auth_api
    from app.main import app
    from app.core.deployment_policy import get_deployment_policy
    from tests.conftest import MIGRATOR_SYNC_URL

    # Keep concurrency about the real database serialization, not Argon2 cost.
    monkeypatch.setattr(auth_api, "verify_password", lambda *_: False)
    count = get_deployment_policy().rate_limit_rules.email_failures + 2
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        responses = await asyncio.gather(*(_login(client) for _ in range(count)))
    assert all(response.status_code == 401 for response in responses)
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT failures,locked_until IS NOT NULL FROM auth_throttle WHERE key_kind='email'")
        assert cursor.fetchone() == (count, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["selfhost", "hosted"])
async def test_interleaved_successes_cannot_bypass_ip_limit(client_unauth, seed_data, monkeypatch, throttle_clock, mode):
    from app.api import auth as auth_api
    from app.core.deployment_policy import get_deployment_policy
    from tests.conftest import MIGRATOR_SYNC_URL

    monkeypatch.setattr(settings, "deployment_mode", mode)
    monkeypatch.setattr(auth_api, "verify_password", lambda password, _: password == "testpass1234")
    limit = get_deployment_policy().rate_limit_rules.ip_failures
    for index in range(45):
        assert (await _login(client_unauth, email=f"missing-{index}@example.test")).status_code == 401
        success = await _login(client_unauth, password="testpass1234")
        assert success.status_code == (200 if index + 1 < limit else 401)
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT failures,locked_until FROM auth_throttle WHERE key_kind='ip'")
        failures, locked_until = cursor.fetchone()
        assert failures == 45 + (46 - limit)
        assert locked_until > throttle_clock.now


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,decay", [("selfhost", 15), ("hosted", 1440)])
@pytest.mark.parametrize("past_boundary", [False, True])
async def test_escalation_decays_by_last_lockout_even_with_recent_traffic(client_unauth, monkeypatch, throttle_clock, mode, decay, past_boundary):
    from app.api import auth as auth_api
    from app.core.deployment_policy import get_deployment_policy
    from tests.conftest import MIGRATOR_SYNC_URL

    monkeypatch.setattr(settings, "deployment_mode", mode)
    monkeypatch.setattr(auth_api, "verify_password", lambda *_: False)
    rules = get_deployment_policy().rate_limit_rules
    for _ in range(rules.email_failures):
        await _login(client_unauth, email="decay@example.test")
    throttle_clock.advance(decay + (1 / 60 if past_boundary else 0))
    # Traffic keeps updated_at fresh; cleanup must not determine escalation.
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE auth_throttle SET updated_at=%s", (throttle_clock.now,))
    await _login(client_unauth, email="decay@example.test")
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT lockouts FROM auth_throttle WHERE key_kind='email'")
        assert cursor.fetchone() == (0 if past_boundary else 1,)
    for _ in range(rules.email_failures - 1):
        await _login(client_unauth, email="decay@example.test")
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT lockouts FROM auth_throttle WHERE key_kind='email'")
        expected = 1 if past_boundary or mode == "selfhost" else 2
        assert cursor.fetchone() == (expected,)
        cursor.execute("SELECT last_lockout_at FROM auth_throttle WHERE key_kind='email'")
        assert cursor.fetchone() == (throttle_clock.now,)


@pytest.mark.asyncio
@pytest.mark.parametrize("peer,forwarded", [("testclient", None), ("192.0.2.1", "unknown")])
async def test_invalid_client_address_returns_normal_failure(seed_data, peer, forwarded):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    from app.main import app
    from app.core.rate_limit import key_hash
    from tests.conftest import MIGRATOR_SYNC_URL

    wrapped = ProxyHeadersMiddleware(app, trusted_hosts=["192.0.2.1"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped, client=(peer, 123), raise_app_exceptions=False), base_url="http://test") as client:
        response = await _login(client, headers={"X-Forwarded-For": forwarded} if forwarded else {})
    assert response.status_code == 401
    assert (response.status_code, response.json()) == INVALID_CREDENTIALS
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT key_hash FROM auth_throttle WHERE key_kind='ip'")
        assert bytes(cursor.fetchone()[0]) == key_hash("login", "ip", "invalid")


def test_ipv6_keys_share_a_64_bit_network_and_mapped_ipv4_uses_ipv4():
    from app.core.rate_limit import key_hash

    assert key_hash("login", "ip", "2001:db8:1234:5678::1") == key_hash("login", "ip", "2001:db8:1234:5678:ffff::2")
    assert key_hash("login", "ip", "2001:db8:1234:5678::1") != key_hash("login", "ip", "2001:db8:1234:5679::1")
    assert key_hash("login", "ip", "::ffff:192.0.2.1") == key_hash("login", "ip", "192.0.2.1")


def test_rotating_session_secret_changes_throttle_keys(monkeypatch):
    from app.core.rate_limit import key_hash

    before = key_hash("login", "email", "user@example.test")
    monkeypatch.setattr(settings, "session_secret", "synthetic-rotated-secret")
    assert key_hash("login", "email", "user@example.test") != before


@pytest.mark.asyncio
async def test_hasher_runs_outside_transactions_for_all_failure_paths(client_unauth, seed_data, monkeypatch):
    from app.api import auth as auth_api
    from app.core.deployment_policy import get_deployment_policy

    factory = auth_api.get_session_factory()
    sessions = []
    hashes = []

    def tracked_session():
        session = factory()
        sessions.append(session)
        return session

    def verify(_, hashed):
        assert sessions and all(not session.in_transaction() for session in sessions)
        hashes.append(hashed)
        return False

    monkeypatch.setattr(auth_api, "get_session_factory", lambda: tracked_session)
    monkeypatch.setattr(auth_api, "verify_password", verify)
    await _login(client_unauth, email="absent@example.test")
    limit = get_deployment_policy().rate_limit_rules.email_failures
    for _ in range(limit + 1):
        await _login(client_unauth)
    assert len(hashes) == limit + 2
    assert hashes[0] == hashes[-1] == auth_api._DUMMY_PASSWORD_HASH
    assert hashes[1] != auth_api._DUMMY_PASSWORD_HASH


@pytest.mark.asyncio
async def test_both_attempt_reservations_are_committed_before_hashing(client_unauth, seed_data, monkeypatch):
    from app.api import auth as auth_api
    from tests.conftest import MIGRATOR_SYNC_URL

    def verify(*_):
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT key_kind,failures FROM auth_throttle ORDER BY key_kind")
            assert cursor.fetchall() == [("email", 1), ("ip", 1)]
        return False

    monkeypatch.setattr(auth_api, "verify_password", verify)
    assert (await _login(client_unauth)).status_code == 401


@pytest.mark.asyncio
async def test_cleanup_is_bounded_separate_and_best_effort(client_unauth, monkeypatch, throttle_clock):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.api import auth as auth_api
    from app.core import rate_limit
    from app.core.deployment_policy import get_deployment_policy
    from tests.conftest import MIGRATOR_SYNC_URL

    rules = get_deployment_policy().rate_limit_rules
    monkeypatch.setattr(rate_limit, "cleanup_due", lambda: True)
    monkeypatch.setattr(auth_api, "verify_password", lambda *_: False)
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("""INSERT INTO auth_throttle(key_kind,key_hash,window_start,updated_at)
            SELECT 'email',sha256(i::text::bytea),%s,%s FROM generate_series(1,%s) i""",
            (throttle_clock.now, throttle_clock.now - __import__("datetime").timedelta(days=2), rules.cleanup_batch_size + 7))
    original = AsyncSession.execute
    cleanup_sessions = []

    async def spy(session, statement, params=None, **kwargs):
        if "DELETE FROM public.auth_throttle" in str(statement) and "cutoff" in str(statement):
            cleanup_sessions.append(session)
            # A different connection sees the committed login failure already.
            with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
                cursor.execute("SELECT failures FROM auth_throttle WHERE key_kind='ip'")
                assert cursor.fetchone() == (1,)
        return await original(session, statement, params, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", spy)
    assert (await _login(client_unauth)).status_code == 401
    assert len(cleanup_sessions) == 1
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM auth_throttle WHERE updated_at < %s", (throttle_clock.now,))
        assert cursor.fetchone() == (7,)

    async def fail_cleanup(session, statement, params=None, **kwargs):
        if "DELETE FROM public.auth_throttle" in str(statement) and "cutoff" in str(statement):
            raise OperationalError("synthetic cleanup failure", {}, None)
        return await original(session, statement, params, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", fail_cleanup)
    assert (await _login(client_unauth)).status_code == 401
    with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT failures FROM auth_throttle WHERE key_kind='ip'")
        assert cursor.fetchone() == (2,)


def test_cleanup_cadence_comes_from_rules(monkeypatch):
    import itertools
    from app.core import rate_limit
    from app.core.deployment_policy import get_deployment_policy

    rules = get_deployment_policy().rate_limit_rules
    monkeypatch.setattr(rate_limit, "_attempts", itertools.count(1))
    assert [rate_limit.cleanup_due() for _ in range(rules.cleanup_every)] == [False] * (rules.cleanup_every - 1) + [True]


from tests.signup_support import signup_mail as signup_mail  # noqa: E402,F401
