"""The issue year governs unscoped notices in both retention readers (#1345)."""
from datetime import date

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text

from tests.person_retention_support import issued_unscoped_notice
from tests.test_retention_german_time import base_until, migrator
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world


@pytest_asyncio.fixture(params=[
    pytest.param(('2026-12-01', '2026-12-31', '2027-01-01'), id='next-year'),
    pytest.param(('2027-06-01', '2027-06-30', '2027-12-31'), id='same-year'),
])
async def notice(rent_world, request):
    start, end, issue = request.param
    async with api_client(rent_world) as api:
        return await issued_unscoped_notice(api, rent_world, period_start=start, period_end=end, issue_date=issue)


async def test_person_deletion_status_keeps_the_notice_for_the_issue_year_plus_eight(rent_world, notice):
    async with api_client(rent_world) as api:
        response = await api.get(f"/api/dsgvo/persons/{rent_world['person']}/status")
    assert response.status_code == 200, response.text
    assert response.json()['bindings'] == [{'kind': 'DUNNING', 'entity_type': 'dunning_notice',
        'entity_id': notice['id'], 'retention_until': '2035-12-31'}]


async def test_organization_retention_plan_keeps_the_notice_for_the_issue_year_plus_eight(rent_world, rent_db, notice):
    until = await rent_db.scalar(text("""SELECT retention_until FROM organization_retention_plan(:org)
        WHERE entity='dunning_notice' AND identity->>'id'=:notice"""),
        {'org': rent_world['org'], 'notice': notice['id']})
    assert until == date(2035, 12, 31)


# ADR-0012 §2. Cost uses the later of invoice and service end; payments and originals store an end.
ANCHORS = [
    ('dunning_notice', 'issue_date', '2027-01-01', date(2035, 12, 31)),
    ('settlement_run', 'period_end', '2027-12-31', date(2035, 12, 31)),
    ('economic_plan', 'period_end', '2027-12-31', date(2035, 12, 31)),
    ('cost_entry', 'invoice_date', '2027-06-30', date(2035, 12, 31)),
    ('cost_entry', 'service_period_to', '2029-12-31', date(2037, 12, 31)),
    ('payment', 'retention_until', '2035-06-30', date(2035, 6, 30)),
    ('invoice_document', 'retention_until', '2035-06-30', date(2035, 6, 30)),
    ('settlement_run_resolution', 'resolution_date', '2027-04-20', date(2035, 12, 31)),
    ('resolution_register_entry', 'created_at', '2027-01-05T09:00:00+01:00', date(2035, 12, 31)),
    ('financial_computation_receipt', 'recorded_at', '2026-12-31T23:30:00+00:00', date(2035, 12, 31)),
    # Existing base dates of retained provenance without a separate ADR anchor.
    ('dunning_scope_context', 'period_end', '2027-12-31', date(2035, 12, 31)),
    ('coverage_declaration', 'period_end', '2027-12-31', date(2035, 12, 31)),
    ('invoice_review_revision', 'invoice_date', '2027-06-30', date(2035, 12, 31)),
    ('invoice_review_revision', 'service_period_to', '2029-12-31', date(2037, 12, 31)),
]


@pytest.fixture(scope='module')
def retained_date_columns(seed_data):
    # Bank transactions inherit their ends from retained evidence. Their catalog and inherited end have their own tests.
    # Read all actual columns so newly added dates compete with the existing anchors.
    columns = {}
    with migrator() as connection:
        for entity, column, kind in connection.execute(text("""SELECT r.entity,c.column_name,c.data_type
            FROM information_schema.columns c
            JOIN organization_retention_catalog() r ON r.entity=c.table_name
            WHERE c.table_schema='public' AND r.disposition IN ('retain', 'conditional') AND r.retain_when<>'false'
              AND c.data_type IN ('date', 'timestamp with time zone', 'timestamp without time zone')""")):
            columns.setdefault(entity, {})[column] = kind
    return columns


def dates_in_year(columns, year):
    return {column: f'{year}-06-01' if kind == 'date' else f'{year}-06-01T10:00:00+00:00'
            for column, kind in columns.items()}


@pytest.mark.parametrize('entity,anchor,value,until', ANCHORS)
def test_retention_anchors_win_when_every_date_in_the_retained_table_is_present(retained_date_columns, entity, anchor, value, until):
    columns = retained_date_columns[entity]
    with migrator() as connection:
        assert anchor in columns, entity
        for year in (2021, 2031):
            item = dates_in_year(columns, year)
            if entity in ('cost_entry', 'invoice_review_revision'):
                # The earlier of the two allowed anchors must be below the winner in both cases.
                item.update(invoice_date='2026-06-30', service_period_to='2026-12-31')
            item[anchor] = value
            assert base_until(connection, item) == until


def test_other_retained_tables_keep_their_creation_stamp_with_multiple_dates(retained_date_columns):
    # These rows have no date that the deadline function reads. Their anchors are tracked in #1340.
    missing_anchors = {'allocation_integrity_attestation', 'intake_extraction_attempt', 'job_attempt',
                       'outbox_delivery_attempt', 'source_security_transition'}
    explicit_anchors = {entity for entity, *_ in ANCHORS}
    with migrator() as connection:
        for entity, columns in sorted(retained_date_columns.items()):
            if len(columns) < 2 or entity in explicit_anchors | missing_anchors:
                continue
            assert 'created_at' in columns, entity
            for year in (2021, 2031):
                item = dates_in_year(columns, year)
                item['created_at'] = '2026-12-31T23:30:00+00:00'  # 01.01.2027 in Berlin.
                assert base_until(connection, item) == date(2035, 12, 31), entity


def test_downgrade_restores_the_period_deadline_and_upgrade_restores_the_issue_deadline(seed_data):
    revision = ScriptDirectory('migrations').get_revision('0238').module
    item = {'issue_date': '2027-01-01', 'period_end': '2026-12-31'}
    catalog = text("""SELECT pg_get_functiondef(oid), prosecdef, provolatile, proconfig, proacl::text, proowner
        FROM pg_proc WHERE oid='public.retention_base_until(jsonb)'::regprocedure""")
    with migrator() as connection, Operations.context(MigrationContext.configure(connection)):
        head = connection.execute(catalog).one()
        assert base_until(connection, item) == date(2035, 12, 31)
        revision.downgrade()
        parent = connection.execute(catalog).one()
        assert parent[1:] == head[1:]
        assert base_until(connection, item) == date(2034, 12, 31)
        revision.upgrade()
        assert connection.execute(catalog).one() == head
        assert base_until(connection, item) == date(2035, 12, 31)
        revision.downgrade()
        assert connection.execute(catalog).one() == parent
