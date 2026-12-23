"""Revision 0251 adds a frozen unit/group address without rewriting legacy statements."""
from datetime import date
import importlib

from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app import deployment
from app.models.settlement_line import SettlementLine
from tests.test_retention_plan_cost import migrator as migration_transaction
from tests.migration_rehearsal import project_legacy_settlement_block_addresses
from tests.test_retention_edges_follow_reader import add_owner, add_statement, new_organization, new_property

MODULE = 'migrations.versions.0251_settlement_line_unit'
SINCE = date(2020, 1, 1)


@pytest.fixture
def migrator():
    with migration_transaction() as connection:
        yield connection


@pytest.mark.no_db
def test_block_address_is_nullable_and_revision_is_the_next_release():
    columns = SettlementLine.__table__.columns
    assert columns['addressee_unit_id'].nullable
    assert columns['addressee_since'].nullable
    revision = ScriptDirectory('migrations').get_revision('0251')
    assert revision.down_revision == '0250'
    assert deployment.release_head(ScriptDirectory('migrations')) == '0252'
    assert deployment.supported_schema(('0250',)) == '0250'


@pytest.mark.no_db
def test_function_patches_refuse_unexpected_duplicate_and_already_patched_text():
    migration = importlib.import_module(MODULE)
    for signature, before, after in migration.PATCHES:
        assert migration._replace(before, before, after) == after, signature
        assert migration._replace(after, after, before) == before, signature
        for invalid in ('unexpected', before + before, after):
            with pytest.raises(RuntimeError, match='Unexpected function definition'):
                migration._replace(invalid, before, after)


def insert_line(connection, org, run, *, owner=None, unit=None, since=None, legacy=False, created=date(2026, 3, 15)):
    fields = '' if legacy else ',addressee_unit_id,addressee_since'
    values = '' if legacy else ',:unit,:since'
    return connection.scalar(text(f'''INSERT INTO settlement_line(organization_id,settlement_run_id,
        line_type,label,amount,created_at,addressee_owner_profile_id{fields})
        VALUES (:org,:run,'SUBTOTAL','Original amount',99,:created,:owner{values}) RETURNING id'''),
        {'org': org, 'run': run, 'owner': owner, 'unit': unit, 'since': since, 'created': created})


def test_upgrade_preserves_old_rows_and_downgrade_restores_function_bodies(migrator):
    connection = migrator
    migration = importlib.import_module(MODULE)
    with connection.begin_nested(), Operations.context(MigrationContext.configure(connection)):
        project_legacy_settlement_block_addresses(connection)
        migration.downgrade()
        parent = {signature: migration._definition(signature) for signature, _, _ in migration.PATCHES}
        org = new_organization(connection)
        prop = new_property(connection, org, 'Old statement')
        owner = add_owner(connection, org, prop, start=SINCE, label='Owner')
        run = add_statement(connection, org, prop, 2020)
        line = insert_line(connection, org, run, owner=owner['owner'], legacy=True)
        before = connection.scalar(text('SELECT to_jsonb(l) FROM settlement_line l WHERE id=:line'), {'line': line})
        connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
        migration.upgrade()
        assert connection.scalar(text('SELECT to_jsonb(l) FROM settlement_line l WHERE id=:line'), {'line': line}) == {
            **before, 'addressee_unit_id': None, 'addressee_since': None}
        migration.downgrade()
        assert connection.scalar(text('SELECT to_jsonb(l) FROM settlement_line l WHERE id=:line'), {'line': line}) == before
        assert {signature: migration._definition(signature) for signature in parent} == parent
        migration.upgrade()


def test_the_pair_is_exclusive_and_org_bound_and_finalized_lines_are_immutable(migrator):
    connection = migrator
    org = new_organization(connection)
    prop = new_property(connection, org, 'Block statement')
    owner = add_owner(connection, org, prop, start=SINCE, label='Owner')
    foreign = new_organization(connection)
    foreign_prop = new_property(connection, foreign, 'Other property')
    foreign_owner = add_owner(connection, foreign, foreign_prop, start=SINCE, label='Foreign owner')
    run = add_statement(connection, org, prop, 2020)
    for unit, since, legacy_owner, constraint in (
        (owner['unit'], None, None, 'ck_settlement_line_block_addressee'),
        (None, SINCE, None, 'ck_settlement_line_block_addressee'),
        (owner['unit'], SINCE, owner['owner'], 'ck_settlement_line_block_addressee'),
        (foreign_owner['unit'], SINCE, None, 'fk_settlement_line_addressee_unit'),
    ):
        with pytest.raises(IntegrityError, match=constraint), connection.begin_nested():
            insert_line(connection, org, run, unit=unit, since=since, owner=legacy_owner)
    line = insert_line(connection, org, run, unit=owner['unit'], since=SINCE)
    for column in ('addressee_unit_id', 'addressee_since'):
        with pytest.raises(DBAPIError, match='GoBD: Cannot modify settlement_line'), connection.begin_nested():
            connection.execute(text(f'UPDATE settlement_line SET {column}=NULL WHERE id=:line'), {'line': line})
    connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
    with Operations.context(MigrationContext.configure(connection)):
        with pytest.raises(RuntimeError, match='Cannot downgrade below 0251'), connection.begin_nested():
            importlib.import_module(MODULE).downgrade()


def test_every_live_sql_reader_of_the_legacy_address_has_been_reviewed(migrator):
    readers = set(migrator.execute(text("""SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND CASE WHEN p.prokind='f'
          THEN pg_get_functiondef(p.oid) LIKE '%addressee_owner_profile_id%' ELSE false END""")).scalars())
    # The helper is the membership reader. The original column remains part of the coverage snapshot,
    # the historical trigger comment, the legacy PDF name fallback and the private rollback copy.
    assert readers == {'settlement_run_owner_ids', 'access_coverage_manifest_v1', 'trg_settlement_line_immutability',
                       'organization_retention_plan', 'privacy_retention_facts_before0159'}


def test_frozen_names_do_not_extend_the_legacy_ownership_fallback(migrator):
    connection = migrator
    org = new_organization(connection)
    prop = new_property(connection, org, 'Frozen names')
    owner = add_owner(connection, org, prop, start=SINCE, end=date(2021, 1, 1), label='Owner')
    payload = {'display_names': {'schema_version': 1, 'values': {}}, 'result': {'blocks': [
        {'unit_id': str(owner['unit']), 'since': SINCE.isoformat(), 'owner_profile_ids': [str(owner['owner'])]}]}}
    run = add_statement(connection, org, prop, 2020, line_made=date(2026, 1, 1), payload=payload)
    insert_line(connection, org, run, unit=owner['unit'], since=SINCE)
    planned = {(entity, identity['id']): until for entity, identity, until in connection.execute(text('''
        SELECT entity,identity,retention_until FROM organization_retention_plan(:org)
        WHERE entity IN ('owner_profile','ownership_history','settlement_run')'''), {'org': org})}
    assert planned[('owner_profile', str(owner['owner']))] == planned[('settlement_run', str(run))]
    assert planned[('ownership_history', owner['history'])] < planned[('settlement_run', str(run))]


def test_frozen_block_person_deadlines_follow_their_own_lines_not_siblings(migrator):
    connection = migrator
    org = new_organization(connection)
    prop = new_property(connection, org, 'Different block deadlines')
    first = add_owner(connection, org, prop, start=SINCE, end=date(2021, 1, 1), label='First owner')
    second = add_owner(connection, org, prop, start=SINCE, end=date(2021, 1, 1), label='Second owner')
    # The later evidence of the second block must not extend the first owner's deadline.
    blocks = [{'unit_id': str(row['unit']), 'since': SINCE.isoformat(), 'owner_profile_ids': [str(row['owner'])]}
              for row in (first, second)]
    run = add_statement(connection, org, prop, 2020, payload={'result': {'blocks': blocks},
                                                             'display_names': {'schema_version': 1, 'values': {}}})
    insert_line(connection, org, run, unit=first['unit'], since=SINCE, created=date(2021, 3, 15))
    insert_line(connection, org, run, unit=second['unit'], since=SINCE, created=date(2026, 3, 15))
    planned = {(entity, identity['id']): until for entity, identity, until in connection.execute(text('''
        SELECT entity,identity,retention_until FROM organization_retention_plan(:org)
        WHERE entity IN ('owner_profile','person','settlement_run')'''), {'org': org})}
    assert planned[('settlement_run', str(run))] == date(2034, 12, 31)
    for owner, until in ((first, date(2029, 12, 31)), (second, date(2034, 12, 31))):
        facts = connection.execute(text('SELECT entity,until_date FROM privacy_retention_facts(:org,:person)'),
                                   {'org': org, 'person': owner['person']}).all()
        assert facts == [(run, until)]
        assert planned[('person', str(owner['person']))] == until
        assert planned[('owner_profile', str(owner['owner']))] == date(2034, 12, 31)
    for role in ('app_rw', 'app_worker', 'app_review'):
        assert not connection.scalar(text("SELECT has_function_privilege(:role,:signature,'EXECUTE')"),
                                     {'role': role, 'signature': importlib.import_module(MODULE).SIGNATURE})


@pytest.mark.no_db
def test_archive_block_references_are_remapped_and_legacy_payload_is_untouched():
    from app.services.organization_archive import settlement_block_references
    from app.services.organization_import_service import remap_row

    row = {'status': 'finalized', 'run_type': 'WEG_JAHRESABRECHNUNG', 'snapshot_payload': {'result': {'blocks': [
        {'unit_id': 'unit', 'since': '2020-01-01', 'owner_profile_ids': ['bernd', 'carla']}]}}}
    assert list(settlement_block_references(row)) == [('unit', 'unit'), ('owner_profile', 'bernd'), ('owner_profile', 'carla')]
    mapped = remap_row('settlement_run', row, {'unit': 'new-unit', 'bernd': 'new-bernd', 'carla': 'new-carla'})
    assert list(settlement_block_references(mapped)) == [('unit', 'new-unit'), ('owner_profile', 'new-bernd'), ('owner_profile', 'new-carla')]
    assert list(settlement_block_references({**row, 'status': 'draft'})) == []
    assert list(settlement_block_references({**row, 'snapshot_payload': {'result': {'owners': []}}})) == []
