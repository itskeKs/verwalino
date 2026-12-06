"""A tenant statement draft is deleted for good, and only a draft that holds no retained evidence (#556)."""
import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.financial_coverage_helpers import attest_fixture
from tests.test_m3_settlement import _extras_for_exit, _seed_m3
from tests.test_m4_weg import _seed_weg
from tests.test_reserve_ledger import finalize, paid, reserve_world
from tests.test_weg_draft_deletion import asset_draft

pytestmark = pytest.mark.asyncio

NOT_DRAFT = {
    'code': 'SETTLEMENT_DELETE_NOT_DRAFT',
    'message': 'Nur Entwürfe können gelöscht werden. Eine finalisierte Abrechnung ändern Sie mit einer Korrekturabrechnung.',
}
CORRECTION = {
    'code': 'SETTLEMENT_DELETE_CORRECTION',
    'message': 'Dieser Entwurf ersetzt eine finalisierte Abrechnung (Korrekturabrechnung) und kann nicht gelöscht werden.',
}
EVIDENCE = {
    'code': 'SETTLEMENT_DELETE_HAS_EVIDENCE',
    'message': 'Für diesen Entwurf wurde die Datengrundlage bestätigt oder er wurde berechnet. '
               'Aufbewahrungspflichtige Nachweise verhindern das Löschen.',
}
SCOPE = {
    'code': 'SETTLEMENT_DELETE_SCOPE_DEPENDENCY',
    'message': 'Dieser Entwurf besitzt eine unveränderbare Zuordnung zu einem Abrechnungskreis und kann nicht gelöscht werden.',
}
ADVANCES = {'advance_payments_total': '600.00', 'advance_payments_source': 'MANUAL',
            'heating_advance_payments_total': '0.00', 'heating_advance_payments_source': 'MANUAL'}


@pytest.fixture
def m3_seed(seed_data):
    return _seed_m3(seed_data)


async def draft(api, seed, lease='lease_a', start='2025-01-01', end='2025-12-31'):
    """A draft exactly as the form creates it: nothing confirmed, nothing calculated."""
    response = await api.post('/api/settlements', json={
        'property_id': seed['property'], 'lease_agreement_id': seed[lease], 'period_start': start, 'period_end': end,
        'advance_payments_total': '600.00', 'heating_advance_payments_total': '0.00'})
    assert response.status_code == 201, response.text
    return response.json()['id']


async def finalized(api, seed, lease='lease_a'):
    run = await draft(api, seed, lease)
    await attest_fixture(api, 'settlement', run, ADVANCES)
    response = await api.post(f'/api/settlements/{run}/finalize', json=_extras_for_exit(seed))
    assert response.status_code == 200, response.text
    return run


async def retained(session, run):
    """The run and what hangs on it: lines, coverage declarations, the scope assignment, deletion audit events."""
    return tuple((await session.execute(text("""SELECT
        (SELECT count(*) FROM settlement_run WHERE id=:run),
        (SELECT count(*) FROM settlement_line WHERE settlement_run_id=:run),
        (SELECT count(*) FROM coverage_declaration WHERE settlement_run_id=:run),
        (SELECT count(*) FROM accounting_scope_binding WHERE settlement_run_id=:run),
        (SELECT count(*) FROM audit_event WHERE entity_id=:run AND action='settlement.draft.deleted')"""),
        {'run': uuid.UUID(run)})).one())


async def counts(session, run):
    return (await session.execute(text("""SELECT
        (SELECT count(*) FROM settlement_run WHERE id=:run),
        (SELECT count(*) FROM settlement_line WHERE settlement_run_id=:run),
        (SELECT count(*) FROM audit_event WHERE entity_id=:run AND action='settlement.draft.deleted')"""),
        {'run': uuid.UUID(run)})).one()


async def test_a_pristine_draft_is_deleted_for_good_and_its_period_can_be_started_again(
        client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    first, other = await draft(api, m3_seed, 'lease_a'), await draft(api, m3_seed, 'lease_b')
    url = f'/api/settlements/{first}'
    shown = (await api.get(url)).json()
    assert shown.get('delete_restriction') is None
    answer = await api.delete(url)
    assert answer.status_code == 204, answer.text
    assert answer.content == b''
    assert (await api.get(url)).status_code == 404
    listed = [row['id'] for row in (await api.get('/api/settlements', params={'property_id': m3_seed['property']})).json()]
    assert first not in listed and other in listed
    assert (await api.get(f'/api/settlements/{other}')).json()['status'] == 'draft'
    # No trace but the audit event: no run, no line, exactly one deletion event naming what went.
    assert tuple(await counts(migrator_session, first)) == (0, 0, 1)
    event = (await migrator_session.execute(text(
        "SELECT payload_diff FROM audit_event WHERE entity_id=:run AND action='settlement.draft.deleted'"),
        {'run': uuid.UUID(first)})).scalar_one()
    # The period is the one the draft showed: the lease of this tenant ends on 30 June 2025.
    assert (shown['period_start'], shown['period_end']) == ('2025-01-01', '2025-06-30')
    assert event == {'run_type': 'BK_MIETER', 'property_id': m3_seed['property'], 'lease_agreement_id': m3_seed['lease_a'],
                     'period_start': shown['period_start'], 'period_end': shown['period_end']}
    again = await draft(api, m3_seed, 'lease_a')
    assert again != first
    assert (await api.get(f'/api/settlements/{again}')).json()['status'] == 'draft'


async def test_a_draft_with_derived_advances_goes_and_leaves_a_finalized_statement_untouched(
        client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    done = await finalized(api, m3_seed, 'lease_b')
    before = (await api.get(f'/api/settlements/{done}')).json()
    run = await draft(api, m3_seed, 'lease_a')
    derived = await api.patch(f'/api/settlements/{run}/advance-payments-derived', params={'period_year': 2025})
    assert derived.status_code == 200, derived.text
    assert derived.json()['advance_payments_source'] == 'DERIVED'
    assert (await api.delete(f'/api/settlements/{run}')).status_code == 204
    assert tuple(await counts(migrator_session, run)) == (0, 0, 1)
    assert (await api.get(f'/api/settlements/{done}')).json() == before


async def test_a_second_delete_of_the_same_draft_is_a_plain_404(client_a_admin, m3_seed):
    run = await draft(client_a_admin, m3_seed)
    assert (await client_a_admin.delete(f'/api/settlements/{run}')).status_code == 204
    again = await client_a_admin.delete(f'/api/settlements/{run}')
    assert again.status_code == 404, again.text
    unknown = await client_a_admin.delete(f'/api/settlements/{uuid.uuid4()}')
    assert (again.status_code, again.json()['detail']) == (unknown.status_code, unknown.json()['detail'])


async def test_two_deletes_at_once_delete_once_and_the_other_finds_nothing(client_a_admin, m3_seed):
    run = await draft(client_a_admin, m3_seed)
    answers = await asyncio.gather(*(client_a_admin.delete(f'/api/settlements/{run}') for _ in range(2)))
    assert sorted(answer.status_code for answer in answers) == [204, 404]
    assert (await client_a_admin.get(f'/api/settlements/{run}')).status_code == 404


async def test_a_finalized_or_replaced_statement_is_refused_and_nothing_is_deleted(client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    run = await finalized(api, m3_seed)
    url = f'/api/settlements/{run}'
    for step in ('finalized', 'replaced'):
        if step == 'replaced':
            correction = await api.post(url + '/correction')
            assert correction.status_code == 201, correction.text
        # A statement that is no draft has nothing to delete: its page says nothing, the route refuses.
        assert (await api.get(url)).json().get('delete_restriction') is None
        answer = await api.delete(url)
        assert answer.status_code == 409, answer.text
        assert answer.json()['detail'] == NOT_DRAFT
        runs, lines, deleted = await counts(migrator_session, run)
        assert (runs, deleted) == (1, 0) and lines > 0
        assert (await api.get(url)).json()['status'] == 'finalized'


async def test_the_draft_of_a_correction_cannot_be_deleted(client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    original = await finalized(api, m3_seed)
    correction = (await api.post(f'/api/settlements/{original}/correction')).json()['id']
    url = f'/api/settlements/{correction}'
    assert (await api.get(url)).json()['delete_restriction'] == CORRECTION
    answer = await api.delete(url)
    assert answer.status_code == 409, answer.text
    assert answer.json()['detail'] == CORRECTION
    assert tuple(await counts(migrator_session, correction)) == (1, 0, 0)
    assert (await api.get(f'/api/settlements/{original}')).json()['superseded_by_id'] == correction


@pytest.mark.parametrize('calculated', [False, True])
async def test_a_confirmed_or_calculated_draft_keeps_its_evidence_and_says_so(
        client_a_admin, migrator_session, m3_seed, calculated):
    api = client_a_admin
    run = await draft(api, m3_seed)
    url = f'/api/settlements/{run}'
    assert (await api.get(url)).json().get('delete_restriction') is None
    await attest_fixture(api, 'settlement', run, ADVANCES)
    if calculated:
        assert (await api.post(url + '/compute', json=_extras_for_exit(m3_seed))).status_code == 200
    assert (await api.get(url)).json()['delete_restriction'] == EVIDENCE
    answer = await api.delete(url)
    assert answer.status_code == 409, answer.text
    assert answer.json()['detail'] == EVIDENCE
    assert (await counts(migrator_session, run))[0] == 1
    assert (await api.get(url)).json()['status'] == 'draft'


async def test_the_database_refuses_a_draft_with_evidence_even_when_the_application_does_not(
        client_a_admin, app_rw_session, migrator_session, m3_seed, monkeypatch):
    from app.services.settlement_service import SettlementService
    api = client_a_admin
    run = await draft(api, m3_seed)
    await attest_fixture(api, 'settlement', run, ADVANCES)

    async def nothing_known(self, run):
        return None
    monkeypatch.setattr(SettlementService, 'discard_restriction', nothing_known)
    answer = await api.delete(f'/api/settlements/{run}')
    assert answer.status_code == 409, answer.text
    assert answer.json()['detail'] == EVIDENCE
    assert (await counts(migrator_session, run))[0] == 1
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(m3_seed['org_a_id']), 'actor': str(m3_seed['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(run)})
    assert refused.value.orig.sqlstate == '23503'


async def test_a_draft_with_an_immutable_scope_binding_stays_and_says_why(client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    run = await draft(api, m3_seed)
    ids = {'org': m3_seed['org_a_id'], 'actor': m3_seed['user_a_admin_id'], 'property': m3_seed['property'],
           'run': run, 'scope': uuid.uuid4()}
    await migrator_session.execute(text("""INSERT INTO accounting_scope
        (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
        VALUES (:scope,:org,:property,'MIET','Reviewed rental','2025-01-01',true,'REVIEWED',:actor)"""), ids)
    await migrator_session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:scope,:actor,ARRAY['read','prepare'],:actor,'Reviewed rental access')"""), ids)
    await migrator_session.execute(text("""INSERT INTO accounting_scope_binding
        (organization_id,property_id,scope_id,settlement_run_id,origin,reason,reviewed_by)
        VALUES (:org,:property,:scope,:run,'REVIEWED','Reviewed draft context',:actor)"""), ids)
    await migrator_session.commit()
    url = f'/api/settlements/{run}'
    assert (await api.get(url)).json()['delete_restriction'] == SCOPE
    answer = await api.delete(url)
    assert answer.status_code == 409, answer.text
    assert answer.json()['detail'] == SCOPE
    assert (await api.get(url)).json()['status'] == 'draft'


async def test_a_member_without_the_right_to_prepare_in_the_scope_finds_nothing(
        client_a_clerk, client_a_admin, migrator_session, m3_seed):
    run = await draft(client_a_admin, m3_seed)
    ids = {'org': m3_seed['org_a_id'], 'actor': m3_seed['user_a_admin_id'], 'property': m3_seed['property'],
           'run': run, 'scope': uuid.uuid4(), 'clerk': m3_seed['user_a_clerk_id']}
    await migrator_session.execute(text("""INSERT INTO accounting_scope
        (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
        VALUES (:scope,:org,:property,'MIET','Reviewed rental','2025-01-01',true,'REVIEWED',:actor)"""), ids)
    await migrator_session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:scope,:clerk,ARRAY['read'],:actor,'Reviewed read-only access')"""), ids)
    await migrator_session.execute(text("""INSERT INTO accounting_scope_binding
        (organization_id,property_id,scope_id,settlement_run_id,origin,reason,reviewed_by)
        VALUES (:org,:property,:scope,:run,'REVIEWED','Reviewed draft context',:actor)"""), ids)
    await migrator_session.commit()
    answer = await client_a_clerk.delete(f'/api/settlements/{run}')
    assert answer.status_code == 404, answer.text
    assert (await client_a_clerk.get(f'/api/settlements/{run}')).json()['status'] == 'draft'


async def test_foreign_and_read_only_users_cannot_delete_and_a_clerk_can(
        client_a_admin, client_a_clerk, client_a_readonly, client_b_admin, m3_seed):
    run, clerk_run = await draft(client_a_admin, m3_seed), await draft(client_a_admin, m3_seed, 'lease_b')
    url = f'/api/settlements/{run}'
    foreign = await client_b_admin.delete(url)
    unknown = await client_b_admin.delete(f'/api/settlements/{uuid.uuid4()}')
    assert (foreign.status_code, foreign.json()) == (404, unknown.json()) and unknown.status_code == 404
    assert (await client_a_readonly.delete(url)).status_code == 403
    assert (await client_a_admin.get(url)).status_code == 200
    assert (await client_a_clerk.delete(f'/api/settlements/{clerk_run}')).status_code == 204


@pytest.mark.parametrize('kind', ['asset report', 'WEG statement draft', 'correction of a finalized WEG statement'])
async def test_the_statement_route_leaves_a_weg_run_alone(client_a_admin, migrator_session, seed_data, kind):
    """Not a tenant statement: 404, as for an unknown id, and the run with everything that hangs on it stays."""
    api = client_a_admin
    if kind == 'asset report':
        run = await asset_draft(api, _seed_weg(seed_data))
        runs = [run]
    else:
        world = await reserve_world(api, seed_data)
        run = world['run']
        runs = [run]
        if kind == 'WEG statement draft':
            values = paid(world)
            await attest_fixture(api, 'settlement', run, values)
            computed = await api.post(f'/api/weg-settlements/{run}/compute', json=values)
            assert computed.status_code == 200, computed.text
        else:
            await finalize(api, world)
            correction = await api.post(f'/api/settlements/{run}/correction')
            assert correction.status_code == 201, correction.text
            run = correction.json()['id']
            runs.append(run)
    before = [await retained(migrator_session, each) for each in runs]
    assert all(row[0] == 1 for row in before) and before[-1][4] == 0
    if kind == 'WEG statement draft':
        assert before[-1][1] > 0 and before[-1][2] > 0
    unknown = await api.delete(f'/api/settlements/{uuid.uuid4()}')
    answer = await api.delete(f'/api/settlements/{run}')
    assert (answer.status_code, answer.json()) == (404, unknown.json()) and unknown.status_code == 404
    assert [await retained(migrator_session, each) for each in runs] == before
    assert (await api.get(f'/api/weg-settlements/{run}')).status_code == 200
    if kind == 'correction of a finalized WEG statement':
        assert (await api.get(f'/api/weg-settlements/{runs[0]}')).json()['superseded_by_id'] == run
