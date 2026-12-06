"""The guards behind deleting a tenant statement draft pass for that deletion only (#556, revision 0224).

Deleting a draft removes its working data: the confirmation of the data basis, the computation receipts and
attestations, the assignment to an Abrechnungskreis and the computed lines. Nothing else may take that data away:
not a direct DELETE, not the same DELETE for a draft that stays, not for a finalized statement.
"""
import importlib
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import MIGRATOR_SYNC_URL
from tests.migration_rehearsal import lock_for_rehearsal
from tests.test_settlement_draft_discard import (
    ADVANCES, bind_to_circle, counts, evidence, finalized, frozen, prepared_draft)
from tests.test_m3_settlement import _extras_for_exit, _seed_m3
from tests.test_property_source_enforcement import synthetic_enforcement
from tests.financial_coverage_helpers import attest_fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture
def m3_seed(seed_data):
    return _seed_m3(seed_data)


async def in_the_organization(session, seed):
    """The session's role (the application's or the owner's), in the organization of the seed and as its administrator."""
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                          {'org': str(seed['org_a_id']), 'actor': str(seed['user_a_admin_id'])})
    return session


async def refused(session, statement, run):
    """The SQLSTATE and constraint of the refusal; the statement runs in a savepoint so that the session lives on."""
    with pytest.raises(DBAPIError) as error:
        async with session.begin_nested():
            await session.execute(text(statement), {'run': uuid.UUID(run)})
    return error.value.orig.sqlstate, getattr(error.value.orig.__cause__, 'constraint_name', None)


DELETES = {
    'coverage_declaration': 'DELETE FROM coverage_declaration WHERE settlement_run_id=:run',
    'financial_computation_receipt': 'DELETE FROM financial_computation_receipt WHERE settlement_run_id=:run',
    'financial_computation_attestation':
        "DELETE FROM financial_computation_attestation WHERE subject_kind='settlement_run' AND subject_id=:run",
    'accounting_scope_binding': 'DELETE FROM accounting_scope_binding WHERE settlement_run_id=:run',
}


@pytest.mark.parametrize('role', ['runtime', 'migrator', 'migrator with the marker set by hand'])
@pytest.mark.parametrize('table', list(DELETES))
async def test_a_direct_delete_of_the_evidence_of_a_draft_that_stays_is_refused(
        client_a_admin, migrator_session, app_rw_session, m3_seed, table, role):
    run = await prepared_draft(client_a_admin, m3_seed, 'calculated')
    await bind_to_circle(m3_seed, run)
    before = (await frozen(migrator_session, run), await evidence(migrator_session, run))
    assert min(before[1][:4]) >= 1, 'the draft has every kind of evidence to refuse'
    session = await in_the_organization(migrator_session if role != 'runtime' else app_rw_session, m3_seed)
    if role.startswith('migrator with'):
        # The marker alone is nothing: the rows go only from inside the deletion of the run, one trigger level down.
        await session.execute(text("SELECT set_config('app.discarding_settlement_run',:run,true)"), {'run': run})
    sqlstate, constraint = await refused(session, DELETES[table], run)
    # The runtime role has no DELETE privilege on these tables; the owner meets the guard (or, for the
    # declaration, the foreign key of the receipt that names it).
    assert sqlstate == {'runtime': '42501'}.get(role, '23514' if table != 'coverage_declaration' else '23503'), (sqlstate, constraint)
    assert (await frozen(migrator_session, run), await evidence(migrator_session, run)) == before


@pytest.mark.parametrize('role', ['runtime', 'migrator'])
@pytest.mark.parametrize('table', [*DELETES, 'settlement_line', 'settlement_run'])
async def test_nothing_of_a_finalized_statement_can_be_deleted(
        client_a_admin, migrator_session, app_rw_session, m3_seed, table, role):
    run = await finalized(client_a_admin, m3_seed)
    await bind_to_circle(m3_seed, run)
    statement = DELETES.get(table, f"DELETE FROM {table} WHERE {'id' if table == 'settlement_run' else 'settlement_run_id'}=:run")
    before = (await frozen(migrator_session, run), await evidence(migrator_session, run))
    assert min(before[1][:2]) >= 1 and before[1][3] >= 1 and before[1][4] >= 1
    session = await in_the_organization(migrator_session if role == 'migrator' else app_rw_session, m3_seed)
    sqlstate, _ = await refused(session, statement, run)
    assert sqlstate in {'42501', '23514', '23503', 'P0001'}, sqlstate
    assert (await frozen(migrator_session, run), await evidence(migrator_session, run)) == before


@pytest.mark.parametrize('role', ['runtime', 'migrator'])
async def test_the_draft_of_a_correction_cannot_be_deleted_by_the_database_and_keeps_its_data(
        client_a_admin, migrator_session, app_rw_session, m3_seed, role):
    api = client_a_admin
    original = await finalized(api, m3_seed)
    correction = (await api.post(f'/api/settlements/{original}/correction')).json()['id']
    await attest_fixture(api, 'settlement', correction, ADVANCES)
    assert (await api.post(f'/api/settlements/{correction}/compute', json=_extras_for_exit(m3_seed))).status_code == 200
    before = [await frozen(migrator_session, each) for each in (original, correction)]
    session = await in_the_organization(migrator_session if role == 'migrator' else app_rw_session, m3_seed)
    sqlstate, constraint = await refused(session, 'DELETE FROM settlement_run WHERE id=:run', correction)
    assert (sqlstate, constraint) == ('23514', 'settlement_delete_correction')
    assert [await frozen(migrator_session, each) for each in (original, correction)] == before
    assert before[1]['coverage'] and before[1]['receipts'] and before[1]['lines']
    assert (await api.get(f'/api/settlements/{original}')).json()['superseded_by_id'] == correction


async def test_deleting_a_draft_through_the_database_removes_its_data_and_nothing_of_a_neighbour(
        client_a_admin, migrator_session, app_rw_session, m3_seed):
    """The rule lives in the database: the same deletion without the application's help (which deletes the lines first)."""
    api = client_a_admin
    gone = await prepared_draft(api, m3_seed, 'calculated', 'lease_a')
    stays = await prepared_draft(api, m3_seed, 'calculated', 'lease_b')
    done = await finalized(api, m3_seed, 'lease_c')
    await bind_to_circle(m3_seed, gone, 'Circle one')
    await bind_to_circle(m3_seed, stays, 'Circle two')
    before = [await frozen(migrator_session, each) for each in (stays, done)]
    session = await in_the_organization(app_rw_session, m3_seed)
    with pytest.raises(DBAPIError) as lines_remain:  # the foreign key of the computed lines still refuses a run that has some
        async with session.begin_nested():
            await session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(gone)})
    assert lines_remain.value.orig.sqlstate == '23503'
    async with session.begin_nested():
        await session.execute(text('DELETE FROM settlement_line WHERE settlement_run_id=:run'), {'run': uuid.UUID(gone)})
        deleted = await session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(gone)})
    assert deleted.rowcount == 1
    # The marker that lets the rows go names one run and is cleared again: it does not carry over to the next deletion.
    assert (await session.execute(text("SELECT current_setting('app.discarding_settlement_run',true)"))).scalar() in (None, '')
    await app_rw_session.commit()
    assert (await counts(migrator_session, gone))[:2] == (0, 0)
    assert await evidence(migrator_session, gone) == (0, 0, 0, 0, 0)
    assert [await frozen(migrator_session, each) for each in (stays, done)] == before


@pytest.mark.parametrize('state', ['confirmed', 'calculated'])
async def test_in_a_strict_organization_a_member_without_the_property_sources_is_told_so(
        client_a_admin, migrator_session, app_rw_session, m3_seed, state):
    """The guards of the data basis and of a result ask for the complete source authority: a reason, not SQLSTATE 42501."""
    run = await prepared_draft(client_a_admin, m3_seed, state)
    await bind_to_circle(m3_seed, run)
    before = (await frozen(migrator_session, run), await evidence(migrator_session, run))
    async with synthetic_enforcement(m3_seed):
        session = await in_the_organization(app_rw_session, m3_seed)
        try:
            reason = await session.scalar(text('SELECT tenant_draft_delete_reason(:org,:run)'),
                                          {'org': m3_seed['org_a_id'], 'run': uuid.UUID(run)})
            assert reason == 'SETTLEMENT_DELETE_SOURCE_ACCESS_REQUIRED'
            if state == 'confirmed':
                assert await refused(session, 'DELETE FROM settlement_run WHERE id=:run', run) == (
                    '23514', 'settlement_delete_source_access_required')
            else:  # row security hides a calculated result from such a member: the delete finds nothing
                deleted = await session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(run)})
                assert deleted.rowcount == 0
        finally:
            # Its transaction holds a lock on the strict-mode table, which leaving the mode has to truncate.
            await app_rw_session.rollback()
    assert (await frozen(migrator_session, run), await evidence(migrator_session, run)) == before


# Every table with a foreign key to the statement table, and what the deletion of a draft does with it. A table that is
# added without a decision here fails this test: the author has to say whether its rows go with the draft or stay.
REMOVED_WITH_THE_DRAFT = {'settlement_line', 'coverage_declaration', 'accounting_scope_binding', 'financial_computation_receipt'}
KEPT_AND_REFUSING = {
    'settlement_run',                 # the pointer of a replaced statement: the draft of a correction run stays
    'payment',                        # a payment that names the draft is its own record
    'allocation_correction_impact',   # the receipt of an allocation correction keeps what it affected
    'reserve_ledger_entry',           # WEG statements only; the foreign key refuses
    'settlement_run_resolution',      # WEG statements only; the foreign key refuses
}
# The same question one level down: what refers to a table whose rows go with the draft.
BELOW_REMOVED = {
    'financial_computation_receipt',     # refers to its declaration; removed before it
    'allocation_correction_completion',  # refers to a receipt, but only of a run with an impact, which stays
    'scope_payment_reconciliation_item',  # refers to the binding of a payment, never of a statement
    'accounting_scope_binding',          # refers to the binding of a bank account, never of a statement
}


async def test_every_table_that_refers_to_a_statement_is_removed_with_a_draft_or_consciously_kept(migrator_session):
    referring = (await migrator_session.execute(text("""SELECT DISTINCT c.conrelid::regclass::text FROM pg_constraint c
        WHERE c.contype='f' AND c.confrelid='public.settlement_run'::regclass"""))).scalars().all()
    assert set(referring) == REMOVED_WITH_THE_DRAFT | KEPT_AND_REFUSING, (
        'a table refers to settlement_run that the deletion of a draft neither removes nor consciously keeps')
    below = (await migrator_session.execute(text("""SELECT DISTINCT c.conrelid::regclass::text FROM pg_constraint c
        WHERE c.contype='f' AND c.confrelid IN ('public.coverage_declaration'::regclass,
          'public.financial_computation_receipt'::regclass, 'public.accounting_scope_binding'::regclass,
          'public.settlement_line'::regclass, 'public.financial_computation_attestation'::regclass)"""))).scalars().all()
    assert set(below) == BELOW_REMOVED, 'a table refers to data that goes with a draft: decide what happens to its rows'


async def test_the_revision_restores_the_guard_bodies_on_downgrade_and_installs_them_again():
    migration = importlib.import_module('migrations.versions.0224_discard_tenant_statement_draft')
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    signatures = ['guard_weg_draft_delete()', 'protect_scope_evidence()']
    created = ['tenant_draft_delete_reason(public.settlement_run)', 'tenant_draft_delete_reason(uuid,uuid)',
               'tenant_draft_discarding(text,jsonb)']
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            lock_for_rehearsal(db)

            def bodies():
                return {name: db.scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'), {'name': name})
                        for name in signatures}

            def installed():
                return [db.scalar(text('SELECT to_regprocedure(:name) IS NOT NULL'), {'name': name}) for name in created]
            current = bodies()
            assert installed() == [True, True, True]
            assert migration.GUARD_AFTER in current['guard_weg_draft_delete()'] and migration.EVIDENCE_AFTER in current['protect_scope_evidence()']
            point = db.begin_nested()
            try:
                migration.downgrade()
                older = bodies()
                assert installed() == [False, False, False]
                # The old bodies are back exactly: every text of the revision is gone, nothing else changed.
                assert migration.GUARD_AFTER not in older['guard_weg_draft_delete()']
                assert migration.EVIDENCE_AFTER not in older['protect_scope_evidence()']
                assert older['guard_weg_draft_delete()'].replace(migration.GUARD_BEFORE, migration.GUARD_AFTER) == current['guard_weg_draft_delete()']
                assert older['protect_scope_evidence()'].replace(migration.EVIDENCE_BEFORE, migration.EVIDENCE_AFTER) == current['protect_scope_evidence()']
                migration.upgrade()
                assert bodies() == current and installed() == [True, True, True]
            finally:
                point.rollback()
    finally:
        engine.dispose()
