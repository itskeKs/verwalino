"""One standing statement per period of a WEG reserve (issue #1067).

A correction of a finalized statement sets the pointer of the statement it corrects when it is CREATED, as a draft. The
readers of a reserve's history took "no pointer" for "in force", so a year whose correction was only a draft had no
statement: the next year refused (`RESERVE_PERIOD_GAP`) or opened with 0,00 €, a second statement of the period was not
refused, and a draft correction would have copied the frozen ledger of the statement it corrects. The rule is
`app.repositories.weg_statement_chain`; its readers, the refusals and the migration 0223 are decided here on rows.
Expected values are computed by hand from the domain rules of docs/m4-weg-abrechnung.md (the split-payer rule: `R_c = min(max(R, 0),
max(Soll - H, 0))`, the correction takes `R_c + share(H) - planned reserve` out of the reserve).
"""
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace as S

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.engine.canonical import canonical_json, sha256_hex
from app.models.settlement_run import SettlementRun
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.settlement_repo import SettlementRunRepository
from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from app.services.reserve_ledger_service import ReserveLedgerService
from tests.weg_statement import statement_block
from tests.financial_coverage_helpers import attest_fixture
from tests.test_financial_scope_boundary import actor, scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_m4_weg import _create_and_finalize_plan, _seed_weg
from tests.test_reserve_ledger import finalize, paid, payment, reserve_world
from tests.test_scope_grants import scope_fixture

pytestmark = pytest.mark.asyncio

WEG, REPORT = 'WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT'
CONFLICT = {'code': 'settlement_period_conflict',
            'message': 'Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts.'}
# The 0222 body of the stored guard: the statements to check are asked for by the pointer of a correction alone.
POINTER_LINE = 'AND r.superseded_by_id IS NULL AND r.period_end<=reserve_history_access.period_end'


# ---------------------------------------------------------------------------
# The seed WEG through the API (rows exactly as the product makes them)
# ---------------------------------------------------------------------------
async def statement(api, w, year, *, plan, finalized=True):
    response = await api.post('/api/weg-settlements', json={
        'property_id': w['property'], 'economic_plan_id': plan,
        'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    run = response.json()['id']
    if finalized:
        await finalize(api, {**w, 'run': run})
    return run


async def correction(api, run):
    response = await api.post(f'/api/settlements/{run}/correction')
    assert response.status_code == 201, response.text
    return response.json()['id']


async def next_year(api, w, year=2026):
    """The finalized plan of the next year (1.200,00 € reserve, no costs) and a draft statement on it."""
    response = await api.post('/api/economic-plans', json={
        'property_id': w['property'], 'plan_year': year, 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    plan = response.json()['id']
    values = {'planned_costs': [], 'reserve_contribution_total': '1200.00'}
    await attest_fixture(api, 'economic_plan', plan, values)
    assert (await api.post(f'/api/economic-plans/{plan}/finalize', json=values)).status_code == 200
    return await statement(api, w, year, plan=plan, finalized=False)


async def ledger(api, run, *, path='weg-settlements'):
    response = await api.get(f'/api/{path}/{run}/reserve-ledger')
    assert response.status_code == 200, response.text
    return response.json()


async def report(api, w, year):
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    return response.json()['id']


async def previous_statement(session, w, start):
    """What the paid figure of the run starting at `start` reads as its predecessor, as the acting administrator."""
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true)"),
                          {'org': str(w['org_a_id']), 'actor': str(w['user_a_admin_id'])})
    return await WegPaymentYearRepository(session, w['org_a_id']).previous_statement(uuid.UUID(w['property']), None, start)


# ---------------------------------------------------------------------------
# What the user sees: issue #1067, user checks 1 to 3
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
@pytest.mark.parametrize('year_before', [True, False], ids=['2024-finalized', 'no-year-before'])
async def test_the_next_year_calculates_while_a_correction_of_the_previous_year_is_a_draft(
        client_a_admin, seed_data, app_rw_session, year_before):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    if year_before:
        before = await statement(api, w, 2024, plan=await _create_and_finalize_plan(api, w, plan_year=2024), finalized=False)
        await payment(api, w, '500.00', when='2024-03-01')
        await finalize(api, {**w, 'run': before})
    await payment(api, w, '1000.00', when='2025-03-01')
    root = await finalize(api, w)
    draft = await correction(api, w['run'])
    run = await next_year(api, w)
    # 2024 closed with 500,00 €, 2025 adds the 1.000,00 € Rücklagenanteil (planned reserve of the owner 3.600,00 €: no correction).
    current = await ledger(api, run)
    assert current['opening_balance'] == ('1500.00' if year_before else '1000.00')
    assert current['opening_source_run_id'] == w['run']
    # The paid figure and the roster read the same predecessor: the finalized 2025, whose correction is only a draft.
    previous = await previous_statement(app_rw_session, w, date(2026, 1, 1))
    assert previous is not None and (previous.period_start, previous.period_end) == (date(2025, 1, 1), date(2025, 12, 31))
    assert previous.finalized_at == datetime.fromisoformat(root['finalized_at'])
    await attest_fixture(api, 'settlement', run, paid(w))
    computed = await api.post(f'/api/weg-settlements/{run}/compute', json=paid(w))
    assert computed.status_code == 200, computed.text
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['status'] == 'draft'


@pytest.mark.engine_m4_20
async def test_the_previous_statement_of_the_next_year_is_the_finalized_root_while_its_correction_is_a_draft(
        client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    root = await finalize(api, w)
    assert await previous_statement(app_rw_session, w, date(2026, 1, 1)) is not None
    await correction(api, w['run'])
    previous = await previous_statement(app_rw_session, w, date(2026, 1, 1))
    assert previous is not None and previous.finalized_at == datetime.fromisoformat(root['finalized_at'])
    # Nothing before and nothing after: the year is the one that closes the day before the run starts.
    assert await previous_statement(app_rw_session, w, date(2025, 1, 1)) is None
    assert await previous_statement(app_rw_session, w, date(2027, 1, 1)) is None


@pytest.mark.engine_m4_20
async def test_a_second_statement_of_a_finalized_period_is_refused_while_its_correction_is_still_possible(client_a_admin, seed_data):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await finalize(api, w)
    second = {'property_id': w['property'], 'economic_plan_id': w['plan'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'}
    refused = await api.post('/api/weg-settlements', json=second)
    assert refused.status_code == 409 and refused.json()['detail'] == CONFLICT
    draft = await correction(api, w['run'])
    # While the correction is a draft the period is taken all the same; the correction itself is the way to change it.
    again = await api.post('/api/weg-settlements', json=second)
    assert again.status_code == 409 and again.json()['detail'] == CONFLICT
    assert (await api.get(f'/api/weg-settlements/{draft}')).json()['superseded_by_id'] is None
    assert (await api.get(f"/api/weg-settlements/{w['run']}")).json()['superseded_by_id'] == draft


COSTS = [('GARTENPFLEGE', 'Gartenpflege', 'UMLAGEFAEHIG'), ('WEG_VERWALTERKOSTEN', 'Verwalter', 'NICHT_UMLAGEFAEHIG')]


async def plan_without_reserve(api, w, administration, *, correction_of=None):
    """A finalized plan of 2025 with 4.000,00 € Gartenpflege, `administration` Verwalter and no reserve: Anton holds 60 % of it."""
    if correction_of:
        response = await api.post(f'/api/economic-plans/{correction_of}/correction')
    else:
        response = await api.post('/api/economic-plans', json={
            'property_id': w['property'], 'plan_year': 2025, 'period_start': '2025-01-01', 'period_end': '2025-12-31'})
    assert response.status_code == 201, response.text
    plan = response.json()['id']
    values = {'planned_costs': [{'category_code': code, 'label': label, 'planned_amount': amount, 'cost_group': group}
                                for (code, label, group), amount in zip(COSTS, ('4000.00', administration))],
              'reserve_contribution_total': '0.00'}
    await attest_fixture(api, 'economic_plan', plan, values)
    assert (await api.post(f'/api/economic-plans/{plan}/finalize', json=values)).status_code == 200
    return plan


@pytest.mark.engine_m4_20
async def test_a_draft_correction_books_its_own_reserve_share_when_the_plan_was_corrected(client_a_admin, seed_data):
    """Anton: Hausgeld 11.000,00 € and Rücklagenanteil 1.000,00 € against a Soll of 12.000,00 € (60 % of 20.000,00 €).

    Rc = min(1.000, 12.000 - 11.000) = 1.000: the whole share is credited to the Soll, so the reserve takes out -1.000,00 € and
    closes at 0,00 €. The plan is corrected to 19.000,00 €, a Soll of 11.400,00 €: Rc = min(1.000, 11.400 - 11.000) = 400, so the
    draft correction takes out -400,00 € and closes at 1.000,00 - 400,00 = 600,00 €, and Anton paid 11.000,00 + 400,00 = 11.400,00 €.
    A copy of the frozen ledger of the corrected statement would show -1.000,00 € and 0,00 €, and 600,00 € would vanish.
    """
    api = client_a_admin
    w = _seed_weg(seed_data)
    original_plan = await plan_without_reserve(api, w, '16000.00')
    run = await statement(api, w, 2025, plan=original_plan, finalized=False)
    await payment(api, w, '11000.00', kind='HAUSGELD_VORSCHUSS', when='2025-02-01')
    await payment(api, w, '1000.00', when='2025-02-01')
    await finalize(api, {**w, 'run': run})
    frozen = await ledger(api, run)
    assert (frozen['contributions_total'], frozen['closing_balance'], frozen['frozen']) == ('0.00', '0.00', True)
    # The Hausgeld carries no reserve share (the plan has no reserve): its row is 0,00 €, the Rücklagenanteil is +1.000,00 €.
    assert sorted(row['amount'] for row in frozen['entries'] if row['kind'] == 'CONTRIBUTION') == ['-1000.00', '0.00', '1000.00']
    assert [row['amount'] for row in frozen['entries'] if row.get('correction') == 'SPLIT_RESERVE'] == ['-1000.00']
    corrected_plan = await plan_without_reserve(api, w, '15000.00', correction_of=original_plan)
    draft = await correction(api, run)
    selected = await api.patch(f'/api/weg-settlements/{draft}/economic-plan', json={
        'expected_plan_id': original_plan, 'successor_id': corrected_plan, 'confirmed': True,
        'reason': 'Reviewed corrected plan'})
    assert selected.status_code == 200, selected.text
    own = await ledger(api, draft)
    assert own['frozen'] is False and own['opening_balance'] == '0.00'
    assert sorted(row['amount'] for row in own['entries'] if row['kind'] == 'CONTRIBUTION') == ['-400.00', '0.00', '1000.00']
    assert [row['amount'] for row in own['entries'] if row.get('correction') == 'SPLIT_RESERVE'] == ['-400.00']
    assert (own['contributions_total'], own['closing_balance']) == ('600.00', '600.00')
    await attest_fixture(api, 'settlement', draft, paid(w))
    computed = await api.post(f'/api/weg-settlements/{draft}/compute', json=paid(w))
    assert computed.status_code == 200, computed.text
    anton = statement_block(computed.json(), w['owner_a'])
    assert (anton['plan_soll'], anton['paid']) == ('11400.00', '11400.00')


# ---------------------------------------------------------------------------
# The standing member follows a chain of corrections
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
async def test_the_ledger_opens_with_the_standing_member_of_a_chain_of_corrections(client_a_admin, seed_data, app_rw_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '1000.00', when='2025-02-01')
    root = await finalize(api, w)
    # Booked after the finalization: the root of 2025 does not hold it and no correction of 2025 takes it over (a late payment is
    # carried by the first later period without a statement, #1002), so the report of 2026 lists it whichever member stands.
    await payment(api, w, '200.00', when='2025-03-01')
    # The correction books its own figures with the plan corrected to costs of 19.000,00 € and no reserve (#1067): Soll of the owner 60 %
    # of it, 11.400,00 €, and no planned reserve. By hand: the share of 1.000,00 is covered by min(1.000, 11.400 - 0) = 1.000 and
    # 1.000 + 0 - 0 = 1.000,00 leave the reserve, so 2025 closes at 1.000 - 1.000 = 0,00 where the root closed at 1.000,00 (its Soll
    # 7.800,00 and planned reserve 3.600,00 leave nothing: 1.000 + 0 - 3.600 < 0).
    corrected = await plan_without_reserve(api, w, '15000.00', correction_of=w['plan'])
    first = await correction(api, w['run'])
    selected = await api.patch(f'/api/weg-settlements/{first}/economic-plan', json={
        'expected_plan_id': w['plan'], 'successor_id': corrected, 'confirmed': True, 'reason': 'Reviewed corrected plan'})
    assert selected.status_code == 200, selected.text
    asset_report = await report(api, w, 2026)

    async def opening():
        current = await ledger(api, asset_report)
        return current['opening_balance'], current['late_cash_total']

    assert await opening() == ('1000.00', '200.00')
    assert (await previous_statement(app_rw_session, w, date(2026, 1, 1))).finalized_at == datetime.fromisoformat(root['finalized_at'])
    first_final = await finalize(api, {**w, 'run': first})
    assert await opening() == ('0.00', '200.00')
    second = await correction(api, first)
    assert await opening() == ('0.00', '200.00')
    assert (await previous_statement(app_rw_session, w, date(2026, 1, 1))).finalized_at == datetime.fromisoformat(first_final['finalized_at'])
    # A correction of a correction passes the period check of its own chain and becomes the standing member when finalized.
    second_final = await finalize(api, {**w, 'run': second})
    assert await opening() == ('0.00', '200.00')
    assert (await previous_statement(app_rw_session, w, date(2026, 1, 1))).finalized_at == datetime.fromisoformat(second_final['finalized_at'])


# ---------------------------------------------------------------------------
# Older data: two chains of one period in one scope (built by rows; the product refuses to create it now)
# ---------------------------------------------------------------------------
async def set_context(session, w):
    """The organization, the administrator and no selected scope: how rows of the legacy (unscoped) seed WEG are written."""
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true),"
                               "set_config('app.current_scope_id','',true)"),
                          {'org': str(w['org_a_id']), 'actor': str(w['user_a_admin_id'])})


async def duplicate_chain(session, w, run, *, days_later, closing, draft_correction=False):
    """Another chain of the period of the finalized `run`: a copy of it with the smallest id, finalized `days_later` after it.

    With `draft_correction` the copy has a draft correction too, as one could be created before the rule. Everything is written
    in one transaction and committed once, so that the API sees it; the session cannot be used after that.
    """
    copy = uuid.UUID(int=uuid.uuid4().int >> 96)
    await set_context(session, w)
    await session.execute(text("""INSERT INTO settlement_run
        (id,organization_id,property_id,management_mandate_id,run_type,period_start,period_end,economic_plan_id,
         advance_payments_source,status,engine_version,snapshot_payload,snapshot_sha256,total_cost,balance,finalized_at,finalized_by)
        SELECT :copy,organization_id,property_id,management_mandate_id,run_type,period_start,period_end,economic_plan_id,
         advance_payments_source,status,engine_version,
         jsonb_set(jsonb_set(snapshot_payload,'{reserve_ledger,closing_balance}',to_jsonb(CAST(:closing AS text))),
                   '{engine_version}','"duplicate"'),
         snapshot_sha256,total_cost,balance,finalized_at+CAST(:days AS integer)*interval '1 day',finalized_by
        FROM settlement_run WHERE id=CAST(:run AS uuid)"""),
        {'copy': copy, 'run': run, 'closing': closing, 'days': days_later})
    draft = None
    if draft_correction:
        draft = uuid.uuid4()
        await session.execute(text("""INSERT INTO settlement_run
            (id,organization_id,property_id,management_mandate_id,run_type,period_start,period_end,economic_plan_id,
             advance_payments_source,status,engine_version)
            SELECT :draft,organization_id,property_id,management_mandate_id,run_type,period_start,period_end,economic_plan_id,
             advance_payments_source,'draft',engine_version FROM settlement_run WHERE id=:copy"""), {'draft': draft, 'copy': copy})
        await session.execute(text('UPDATE settlement_run SET superseded_by_id=:draft WHERE id=:copy'), {'draft': draft, 'copy': copy})
    await session.commit()
    return str(copy), str(draft) if draft else None


@pytest.mark.engine_m4_19
@pytest.mark.parametrize('tie', [False, True], ids=['first-finalized-counts', 'tie-by-id'])
async def test_two_chains_of_one_period_in_older_data_are_read_by_the_one_finalized_first(
        client_a_admin, seed_data, migrator_session, app_rw_session, tie):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '1000.00', when='2025-02-01')
    await finalize(api, w)
    # The copy has the smallest id of the two. Finalized a day later it must still lose; at the same instant it wins.
    other, _ = await duplicate_chain(migrator_session, w, w['run'], days_later=0 if tie else 1, closing='999.00')
    counting, left_out, closing = (other, w['run'], '999.00') if tie else (w['run'], other, '1000.00')
    asset_report = await report(api, w, 2026)
    current = await ledger(api, asset_report)
    assert (current['opening_balance'], current['opening_source_run_id']) == (closing, counting)
    previous = await previous_statement(app_rw_session, w, date(2026, 1, 1))
    assert (previous.engine_version == 'duplicate') is tie
    # The report of the period itself copies the standing statement of the chain that counts.
    copy = await ledger(api, await report(api, w, 2025))
    assert (copy['frozen'], copy['closing_balance']) == (True, closing)
    # The period is taken; the chain that counts can be corrected, the other one cannot.
    second = {'property_id': w['property'], 'economic_plan_id': w['plan'], 'period_start': '2025-01-01', 'period_end': '2025-12-31'}
    assert (await api.post('/api/weg-settlements', json=second)).json()['detail'] == CONFLICT
    refused = await api.post(f'/api/settlements/{left_out}/correction')
    assert refused.status_code == 409 and refused.json()['detail'] == CONFLICT
    assert (await api.get(f'/api/weg-settlements/{left_out}')).json()['superseded_by_id'] is None
    allowed = await correction(api, counting)
    # The draft of the chain that counts finalizes, its own chain being no conflict; the report still copies the chain.
    final = await finalize(api, {**w, 'run': allowed})
    assert final['status'] == 'finalized'
    assert (await ledger(api, asset_report))['opening_source_run_id'] == allowed


@pytest.mark.engine_m4_20
async def test_a_draft_correction_of_the_chain_that_does_not_count_cannot_be_finalized(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await finalize(api, w)
    _, draft = await duplicate_chain(migrator_session, w, w['run'], days_later=1, closing='999.00', draft_correction=True)
    refused = await api.post(f'/api/weg-settlements/{draft}/finalize', json=paid(w))
    assert refused.status_code == 409 and refused.json()['detail'] == CONFLICT


@pytest.mark.engine_m4_20
async def test_a_draft_root_of_an_already_finalized_period_cannot_be_finalized(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await finalize(api, w)
    draft = uuid.uuid4()
    await set_context(migrator_session, w)
    await migrator_session.execute(text("""INSERT INTO settlement_run
        (id,organization_id,property_id,management_mandate_id,run_type,period_start,period_end,economic_plan_id,
         advance_payments_source,status,engine_version)
        SELECT :draft,organization_id,property_id,management_mandate_id,run_type,period_start,period_end,economic_plan_id,
         advance_payments_source,'draft',engine_version FROM settlement_run WHERE id=CAST(:run AS uuid)"""),
        {'draft': draft, 'run': w['run']})
    await migrator_session.commit()
    refused = await api.post(f'/api/weg-settlements/{draft}/finalize', json=paid(w))
    assert refused.status_code == 409 and refused.json()['detail'] == CONFLICT


# ---------------------------------------------------------------------------
# Nothing frozen changes
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_19
async def test_no_frozen_statement_changes_when_the_standing_rule_is_applied_to_its_chain(client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await reserve_world(api, seed_data)
    await payment(api, w, '1000.00', when='2025-02-01')
    await finalize(api, w)
    first = await correction(api, w['run'])
    await finalize(api, {**w, 'run': first})

    async def frozen(run):
        row = (await api.get(f'/api/weg-settlements/{run}')).json()
        payload = await migrator_session.scalar(text('SELECT snapshot_payload FROM settlement_run WHERE id=CAST(:id AS uuid)'), {'id': run})
        return {'run': {key: value for key, value in row.items() if key != 'superseded_by_id'},
                'ledger': await ledger(api, run), 'payload': payload, 'sha': row['snapshot_sha256'],
                'pdf': (await api.get(f'/api/weg-settlements/{run}/pdf')).content}

    before = {run: await frozen(run) for run in (w['run'], first)}
    # What the rule touches: the next year is computed and finalized on the standing member, a second statement of the
    # period is refused, an asset report of the period copies the standing ledger, and a correction of the correction opens.
    year = await next_year(api, w)
    await attest_fixture(api, 'settlement', year, paid(w))
    assert (await api.post(f'/api/weg-settlements/{year}/compute', json=paid(w))).status_code == 200
    await finalize(api, {**w, 'run': year})
    assert (await api.post('/api/weg-settlements', json={'property_id': w['property'], 'economic_plan_id': w['plan'],
                                                         'period_start': '2025-01-01', 'period_end': '2025-12-31'})).status_code == 409
    assert (await ledger(api, await report(api, w, 2025)))['frozen'] is True
    assert {run: await frozen(run) for run in (w['run'], first)} == before
    await correction(api, first)
    for run in (w['run'], first):
        again = await frozen(run)
        assert again['payload'] == before[run]['payload'] and again['sha'] == before[run]['sha']
        assert again['ledger'] == before[run]['ledger']
        assert sha256_hex(canonical_json(again['payload'])) == again['sha']


# ---------------------------------------------------------------------------
# Rows in accounting scopes (direct rows)
# ---------------------------------------------------------------------------
async def reserve_scopes(session, seed):
    """One property, three whole-property WEG scopes of it (`scope`, `second`, `hidden`) and a fourth under another mandate.

    The administrator holds a grant on each, so that the rows can be written; `hide` takes the one on `hidden` away again, after
    which the statements bound to it are unreadable to him.
    """
    ids = await scope_fixture(session, seed)
    ids.update(second=uuid.uuid4(), hidden=uuid.uuid4(), other_reserve=uuid.uuid4(), mandate=uuid.uuid4())
    await session.execute(text("INSERT INTO management_mandate(id,organization_id,mandate_type,label,start_date,end_date) "
                               "VALUES (:mandate,:org,'WEG','Other mandate','2020-01-01',NULL)"), ids)
    for key in ('second', 'hidden', 'other_reserve'):
        await session.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,management_mandate_id,scope_type,label,
            valid_from,whole_property,origin,created_by) VALUES (:id,:org,:property,:mandate,'WEG',:label,'2020-01-01',true,'REVIEWED',:actor)"""),
            {**ids, 'id': ids[key], 'label': f'Reserve scope {key}', 'mandate': ids['mandate'] if key == 'other_reserve' else None})
    for key in ('scope', 'second', 'other_reserve', 'hidden'):
        await session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','approve'],:actor,'Reviewed team assignment')"""), {**ids, 'scope': ids[key]})
    return ids


async def hide(session, ids):
    """The administrator loses his grant on `hidden`: what is bound to it stays, and he cannot read it."""
    await session.execute(text("""UPDATE scope_grant SET revoked_at=clock_timestamp(),revoked_by=:actor
        WHERE organization_id=:org AND scope_id=:hidden AND user_id=:actor"""), ids)


COST = uuid.UUID('00000000-0000-4000-8000-000000001069')


async def add_statement(session, ids, scope, start, end, *, state='finalized', day=10, successor=None, kind=WEG,
                        closing='100.00', marker='member', run=None, organization=None, charged=None):
    """One run bound to `scope` as the application binds it (the scope selected while it is inserted), finalized on January `day` 2026.

    With `charged` the frozen payload holds one cost position of the payment-year basis for `COST` that charged that amount.
    """
    run = run or uuid.uuid4()
    org = organization or ids['org']
    params = {**ids, 'run': run, 'org': org, 'start': date.fromisoformat(start), 'end': date.fromisoformat(end), 'status': state,
              'kind': kind, 'digest': 'a' * 64, 'successor': successor, 'finalized_at': datetime(2026, 1, day, 12, tzinfo=timezone.utc),
              'payload': json.dumps({'engine_version': marker, 'reserve_ledger': {'closing_balance': closing, 'entries': []},
                                     **({'inputs': {'cost_positions': [{
                                         'cost_entry_id': str(COST), 'charge_basis': 'PAYMENT_YEAR', 'paid_in_period': charged,
                                         'caught_up': '0.00', 'declared_in_period': '0.00', 'reserve_deducted': '0.00'}]}}
                                        if charged else {})})}
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true),"
                               "set_config('app.current_scope_id',:scope,true)"),
                          {'org': str(org), 'actor': str(ids['actor']), 'scope': str(ids[scope]) if scope else ''})
    columns = 'id,organization_id,property_id,run_type,period_start,period_end,status,engine_version'
    values = ":run,:org,:property,:kind,:start,:end,:status,'test'"
    if state == 'finalized':
        columns += ',snapshot_payload,snapshot_sha256,finalized_at,finalized_by'
        values += ',CAST(:payload AS jsonb),:digest,:finalized_at,:actor'
    await session.execute(text(f'INSERT INTO settlement_run({columns}) VALUES ({values})'), params)
    if successor is not None:
        await session.execute(text('UPDATE settlement_run SET superseded_by_id=:successor WHERE id=:run'), params)
    await session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
    return run


async def add_chain(session, ids, scopes, states, start='2025-01-01', end='2025-12-31', *, first_day=10, kind=WEG, charged=None):
    """A correction chain, root first: member i is `states[i]` in `scopes[i]`, finalized `i` days after the root, marked `m-i`.

    With `charged` (an integer) a finalized member i froze a charge of `charged + i`,00 € for `COST`.
    """
    members, successor = [], None
    for index in reversed(range(len(states))):
        scope = scopes[index] if isinstance(scopes, (list, tuple)) else scopes
        members.append(await add_statement(session, ids, scope, start, end, state=states[index], day=first_day + index,
                                           successor=successor, kind=kind, closing=f'{100 + index}.00', marker=f'm-{index}',
                                           charged=None if charged is None else f'{charged + index}.00'))
        successor = members[-1]
    return list(reversed(members))


def history_of(ids, end=date(2026, 12, 31)):
    return S(property_id=ids['property'], period_end=end)


def new_run(ids, start, end, kind=WEG, organization=None, mandate=None):
    """A draft that is not stored yet, as the creation path checks it (its mandate is the one of its scope)."""
    return SettlementRun(organization_id=organization or ids['org'], property_id=ids['property'], run_type=kind,
                         period_start=date.fromisoformat(start), period_end=date.fromisoformat(end), management_mandate_id=mandate)


SHAPES = {  # root first, then the standing index (and what the readers must then say)
    'root': (['finalized'], 0),
    'root-with-draft-correction': (['finalized', 'draft'], 0),
    'finalized-correction': (['finalized', 'finalized'], 1),
    'correction-of-a-correction-draft': (['finalized', 'finalized', 'draft'], 1),
    'chain-of-three': (['finalized', 'finalized', 'finalized'], 2),
    'chain-of-three-with-draft': (['finalized', 'finalized', 'finalized', 'draft'], 2),
}


@pytest.mark.parametrize('shape', sorted(SHAPES))
async def test_the_three_readers_agree_on_the_standing_member_of_a_chain(migrator_session, scope_seed, shape):
    states, standing = SHAPES[shape]
    ids = await reserve_scopes(migrator_session, scope_seed)
    members = await add_chain(migrator_session, ids, 'scope', states)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        org = ids['org']
        assert [str(row.id) for row, _ in await ReserveLedgerRepository(session, org).finalized(history_of(ids))] == [str(members[standing])]
        previous = await WegPaymentYearRepository(session, org).previous_statement(ids['property'], ids['scope'], date(2026, 1, 1))
        assert previous is not None and previous.engine_version == f'm-{standing}'
        runs = SettlementRunRepository(session, org)
        # The period is taken by the chain, whichever member stands: a new root conflicts.
        assert await runs.has_conflicting_period(new_run(ids, '2025-01-01', '2025-12-31'), ids['scope']) is True
        assert await runs.has_conflicting_period(new_run(ids, '2026-01-01', '2026-12-31'), ids['scope']) is False
        if states[-1] == 'draft':
            # The draft correction is the chain's own: it never meets the statement it corrects, however deep the chain is.
            draft = await runs.get_by_id(members[-1])
            assert await runs.has_conflicting_period(draft, ids['scope']) is False
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.parametrize('shape', sorted(SHAPES))
async def test_the_cost_cap_counts_what_the_standing_member_of_a_chain_charged(migrator_session, scope_seed, shape):
    """Member i of the chain froze 10,00 + i € for one cost; only the standing member's charge is "charged before" 2026 (#1069)."""
    states, standing = SHAPES[shape]
    ids = await reserve_scopes(migrator_session, scope_seed)
    await add_chain(migrator_session, ids, 'scope', states, charged=10)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        repo = WegCostPaymentRepository(session, ids['org'])
        current = await repo.current_cost_of(ids['property'])
        frozen = await repo.frozen_charges(ids['property'], ids['scope'], date(2026, 1, 1), date(2026, 12, 31), current)
        assert frozen.of(COST).charged == Decimal(f'{10 + standing}.00')
        assert frozen.earlier_periods == ((date(2025, 1, 1), date(2025, 12, 31)),)
        # A run of the same period replaces the chain; it never reads it.
        assert COST not in (await repo.frozen_charges(ids['property'], ids['scope'], date(2025, 1, 1), date(2025, 12, 31), current)).by_cost
        # Another scope's statements and another organization's are no charge of this scope.
        assert COST not in (await repo.frozen_charges(ids['property'], ids['second'], date(2026, 1, 1), date(2026, 12, 31), current)).by_cost
        assert COST not in (await WegCostPaymentRepository(session, uuid.uuid4()).frozen_charges(
            ids['property'], ids['scope'], date(2026, 1, 1), date(2026, 12, 31), current)).by_cost
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.parametrize('first,second,counts', [(10, 11, 10), (11, 10, 20)], ids=['first-chain-first', 'second-chain-first'])
async def test_the_cost_cap_counts_one_of_two_chains_of_a_period_in_older_data(migrator_session, scope_seed, first, second, counts):
    """The chain whose root was finalized first counts: 10,00 € or 20,00 €, never both (30,00 €)."""
    ids = await reserve_scopes(migrator_session, scope_seed)
    await add_chain(migrator_session, ids, 'scope', ['finalized'], first_day=first, charged=10)
    await add_chain(migrator_session, ids, 'scope', ['finalized', 'draft'], first_day=second, charged=20)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        repo = WegCostPaymentRepository(session, ids['org'])
        current = await repo.current_cost_of(ids['property'])
        frozen = await repo.frozen_charges(ids['property'], ids['scope'], date(2026, 1, 1), date(2026, 12, 31), current)
        assert frozen.of(COST).charged == Decimal(f'{counts}.00')
    finally:
        await session.execute(text('RESET ROLE'))


async def test_the_period_check_compares_with_every_whole_property_scope_of_the_reserve(migrator_session, scope_seed, seed_data):
    ids = await reserve_scopes(migrator_session, scope_seed)
    await add_chain(migrator_session, ids, 'second', ['finalized', 'draft'])
    other_organization = uuid.UUID(str(seed_data['org_b_id']))
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        runs = SettlementRunRepository(session, ids['org'])
        # `second` holds 2025 (its root's correction is a draft): `scope` is another scope of the same reserve.
        assert await runs.has_conflicting_period(new_run(ids, '2025-01-01', '2025-12-31'), ids['scope']) is True
        assert await runs.has_conflicting_period(new_run(ids, '2025-07-01', '2026-06-30'), ids['scope']) is True
        assert await runs.has_conflicting_period(new_run(ids, '2026-01-01', '2026-12-31'), ids['scope']) is False
        assert await runs.has_conflicting_period(new_run(ids, '2024-01-01', '2024-12-31'), ids['scope']) is False
        # The scope that is selected while the check runs hides the other scopes' rows from the user; it must not hide them here.
        await session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(ids['scope'])})
        assert await runs.has_conflicting_period(new_run(ids, '2025-01-01', '2025-12-31'), ids['scope']) is True
        assert await session.scalar(text("SELECT current_setting('app.current_scope_id',true)")) == str(ids['scope'])
        # Another reserve (a whole-property scope of another mandate) is not compared.
        assert await runs.has_conflicting_period(
            new_run(ids, '2025-01-01', '2025-12-31', mandate=ids['mandate']), ids['other_reserve']) is False
        # Another organization asking about the same property id, period and chain: its queries never name this organization's
        # statements, whatever row-level security shows (it is not applied to the migration role used here).
        await session.execute(text('RESET ROLE'))
        foreign = SettlementRunRepository(session, other_organization)
        assert await foreign.has_conflicting_period(new_run(ids, '2025-01-01', '2025-12-31', organization=other_organization), None) is False
        assert await WegPaymentYearRepository(session, other_organization).previous_statement(ids['property'], None, date(2026, 1, 1)) is None
        assert await WegPaymentYearRepository(session, ids['org']).previous_statement(ids['property'], ids['other_reserve'], date(2026, 1, 1)) is None
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.engine_m4_19
async def test_standing_chains_of_one_period_in_two_scopes_refuse_a_later_statement_and_an_asset_report(migrator_session, scope_seed):
    ids = await reserve_scopes(migrator_session, scope_seed)
    # Two chains of 2025 in two whole-property scopes of one mandate; the first one's correction is only a draft.
    await add_chain(migrator_session, ids, 'scope', ['finalized', 'draft'])
    await add_chain(migrator_session, ids, 'second', ['finalized'], first_day=20)
    later = await add_statement(migrator_session, ids, 'scope', '2026-01-01', '2026-12-31', state='draft', kind=WEG)
    asset_report = await add_statement(migrator_session, ids, 'scope', '2026-01-01', '2026-12-31', state='draft', kind=REPORT)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        service = ReserveLedgerService(session, ids['org'], ids['actor'])
        for run in (later, asset_report):
            loaded = await SettlementRunRepository(session, ids['org']).get_by_id(run)
            with pytest.raises(HTTPException) as refused:
                await service.read(loaded)
            assert refused.value.status_code == 409
            assert refused.value.detail == {
                'code': 'RESERVE_PERIOD_CONFLICT', 'previous_period_start': '2025-01-01', 'previous_period_end': '2025-12-31',
                'message': 'Für den Zeitraum 01.01.2025 bis 31.12.2025 gibt es finalisierte WEG-Abrechnungen zweier Abrechnungskreise '
                           'dieses Objekts. Die Rücklagenentwicklung lässt sich darauf nicht berechnen.'}
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.engine_m4_19
async def test_a_period_of_two_scopes_that_are_two_periods_is_no_conflict(migrator_session, scope_seed):
    ids = await reserve_scopes(migrator_session, scope_seed)
    await add_statement(migrator_session, ids, 'second', '2024-01-01', '2024-12-31', closing='40.00')
    await add_statement(migrator_session, ids, 'scope', '2025-01-01', '2025-12-31', closing='70.00', day=11)
    later = await add_statement(migrator_session, ids, 'scope', '2026-01-01', '2026-12-31', state='draft')
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        loaded = await SettlementRunRepository(session, ids['org']).get_by_id(later)
        current = await ReserveLedgerService(session, ids['org'], ids['actor']).read(loaded)
        # The rows hold no opening (0,00): from m4.19.0 the reserve opens at the opening of the first standing statement plus what
        # each added (#1120): 0,00 + 40,00 (2024 of the second circle) + 70,00 (2025) = 110,00, of it 40,00 more than 2025 closed
        # with; nothing replaced the 2024 that stood when 2025 was finalized, so nothing is refused (R3 asks for a replacement).
        assert (current['opening_balance'], current['opening_corrections'], current['frozen']) == ('110.00', '40.00', False)
    finally:
        await session.execute(text('RESET ROLE'))


# ---------------------------------------------------------------------------
# Migration 0223: the guard of the history reads the same standing member
# ---------------------------------------------------------------------------
GUARD_SHAPES = {  # chains as (states root first, scope, index of the standing member or None), and whether the guard refuses
    # A successor keeps the scope of the statement it corrects (the database enforces it), so a chain is hidden or readable as a whole.
    'hidden-root': ([(['finalized'], 'hidden', 0)], True),
    'hidden-root-with-draft-correction': ([(['finalized', 'draft'], 'hidden', 0)], True),
    'hidden-root-with-finalized-correction': ([(['finalized', 'finalized'], 'hidden', 1)], True),
    'hidden-correction-of-a-correction-draft': ([(['finalized', 'finalized', 'draft'], 'hidden', 1)], True),
    'hidden-chain-of-three': ([(['finalized', 'finalized', 'finalized'], 'hidden', 2)], True),
    'hidden-draft-only': ([(['draft'], 'hidden', None)], False),
    'readable-root-with-draft-correction': ([(['finalized', 'draft'], 'scope', 0)], False),
    'readable-chain-beside-a-hidden-draft': ([(['finalized', 'finalized'], 'scope', 1), (['draft'], 'hidden', None)], False),
    'readable-chain-beside-a-hidden-root-with-draft-correction': (
        [(['finalized'], 'scope', 0), (['finalized', 'draft'], 'hidden', 0)], True),
}


@pytest.mark.engine_m4_19
@pytest.mark.parametrize('shape', sorted(GUARD_SHAPES))
async def test_the_history_guard_refuses_exactly_when_a_standing_statement_is_unreadable(migrator_session, scope_seed, shape):
    chains, refuses = GUARD_SHAPES[shape]
    ids = await reserve_scopes(migrator_session, scope_seed)
    standing = []
    for states, scope, index in chains:
        members = await add_chain(migrator_session, ids, scope, states)
        if index is not None:
            standing.append(members[index])
    await hide(migrator_session, ids)
    session = migrator_session
    # The definition the application reads names exactly the members that stand.
    from app.repositories.weg_statement_chain import standing_sql
    named = (await session.scalars(text(f"SELECT id FROM settlement_run r WHERE r.property_id=:property AND {standing_sql('r')}"),
                                   {'property': ids['property']})).all()
    assert sorted(map(str, named)) == sorted(map(str, standing))
    await actor(session, ids, 'actor')
    try:
        statement_text = text("SELECT reserve_history_access(:org,:property,'2026-12-31')")
        if refuses:
            with pytest.raises(DBAPIError) as hidden:
                async with session.begin_nested():
                    await session.execute(statement_text, {'org': ids['org'], 'property': ids['property']})
            assert hidden.value.orig.sqlstate == '42501'
            with pytest.raises(HTTPException) as unknown:
                async with session.begin_nested():
                    await ReserveLedgerService(session, ids['org'], ids['actor']).read(S(
                        id=uuid.uuid4(), status='draft', run_type=WEG, property_id=ids['property'], period_start=date(2026, 1, 1),
                        period_end=date(2026, 12, 31), management_mandate_id=None, economic_plan_id=None))
            assert unknown.value.status_code == 404 and unknown.value.detail['code'] == 'RESERVE_NOT_FOUND'
        else:
            assert await session.scalar(statement_text, {'org': ids['org'], 'property': ids['property']}) is None
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.engine_m4_19
async def test_a_user_who_cannot_read_a_standing_root_with_a_draft_correction_gets_the_missing_ledger_answer(migrator_session, scope_seed):
    """The year is not read as an opening balance of zero: the answer is that of a ledger that does not exist."""
    ids = await reserve_scopes(migrator_session, scope_seed)
    await add_chain(migrator_session, ids, 'hidden', ['finalized', 'draft'])
    later = await add_statement(migrator_session, ids, 'scope', '2026-01-01', '2026-12-31', state='draft')
    await hide(migrator_session, ids)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        loaded = await SettlementRunRepository(session, ids['org']).get_by_id(later)
        with pytest.raises(HTTPException) as unknown:
            async with session.begin_nested():
                await ReserveLedgerService(session, ids['org'], ids['actor']).read(loaded)
        assert unknown.value.status_code == 404
        assert unknown.value.detail == {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'}
    finally:
        await session.execute(text('RESET ROLE'))


def run_step(sync_session, step):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(sync_session.connection())):
        step()


async def test_revision_0223_replaces_one_condition_of_the_guard_and_its_downgrade_restores_0149(migrator_session):
    from importlib import import_module
    migration = import_module('migrations.versions.0223_reserve_history_standing_statement')
    assert (migration.revision, migration.down_revision) == ('0223', '0222')
    signature = 'public.reserve_history_access(uuid,uuid,date)'
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    attributes = text("""SELECT proowner::regrole::text,proacl::text,prosecdef,provolatile,proconfig::text,prorettype::regtype::text,
        pg_get_function_identity_arguments(oid) FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)""")
    savepoint = await migrator_session.begin_nested()
    try:
        current = await migrator_session.scalar(definition, {'signature': signature})
        kept = (await migrator_session.execute(attributes, {'signature': signature})).one()
        assert POINTER_LINE not in current and "s.status='finalized'" in current
        await migrator_session.run_sync(lambda sync: run_step(sync, migration.downgrade))
        previous = await migrator_session.scalar(definition, {'signature': signature})
        assert POINTER_LINE in previous and "s.status='finalized'" not in previous
        assert previous == current.replace(migration.AFTER, migration.BEFORE)
        assert (await migrator_session.execute(attributes, {'signature': signature})).one() == kept
        await migrator_session.run_sync(lambda sync: run_step(sync, migration.upgrade))
        assert await migrator_session.scalar(definition, {'signature': signature}) == current
        assert (await migrator_session.execute(attributes, {'signature': signature})).one() == kept
    finally:
        await savepoint.rollback()


async def test_revision_0223_refuses_to_rewrite_a_function_text_that_is_not_its_own(migrator_session):
    from importlib import import_module
    migration = import_module('migrations.versions.0223_reserve_history_standing_statement')
    definition = text('SELECT pg_get_functiondef(CAST(:signature AS regprocedure))')
    savepoint = await migrator_session.begin_nested()
    try:
        current = await migrator_session.scalar(definition, {'signature': migration.SIGNATURE})
        # A foreign body: someone changed the condition by hand. Neither direction may overwrite it.
        await migrator_session.execute(text(current.replace(migration.AFTER, 'AND true AND r.period_end<=reserve_history_access.period_end')))
        foreign = await migrator_session.scalar(definition, {'signature': migration.SIGNATURE})
        for step in (migration.downgrade, migration.upgrade):
            inner = await migrator_session.begin_nested()
            try:
                with pytest.raises(Exception, match='not the function text'):
                    await migrator_session.run_sync(lambda sync, step=step: run_step(sync, step))
            finally:
                await inner.rollback()
        assert await migrator_session.scalar(definition, {'signature': migration.SIGNATURE}) == foreign
    finally:
        await savepoint.rollback()
