"""Ordinary runtime SQL cannot impersonate the trusted semantic review runtime."""
import json
import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from app.core.db import get_review_tenant_session, get_tenant_session
from app.declarations.settlement import SETTLEMENTS
from tests.test_derived_source_access import committed_scope as committed_scope,actor_session
from tests.test_financial_scope_boundary import scope_seed as scope_seed,worker_tenant as worker_tenant
from tests.test_declaration_import_api import isolated_document_store as isolated_document_store,enable_declaration_imports as enable_declaration_imports
from tests.test_declaration_review_commands import review_seed,COMMAND,command_params
from tests.test_property_source_enforcement import synthetic_enforcement
from tests.test_scoped_account_statements import mutate

pytestmark=pytest.mark.asyncio


async def test_ordinary_runtime_cannot_supply_unvalidated_correction(committed_scope):
    seed=committed_scope;params=await review_seed(seed)
    async with synthetic_enforcement(seed),get_tenant_session(params['org']) as db:
        await actor_session(db,params['actor'])
        with pytest.raises(DBAPIError):
            async with db.begin_nested():
                await db.execute(text(COMMAND),command_params(params,decision='CORRECTED',correction='{}'))


@pytest.mark.parametrize("code", [
    "CONFLICTING_ALTERNATIVES", "EVIDENCE_QUOTE_NOT_FOUND", "MEA_CANONICAL_SCALE_UNCONFIRMED",
])
async def test_ordinary_runtime_cannot_mark_managed_issue_resolved(committed_scope, code):
    seed=committed_scope;params=await review_seed(seed)
    await managed_issue(params, code)
    async with synthetic_enforcement(seed),get_tenant_session(params['org']) as db:
        await actor_session(db,params['actor'])
        await db.execute(text("SELECT set_config('app.review_validated','true',true)"))
        with pytest.raises(DBAPIError):
            async with db.begin_nested():
                await db.execute(text("UPDATE declaration_candidate_issue SET resolution_status='RESOLVED',resolved_by=:actor,resolved_at=clock_timestamp() WHERE import_id=:job"),params)


ISSUE_COMMAND='SELECT apply_declaration_issue_revalidation(:org,:job,:revision,CAST(:effects AS jsonb))'


async def managed_issue(params, code="CONFLICTING_ALTERNATIVES"):
    import uuid
    issue=uuid.uuid4()
    await mutate(text("""INSERT INTO declaration_candidate_issue
        (id,organization_id,import_id,candidate_id,code,severity,message)
        VALUES(:issue,:org,:job,:candidate,:code,'BLOCKER','Synthetic')"""), {**params, "issue": issue, "code": code})
    return issue


@pytest.mark.parametrize(("signature", "clause"), [
    ("apply_declaration_issue_revalidation(uuid,uuid,integer,jsonb)", r"issue\.code NOT IN"),
    ("apply_declaration_review_before_context(uuid,uuid,integer,uuid[],text,jsonb,text,boolean)", r"q\.code IN"),
])
async def test_both_review_commands_manage_exactly_the_settlement_table(migrator_session, signature, clause):
    definition = await migrator_session.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": signature}
    )
    lists = re.findall(clause + r"\s*\(([^)]*)\)", definition)
    assert len(lists) == 1
    codes = re.findall(r"'([A-Z_]+)'", lists[0])
    assert len(codes) == len(set(codes))
    assert set(codes) == SETTLEMENTS.keys()


@pytest.mark.parametrize("code", ["EVIDENCE_QUOTE_NOT_FOUND", "MEA_CANONICAL_SCALE_UNCONFIRMED"])
async def test_review_command_records_and_reopens_a_new_managed_blocker(committed_scope, code):
    params = await review_seed(committed_scope)
    issue = await managed_issue(params, code)
    status = text("""SELECT resolution_status,resolved_by,resolved_at FROM declaration_candidate_issue
        WHERE organization_id=:org AND import_id=:job AND id=:issue""")
    lookup = {**params, "issue": issue}
    async with synthetic_enforcement(committed_scope), get_review_tenant_session(params["org"]) as db:
        await actor_session(db, params["actor"])
        assert await db.scalar(text(COMMAND), command_params(params)) == 2
        effects = json.dumps([{"id": str(issue), "resolution_status": "RESOLVED"}])
        await db.execute(text(ISSUE_COMMAND), {**params, "revision": 2, "effects": effects})
        resolved = (await db.execute(status, lookup)).one()
        assert resolved.resolution_status == "RESOLVED"
        assert resolved.resolved_by == params["actor"] and resolved.resolved_at is not None
        assert await db.scalar(text(COMMAND), command_params(
            params, revision=2, decision="REJECTED", comment="Synthetic rejection"
        )) == 3
        assert (await db.execute(status, lookup)).one() == ("OPEN", None, None)


async def test_review_command_refuses_unknown_issue_code(committed_scope):
    params = await review_seed(committed_scope)
    issue = await managed_issue(params, "UNKNOWN_REVIEW_CODE")
    async with synthetic_enforcement(committed_scope), get_review_tenant_session(params["org"]) as db:
        await actor_session(db, params["actor"])
        assert await db.scalar(text(COMMAND), command_params(params)) == 2
        effects = json.dumps([{"id": str(issue), "resolution_status": "RESOLVED"}])
        with pytest.raises(DBAPIError, match="INVALID_ISSUE_EFFECTS"):
            async with db.begin_nested():
                await db.execute(text(ISSUE_COMMAND), {**params, "revision": 2, "effects": effects})


@pytest.mark.parametrize('runtime',['web','worker'])
async def test_review_role_cannot_be_assumed_or_commands_called_by_other_runtime(committed_scope,runtime):
    from app.core.db import get_worker_tenant_session
    seed=committed_scope;params=await review_seed(seed)
    factory=get_tenant_session if runtime=='web' else get_worker_tenant_session
    async with synthetic_enforcement(seed),factory(params['org']) as db:
        await actor_session(db,params['actor'])
        for sql in ['SET LOCAL ROLE app_review','SET SESSION AUTHORIZATION app_review',COMMAND,ISSUE_COMMAND]:
            with pytest.raises(DBAPIError):
                async with db.begin_nested(): await db.execute(text(sql),{**command_params(params),'effects':'[]'})


async def test_review_role_has_only_graph_reads_and_narrow_commands(committed_scope):
    seed=committed_scope;params=await review_seed(seed)
    async with synthetic_enforcement(seed),get_review_tenant_session(params['org']) as db:
        await actor_session(db,params['actor'])
        for table in ['declaration_candidate','declaration_import','declaration_candidate_issue','person','payment','audit_event','declaration_review_context']:
            for privilege in ['INSERT','UPDATE','DELETE','TRUNCATE']:
                assert not await db.scalar(text('SELECT has_table_privilege(current_user,:table,:privilege)'),{'table':table,'privilege':privilege})
        for table in ['person','payment','audit_event','declaration_review_context']:
            assert not await db.scalar(text("SELECT has_table_privilege(current_user,:table,'SELECT')"),{'table':table})
        for role in ['app_rw','app_worker','app_migrator']:
            assert not await db.scalar(text("SELECT pg_has_role(current_user,:role,'MEMBER')"),{'role':role})
        for signature in ['claim_declaration_work(uuid,text,integer)',
                          'apply_declaration_review_before_context(uuid,uuid,integer,uuid[],text,jsonb,text,boolean)']:
            assert not await db.scalar(text("SELECT has_function_privilege(current_user,:signature,'EXECUTE')"),{'signature':signature})


async def test_issue_revalidation_requires_same_transaction_actor_import_and_revision(committed_scope):
    seed=committed_scope;params=await review_seed(seed);issue=await managed_issue(params)
    other=await review_seed(seed)
    async with synthetic_enforcement(seed):
        async with get_review_tenant_session(params['org']) as db:
            await actor_session(db,params['actor'])
            effects=json.dumps([{'id':str(issue),'resolution_status':'RESOLVED'}])
            with pytest.raises(DBAPIError,match='Current review transaction context required'):
                async with db.begin_nested():
                    await db.execute(text(ISSUE_COMMAND),{**params,'revision':1,'effects':effects})
            assert await db.scalar(text(COMMAND),command_params(params))==2
            for values in [{**params,'revision':1},{**other,'revision':2}]:
                with pytest.raises(DBAPIError,match='Current review transaction context required'):
                    async with db.begin_nested(): await db.execute(text(ISSUE_COMMAND),{**values,'effects':effects})
            await db.execute(text(ISSUE_COMMAND),{**params,'revision':2,'effects':effects})
            assert await db.scalar(text('SELECT resolution_status FROM declaration_candidate_issue WHERE id=:issue'),{'issue':issue})=='RESOLVED'
        async with get_review_tenant_session(params['org']) as db:
            await actor_session(db,params['actor'])
            await db.execute(text("SELECT set_config('app.review_validated','true',true)"))
            with pytest.raises(DBAPIError,match='Current review transaction context required'):
                async with db.begin_nested():
                    await db.execute(text(ISSUE_COMMAND),{**params,'revision':2,'effects':effects})


@pytest.mark.parametrize('effect',[
    {'resolution_status':'RESOLVED','severity':'INFO'},
    {'resolution_status':'IGNORED'},
    {'resolution_status':'RESOLVED','resolved_by':'forged'},
    {'resolution_status':'RESOLVED','message':'Forged'},
])
async def test_issue_command_cannot_rewrite_source_or_resolution_identity(committed_scope,effect):
    seed=committed_scope;params=await review_seed(seed);issue=await managed_issue(params)
    async with synthetic_enforcement(seed),get_review_tenant_session(params['org']) as db:
        await actor_session(db,params['actor'])
        assert await db.scalar(text(COMMAND),command_params(params))==2
        with pytest.raises(DBAPIError,match='INVALID_ISSUE_EFFECTS'):
            async with db.begin_nested():
                await db.execute(text(ISSUE_COMMAND),{**params,'revision':2,'effects':json.dumps([{'id':str(issue),**effect}])})
        assert (await db.execute(text('SELECT severity,message,resolution_status FROM declaration_candidate_issue WHERE id=:issue'),{'issue':issue})).one()==('BLOCKER','Synthetic','OPEN')


async def test_review_validator_failure_after_decision_rolls_back_all_effects(committed_scope,monkeypatch):
    from app.repositories.declaration_review_repo import DeclarationReviewRepository
    from tests.test_scoped_account_statements import client
    seed=committed_scope;params=await review_seed(seed)
    async def fail(*args,**kwargs): raise RuntimeError('synthetic validation failure')
    monkeypatch.setattr(DeclarationReviewRepository,'apply_issue_revalidation',fail)
    async with synthetic_enforcement(seed),client({'org':params['org'],'actor':params['actor']},'actor') as api:
        response=await api.patch(f"/api/declaration-imports/{params['job']}/candidates/{params['candidate']}",
            json={'draft_revision':1,'decision':'ACCEPTED'})
        assert response.status_code==503
        async with get_tenant_session(params['org']) as db:
            await actor_session(db,params['actor'])
            assert await db.scalar(text('SELECT draft_revision FROM declaration_import WHERE id=:job'),params)==1
            assert await db.scalar(text('SELECT review_status FROM declaration_candidate WHERE id=:candidate'),params)=='PENDING'
            assert await db.scalar(text("SELECT count(*) FROM audit_event WHERE entity_id=:job AND action='declaration_import.candidate_reviewed'"),params)==0


@pytest.mark.parametrize('change,repair',[
    ('GRANT app_rw TO app_review','REVOKE app_rw FROM app_review'),
    ('GRANT app_review TO app_rw','REVOKE app_review FROM app_rw'),
    ('ALTER ROLE app_review INHERIT','ALTER ROLE app_review NOINHERIT'),
    ('ALTER ROLE app_review REPLICATION','ALTER ROLE app_review NOREPLICATION'),
    ('GRANT UPDATE(first_name) ON person TO app_review','REVOKE UPDATE(first_name) ON person FROM app_review'),
    ('GRANT SELECT ON person TO app_review','REVOKE SELECT ON person FROM app_review'),
])
async def test_review_connection_rejects_role_drift(seed_data,change,repair):
    try:
        await mutate(text(change),{})
        with pytest.raises(RuntimeError,match='isolated app_review'):
            async with get_review_tenant_session(seed_data['org_a_id']): pytest.fail('Unsafe review role accepted')
    finally: await mutate(text(repair),{})


async def test_review_connection_has_no_fallback_to_web_credentials(seed_data,monkeypatch):
    from app.core import db
    monkeypatch.setattr(db,'_review_session_factory',db.get_session_factory())
    with pytest.raises(RuntimeError,match='isolated app_review'):
        async with db.get_review_tenant_session(seed_data['org_a_id']): pytest.fail('Web role accepted as review validator')
    monkeypatch.setattr(db,'_review_session_factory',None)
    monkeypatch.setattr(db.settings,'database_url_review',None)
    with pytest.raises(RuntimeError,match='HV_DATABASE_URL_REVIEW'):
        db.get_review_session_factory()


async def test_review_receipt_cannot_cross_committed_transaction_on_same_backend(committed_scope):
    from app.core.db import get_review_session_factory,set_tenant_context
    from sqlalchemy.ext.asyncio import AsyncSession
    seed=committed_scope;params=await review_seed(seed)
    async with synthetic_enforcement(seed),get_review_session_factory().kw['bind'].connect() as connection:
        async with AsyncSession(bind=connection) as db:
            async with db.begin():
                await set_tenant_context(db,params['org']);await actor_session(db,params['actor'])
                assert await db.scalar(text(COMMAND),command_params(params))==2
                pid=await db.scalar(text('SELECT pg_backend_pid()'))
            async with db.begin():
                await set_tenant_context(db,params['org']);await actor_session(db,params['actor'])
                assert await db.scalar(text('SELECT pg_backend_pid()'))==pid
                with pytest.raises(DBAPIError,match='Current review transaction context required'):
                    async with db.begin_nested():
                        await db.execute(text(ISSUE_COMMAND),{**params,'revision':2,'effects':'[]'})


async def test_review_context_cannot_resolve_another_import_issue(committed_scope):
    seed=committed_scope;params=await review_seed(seed);other=await review_seed(seed);other_issue=await managed_issue(other)
    async with synthetic_enforcement(seed),get_review_tenant_session(params['org']) as db:
        await actor_session(db,params['actor'])
        assert await db.scalar(text(COMMAND),command_params(params))==2
        with pytest.raises(DBAPIError,match='INVALID_ISSUE_EFFECTS'):
            async with db.begin_nested():
                await db.execute(text(ISSUE_COMMAND),{**params,'revision':2,'effects':json.dumps([{'id':str(other_issue),'resolution_status':'RESOLVED'}])})
        assert await db.scalar(text('SELECT resolution_status FROM declaration_candidate_issue WHERE id=:issue'),{'issue':other_issue})=='OPEN'


async def test_review_runtime_migration_roundtrip_preserves_decisions(committed_scope):
    import importlib
    from sqlalchemy import create_engine
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.migration_rehearsal import lock_for_rehearsal
    seed=committed_scope;params=await review_seed(seed)
    migration=importlib.import_module('migrations.versions.0073_declaration_review_runtime');engine=create_engine(MIGRATOR_SYNC_URL)
    try:
        async with synthetic_enforcement(seed):
            with engine.begin() as db,Operations.context(MigrationContext.configure(db)):
                # Exercise the semantic guard after incidental table contention;
                # busy-dependency refusal is covered separately below.
                lock_for_rehearsal(db, *migration.TABLES, 'declaration_review_context')
                with pytest.raises(DBAPIError,match='Retain isolated review validation'):
                    with db.begin_nested(): migration.downgrade()
        with engine.begin() as db,Operations.context(MigrationContext.configure(db)):
            lock_for_rehearsal(db, *migration.TABLES, 'declaration_review_context')
            point=db.begin_nested()
            try:
                before=db.scalar(text("SELECT md5(COALESCE(string_agg(to_jsonb(c)::text,',' ORDER BY id),'')) FROM declaration_candidate c"))
                migration.downgrade();migration.upgrade()
                assert db.scalar(text("SELECT md5(COALESCE(string_agg(to_jsonb(c)::text,',' ORDER BY id),'')) FROM declaration_candidate c"))==before
                assert not db.scalar(text("SELECT has_function_privilege('app_rw','apply_declaration_review(uuid,uuid,integer,uuid[],text,jsonb,text,boolean)','EXECUTE')"))
                assert db.scalar(text("SELECT has_function_privilege('app_review','apply_declaration_review(uuid,uuid,integer,uuid[],text,jsonb,text,boolean)','EXECUTE')"))
                assert not db.scalar(text('SELECT property_source_activation_ready(:org)'),params)
            finally: point.rollback()
    finally: engine.dispose()


@pytest.mark.parametrize('table',['declaration_candidate','declaration_candidate_issue','declaration_review_context','audit_event','membership'])
async def test_review_runtime_migration_refuses_busy_dependency(seed_data,table):
    import importlib
    from sqlalchemy import create_engine
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from tests.conftest import MIGRATOR_SYNC_URL
    migration=importlib.import_module('migrations.versions.0073_declaration_review_runtime');engine=create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as reader:
            reader.execute(text(f'SELECT 1 FROM {table} LIMIT 1'))
            with pytest.raises(DBAPIError) as denied:
                with engine.begin() as db,Operations.context(MigrationContext.configure(db)): migration.downgrade()
            assert denied.value.orig.pgcode=='55P03'
    finally: engine.dispose()


@pytest.mark.parametrize('change',[
    'GRANT app_rw TO app_review', 'GRANT app_review TO app_rw',
    'ALTER ROLE app_review INHERIT','ALTER ROLE app_review REPLICATION',
    'ALTER TABLE declaration_candidate OWNER TO app_review',
    'GRANT UPDATE(first_name) ON person TO app_review',
    'GRANT SELECT ON person TO app_review',
])
async def test_review_runtime_migration_rejects_unsafe_role(seed_data,change):
    import importlib
    from sqlalchemy import create_engine
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.migration_rehearsal import lock_for_rehearsal
    migration=importlib.import_module('migrations.versions.0073_declaration_review_runtime');engine=create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db,Operations.context(MigrationContext.configure(db)):
            lock_for_rehearsal(db, *migration.TABLES)
            point=db.begin_nested()
            try:
                db.execute(text(change))
                with pytest.raises(DBAPIError,match='Provision isolated app_review'):
                    with db.begin_nested(): migration.upgrade()
            finally: point.rollback()
    finally: engine.dispose()


async def test_unsafe_role_probe_waits_for_transient_table_holder(seed_data):
    import threading
    import psycopg2
    from tests.conftest import MIGRATOR_SYNC_URL
    holder=psycopg2.connect(MIGRATOR_SYNC_URL);probe_ended=threading.Event();released=threading.Event()
    try:
        with holder.cursor() as cursor:
            cursor.execute('SELECT pg_backend_pid()');pid=cursor.fetchone()[0]
            cursor.execute('LOCK TABLE public.declaration_candidate IN SHARE UPDATE EXCLUSIVE MODE')

        def release_once_waited_on():
            # Release only after the probe is seen waiting behind this holder, like an
            # autovacuum ANALYZE that ends shortly after the probe starts.
            with holder.cursor() as watcher:
                while not probe_ended.is_set():
                    watcher.execute('SELECT pg_stat_clear_snapshot()')  # pg_stat_activity is cached per transaction
                    watcher.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE wait_event_type='Lock' AND %s=ANY(pg_blocking_pids(pid)))",(pid,))
                    if watcher.fetchone()[0]:
                        holder.rollback();released.set();return
                    probe_ended.wait(0.01)
        thread=threading.Thread(target=release_once_waited_on);thread.start()
        try:
            await test_review_runtime_migration_rejects_unsafe_role(seed_data,'ALTER ROLE app_review INHERIT')
        finally:
            probe_ended.set();thread.join(10)
        assert released.is_set()
    finally:
        holder.rollback();holder.close()


async def test_expired_review_context_rolls_back_entire_http_review(committed_scope):
    from sqlalchemy.ext.asyncio import create_async_engine
    from tests.conftest import MIGRATOR_URL
    from tests.test_scoped_account_statements import client
    seed=committed_scope;params=await review_seed(seed);engine=create_async_engine(MIGRATOR_URL)
    # Disposable-only clock fault injection: expiry is forced after the decision
    # command has written all its effects but before issue revalidation starts.
    try:
        async with engine.begin() as db:
            await db.execute(text("""CREATE FUNCTION test_expire_review_context() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN NEW.expires_at:=clock_timestamp()-interval '1 second';RETURN NEW;END $$"""))
            await db.execute(text('CREATE TRIGGER test_expire_review_context BEFORE INSERT ON declaration_review_context FOR EACH ROW EXECUTE FUNCTION test_expire_review_context()'))
        async with synthetic_enforcement(seed),client({'org':params['org'],'actor':params['actor']},'actor') as api:
            response=await api.patch(f"/api/declaration-imports/{params['job']}/candidates/{params['candidate']}",
                json={'draft_revision':1,'decision':'ACCEPTED'})
            assert response.status_code==409,response.text
            assert response.json()['detail']=={'code':'REVIEW_AUTHORITY_CHANGED','message':(
                'Ihre Berechtigung für diese Prüfung hat sich inzwischen geändert. Bitte laden Sie die Seite neu.')}
            async with get_tenant_session(params['org']) as db:
                await actor_session(db,params['actor'])
                assert await db.scalar(text('SELECT draft_revision FROM declaration_import WHERE id=:job'),params)==1
                assert await db.scalar(text('SELECT review_status FROM declaration_candidate WHERE id=:candidate'),params)=='PENDING'
                assert await db.scalar(text("SELECT count(*) FROM audit_event WHERE entity_id=:job AND action='declaration_import.candidate_reviewed'"),params)==0
    finally:
        async with engine.begin() as db:
            await db.execute(text('DROP TRIGGER IF EXISTS test_expire_review_context ON declaration_review_context'))
            await db.execute(text('DROP FUNCTION IF EXISTS test_expire_review_context()'))
        await engine.dispose()
