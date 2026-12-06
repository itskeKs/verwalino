"""The guards behind deleting a WEG correction draft pass for that deletion only (#1116, revision 0225).

Deleting a correction draft removes its working data (the confirmation of the data basis, the computation receipts and
attestations, the assignment to an Abrechnungskreis and the computed lines) and clears the pointer of the finalized statement
it corrects. It uses the mechanism of revision 0224 for tenant statement drafts: the delete trigger of `settlement_run`
removes the rows itself, one trigger level down, for the run named by the transaction-local marker. Nothing else may take
that data away: not a direct DELETE, not the same DELETE for a run that stays, not for a finalized statement.
"""
import importlib
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import MIGRATOR_SYNC_URL
from tests.migration_rehearsal import lock_for_rehearsal
from tests.test_settlement_draft_discard_guards import DELETES, in_the_organization, refused
from tests.test_weg_correction_draft_deletion import (
    REPORT, WEG, calculate, circle, finalized_original, frozen, ledger_entry, pointer, working_data)
from tests.test_weg_standing_statement import correction

pytestmark = pytest.mark.asyncio

REVISION = 'migrations.versions.0225_discard_weg_correction_draft'
SIGNATURES = ['weg_draft_delete_reason(public.settlement_run)', 'guard_weg_draft_delete()', 'tenant_draft_discarding(text,jsonb)']
GONE = (0, 0, 0, 0, 0, 0)


async def correction_draft(api, seed, *, state='calculated', kind=WEG, scoped=False):
    """A finalized statement of 2025 and its correction draft, created or calculated.

    With `scoped` the original is assigned to a circle and the application assigns the correction draft to it; a draft in a
    circle is not calculated here (its sources would have to be classified first), so its working data is that assignment.
    """
    assert not (scoped and state == 'calculated')
    w, original = await finalized_original(api, seed, kind)
    if scoped:
        await circle(seed, w, original, whole=True, capabilities=['read', 'prepare', 'approve'])
    draft = await correction(api, original)
    if state == 'calculated':
        await calculate(api, w, kind, draft)
    return w, original, draft


# ---------------------------------------------------------------------------
# What the rule says, asked of the database
# ---------------------------------------------------------------------------
async def reason(session, seed, run):
    await in_the_organization(session, seed)
    return await session.scalar(text('SELECT weg_draft_delete_reason(:org,:run)'), {'org': seed['org_a_id'], 'run': uuid.UUID(run)})


@pytest.mark.parametrize('kind', [WEG, REPORT])
async def test_the_rule_of_the_database_lets_a_correction_draft_pass_with_its_working_data(
        client_a_admin, app_rw_session, migrator_session, seed_data, kind):
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data, kind=kind)
    data = await working_data(migrator_session, draft)
    assert data[1] and data[2] and data[3] and data[4], 'the draft has lines, a confirmation, receipts and attestations'
    assert await reason(app_rw_session, seed_data, draft) is None
    # The finalized original names it: it is not a draft, and nothing about it changes.
    assert await reason(app_rw_session, seed_data, original) == 'SETTLEMENT_DELETE_NOT_DRAFT'


async def test_a_run_that_something_other_than_a_finalized_statement_of_its_kind_names_is_no_correction_draft(
        client_a_admin, app_rw_session, migrator_session, seed_data):
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data, state='confirmed')
    report_original = (await finalized_original(api, seed_data, REPORT))[1]
    # A finalized Vermögensbericht that names a Jahresabrechnung draft as its successor: another kind, so no correction.
    await migrator_session.execute(text('UPDATE settlement_run SET superseded_by_id=NULL WHERE id=:run'), {'run': uuid.UUID(original)})
    await migrator_session.execute(text('UPDATE settlement_run SET superseded_by_id=:draft WHERE id=:run'),
                                   {'draft': uuid.UUID(draft), 'run': uuid.UUID(report_original)})
    await migrator_session.commit()
    assert await reason(app_rw_session, seed_data, draft) == 'SETTLEMENT_DELETE_NOT_DRAFT'


# ---------------------------------------------------------------------------
# Evidence of a run that is not the draft being deleted cannot be deleted
# ---------------------------------------------------------------------------
EVIDENCE = {name: statement for name, statement in DELETES.items() if name != 'accounting_scope_binding'}
ROLES = ['runtime', 'migrator', 'migrator with the marker set by hand', 'runtime with the marker set by hand']


async def refuse_direct_delete(api, migrator_session, app_rw_session, seed_data, statement, role, target, *, scoped):
    w, original, draft = await correction_draft(api, seed_data, state='created' if scoped else 'calculated', scoped=scoped)
    run = original if target == 'original' else draft
    before = (await frozen(migrator_session, original), await working_data(migrator_session, draft))
    session = await in_the_organization(migrator_session if role.startswith('migrator') else app_rw_session, seed_data)
    if 'marker' in role:
        # The marker alone is nothing: the rows go only from inside the deletion of the run, one trigger level down.
        await session.execute(text("SELECT set_config('app.discarding_settlement_run',:run,true)"), {'run': run})
    sqlstate, constraint = await refused(session, statement, run)
    assert sqlstate in {'42501', '23514', '23503'}, (sqlstate, constraint)
    assert (await frozen(migrator_session, original), await working_data(migrator_session, draft)) == before
    return before


@pytest.mark.parametrize('role', ROLES)
@pytest.mark.parametrize('table', list(EVIDENCE))
@pytest.mark.parametrize('target', ['original', 'draft that stays'])
async def test_a_direct_delete_of_evidence_is_refused_for_the_original_and_for_a_correction_draft_that_stays(
        client_a_admin, migrator_session, app_rw_session, seed_data, table, role, target):
    before = await refuse_direct_delete(client_a_admin, migrator_session, app_rw_session, seed_data, EVIDENCE[table], role, target,
                                        scoped=False)
    assert min(before[0]['coverage'], before[0]['receipts'], before[0]['attestations']) >= 1
    assert min(before[1][2:5]) >= 1, 'the draft has evidence to refuse'


@pytest.mark.parametrize('role', ROLES)
@pytest.mark.parametrize('target', ['original', 'draft that stays'])
async def test_a_direct_delete_of_the_assignment_to_an_abrechnungskreis_is_refused_for_the_original_and_a_draft_that_stays(
        client_a_admin, migrator_session, app_rw_session, seed_data, role, target):
    before = await refuse_direct_delete(client_a_admin, migrator_session, app_rw_session, seed_data,
                                        DELETES['accounting_scope_binding'], role, target, scoped=True)
    assert before[0]['bindings'] == 1 and before[1][5] == 1


@pytest.mark.parametrize('role', ['runtime', 'migrator'])
async def test_nothing_of_a_finalized_statement_can_be_deleted_in_one_statement_with_a_deletable_correction_draft(
        client_a_admin, migrator_session, app_rw_session, seed_data, role):
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data, state='created', scoped=True)
    before = (await frozen(migrator_session, original), await working_data(migrator_session, draft))
    session = await in_the_organization(migrator_session if role == 'migrator' else app_rw_session, seed_data)
    for table in ('financial_computation_receipt', 'accounting_scope_binding'):
        statement = f"""WITH gone AS (DELETE FROM settlement_run WHERE id=:draft RETURNING id)
            DELETE FROM {table} WHERE settlement_run_id=:run"""
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(text(statement), {'draft': uuid.UUID(draft), 'run': uuid.UUID(original)})
    assert (await frozen(migrator_session, original), await working_data(migrator_session, draft)) == before


# ---------------------------------------------------------------------------
# The deletion through the database alone
# ---------------------------------------------------------------------------
async def test_deleting_a_correction_draft_through_the_database_removes_its_data_and_clears_the_pointer(
        client_a_admin, migrator_session, app_rw_session, seed_data):
    """The rule lives in the database: the same deletion without the application's help (which deletes the lines first)."""
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data)
    other_w, other_original, other_draft = await correction_draft(api, seed_data)
    before = (await frozen(migrator_session, original), await frozen(migrator_session, other_draft),
              await frozen(migrator_session, other_original))
    session = await in_the_organization(app_rw_session, seed_data)
    async with session.begin_nested():
        await session.execute(text('DELETE FROM settlement_line WHERE settlement_run_id=:run'), {'run': uuid.UUID(draft)})
        deleted = await session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(draft)})
    assert deleted.rowcount == 1
    # The marker that lets the rows go names one run and is cleared again: it does not carry over to the next deletion.
    assert (await session.execute(text("SELECT current_setting('app.discarding_settlement_run',true)"))).scalar() in (None, '')
    await app_rw_session.commit()
    assert await working_data(migrator_session, draft) == GONE
    assert await pointer(migrator_session, original) is None
    after = (await frozen(migrator_session, original), await frozen(migrator_session, other_draft),
             await frozen(migrator_session, other_original))
    assert after[0] == {**before[0], 'run': {**before[0]['run'], 'superseded_by_id': None}}
    assert after[1:] == before[1:], 'the other chain is untouched'


async def test_deleting_a_correction_draft_through_the_database_removes_its_assignment_and_nothing_of_the_original(
        client_a_admin, migrator_session, app_rw_session, seed_data):
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data, state='created', scoped=True)
    before = await frozen(migrator_session, original)
    assert before['bindings'] == 1 and (await working_data(migrator_session, draft))[5] == 1
    session = await in_the_organization(app_rw_session, seed_data)
    async with session.begin_nested():
        deleted = await session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(draft)})
    assert deleted.rowcount == 1
    await app_rw_session.commit()
    assert await working_data(migrator_session, draft) == GONE
    assert await frozen(migrator_session, original) == {**before, 'run': {**before['run'], 'superseded_by_id': None}}


@pytest.mark.parametrize('role', ['runtime', 'migrator'])
async def test_the_database_refuses_a_correction_draft_that_has_ledger_entries_or_a_payment(
        client_a_admin, migrator_session, app_rw_session, seed_data, role):
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data, state='confirmed')
    await ledger_entry(seed_data, w, draft)
    before = (await working_data(migrator_session, draft), await pointer(migrator_session, original))
    session = await in_the_organization(migrator_session if role == 'migrator' else app_rw_session, seed_data)
    assert await refused(session, 'DELETE FROM settlement_run WHERE id=:run', draft) == ('23514', 'settlement_delete_has_ledger')
    assert (await working_data(migrator_session, draft), await pointer(migrator_session, original)) == before


async def test_a_finalized_correction_is_refused_by_the_database(client_a_admin, migrator_session, app_rw_session, seed_data):
    from tests.test_reserve_ledger import finalize
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    done = await correction(api, original)
    await finalize(api, {**w, 'run': done})
    before = (await frozen(migrator_session, original), await frozen(migrator_session, done))
    session = await in_the_organization(app_rw_session, seed_data)
    sqlstate, constraint = await refused(session, 'DELETE FROM settlement_run WHERE id=:run', done)
    assert (sqlstate, constraint) == ('23514', 'settlement_delete_not_draft')
    assert (await frozen(migrator_session, original), await frozen(migrator_session, done)) == before


# ---------------------------------------------------------------------------
# The retention catalog of organization erasure
# ---------------------------------------------------------------------------
async def test_the_retention_catalog_classifies_a_correction_draft_as_deletable_and_what_is_finalized_as_retained(
        client_a_admin, migrator_session, seed_data):
    api = client_a_admin
    w, original, draft = await correction_draft(api, seed_data)
    row = (await migrator_session.execute(text("SELECT disposition,retain_when FROM organization_retention_catalog() WHERE entity='settlement_run'"))).one()
    assert row.disposition == 'conditional' and 'weg_draft_delete_reason' in row.retain_when
    query = text(f'SELECT ({row.retain_when}) FROM settlement_run t WHERE t.id=:run')
    assert await migrator_session.scalar(query, {'run': draft}) is False
    assert await migrator_session.scalar(query, {'run': original}) is True
    # A draft with a ledger entry of its own is retained as before.
    await ledger_entry(seed_data, w, draft)
    assert await migrator_session.scalar(query, {'run': draft}) is True


# ---------------------------------------------------------------------------
# The revision
# ---------------------------------------------------------------------------
def rehearse(action):
    """Run `action(migration, db, current_bodies)` in a rolled-back transaction of the migrated test database."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module(REVISION)
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            lock_for_rehearsal(db)

            def bodies():
                return {name: db.scalar(text('SELECT pg_get_functiondef(CAST(:name AS regprocedure))'), {'name': name})
                        for name in SIGNATURES}
            point = db.begin_nested()
            try:
                action(migration, db, bodies)
            finally:
                point.rollback()
    finally:
        engine.dispose()


def test_the_revision_restores_the_bodies_on_downgrade_and_installs_them_again():
    def action(migration, db, bodies):
        current = bodies()
        for name, replacements in migration.REPLACEMENTS.items():
            assert all(after in current[name] and before not in current[name] for before, after in replacements), name
        migration.downgrade()
        older = bodies()
        for name, replacements in migration.REPLACEMENTS.items():
            # The old bodies are back exactly: every text of the revision is gone, nothing else changed.
            assert all(after not in older[name] for _, after in replacements), name
            restored = current[name]
            for before, after in replacements:
                restored = restored.replace(after, before)
            assert older[name] == restored, name
        migration.upgrade()
        assert bodies() == current
    rehearse(action)


@pytest.mark.parametrize('signature', SIGNATURES)
def test_the_downgrade_refuses_a_body_that_is_not_the_one_the_revision_wrote(signature):
    def action(migration, db, bodies):
        current = bodies()[signature]
        # The same function with a different text: someone changed it after the revision (a later revision, by hand).
        replaced = current.replace('BEGIN', 'BEGIN\n      -- changed after revision 0225', 1)
        assert replaced != current
        db.execute(text(replaced))
        with pytest.raises(Exception, match='0225'):
            with db.begin_nested():
                migration.downgrade()
        assert bodies()[signature] == replaced
    rehearse(action)


def test_the_upgrade_refuses_a_body_that_is_not_the_one_it_replaces():
    def action(migration, db, bodies):
        migration.downgrade()
        current = bodies()['weg_draft_delete_reason(public.settlement_run)']
        replaced = current.replace("RETURN 'SETTLEMENT_DELETE_HAS_LEDGER'", "RETURN 'SETTLEMENT_DELETE_HAS_LEDGER' /* changed */", 1)
        assert replaced != current
        db.execute(text(replaced))
        with pytest.raises(Exception, match='0225'):
            with db.begin_nested():
                migration.upgrade()
    rehearse(action)
