"""The import refuses a scoped dunning notice whose context row is missing from the archive (issue #695).

A scoped notice has exactly one `dunning_scope_context` row; without it the database reads the notice as a legacy,
unscoped one. The import inserts a notice before the bindings of its property, so the native check
(`dunning_legacy_subject_clear`, 0039) saw no binding yet and let a notice through that nobody could read afterwards
(a rental notice on a bound bank account) or that read as unscoped although a special levy backs it (an owner notice).
A consistent export always carries the context: the export predicate leaves out a notice that is not readable.
"""
import json
import uuid

import pytest
from sqlalchemy import text

from app.services.organization_import_service import notices_without_context
from tests.test_dunning_context_restore import notice_source, prepared_and_issued
from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import import_target as import_target, levy_notice_archive, repack, source_organization_deleted
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world  # noqa: F401
from tests.test_special_levy import levy_db as levy_db, scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401

CODE = 'IMPORT_DUNNING_CONTEXT_MISSING'
# Everything a notice and its scope bring with them: none of it may reach the target of a refused import.
WRITTEN = ('dunning_notice', 'dunning_scope_context', 'accounting_scope', 'accounting_scope_binding', 'scope_grant',
           'special_levy', 'special_levy_allocation', 'property', 'unit', 'person', 'lease_agreement', 'economic_plan')


def without_context(archive, notice):
    """The archive with the context row of one notice removed, as a manipulated archive would be."""
    files = unpack(archive)
    rows = [json.loads(line) for line in files['entities/dunning_scope_context.jsonl'].splitlines()]
    kept = [row for row in rows if row['dunning_notice_id'] != notice]
    assert len(kept) == len(rows) - 1, 'the archive holds exactly one context of this notice'
    files['entities/dunning_scope_context.jsonl'] = b''.join(json.dumps(row).encode() + b'\n' for row in kept)
    manifest = json.loads(files['manifest.json'])
    manifest['row_counts']['dunning_scope_context'] = len(kept)
    files['manifest.json'] = json.dumps(manifest).encode()
    return repack(files)


async def issued_notice_archive(kind, levy_db, scope_seed):
    """(ids, id of the issued notice, archive): an owner notice backed by special levies, an owner notice backed by a
    finalized plan, or a rental notice on a bank account the scope classified."""
    if kind == 'levy_owner':
        ids, notices, _statements, archive = await levy_notice_archive(levy_db, scope_seed)
        return ids, notices['issued']['id'], archive
    ids = await notice_source(levy_db, scope_seed, kind)
    notice, _statement, archive = await prepared_and_issued(ids)
    return ids, notice['id'], archive


@pytest.mark.parametrize('kind', ['levy_owner', 'owner_plan', 'lease'])
async def test_import_refuses_an_issued_scoped_notice_whose_context_row_was_removed(
    levy_db, scope_seed, import_target, rent_db, export_store, kind,
):
    ids, notice, archive = await issued_notice_archive(kind, levy_db, scope_seed)
    contexts = await rent_db.scalar(text('SELECT count(*) FROM dunning_scope_context WHERE organization_id=:org'), ids)
    await source_organization_deleted(rent_db, ids['org'], ids['actor'], import_target)
    async with api_client(import_target) as api:
        refused = await api.post('/api/organizations/import', files={'file': ('forged.tar.gz', without_context(archive, notice))})
        assert refused.status_code == 422, refused.text
        detail = refused.json()['detail']
        # Stable code, the notice by its archived identity (a draft beside it keeps its context and is not named),
        # and a German message that says what is missing.
        assert (detail['code'], detail['entity'], detail['source_ids'], detail['count']) == (CODE, 'dunning_notice', [notice], 1)
        assert 'Kontext' in detail['message'] and 'fehlt' in detail['message']
    for table in WRITTEN:
        assert await rent_db.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), import_target) == 0, table
    # The source organization keeps its rows.
    assert await rent_db.scalar(text('SELECT count(*) FROM dunning_scope_context WHERE organization_id=:org'), ids) == contexts
    await rent_db.rollback()


async def legacy_issued_notice(db, world):
    """An issued notice of the first tenant that never had a scope, as a pre-scope installation holds one."""
    world['notice'] = uuid.uuid4()
    await db.execute(text("""INSERT INTO dunning_notice(id,organization_id,tenant_profile_id,level,issue_date,due_date,
      principal_amount,fee_amount,total_amount,included_items,status,issued_at,issued_by)
      VALUES (:notice,:org,:tenant,1,'2026-01-15','2026-01-30',700.00,5.00,705.00,'[]','issued',now(),:admin)"""), world)
    await db.commit()


CLASSIFY_ANOTHER_PROPERTY = (
    "INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)"
    " VALUES (:scope,:org,:hidden_property,'MIET','Other rental scope','2025-01-01',true,'REVIEWED',:admin)",
    "INSERT INTO bank_account(id,organization_id,property_id,account_type,label,iban)"
    " VALUES (:bank,:org,:hidden_property,'LAUFEND','Rent account','DE02200505501015871393')",
    "INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,bank_account_id,origin,reason,reviewed_by)"
    " VALUES (:org,:hidden_property,:scope,:bank,'REVIEWED','Rent account',:admin)",
    "INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)"
    " VALUES (:org,:scope,:admin,ARRAY['read','prepare','approve','confirm','export'],:admin,'Prepare and issue dunning notices')",
)


@pytest.mark.parametrize('elsewhere', [False, True])
async def test_import_still_restores_an_unscoped_notice_no_scope_concerns(rent_world, import_target, rent_db, export_store, elsewhere):
    """An issued notice without a context is no defect when no property its tenant concerns is classified, also when
    a scope classifies another property of the organization."""
    world = {**rent_world, 'scope': uuid.uuid4(), 'bank': uuid.uuid4()}
    if elsewhere:
        for statement in CLASSIFY_ANOTHER_PROPERTY:
            await rent_db.execute(text(statement), world)
    await legacy_issued_notice(rent_db, world)
    async with api_client(world) as api:
        exported = await api.post('/api/organizations/export')
        assert exported.status_code == 200, exported.text
    files = unpack(exported.content)
    assert [json.loads(line)['id'] for line in files['entities/dunning_notice.jsonl'].splitlines()] == [str(world['notice'])]
    assert files['entities/dunning_scope_context.jsonl'] == b''
    assert len(files['entities/accounting_scope_binding.jsonl'].splitlines()) == int(elsewhere)
    await source_organization_deleted(rent_db, world['org'], world['admin'], import_target)
    async with api_client(import_target) as api:
        restored = await api.post('/api/organizations/import', files={'file': ('legacy-notice.tar.gz', exported.content)})
        assert restored.status_code == 200, restored.text
        restored_id = restored.json()['id_map']['dunning_notice'][str(world['notice'])]
    row = (await rent_db.execute(text('SELECT status,total_amount FROM dunning_notice WHERE organization_id=:org AND id=:id'),
                                 {'org': import_target['org'], 'id': uuid.UUID(restored_id)})).one()
    assert (row.status, str(row.total_amount)) == ('issued', '705.00')
    await rent_db.rollback()


# ---- the check itself, on archive rows -----------------------------------------------------------------------------

NOTICE, TENANT, OWNER, LEASE, UNIT, PROPERTY, OTHER, PLAN, LEVY = (f'00000000-0000-0000-0000-00000000000{n}' for n in range(1, 10))


def archive(*, notice=None, **entities):
    """Rows of the entities the check reads, by entity name; a notice defaults to one of the tenant."""
    notice = {'id': NOTICE, 'tenant_profile_id': TENANT, 'owner_profile_id': None, **(notice or {})}
    return {'dunning_notice': [notice], **entities}


BOUND = {'accounting_scope_binding': [{'id': 'b', 'property_id': PROPERTY, 'scope_id': 's'}]}
LEVIED = {'special_levy': [{'id': LEVY, 'property_id': PROPERTY}]}
TENANT_HOME = {'unit': [{'id': UNIT, 'property_id': PROPERTY}], 'lease_agreement': [{'id': LEASE, 'tenant_profile_id': TENANT, 'unit_id': UNIT}]}
OWNER_NOTICE = {'tenant_profile_id': None, 'owner_profile_id': OWNER}


@pytest.mark.no_db
@pytest.mark.parametrize('rows,named', [
    # The rental notice of the issue: its tenant lives on a property a bank account binding classified.
    ({**BOUND, **TENANT_HOME}, True),
    # ... or the tenant paid, or was settled, on it, without a lease row in the archive.
    ({**BOUND, 'payment': [{'tenant_profile_id': TENANT, 'owner_profile_id': None, 'property_id': PROPERTY}]}, True),
    ({**BOUND, 'settlement_run': [{'tenant_profile_id': TENANT, 'property_id': PROPERTY}]}, True),
    # No scope concerns the tenant: a binding of another property, a levy of another property, no classification at all.
    ({'accounting_scope_binding': [{'id': 'b', 'property_id': OTHER}], **TENANT_HOME}, False),
    ({'special_levy': [{'id': LEVY, 'property_id': OTHER}], **TENANT_HOME}, False),
    (TENANT_HOME, False),
    # Another tenant's lease on the bound property concerns another notice.
    ({**BOUND, 'unit': TENANT_HOME['unit'], 'lease_agreement': [{'id': LEASE, 'tenant_profile_id': uuid.uuid4().hex, 'unit_id': UNIT}]}, False),
])
def test_a_tenant_notice_needs_its_context_when_a_classified_property_concerns_its_tenant(rows, named):
    assert notices_without_context(archive(**rows)) == ([NOTICE] if named else [])


@pytest.mark.no_db
@pytest.mark.parametrize('rows', [
    # The levy-backed owner notice of the issue: the owner's share of a levy of a property without any binding.
    {**LEVIED, 'special_levy_allocation': [{'owner_profile_id': OWNER, 'special_levy_id': LEVY}]},
    # The economic-plan owner notice: the owner's plan line on a property the plan binding classified.
    {**BOUND, 'economic_plan': [{'id': PLAN, 'property_id': PROPERTY}],
     'economic_plan_line': [{'owner_profile_id': OWNER, 'economic_plan_id': PLAN}]},
    {**BOUND, 'unit': TENANT_HOME['unit'], 'ownership_history': [{'owner_profile_id': OWNER, 'unit_id': UNIT}]},
    {**BOUND, 'payment': [{'tenant_profile_id': None, 'owner_profile_id': OWNER, 'property_id': PROPERTY}]},
])
def test_an_owner_notice_needs_its_context_when_a_classified_property_concerns_its_owner(rows):
    assert notices_without_context(archive(notice=OWNER_NOTICE, **rows)) == [NOTICE]


@pytest.mark.no_db
@pytest.mark.parametrize('rows,named', [
    # The unit's property is classified by a binding or by a special levy: the notice belongs to a scope.
    ({**BOUND, 'unit': [{'id': UNIT, 'property_id': PROPERTY}]}, True),
    ({**LEVIED, 'unit': [{'id': UNIT, 'property_id': PROPERTY}]}, True),
    # Another property is classified, or none is: the notice is legacy-clear, as the database decides it (#1127).
    ({**BOUND, 'unit': [{'id': UNIT, 'property_id': OTHER}]}, False),
    ({'unit': [{'id': UNIT, 'property_id': PROPERTY}]}, False),
])
def test_a_unit_notice_needs_its_context_when_the_property_of_its_unit_is_classified(rows, named):
    notice = {'tenant_profile_id': None, 'owner_profile_id': None, 'unit_id': UNIT}
    assert notices_without_context(archive(notice=notice, **rows)) == ([NOTICE] if named else [])


@pytest.mark.no_db
def test_a_notice_with_its_context_row_is_never_named():
    rows = {**BOUND, **TENANT_HOME, 'dunning_scope_context': [{'dunning_notice_id': NOTICE, 'scope_id': 's'}]}
    assert notices_without_context(archive(**rows)) == []


@pytest.mark.no_db
def test_the_check_names_every_notice_without_context_and_only_those_in_one_pass():
    """Many rows: 3,000 tenants on a bound property, every third notice keeps its context."""
    count = 3000
    tenants = [str(uuid.uuid4()) for _ in range(count)]
    notices = [{'id': str(uuid.uuid4()), 'tenant_profile_id': tenant, 'owner_profile_id': None} for tenant in tenants]
    rows = {**BOUND, 'dunning_notice': notices, 'unit': TENANT_HOME['unit'],
            'lease_agreement': [{'id': str(uuid.uuid4()), 'tenant_profile_id': tenant, 'unit_id': UNIT} for tenant in tenants],
            'dunning_scope_context': [{'dunning_notice_id': n['id']} for n in notices[::3]]}
    assert notices_without_context(rows) == sorted(n['id'] for i, n in enumerate(notices) if i % 3)


@pytest.mark.no_db
@pytest.mark.parametrize('notice', [{'tenant_profile_id': None, 'owner_profile_id': None}, {'tenant_profile_id': 'unknown'}])
def test_a_notice_without_a_known_counterparty_is_left_to_the_database(notice):
    """The check reads the rows of the archive only: a notice it cannot place on a property is not its business."""
    assert notices_without_context(archive(notice=notice, **BOUND, **TENANT_HOME)) == []
