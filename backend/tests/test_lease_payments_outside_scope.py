"""The payments of a lease that the selected scope cannot read reach a statement only as amounts (#803, 0194)."""
import importlib
import uuid
from datetime import date
from decimal import Decimal

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import APP_RW_URL, MIGRATOR_SYNC_URL
from tests.test_financial_scope_boundary import worker_tenant as worker_tenant, scope_seed as scope_seed
from tests.test_scoped_account_statements import add_payments, fetch, mutate, statement_fixture

pytestmark = pytest.mark.asyncio

COLUMNS = ('payment_type', 'direction', 'amount', 'period_year', 'period_month', 'value_date', 'booked_at')
SIGNATURE = 'lease_payments_outside_scope(uuid,uuid,uuid[])'


async def outside(ids, *, lease=None, scope=None, user='clerk', org=None, session_org=None, listed=()):
    """The function as the runtime role for a member of the organization, with `scope` selected; (columns, rows)."""
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true),"
                                          "set_config('app.current_scope_id',:scope,true)"),
                                     {'org': str(session_org or ids['org']), 'user': str(ids[user]), 'scope': str(scope) if scope else ''})
            answer = await connection.execute(text(f'SELECT * FROM {SIGNATURE.split("(")[0]}(:org,:lease,CAST(:listed AS uuid[]))'),
                                              {'org': org or ids['org'], 'lease': lease or ids['lease'], 'listed': list(listed)})
            return tuple(answer.keys()), [tuple(row) for row in answer]
    finally:
        await engine.dispose()


async def test_it_returns_only_the_calculation_columns_of_the_payments_the_caller_did_not_list(migrator_session, scope_seed):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    listed = await fetch('SELECT id FROM payment WHERE bank_account_id=:bank', ids)
    columns, rows = await outside(ids, scope=ids['scope'], listed=[listed])
    # No id, no account, no counterparty, no text: the amount, its direction and what the calculation allocates by.
    assert columns == COLUMNS
    assert rows == [('KALTMIETE', 'IN', Decimal('900.00'), 2025, 6, date(2025, 6, 1), None)]
    # Listing nothing asks for every payment of the lease that a statement counts.
    _, everything = await outside(ids, scope=ids['scope'])
    assert sorted(row[2] for row in everything) == [Decimal('100.00'), Decimal('900.00')]


async def test_it_leaves_out_what_a_statement_does_not_count(migrator_session, scope_seed):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    original, storno = uuid.uuid4(), uuid.uuid4()
    await add_payments(
        ids,
        {'amount': '777.00', 'status': 'draft'},
        {'id': original, 'amount': '333.00', 'reversed_by': storno},
        {'id': storno, 'amount': '333.00', 'direction': 'OUT', 'reverses': original},
    )
    _, rows = await outside(ids, scope=ids['scope'])
    assert sorted(row[2] for row in rows) == [Decimal('100.00'), Decimal('900.00')]


async def foreign_lease(ids, org):
    """A lease of another organization with one booked payment, and the ids to read it with."""
    foreign = {key: uuid.uuid4() for key in ('property', 'unit', 'person', 'tenant', 'lease', 'bank')}
    for statement in (
        "INSERT INTO property(id,organization_id,name,street,zip_code,city,management_type) VALUES (:property,:org,'Foreign','','','','MIET')",
        "INSERT INTO unit(id,organization_id,property_id,number,usage_type) VALUES (:unit,:org,:property,'F1','WOHNUNG')",
        "INSERT INTO person(id,organization_id,first_name,last_name,street,zip_code,city) VALUES (:person,:org,'Foreign','Tenant','','','')",
        "INSERT INTO tenant_profile(id,organization_id,person_id,notes) VALUES (:tenant,:org,:person,'')",
        "INSERT INTO lease_agreement(id,organization_id,unit_id,tenant_profile_id,valid_from,base_rent,advance_payment,notes) VALUES (:lease,:org,:unit,:tenant,'2024-01-01',500,100,'')",
        "INSERT INTO bank_account(id,organization_id,property_id,account_type,label) VALUES (:bank,:org,:property,'LAUFEND','Foreign account')",
        """INSERT INTO payment(organization_id,property_id,bank_account_id,amount,direction,value_date,payment_type,tenant_profile_id,lease_agreement_id,period_year,period_month,status)
           VALUES (:org,:property,:bank,50,'IN','2025-06-01','KALTMIETE',:tenant,:lease,2025,6,'booked')""",
    ):
        await mutate(text(statement), {**foreign, 'org': org})
    return foreign


async def test_it_answers_nothing_for_a_lease_the_caller_may_not_open(migrator_session, scope_seed, seed_data):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    # A payment of the lease's tenant for the lease whose unit the first scope excludes, booked in the second scope.
    await add_payments(ids, {'amount': '555.00', 'lease': ids['excluded_lease']})
    foreign = await foreign_lease(ids, seed_data['org_b_id'])
    assert (await outside(ids, scope=ids['scope']))[1]
    # The second scope covers the whole property: the same lease question has an answer there.
    assert (await outside(ids, scope=ids['second_scope'], lease=ids['excluded_lease']))[1]
    for name, arguments in {
        'a lease outside the selected scope': {'scope': ids['scope'], 'lease': ids['excluded_lease']},
        'an unknown id': {'scope': ids['scope'], 'lease': uuid.uuid4()},
        'a lease of another organization': {'scope': ids['scope'], 'lease': foreign['lease']},
        'another organization named by the caller': {'scope': ids['scope'], 'org': seed_data['org_b_id']},
        'a member without a grant for the scope': {'scope': ids['scope'], 'user': 'actor'},
        'no scope while the property is classified': {},
    }.items():
        assert (await outside(ids, **arguments))[1] == [], name
    # The grant is checked live: revoked, the scope answers nothing.
    await mutate(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND scope_id=:scope AND user_id=:clerk AND revoked_at IS NULL'), ids)
    assert (await outside(ids, scope=ids['scope']))[1] == []


async def test_a_member_of_another_organization_reads_nothing_of_this_one(migrator_session, scope_seed, seed_data):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    ids['user_b'] = seed_data['user_b_admin_id']
    _, rows = await outside(ids, scope=ids['scope'], user='user_b', session_org=seed_data['org_b_id'], org=seed_data['org_b_id'])
    assert rows == []
    _, rows = await outside(ids, scope=ids['scope'], user='user_b', session_org=seed_data['org_b_id'])
    assert rows == []


async def test_it_has_definer_rights_a_fixed_search_path_and_executes_for_the_runtime_role_only(migrator_session):
    row = (await migrator_session.execute(text("""SELECT p.prosecdef, p.provolatile::text, p.proconfig, l.lanname, p.proretset,
        pg_get_userbyid(p.proowner), (SELECT array_agg(CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END ORDER BY a.grantee)
          FROM aclexplode(p.proacl) a WHERE a.privilege_type='EXECUTE')
        FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang WHERE p.oid=CAST(:signature AS regprocedure)"""), {'signature': SIGNATURE})).one()
    assert tuple(row[:5]) == (True, 'v', ['search_path=pg_catalog, pg_temp', 'row_security=off'], 'plpgsql', True)
    assert sorted(row[6]) == sorted([row[5], 'app_rw']), row
    assert await migrator_session.scalar(text("SELECT has_function_privilege('app_rw',CAST(:signature AS regprocedure),'EXECUTE')"), {'signature': SIGNATURE})


def test_0194_adds_and_drops_only_the_function():
    migration = importlib.import_module('migrations.versions.0194_lease_payments_outside_scope')
    functions = text("""SELECT p.oid::regprocedure::text,pg_get_functiondef(p.oid),p.proacl::text,p.proconfig,p.proowner
        FROM pg_proc p WHERE p.pronamespace='public'::regnamespace ORDER BY 1""")
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            savepoint = db.begin_nested()
            try:
                head = {row[0]: tuple(row[1:]) for row in db.execute(functions)}
                assert SIGNATURE in head
                migration.downgrade()
                assert {row[0]: tuple(row[1:]) for row in db.execute(functions)} == {key: value for key, value in head.items() if key != SIGNATURE}
                migration.upgrade()
                assert {row[0]: tuple(row[1:]) for row in db.execute(functions)} == head
            finally:
                savepoint.rollback()
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# One read for many leases (#805): the dashboard asks for the payments of other scopes of all its leases at once.
# ---------------------------------------------------------------------------
async def batch(ids, leases, *, scope, listed=(), user='clerk', org=None):
    """`PaymentRepository.list_outside_scope_for_leases` as the runtime role; (answer by lease, SELECTs that read the function)."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.repositories.payment_repo import PaymentRepository
    statements = []

    def record(connection, cursor, statement, *rest):
        statements.append(statement)

    engine = create_async_engine(APP_RW_URL)
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true),"
                                       "set_config('app.current_scope_id',:scope,true)"),
                                  {'org': str(org or ids['org']), 'user': str(ids[user]), 'scope': str(scope) if scope else ''})
            event.listen(Engine, 'before_cursor_execute', record)
            try:
                answer = await PaymentRepository(session, org or ids['org']).list_outside_scope_for_leases(leases, listed)
            finally:
                event.remove(Engine, 'before_cursor_execute', record)
        return answer, sum('lease_payments_outside_scope' in statement for statement in statements)
    finally:
        await engine.dispose()


async def test_the_batch_read_answers_for_every_lease_the_caller_may_open_in_one_query(migrator_session, scope_seed, seed_data):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    await add_payments(ids, {'amount': '555.00', 'lease': ids['excluded_lease']})
    foreign = await foreign_lease(ids, seed_data['org_b_id'])
    listed = [await fetch('SELECT id FROM payment WHERE bank_account_id=:bank', ids)]
    leases = [ids['lease'], ids['excluded_lease'], foreign['lease'], uuid.uuid4()]
    # The second scope covers the whole property: both of its leases answer, a lease of another organization and an
    # unknown id never do.
    answer, reads = await batch(ids, leases, scope=ids['second_scope'], listed=listed)
    assert reads == 1
    assert {lease: [(row.amount, row.payment_type, row.period_month, row.status) for row in rows] for lease, rows in answer.items()} == {
        ids['lease']: [(Decimal('900.00'), 'KALTMIETE', 6, 'booked')], ids['excluded_lease']: [(Decimal('555.00'), 'KALTMIETE', 6, 'booked')]}
    for rows in answer.values():
        # Amounts only: the row is not persisted and carries no id, account, bank line or booking user.
        assert all(row.id is None and row.bank_account_id is None and row.property_id is None and row.bank_transaction_id is None
                   and row.booked_by is None for row in rows)
    # The first scope excludes the other lease's unit; a lease of the answer is the lease of its rows.
    answer, reads = await batch(ids, leases, scope=ids['scope'], listed=listed)
    assert (reads, list(answer)) == (1, [ids['lease']])
    assert all(row.lease_agreement_id == ids['lease'] for row in answer[ids['lease']])
    # Without any lease there is nothing to ask.
    assert await batch(ids, [], scope=ids['scope']) == ({}, 0)


@pytest.mark.parametrize('name,arguments', [
    ('a member without a grant for the scope', {'scope': 'scope', 'user': 'actor'}),
    ('no scope while the property is classified', {'scope': None}),
])
async def test_the_batch_read_answers_nothing_to_a_caller_the_scope_does_not_admit(migrator_session, scope_seed, name, arguments):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    scope = ids[arguments['scope']] if arguments['scope'] else None
    answer, _ = await batch(ids, [ids['lease'], ids['excluded_lease']], scope=scope, user=arguments.get('user', 'clerk'))
    assert answer == {}, name


async def test_the_batch_read_names_no_organization_but_the_callers(migrator_session, scope_seed, seed_data):
    ids = await statement_fixture(migrator_session, scope_seed, 'lease')
    ids['user_b'] = seed_data['user_b_admin_id']
    # A member of another organization asking for this organization's leases reads nothing of it.
    answer, _ = await batch(ids, [ids['lease']], scope=ids['scope'], user='user_b', org=seed_data['org_b_id'])
    assert answer == {}


# ---------------------------------------------------------------------------
# The guard of the class (#805): a lease amount computed from the payments a scope shows only is a defect.
# ---------------------------------------------------------------------------
PAYMENT_READERS = {'list_for_lease', 'derived_for_nk_for_lease', '_booked_active'}
OTHER_SCOPES = {'list_outside_scope_for_lease', 'list_outside_scope_for_leases'}
# Where a read of the payments a scope shows is right: (module, function) -> why.
SCOPE_VISIBLE_ON_PURPOSE = {
    ('payment_service.py', 'deposits'): 'a deposit (KAUTION) is held per lease and never belongs to its debt',
    ('dunning_batch_service.py', 'preview'): 'the source evidence a batch hashes, not an amount; the amounts come from the statement',
}


def scope_visible_lease_readers(source: str, module: str) -> list[str]:
    """Functions of `source` that read a lease's payments without also asking for those of other scopes."""
    import ast
    tree = ast.parse(source)
    found = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        # A function counts the calls of its whole body, nested functions included.
        calls = [node for statement in function.body for node in ast.walk(statement)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
        names = {call.func.attr for call in calls if 'rent_change' not in ast.unparse(call.func.value).lower()
                 and 'history' not in ast.unparse(call.func.value).lower() and 'LeaseRentChange' not in ast.unparse(call.func.value)}
        if names & PAYMENT_READERS and not names & OTHER_SCOPES and (module, function.name) not in SCOPE_VISIBLE_ON_PURPOSE:
            found.append(function.name)
    return found


async def test_the_guard_flags_a_function_that_reads_only_the_payments_a_scope_shows():
    reading = "async def total(self, lease):\n    rows = await self._repo.derived_for_nk_for_lease(lease)\n    return sum(r.amount for r in rows)\n"
    counting = ("async def total(self, lease):\n    rows = await self._repo.derived_for_nk_for_lease(lease)\n"
                "    rows += await self._repo.list_outside_scope_for_lease(lease, [r.id for r in rows])\n    return sum(r.amount for r in rows)\n")
    history = "async def changes(self, lease):\n    return await LeaseRentChangeRepository(self.session, self.org).list_for_lease(lease)\n"
    assert scope_visible_lease_readers(reading, 'x.py') == ['total']
    assert scope_visible_lease_readers(counting, 'x.py') == []
    assert scope_visible_lease_readers(history, 'x.py') == []
    assert scope_visible_lease_readers(reading.replace('total', 'deposits'), 'payment_service.py') == []


async def test_every_lease_amount_of_the_services_counts_the_payments_of_every_scope():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / 'app'
    offenders = {}
    for path in sorted((root / 'services').glob('*.py')) + sorted((root / 'api').glob('*.py')):
        found = scope_visible_lease_readers(path.read_text(), path.name)
        if found:
            offenders[path.name] = found
    # A new reader of a lease's payments goes through `list_outside_scope_for_lease(s)` like the statement, the
    # Nebenkosten credit and the dashboard, or is named in SCOPE_VISIBLE_ON_PURPOSE with its reason.
    assert offenders == {}
