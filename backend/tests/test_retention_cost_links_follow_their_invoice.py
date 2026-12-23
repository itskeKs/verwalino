"""A reviewed split follows the retained source invoice, including its replacements (#1465)."""
from datetime import date
from importlib import import_module
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from sqlalchemy import text

from tests.test_allocation_adoptions import command as adopt_command, confirm_grant, ready, reviewed
from tests.test_allocation_corrections import command
from tests.test_allocation_source_replacements import preview_url, replacement_url
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_invoice_source_custody import fixture, store as store
from tests.test_retention_edges_follow_reader import changed, ends
from tests.test_retention_plan_cost import definition, function, migrator, organization, plan, renamed, shape
from tests.test_retention_resolution_date import read_on
from tests.test_scoped_account_statements import client, mutate

MODULE = 'migrations.versions.0250_retention_cost_links_follow_their_invoice'
PREVIOUS = 'pg_temp.organization_retention_plan_0249'
END_2029 = date(2029, 12, 31)


@pytest.fixture
async def replacement(migrator_session, scope_seed, store):
    ids = await fixture(migrator_session, scope_seed)
    # The shared intake fixture starts in 2025. Create a scope that covers both reviewed service periods.
    ids['scope'] = uuid.uuid4()
    await mutate(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,
          whole_property,origin,created_by)
        VALUES (:scope,:org,:property,'WEG','Historical scope','2019-01-01',true,'REVIEWED',:actor)"""), ids)
    await confirm_grant(ids)
    async with client(ids) as api:
        _, _, treatment, preview, url = await ready(api, ids, invoice_date='2019-05-15',
                                                    service_period_from='2019-01-01', service_period_to='2019-12-31')
        assert preview['can_adopt'], preview
        response = await api.post(url, **adopt_command(treatment, preview))
        assert response.status_code == 201, response.text
        old = response.json()
        _, _, treatment = await reviewed(api, ids, invoice_date='2021-03-10',
                                         service_period_from='2021-01-01', service_period_to='2021-12-31')
        response = await api.get(preview_url(old, treatment))
        assert response.status_code == 200, response.text
        preview = response.json()
        assert preview['can_review'], preview
        response = await api.post(replacement_url(old), **command(old, treatment, preview))
        assert response.status_code == 201, response.text
        new = response.json()['allocation']
        for allocation, supersedes, year in ((old, None, 2019), (new, old['source_document_id'], 2021)):
            source = (await api.get('/api/invoice-documents/' + allocation['source_document_id'])).json()
            assert source['supersedes_id'] == supersedes
            assert source['retention_until'] == f'{year + 8}-12-31'
            assert len(allocation['costs']) == 2
            assert source['cost_entry_id'] == allocation['costs'][0]['cost_entry_id']
            with migrator() as connection:
                links = connection.execute(text("""SELECT position,cost_entry_id::text,source_document_id::text
                    FROM public.document_cost_link WHERE organization_id=:org AND allocation_set_id=:allocation
                    ORDER BY position"""), {'org': ids['org'], 'allocation': allocation['id']}).all()
                assert links == [(position, cost['cost_entry_id'], source['id'])
                                 for position, cost in enumerate(allocation['costs'], 1)]
    return ids['org'], old, new


def allocation_ends(rows, allocation):
    invoices, costs = ends(rows, 'invoice_document'), ends(rows, 'cost_entry')
    return (invoices[allocation['source_document_id']],
            *(costs[cost['cost_entry_id']] for cost in allocation['costs']))


def test_every_cost_of_an_allocation_is_kept_as_long_as_the_invoice_it_was_allocated_from_and_its_replacement(replacement):
    org, old, new = replacement
    with migrator() as connection:
        read_on(connection, date(2020, 6, 15))
        rows = plan(connection, org)
        original, c1, c2 = allocation_ends(rows, old)
        newest, d1, d2 = allocation_ends(rows, new)
        person_ends = {(kind, key): end for kind, key, end in connection.execute(text("""
            SELECT entity, identity->>'id', person_until FROM pg_temp.organization_retention_work
            WHERE entity IN ('cost_entry', 'invoice_document')"""))}
        deadlines = [(person_ends['invoice_document', allocation['source_document_id']],
                      *(person_ends['cost_entry', cost['cost_entry_id']] for cost in allocation['costs']))
                     for allocation in (old, new)]
        assert c2 == c1 == original >= newest >= END_2029, (original, c1, c2, newest, d1, d2, deadlines)
        assert d2 == d1 == newest
        assert deadlines == [(END_2029, END_2029, END_2029)] * 2


@pytest.mark.parametrize('day', [date(2020, 6, 15), date(2031, 6, 15)])
def test_the_cost_follows_its_invoice_on_any_day_the_plan_is_read(replacement, day):
    org, old, new = replacement
    with migrator() as connection:
        read_on(connection, day)
        rows = plan(connection, org)
        for allocation in (old, new):
            invoice, first, second = allocation_ends(rows, allocation)
            assert second == first == invoice


def test_the_edge_raises_only_costs_already_kept_and_changes_no_legal_basis(replacement):
    migration = import_module(MODULE)
    org, old, new = replacement
    with migrator() as connection:
        read_on(connection, date(2020, 6, 15))
        parent = migration.patched(definition(connection), reverse=True)
        connection.execute(text(renamed(parent, PREVIOUS)))
        # read_on controls undated links, but each cost's retained scope binding was created
        # today. Give those bindings the same historical clock in both plans so their FK
        # cannot mask the later allocation_set deadline carried by the invoice.
        source = connection.scalar(text(
            "SELECT pg_get_functiondef('public.retention_source_until(text,jsonb)'::regprocedure)"))
        base = 'public.retention_base_until(item)'
        assert source.count(base) == 1
        connection.execute(text(source.replace(base, """public.retention_base_until(
            CASE WHEN entity_type='accounting_scope_binding' AND item->>'cost_entry_id' IS NOT NULL
              THEN item - 'created_at' ELSE item END)""")))
        previous = plan(connection, org, PREVIOUS)
        costs = ends(previous, 'cost_entry')
        assert costs[old['costs'][1]['cost_entry_id']] == date(2028, 12, 31)
        assert costs[new['costs'][1]['cost_entry_id']] == END_2029
        raised = changed(plan(connection, org), previous)
        assert all(before < after for before, after in raised.values())
        assert {key for kind, key in raised if kind == 'cost_entry'} == {
            allocation['costs'][1]['cost_entry_id'] for allocation in (old, new)}
        # A cost's FK ancestors (and its bank evidence) can follow its end in the closure loop.
        ancestors = set(connection.scalars(text("""WITH RECURSIVE ancestors(rel) AS (
              SELECT 'public.cost_entry'::regclass::oid UNION
              SELECT f.confrelid FROM pg_constraint f JOIN ancestors a ON a.rel=f.conrelid
                WHERE f.contype='f' AND f.confrelid<>'public.organization'::regclass)
            SELECT relname FROM ancestors JOIN pg_class c ON c.oid=ancestors.rel""")))
        assert {kind for kind, _ in raised} <= ancestors | {'bank_transaction', 'bank_account'}
        no_links = organization(connection, units=2, years=(2020,), tenants=1)
        assert plan(connection, no_links) == plan(connection, no_links, PREVIOUS)


def test_the_cost_link_edge_is_planned_inside_the_closure_loop_once_and_counts_what_it_raises():
    migration = import_module(MODULE)
    with migrator() as connection:
        live = definition(connection)
        assert live.count(migration.EDGE) == 1
        assert live.count(migration.EDGE + migration.ANCHOR) == 1
        loop_head, loop_end = '      LOOP\n        changes:=0;', '        EXIT WHEN changes=0;'
        assert live.count(loop_head) == live.count(loop_end) == 1
        assert live.index(loop_head) < live.index(migration.EDGE) < live.index(loop_end)
        assert 'WHERE l.organization_id=org GROUP BY l.cost_entry_id' in migration.EDGE
        assert "existing.entity='cost_entry' AND existing.identity=d.key" in migration.EDGE
        assert 'existing.retention_until<d.record_end' in migration.EDGE
        assert 'existing.person_until IS DISTINCT FROM GREATEST(existing.person_until,d.person_end)' in migration.EDGE
        assert 'INSERT INTO' not in migration.EDGE and 'legal_basis' not in migration.EDGE
        assert migration.EDGE.count('GET DIAGNOSTICS altered=ROW_COUNT; changes:=changes+altered;') == 1


def test_every_table_that_links_a_cost_to_an_invoice_document_is_followed_by_the_plan():
    """Guard direct and composite-FK links, including the source ID carried by document_cost_link."""
    with migrator() as connection:
        tables = set(connection.scalars(text("""WITH fks AS (
              SELECT k.* FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
                WHERE k.contype='f' AND c.relnamespace='public'::regnamespace),
            invoice_links AS (SELECT * FROM fks WHERE confrelid='public.invoice_document'::regclass)
            SELECT DISTINCT c.relname FROM fks cost JOIN pg_class c ON c.oid=cost.conrelid
              WHERE cost.confrelid='public.cost_entry'::regclass AND c.relname<>'invoice_document'
                AND (EXISTS (SELECT 1 FROM invoice_links i WHERE i.conrelid=cost.conrelid)
                  OR EXISTS (SELECT 1 FROM fks bridge JOIN invoice_links i ON i.conrelid=bridge.confrelid
                    CROSS JOIN LATERAL unnest(bridge.confkey) AS col(num)
                    JOIN pg_attribute a ON a.attrelid=i.conrelid AND a.attnum=col.num
                    WHERE bridge.conrelid=cost.conrelid AND cardinality(bridge.confkey)>1
                      AND col.num=ANY(i.conkey) AND a.attname<>'organization_id'))""")))
        # The primary cost is also the invoice's FK and position 1 in the links.
        # Revision 0250 follows every position, including the primary cost.
        assert tables == {'allocation_set', 'document_cost_link'}


def test_the_revision_adds_the_edge_and_the_downgrade_restores_the_text_of_0249():
    migration = import_module(MODULE)
    with migrator() as connection, Operations.context(MigrationContext.configure(connection)):
        head, objects = function(connection), shape(connection)
        migration.downgrade()
        parent = function(connection)
        assert migration.EDGE not in parent[0]
        assert migration.patched(parent[0]) == head[0]
        assert parent[1:] == head[1:]
        assert head[1] is True and head[2] == 'v'
        assert head[3] == ['search_path=pg_catalog, pg_temp', 'row_security=off']
        assert shape(connection) == objects
        migration.upgrade()
        assert function(connection) == head and shape(connection) == objects
        migration.downgrade()
        assert function(connection) == parent
        migration.upgrade()
        assert function(connection) == head


def test_the_upgrade_stops_when_the_function_is_not_the_text_it_expects_or_is_done_already():
    migration = import_module(MODULE)
    with migrator() as connection, Operations.context(MigrationContext.configure(connection)):
        with pytest.raises(RuntimeError):
            migration.upgrade()
        migration.downgrade()
        parent = definition(connection)
        assert parent.count(migration.ANCHOR) == 1
        changed_text = parent.replace('FOR fk IN SELECT child.relname', 'FOR fk IN  SELECT child.relname')
        connection.execute(text(changed_text))
        with pytest.raises(RuntimeError):
            migration.upgrade()
        connection.execute(text(parent))
        with pytest.raises(RuntimeError):
            migration.downgrade()


@pytest.mark.no_db
def test_the_patch_round_trips_and_refuses_unexpected_or_already_patched_text():
    migration = import_module(MODULE)
    parent = 'before\n' + migration.ANCHOR + 'after\n'
    head = migration.patched(parent)
    assert head == 'before\n' + migration.EDGE + migration.ANCHOR + 'after\n'
    assert migration.patched(head, reverse=True) == parent
    for unexpected in ('missing anchor', parent + migration.ANCHOR, head):
        with pytest.raises(RuntimeError):
            migration.patched(unexpected)
    for unexpected in (parent, head + migration.ANCHOR, head + migration.EDGE, parent + migration.EDGE):
        with pytest.raises(RuntimeError):
            migration.patched(unexpected, reverse=True)
