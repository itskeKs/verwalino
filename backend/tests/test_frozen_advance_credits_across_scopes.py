"""A statement's advance credit reconciles with what the lease's finalized statements froze in every scope (#805, 0216).

Since #805 a Nebenkosten statement credits the advances of the lease whichever accounting scope's account received them.
Two statements of one lease in two scopes therefore share each advance, and the credit of a statement is right only
against what the other froze. Row security shows a session the runs of the selected scope only: the statements below
are bound to the second scope while the statement under test is prepared in the first, and the amounts are derived by
hand in the comments. `freeze_statement` inserts the finalized statement as `finalize` leaves it, with the keys of
`SettlementService._snapshot_with_meter_sources` the credit reads.
"""
import importlib
import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.conftest import APP_RW_URL, MIGRATOR_SYNC_URL, MIGRATOR_URL
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_scoped_account_statements import add_payments, advance_fixture, client, mutate, prepared_scopes

pytestmark = pytest.mark.asyncio

NK, HK = 'NK_VORAUSZAHLUNG', 'HK_VORAUSZAHLUNG'
SIGNATURE = 'lease_frozen_advance_credits(uuid,uuid[],character varying,date,date)'
COLUMNS = ('lease_id', 'window_start', 'window_end', 'credits', 'legacy_lease_end', 'legacy_total')


async def freeze_statement(ids, scope, start, end, credits, *, kind=NK, status='finalized', superseded=False,
                           source='DERIVED', lease='lease', breakdown=True, lease_end='2025-06-30',
                           has_finalized_at=True, payload=None, engine_version='m3.9.0', heating_credits=None):
    """A tenant statement of the lease bound to `scope`, finalized and active unless said otherwise.

    `credits` maps (year, month) to the amount the statement froze. `breakdown=False` leaves it out of the snapshot,
    as the statements did before they recorded one (the lease end and the total are then all there is). The write
    guards of the table are off for the inserts, as for the payments of `add_payments`: a fixture has no approving
    actor, and the guards decide nothing this reader looks at.
    """
    prefix = 'heating_' if kind == HK else ''
    total = sum((Decimal(amount) for amount in credits.values()), Decimal('0.00'))
    inputs = {prefix + 'advance_payments_source': source,
              'lease_periods': [{'lease_agreement_id': str(ids[lease]), 'from': '2024-01-01', 'to': lease_end}]}
    if breakdown:
        inputs[prefix + 'advance_payment_credits'] = [
            {'year': year, 'month': month, 'amount': amount} for (year, month), amount in credits.items()]
    snapshot = {'run_type': 'BK_MIETER', 'period': {'start': start, 'end': end}, 'inputs': inputs,
                'result': {prefix + 'advance_payments_total': str(total)}, **(payload or {})}
    if heating_credits is not None:
        snapshot['inputs']['heating_advance_payments_source'] = 'DERIVED'
        snapshot['inputs']['heating_advance_payment_credits'] = [
            {'year': year, 'month': month, 'amount': amount} for (year, month), amount in heating_credits.items()]
        snapshot['result']['heating_advance_payments_total'] = str(sum(map(Decimal, heating_credits.values())))
    run, successor = uuid.uuid4(), uuid.uuid4()
    params = {**ids, 'start': date.fromisoformat(start), 'end': date.fromisoformat(end),
              'sphere': ids[scope] if scope is not None else None,
              'lease_id': ids[lease], 'unit_id': ids['unit' if lease == 'lease' else 'excluded_unit'],
              'payload': json.dumps(snapshot), 'digest': 'a' * 64, 'nk_source': source if kind == NK else 'MANUAL',
              'hk_source': 'DERIVED' if heating_credits is not None else source if kind == HK else 'MANUAL',
              'version': engine_version}

    async def insert(connection, identifier, state):
        finalized = state == 'finalized'
        finalized_values = f",:digest,{'now()' if has_finalized_at else 'NULL'},:clerk" if finalized else ''
        await connection.execute(text(f"""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,
            unit_id,lease_agreement_id,tenant_profile_id,status,engine_version,advance_payments_source,heating_advance_payments_source,
            snapshot_payload{',snapshot_sha256,finalized_at,finalized_by' if finalized else ''})
            VALUES (:id,:org,:property,'BK_MIETER',:start,:end,:unit_id,:lease_id,:profile,:state,:version,:nk_source,:hk_source,
            CAST(:payload AS jsonb){finalized_values})"""), {**params, 'id': identifier, 'state': state})
        if scope is not None:
            await connection.execute(text("""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,settlement_run_id,origin,reason,reviewed_by)
                VALUES (:org,:property,:sphere,:id,'REVIEWED','Statement fixture',:actor)"""), {**params, 'id': identifier})

    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text('ALTER TABLE settlement_run DISABLE TRIGGER USER'))
            if superseded:
                await insert(connection, successor, 'draft')
            await insert(connection, run, status)
            if superseded:
                await connection.execute(text('UPDATE settlement_run SET superseded_by_id=:successor WHERE id=:run'),
                                         {'successor': successor, 'run': run})
            await connection.execute(text('ALTER TABLE settlement_run ENABLE TRIGGER USER'))
    finally:
        await engine.dispose()
    return run


async def derive(api, ids, key, start, end, *, year=2025):
    """The draft statement of the lease in the scope named by `key` with its advances derived: (run id, response body)."""
    created = await api.post('/api/settlements', json={'property_id': str(ids['property']), 'lease_agreement_id': str(ids['lease']),
                                                       'period_start': start, 'period_end': end, 'accounting_scope_id': str(ids[key])})
    assert created.status_code == 201, created.text
    run = created.json()['id']
    derived = await api.patch(f'/api/settlements/{run}/advance-payments-derived', params={'period_year': year})
    assert derived.status_code == 200, derived.text
    return run, derived.json()


async def credit(api, ids, key, start, end, kind=NK):
    """What the draft statement of the lease credits of one advance type."""
    _, body = await derive(api, ids, key, start, end)
    return Decimal(body['heating_advance_payments_total' if kind == HK else 'advance_payments_total'])


async def advance_world(session, seed, kind):
    """Twelve advances of 100.00 for 2025 on the first scope's account, of the type under test."""
    ids = await advance_fixture(session, seed, elsewhere=())
    if kind == HK:
        await add_payments(ids, *({'amount': '100.00', 'type': HK, 'month': month, 'value_date': date(2025, month, 1),
                                   'bank': ids['bank'], 'scope': ids['scope']} for month in range(1, 13)))
    return ids


# ---------------------------------------------------------------------------
# (1) A refund after the other scope's statement froze its months.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('frozen_in', ['second_scope', 'scope'])  # the other scope, then the same scope as the control
@pytest.mark.parametrize('kind', [NK, HK])
async def test_a_refund_after_another_scope_froze_its_months_is_taken_from_the_statement_that_follows(
        migrator_session, scope_seed, kind, frozen_in):
    ids = await advance_world(migrator_session, scope_seed, kind)
    # July to December froze 6 x 100.00 = 600.00; 40.00 of July's advance was paid back afterwards.
    await freeze_statement(ids, frozen_in, '2025-07-01', '2025-12-31', {(2025, month): '100.00' for month in range(7, 13)}, kind=kind)
    await add_payments(ids, {'type': kind, 'amount': '40.00', 'direction': 'OUT', 'month': 7, 'bank': ids['bank'], 'scope': ids['scope']})
    async with client(ids) as api:
        # Paid net: 12 x 100.00 - 40.00 = 1.160,00, of which July to December froze 600.00, so January to June credits
        # 1.160,00 - 600,00 = 560,00: its own 6 x 100.00 and the -40.00 that July now holds against the 100.00 frozen.
        assert await credit(api, ids, 'scope', '2025-01-01', '2025-06-30', kind) == Decimal('560.00')


# ---------------------------------------------------------------------------
# (2) The lease end set after the other scope froze its months.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('frozen_in', ['second_scope', 'scope'])
async def test_a_lease_end_set_after_another_scope_froze_its_credit_never_credits_more_than_was_paid(
        migrator_session, scope_seed, frozen_in):
    ids = await prepared_scopes(migrator_session, scope_seed)
    # One advance of 1.200,00 for the year, paid into the first scope's account; July to December froze 600,00.
    await add_payments(ids, {'type': NK, 'amount': '1200.00', 'month': None, 'value_date': date(2025, 1, 1),
                             'bank': ids['bank'], 'scope': ids['scope']})
    await freeze_statement(ids, frozen_in, '2025-07-01', '2025-12-31', {(2025, None): '600.00'})
    # The lease then ends on 30.09.2025 (the column holds the first day after it). The 1.200,00 is spread over the nine
    # months it lasts: January to June would take 799,98 of it and July to December 400,02, 1.200,00 together.
    await mutate(text("UPDATE lease_agreement SET valid_to='2025-10-01' WHERE id=:lease"), ids)
    async with client(ids) as api:
        january_to_june = await credit(api, ids, 'scope', '2025-01-01', '2025-06-30')
    # What is left of 1.200,00 after the 600,00 frozen: 799,98 + (400,02 - 600,00) = 600,00. Together 1.200,00 = paid.
    assert january_to_june == Decimal('600.00')
    assert january_to_june + Decimal('600.00') <= Decimal('1200.00')


# ---------------------------------------------------------------------------
# (3) Two statements of identical bounds in two scopes (0182 allows them).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('frozen_months,expected', [
    (range(1, 13), '0.00'),   # the first froze all twelve advances: nothing is left to credit
    (range(1, 12), '100.00'),  # the first froze eleven, December's advance was booked afterwards: only that is left
])
async def test_the_second_statement_of_the_same_days_credits_only_what_the_first_did_not_freeze(
        migrator_session, scope_seed, frozen_months, expected):
    ids = await advance_world(migrator_session, scope_seed, NK)
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', {(2025, month): '100.00' for month in frozen_months})
    async with client(ids) as api:
        second = await credit(api, ids, 'scope', '2025-01-01', '2025-12-31')
    # 12 x 100.00 were paid: the first froze 100.00 for each month it names, so the second credits the rest and the two
    # statements add up to 1.200,00, the amount paid.
    assert second == Decimal(expected)
    assert 100 * len(frozen_months) + second == Decimal('1200.00')


async def test_a_statement_derived_before_the_other_froze_the_same_days_is_stale_when_it_is_confirmed(migrator_session, scope_seed):
    ids = await advance_world(migrator_session, scope_seed, NK)
    await mutate(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND user_id=:clerk AND scope_id=:scope AND revoked_at IS NULL'), ids)
    await mutate(text("INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason) VALUES (:org,:scope,:clerk,ARRAY['read','prepare','confirm'],:actor,'Confirm statements')"), ids)

    def values(total):
        return {'advance_payments_total': total, 'advance_payments_source': 'DERIVED',
                'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': 'DERIVED'}

    async def attest(api, run, total):
        return await api.post('/api/financial-input-coverage', json={
            'subject_kind': 'settlement', 'subject_id': run, 'values': values(total), 'confirmed_complete': True,
            'reason': 'Synthetic fixture: complete period records checked', 'source_document_ids': []})

    async with client(ids) as api:
        run, body = await derive(api, ids, 'scope', '2025-01-01', '2025-12-31')
        assert body['advance_payments_total'] == '1200.00'
        # The other scope freezes the same days with all twelve advances while this statement waits to be confirmed.
        await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', {(2025, month): '100.00' for month in range(1, 13)})
        stale = await attest(api, run, '1200.00')
        assert stale.status_code == 422, stale.text
        assert [blocker['code'] for blocker in stale.json()['detail']['blockers']] == ['derived_total_stale']
        # Derived again it credits what is left, nothing, and is confirmed with that.
        redone = await api.patch(f'/api/settlements/{run}/advance-payments-derived', params={'period_year': 2025})
        assert redone.status_code == 200, redone.text
        assert redone.json()['advance_payments_total'] == '0.00'
        assert (await attest(api, run, '0.00')).status_code == 201


# ---------------------------------------------------------------------------
# What reaches a statement: the function, as the runtime role.
# ---------------------------------------------------------------------------
async def frozen(ids, *, leases=None, scope=None, user='clerk', org=None, session_org=None, kind=NK,
                 start=date(2025, 1, 1), end=date(2025, 12, 31), reading=None):
    """`lease_frozen_advance_credits` as the runtime role for a member of the organization with `scope` selected.

    Returns (columns, rows) and, when `reading` names a SELECT, the answer of that statement in the same session.
    """
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true),"
                                          "set_config('app.current_scope_id',:scope,true)"),
                                     {'org': str(session_org or ids['org']), 'user': str(ids[user]), 'scope': str(scope) if scope else ''})
            answer = await connection.execute(
                text('SELECT * FROM lease_frozen_advance_credits(:org,CAST(:leases AS uuid[]),:kind,:start,:end)'),
                {'org': org or ids['org'], 'leases': leases if leases is not None else [ids['lease']], 'kind': kind,
                 'start': start, 'end': end})
            rows = (tuple(answer.keys()), [tuple(row) for row in answer])
            if reading:
                return rows, (await connection.execute(text(reading), {'lease': ids['lease']})).scalar()
            return rows
    finally:
        await engine.dispose()


async def test_a_member_without_access_to_the_other_scope_learns_only_the_credit_figures(migrator_session, scope_seed):
    ids = await prepared_scopes(migrator_session, scope_seed)
    # The clerk reads the first scope only; the second scope's statement carries data that must not leave it.
    await mutate(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND user_id=:clerk AND scope_id=:second_scope AND revoked_at IS NULL'), ids)
    secrets = {'result': {'total_cost': '4711.00', 'balance': '-815.42', 'lines': [{'label': 'Hauswart Meier'}]},
               'tenant': 'Erika Mustermann', 'cost_positions': [{'cost_entry_id': 'secret-cost'}]}
    credits = {(2025, month): '100.00' for month in range(7, 13)}
    run = await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', credits, payload={**secrets, 'result': {
        **secrets['result'], 'advance_payments_total': '600.00'}})
    (columns, rows), visible = await frozen(ids, scope=ids['scope'], reading='SELECT count(*) FROM settlement_run WHERE lease_agreement_id=:lease')
    # Row security hides the run from this session ...
    assert visible == 0
    # ... and the function answers with the period and the credit per month, nothing else of it.
    assert columns == COLUMNS
    (lease, start, end, answer, lease_end, total), = rows
    assert (lease, start, end, lease_end, total) == (ids['lease'], date(2025, 7, 1), date(2025, 12, 31), None, None)
    assert answer == [{'year': 2025, 'month': month, 'amount': '100.00', 'combined_amount': '0.00', 'unallocated_amount': '0.00'}
                      for month in range(7, 13)]
    exposed = json.dumps(rows, default=str)
    assert [needle for needle in (str(run), str(ids['second_scope']), '4711', '815.42', 'Meier', 'Mustermann', 'secret-cost')
            if needle in exposed] == []


async def test_it_answers_with_what_a_credit_is_reconciled_with_and_nothing_else(migrator_session, scope_seed):
    ids = await prepared_scopes(migrator_session, scope_seed)
    credits = {(2025, 7): '100.00', (2025, None): '5.00'}
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', credits)                       # counts
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-06-30', credits, kind=HK)              # another advance type
    await freeze_statement(ids, 'second_scope', '2026-01-01', '2026-06-30', credits)                       # another year than asked
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-03-31', credits, source='MANUAL')      # not derived
    await freeze_statement(ids, 'second_scope', '2025-04-01', '2025-04-30', credits, status='draft')       # not finalized
    await freeze_statement(ids, 'second_scope', '2025-05-01', '2025-05-31', credits, superseded=True)      # superseded by a correction
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', credits, lease='excluded_lease')  # another lease
    (_, rows) = await frozen(ids, scope=ids['second_scope'])
    assert [(start, end) for _, start, end, *_ in rows] == [(date(2025, 7, 1), date(2025, 12, 31))]
    (_, heating) = await frozen(ids, scope=ids['second_scope'], kind=HK)
    assert [(start, end) for _, start, end, *_ in heating] == [(date(2025, 1, 1), date(2025, 6, 30))]
    # A statement without a recorded breakdown answers with the lease end and the total it froze.
    await freeze_statement(ids, 'scope', '2025-01-01', '2025-06-30', {(2025, 3): '123.45'}, breakdown=False)
    (_, rows) = await frozen(ids, scope=ids['second_scope'])
    assert [row for row in rows if row[1] == date(2025, 1, 1)] == [
        (ids['lease'], date(2025, 1, 1), date(2025, 6, 30), None, date(2025, 6, 30), Decimal('123.45'))]
    # Statements of the same bounds in several scopes are all answered, one row each.
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-06-30', {(2025, 3): '1.00'}, kind=HK)
    await freeze_statement(ids, 'scope', '2025-01-01', '2025-06-30', {(2025, 3): '2.00'}, kind=HK)
    (_, heating) = await frozen(ids, scope=ids['second_scope'], kind=HK)
    assert [(start, end) for _, start, end, *_ in heating] == [(date(2025, 1, 1), date(2025, 6, 30))] * 3


async def test_it_answers_nothing_to_a_caller_the_statement_does_not_admit(migrator_session, scope_seed, seed_data):
    ids = await prepared_scopes(migrator_session, scope_seed)
    credits = {(2025, month): '100.00' for month in range(7, 13)}
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', credits)
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', credits, lease='excluded_lease')
    # Where the statement is admitted there is an answer: the second scope covers the whole property, the first one
    # only the lease of its unit.
    assert len((await frozen(ids, scope=ids['scope']))[1]) == 1
    assert len((await frozen(ids, scope=ids['second_scope'], leases=[ids['excluded_lease']]))[1]) == 1
    ids['user_b'] = seed_data['user_b_admin_id']
    for name, arguments in {
        'a lease outside the selected scope': {'scope': ids['scope'], 'leases': [ids['excluded_lease']]},
        'an unknown id': {'scope': ids['scope'], 'leases': [uuid.uuid4()]},
        'no lease': {'scope': ids['scope'], 'leases': []},
        'another organization named by the caller': {'scope': ids['scope'], 'org': seed_data['org_b_id']},
        'a member without a grant for the scope': {'scope': ids['scope'], 'user': 'actor'},
        'no scope while the property is classified': {},
        'an advance type that has no credit': {'scope': ids['scope'], 'kind': 'KALTMIETE'},
        'no period': {'scope': ids['scope'], 'start': None},
        # The organization of another member: its leases are the only ones it can name, and ours are not among them.
        'a member of another organization asking for this lease': {
            'scope': ids['scope'], 'user': 'user_b', 'session_org': seed_data['org_b_id'], 'org': seed_data['org_b_id']},
        'a member of another organization naming this organization': {
            'scope': ids['scope'], 'user': 'user_b', 'session_org': seed_data['org_b_id']},
    }.items():
        assert (await frozen(ids, **arguments))[1] == [], name
    # The grant is checked live: revoked, the scope answers nothing.
    await mutate(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND scope_id=:scope AND user_id=:clerk AND revoked_at IS NULL'), ids)
    assert (await frozen(ids, scope=ids['scope']))[1] == []


async def test_it_has_definer_rights_a_fixed_search_path_and_executes_for_the_runtime_role_only(migrator_session):
    row = (await migrator_session.execute(text("""SELECT p.prosecdef, p.provolatile::text, p.proconfig, l.lanname, p.proretset,
        pg_get_userbyid(p.proowner), (SELECT array_agg(CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END ORDER BY a.grantee)
          FROM aclexplode(p.proacl) a WHERE a.privilege_type='EXECUTE')
        FROM pg_proc p JOIN pg_language l ON l.oid=p.prolang WHERE p.oid=CAST(:signature AS regprocedure)"""), {'signature': SIGNATURE})).one()
    assert tuple(row[:5]) == (True, 'v', ['search_path=pg_catalog, pg_temp', 'row_security=off'], 'plpgsql', True)
    assert sorted(row[6]) == sorted([row[5], 'app_rw']), row
    assert await migrator_session.scalar(text("SELECT has_function_privilege('app_rw',CAST(:signature AS regprocedure),'EXECUTE')"), {'signature': SIGNATURE})
    assert not await migrator_session.scalar(text("SELECT has_function_privilege('public',CAST(:signature AS regprocedure),'EXECUTE')"), {'signature': SIGNATURE})


def test_0216_adds_and_drops_only_the_function():
    migration = importlib.import_module('migrations.versions.0216_lease_frozen_advance_credits')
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
# One reader: the statement asks the function once, and no other code reads the frozen credits.
# ---------------------------------------------------------------------------
async def test_the_credit_reads_the_frozen_statements_once_through_the_function(migrator_session, scope_seed):
    from app.services.payment_service import PaymentService

    ids = await advance_world(migrator_session, scope_seed, NK)
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', {(2025, month): '100.00' for month in range(7, 13)})
    statements = []

    def record(connection, cursor, statement, *rest):
        statements.append(statement)

    engine = create_async_engine(APP_RW_URL)
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true),"
                                       "set_config('app.current_scope_id',:scope,true)"),
                                  {'org': str(ids['org']), 'user': str(ids['clerk']), 'scope': str(ids['scope'])})
            event.listen(Engine, 'before_cursor_execute', record)
            try:
                credits, _ = await PaymentService(session, ids['org'], ids['clerk']).nk_advance_credits_for_period(
                    ids['lease'], date(2025, 1, 1), date(2025, 6, 30))
            finally:
                event.remove(Engine, 'before_cursor_execute', record)
    finally:
        await engine.dispose()
    # Six months of 100.00 of its own; July to December froze exactly their share, so nothing is added or taken.
    assert sum(c.amount for c in credits) == Decimal('600.00')
    assert sum('lease_frozen_advance_credits' in statement for statement in statements) == 1
    assert not [statement for statement in statements if 'snapshot_payload' in statement and 'lease_frozen_advance_credits' not in statement]


async def test_no_other_code_reads_the_frozen_advance_credits_of_the_snapshots():
    import pathlib
    app = pathlib.Path(__file__).resolve().parents[1] / 'app'
    readers = sorted(str(path.relative_to(app)) for path in app.rglob('*.py') if 'advance_payment_credits' in path.read_text())
    # Only the statement that writes the breakdown into its snapshot names it; reading what the statements of the lease
    # froze goes through `lease_frozen_advance_credits`, which sees every scope. A second reader of the visible runs would
    # reconcile a credit with the scope's own statements only.
    assert readers == ['services/settlement_service.py']
