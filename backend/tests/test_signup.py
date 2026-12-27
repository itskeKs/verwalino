"""Hosted signup, database capability and lifecycle boundaries."""
import asyncio
import hashlib
import json
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import storage
from app.core.config import settings
from tests.bdd.steps.second_factor import enrol_second_factor
from tests.test_organization_export import unpack
from tests.setup_support import fresh_setup as fresh_setup
from tests.signup_support import BODY, MESSAGE, REFUSED, confirmation_token, signup as signup, signup_mail as signup_mail


def public_acceptance(response):
    # Correlation IDs are deliberately unique; all public semantics stay equal.
    headers = {key: value for key, value in response.headers.items() if key != 'x-request-id'}
    return response.status_code, response.content, headers


@pytest.mark.asyncio
async def test_signup_confirm_and_login_use_the_runtime_role(signup):
    client, connection, mail = signup
    response = await client.post('/api/signup', json=BODY)
    assert (response.status_code, response.json()) == (202, MESSAGE)
    token = confirmation_token(mail)
    assert len(bytes.fromhex(token)) == 32
    pending = (await connection.execute(text('SELECT * FROM signup_request'))).mappings().one()
    assert pending['email_normalized'] == 'signup@example.test'
    assert pending['token_hash'] == hashlib.sha256(token.encode()).digest()
    assert pending['expires_at'] - pending['created_at'] == __import__('datetime').timedelta(hours=24)
    assert BODY['password'] not in str(pending) and token not in str(pending)
    assert await connection.scalar(text('SELECT count(*) FROM organization')) == 0
    login = await client.post('/api/auth/login', json={'email': BODY['email'], 'password': BODY['password']})
    assert (login.status_code, login.json()) == (401, {'detail': 'Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.'})
    response = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert response.status_code == 201, response.text
    assert response.json()['role'] == 'OWNER_ADMIN'
    assert 'HttpOnly' in response.headers['set-cookie']
    assert (await client.get('/api/auth/session')).json() == response.json()
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 0
    await client.post('/api/auth/logout')
    assert (await client.post('/api/auth/login', json={'email': BODY['email'], 'password': BODY['password']})).status_code == 200


@pytest.mark.asyncio
async def test_signup_hashing_runs_outside_transactions_for_submit_and_confirmation(signup, monkeypatch):
    from app.api import signup as signup_api
    from app.core.deployment_policy import get_deployment_policy

    client, connection, mail = signup
    factory = signup_api.get_session_factory()
    sessions, hashes = [], []

    def tracked_session():
        session = factory()
        sessions.append(session)
        return session

    def outside_transaction(function):
        def checked(*args):
            assert sessions and all(not session.in_transaction() for session in sessions)
            hashes.append(function.__name__)
            return function(*args)
        return checked

    monkeypatch.setattr(signup_api, 'get_session_factory', lambda: tracked_session)
    monkeypatch.setattr(signup_api, 'hash_password', outside_transaction(signup_api.hash_password))
    monkeypatch.setattr(signup_api, 'verify_password', outside_transaction(signup_api.verify_password))
    for _ in range(2):
        assert (await client.post('/api/signup', json=BODY)).status_code == 202
    token = confirmation_token(mail)
    for _ in range(get_deployment_policy().rate_limit_rules.email_failures + 1):
        assert (await client.post('/api/signup/confirm', json={'token': token, 'password': 'wrong'})).status_code == (422 if _ < get_deployment_policy().rate_limit_rules.email_failures else 403)
    assert hashes.count('hash_password') == 2
    assert hashes.count('verify_password') == get_deployment_policy().rate_limit_rules.email_failures + 1
    await connection.execute(text('DELETE FROM auth_throttle'))
    assert (await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})).status_code == 201
    assert (await client.post('/api/signup', json=BODY)).status_code == 202
    assert (await client.post('/api/signup/confirm', json={'token': 'missing', 'password': BODY['password']})).status_code == 403


@pytest.mark.asyncio
async def test_confirmation_refuses_a_password_changed_between_check_and_record(signup, monkeypatch):
    from contextlib import asynccontextmanager
    from app.api import signup as signup_api
    from app.core import rate_limit
    from sqlalchemy.ext.asyncio import AsyncSession

    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    replacement_hash = signup_api.hash_password('Replacement-password-123')
    original = AsyncSession.begin
    began = 0

    @asynccontextmanager
    async def change_before_record(session):
        nonlocal began
        began += 1
        if began == 2:
            await connection.execute(text('UPDATE signup_request SET password_hash=:hash'), {'hash': replacement_hash})
        async with original(session) as transaction:
            yield transaction

    monkeypatch.setattr(AsyncSession, 'begin', change_before_record)
    monkeypatch.setattr(rate_limit, 'cleanup_due', lambda: False)
    response = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert (response.status_code, response.json()) == (403, REFUSED)
    assert began == 2
    assert await connection.scalar(text('SELECT count(*) FROM organization')) == 0
    assert await connection.scalar(text("SELECT failures FROM auth_throttle WHERE key_kind='email'")) == 1


@pytest.mark.asyncio
async def test_double_submit_and_resend_share_a_persistent_ten_minute_cooldown(signup):
    client, connection, mail = signup
    first = await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    second = await client.post('/api/signup', json=BODY | {'email': 'signup@example.test'})
    assert public_acceptance(second) == public_acceptance(first)
    assert (await client.post('/api/signup/resend', json={'email': BODY['email']})).json() == MESSAGE
    assert len(mail.messages) == 1
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 1
    await connection.execute(text("UPDATE signup_request SET created_at=created_at-interval '11 minutes'"))
    assert (await client.post('/api/signup/resend', json={'email': BODY['email']})).status_code == 202
    replacement = confirmation_token(mail)
    assert replacement != token and len(mail.messages) == 2
    assert (await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})).json() == REFUSED


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/api/signup', '/api/signup/resend'])
async def test_resending_a_live_request_preserves_its_original_expiry(signup, path):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    await connection.execute(text("""UPDATE signup_request
        SET created_at=created_at-interval '23 hours', expires_at=expires_at-interval '23 hours'"""))
    expires_at = await connection.scalar(text('SELECT expires_at FROM signup_request'))
    body = BODY if path == '/api/signup' else {'email': BODY['email']}
    assert (await client.post(path, json=body)).status_code == 202
    assert len(mail.messages) == 2
    assert confirmation_token(mail) != token
    assert await connection.scalar(text('SELECT expires_at FROM signup_request')) == expires_at


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['expired', 'used', 'wrong', 'missing'])
async def test_wrong_expired_and_used_tokens_have_one_generic_refusal(signup, state):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    if state == 'expired':
        await connection.execute(text("UPDATE signup_request SET expires_at=clock_timestamp()-interval '1 second'"))
    elif state == 'used':
        assert (await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})).status_code == 201
        await client.post('/api/auth/logout')
    else:
        token = '00' * 32 if state == 'wrong' else ''
    response = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert (response.status_code, response.json()) == (403, REFUSED)
    assert 'set-cookie' not in response.headers


@pytest.mark.asyncio
async def test_honeypot_and_unknown_resend_have_no_signup_or_mail_side_effect(signup):
    client, connection, mail = signup
    for path, body in [('/api/signup', BODY | {'website': 'spam'}), ('/api/signup/resend', {'email': BODY['email']})]:
        response = await client.post(path, json=body)
        assert (response.status_code, response.json()) == (202, MESSAGE)
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 0
    assert not mail.messages


@pytest.mark.asyncio
async def test_resend_honeypot_preserves_the_delivered_link_and_cooldown(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    await connection.execute(text("UPDATE signup_request SET created_at=created_at-interval '11 minutes'"))
    response = await client.post('/api/signup/resend', json={'email': BODY['email'], 'website': 'spam'})
    assert (response.status_code, response.json()) == (202, MESSAGE)
    assert len(mail.messages) == 1
    assert await connection.scalar(text('SELECT resent_at IS NULL FROM signup_request'))
    assert (await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})).status_code == 201


@pytest.mark.asyncio
async def test_existing_email_gets_identical_acceptance_without_mail_or_request(client_unauth, seed_data, signup_mail, monkeypatch):
    monkeypatch.setattr(settings, 'deployment_mode', 'hosted')
    fresh = await client_unauth.post('/api/signup', json=BODY)
    try:
        existing = await client_unauth.post('/api/signup', json=BODY | {'email': ' ADMIN@ALPHA.DE '})
        assert public_acceptance(existing) == public_acceptance(fresh)
        assert len(signup_mail.messages) == 1
        from tests.conftest import MIGRATOR_SYNC_URL
        import psycopg2
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM signup_request WHERE email_normalized='admin@alpha.de'")
            assert cursor.fetchone() == (0,)
    finally:
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM signup_request WHERE email_normalized='signup@example.test'")


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/api/signup', '/api/signup/confirm', '/api/signup/resend'])
async def test_selfhost_signup_matches_unknown_routes_before_parsing_or_database_access(client_unauth, monkeypatch, path):
    from app.core import db
    monkeypatch.setattr(settings, 'deployment_mode', 'selfhost')
    monkeypatch.setattr(db, '_session_factory', lambda: pytest.fail('Selfhost signup accessed the database'))
    unknown = await client_unauth.get('/api/not-a-route')
    for method in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'HEAD', 'TRACE', 'CONNECT'):
        response = await client_unauth.request(method, path, content='{')
        assert response.status_code == 404, (method, response.text)
        if method != 'HEAD':
            assert response.content == unknown.content


@pytest.mark.asyncio
async def test_signup_function_has_fixed_security_metadata_and_narrow_grants(app_rw_session):
    for name in ('provision_organization(text,text)', 'request_signup_assented(text,text,text,text,text,text)',
                 'resend_signup(text)', 'signup_confirmation(text)'):
        args = {'signature': 'public.' + name}
        row = (await app_rw_session.execute(text('SELECT pg_get_userbyid(proowner),prosecdef,proconfig FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)'), args)).one()
        assert tuple(row) == ('app_migrator', True, ['search_path=pg_catalog, pg_temp', 'row_security=off'])
        grants = (await app_rw_session.execute(text("""SELECT pg_get_userbyid(a.grantee),a.privilege_type,a.is_grantable
            FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
            WHERE p.oid=CAST(:signature AS regprocedure) AND a.grantee<>p.proowner"""), args)).all()
        assert grants == [('app_rw', 'EXECUTE', False)]
    # 0187 extends the 0144 boundary for exactly this one function: the hosted
    # worker deletes never-confirmed requests on its own cadence (#634).
    args = {'signature': 'public.cleanup_signup_requests()'}
    row = (await app_rw_session.execute(text('SELECT pg_get_userbyid(proowner),prosecdef,proconfig FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)'), args)).one()
    assert tuple(row) == ('app_migrator', True, ['search_path=pg_catalog, pg_temp', 'row_security=off'])
    grants = (await app_rw_session.execute(text("""SELECT pg_get_userbyid(a.grantee),a.privilege_type,a.is_grantable
        FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
        WHERE p.oid=CAST(:signature AS regprocedure) AND a.grantee<>p.proowner"""), args)).all()
    assert sorted(grants) == [('app_rw', 'EXECUTE', False), ('app_worker', 'EXECUTE', False)]
    assert not await app_rw_session.scalar(text("SELECT has_table_privilege(current_user,'organization','INSERT')"))
    for name in ('bootstrap_organization_admin(text,text,text,text)',
                 'bootstrap_organization_admin(text,text,text,text,boolean)'):
        args = {'signature': 'public.' + name}
        row = (await app_rw_session.execute(text('SELECT pg_get_userbyid(proowner),prosecdef,proconfig FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)'), args)).one()
        assert tuple(row) == ('app_migrator', False, ['search_path=pg_catalog, pg_temp', 'row_security=off'])
        grants = (await app_rw_session.execute(text("""SELECT a.grantee FROM pg_proc p
            CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
            WHERE p.oid=CAST(:signature AS regprocedure) AND a.grantee<>p.proowner"""), args)).all()
        assert grants == []


@pytest.mark.asyncio
async def test_worker_role_holds_an_explicit_grant_only_for_the_bounded_signup_cleanup(app_rw_session):
    rows = (await app_rw_session.execute(text("""
        SELECT p.proname || '(' || pg_get_function_arguments(p.oid) || ')' AS signature,
               pg_get_userbyid(a.grantee) AS grantee
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
        WHERE n.nspname = 'public' AND a.grantee <> p.proowner
          AND p.proname IN ('request_signup', 'request_signup_assented', 'resend_signup',
                            'signup_confirmation', 'cleanup_signup_requests', 'provision_organization')
    """))).all()
    direct = sorted((signature, grantee) for signature, grantee in rows if grantee == 'app_worker')
    assert direct == [('cleanup_signup_requests()', 'app_worker')]


def test_signup_migration_roundtrip_is_exact_and_refuses_retained_state(run_migrations):
    from alembic.operations import Operations
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.test_session_review_access import _chain_snapshot
    migration = ScriptDirectory('migrations').get_revision('0144').module  # accepted source: signup
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as transaction:
            # 0213 patches this revision's provision_organization to name its
            # delete for the assent trigger; its own downgrade lifts that layer
            # first, so the comparison stays on the body 0144 wrote.
            with Operations.context(MigrationContext.configure(connection)):
                ScriptDirectory('migrations').get_revision('0213').module.downgrade()
            # Reuse the whole-schema/data/ACL snapshot used by release-chain
            # rehearsals: exact means more than reproducing the column names.
            # 0185 adds two assent columns and the assent trigger to this
            # revision's table; its downgrade/upgrades restore only the state
            # 0144 itself owns, so the later layer is lifted off first and
            # replayed after the rehearsal (like the 0183 grant below).
            connection.execute(text('DROP TRIGGER t_record_signup_assent ON public.signup_request'))
            connection.execute(text('ALTER TABLE public.signup_request DROP COLUMN terms_version, DROP COLUMN av_version'))
            connection.execute(text('DELETE FROM signup_request'))
            # 0183 grants app_rw EXECUTE on this revision's address lookup, and
            # the downgrade drops the function with that grant; 0185 revokes
            # the runtime grant on the legacy request_signup, which this
            # revision's upgrade re-grants. Lift both so the comparison stays
            # on the state 0144 itself owns (the request_signup grant is
            # revoked again after the upgrade below).
            connection.execute(text('REVOKE EXECUTE ON FUNCTION public.signup_email_registered(text) FROM app_rw'))
            connection.execute(text('REVOKE EXECUTE ON FUNCTION public.request_signup(text,text,text,text) FROM app_rw'))
            before = _chain_snapshot(connection)
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
                assert connection.scalar(text("SELECT to_regclass('public.signup_request')")) is None
                migration.upgrade()
                # 0185 revokes the runtime grant on the legacy request_signup;
                # this revision's own upgrade re-grants it. Lift the grant
                # again so the comparison stays on the state 0144 owns.
                connection.execute(text('REVOKE EXECUTE ON FUNCTION public.request_signup(text,text,text,text) FROM app_rw'))
                # 0187 grants the worker role EXECUTE on this revision's cleanup
                # definer; the roundtrip drops and recreates the function, so
                # replay that later layer's grant for the same reason.
                connection.execute(text('GRANT EXECUTE ON FUNCTION public.cleanup_signup_requests() TO app_worker'))
                assert _chain_snapshot(connection) == before
                connection.execute(text("""INSERT INTO signup_request(email_normalized,organization_name,admin_name,password_hash,token_hash)
                    VALUES ('roundtrip@example.test','Synthetic','Admin','hash',sha256('token'::bytea))"""))
                with pytest.raises(DBAPIError, match='Cannot discard retained signup state'):
                    with connection.begin_nested():
                        migration.downgrade()
            transaction.rollback()
    finally:
        engine.dispose()


def _function_body_created_by(revision, function):
    """The body that ``revision``'s upgrade gives ``public.<function>``, read from the SQL it executes."""
    from unittest import mock
    from alembic.script import ScriptDirectory
    module = ScriptDirectory('migrations').get_revision(revision).module
    executed = []

    class Stop(Exception):
        pass

    class Capture:
        def execute(self, sql):
            executed.append(str(sql))

        def get_bind(self):
            raise Stop

    with mock.patch.object(module, 'op', Capture()):
        try:
            module.upgrade()
        except Stop:
            pass
    sql = next(sql for sql in executed if f'CREATE FUNCTION public.{function}(' in sql)
    start = sql.index('$$', sql.index(f'CREATE FUNCTION public.{function}(')) + 2
    return sql[start:sql.index('$$', start)]


def test_assent_marker_downgrade_restores_both_previous_bodies_and_upgrade_is_exact(run_migrations):
    from alembic.operations import Operations
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.test_session_review_access import _chain_snapshot
    migration = ScriptDirectory('migrations').get_revision('0213').module  # assent names the provisioning delete
    previous = {'provision_organization(text,text)': _function_body_created_by('0144', 'provision_organization'),
                'record_signup_assent()': _function_body_created_by('0185', 'record_signup_assent')}
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection, connection.begin() as transaction:
            def bodies():
                return {signature: connection.scalar(text("SELECT prosrc FROM pg_proc WHERE oid=CAST(:s AS regprocedure)"),
                                                     {'s': 'public.' + signature}) for signature in previous}
            head = _chain_snapshot(connection)
            assert all('app.signup_provisioning' in body for body in bodies().values())
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
                assert bodies() == previous
                downgraded = _chain_snapshot(connection)
                # Nothing but the two bodies differs: same owner, ACL, triggers and data.
                assert {key: value for key, value in downgraded.items() if key != 'functions'} == {
                    key: value for key, value in head.items() if key != 'functions'}
                changed = {row[0] for row in set(downgraded['functions']) ^ set(head['functions'])}
                assert changed == {'provision_organization', 'record_signup_assent'}
                migration.upgrade()
            assert _chain_snapshot(connection) == head
            transaction.rollback()
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_same_email_serializes_signup_and_confirmation(client_unauth, seed_data, signup_mail, monkeypatch):
    import uuid
    import psycopg2
    from sqlalchemy.ext.asyncio import AsyncSession
    from tests.conftest import MIGRATOR_SYNC_URL

    monkeypatch.setattr(settings, 'deployment_mode', 'hosted')
    body = BODY | {'email': f'race-{uuid.uuid4().hex}@example.test', 'organization_name': f'Signup race {uuid.uuid4()}'}
    admitted, resume, contender = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = AsyncSession.execute

    async def pause_first_insert(session, statement, params=None, **kwargs):
        name = asyncio.current_task().get_name()
        if name == 'signup-two' and 'INSERT INTO public.auth_throttle' in str(statement):
            contender.set()
        result = await original(session, statement, params, **kwargs)
        if name == 'signup-one' and 'INSERT INTO public.auth_throttle' in str(statement) and params.get('kind') == 'ip':
            admitted.set()
            await resume.wait()
        return result

    monkeypatch.setattr(AsyncSession, 'execute', pause_first_insert)
    first = asyncio.create_task(client_unauth.post('/api/signup', json=body), name='signup-one')
    second = None
    try:
        await asyncio.wait_for(admitted.wait(), 5)
        second = asyncio.create_task(client_unauth.post('/api/signup', json=body | {'email': body['email'].upper()}), name='signup-two')
        await asyncio.wait_for(contender.wait(), 5)
        # The second real session must wait behind the uncommitted first attempt.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(second), 0.1)
        resume.set()
        responses = await asyncio.wait_for(asyncio.gather(first, second), 10)
        assert [(r.status_code, r.json()) for r in responses] == [(202, MESSAGE)] * 2
        assert len(signup_mail.messages) == 1
        token = confirmation_token(signup_mail)
        replies = await asyncio.gather(*(client_unauth.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']}) for _ in range(2)))
        assert sorted(r.status_code for r in replies) == [201, 403]
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM signup_request WHERE email_normalized=%s', (body['email'],))
            assert cursor.fetchone() == (0,)
            cursor.execute('SELECT count(*) FROM "user" WHERE email=%s', (body['email'],))
            assert cursor.fetchone() == (1,)
            cursor.execute('SELECT count(*) FROM membership m JOIN "user" u ON u.id=m.user_id WHERE u.email=%s AND m.role=\'OWNER_ADMIN\'', (body['email'],))
            assert cursor.fetchone() == (1,)
    finally:
        resume.set()
        await asyncio.gather(*(t for t in (first, second) if t), return_exceptions=True)
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute('DELETE FROM signup_request WHERE email_normalized=%s', (body['email'],))
            cursor.execute('DELETE FROM legal_document_assent WHERE user_id IN (SELECT id FROM "user" WHERE email=%s)', (body['email'],))
            cursor.execute('DELETE FROM membership WHERE user_id IN (SELECT id FROM "user" WHERE email=%s)', (body['email'],))
            cursor.execute('DELETE FROM "user" WHERE email=%s', (body['email'],))
            cursor.execute('DELETE FROM organization WHERE name=%s', (body['organization_name'],))


@pytest.mark.asyncio
async def test_concurrent_form_correction_cannot_change_credentials_after_password_proof(client_unauth, seed_data, signup_mail, monkeypatch):
    import uuid
    import psycopg2
    from sqlalchemy.ext.asyncio import AsyncSession
    from tests.conftest import MIGRATOR_SYNC_URL

    monkeypatch.setattr(settings, 'deployment_mode', 'hosted')
    body = BODY | {'email': f'proof-{uuid.uuid4().hex}@example.test', 'organization_name': f'Password proof {uuid.uuid4()}'}
    assert (await client_unauth.post('/api/signup', json=body)).status_code == 202
    token = confirmation_token(signup_mail)
    verified, resume, contender = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = AsyncSession.scalar

    async def pause_after_password_proof(session, statement, params=None, **kwargs):
        if asyncio.current_task().get_name() == 'confirm-owner' and 'SELECT public.provision_organization' in str(statement):
            verified.set()
            await resume.wait()
        if asyncio.current_task().get_name() == 'correct-form' and 'SELECT public.request_signup' in str(statement):
            contender.set()
        return await original(session, statement, params, **kwargs)

    monkeypatch.setattr(AsyncSession, 'scalar', pause_after_password_proof)
    confirmation = asyncio.create_task(client_unauth.post('/api/signup/confirm', json={'token': token, 'password': body['password']}), name='confirm-owner')
    correction = None
    try:
        await asyncio.wait_for(verified.wait(), 5)
        correction = asyncio.create_task(client_unauth.post('/api/signup', json=body | {'password': 'Substituted-password-123'}), name='correct-form')
        await asyncio.wait_for(contender.wait(), 5)
        # The live request cannot be changed, even while confirmation is paused.
        assert (await asyncio.wait_for(asyncio.shield(correction), 5)).status_code == 202
        resume.set()
        confirmed, corrected = await asyncio.wait_for(asyncio.gather(confirmation, correction), 10)
        assert confirmed.status_code == 201 and corrected.status_code == 202
        assert (await client_unauth.post('/api/auth/login', json={'email': body['email'], 'password': body['password']})).status_code == 200
        assert (await client_unauth.post('/api/auth/login', json={'email': body['email'], 'password': 'Substituted-password-123'})).status_code == 401
    finally:
        resume.set()
        await asyncio.gather(*(task for task in (confirmation, correction) if task), return_exceptions=True)
        with psycopg2.connect(MIGRATOR_SYNC_URL) as connection, connection.cursor() as cursor:
            cursor.execute('DELETE FROM signup_request WHERE email_normalized=%s', (body['email'],))
            cursor.execute('DELETE FROM legal_document_assent WHERE user_id IN (SELECT id FROM "user" WHERE email=%s)', (body['email'],))
            cursor.execute('DELETE FROM membership WHERE user_id IN (SELECT id FROM "user" WHERE email=%s)', (body['email'],))
            cursor.execute('DELETE FROM "user" WHERE email=%s', (body['email'],))
            cursor.execute('DELETE FROM organization WHERE name=%s', (body['organization_name'],))


@pytest.mark.asyncio
async def test_signup_cannot_join_an_existing_organization_by_name(signup):
    client, connection, mail = signup
    await connection.execute(text('RESET ROLE'))
    await connection.execute(text("INSERT INTO organization(name) VALUES (:name)"), {'name': BODY['organization_name']})
    await connection.execute(text('SET LOCAL ROLE app_rw'))
    await client.post('/api/signup', json=BODY)
    response = await client.post('/api/signup/confirm', json={'token': confirmation_token(mail), 'password': BODY['password']})
    assert response.status_code == 201
    assert await connection.scalar(text('SELECT count(*) FROM organization')) == 2
    await connection.execute(text('RESET ROLE'))
    assert await connection.scalar(text('SELECT count(*) FROM "user"')) == 1


@pytest.mark.asyncio
async def test_two_signup_owners_can_choose_the_same_organization_display_name(signup):
    client, connection, mail = signup
    organizations = []
    for email in ('first@example.test', 'second@example.test'):
        assert (await client.post('/api/signup', json=BODY | {'email': email})).status_code == 202
        response = await client.post('/api/signup/confirm', json={'token': confirmation_token(mail), 'password': BODY['password']})
        assert response.status_code == 201, response.text
        organizations.append(response.json()['organization_id'])
        await client.post('/api/auth/logout')
    assert len(set(organizations)) == 2
    assert await connection.scalar(text('SELECT count(*) FROM organization WHERE name=:name'), {'name': BODY['organization_name']}) == 2


@pytest.mark.asyncio
async def test_five_attacker_resends_do_not_block_the_owners_confirmation(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    for _ in range(5):
        assert (await client.post('/api/signup/resend', json={'email': BODY['email']})).json() == MESSAGE
    assert len(mail.messages) == 1
    response = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert response.status_code == 201, response.text
    assert await connection.scalar(text("SELECT count(*) FROM auth_throttle WHERE key_kind='email' AND failures>0")) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/api/signup', '/api/signup/resend'])
async def test_signup_and_resend_flood_limits_use_only_their_own_ip_scope(signup, path):
    from app.core.deployment_policy import get_deployment_policy
    from app.core.rate_limit import key_hash
    client, connection, mail = signup
    for index in range(get_deployment_policy().rate_limit_rules.ip_failures + 1):
        body = BODY | {'email': f'flood-{index}@example.test'} if path == '/api/signup' else {'email': BODY['email']}
        assert (await client.post(path, json=body)).json() == MESSAGE
    scope = 'signup' if path == '/api/signup' else 'signup_resend'
    rows = (await connection.execute(text('SELECT key_kind,key_hash,locked_until FROM auth_throttle'))).all()
    assert len(rows) == 1
    assert rows[0].key_kind == 'ip' and rows[0].key_hash == key_hash(scope, 'ip', '127.0.0.1')
    assert rows[0].locked_until is not None
    if path == '/api/signup':
        assert len(mail.messages) == get_deployment_policy().rate_limit_rules.ip_failures


@pytest.mark.asyncio
async def test_only_failed_confirmations_count_toward_the_confirm_scope(signup):
    from app.core.deployment_policy import get_deployment_policy
    from app.core.rate_limit import key_hash
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    for _ in range(get_deployment_policy().rate_limit_rules.email_failures):
        response = await client.post('/api/signup/confirm', json={'token': token, 'password': 'wrong'})
        assert (response.status_code, response.json()) == (422, {'detail': 'Passwort nicht korrekt. Bitte versuchen Sie es erneut.'})
    response = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert (response.status_code, response.json()) == (403, REFUSED)
    assert await connection.scalar(text("SELECT locked_until IS NOT NULL FROM auth_throttle WHERE key_kind='email' AND key_hash=:key"),
                                   {'key': key_hash('signup_confirm', 'email', BODY['email'])})


@pytest.mark.asyncio
async def test_confirmed_address_can_signup_again_after_its_organization_is_removed(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    response = await client.post('/api/signup/confirm', json={'token': confirmation_token(mail), 'password': BODY['password']})
    assert response.status_code == 201
    await client.post('/api/auth/logout')
    await connection.execute(text('RESET ROLE'))
    await connection.execute(text('DELETE FROM legal_document_assent'))
    await connection.execute(text('DELETE FROM membership'))
    await connection.execute(text('DELETE FROM "user"'))
    await connection.execute(text('DELETE FROM organization'))
    await connection.execute(text('SET LOCAL ROLE app_rw'))
    await client.post('/api/signup', json=BODY)
    assert len(mail.messages) == 2
    assert (await client.post('/api/signup/confirm', json={'token': confirmation_token(mail), 'password': BODY['password']})).status_code == 201


@pytest.mark.asyncio
async def test_expired_pending_cleanup_is_batched_and_runs_after_the_request_transaction(signup, monkeypatch):
    import itertools
    from app.api import signup as signup_api
    from app.core import rate_limit
    client, connection, mail = signup
    await connection.execute(text("""INSERT INTO signup_request
        (email_normalized,organization_name,admin_name,password_hash,token_hash,expires_at)
        SELECT 'stale-'||n||'@example.test','Private organization','Private name','private hash',
        sha256(n::text::bytea),clock_timestamp()-interval '8 days' FROM generate_series(1,105) n"""))
    await connection.execute(text("""INSERT INTO signup_request
        (email_normalized,organization_name,admin_name,password_hash,token_hash,expires_at)
        VALUES ('recent@example.test','Recent','Recent','hash',sha256('recent'::bytea),clock_timestamp()-interval '6 days')"""))
    transactions = []
    from sqlalchemy.ext.asyncio import AsyncSession
    original_begin = AsyncSession.begin
    def track_begin(session):
        transactions.append(session)
        assert all(not previous.in_transaction() for previous in transactions[:-1])
        return original_begin(session)
    monkeypatch.setattr(AsyncSession, 'begin', track_begin)
    monkeypatch.setattr(rate_limit, 'cleanup_due', lambda: False)
    monkeypatch.setattr(signup_api, '_signup_attempts', itertools.count(99), raising=False)
    response = await client.post('/api/signup', json=BODY)
    assert response.status_code == 202, response.text
    assert await connection.scalar(text("SELECT count(*) FROM signup_request WHERE email_normalized LIKE 'stale-%'")) == 105
    response = await client.post('/api/signup', json=BODY)
    assert response.status_code == 202, response.text
    assert await connection.scalar(text("SELECT count(*) FROM signup_request WHERE email_normalized LIKE 'stale-%'")) == 5
    assert await connection.scalar(text("SELECT count(*) FROM signup_request WHERE email_normalized='recent@example.test'")) == 1
    assert len(transactions) == 5
    assert transactions[0] is transactions[1] and transactions[2] is transactions[3]
    assert transactions[3] is not transactions[4]


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/api/signup', '/api/signup/resend'])
async def test_mail_allowlist_refusal_keeps_the_generic_signup_response(signup, monkeypatch, caplog, path):
    client, connection, mail = signup
    if path == '/api/signup/resend':
        await client.post('/api/signup', json=BODY)
        await connection.execute(text("UPDATE signup_request SET created_at=created_at-interval '11 minutes'"))
        mail.calls, mail.messages = [], []
    monkeypatch.setattr(settings, 'mail_allowlist', 'canary@example.invalid')
    response = await client.post(path, json=BODY if path == '/api/signup' else {'email': BODY['email']})
    assert (response.status_code, response.json()) == (202, MESSAGE)
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 1
    assert not mail.calls and not mail.messages
    assert 'Signup confirmation submission failed' in caplog.text
    assert 'signup@example.test' not in caplog.text


@pytest.mark.asyncio
async def test_mail_submission_failure_preserves_pending_state_and_generic_response(signup):
    client, connection, mail = signup
    mail.error = TimeoutError('private SMTP diagnostics')
    response = await client.post('/api/signup', json=BODY)
    assert (response.status_code, response.json()) == (202, MESSAGE)
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 1
    assert not mail.messages
    mail.error = None
    await connection.execute(text("UPDATE signup_request SET created_at=created_at-interval '11 minutes'"))
    await client.post('/api/signup/resend', json={'email': BODY['email']})
    assert len(mail.messages) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('changes', [
    {'organization_name': ' '}, {'admin_name': 'a' * 256}, {'admin_name': 'before\x00after'},
    {'email': 'bad-address'}, {'email': 'x\r\nBcc:victim@example.test'},
    {'password': 'short'}, {'password': 'x' * 129},
])
async def test_invalid_signup_input_never_echoes_the_password_or_creates_state(signup, changes):
    client, connection, mail = signup
    response = await client.post('/api/signup', json=BODY | changes)
    assert response.status_code == 422
    assert BODY['password'] not in response.text
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 0
    assert not mail.messages


@pytest.mark.asyncio
async def test_hosted_startup_requires_a_public_origin_and_smtp(monkeypatch):
    from app.main import app
    monkeypatch.setattr(settings, 'deployment_mode', 'hosted')
    monkeypatch.setattr(settings, 'public_host', None)
    async def start():
        async with app.router.lifespan_context(app):
            pass
    with pytest.raises(ValueError, match='HV_PUBLIC_HOST'):
        await start()
    monkeypatch.setattr(settings, 'public_host', 'signup.example.test')
    monkeypatch.setattr(settings, 'smtp_host', None)
    with pytest.raises(ValueError, match='SMTP'):
        await start()
    monkeypatch.setattr(settings, 'deployment_mode', 'selfhost')
    await start()


@pytest.mark.no_db
@pytest.mark.asyncio
async def test_hosted_startup_ignores_the_installers_link_port_and_still_requires_a_public_host(monkeypatch):
    # Issue #580: the portable installer's loopback port must never give hosted signup an HTTP origin.
    from app.main import app
    monkeypatch.setattr(settings, 'deployment_mode', 'hosted')
    monkeypatch.setattr(settings, 'public_host', None)
    monkeypatch.setattr(settings, 'local_link_port', 18080)
    with pytest.raises(ValueError, match='HV_PUBLIC_HOST'):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.asyncio
async def test_owner_can_replace_a_strangers_request_after_the_original_day_despite_resend(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    old_token = confirmation_token(mail)
    await connection.execute(text("""UPDATE signup_request
        SET created_at=created_at-interval '23 hours', expires_at=expires_at-interval '23 hours'"""))
    await client.post('/api/signup/resend', json={'email': BODY['email']})
    await connection.execute(text("""UPDATE signup_request
        SET created_at=created_at-interval '2 hours', expires_at=expires_at-interval '2 hours',
            resent_at=resent_at-interval '2 hours'"""))
    replacement = BODY | {'password': 'Replacement-password-123', 'admin_name': 'Replacement owner',
                          'organization_name': 'Replacement organization'}
    assert (await client.post('/api/signup', json=replacement)).json() == MESSAGE
    assert len(mail.messages) == 3
    assert (await client.post('/api/signup/confirm', json={'token': old_token, 'password': BODY['password']})).json() == REFUSED
    response = await client.post('/api/signup/confirm', json={
        'token': confirmation_token(mail), 'password': replacement['password'],
    })
    assert response.status_code == 201, response.text
    assert await connection.scalar(text('SELECT name FROM organization')) == replacement['organization_name']
    assert await connection.scalar(text('SELECT display_name FROM "user"')) == replacement['admin_name']


@pytest.mark.asyncio
async def test_signup_sends_the_http_response_before_smtp_and_hashes_existing_emails(signup, monkeypatch):
    import httpx
    from app.api import signup as signup_api
    from app.main import app
    from app.core.security import hash_password
    client, connection, mail = signup
    response_sent = asyncio.Event()
    submitted = mail.send_message
    hashes = []
    verifications = []
    original_verify = signup_api.verify_password

    def verify_spy(password, hashed):
        verifications.append(hashed)
        return original_verify(password, hashed)

    def hash_spy(password):
        hashes.append(password)
        return hash_password(password)

    def send_after_response(self, *args, **kwargs):
        assert response_sent.is_set(), 'SMTP must not delay the public response'
        return submitted(self, *args, **kwargs)

    async def observed_app(scope, receive, send):
        async def observed_send(message):
            await send(message)
            if message['type'] == 'http.response.body' and not message.get('more_body'):
                response_sent.set()
        await app(scope, receive, observed_send)

    monkeypatch.setattr(signup_api, 'hash_password', hash_spy)
    monkeypatch.setattr(signup_api, 'verify_password', verify_spy)
    monkeypatch.setattr(mail, 'send_message', send_after_response)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=observed_app), base_url='http://test') as observed:
        fresh = await observed.post('/api/signup', json=BODY)
        assert fresh.status_code == 202 and len(mail.messages) == 1
        await observed.post('/api/signup/confirm', json={'token': confirmation_token(mail), 'password': BODY['password']})
        response_sent.clear()
        registered = await observed.post('/api/signup', json=BODY)
    assert registered.status_code == 202 and len(mail.messages) == 1
    assert hashes == [BODY['password'], BODY['password']]
    assert len(verifications) == 1  # Only the confirmation needs a password proof.


@pytest.mark.asyncio
async def test_confirmation_query_is_redacted_from_default_uvicorn_access_logging():
    from app.main import app
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    from uvicorn.protocols.utils import get_path_with_query_string
    scope = {'type': 'http', 'http_version': '1.1', 'method': 'GET', 'scheme': 'http',
             'path': '/signup/confirm', 'raw_path': b'/signup/confirm',
             'root_path': '', 'query_string': b'token=private-live-token',
             'headers': [(b'host', b'test')], 'client': ('127.0.0.1', 123), 'server': ('test', 80)}
    recorded = []
    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}
    async def send(message):
        if message['type'] == 'http.response.start':
            recorded.append(get_path_with_query_string(scope))
    await ProxyHeadersMiddleware(app, trusted_hosts=['127.0.0.1'])(scope, receive, send)
    assert recorded == ['/signup/confirm']
    assert scope['query_string'] == b''


@pytest.mark.asyncio
async def test_confirmation_requires_the_password_even_with_a_valid_mailbox_token(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    token = confirmation_token(mail)
    for changes in ({}, {'password': 'Wrong-password-123'}):
        response = await client.post('/api/signup/confirm', json={'token': token} | changes)
        assert (response.status_code, response.json()) == (422, {'detail': 'Passwort nicht korrekt. Bitte versuchen Sie es erneut.'})
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 1
    assert (await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})).status_code == 201


@pytest.mark.asyncio
async def test_overwrite_after_owner_signup_cannot_activate_an_attacker_password_via_resend(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    owner_link = confirmation_token(mail)
    attacker_password = 'Attacker-overwrites-the-password-123'
    await client.post('/api/signup', json=BODY | {'password': attacker_password})
    await connection.execute(text("UPDATE signup_request SET created_at=created_at-interval '11 minutes'"))
    await client.post('/api/signup/resend', json={'email': BODY['email']})
    resent_link = confirmation_token(mail)
    assert owner_link != resent_link
    response = await client.post('/api/signup/confirm', json={'token': resent_link, 'password': BODY['password']})
    assert response.status_code == 201
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 0
    await client.post('/api/auth/logout')
    assert (await client.post('/api/auth/login', json={'email': BODY['email'], 'password': attacker_password})).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize('statement', [
    'SELECT * FROM public.signup_request',
    "INSERT INTO public.signup_request(email_normalized,organization_name,admin_name,password_hash,token_hash) "
    "VALUES ('forged@example.test','Forged','Attacker','hash',sha256('forged'::bytea))",
    "UPDATE public.signup_request SET admin_name='Attacker'",
    'DELETE FROM public.signup_request',
])
async def test_runtime_role_cannot_read_or_forge_signup_requests(app_rw_session, statement):
    with pytest.raises(DBAPIError) as caught:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text(statement))
    assert caught.value.orig.sqlstate == '42501'


@pytest.mark.asyncio
async def test_resubmission_preserves_unexpired_owner_credentials_and_names(signup):
    client, connection, mail = signup
    await client.post('/api/signup', json=BODY)
    original = (await connection.execute(text('SELECT * FROM signup_request'))).mappings().one()
    await client.post('/api/signup', json=BODY | {
        'password': 'Attacker-password-123', 'admin_name': 'Attacker', 'organization_name': 'Attacker org',
    })
    pending = (await connection.execute(text('SELECT * FROM signup_request'))).mappings().one()
    assert dict(pending) == dict(original)
    assert len(mail.messages) == 1
    assert (await client.post('/api/signup/confirm', json={
        'token': confirmation_token(mail), 'password': BODY['password'],
    })).status_code == 201


@pytest.mark.asyncio
async def test_tenant_context_refuses_all_signup_capabilities(app_rw_session, seed_data):
    from app.core.security import hash_password
    password = hash_password(BODY['password'])
    values = {'email': 'context-guard@example.test', 'org': 'Synthetic', 'name': 'Owner', 'password': password,
              'terms': '2026-11-13', 'av': '2026-11-13'}
    token = await app_rw_session.scalar(
        text('SELECT public.request_signup_assented(:email,:org,:name,:password,:terms,:av)'), values)
    assert token
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true)"),
                                 {'org': str(seed_data['org_a_id'])})
    assert await app_rw_session.scalar(
        text('SELECT public.request_signup_assented(:email,:org,:name,:password,:terms,:av)'), values) is None
    assert await app_rw_session.scalar(text('SELECT public.resend_signup(:email)'), values) is None
    assert (await app_rw_session.execute(text('SELECT * FROM public.signup_confirmation(:token)'), {'token': token})).all() == []
    assert await app_rw_session.scalar(text('SELECT public.cleanup_signup_requests()')) == 0
    with pytest.raises(DBAPIError) as caught:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text('SELECT public.provision_organization(:token,:password)'),
                                         {'token': token, 'password': password})
    assert caught.value.orig.sqlstate == 'P0001'
    await app_rw_session.rollback()


@pytest.mark.parametrize('host', ['', 'https://signup.example.test', 'signup.example.test/path',
    'user@signup.example.test', 'signup.example.test?query', 'signup.example.test:443',
    'signup.example.test#fragment', 'signup.example.test\n', 'bad..example.test'])
def test_confirmation_origin_uses_only_a_valid_public_hostname(monkeypatch, host):
    from app.api.signup import confirmation_origin
    monkeypatch.setattr(settings, 'public_host', host)
    with pytest.raises(ValueError, match='HV_PUBLIC_HOST'):
        confirmation_origin()


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', [['terms_version', 'av_version'], ['terms_version'], ['av_version']])
async def test_signup_refuses_missing_assent_without_state_or_mail(signup, missing):
    client, connection, mail = signup
    body = {key: value for key, value in BODY.items() if key not in missing}
    response = await client.post('/api/signup', json=body)
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert isinstance(detail, dict) and detail.get('code') == 'legal_assent_refused'
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 0
    assert mail.messages == []


@pytest.mark.asyncio
async def test_signup_refuses_unknown_assent_version_without_state_or_mail(signup):
    from app.core import legal_documents
    client, connection, mail = signup
    body = (BODY | {'terms_version': legal_documents.TERMS_VERSION,
                    'av_version': legal_documents.AV_VERTRAG_VERSION}
            | {'terms_version': '2020-01-01'})
    response = await client.post('/api/signup', json=body)
    assert response.status_code == 422, response.text
    detail = response.json()['detail']
    assert isinstance(detail, dict) and detail.get('code') == 'legal_assent_refused'
    assert await connection.scalar(text('SELECT count(*) FROM signup_request')) == 0
    assert mail.messages == []


@pytest.mark.asyncio
async def test_confirmation_records_both_assents_in_the_provisioning_transaction(signup):
    from app.core import legal_documents
    client, connection, mail = signup
    body = BODY | {'terms_version': legal_documents.TERMS_VERSION,
                   'av_version': legal_documents.AV_VERTRAG_VERSION}
    assert (await client.post('/api/signup', json=body)).status_code == 202
    token = confirmation_token(mail)
    assert await connection.scalar(text('SELECT count(*) FROM legal_document_assent')) == 0
    refused = await client.post('/api/signup/confirm', json={'token': token, 'password': 'wrong'})
    assert refused.status_code in (403, 422)
    assert await connection.scalar(text('SELECT count(*) FROM legal_document_assent')) == 0
    answer = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert answer.status_code == 201, answer.text
    await enrol_second_factor(client)
    rows = (await connection.execute(text(
        'SELECT a.document, a.version, a.assented_at, a.user_id, u.display_name'
        ' FROM legal_document_assent a JOIN "user" u ON u.id=a.user_id'
        ' WHERE a.organization_id=:org'), {'org': answer.json()['organization_id']})).mappings().all()
    # Exactly one row per document, each with the version the request carried, for the administrator.
    assert sorted((row['document'], row['version']) for row in rows) == [
        ('AV', legal_documents.AV_VERTRAG_VERSION), ('TERMS', legal_documents.TERMS_VERSION)]
    assert {row['display_name'] for row in rows} == {BODY['admin_name']}
    assert all(row['assented_at'] is not None and row['user_id'] for row in rows)
    listing = await client.get('/api/organizations/legal-assents')
    assert listing.status_code == 200, listing.text
    entries = {entry['document']: entry for entry in listing.json()}
    assert set(entries) == {'TERMS', 'AV'}
    assert all(entries[name]['admin_name'] for name in entries)


def test_expiry_cleanup_records_no_assent_for_a_same_address_user_committed_during_its_transaction():
    import uuid
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL
    email = f'assent-race-{uuid.uuid4().hex}@example.test'
    org, user = str(uuid.uuid4()), str(uuid.uuid4())
    cleanup, other = psycopg2.connect(MIGRATOR_SYNC_URL), psycopg2.connect(MIGRATOR_SYNC_URL)
    try:
        with other, other.cursor() as cursor:
            # A request submitted with assent to both documents and never confirmed; its expiry
            # lies far enough back for the hosted cleanup.
            cursor.execute("""INSERT INTO signup_request(email_normalized,organization_name,admin_name,password_hash,
                token_hash,created_at,expires_at,terms_version,av_version)
                VALUES (%s,'Never confirmed','Former visitor','not-a-login',sha256(convert_to(%s,'UTF8')),
                clock_timestamp()-interval '31 days',clock_timestamp()-interval '30 days','2026-11-13','2026-11-13')""",
                (email, email))
        with cleanup.cursor() as cursor:
            cursor.execute('SELECT transaction_timestamp()')
            cleanup_started = cursor.fetchone()[0]
            # Another transaction, begun after the cleanup transaction, creates a user with the same
            # address (an invited account of another organization) and commits.
            with other, other.cursor() as inner:
                inner.execute('INSERT INTO organization(id,name) VALUES (%s,%s)', (org, 'Organization of the invited user'))
                inner.execute('INSERT INTO "user"(id,organization_id,email,password_hash,display_name) '
                              "VALUES (%s,%s,%s,'not-a-login','Invited user')", (user, org, email))
                inner.execute('SELECT created_at FROM "user" WHERE id=%s', (user,))
                assert inner.fetchone()[0] >= cleanup_started
            cursor.execute('SELECT public.cleanup_signup_requests()')
            cursor.execute('SELECT count(*) FROM signup_request WHERE email_normalized=%s', (email,))
            assert cursor.fetchone() == (0,)
        cleanup.commit()
        with other, other.cursor() as cursor:
            cursor.execute('SELECT document,version FROM legal_document_assent WHERE user_id=%s', (user,))
            assert cursor.fetchall() == []
    finally:
        cleanup.rollback()
        with other, other.cursor() as cursor:
            cursor.execute('DELETE FROM signup_request WHERE email_normalized=%s', (email,))
            cursor.execute('DELETE FROM legal_document_assent WHERE user_id=%s', (user,))
            cursor.execute('DELETE FROM "user" WHERE id=%s', (user,))
            cursor.execute('DELETE FROM organization WHERE id=%s', (org,))
        cleanup.close()
        other.close()


@pytest.mark.asyncio
async def test_resend_keeps_accepting_email_only_requests(signup):
    client, connection, mail = signup
    body = BODY | {'terms_version': '2026-11-13', 'av_version': '2026-11-13'}
    assert (await client.post('/api/signup', json=body)).status_code == 202
    response = await client.post('/api/signup/resend', json={'email': BODY['email'], 'website': ''})
    assert (response.status_code, response.json()) == (202, MESSAGE)


@pytest.mark.asyncio
async def test_organization_export_labels_both_assent_records_and_allows_redownload(signup, tmp_path, monkeypatch):
    from app.core import legal_documents
    monkeypatch.setattr(storage, '_store', storage.LocalFsDocumentStore(tmp_path))
    client, connection, mail = signup
    body = BODY | {'terms_version': legal_documents.TERMS_VERSION,
                   'av_version': legal_documents.AV_VERTRAG_VERSION}
    assert (await client.post('/api/signup', json=body)).status_code == 202
    token = confirmation_token(mail)
    confirmed = await client.post('/api/signup/confirm', json={'token': token, 'password': BODY['password']})
    assert confirmed.status_code == 201, confirmed.text
    session = confirmed.json()
    await enrol_second_factor(client)
    answer = await client.post('/api/organizations/export')
    assert answer.status_code == 200, answer.text
    files = unpack(answer.content)
    member = 'entities/legal_document_assent.jsonl'
    rows = [json.loads(line) for line in files[member].splitlines()]
    manifest = json.loads(files['manifest.json'])
    assert manifest['row_counts']['legal_document_assent'] == len(rows) == 2
    assert manifest['sha256'][member] == hashlib.sha256(files[member]).hexdigest()
    assert {row['document']: (row.get('document_label'), row['version']) for row in rows} == {
        'TERMS': ('Nutzungsbedingungen', legal_documents.TERMS_VERSION),
        'AV': ('Auftragsverarbeitungsvertrag', legal_documents.AV_VERTRAG_VERSION),
    }
    recorded = {row['document']: row for row in (await connection.execute(text(
        'SELECT id, document, assented_at FROM legal_document_assent WHERE organization_id=:org'),
        {'org': session['organization_id']})).mappings()}
    for row in rows:
        assert row['id'] == row['source_id'] == str(recorded[row['document']]['id'])
        assert row['user_id'] == session['user_id']
        assert row['organization_id'] == session['organization_id']
        assert datetime.fromisoformat(row['assented_at']) == recorded[row['document']]['assented_at']
    downloaded = await client.get(f"/api/organizations/export/{answer.headers['X-Export-ID']}")
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == answer.content


@pytest.mark.parametrize('statement', [
    "INSERT INTO public.legal_document_assent(id,organization_id,user_id,document,version)"
    " VALUES (gen_random_uuid(),'00000000-0000-0000-0000-000000000000',"
    "'00000000-0000-0000-0000-000000000000','TERMS','2026-11-13')",
    "DELETE FROM public.legal_document_assent WHERE document='TERMS'",
])
async def test_runtime_role_cannot_write_legal_assents(app_rw_session, statement):
    with pytest.raises(DBAPIError):
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text(statement))
