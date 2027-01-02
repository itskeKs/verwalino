"""Final T57 regressions: isolated review runtime and unknown legacy roles."""
import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import MIGRATOR_URL
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world, api_client
from tests.test_rbac import t57_user, t57_guest

pytestmark = pytest.mark.asyncio


async def test_review_runtime_validates_generation_without_password_lookup(rent_world):
    w = rent_world
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text('SET LOCAL ROLE app_review'))
            assert await connection.scalar(text("SELECT has_function_privilege(current_user,'public.app_auth_lookup_versioned(text)','EXECUTE')")) is False
            result = await connection.execute(text('SELECT role FROM public.app_validate_session_versioned(:actor,:org,0)'), {'actor': w['admin'], 'org': w['org']})
            assert result.scalars().all() == ['OWNER_ADMIN']
        async with api_client(w) as admin:
            response = await admin.post(f"/api/users/{w['admin']}/reset-password", json={'password': 'Final-Review-Reset-Password-123'})
            assert response.status_code == 204, response.text
        async with engine.begin() as connection:
            await connection.execute(text('SET LOCAL ROLE app_review'))
            for generation, expected in [(0, []), (1, ['OWNER_ADMIN'])]:
                result = await connection.execute(text('SELECT role FROM public.app_validate_session_versioned(:actor,:org,:generation)'), {'actor': w['admin'], 'org': w['org'], 'generation': generation})
                assert result.scalars().all() == expected
    finally:
        await engine.dispose()


async def test_unknown_legacy_role_is_visible_as_unknown_but_cannot_login(rent_world):
    w = rent_world
    async with api_client(w) as admin:
        credentials, target = await t57_user(admin)
        engine = create_async_engine(MIGRATOR_URL)
        try:
            async with engine.begin() as connection:
                await connection.execute(text('UPDATE membership SET role=\'UNKNOWN\' WHERE organization_id=:org AND user_id=:id'), {'org': w['org'], 'id': uuid.UUID(target['id'])})
        finally:
            await engine.dispose()
        response = await admin.get('/api/users')
        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item['id'] == target['id'])
        assert row['role'] is None
        assert (await admin.get(f"/api/users/{target['id']}")).json()['role'] is None
        async with t57_guest() as user:
            assert (await user.post('/api/auth/login', json={key: credentials[key] for key in ('email', 'password')})).status_code == 401


async def test_review_validation_grant_roundtrip_preserves_data_and_security(rent_world):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.test_letters import create_template, issue_body

    w = rent_world
    async with api_client(w) as admin:
        template = await create_template(admin)
        issued = await admin.post('/api/letters/issue', json=issue_body(w, template))
        assert issued.status_code == 201, issued.text
        url = issued.json()[0]['pdf_url']
        original = (await admin.get(url)).content
        assert original.startswith(b'%PDF')
    path = Path(__file__).parents[1] / 'migrations/versions/0139_review_session_validation.py'
    spec = importlib.util.spec_from_file_location('review_session_migration', path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert (migration.revision, migration.down_revision) == ('0139', '0138')
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()

            def snapshot():
                tables = connection.execute(text("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p') AND NOT EXISTS(SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.deptype='e') ORDER BY c.relname")).scalars().all()
                rows = {name: connection.execute(text(f'SELECT to_jsonb(t)::text FROM "{name}" t ORDER BY to_jsonb(t)::text')).scalars().all() for name in tables}
                queries = (
                    "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,c.relacl::text,pg_get_userbyid(c.relowner) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY c.relname",
                    "SELECT tablename,policyname,permissive,roles::text,cmd,qual,with_check FROM pg_policies WHERE schemaname='public' ORDER BY tablename,policyname",
                    "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY pg_get_triggerdef(t.oid)",
                    "SELECT pg_get_functiondef(p.oid),CASE WHEN p.proname='app_validate_session_versioned' THEN NULL ELSE p.proacl::text END,pg_get_userbyid(p.proowner) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.prokind='f' ORDER BY p.proname,p.oid",
                )
                return rows, [connection.execute(text(query)).all() for query in queries]

            def allowed(function):
                return connection.scalar(text("SELECT has_function_privilege('app_review',:function,'EXECUTE')"), {'function': function})

            try:
                before = snapshot()
                assert before[0]['lease_agreement'] and before[0]['letter_document']
                assert allowed('public.app_validate_session_versioned(uuid,uuid,integer)')
                assert not allowed('public.app_auth_lookup_versioned(text)')
                acl = connection.scalar(text("SELECT proacl::text FROM pg_proc WHERE oid='public.app_validate_session_versioned(uuid,uuid,integer)'::regprocedure"))
                with Operations.context(MigrationContext.configure(connection)):
                    migration.downgrade()
                    assert not allowed('public.app_validate_session_versioned(uuid,uuid,integer)')
                    assert snapshot() == before
                    migration.upgrade()
                    assert allowed('public.app_validate_session_versioned(uuid,uuid,integer)')
                    assert not allowed('public.app_auth_lookup_versioned(text)')
                    assert snapshot() == before
                    assert connection.scalar(text("SELECT proacl::text FROM pg_proc WHERE oid='public.app_validate_session_versioned(uuid,uuid,integer)'::regprocedure")) == acl
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
    async with api_client(w) as admin:
        assert (await admin.get(url)).content == original


_CHAIN_TABLES = {
    'letter_document', 'letter_template', 'sepa_mandate', 'sepa_creditor',
    'master_import_batch', 'dunning_batch',
}
_CHAIN_COLUMNS = {
    'user': {'session_version'}, 'property': {'construction_year', 'total_area'},
    'bank_account': {'is_active'}, 'vendor': {'is_active'},
}
_CHAIN_FUNCTIONS = {
    'letter_source_access', 'letter_recipients_access', 'letter_request_access',
    'letter_document_immutable', 'sepa_bank_access', 'sepa_mandate_access',
    'sepa_input_lock', 'sepa_identity_guard', 'protect_master_import_batch',
    'protect_dunning_batch', 't55_input_lock', 't55_bank_details_guard',
    't55_active_reference_guard', 'master_delete_json_has_id',
    'master_delete_reference_kind', 't57_lock_user_session_change',
    't57_advance_user_session_version', 'app_auth_lookup_versioned',
    'app_validate_session_versioned',
}


def _chain_snapshot(connection):
    """Logical public application state, excluding physical OIDs/column slots.

    Internal FK trigger names contain fresh OIDs after recreation; retain their
    constraint identity, definition and enablement instead of that generated name.
    Sequence reads are passive: nextval/setval would not be rollback-safe.
    """
    def rows(query):
        return [tuple(row) for row in connection.execute(text(query))]

    result = {}
    result['relations'] = rows("""SELECT c.relname,c.relkind,c.relrowsecurity,
        c.relforcerowsecurity,c.relacl::text,pg_get_userbyid(c.relowner),c.reloptions
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f','S','i','I')
        ORDER BY c.relname""")
    result['columns'] = rows("""SELECT c.relname,a.attname,
        format_type(a.atttypid,a.atttypmod),a.attnotnull,
        pg_get_expr(d.adbin,d.adrelid),cn.nspname,co.collname,a.attidentity,a.attgenerated,
        a.attacl::text
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        LEFT JOIN pg_collation co ON co.oid=a.attcollation
        LEFT JOIN pg_namespace cn ON cn.oid=co.collnamespace
        WHERE n.nspname='public' AND a.attnum>0 AND NOT a.attisdropped
        AND c.relkind IN ('r','p','v','m','f') ORDER BY c.relname,a.attnum""")
    result['views'] = rows("""SELECT c.relname,pg_get_viewdef(c.oid,false)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('v','m') ORDER BY c.relname""")
    result['constraints'] = rows("""SELECT c.relname,k.conname,
        pg_get_constraintdef(k.oid,false),k.convalidated,k.condeferrable,k.condeferred
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' ORDER BY c.relname,k.conname""")
    result['indexes'] = rows("""SELECT c.relname,i.relname,pg_get_indexdef(x.indexrelid),
        x.indisvalid,x.indisready,x.indislive,x.indisreplident,x.indisclustered
        FROM pg_index x JOIN pg_class c ON c.oid=x.indrelid
        JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' ORDER BY c.relname,i.relname""")
    result['policies'] = rows("""SELECT tablename,policyname,permissive,roles::text,
        cmd,qual,with_check FROM pg_policies WHERE schemaname='public'
        ORDER BY tablename,policyname""")
    result['triggers'] = rows("""SELECT c.relname,
        CASE WHEN t.tgisinternal THEN 'internal:'||k.conname ELSE t.tgname END,
        CASE WHEN t.tgisinternal THEN replace(pg_get_triggerdef(t.oid,false),
          quote_ident(t.tgname),quote_ident('internal:'||k.conname))
          ELSE pg_get_triggerdef(t.oid,false) END,
        t.tgenabled,t.tgisinternal,source.relname
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_constraint k ON k.oid=t.tgconstraint
        LEFT JOIN pg_class source ON source.oid=k.conrelid
        WHERE n.nspname='public' ORDER BY 1,2,3""")
    result['functions'] = rows("""SELECT p.proname,pg_get_function_identity_arguments(p.oid),
        pg_get_functiondef(p.oid),p.proacl::text,pg_get_userbyid(p.proowner)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prokind IN ('f','p','w') ORDER BY 1,2""")
    result['schemas'] = rows("""SELECT nspname,nspacl::text,pg_get_userbyid(nspowner)
        FROM pg_namespace WHERE nspname<>'information_schema' AND nspname!~'^pg_'
        ORDER BY nspname""")
    result['default_acls'] = rows("""SELECT pg_get_userbyid(d.defaclrole),
        n.nspname,d.defaclobjtype,d.defaclacl::text FROM pg_default_acl d
        LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace ORDER BY 1,2,3""")
    result['sequences'] = rows("""SELECT sequencename,sequenceowner,data_type,
        start_value,min_value,max_value,increment_by,cycle,cache_size
        FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename""")
    quote = connection.dialect.identifier_preparer.quote_identifier
    result['positions'] = {
        row[0]: tuple(connection.execute(text(
            f'SELECT last_value,is_called FROM public.{quote(row[0])}'
        )).one()) for row in result['sequences']
    }
    result['data'] = {
        name: sorted((json.loads(row, parse_float=Decimal) for row in connection.execute(
            text(f'SELECT to_jsonb(t)::text FROM public.{quote(name)} t')
        ).scalars()), key=repr) for name, kind, *_ in result['relations'] if kind in ('r', 'p')
    }
    return result


def _chain_0131_projection(head):
    """Subtract only the objects/columns explicitly introduced by 0132–0139."""
    new_relations = _CHAIN_TABLES | {
        row[1] for row in head['indexes'] if row[0] in _CHAIN_TABLES
    }
    constraints = {
        ('user', 'ck_user_session_version_nonnegative'),
        ('property', 'ck_property_ck_property_construction_year'),
        ('property', 'ck_property_ck_property_total_area'),
    }
    triggers = {('user', name) for name in (
        't57_lock_user_session_change', 't57_advance_user_session_version',
    )} | {('bank_account', 't55_bank_details_guard')}
    triggers |= {(table, 'a_t55_input_lock') for table in (
        'bank_account', 'vendor', 'payment', 'bank_transaction',
        'sepa_creditor', 'sepa_mandate', 'cost_entry',
    )}
    triggers |= {(table, 't55_active_reference_guard') for table in (
        'payment', 'bank_transaction', 'sepa_creditor', 'sepa_mandate', 'cost_entry',
    )}
    removed_columns = {(r[0], r[1]) for r in head['columns']
                       if r[1] in _CHAIN_COLUMNS.get(r[0], set())}
    assert removed_columns == {(table, column) for table, columns in _CHAIN_COLUMNS.items()
                               for column in columns}
    projected = dict(head)
    projected['relations'] = [r for r in head['relations'] if r[0] not in new_relations]
    for facet in ('columns', 'constraints', 'indexes', 'policies', 'triggers'):
        projected[facet] = [r for r in head[facet] if r[0] not in _CHAIN_TABLES]
    projected['columns'] = [r for r in projected['columns']
                            if r[1] not in _CHAIN_COLUMNS.get(r[0], set())]
    projected['constraints'] = [r for r in projected['constraints'] if r[:2] not in constraints]
    projected['triggers'] = [r for r in projected['triggers']
                             if r[:2] not in triggers and r[5] not in _CHAIN_TABLES]
    functions = [r for r in head['functions'] if r[0] in _CHAIN_FUNCTIONS]
    assert len(functions) == len(_CHAIN_FUNCTIONS)
    assert {r[0] for r in functions} == _CHAIN_FUNCTIONS
    projected['functions'] = [r for r in head['functions'] if r[0] not in _CHAIN_FUNCTIONS]
    projected['data'] = {}
    for table, values in head['data'].items():
        if table in _CHAIN_TABLES or table == 'alembic_version':
            continue
        columns = {r[1] for r in projected['columns'] if r[0] == table}
        projected['data'][table] = sorted(
            ({k: v for k, v in row.items() if k in columns} for row in values), key=repr
        )
    return projected


@pytest.mark.engine_m4_19
async def test_revision_chain_head_0131_head_preserves_full_state_and_issued_pdf(rent_world, rent_db, client_a_admin, seed_data, monkeypatch):
    """Rollback-only whole-chain rehearsal, not a production downgrade strategy."""
    import json
    import os
    from pathlib import Path

    from alembic.config import Config
    from alembic.runtime.environment import EnvironmentContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import DBAPIError

    from app.deployment import TARGET
    from app.models.base import Base
    from tests.conftest import MIGRATOR_SYNC_URL
    from tests.migration_rehearsal import (
        lock_for_rehearsal, project_dunning_periods, project_legacy_advance_modes, project_payment_units,
        project_reserve_take_backs, project_superseded_levy_allocations, project_weg_dunning_fees, project_dunning_units,
        project_legacy_settlement_block_addresses, project_legacy_declaration_passes)
    from tests.test_letters import contract_body, create_template, issue_body
    from tests.test_reserve_ledger import reserve_world, finalize
    from tests.financial_coverage_helpers import attest_fixture, reserve_evidence

    # Include 0149-only statement rows even when this rehearsal runs alone.
    reserve = await reserve_world(client_a_admin, seed_data)
    # A pre-split WEG run acquires zero on upgrade; freeze that fixture value.
    seeded = await rent_db.execute(text("""UPDATE settlement_run SET heating_advance_payments_total=0
        WHERE id=CAST(:id AS uuid) AND status='draft' AND heating_advance_payments_total IS NULL"""),
        {'id': reserve['run']})
    assert seeded.rowcount == 1
    await rent_db.commit()
    evidence = {key.removeprefix('reserve_'): value for key, value in (await reserve_evidence(client_a_admin, reserve)).items()}
    adjustment = await client_a_admin.post(f"/api/weg-settlements/{reserve['run']}/reserve-ledger/overrides", json={
        # A positive adjustment needs active withdrawals on the receipt (round 16);
        # a negative one adds a withdrawal within the receipt cap and yields the
        # same RESERVE_ADJUSTMENT statement evidence.
        'component': 'ADJUSTMENT', 'amount': '-1.00', 'reason': 'Synthetic retained statement evidence', **evidence})
    assert adjustment.status_code == 201, adjustment.text
    await finalize(client_a_admin, reserve)

    expected = ('127.0.0.1', 55432, 'hausverwaltung', 'app_migrator')
    for raw in (MIGRATOR_SYNC_URL, os.environ['HV_DATABASE_URL_SYNC']):
        url = make_url(raw)
        assert url.drivername in ('postgresql', 'postgresql+psycopg2')
        assert (url.host, url.port, url.database, url.username) == expected
        assert not url.query, 'No alternate host/service/connection options admitted'
    assert os.environ.get('HV_DECLARATION_TEST_DATABASE_PROFILE', 'local') == 'local'
    w = rent_world
    async with api_client(w) as admin:
        mode = await admin.patch(f"/api/leases/{w['lease']}", json={'advance_mode': 'SEPARATE'})
        assert mode.status_code == 200, mode.text
        household = await admin.put(f"/api/units/{w['unit']}/household", json=[
            {'valid_from': '2026-01-01', 'persons': 2, 'is_vacancy': False},
        ])
        assert household.status_code == 200, household.text
        # Rehearse the historical split-engine boundary with its original version.
        # WEG uses its own engine and cannot supply this tenant snapshot.
        with monkeypatch.context() as historical:
            historical.setattr('app.services.settlement_service.ENGINE_VERSION', 'm3.2.0')
            statement = await admin.post('/api/settlements', json={
                'property_id': str(w['property']), 'lease_agreement_id': str(w['lease']),
                'period_start': '2026-01-01', 'period_end': '2026-01-31',
                'advance_payments_total': '0.00', 'heating_advance_payments_total': '0.00',
            })
            assert statement.status_code == 201, statement.text
            statement_id = statement.json()['id']
            await attest_fixture(admin, 'settlement', statement_id, {
                'advance_payments_total': '0.00', 'advance_payments_source': 'MANUAL',
                'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': 'MANUAL',
            })
            finalized = await admin.post(f'/api/settlements/{statement_id}/finalize', json={})
            assert finalized.status_code == 200, finalized.text
            assert finalized.json()['engine_version'] == 'm3.2.0'
        template = await create_template(admin)
        issued = await admin.post('/api/letters/issue', json=issue_body(w, template))
        assert issued.status_code == 201, issued.text
        pdf_url = issued.json()[0]['pdf_url']
        pdf = await admin.get(pdf_url)
        assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF')
        original_pdf = pdf.content
        builtin = await admin.post(f"/api/leases/{w['lease']}/contract", json=contract_body())
        assert builtin.status_code == 201 and builtin.json()['template_id'] is None, builtin.text
        builtin_url = builtin.json()['pdf_url']
        builtin_pdf = await admin.get(builtin_url)
        assert builtin_pdf.status_code == 200
        bank = await admin.post('/api/bank-accounts', json={
            'property_id': str(w['property']), 'account_type': 'LAUFEND',
            'label': 'Synthetic chain bank', 'iban': 'DE89370400440532013000',
        })
        assert bank.status_code == 201, bank.text
        bank_id = bank.json()['id']
        scope = await admin.post('/api/accounting-scopes', json={
            'property_id': str(w['property']), 'scope_type': 'MIET', 'label': 'Chain rental scope',
            'valid_from': '2026-01-01', 'whole_property': True, 'units': [],
        }, headers={'Idempotency-Key': str(uuid.uuid4())})
        assert scope.status_code == 201, scope.text
        scope_path = '/api/accounting-scopes/' + scope.json()['id']
        grant = await admin.post(scope_path + '/grants', json={
            'user_id': str(w['admin']), 'capabilities': ['read', 'prepare', 'confirm'], 'reason': 'Chain corpus access',
        }, headers={'Idempotency-Key': str(uuid.uuid4())})
        assert grant.status_code == 201, grant.text
        binding = await admin.post(scope_path + '/bindings', json={
            'resource_type': 'bank_account', 'resource_id': bank_id, 'reason': 'Chain bank evidence',
        })
        assert binding.status_code == 201, binding.text
        payment = await admin.post('/api/payments', json={
            'bank_account_id': bank_id, 'direction': 'IN', 'amount': '700.00',
            'value_date': '2026-02-01', 'payment_type': 'KALTMIETE',
            'tenant_profile_id': str(w['tenant']), 'lease_agreement_id': str(w['lease']),
            'period_year': 2026, 'period_month': 2,
        })
        assert payment.status_code == 201, payment.text
        booked = await admin.post('/api/payments/' + payment.json()['id'] + '/book')
        assert booked.status_code == 200, booked.text
        ended_bank = await admin.patch(f'/api/bank-accounts/{bank_id}', json={'is_active': False})
        assert ended_bank.status_code == 200 and ended_bank.json()['is_active'] is False
        vendor = await admin.post('/api/vendors', json={'person_id': issued.json()[0]['person_id']})
        assert vendor.status_code == 201, vendor.text
        vendor_id = vendor.json()['id']
        ended_vendor = await admin.put(f'/api/vendors/{vendor_id}', json={'is_active': False})
        assert ended_vendor.status_code == 200 and ended_vendor.json()['is_active'] is False
        facts = await admin.put(f"/api/properties/{w['property']}", json={
            'construction_year': 1984, 'total_area': '1234.56',
        })
        assert facts.status_code == 200, facts.text
        reset = await admin.post(f"/api/users/{w['reader']}/reset-password", json={
            'password': 'Chain-Rehearsal-Password-345',
        })
        assert reset.status_code == 204, reset.text

    config = Config()
    config.set_main_option('script_location', str(Path(__file__).parents[1] / 'migrations'))
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == [TARGET]
    expected_ancestry = [f'{number:04}' for number in range(131, 156)] + ['0159', '0160', '0161', '0162', '0163', '0164', '0165', '0166', '0167', '0168', '0169', '0170', '0171', '0172', '0173', '0174', '0175', '0176', '0177', '0178', '0179', '0180', '0181', '0182', '0183', '0184', '0185', '0186', '0187', '0188', '0189', '0190', '0191', '0192', '0193', '0194', '0195', '0196', '0197', '0198', '0199', '0200', '0201', '0202', '0203', '0204', '0205', '0206', '0207', '0208', '0209', '0210', '0211', '0212', '0213', '0214', '0215', '0216', '0217', '0218', '0219', '0220', '0221', '0222', '0223', '0224', '0225', '0226', '0227', '0228', '0229', '0230', '0231', '0232', '0233', '0234', '0235', '0236', '0237', '0238', '0239', '0240', '0241', '0242', '0243', '0244', '0245', '0246', '0247', '0248', '0249', '0250', '0251', '0252', '0253', '0254', '0255', '0256']
    assert [r.revision for r in scripts.iterate_revisions(TARGET, '0131')] == expected_ancestry[:0:-1]
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                assert connection.execute(text("""SELECT current_database(),session_user,
                    current_user,inet_server_port(),pg_get_userbyid(datdba)
                    FROM pg_database WHERE datname=current_database()""")).one() == (
                    'hausverwaltung', 'app_migrator', 'app_migrator', 5432, 'app_migrator',
                )
                assert connection.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user"))
                connection.execute(text('SET LOCAL search_path=public,pg_catalog'))
                connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))

                def version():
                    return tuple(connection.execute(text(
                        'SELECT version_num FROM public.alembic_version ORDER BY version_num'
                    )).scalars())

                def migrate(target, *, downgrade):
                    start = version()
                    seen = []

                    def steps(current, context):
                        assert tuple(current) == start
                        operation = scripts._downgrade_revs if downgrade else scripts._upgrade_revs
                        return operation(target, current)

                    def applied(ctx, step, heads, run_args):
                        assert version() == tuple(sorted(heads))
                        seen.append(version())

                    # env.py creates its own engine; configure the Alembic runtime
                    # directly so every real revision/version-table step uses this TX.
                    with EnvironmentContext(config, scripts, fn=steps) as env:
                        env.configure(connection=connection, target_metadata=Base.metadata, transaction_per_migration=False,
                                      version_table_schema='public', on_version_apply=applied)
                        assert env.get_context().bind is connection
                        env.run_migrations()
                    assert transaction.is_active and connection.in_transaction()
                    assert version() == (target,)
                    first, stop = expected_ancestry.index(start[0]), expected_ancestry.index(target)
                    versions = (expected_ancestry[stop:first][::-1] if downgrade
                                else expected_ancestry[first + 1:stop + 1])
                    assert seen == [(revision,) for revision in versions]

                def projection_0131():
                    # The historical projection describes 0132–0139. Peel off
                    # the parent constraints and bootstrap additions within this savepoint.
                    with connection.begin_nested() as historical:
                        connection.execute(text('TRUNCATE public.letter_document'))
                        migrate('0139', downgrade=True)
                        projected = _chain_0131_projection(_chain_snapshot(connection))
                        historical.rollback()
                    return projected

                assert version() == (TARGET,)

                def project_statement_links():
                    for table in ('settlement_run_recipient', 'settlement_run_resolution'):
                        if connection.scalar(text(f'SELECT EXISTS(SELECT 1 FROM public.{table})')):
                            # Earlier scenarios of the session may have linked a statement's resolution (#900) and frozen
                            # its recipients (#901), which 0214 and 0218 refuse to discard (tests/test_weg_statement_resolution.py,
                            # tests/test_weg_statement_recipients.py); the final rollback restores them. Recipients go first.
                            connection.execute(text(f'ALTER TABLE public.{table} DISABLE TRIGGER USER'))
                            connection.execute(text(f'DELETE FROM public.{table}'))
                            connection.execute(text(f'ALTER TABLE public.{table} ENABLE TRIGGER USER'))

                project_statement_links()
                # Earlier scenarios of the session committed payments that name a unit (#1124); 0226 refuses to discard
                # them and no older schema can hold them. The final rollback restores them.
                project_payment_units(connection)
                # Nor the take-backs of withdrawal and adjustment corrections that earlier scenarios committed (#1143).
                project_reserve_take_backs(connection)
                # Nor the period of an issued notice, a cancelled draft or a tenant draft (#1070): 0228 refuses to discard it.
                project_dunning_periods(connection)
                # Nor the reminder fees of WEG properties (#1054): 0229 refuses to discard them.
                project_weg_dunning_fees(connection)
                # Nor the notices of a unit (#1127).
                project_dunning_units(connection)
                project_legacy_settlement_block_addresses(connection)
                project_legacy_declaration_passes(connection)
                retained = _chain_snapshot(connection)
                assert any(row['unit_id'] == str(w['unit']) for row in retained['data']['unit_household'])
                # The downgrades below pass revisions that probe their tables with NOWAIT (0224, 0225, 0227, ...): wait for a
                # transient holder such as an autovacuum ANALYZE now, and hold every table to the end (#424).
                lock_for_rehearsal(connection)
                if connection.scalar(text('SELECT EXISTS(SELECT 1 FROM public.special_levy_allocation_supersession)')):
                    # Earlier scenarios of the session may have moved levies (#681): 0191 refuses to discard the markers.
                    with pytest.raises(DBAPIError, match='Cannot discard superseded special levy allocations'):
                        with connection.begin_nested():
                            migrate('0190', downgrade=True)
                    assert _chain_snapshot(connection) == retained
                if connection.scalar(text('SELECT EXISTS(SELECT 1 FROM public.ownership_history WHERE corrected_at IS NOT NULL)')):
                    # Earlier scenarios of the session may have corrected ownership rows (#668): 0190 refuses to discard them.
                    with pytest.raises(DBAPIError, match='Cannot discard corrected ownership rows'):
                        with connection.begin_nested():
                            project_superseded_levy_allocations(connection)  # 0191 comes first and has its own refusal
                            migrate('0189', downgrade=True)
                    assert _chain_snapshot(connection) == retained
                def project_planned_reserve():
                    # Historical schemas cannot represent these lines. The final
                    # rollback compares every original row, snapshot and guard.
                    connection.execute(text('ALTER TABLE public.settlement_line DISABLE TRIGGER USER'))
                    connection.execute(text("DELETE FROM public.settlement_line WHERE line_type='RESERVE_SOLL'"))
                    connection.execute(text('ALTER TABLE public.settlement_line ENABLE TRIGGER USER'))
                    # Nor can schemas before 0191 mark a superseded levy allocation. They go first: a levy that
                    # moved after a correction (#681) keeps its superseded rows on the mistaken ownership row.
                    project_superseded_levy_allocations(connection)
                    # Schemas before 0190 cannot represent a corrected row, and its mistaken values would count again.
                    connection.execute(text('DELETE FROM public.ownership_history WHERE corrected_at IS NOT NULL'))

                with pytest.raises(DBAPIError, match='Retain explicit tenant advance modes'):
                    with connection.begin_nested():
                        project_planned_reserve()
                        migrate('0175', downgrade=True)
                assert _chain_snapshot(connection) == retained
                project_planned_reserve()
                with connection.begin_nested():
                    migrate('0176', downgrade=True)
                    project_legacy_advance_modes(connection)
                    # Compare the subsequent full chain with a projected head.
                    migrate(TARGET, downgrade=False)
                # The removed columns have no pre-bank representation.
                # Keep the original rows and every other field in this rollback-only projection.
                if connection.scalar(text('SELECT EXISTS(SELECT 1 FROM cost_entry WHERE bank_coverage_successor_id IS NOT NULL)')):
                    connection.execute(text('ALTER TABLE cost_entry DISABLE TRIGGER a_protect_adopted_cost'))
                    connection.execute(text('ALTER TABLE cost_entry DISABLE TRIGGER guard_covered_cost_correction'))
                    connection.execute(text('UPDATE cost_entry SET bank_coverage_successor_id=NULL WHERE bank_coverage_successor_id IS NOT NULL'))
                    connection.execute(text('ALTER TABLE cost_entry ENABLE ALWAYS TRIGGER guard_covered_cost_correction'))
                    connection.execute(text('ALTER TABLE cost_entry ENABLE TRIGGER a_protect_adopted_cost'))
                if connection.scalar(text('SELECT EXISTS(SELECT 1 FROM bank_transaction WHERE cost_entry_id IS NOT NULL)')):
                    connection.execute(text('ALTER TABLE bank_transaction DISABLE TRIGGER guard_bank_cost_assignment'))
                    connection.execute(text('UPDATE bank_transaction SET cost_entry_id=NULL WHERE cost_entry_id IS NOT NULL'))
                    connection.execute(text('ALTER TABLE bank_transaction ENABLE ALWAYS TRIGGER guard_bank_cost_assignment'))
                if connection.scalar(text('SELECT EXISTS(SELECT 1 FROM public.dunning_settings)')):
                    # Earlier scenarios of the session may have saved dunning settings: 0174 refuses to discard them. Every
                    # downgrade below 0174 passes it, so this comes before the first probe that targets an older revision.
                    with pytest.raises(DBAPIError, match='Downgrade would discard saved dunning settings'):
                        with connection.begin_nested():
                            migrate('0173', downgrade=True)
                    # Older releases cannot represent them, nor the notices that rest on them. Project only inside
                    # this rollback-only TX; the final snapshot proves restoration.
                    connection.execute(text('TRUNCATE public.dunning_settings, public.dunning_notice CASCADE'))
                long_note_lines = connection.execute(text('SELECT id FROM settlement_line WHERE char_length(note)>500')).scalars().all()
                if long_note_lines:
                    before_notes_projection = _chain_snapshot(connection)
                    with pytest.raises(RuntimeError, match='Cannot narrow stored settlement notes; repair forward'):
                        with connection.begin_nested():
                            migrate('0169', downgrade=True)
                    assert _chain_snapshot(connection) == before_notes_projection
                    # The older column cannot represent these notes. Exclude
                    # them only in this rollback-only historical projection.
                    connection.execute(text('ALTER TABLE settlement_line DISABLE TRIGGER USER'))
                    connection.execute(text('DELETE FROM settlement_line WHERE id=ANY(:ids)'), {'ids': long_note_lines})
                    connection.execute(text('ALTER TABLE settlement_line ENABLE TRIGGER USER'))
                before_commercial_projection = _chain_snapshot(connection)
                commercial_snapshots = connection.execute(text("""SELECT id,snapshot_payload FROM settlement_run
                    WHERE snapshot_payload::text LIKE '%"commercial_reason"%'""")).all()
                if commercial_snapshots or connection.scalar(text('SELECT EXISTS(SELECT 1 FROM commercial_preallocation)')):
                    with pytest.raises(RuntimeError, match='Retain commercial preallocation evidence; repair forward'):
                        with connection.begin_nested():
                            migrate('0168', downgrade=True)
                    assert _chain_snapshot(connection) == before_commercial_projection
                    # Rehearse schemas without commercial rules only after
                    # proving their guard. Final rollback restores every original.
                    connection.execute(text('TRUNCATE public.commercial_preallocation'))
                    def without_commercial_fields(value):
                        if isinstance(value, dict):
                            return {key: without_commercial_fields(item) for key, item in value.items()
                                if key not in {'commercial_share_percent', 'commercial_amount', 'commercial_reason'}}
                        if isinstance(value, list):
                            return [without_commercial_fields(item) for item in value]
                        return value
                    connection.execute(text('ALTER TABLE public.settlement_run DISABLE TRIGGER USER'))
                    for run_id, payload in commercial_snapshots:
                        connection.execute(text('UPDATE settlement_run SET snapshot_payload=CAST(:payload AS jsonb) WHERE id=:id'),
                            {'id': run_id, 'payload': json.dumps(without_commercial_fields(payload))})
                    connection.execute(text('ALTER TABLE public.settlement_run ENABLE TRIGGER USER'))
                before_state_projection = _chain_snapshot(connection)
                if connection.scalar(text('SELECT EXISTS(SELECT 1 FROM property WHERE federal_state IS NOT NULL)')):
                    with pytest.raises(RuntimeError, match='Cannot discard property holiday context'):
                        with connection.begin_nested():
                            migrate('0165', downgrade=True)
                    assert _chain_snapshot(connection) == before_state_projection
                    # Only this rollback-only historical projection omits the
                    # new state; all original context is restored at rollback.
                    connection.execute(text('UPDATE property SET federal_state=NULL WHERE federal_state IS NOT NULL'))
                before_basis_projection = _chain_snapshot(connection)
                wide_lines = connection.execute(text('''SELECT id FROM settlement_line
                    WHERE abs(distribution_base_total)>=1000000 OR abs(distribution_base_share)>=1000000''')).scalars().all()
                if wide_lines:
                    with pytest.raises(RuntimeError, match='Cannot narrow stored settlement bases; repair forward'):
                        with connection.begin_nested():
                            migrate('0164', downgrade=True)
                    assert _chain_snapshot(connection) == before_basis_projection
                    # Older releases cannot represent these raw bases. Project
                    # only inside this transaction; the final rollback compares
                    # every original row, snapshot, guard and schema definition.
                    connection.execute(text('ALTER TABLE settlement_line DISABLE TRIGGER USER'))
                    connection.execute(text('DELETE FROM settlement_line WHERE id=ANY(:ids)'), {'ids': wide_lines})
                    connection.execute(text('ALTER TABLE settlement_line ENABLE TRIGGER USER'))
                before_household_projection = _chain_snapshot(connection)
                with pytest.raises(RuntimeError, match='Cannot discard saved household history; repair forward'):
                    with connection.begin_nested():
                        migrate('0163', downgrade=True)
                assert _chain_snapshot(connection) == before_household_projection
                # Older revisions have no household table. Project only inside
                # this rollback-only TX; the final snapshot proves restoration.
                connection.execute(text('TRUNCATE public.unit_household'))
                # Prove the new provenance guards before projecting their
                # unsupported evidence away in this rollback-only rehearsal.
                before_successor_projection = _chain_snapshot(connection)
                successor_contexts = connection.execute(text("""SELECT c.dunning_notice_id
                    FROM public.dunning_scope_context c JOIN public.dunning_notice n
                      ON n.id=c.dunning_notice_id AND n.organization_id=c.organization_id
                    WHERE c.economic_plan_id IS NOT NULL AND n.owner_profile_id IS NOT NULL
                      AND NOT EXISTS(SELECT 1 FROM public.economic_plan_line ln
                        WHERE ln.organization_id=c.organization_id AND ln.economic_plan_id=c.economic_plan_id
                          AND ln.owner_profile_id=n.owner_profile_id AND ln.line_type='OWNER_ADVANCE')""")).scalars().all()
                if successor_contexts:
                    with pytest.raises(RuntimeError, match='Cannot remove dated successor dunning provenance'):
                        with connection.begin_nested():
                            migrate('0162', downgrade=True)
                    assert _chain_snapshot(connection) == before_successor_projection
                    connection.execute(text('ALTER TABLE public.dunning_scope_context DISABLE TRIGGER USER'))
                    connection.execute(text('DELETE FROM public.dunning_scope_context WHERE dunning_notice_id=ANY(:ids)'),
                                       {'ids': successor_contexts})
                    connection.execute(text('ALTER TABLE public.dunning_scope_context ENABLE TRIGGER USER'))
                before_report_projection = _chain_snapshot(connection)
                addressed_reports = [uuid.UUID(row['id']) for row in retained['data']['settlement_run']
                    if row['status'] == 'finalized' and row['run_type'] == 'VERMOEGENSBERICHT'
                    and (row['snapshot_payload'] or {}).get('addressees')]
                if addressed_reports:
                    with pytest.raises(RuntimeError, match='Cannot remove retained asset-report recipient bindings'):
                        with connection.begin_nested():
                            migrate('0161', downgrade=True)
                    assert _chain_snapshot(connection) == before_report_projection
                    # Keep financial rows and values; only the new recipient
                    # key is absent in the historical fixture projection.
                    connection.execute(text('ALTER TABLE public.settlement_run DISABLE TRIGGER USER'))
                    connection.execute(text("UPDATE public.settlement_run SET snapshot_payload=snapshot_payload-'addressees' WHERE id=ANY(:ids)"),
                                       {'ids': addressed_reports})
                    connection.execute(text('ALTER TABLE public.settlement_run ENABLE TRIGGER USER'))
                release_compatible = _chain_snapshot(connection)
                with pytest.raises(DBAPIError, match='Retain finalized split-engine snapshots; repair forward') as refusal:
                    with connection.begin_nested():
                        # Isolate the older guard from 0154's restoration refusal;
                        # this savepoint restores the synthetic rows and triggers.
                        connection.execute(text('ALTER TABLE public.reserve_ledger_entry DISABLE TRIGGER USER'))
                        connection.execute(text('''DELETE FROM public.reserve_ledger_entry
                            WHERE reverses_entry_id IS NOT NULL AND amount>0'''))
                        connection.execute(text('ALTER TABLE public.reserve_ledger_entry ENABLE TRIGGER USER'))
                        connection.execute(text('ALTER TABLE public.reserve_ledger_entry ENABLE ALWAYS TRIGGER guard_reserve_ledger'))
                        migrate('0150', downgrade=True)
                        migrate('0149', downgrade=True)
                assert refusal.value.orig.pgcode == '23514', str(refusal.value.orig)
                assert version() == (TARGET,)
                assert _chain_snapshot(connection) == release_compatible
                split_runs = [uuid.UUID(row['id']) for row in retained['data']['settlement_run']
                              if row['status'] == 'finalized'
                              and (row['snapshot_payload'] or {}).get('engine_version') == 'm3.2.0']
                assert uuid.UUID(statement_id) in split_runs
                reserve_line_types = ('RESERVE_LATE_CASH', 'RESERVE_ADJUSTMENT', 'RESERVE_SOLL')
                assert any(row['line_type'] == 'RESERVE_ADJUSTMENT' for row in retained['data']['settlement_line'])
                generation = connection.scalar(text('SELECT session_version FROM public."user" WHERE id=:id'), {'id': w['reader']})
                # Exclude split-engine originals, heating inputs and reserve evidence
                # only in this rollback-only migrator TX. The final rollback restores every row;
                # FK checks remain enabled while removing their dependents.
                cleanup_tables = ('reserve_ledger_entry', 'scope_payment_reconciliation_item',
                                  'accounting_scope_binding', 'payment', 'settlement_line',
                                  'allocation_correction_context', 'allocation_correction_completion',
                                  'allocation_correction_impact', 'financial_computation_receipt',
                                  'coverage_declaration', 'settlement_run', 'lease_agreement', 'lease_rent_change')
                for table in cleanup_tables:
                    connection.execute(text(f'ALTER TABLE public.{table} DISABLE TRIGGER USER'))
                connection.execute(text('DELETE FROM public.reserve_ledger_entry'))
                # A run of an earlier scenario may point at a split-engine run through its forward pointer (#547); the
                # pointer is cleared only in this rollback-only projection, so the runs below can go.
                connection.execute(text('UPDATE public.settlement_run SET superseded_by_id=NULL '
                                        'WHERE superseded_by_id=ANY(:runs) AND id<>ALL(:runs)'), {'runs': split_runs})
                connection.execute(text("""DELETE FROM public.scope_payment_reconciliation_item
                    WHERE binding_id IN (SELECT b.id FROM public.accounting_scope_binding b
                      JOIN public.payment p ON p.organization_id=b.organization_id AND p.id=b.payment_id
                      WHERE p.payment_type IN ('RUECKLAGENENTNAHME','HK_VORAUSZAHLUNG'))"""))
                connection.execute(text("""DELETE FROM public.accounting_scope_binding
                    WHERE payment_id IN (SELECT id FROM public.payment
                      WHERE payment_type IN ('RUECKLAGENENTNAHME','HK_VORAUSZAHLUNG'))"""))
                connection.execute(text("DELETE FROM public.payment WHERE payment_type IN ('RUECKLAGENENTNAHME','HK_VORAUSZAHLUNG')"))
                connection.execute(text("""DELETE FROM public.settlement_line
                    WHERE line_type IN ('RESERVE_LATE_CASH','RESERVE_ADJUSTMENT')"""))
                for table, predicate in (
                    ('allocation_correction_completion', '''impact_id IN (
                        SELECT id FROM public.allocation_correction_impact WHERE settlement_run_id=ANY(:runs))
                        OR computation_id IN (
                        SELECT id FROM public.financial_computation_receipt WHERE settlement_run_id=ANY(:runs))'''),
                    ('allocation_correction_context', '''impact_id IN (
                        SELECT id FROM public.allocation_correction_impact WHERE settlement_run_id=ANY(:runs))'''),
                    *((table, 'settlement_run_id=ANY(:runs)') for table in (
                        'allocation_correction_impact', 'financial_computation_receipt',
                        'coverage_declaration', 'accounting_scope_binding', 'settlement_line')),
                    ('settlement_run', 'id=ANY(:runs)'),
                ):
                    connection.execute(text(f'DELETE FROM public.{table} WHERE {predicate}'), {'runs': split_runs})
                # Only columns absent before the split are reset, including nullable
                # draft totals, so the real downgrade/upgrade can round-trip them.
                for table in ('lease_agreement', 'lease_rent_change'):
                    connection.execute(text(f'UPDATE public.{table} SET heating_advance_payment=0 WHERE heating_advance_payment<>0'))
                connection.execute(text("""UPDATE public.settlement_run
                    SET heating_advance_payments_total=0,heating_advance_payments_source='MANUAL'
                    WHERE heating_advance_payments_total IS DISTINCT FROM 0 OR heating_advance_payments_source<>'MANUAL'"""))
                for table in cleanup_tables:
                    connection.execute(text(f'ALTER TABLE public.{table} ENABLE TRIGGER USER'))
                # Bulk ENABLE restores origin mode; retain 0155's ALWAYS guard.
                connection.execute(text('ALTER TABLE public.reserve_ledger_entry ENABLE ALWAYS TRIGGER guard_reserve_ledger'))
                without_reserves = _chain_snapshot(connection)
                assert without_reserves['triggers'] == retained['triggers']
                assert without_reserves['data']['settlement_line'] == [
                    row for row in retained['data']['settlement_line']
                    if row['line_type'] not in reserve_line_types and uuid.UUID(row['settlement_run_id']) not in split_runs
                    and uuid.UUID(row['id']) not in wide_lines and uuid.UUID(row['id']) not in long_note_lines]
                corpus = {
                    table: [row for row in retained['data'][table] if row['organization_id'] == str(w['org'])]
                    for table in ('payment', 'accounting_scope_binding')
                }
                assert all(corpus.values())
                for table, rows in corpus.items():
                    assert [row for row in without_reserves['data'][table]
                            if row['organization_id'] == str(w['org'])] == rows
                with pytest.raises(DBAPIError) as refusal:
                    with connection.begin_nested():
                        migrate('0142', downgrade=True)
                assert refusal.value.orig.pgcode == '23502', str(refusal.value.orig)
                assert _chain_snapshot(connection) == without_reserves
                # Only this rollback-only rehearsal excludes template-less originals
                # after proving 0143 refuses them; every retained row is restored below.
                connection.execute(text('CREATE TEMP TABLE chain_templated_letters ON COMMIT DROP AS '
                                        'SELECT * FROM public.letter_document WHERE template_id IS NOT NULL'))
                connection.execute(text('TRUNCATE public.letter_document'))
                connection.execute(text('INSERT INTO public.letter_document SELECT * FROM chain_templated_letters'))
                original = _chain_snapshot(connection)
                original_0131 = projection_0131()
                assert original['data']['lease_agreement'] and original['data']['letter_document']
                generation = connection.scalar(text(
                    'SELECT session_version FROM public."user" WHERE id=:id'
                ), {'id': w['reader']})
                assert generation > 0
                with pytest.raises(DBAPIError, match='would resurrect invalidated sessions'):
                    with connection.begin_nested():
                        migrate('0131', downgrade=True)
                assert _chain_snapshot(connection) == original

                # The only counter reset admitted by the invoker trigger; no
                # password, active flag, user deletion or trigger bypass involved.
                connection.execute(text('UPDATE public."user" SET session_version=0 WHERE session_version<>0'))
                for retained_fact in ('bank_account', 'vendor', 'property'):
                    with connection.begin_nested() as scenario:
                        connection.execute(text('UPDATE public.property SET construction_year=NULL,total_area=NULL'))
                        for table in ('bank_account', 'vendor'):
                            connection.execute(text(f'UPDATE public.{table} SET is_active=true WHERE NOT is_active'))
                        if retained_fact == 'property':
                            connection.execute(text('UPDATE public.property SET construction_year=1984,total_area=1234.56 WHERE id=:id'), {'id': w['property']})
                        else:
                            record_id = bank_id if retained_fact == 'bank_account' else vendor_id
                            connection.execute(text(f'UPDATE public.{retained_fact} SET is_active=false WHERE id=:id'), {'id': record_id})
                        connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                        guarded = _chain_snapshot(connection)
                        with pytest.raises(DBAPIError, match='Cannot remove populated T55 lifecycle or property facts'):
                            with connection.begin_nested():
                                migrate('0131', downgrade=True)
                        assert _chain_snapshot(connection) == guarded
                        scenario.rollback()
                # The stamp of 0256 would change updated_at, which the comparison covers.
                connection.execute(text('ALTER TABLE public.property DISABLE TRIGGER zzz_stamp_updated_row'))
                connection.execute(text('UPDATE public.property SET construction_year=NULL,total_area=NULL '
                                        'WHERE construction_year IS NOT NULL OR total_area IS NOT NULL'))
                for table in ('bank_account', 'vendor'):
                    connection.execute(text(f'UPDATE public.{table} SET is_active=true WHERE NOT is_active'))
                connection.execute(text('TRUNCATE public.sepa_mandate,public.sepa_creditor,'
                                        'public.master_import_batch,public.dunning_batch'))
                connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                connection.execute(text('ALTER TABLE public.property ENABLE TRIGGER zzz_stamp_updated_row'))
                with_letters = _chain_snapshot(connection)
                with pytest.raises(DBAPIError, match='Cannot remove populated letter tables'):
                    with connection.begin_nested():
                        migrate('0131', downgrade=True)
                assert _chain_snapshot(connection) == with_letters
                connection.execute(text('TRUNCATE public.letter_document,public.letter_template'))
                connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                head = _chain_snapshot(connection)
                old = projection_0131()
                # Neutralization must not touch a single pre-0132 column/row.
                assert old == original_0131
                migrate('0131', downgrade=True)
                down = _chain_snapshot(connection)
                down['data'].pop('alembic_version')
                assert down == old
                migrate(TARGET, downgrade=False)
                connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
                assert _chain_snapshot(connection) == head
                for table, rows in corpus.items():
                    assert [row for row in head['data'][table] if row['organization_id'] == str(w['org'])] == rows
            finally:
                transaction.rollback()
            # The rollback also restored the units of the payments, which `retained` was taken without (#1124).
            restored = connection.begin()
            try:
                project_statement_links()
                project_payment_units(connection)
                project_reserve_take_backs(connection)
                project_dunning_periods(connection)
                project_weg_dunning_fees(connection)
                # Nor the notices of a unit (#1127).
                project_dunning_units(connection)
                project_legacy_settlement_block_addresses(connection)
                project_legacy_declaration_passes(connection)
                assert _chain_snapshot(connection) == retained
            finally:
                restored.rollback()
            assert connection.scalar(text(
                'SELECT session_version FROM public."user" WHERE id=:id'
            ), {'id': w['reader']}) == generation
    finally:
        engine.dispose()
    async with api_client(w) as admin:
        restored = await admin.get(pdf_url)
        assert restored.status_code == 200 and restored.content == original_pdf
        restored_builtin = await admin.get(builtin_url)
        assert restored_builtin.status_code == 200 and restored_builtin.content == builtin_pdf.content
