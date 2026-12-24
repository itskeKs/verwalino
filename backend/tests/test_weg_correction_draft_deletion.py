"""The correction draft of a WEG statement is deleted for good; the statement it corrects stands as before (#1116).

A correction of a finalized Jahresabrechnung or Vermögensbericht is a draft that the finalized statement names in
`superseded_by_id`. The rule of `DELETE /api/weg-settlements/{id}` refused every such draft, so a correction begun by
mistake kept the year for good. The draft is working data (owner decision of 2026-11-30 on #556): its confirmation, its
receipts, its computed lines and its Abrechnungskreis assignment go with it; the finalized original is not touched but for
the pointer that named the draft. Expected values come from the domain: a deleted draft leaves nothing but one audit event,
and what was finalized is byte-identical to what it was before the correction was begun.
"""
import asyncio
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.repositories.weg_statement_chain import standing_sql
from tests.conftest import MIGRATOR_URL
from tests.financial_coverage_helpers import attest_fixture
from tests.test_m4_weg import _seed_weg
from tests.test_reserve_ledger import (
    CORRECTION_LEDGER_LINK_AND_BOTH, CORRECTION_LEDGER_LINK_AND_REDUCE, CORRECTION_LEDGER_LINK_ONLY, CORRECTION_LEDGER_REDUCE,
    PAYMENT_LINK_SENTENCE, add_entry, finalize, ledger_of, own_rows, paid, payment, reserve_world, take_back, take_back_world)
from tests.test_scoped_account_statements import mutate
from tests.test_weg_draft_deletion import asset_draft
from tests.test_weg_standing_statement import correction

pytestmark = pytest.mark.asyncio

WEG, REPORT = 'WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT'
NOT_DRAFT = {'code': 'SETTLEMENT_DELETE_NOT_DRAFT', 'message': 'Nur nicht ersetzte Entwürfe können gelöscht werden.'}
LEDGER = {'code': 'SETTLEMENT_DELETE_HAS_LEDGER',
          'message': 'Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.'}
BOOKINGS = {'code': 'SETTLEMENT_DELETE_HAS_BOOKINGS', 'message': 'Entwürfe mit Buchungen können nicht gelöscht werden.'}


def asset_values(w):
    return {'bank_balances': [
        {'bank_account_id': w['bank_giro'], 'label': 'Girokonto', 'account_type': 'LAUFEND', 'balance': '1234.56'},
        {'bank_account_id': w['bank_ruecklage'], 'label': 'Rücklagenkonto', 'account_type': 'RUECKLAGE', 'balance': '0.00'}],
        'receivables': [{'label': 'Offene Forderung', 'amount': '78.90'}],
        'payables': [{'label': 'Offene Verbindlichkeit', 'amount': '34.56'}]}


def values_of(w, kind):
    return paid(w) if kind == WEG else asset_values(w)


def action(kind, run, step):
    return f"/api/weg-settlements/{'asset-reports/' if kind == REPORT else ''}{run}/{step}"


async def finalized_original(api, seed, kind):
    """A finalized statement of 2025 whose period holds a booked Hausgeld payment: the cash it counted stays with it."""
    w = await reserve_world(api, seed)
    await payment(api, w, '100.00', kind='HAUSGELD_VORSCHUSS')
    await finalize(api, w)
    if kind == WEG:
        return w, w['run']
    run = await asset_draft(api, w, 2025)
    await attest_fixture(api, 'settlement', run, asset_values(w))
    answer = await api.post(action(kind, run, 'finalize'), json=asset_values(w))
    assert answer.status_code == 200, answer.text
    return w, run


async def confirm(api, w, kind, run):
    await attest_fixture(api, 'settlement', run, values_of(w, kind))


async def calculate(api, w, kind, run):
    await confirm(api, w, kind, run)
    answer = await api.post(action(kind, run, 'compute'), json=values_of(w, kind))
    assert answer.status_code == 200, answer.text
    return answer.json()


async def frozen(session, run):
    """What a finalized statement is: its row but for the pointer's timestamp, its lines and the evidence that hangs on it."""
    row = (await session.execute(text("""SELECT to_jsonb(r)-'updated_at' AS run,
        (SELECT jsonb_agg(to_jsonb(l) ORDER BY l.id) FROM settlement_line l WHERE l.settlement_run_id=r.id) AS lines,
        (SELECT count(*) FROM coverage_declaration d WHERE d.settlement_run_id=r.id) AS coverage,
        (SELECT count(*) FROM financial_computation_receipt c WHERE c.settlement_run_id=r.id) AS receipts,
        (SELECT count(*) FROM financial_computation_attestation a WHERE a.subject_kind='settlement_run' AND a.subject_id=r.id) AS attestations,
        (SELECT count(*) FROM accounting_scope_binding b WHERE b.settlement_run_id=r.id) AS bindings
        FROM settlement_run r WHERE r.id=:run"""), {'run': uuid.UUID(run)})).one()
    return dict(row._mapping)


async def working_data(session, run):
    """What hangs on a draft: lines, confirmations, receipts, attestations, assignments and its row itself."""
    return tuple((await session.execute(text("""SELECT
        (SELECT count(*) FROM settlement_run WHERE id=:run),
        (SELECT count(*) FROM settlement_line WHERE settlement_run_id=:run),
        (SELECT count(*) FROM coverage_declaration WHERE settlement_run_id=:run),
        (SELECT count(*) FROM financial_computation_receipt WHERE settlement_run_id=:run),
        (SELECT count(*) FROM financial_computation_attestation WHERE subject_kind='settlement_run' AND subject_id=:run),
        (SELECT count(*) FROM accounting_scope_binding WHERE settlement_run_id=:run)"""), {'run': uuid.UUID(run)})).one())


async def pointer(session, run):
    return await session.scalar(text('SELECT superseded_by_id FROM settlement_run WHERE id=:run'), {'run': uuid.UUID(run)})


async def deletion_events(session, run):
    return (await session.execute(text("""SELECT payload_diff FROM audit_event
        WHERE entity_id=:run AND action='settlement.draft.deleted'"""), {'run': uuid.UUID(run)})).scalars().all()


async def ledger_entry(seed, w, run):
    """An entry of its own in the reserve ledger of a draft: a manual correction of the contribution of a unit.

    The application books one only against Hausgeld that the year still leaves room for, which a correction draft of a year
    whose payments the statement already counted does not; the row is written with the guard of the table out of the way for
    this one transaction, as the tests of the ledger reproduce the retained rows of older data.
    """
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_user_id',:actor,true),set_config('app.current_org_id',:org,true)"),
                                     {'actor': str(seed['user_a_admin_id']), 'org': str(seed['org_a_id'])})
            await connection.execute(text('ALTER TABLE reserve_ledger_entry DISABLE TRIGGER guard_reserve_ledger'))
            await connection.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,unit_id,created_by)
                VALUES (:org,:property,:run,'2025-12-31','CONTRIBUTION',1,'Geprüfte Zuführungskorrektur',:unit,:actor)"""),
                {'org': seed['org_a_id'], 'property': uuid.UUID(w['property']), 'run': uuid.UUID(run),
                 'unit': uuid.UUID(w['u1']), 'actor': seed['user_a_admin_id']})
            await connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
            await connection.execute(text('ALTER TABLE reserve_ledger_entry ENABLE ALWAYS TRIGGER guard_reserve_ledger'))
    finally:
        await engine.dispose()


def pdf_of(kind, run):
    return action(kind, run, 'pdf')


# ---------------------------------------------------------------------------
# What the user sees: the user check of #1116
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_19
@pytest.mark.parametrize('kind,state', [
    (WEG, 'created'), (WEG, 'confirmed'), (WEG, 'calculated'), (REPORT, 'calculated')])
async def test_a_correction_draft_is_deleted_and_the_statement_it_corrects_is_as_before(
        client_a_admin, migrator_session, seed_data, kind, state):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, kind)
    url = f'/api/weg-settlements/{original}'
    shown = (await api.get(url)).json()
    pdf = (await api.get(pdf_of(kind, original))).content
    before = await frozen(migrator_session, original)
    draft = await correction(api, original)
    if state == 'confirmed':
        await confirm(api, w, kind, draft)
    elif state == 'calculated':
        # The page replaces its run by the answer of every action, so the answer of a calculation names what the draft corrects too.
        assert (await calculate(api, w, kind, draft))['corrected_run_id'] == original
    assert (await api.get(url)).json()['superseded_by_id'] == draft
    working = await working_data(migrator_session, draft)
    assert working[0] == 1 and (working[1:3] != (0, 0)) is (state != 'created') and (working[3] > 0) is (state == 'calculated')
    shown_draft = (await api.get(f'/api/weg-settlements/{draft}')).json()
    assert shown_draft['delete_restriction'] is None and shown_draft['corrected_run_id'] == original

    answer = await api.delete(f'/api/weg-settlements/{draft}')
    assert answer.status_code == 204, answer.text
    assert answer.content == b''

    # Nothing of the draft is left but one audit event that names the draft, its period and what it corrected.
    assert (await api.get(f'/api/weg-settlements/{draft}')).status_code == 404
    assert await working_data(migrator_session, draft) == (0, 0, 0, 0, 0, 0)
    assert await deletion_events(migrator_session, draft) == [{
        'run_type': kind, 'property_id': w['property'], 'period_start': '2025-01-01', 'period_end': '2025-12-31',
        'corrected_run_id': original}]
    # The original is as it was before the correction was begun: row, digest, lines, evidence, PDF and the API's answer.
    assert (await api.get(url)).json() == shown
    assert await frozen(migrator_session, original) == before
    assert before['run']['superseded_by_id'] is None
    assert (await api.get(pdf_of(kind, original))).content == pdf
    listed = await api.get('/api/weg-settlements', params={'property_id': w['property'], 'run_type': kind})
    assert [row['id'] for row in listed.json()] == [original]
    # The correction can be begun again.
    again = await correction(api, original)
    assert again != draft
    assert (await api.get(url)).json()['superseded_by_id'] == again


@pytest.mark.engine_m4_20
async def test_the_statement_it_corrects_survives_the_deletion_of_its_second_correction_draft_too(
        client_a_admin, migrator_session, seed_data):
    """Begin, delete, begin again, delete again: the original is the same each time."""
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    before = await frozen(migrator_session, original)
    for _ in range(2):
        draft = await correction(api, original)
        await calculate(api, w, WEG, draft)
        assert (await api.delete(f'/api/weg-settlements/{draft}')).status_code == 204
        assert await frozen(migrator_session, original) == before


# ---------------------------------------------------------------------------
# Still refused, with their codes and sentences, and nothing is deleted
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
async def test_a_finalized_correction_cannot_be_deleted(client_a_admin, migrator_session, seed_data):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    done = await correction(api, original)
    await finalize(api, {**w, 'run': done})
    before = (await frozen(migrator_session, original), await frozen(migrator_session, done))
    for url in (f'/api/weg-settlements/{done}', f'/api/weg-settlements/{original}'):
        assert (await api.get(url)).json()['delete_restriction'] == NOT_DRAFT
        answer = await api.delete(url)
        assert answer.status_code == 409, answer.text
        assert answer.json()['detail'] == NOT_DRAFT
    assert (await frozen(migrator_session, original), await frozen(migrator_session, done)) == before


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('kind', [WEG, REPORT])
async def test_a_correction_draft_with_reserve_ledger_entries_of_its_own_stays_and_says_how_to_go_on(
        client_a_admin, migrator_session, seed_data, kind):
    """#1137: the code stays `SETTLEMENT_DELETE_HAS_LEDGER`; the sentence of a correction draft names the way on."""
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, kind)
    draft = await correction(api, original)
    await calculate(api, w, kind, draft)
    await ledger_entry(seed_data, w, draft)
    before = await working_data(migrator_session, draft)
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['delete_restriction'] == CORRECTION_LEDGER_REDUCE
    answer = await api.delete(f'/api/weg-settlements/{draft}')
    assert (answer.status_code, answer.json()['detail']) == (409, CORRECTION_LEDGER_REDUCE)
    assert await working_data(migrator_session, draft) == before
    assert await pointer(migrator_session, original) == uuid.UUID(draft)


@pytest.mark.engine_m4_20
async def test_the_sentence_of_a_correction_draft_names_each_step_the_ledger_offers_and_each_of_them_works(client_a_admin, seed_data):
    """#1178: a draft with an Entnahmekorrektur, a Sonstige Korrektur, a Zuführungskorrektur and a link of a booked payment (FUNDING).

    The sentence names „Korrektur zurücknehmen“ (the first two) and „Korrektur ändern / löschen“ (the third) while an entry offers
    them, and that the link stays and the draft can only be finalized with it. Each step it names is taken here and works; the link
    is refused as the sentence says; what an entry no longer offers is no longer named.
    """
    api = client_a_admin
    w = await take_back_world(api, seed_data)
    draft = w['draft']
    withdrawal = await add_entry(api, w, draft, 'WITHDRAWAL', '100.00')
    adjustment = await add_entry(api, w, draft, 'ADJUSTMENT', '-50.00')
    await ledger_entry(seed_data, w, draft)
    evidence = {'reserve_cost_entry_id': w['cost'], 'reserve_register_entry_id': w['register']}
    cash = await payment(api, w, '300.00', kind='RUECKLAGENENTNAHME', direction='OUT', evidence=evidence)
    link = await api.post(f'/api/weg-settlements/{draft}/reserve-ledger/overrides', json={
        'component': 'FUNDING', 'amount': '0.00', 'reason': 'Ausgeführte Reparatur', 'payment_id': cash,
        'cost_entry_id': w['cost'], 'register_entry_id': w['register']})
    assert link.status_code == 201, link.text

    async def restriction():
        return (await api.get(f'/api/weg-settlements/{draft}')).json()['delete_restriction']

    # Every own correction carries a button; the link of the payment carries none.
    own = own_rows(await ledger_of(api, draft))
    assert sorted((row['component'], row['can_take_back']) for row in own) == [
        ('ADJUSTMENT', True), ('CONTRIBUTION', True), ('WITHDRAWAL', True)]
    contribution = next(row['id'] for row in own if row['component'] == 'CONTRIBUTION')
    assert await restriction() == CORRECTION_LEDGER_LINK_AND_BOTH
    deleted = await api.delete(f'/api/weg-settlements/{draft}')
    assert (deleted.status_code, deleted.json()['detail']) == (409, CORRECTION_LEDGER_LINK_AND_BOTH)

    for entry in (adjustment, withdrawal):
        assert (await take_back(api, draft, entry)).status_code == 201
    assert await restriction() == CORRECTION_LEDGER_LINK_AND_REDUCE
    assert (await take_back(api, draft, contribution)).status_code == 201
    assert await restriction() == CORRECTION_LEDGER_LINK_ONLY

    # What is left is the link, and the page refuses it with the words of the sentence.
    refused = await api.post(f'/api/weg-settlements/{draft}/reserve-ledger/overrides/{link.json()["id"]}/delete', json={'reason': 'Versehentlich'})
    assert (refused.status_code, refused.json()['detail']['message']) == (422, PAYMENT_LINK_SENTENCE)
    deleted = await api.delete(f'/api/weg-settlements/{draft}')
    assert (deleted.status_code, deleted.json()['detail']) == (409, CORRECTION_LEDGER_LINK_ONLY)


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('kind', [WEG, REPORT])
async def test_an_ordinary_draft_with_reserve_ledger_entries_keeps_the_sentence_of_every_weg_draft(client_a_admin, seed_data, kind):
    """An ordinary draft corrects no statement, so "finalize the correction" would be no advice: it keeps its sentence (#1137)."""
    api = client_a_admin
    if kind == WEG:
        run = (await reserve_world(api, seed_data))['run']
    else:
        run = await asset_draft(api, _seed_weg(seed_data), 2025)
    opening = await api.post(f'/api/weg-settlements/{run}/reserve-ledger/overrides', json={
        'component': 'OPENING', 'amount': '1.00', 'reason': 'Geprüfter Anfangsbestand'})
    assert opening.status_code == 201, opening.text
    shown = (await api.get(f'/api/weg-settlements/{run}')).json()
    assert shown['corrected_run_id'] is None and shown['delete_restriction'] == LEDGER
    answer = await api.delete(f'/api/weg-settlements/{run}')
    assert (answer.status_code, answer.json()['detail']) == (409, LEDGER)
    assert (await api.get(f'/api/weg-settlements/{run}')).status_code == 200


@pytest.mark.engine_m4_20
async def test_a_correction_draft_that_a_payment_names_stays_and_says_why(client_a_admin, migrator_session, seed_data):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    draft = await correction(api, original)
    await calculate(api, w, WEG, draft)
    await mutate(text("""INSERT INTO payment(organization_id,bank_account_id,property_id,direction,amount,value_date,payment_type,
        owner_profile_id,status,settlement_run_id) VALUES (:org,:bank,:property,'IN',10,'2025-03-01','HAUSGELD_VORSCHUSS',:owner,'draft',:run)"""),
        {'org': seed_data['org_a_id'], 'bank': uuid.UUID(w['bank_giro']), 'property': uuid.UUID(w['property']),
         'owner': uuid.UUID(w['owner_a']), 'run': uuid.UUID(draft)})
    before = await working_data(migrator_session, draft)
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['delete_restriction'] == BOOKINGS
    answer = await api.delete(f'/api/weg-settlements/{draft}')
    assert (answer.status_code, answer.json()['detail']) == (409, BOOKINGS)
    assert await working_data(migrator_session, draft) == before
    assert await pointer(migrator_session, original) == uuid.UUID(draft)


@pytest.mark.engine_m4_20
async def test_the_bookings_of_the_period_do_not_keep_a_correction_draft_but_keep_an_ordinary_draft(
        client_a_admin, seed_data):
    """The period's cash belongs to the finalized statement; an ordinary draft of the period still says it has bookings."""
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    draft = await correction(api, original)
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['delete_restriction'] is None
    other = _seed_weg(seed_data)
    ordinary = await asset_draft(api, other, 2025)
    await payment(api, other, '100.00', kind='HAUSGELD_VORSCHUSS')
    assert (await api.get(f'/api/weg-settlements/{ordinary}')).json()['delete_restriction'] == BOOKINGS


@pytest.mark.engine_m4_20
async def test_an_ordinary_draft_with_evidence_is_still_refused(client_a_admin, seed_data):
    """Only a correction draft is deleted with its confirmation and results: the owner decision names exactly that."""
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await attest_fixture(api, 'settlement', w['run'], paid(w))
    answer = await api.delete(f"/api/weg-settlements/{w['run']}")
    assert (answer.status_code, answer.json()['detail']['code']) == (409, 'SETTLEMENT_DELETE_HAS_EVIDENCE')


@pytest.mark.engine_m4_20
async def test_another_organization_and_another_run_type_find_nothing_to_delete(
        client_a_admin, client_b_admin, client_a_readonly, migrator_session, seed_data):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    draft = await correction(api, original)
    await calculate(api, w, WEG, draft)
    before = await working_data(migrator_session, draft)
    for path in (f'/api/weg-settlements/{draft}', f'/api/weg-settlements/asset-reports/{draft}'):
        assert (await client_b_admin.delete(path)).status_code == 404
        assert (await client_a_readonly.delete(path)).status_code == 403
    # A Jahresabrechnung through the route of the Vermögensbericht, and a tenant statement through the WEG route.
    assert (await api.delete(f'/api/weg-settlements/asset-reports/{draft}')).status_code == 404
    assert (await api.delete(f'/api/weg-settlements/{uuid.uuid4()}')).status_code == 404
    assert await working_data(migrator_session, draft) == before
    assert await pointer(migrator_session, original) == uuid.UUID(draft)
    assert (await client_b_admin.get(f'/api/weg-settlements/{draft}')).status_code == 404


async def test_a_tenant_statement_is_not_deleted_through_the_weg_route(client_a_admin, seed_data):
    from tests.test_m3_settlement import _seed_m3
    from tests.test_settlement_draft_discard import draft
    run = await draft(client_a_admin, _seed_m3(seed_data))
    assert (await client_a_admin.delete(f'/api/weg-settlements/{run}')).status_code == 404
    assert (await client_a_admin.get(f'/api/settlements/{run}')).status_code == 200


# ---------------------------------------------------------------------------
# A chain of corrections: only the newest member, a draft, goes
# ---------------------------------------------------------------------------
async def standing(session, property_id):
    return (await session.execute(text(f"""SELECT id FROM settlement_run WHERE property_id=:property AND run_type='WEG_JAHRESABRECHNUNG'
        AND {standing_sql('settlement_run')}"""), {'property': uuid.UUID(property_id)})).scalars().all()


@pytest.mark.engine_m4_20
async def test_in_a_chain_of_corrections_only_the_draft_goes_and_the_finalized_correction_stands_again(
        client_a_admin, migrator_session, seed_data):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    first = await correction(api, original)
    await finalize(api, {**w, 'run': first})
    second = await correction(api, first)
    await calculate(api, w, WEG, second)
    assert await standing(migrator_session, w['property']) == [uuid.UUID(first)]  # the draft stands for nothing
    before = (await frozen(migrator_session, original), await frozen(migrator_session, first))
    assert before[0]['run']['superseded_by_id'] == first
    shown = (await api.get(f'/api/weg-settlements/{second}')).json()
    assert shown['corrected_run_id'] == first and shown['delete_restriction'] is None

    assert (await api.delete(f'/api/weg-settlements/{second}')).status_code == 204
    assert await working_data(migrator_session, second) == (0, 0, 0, 0, 0, 0)
    # Only the pointer of the finalized correction went; the chain before it is as it was.
    after = (await frozen(migrator_session, original), await frozen(migrator_session, first))
    assert after[0] == before[0]
    assert after[1]['run'] == {**before[1]['run'], 'superseded_by_id': None}
    assert {key: value for key, value in after[1].items() if key != 'run'} == {
        key: value for key, value in before[1].items() if key != 'run'}
    assert await standing(migrator_session, w['property']) == [uuid.UUID(first)]
    assert (await api.get(f'/api/weg-settlements/{first}')).json()['superseded_by_id'] is None
    assert (await api.get(f'/api/weg-settlements/{original}')).json()['superseded_by_id'] == first
    assert await correction(api, first) != second


# ---------------------------------------------------------------------------
# One wins under the financial-inputs lock
# ---------------------------------------------------------------------------
async def under_the_lock(seed, *requests):
    """Hold the organization's financial-inputs lock elsewhere, start the requests, wait until all queue, then let go."""
    import asyncpg
    connection = await asyncpg.connect(os.environ['HV_DATABASE_URL_SYNC'])
    tasks = []
    try:
        async with connection.transaction():
            await connection.execute("""SELECT pg_advisory_xact_lock_shared(hashtextextended('scope-acl:'||$1,0)),
                pg_advisory_xact_lock(hashtextextended('financial-inputs:'||$1,0))""", str(seed['org_a_id']))
            tasks = [asyncio.create_task(request) for request in requests]
            waiting = 0
            for _ in range(500):
                waiting = await connection.fetchval(
                    "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted AND pid<>pg_backend_pid()")
                if waiting >= len(requests):
                    break
                await asyncio.sleep(0.01)
            assert waiting >= len(requests), 'every request queues behind the lock'
        return await asyncio.wait_for(asyncio.gather(*tasks), timeout=60)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await connection.close()


@pytest.mark.engine_m4_20
async def test_deleting_and_creating_a_correction_at_once_leave_one_consistent_state(
        client_a_admin, migrator_session, seed_data):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    draft = await correction(api, original)
    await calculate(api, w, WEG, draft)
    deleted, created = await under_the_lock(
        seed_data, api.delete(f'/api/weg-settlements/{draft}'), api.post(f'/api/settlements/{original}/correction'))
    assert deleted.status_code == 204, deleted.text
    assert await working_data(migrator_session, draft) == (0, 0, 0, 0, 0, 0)
    if created.status_code == 201:  # the deletion came first: the new draft is the one the original names
        assert created.json()['id'] != draft
        assert await pointer(migrator_session, original) == uuid.UUID(created.json()['id'])
        assert (await working_data(migrator_session, created.json()['id']))[0] == 1
    else:  # the creation came first and found the draft: nothing was created, the pointer was cleared by the deletion
        assert created.status_code == 409, created.text
        assert await pointer(migrator_session, original) is None
    corrections = await migrator_session.scalar(text("SELECT count(*) FROM settlement_run WHERE property_id=:property AND status='draft'"),
                                                {'property': uuid.UUID(w['property'])})
    assert corrections == (1 if created.status_code == 201 else 0)


@pytest.mark.engine_m4_20
async def test_deleting_and_finalizing_a_correction_draft_at_once_leave_one_consistent_state(
        client_a_admin, migrator_session, seed_data):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    draft = await correction(api, original)
    await calculate(api, w, WEG, draft)
    deleted, finalized = await under_the_lock(
        seed_data, api.delete(f'/api/weg-settlements/{draft}'),
        api.post(f'/api/weg-settlements/{draft}/finalize', json=paid(w)))
    if deleted.status_code == 204:  # the deletion came first: there is nothing left to finalize
        assert finalized.status_code == 404, finalized.text
        assert await working_data(migrator_session, draft) == (0, 0, 0, 0, 0, 0)
        assert await pointer(migrator_session, original) is None
    else:  # the finalization came first: a finalized correction is never deleted
        assert (deleted.status_code, deleted.json()['detail']) == (409, NOT_DRAFT)
        assert finalized.status_code == 200, finalized.text
        assert await pointer(migrator_session, original) == uuid.UUID(draft)
        assert (await api.get(f'/api/weg-settlements/{draft}')).json()['status'] == 'finalized'


# ---------------------------------------------------------------------------
# Abrechnungskreise: the assignment of the draft goes, the circle and the original's assignment stay
# ---------------------------------------------------------------------------
async def classified_circle(seed, w, *, whole=True, capabilities=('read', 'prepare', 'confirm', 'approve', 'export')):
    """Assign everything the property has (banks, payments, costs, the plan and every statement) to one reviewed WEG circle, a part
    of the property for `whole=False`, so that the statements in it can be calculated; a correction begun afterwards is assigned
    to it by the application. The circle of `tests.strict_finance_fixture` with a choice of the part and of the rights."""
    ids = {'org': seed['org_a_id'], 'actor': seed['user_a_admin_id'], 'property': uuid.UUID(w['property']), 'scope': uuid.uuid4(),
           'unit': uuid.UUID(w['u1']), 'owner': uuid.UUID(w['owner_a']), 'capabilities': list(capabilities), 'whole': whole}
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as db:
            await db.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
                VALUES(:scope,:org,:property,'WEG','Reviewed WEG circle','1900-01-01',:whole,'REVIEWED',:actor)"""), ids)
            if not whole:
                await db.execute(text("""INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id,owner_profile_id)
                    VALUES(:org,:scope,:property,:unit,:owner)"""), ids)
            for table in ['bank_account', 'payment', 'cost_entry', 'economic_plan', 'settlement_run']:
                extra = ',payment_bank_account_id' if table == 'payment' else ''
                value = ',r.bank_account_id' if table == 'payment' else ''
                await db.execute(text(f"""INSERT INTO accounting_scope_binding(organization_id,property_id,scope_id,{table}_id,origin,reason,reviewed_by{extra})
                    SELECT :org,:property,:scope,r.id,'REVIEWED','Reviewed assignment',:actor{value}
                    FROM {table} r WHERE r.organization_id=:org AND r.property_id=:property
                    AND NOT EXISTS(SELECT 1 FROM accounting_scope_binding b WHERE b.organization_id=:org AND b.{table}_id=r.id)"""), ids)
            await db.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
                VALUES(:org,:scope,:actor,:capabilities,:actor,'Reviewed WEG access')"""), ids)
    finally:
        await engine.dispose()
    return ids['scope']


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('whole', [True, False], ids=['whole-property', 'part-of-the-property'])
async def test_a_calculated_correction_draft_in_an_abrechnungskreis_is_deleted_and_the_circle_and_the_original_stay(
        client_a_admin, migrator_session, seed_data, whole):
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    scope = await classified_circle(seed_data, w, whole=whole)
    before = await frozen(migrator_session, original)
    assert before['bindings'] == 1
    draft = await correction(api, original)
    # The application assigns the correction to the circle of the statement it corrects.
    assert (await working_data(migrator_session, draft))[5] == 1
    if whole:
        await calculate(api, w, WEG, draft)
    else:  # the plan's Hausgeld of the unit outside the part cannot be read in it: the draft is confirmed, not calculated
        await confirm(api, w, WEG, draft)
    working = await working_data(migrator_session, draft)
    assert min(working) >= 1 if whole else min(working[2], working[5]) >= 1, 'the confirmation and the assignment, and the results of a whole circle'
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['delete_restriction'] is None
    answer = await api.delete(f'/api/weg-settlements/{draft}')
    assert answer.status_code == 204, answer.text
    assert await working_data(migrator_session, draft) == (0, 0, 0, 0, 0, 0)
    assert await frozen(migrator_session, original) == before
    assert await migrator_session.scalar(text('SELECT count(*) FROM accounting_scope WHERE id=:scope'), {'scope': scope}) == 1
    assert await migrator_session.scalar(text('SELECT count(*) FROM scope_grant WHERE scope_id=:scope'), {'scope': scope}) == 1
    assert await correction(api, original) != draft


@pytest.mark.engine_m4_20
async def test_deleting_a_correction_draft_asks_for_the_capability_that_creating_it_asked_for(
        client_a_admin, migrator_session, seed_data):
    """A circle's member who may prepare but not approve cannot undo the correction of a finalized statement."""
    api = client_a_admin
    w, original = await finalized_original(api, seed_data, WEG)
    draft = await correction(api, original)
    await classified_circle(seed_data, w, capabilities=('read', 'prepare', 'confirm', 'export'))
    before = (await working_data(migrator_session, draft), await pointer(migrator_session, original))
    answer = await api.delete(f'/api/weg-settlements/{draft}')
    assert answer.status_code in (403, 404), answer.text
    assert (await working_data(migrator_session, draft), await pointer(migrator_session, original)) == before
