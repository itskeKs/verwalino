"""A tenant statement draft is deleted for good, with everything that hangs on it (#556)."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.financial_coverage_helpers import attest_fixture
from tests.test_m3_settlement import _extras_for_exit, _seed_m3
from tests.test_scoped_account_statements import mutate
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
PAYMENT = {
    'code': 'SETTLEMENT_DELETE_HAS_PAYMENT',
    'message': 'Auf diesen Entwurf verweist eine Zahlung. Solange sie auf ihn verweist, kann der Entwurf nicht gelöscht werden; '
               'eine gebuchte Zahlung bleibt unverändert erhalten.',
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


async def traces(session, run):
    """Every table, but the audit log, with a row that mentions the run's id anywhere: the id of a draft that was deleted."""
    rows = await session.execute(text("""SELECT table_name FROM information_schema.tables
        WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name<>'audit_event'
          AND (xpath('/row/c/text()', query_to_xml(format(
            'SELECT count(*) AS c FROM %I.%I t WHERE to_jsonb(t)::text LIKE %L', table_schema, table_name, '%' || :run || '%'),
            false, true, '')))[1]::text::int > 0 ORDER BY 1"""), {'run': run})
    return rows.scalars().all()


async def evidence(session, run):
    """What a confirmed or calculated draft keeps besides its lines: declarations, receipts, attestations, the scope assignment."""
    return tuple((await session.execute(text("""SELECT
        (SELECT count(*) FROM coverage_declaration WHERE settlement_run_id=:run),
        (SELECT count(*) FROM financial_computation_receipt WHERE settlement_run_id=:run),
        (SELECT count(*) FROM financial_computation_attestation WHERE subject_kind='settlement_run' AND subject_id=:run),
        (SELECT count(*) FROM accounting_scope_binding WHERE settlement_run_id=:run),
        (SELECT count(*) FROM settlement_line WHERE settlement_run_id=:run)"""), {'run': uuid.UUID(run)})).one())


async def frozen(session, run):
    """Byte-level picture of a statement and what hangs on it, to compare before and after another draft went."""
    return (await session.execute(text("""SELECT jsonb_build_object(
        'run', (SELECT to_jsonb(r) FROM settlement_run r WHERE r.id=:run),
        'lines', (SELECT coalesce(jsonb_agg(to_jsonb(l) ORDER BY l.sort_order, l.id), '[]') FROM settlement_line l WHERE l.settlement_run_id=:run),
        'coverage', (SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY c.revision, c.id), '[]') FROM coverage_declaration c WHERE c.settlement_run_id=:run),
        'receipts', (SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.receipt_number), '[]') FROM financial_computation_receipt f WHERE f.settlement_run_id=:run),
        'bindings', (SELECT coalesce(jsonb_agg(to_jsonb(b) ORDER BY b.id), '[]') FROM accounting_scope_binding b WHERE b.settlement_run_id=:run))"""),
        {'run': uuid.UUID(run)})).scalar_one()


async def prepared_draft(api, seed, state, lease='lease_a'):
    """A draft in the given state; `calculated` twice over, so that it holds two computation receipts."""
    run = await draft(api, seed, lease)
    url = f'/api/settlements/{run}'
    if state != 'pristine':
        await attest_fixture(api, 'settlement', run, ADVANCES)
    if state in ('calculated', 'recalculated'):
        assert (await api.post(url + '/compute', json=_extras_for_exit(seed))).status_code == 200
    if state == 'recalculated':
        assert (await api.post(url + '/compute', json=_extras_for_exit(seed))).status_code == 200
    return run


@pytest.mark.parametrize('state', ['confirmed', 'calculated', 'recalculated'])
async def test_a_confirmed_or_calculated_draft_is_deleted_with_everything_that_hangs_on_it(
        client_a_admin, migrator_session, m3_seed, state):
    api = client_a_admin
    done = await finalized(api, m3_seed, 'lease_b')
    other = await prepared_draft(api, m3_seed, 'calculated', 'lease_c')
    kept = [await frozen(migrator_session, each) for each in (done, other)]
    run = await prepared_draft(api, m3_seed, state)
    url = f'/api/settlements/{run}'
    coverage, receipts, attestations, bindings, lines = await evidence(migrator_session, run)
    assert coverage >= 1 and (receipts, attestations, lines > 0) == {
        'confirmed': (0, 0, False), 'calculated': (1, 1, True), 'recalculated': (2, 2, True)}[state]
    assert await traces(migrator_session, run), 'the draft left rows behind that the deletion has to find'
    # Nothing about the draft stands in the way: the page offers the deletion and the route does it.
    assert (await api.get(url)).json().get('delete_restriction') is None
    answer = await api.delete(url)
    assert answer.status_code == 204, answer.text
    assert (await api.get(url)).status_code == 404
    # No trace but the audit event: no row of any table mentions the draft, one deletion event names what went.
    assert await traces(migrator_session, run) == []
    assert tuple(await counts(migrator_session, run)) == (0, 0, 1)
    # The finalized statement and the other calculated draft are byte-identical to what they were.
    assert [await frozen(migrator_session, each) for each in (done, other)] == kept
    assert (await api.get(f'/api/settlements/{other}')).json()['status'] == 'draft'
    # The period can be started, confirmed and calculated again.
    again = await prepared_draft(api, m3_seed, 'calculated' if state != 'confirmed' else 'confirmed')
    assert again != run
    assert (await api.get(f'/api/settlements/{again}')).json()['status'] == 'draft'


async def test_a_draft_that_was_calculated_before_and_after_a_deleted_one_calculates_the_same(client_a_admin, m3_seed):
    api = client_a_admin
    first = await prepared_draft(api, m3_seed, 'calculated')
    shown = (await api.get(f'/api/settlements/{first}')).json()
    assert (await api.delete(f'/api/settlements/{first}')).status_code == 204
    second = await prepared_draft(api, m3_seed, 'calculated')
    again = (await api.get(f'/api/settlements/{second}')).json()
    assert (again['total_cost'], again['balance']) == (shown['total_cost'], shown['balance'])
    key = lambda line: (line['sort_order'], line['label'], line['amount'])  # noqa: E731
    assert sorted(map(key, again['lines'])) == sorted(map(key, shown['lines'])) and shown['lines']


async def test_the_draft_of_a_correction_keeps_everything_and_a_replaced_statement_too(
        client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    original = await finalized(api, m3_seed)
    correction = (await api.post(f'/api/settlements/{original}/correction')).json()['id']
    await attest_fixture(api, 'settlement', correction, ADVANCES)
    assert (await api.post(f'/api/settlements/{correction}/compute', json=_extras_for_exit(m3_seed))).status_code == 200
    before = [await frozen(migrator_session, each) for each in (original, correction)]
    for run in (correction, original):
        answer = await api.delete(f'/api/settlements/{run}')
        assert answer.status_code == 409, answer.text
        assert answer.json()['detail']['code'] == ('SETTLEMENT_DELETE_CORRECTION' if run == correction else 'SETTLEMENT_DELETE_NOT_DRAFT')
    assert [await frozen(migrator_session, each) for each in (original, correction)] == before
    assert before[0]['coverage'] and before[1]['coverage'] and before[1]['receipts'] and before[1]['lines']


async def link_payment(seed, run, status):
    """A payment of the lease that names the draft, written the way the payment form does it (draft) or after booking."""
    bank, payment = uuid.uuid4(), uuid.uuid4()
    ids = {'bank': bank, 'org': seed['org_a_id'], 'property': seed['property']}
    await mutate(text("""INSERT INTO bank_account(id,organization_id,property_id,account_type,label)
        VALUES (:bank,:org,:property,'LAUFEND','Konto Entwurf')"""), ids)
    booked = status == 'booked'
    await mutate(text("""INSERT INTO payment(id,organization_id,bank_account_id,property_id,direction,amount,value_date,
        payment_type,tenant_profile_id,lease_agreement_id,period_year,settlement_run_id,status,booked_at,booked_by)
        VALUES (:payment,:org,:bank,:property,'IN',100.00,'2026-01-15','NACHZAHLUNG',:tenant,:lease,2025,:run,:status,
        :booked_at,:booked_by)"""),
        {**ids, 'payment': payment, 'tenant': seed['tp_a'], 'lease': seed['lease_a'], 'run': uuid.UUID(run), 'status': status,
         'booked_at': datetime.now(timezone.utc) if booked else None, 'booked_by': seed['user_a_admin_id'] if booked else None})
    return payment


@pytest.mark.parametrize('status', ['draft', 'booked'])
@pytest.mark.parametrize('state', ['pristine', 'calculated'])
async def test_a_draft_that_a_payment_names_stays_and_says_so(client_a_admin, migrator_session, m3_seed, state, status):
    api = client_a_admin
    run = await prepared_draft(api, m3_seed, state)
    payment = await link_payment(m3_seed, run, status)
    url = f'/api/settlements/{run}'
    row = text('SELECT to_jsonb(p) FROM payment p WHERE id=:payment')
    paid = (await migrator_session.execute(row, {'payment': payment})).scalar_one()
    before = await frozen(migrator_session, run)
    assert (await api.get(url)).json()['delete_restriction'] == PAYMENT
    answer = await api.delete(url)
    assert answer.status_code == 409, answer.text
    assert answer.json()['detail'] == PAYMENT
    assert (await api.get(url)).json()['status'] == 'draft'
    assert await frozen(migrator_session, run) == before
    assert (await migrator_session.execute(row, {'payment': payment})).scalar_one() == paid
    assert tuple(await counts(migrator_session, run))[2] == 0


async def test_the_database_refuses_a_draft_a_payment_names_even_when_the_application_does_not(
        client_a_admin, app_rw_session, migrator_session, m3_seed, monkeypatch):
    from app.services.settlement_service import SettlementService
    api = client_a_admin
    run = await prepared_draft(api, m3_seed, 'calculated')
    await link_payment(m3_seed, run, 'booked')
    before = await frozen(migrator_session, run)

    async def nothing_known(self, run):
        return None
    monkeypatch.setattr(SettlementService, 'discard_restriction', nothing_known)
    answer = await api.delete(f'/api/settlements/{run}')
    assert answer.status_code == 409, answer.text
    assert answer.json()['detail'] == PAYMENT
    assert await frozen(migrator_session, run) == before
    # Straight at the table, as the application's own role: the same refusal, and the evidence is still there.
    await app_rw_session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
        {'org': str(m3_seed['org_a_id']), 'actor': str(m3_seed['user_a_admin_id'])})
    with pytest.raises(DBAPIError) as refused:
        async with app_rw_session.begin_nested():
            await app_rw_session.execute(text('DELETE FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(run)})
    assert (refused.value.orig.sqlstate, refused.value.orig.__cause__.constraint_name) == ('23514', 'settlement_delete_has_payment')
    assert await frozen(migrator_session, run) == before


async def bind_to_circle(seed, run, label='Reviewed rental'):
    """Put the draft in its own Abrechnungskreis: the assignment is an immutable binding. Drafts are created before."""
    ids = {'org': seed['org_a_id'], 'actor': seed['user_a_admin_id'], 'property': seed['property'],
           'run': uuid.UUID(run), 'scope': uuid.uuid4(), 'label': label}
    await mutate(text("""INSERT INTO accounting_scope
        (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
        VALUES (:scope,:org,:property,'MIET',:label,'2025-01-01',true,'REVIEWED',:actor)"""), ids)
    await mutate(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:scope,:actor,ARRAY['read','prepare'],:actor,'Reviewed rental access')"""), ids)
    await mutate(text("""INSERT INTO accounting_scope_binding
        (organization_id,property_id,scope_id,settlement_run_id,origin,reason,reviewed_by)
        VALUES (:org,:property,:scope,:run,'REVIEWED','Reviewed draft context',:actor)"""), ids)
    return ids['scope']


async def test_a_draft_in_an_abrechnungskreis_is_deleted_and_the_circle_and_its_siblings_stay(
        client_a_admin, migrator_session, m3_seed):
    api = client_a_admin
    run = await prepared_draft(api, m3_seed, 'calculated', 'lease_a')
    sibling = await prepared_draft(api, m3_seed, 'calculated', 'lease_b')
    scope = await bind_to_circle(m3_seed, run, 'Circle one')
    sibling_scope = await bind_to_circle(m3_seed, sibling, 'Circle two')
    before = await frozen(migrator_session, sibling)
    assert (await evidence(migrator_session, run))[3] == 1 and before['bindings']
    url = f'/api/settlements/{run}'
    assert (await api.get(url)).json().get('delete_restriction') is None
    answer = await api.delete(url)
    assert answer.status_code == 204, answer.text
    assert await traces(migrator_session, run) == []
    assert tuple(await counts(migrator_session, run)) == (0, 0, 1)
    # The circle itself (its definition and the grant) is not the draft's: it stays, as does the sibling circle's draft.
    assert (await migrator_session.execute(text('SELECT count(*) FROM accounting_scope WHERE id=:scope'), {'scope': scope})).scalar_one() == 1
    assert (await migrator_session.execute(text('SELECT count(*) FROM scope_grant WHERE scope_id=:scope'), {'scope': scope})).scalar_one() == 1
    assert await frozen(migrator_session, sibling) == before
    assert sibling_scope != scope


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('delete_first', [True, False])
@pytest.mark.parametrize('state', ['confirmed', 'calculated'])
async def test_a_delete_and_a_finalize_at_once_leave_a_gone_draft_or_a_complete_statement(
        client_a_admin, migrator_session, m3_seed, state, delete_first):
    api = client_a_admin
    run = await prepared_draft(api, m3_seed, state)
    url = f'/api/settlements/{run}'
    calls = [api.delete(url), api.post(url + '/finalize', json=_extras_for_exit(m3_seed))]
    answers = await asyncio.gather(*(calls if delete_first else calls[::-1]))
    deleted, finalize = answers if delete_first else answers[::-1]
    # Either the draft is gone and finalizing finds nothing, or it is finalized and the delete is refused: never a 500.
    assert (deleted.status_code, finalize.status_code) in {(204, 404), (409, 200)}, (deleted.text, finalize.text)
    if deleted.status_code == 204:
        assert await traces(migrator_session, run) == []
        assert tuple(await counts(migrator_session, run)) == (0, 0, 1)
    else:
        assert deleted.json()['detail']['code'] == 'SETTLEMENT_DELETE_NOT_DRAFT'
        coverage, receipts, _, _, lines = await evidence(migrator_session, run)
        assert coverage >= 1 and receipts >= 1 and lines > 0
        shown = (await api.get(url)).json()
        assert shown['status'] == 'finalized' and shown['snapshot_sha256'] and len(shown['lines']) == lines
        assert tuple(await counts(migrator_session, run)) == (1, lines, 0)


@pytest.mark.parametrize('delete_first', [True, False])
async def test_a_delete_and_a_calculation_at_once_leave_no_receipt_of_a_deleted_draft(
        client_a_admin, migrator_session, m3_seed, delete_first):
    api = client_a_admin
    run = await prepared_draft(api, m3_seed, 'confirmed')
    url = f'/api/settlements/{run}'
    calls = [api.delete(url), api.post(url + '/compute', json=_extras_for_exit(m3_seed))]
    answers = await asyncio.gather(*(calls if delete_first else calls[::-1]))
    deleted, computed = answers if delete_first else answers[::-1]
    assert (deleted.status_code, computed.status_code) in {(204, 404), (204, 200)}, (deleted.text, computed.text)
    assert await traces(migrator_session, run) == []
    assert (await api.get(url)).status_code == 404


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


@pytest.mark.engine_m4_20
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
