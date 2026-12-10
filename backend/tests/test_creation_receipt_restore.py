"""The import restores creation receipts and CSV import batches with their archived actor (issue #750, ADR 0016).

A property made in the property form keeps a `property_creation_receipt`, a CSV master-data import keeps a
`master_import_batch` and a receipt for each property it made, and the source refuses to delete a property, unit or person
one of them names: 409 "An immutable creation or import receipt retains this record.". The import left both tables out, so
the same records could be deleted in the restored organization (204). Their insert policies bind `actor_user_id` to the
signed-in user, and the archived actor is an inactive placeholder whenever the importing administrator does not carry the
archived actor's address. The import names the very row it restores and its archived actor in a transaction-local setting,
and each policy has one more way in for that row (revision 0234). That only the import sets the settings is checked beside
the other markers in `test_dunning_context_restore.py`.
"""
import importlib
import json
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import APP_RW_URL, MIGRATOR_SYNC_URL, MIGRATOR_URL
from tests.test_master_import import apply, body, preview
from tests.test_organization_export import export_store as export_store, unpack
from tests.test_organization_import import import_target as import_target, repack, source_organization_deleted
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as rent_world  # noqa: F401

RECEIPT = 'An immutable creation or import receipt retains this record.'
MARKERS = {'property_creation_receipt': 'app.organization_import_property_creation_receipt',
           'master_import_batch': 'app.organization_import_master_import_batch'}
FORM_PROPERTY = {'name': 'Formhaus', 'street': 'Formweg 3', 'zip_code': '12345', 'city': 'Teststadt',
                 'management_type': 'MIET', 'fiscal_year_start_month': 1}
# A CSV property with one Wohnung, a CSV property without a unit and one contact: the first property is held by its unit,
# so only the second shows the receipt of a CSV property.
CSV_ROWS = [
    {'kind': 'property', 'key': 'P1', 'name': 'CSV Haus mit Wohnung', 'street': 'CSV-Weg 7', 'zip_code': '12345',
     'city': 'Teststadt', 'management_type': 'MIET'},
    {'kind': 'property', 'key': 'P2', 'name': 'CSV Haus ohne Wohnung', 'street': 'CSV-Weg 9', 'zip_code': '12345',
     'city': 'Teststadt', 'management_type': 'MIET'},
    {'kind': 'unit', 'key': 'U1', 'property_key': 'P1', 'number': 'W1', 'area': '60,25', 'heated_area': '55.00',
     'usage_type': 'WOHNUNG'},
    {'kind': 'person', 'key': 'C1', 'first_name': 'Carla', 'last_name': 'Import', 'email': 'carla.import@example.invalid'},
]


async def made_in_the_form_and_by_csv(api, world):
    """What a user does: "+ Neues Objekt" (the form always sends an Idempotency-Key), a Wohnung and a contact in their
    forms, and one CSV master-data import. Returns {label: (route, id)}."""
    made = {}
    created = await api.post('/api/properties', headers={'Idempotency-Key': str(uuid.uuid4())}, json=FORM_PROPERTY)
    assert created.status_code == 201, created.text
    made['form property'] = ('properties', created.json()['id'])
    unit = await api.post('/api/units', json={'property_id': str(world['property']), 'number': 'W9', 'usage_type': 'WOHNUNG'})
    assert unit.status_code == 201, unit.text
    made['form unit'] = ('units', unit.json()['id'])
    person = await api.post('/api/persons', json={'first_name': 'Fritz', 'last_name': 'Formular'})
    assert person.status_code == 201, person.text
    made['form person'] = ('persons', person.json()['id'])
    value = body(CSV_ROWS)
    applied = await apply(api, value, await preview(api, value))
    assert applied.status_code == 201, applied.text
    ids = {row['key']: row['id'] for row in applied.json()['rows']}
    made.update({'CSV property without unit': ('properties', ids['P2']), 'CSV unit': ('units', ids['U1']),
                 'CSV person': ('persons', ids['C1'])})
    return made


# What deleting each record answers, in the source as after the restore: a receipt names the form property, and the CSV
# batch names everything the import made; the Wohnung and the contact made in their forms have no receipt.
EXPECTED = {
    'form property': (409, RECEIPT), 'CSV property without unit': (409, RECEIPT), 'CSV unit': (409, RECEIPT),
    'CSV person': (409, RECEIPT), 'form unit': (204, None), 'form person': (204, None),
}


async def delete_answers(api, made, ids=None):
    answers = {}
    for label, (route, identity) in made.items():
        kind = {'properties': 'property', 'units': 'unit', 'persons': 'person'}[route]
        response = await api.delete(f'/api/{route}/{ids[kind][identity] if ids else identity}')
        answers[label] = (response.status_code, response.json()['detail'] if response.status_code == 409 else None)
    return answers


async def receipt_rows(db, org):
    receipts = (await db.execute(text('SELECT actor_user_id::text,request_key::text,request_digest,property_id::text,'
        "to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.US') AS created FROM property_creation_receipt "
        'WHERE organization_id=:org ORDER BY property_id'), {'org': org})).mappings().all()
    batches = (await db.execute(text('SELECT actor_user_id::text,request_key::text,request_digest,result,'
        "to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.US') AS created FROM master_import_batch "
        'WHERE organization_id=:org'), {'org': org})).mappings().all()
    return [dict(row) for row in receipts], [dict(row) for row in batches]


@pytest.mark.parametrize('restore', ['source_deleted_same_address', 'source_deleted_other_address', 'beside_the_living_source'])
async def test_restored_records_keep_the_deletion_refusal_of_their_receipts(
    rent_world, import_target, rent_db, export_store, restore,
):
    async with api_client(rent_world) as api:
        made = await made_in_the_form_and_by_csv(api, rent_world)
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
        # The source refuses the records a receipt names; a refused deletion changes nothing.
        assert await delete_answers(api, made) == EXPECTED
    files = unpack(archive.content)
    assert (len(files['entities/property_creation_receipt.jsonl'].splitlines()),
            len(files['entities/master_import_batch.jsonl'].splitlines())) == (3, 1)
    source_receipts, source_batches = await receipt_rows(rent_db, rent_world['org'])
    await rent_db.rollback()
    if restore == 'source_deleted_same_address':
        await source_organization_deleted(rent_db, rent_world['org'], rent_world['admin'], import_target)
    elif restore == 'source_deleted_other_address':
        await rent_db.execute(text("""UPDATE "user" SET email=id::text||'@deleted.invalid' WHERE organization_id=:org"""),
                              {'org': rent_world['org']})
        await rent_db.commit()
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('receipts.tar.gz', archive.content)})
        assert answer.status_code == 200, answer.text
        ids = answer.json()['id_map']
        assert (answer.json()['row_counts']['property_creation_receipt'], answer.json()['row_counts']['master_import_batch']) == (3, 1)
        # The restored organization refuses exactly what the source refuses.
        assert await delete_answers(api, made, ids) == EXPECTED
    # The receipts are those of the source, the actor being the account the archived administrator maps to: the importing
    # administrator where they carry the archived address, otherwise the archived administrator's placeholder.
    actor = ids['user'][str(rent_world['admin'])]
    if restore == 'source_deleted_same_address':
        assert actor == str(import_target['admin'])
    else:
        assert actor != str(import_target['admin'])
        account = (await rent_db.execute(text('SELECT is_active,password_hash FROM "user" WHERE id=:id'), {'id': actor})).one()
        assert (account.is_active, account.password_hash) == (False, '!')
    restored_receipts, restored_batches = await receipt_rows(rent_db, import_target['org'])
    assert sorted((row['actor_user_id'], row['request_digest'], row['property_id'], row['created']) for row in restored_receipts) == sorted(
        (actor, row['request_digest'], ids['property'][row['property_id']], row['created']) for row in source_receipts)
    batch, = restored_batches
    source_batch, = source_batches
    assert (batch['actor_user_id'], batch['request_digest'], batch['created']) == (
        actor, source_batch['request_digest'], source_batch['created'])
    assert batch['result'] == {**source_batch['result'], 'rows': [
        {**row, 'id': ids[row['kind']][row['id']]} for row in source_batch['result']['rows']]}
    # Request keys are renewed like every request identity of an import; the source keeps its own.
    assert not {row['request_key'] for row in restored_receipts + restored_batches} & {
        row['request_key'] for row in source_receipts + source_batches}
    await rent_db.rollback()
    # A foreign organization sees none of it and cannot address the restored records.
    async with api_client(rent_world, foreign=True) as foreign:
        for label, (route, identity) in made.items():
            if EXPECTED[label][0] == 409:
                kind = {'properties': 'property', 'units': 'unit', 'persons': 'person'}[route]
                assert (await foreign.delete(f'/api/{route}/{ids[kind][identity]}')).status_code == 404, label
    assert await foreign_count(rent_world, import_target['org']) == (0, 0)


async def foreign_count(world, org):
    """What the foreign administrator's session reads of the receipts of `org` under row-level security."""
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.connect() as connection, connection.begin():
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                     {'org': str(world['foreign_org']), 'user': str(world['foreign_admin'])})
            return tuple([await connection.scalar(text(f'SELECT count(*) FROM {table} WHERE organization_id=:org'), {'org': org})
                          for table in ('property_creation_receipt', 'master_import_batch')])
    finally:
        await engine.dispose()


async def test_a_receipt_whose_actor_the_archive_does_not_hold_refuses_the_whole_import(
    rent_world, import_target, rent_db, export_store,
):
    """The actor of a restored receipt is an account the archive restores; one the archive does not hold is a missing
    dependency, and the import writes nothing."""
    async with api_client(rent_world) as api:
        created = await api.post('/api/properties', headers={'Idempotency-Key': str(uuid.uuid4())}, json=FORM_PROPERTY)
        assert created.status_code == 201, created.text
        archive = await api.post('/api/organizations/export')
        assert archive.status_code == 200, archive.text
    files = unpack(archive.content)
    stranger = str(uuid.uuid4())
    receipt, = [json.loads(line) for line in files['entities/property_creation_receipt.jsonl'].splitlines()]
    files['entities/property_creation_receipt.jsonl'] = json.dumps({**receipt, 'actor_user_id': stranger}).encode() + b'\n'
    async with api_client(import_target) as api:
        answer = await api.post('/api/organizations/import', files={'file': ('stranger.tar.gz', repack(files))})
        assert answer.status_code == 422, answer.text
        assert {'entity': 'user', 'source_ids': [stranger], 'count': 1} in answer.json()['detail']['missing_dependencies']
    assert await rent_db.scalar(text('SELECT count(*) FROM property WHERE organization_id=:org'), {'org': import_target['org']}) == 0
    await rent_db.rollback()


# ---- the policies themselves: direct writes under the runtime role ---------------------------------------

INSERTS = {
    'property_creation_receipt': text('INSERT INTO property_creation_receipt(organization_id,actor_user_id,request_key,'
                                      "request_digest,property_id) VALUES (:org,:actor,:request,repeat('a',64),:property)"),
    'master_import_batch': text('INSERT INTO master_import_batch(organization_id,actor_user_id,request_key,request_digest,result)'
                                """ VALUES (:org,:actor,:request,repeat('a',64),CAST('{"rows": [], "counts": {}}' AS jsonb))"""),
}
TABLES = pytest.mark.parametrize('table', list(INSERTS))


async def add_user(db, org, *, active, password_hash, role=None):
    user = uuid.uuid4()
    await db.execute(text('INSERT INTO "user"(id,organization_id,email,password_hash,display_name,is_active)'
                          " VALUES (:user,:org,:email,:hash,'Probe',:active)"),
                     {'user': user, 'org': org, 'email': f'{user}@probe.invalid', 'hash': password_hash, 'active': active})
    if role:
        await db.execute(text('INSERT INTO membership(organization_id,user_id,role) VALUES (:org,:user,:role)'),
                         {'org': org, 'user': user, 'role': role})
    return user


@pytest.fixture
async def probe(rent_db, rent_world):
    """The administrator, clerk and reader of the organization, and the accounts a restore may name as actor."""
    ids = dict(rent_world)
    ids.update(
        placeholder=await add_user(rent_db, ids['org'], active=False, password_hash='!'),
        colleague=await add_user(rent_db, ids['org'], active=True, password_hash='$argon2id$real', role='CLERK'),
        deactivated_colleague=await add_user(rent_db, ids['org'], active=False, password_hash='$argon2id$real'),
        foreign_placeholder=await add_user(rent_db, ids['foreign_org'], active=False, password_hash='!'))
    await rent_db.commit()
    return ids


async def insert_receipt(ids, table, *, actor, marker, request=None, user='admin', session_org=None, row_org=None,
                         marker_table=None):
    """One INSERT of a receipt as the runtime role would run it, in a transaction that is rolled back.

    The transaction-local settings are those of a request (organization, signed-in user) plus the import's marker where the
    case has one, under the setting of `marker_table` (by default the table's own). Returns the row count; a refusal is
    raised by the database.
    """
    request = request or uuid.uuid4()
    session_user = ids[user] if isinstance(user, str) else user
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                         {'org': str(session_org or ids['org']), 'user': str(session_user)})
                if marker is not None:
                    value = marker(request) if callable(marker) else marker
                    await connection.execute(text('SELECT set_config(:name,:value,true)'), {
                        'name': MARKERS[marker_table or table], 'value': value if isinstance(value, str) else json.dumps(value)})
                return (await connection.execute(INSERTS[table], {'org': row_org or ids['org'], 'actor': actor, 'request': request,
                                                                   'property': ids['property']})).rowcount
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


def naming(actor, *, request=None):
    """The marker the import sets: the actor and the request key of the row it restores."""
    return lambda row: {'actor_user_id': str(actor), 'request_key': str(request or row)}


async def refused(ids, table, **kwargs):
    with pytest.raises(DBAPIError) as denied:
        await insert_receipt(ids, table, **kwargs)
    assert denied.value.orig.sqlstate == '42501' and table in str(denied.value), denied.value


@TABLES
async def test_the_policy_accepts_the_restore_of_this_row_for_its_archived_placeholder_actor(probe, table):
    assert await insert_receipt(probe, table, marker=naming(probe['placeholder']), actor=probe['placeholder']) == 1


@TABLES
async def test_a_receipt_for_another_actor_is_refused_without_the_marker(probe, table):
    """A request cannot forge a receipt for somebody else: without the import's marker the actor is the signed-in user."""
    for actor in ('placeholder', 'colleague', 'clerk', 'deactivated_colleague'):
        await refused(probe, table, marker=None, actor=probe[actor])
        await refused(probe, table, marker='', actor=probe[actor])
    # The ordinary path is untouched: the signed-in administrator's or clerk's own receipt, with or without a marker.
    assert await insert_receipt(probe, table, marker=None, actor=probe['admin']) == 1
    assert await insert_receipt(probe, table, marker=None, actor=probe['clerk'], user='clerk') == 1
    assert await insert_receipt(probe, table, marker=naming(probe['placeholder']), actor=probe['admin']) == 1


@TABLES
async def test_the_policy_refuses_a_marker_that_names_another_row_or_actor(probe, table):
    await refused(probe, table, marker=naming(probe['placeholder'], request=uuid.uuid4()), actor=probe['placeholder'])
    other = await add_user_committed(probe['org'])
    await refused(probe, table, marker=naming(other), actor=probe['placeholder'])
    # The marker of the other table does not open this one.
    other_table, = set(INSERTS) - {table}
    await refused(probe, table, marker=naming(probe['placeholder']), actor=probe['placeholder'], marker_table=other_table)


async def add_user_committed(org):
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            user = uuid.uuid4()
            await connection.execute(text('INSERT INTO "user"(id,organization_id,email,password_hash,display_name,is_active)'
                                          " VALUES (:user,:org,:email,'!','Probe',false)"),
                                     {'user': user, 'org': org, 'email': f'{user}@probe.invalid'})
            return user
    finally:
        await engine.dispose()


@TABLES
@pytest.mark.parametrize('account', ['colleague', 'deactivated_colleague', 'foreign_placeholder', 'clerk'])
async def test_the_policy_accepts_only_a_placeholder_of_this_organization(probe, table, account):
    """An active member, a colleague deactivated in the user list (their password is intact) and an account of another
    organization are no placeholder, whatever the marker says."""
    await refused(probe, table, marker=naming(probe[account]), actor=probe[account])


@TABLES
@pytest.mark.parametrize('marker', [
    pytest.param('{not json', id='malformed'), pytest.param('{"request_key": ', id='cut-off'), pytest.param('[]', id='array'),
    pytest.param('"text"', id='string'), pytest.param('7', id='number'), pytest.param('null', id='json-null'),
    pytest.param('{}', id='empty-object'), pytest.param('{"actor_user_id": 7, "request_key": 7}', id='numbers'),
    pytest.param('{"actor_user_id": "not-a-uuid", "request_key": "not-a-uuid"}', id='not-uuids'),
    pytest.param('{"actor_user_id": null, "request_key": null}', id='nulls'),
    pytest.param(lambda row: {'request_key': str(row)}, id='no-actor'),
    pytest.param(lambda row: {'actor_user_id': 'PLACEHOLDER'}, id='no-request-key')])
async def test_a_missing_or_malformed_marker_is_refused_like_any_other_actor_and_never_raises_another_error(probe, table, marker):
    """The policy answers false for a setting of any shape; the refusal is the policy's 42501, never a cast error."""
    if callable(marker):
        build = marker
        marker = lambda row: json.loads(json.dumps(build(row)).replace('PLACEHOLDER', str(probe['placeholder'])))  # noqa: E731
    await refused(probe, table, marker=marker, actor=probe['placeholder'])


@TABLES
async def test_the_marker_still_wants_an_active_administrator_of_this_organization(probe, rent_db, table):
    """The marker changes the actor comparison only, and only for an administrator's session: the import is
    administrator-only. A clerk and a reader, a foreign administrator and a deactivated administrator are refused."""
    marker = naming(probe['placeholder'])
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='clerk')
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='reader')
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user=uuid.uuid4())
    # A session of another organization inserts nothing into this one, nor does a foreign administrator who names it.
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='foreign_admin', session_org=probe['foreign_org'])
    await refused(probe, table, marker=marker, actor=probe['placeholder'], user='foreign_admin')
    # A foreign administrator cannot restore a receipt of their own placeholder into this organization either.
    await refused(probe, table, marker=naming(probe['foreign_placeholder']), actor=probe['foreign_placeholder'],
                  user='foreign_admin', session_org=probe['foreign_org'])
    await rent_db.execute(text('UPDATE "user" SET is_active=false WHERE id=:admin'), {'admin': probe['admin']})
    await rent_db.commit()
    await refused(probe, table, marker=marker, actor=probe['placeholder'])


@TABLES
async def test_a_receipt_stays_immutable_with_the_marker(probe, table):
    """No UPDATE or DELETE grant of the runtime role, and the immutability trigger refuses the owner of the table too."""
    for statement in (f"UPDATE {table} SET request_digest=repeat('0',64) WHERE organization_id=:org",
                      f'DELETE FROM {table} WHERE organization_id=:org'):
        engine = create_async_engine(APP_RW_URL)
        try:
            with pytest.raises(DBAPIError) as denied:
                async with engine.begin() as connection:
                    await connection.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:user,true)"),
                                             {'org': str(probe['org']), 'user': str(probe['admin'])})
                    await connection.execute(text('SELECT set_config(:name,:value,true)'), {
                        'name': MARKERS[table], 'value': json.dumps({'actor_user_id': str(probe['placeholder']), 'request_key': str(uuid.uuid4())})})
                    await connection.execute(text(statement), {'org': probe['org']})
            assert denied.value.orig.sqlstate == '42501', denied.value
        finally:
            await engine.dispose()


# ---- the migration ---------------------------------------------------------------------------------

def test_0234_adds_one_alternative_to_each_insert_policy_and_its_downgrade_restores_the_policies():
    migration = importlib.import_module('migrations.versions.0234_import_restores_creation_receipts')
    policies = text("""SELECT c.relname||'.'||polname,polcmd::text,pg_get_expr(polwithcheck,polrelid),pg_get_expr(polqual,polrelid),
        polroles::regrole[]::text FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
        WHERE c.relname IN ('property_creation_receipt','master_import_batch') ORDER BY 1""")
    functions = text("""SELECT p.oid::regprocedure::text,pg_get_functiondef(p.oid),p.proacl::text,p.proconfig,p.proowner,p.prosecdef
        FROM pg_proc p WHERE p.pronamespace='public'::regnamespace ORDER BY 1""")
    guard = 'import_restores_receipt(text,uuid,uuid,uuid)'
    actor = "(actor_user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
    inserts = {'property_creation_receipt.property_creation_insert': 'property_creation_receipt',
               'master_import_batch.master_import_insert': 'master_import_batch'}
    engine = create_engine(MIGRATOR_SYNC_URL)
    try:
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            savepoint = db.begin_nested()
            try:
                head = {row[0]: tuple(row[1:]) for row in db.execute(functions)}
                head_policies = {row[0]: tuple(row[1:]) for row in db.execute(policies)}
                migration.downgrade()
                older = {row[0]: tuple(row[1:]) for row in db.execute(functions)}
                older_policies = {row[0]: tuple(row[1:]) for row in db.execute(policies)}
                # Only the function goes with it, and only the two insert policies change.
                assert set(head) - set(older) == {guard} and not set(older) - set(head)
                assert all(head[name] == older[name] for name in older)
                assert sorted(head_policies) == sorted(older_policies) == sorted([
                    'master_import_batch.master_import_insert', 'master_import_batch.master_import_read',
                    'property_creation_receipt.property_creation_insert', 'property_creation_receipt.property_creation_read'])
                for name, table in inserts.items():
                    assert head_policies[name][0] == older_policies[name][0] == 'a'
                    assert head_policies[name][2:] == older_policies[name][2:]
                    alternative = f" OR import_restores_receipt('{table}'::text, organization_id, actor_user_id, request_key)"
                    # The policy of 0061 or 0134: the signed-in user is the actor, and no other way in.
                    assert ' OR ' not in older_policies[name][1] and actor in older_policies[name][1]
                    # Head: the same conditions with one more way for the actor; nothing else is let in.
                    assert head_policies[name][1].count(' OR ') == 1 and alternative in head_policies[name][1]
                    assert head_policies[name][1].replace(alternative, '').replace(f'({actor})', actor) == older_policies[name][1]
                for name in set(head_policies) - set(inserts):
                    assert head_policies[name] == older_policies[name]
                # Definer rights with a fixed search path, executable by the runtime role only.
                definition, acl, config, owner, definer = head[guard]
                assert definer is True and config == ['search_path=pg_catalog, pg_temp']
                assert sorted(acl.strip('{}').split(',')) == ['app_migrator=X/app_migrator', 'app_rw=X/app_migrator']
                migration.upgrade()
                assert {row[0]: tuple(row[1:]) for row in db.execute(functions)} == head
                assert {row[0]: tuple(row[1:]) for row in db.execute(policies)} == head_policies
            finally:
                savepoint.rollback()
    finally:
        engine.dispose()
