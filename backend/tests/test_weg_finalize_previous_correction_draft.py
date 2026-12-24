"""A WEG statement is not finalized while the year before has a correction draft (issue #1117; owner decisions of 2026-12-03 and
2026-12-06 on #916).

Since PR #1068 a finalized year stands while its correction is a draft, so the next year calculates on the old figures. If it were
finalized then, it would keep an opening balance and carried-over payments that the correction changes later. Finalizing a
Jahresabrechnung or a Vermögensbericht is refused with 409 `weg_previous_year_correction_draft`, naming the year before, whenever the
statement whose closing balance its reserve starts with has a correction draft, in whichever whole-property Abrechnungskreis it lies;
calculating stays possible. The statement that its reserve starts with is the one `ReserveLedgerService.read` takes as its prior.

Hand figures (Anton holds 60 % of the property, the plan has no reserve part, so the reserve moves only by the split-payer rule
`R_c = min(max(R, 0), max(Soll - H, 0))` that takes `R_c + share(H) - planned reserve` out of the reserve):
  * 2025: plan 4.000,00 + 16.000,00 = 20.000,00 -> Soll of Anton 12.000,00; Hausgeld H = 11.000,00, Rücklagenanteil R = 1.000,00;
    R_c = min(1.000, 12.000 - 11.000) = 1.000: paid 12.000,00, reserve out -1.000,00, closing 0,00.
  * 2025 corrected: plan 4.000,00 + 15.000,00 = 19.000,00 -> Soll 11.400,00; R_c = min(1.000, 400) = 400: paid 11.400,00, reserve out
    -400,00, closing 600,00.
  * 2026: plan 20.000,00 -> Soll 12.000,00, Hausgeld 12.000,00 and no reserve part: the reserve opens and closes with what 2025 closes.
Expected values are computed from these rules and from the German texts of the issue, never from the implementation.
"""
import asyncio
import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.repositories.settlement_repo import SettlementRunRepository
from app.services.reserve_ledger_service import ReserveLedgerService
from app.services.weg_settlement_service import AssetReportInputs, WegSettlementService
from tests.weg_statement import statement_block
from tests.financial_coverage_helpers import attest_fixture
from tests.test_financial_scope_boundary import actor, scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_m4_weg import _seed_weg
from tests.test_reserve_ledger import CORRECTION_LEDGER_FINALIZE, finalize, paid, payment
from tests.conftest import MIGRATOR_URL
from tests.test_weg_standing_statement import add_chain, add_statement, correction, ledger, reserve_scopes, statement

pytestmark = pytest.mark.asyncio

WEG, REPORT = 'WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT'
CODE = 'weg_previous_year_correction_draft'
# The texts of the issue, word for word: {this} refused, {year before} named.
STATEMENT_AFTER_STATEMENT = ('Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis '
                             '31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.')
STATEMENT_AFTER_REPORT = ('Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf des Vermögensberichts 01.01.2025 bis '
                          '31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.')
REPORT_AFTER_STATEMENT = ('Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis '
                          '31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.')
REPORT_AFTER_REPORT = ('Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf des Vermögensberichts 01.01.2025 '
                       'bis 31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.')
COSTS = (('GARTENPFLEGE', 'Gartenpflege', 'UMLAGEFAEHIG'), ('WEG_VERWALTERKOSTEN', 'Verwalter', 'NICHT_UMLAGEFAEHIG'))


def refusal(message, draft, start='2025-01-01', end='2025-12-31'):
    return {'code': CODE, 'message': message, 'previous_period_start': start, 'previous_period_end': end,
            'correction_draft_id': str(draft)}


# ---------------------------------------------------------------------------
# The seed WEG through the API, as the product makes the rows
# ---------------------------------------------------------------------------
async def plan(api, w, year, administration, *, correction_of=None):
    """A finalized plan of `year` with 4.000,00 € Gartenpflege, `administration` Verwalter and no reserve: Anton holds 60 % of it."""
    if correction_of:
        response = await api.post(f'/api/economic-plans/{correction_of}/correction')
    else:
        response = await api.post('/api/economic-plans', json={
            'property_id': w['property'], 'plan_year': year, 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    identifier = response.json()['id']
    values = {'planned_costs': [{'category_code': code, 'label': label, 'planned_amount': amount, 'cost_group': group}
                                for (code, label, group), amount in zip(COSTS, ('4000.00', administration))],
              'reserve_contribution_total': '0.00'}
    await attest_fixture(api, 'economic_plan', identifier, values)
    assert (await api.post(f'/api/economic-plans/{identifier}/finalize', json=values)).status_code == 200
    return identifier


def report_values(w):
    return {'bank_balances': [{'bank_account_id': w[key], 'label': key, 'account_type': kind, 'balance': '0.00'}
                              for key, kind in [('bank_giro', 'LAUFEND'), ('bank_ruecklage', 'RUECKLAGE')]],
            'receivables': [], 'payables': []}


async def asset_report(api, w, year):
    response = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': f'{year}-01-01', 'period_end': f'{year}-12-31'})
    assert response.status_code == 201, response.text
    return response.json()['id']


def route(kind):
    return 'weg-settlements/asset-reports' if kind == REPORT else 'weg-settlements'


async def attest(api, w, run, kind=WEG):
    values = report_values(w) if kind == REPORT else paid(w)
    await attest_fixture(api, 'settlement', run, values)
    return values


async def calculate(api, w, run, kind=WEG):
    values = await attest(api, w, run, kind)
    response = await api.post(f'/api/{route(kind)}/{run}/compute', json=values)
    assert response.status_code == 200, response.text
    return await ledger(api, run)


async def post_finalize(api, run, values, kind=WEG):
    return await api.post(f'/api/{route(kind)}/{run}/finalize', json=values)


async def finalize_answer(api, w, run, kind=WEG):
    """The answer of „Finalisieren“: the response itself, so that a refusal can be read."""
    return await post_finalize(api, run, await attest(api, w, run, kind), kind)


async def read_run(api, run):
    response = await api.get(f'/api/weg-settlements/{run}')
    assert response.status_code == 200, response.text
    return response.json()


async def paid_of_anton(api, w, run):
    return statement_block(await read_run(api, run), w['owner_a'])['paid']


async def finalized_2025(api, seed_data):
    """2025 finalized: Hausgeld 11.000,00 € and Rücklagenanteil 1.000,00 € against a Soll of 12.000,00 € (paid 12.000,00, closing 0,00)."""
    w = _seed_weg(seed_data)
    w['plan_2025'] = await plan(api, w, 2025, '16000.00')
    await payment(api, w, '11000.00', kind='HAUSGELD_VORSCHUSS', when='2025-02-01')
    await payment(api, w, '1000.00', when='2025-02-01')
    w['root'] = await statement(api, w, 2025, plan=w['plan_2025'])
    return w


async def with_correction_draft(api, w):
    """The plan of 2025 corrected to a Soll of 11.400,00 € and a correction draft of the statement on it (it would close at 600,00 €)."""
    corrected = await plan(api, w, 2025, '15000.00', correction_of=w['plan_2025'])
    w['draft'] = await correction(api, w['root'])
    selected = await api.patch(f"/api/weg-settlements/{w['draft']}/economic-plan", json={
        'expected_plan_id': w['plan_2025'], 'successor_id': corrected, 'confirmed': True, 'reason': 'Reviewed corrected plan'})
    assert selected.status_code == 200, selected.text
    return w


async def with_2026(api, w):
    """Hausgeld 12.000,00 € booked in 2026 against a Soll of 12.000,00 €, and a statement draft on a plan of 20.000,00 €."""
    w['plan_2026'] = await plan(api, w, 2026, '16000.00')
    await payment(api, w, '12000.00', kind='HAUSGELD_VORSCHUSS', when='2026-02-01')
    w['run_2026'] = await statement(api, w, 2026, plan=w['plan_2026'], finalized=False)
    return w


async def opening_entry(seed, w, run):
    """An entry of its own in the reserve ledger of a draft: an opening balance of 1,00 € (the audited draft opening total).

    The API refuses one on a correction draft of a finalized year, so the row is written as the deletion tests of #1116 write
    theirs, with the guard of the table out of the way for this one transaction."""
    engine = create_async_engine(MIGRATOR_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_user_id',:actor,true),set_config('app.current_org_id',:org,true)"),
                                     {'actor': str(seed['user_a_admin_id']), 'org': str(seed['org_a_id'])})
            await connection.execute(text('ALTER TABLE reserve_ledger_entry DISABLE TRIGGER guard_reserve_ledger'))
            await connection.execute(text("""INSERT INTO reserve_ledger_entry
                (organization_id,property_id,settlement_run_id,entry_date,component,amount,reason,created_by)
                VALUES (:org,:property,:run,'2025-01-01','OPENING',1,'Geprüfter Anfangsbestand',:actor)"""),
                {'org': seed['org_a_id'], 'property': uuid.UUID(w['property']), 'run': uuid.UUID(run), 'actor': seed['user_a_admin_id']})
            await connection.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
            await connection.execute(text('ALTER TABLE reserve_ledger_entry ENABLE ALWAYS TRIGGER guard_reserve_ledger'))
    finally:
        await engine.dispose()


async def delete_draft(api, w):
    """„Entwurf löschen“ on the correction draft of 2025 (#1116): the draft is gone and the statement stands without a successor."""
    answer = await api.delete(f"/api/weg-settlements/{w['draft']}")
    assert answer.status_code == 204, answer.text


# ---------------------------------------------------------------------------
# What the user sees: user check (a) and (b) of the issue
# ---------------------------------------------------------------------------
async def stored(session, run):
    """What the database holds of a run: its frozen payload and digest, its status and its pointer."""
    row = (await session.execute(text('SELECT snapshot_payload,snapshot_sha256,status,superseded_by_id FROM settlement_run '
                                      'WHERE id=CAST(:run AS uuid)'), {'run': run})).one()
    return tuple(row)


async def audit_rows(session, org):
    return await session.scalar(text('SELECT count(*) FROM audit_event WHERE organization_id=:org'), {'org': org})


@pytest.mark.engine_m4_20
async def test_the_next_year_is_refused_while_the_year_before_has_a_correction_draft_and_follows_it_once_it_is_finalized(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await with_2026(api, await with_correction_draft(api, await finalized_2025(api, seed_data)))
    root_before, draft_before = await read_run(api, w['root']), await read_run(api, w['draft'])
    # It calculates: the reserve of 2026 opens with the closing balance of the 2025 that stands, 0,00 €.
    calculated = await calculate(api, w, w['run_2026'])
    assert (calculated['opening_balance'], calculated['closing_balance']) == ('0.00', '0.00')
    values = await attest(api, w, w['run_2026'])
    computed_before = await read_run(api, w['run_2026'])
    rows_before = {key: await stored(migrator_session, w[key]) for key in ('root', 'draft', 'run_2026')}
    audits_before = await audit_rows(migrator_session, seed_data['org_a_id'])
    refused = await post_finalize(api, w['run_2026'], values)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(STATEMENT_AFTER_STATEMENT, w['draft'])
    # Nothing was finalized or changed: the refused draft is as it was, so are the statement of 2025 and its correction draft.
    assert await read_run(api, w['run_2026']) == computed_before
    assert (await read_run(api, w['run_2026']))['status'] == 'draft'
    assert await read_run(api, w['root']) == root_before and await read_run(api, w['draft']) == draft_before
    # Nothing is written: the payload, the digest, the status and the pointer of every run as they were, and no audit event.
    assert {key: await stored(migrator_session, w[key]) for key in rows_before} == rows_before
    assert rows_before['root'][2:] == ('finalized', uuid.UUID(w['draft'])) and rows_before['run_2026'][2] == 'draft'
    assert await audit_rows(migrator_session, seed_data['org_a_id']) == audits_before
    # A refusal is no reason to refuse the correction itself: 2025' finalizes (paid 11.400,00, closing 600,00).
    own = await calculate(api, w, w['draft'])
    assert (own['opening_balance'], own['closing_balance']) == ('0.00', '600.00')
    await finalize(api, {**w, 'run': w['draft']})
    assert await paid_of_anton(api, w, w['draft']) == '11400.00'
    # 2026 now opens with the 600,00 € and finalizes.
    after = await calculate(api, w, w['run_2026'])
    assert (after['opening_balance'], after['closing_balance']) == ('600.00', '600.00')
    done = await finalize_answer(api, w, w['run_2026'])
    assert done.status_code == 200, done.text
    assert (await ledger(api, w['run_2026']))['opening_balance'] == '600.00'
    # The statement of 2025 that was corrected is as finalized.
    assert (await read_run(api, w['root']))['snapshot_sha256'] == root_before['snapshot_sha256']


@pytest.mark.engine_m4_20
async def test_the_next_year_finalizes_with_the_figures_of_the_old_year_once_the_correction_draft_is_deleted(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await with_2026(api, await with_correction_draft(api, await finalized_2025(api, seed_data)))
    assert (await finalize_answer(api, w, w['run_2026'])).status_code == 409
    await delete_draft(api, w)
    calculated = await calculate(api, w, w['run_2026'])
    assert (calculated['opening_balance'], calculated['closing_balance']) == ('0.00', '0.00')
    done = await finalize_answer(api, w, w['run_2026'])
    assert done.status_code == 200, done.text
    opening = await ledger(api, w['run_2026'])
    # The statement of 2025 that stands again is the one the reserve starts with.
    assert (opening['opening_balance'], opening['opening_source_run_id']) == ('0.00', w['root'])
    # 2025 still shows what it was finalized with: paid 12.000,00 €.
    assert await paid_of_anton(api, w, w['root']) == '12000.00'
    assert (await api.get(f"/api/weg-settlements/{w['draft']}")).status_code == 404


@pytest.mark.engine_m4_20
async def test_a_correction_draft_with_reserve_ledger_entries_of_its_own_is_not_deleted_and_the_next_year_waits_for_it(
        client_a_admin, seed_data):
    """The way out by deleting is closed on purpose when the draft has entries of its own in the reserve ledger (#1116,
    `SETTLEMENT_DELETE_HAS_LEDGER`): the next year stays refused, naming the draft, until the correction is finalized. By hand:
    an opening balance of 1,00 € of its own lets the correction close at 600,00 € + 1,00 € = 601,00 €, which 2026 then opens with."""
    api = client_a_admin
    w = await with_2026(api, await with_correction_draft(api, await finalized_2025(api, seed_data)))
    await opening_entry(seed_data, w, w['draft'])
    refused_deletion = await api.delete(f"/api/weg-settlements/{w['draft']}")
    assert refused_deletion.status_code == 409, refused_deletion.text
    assert refused_deletion.json()['detail'] == CORRECTION_LEDGER_FINALIZE  # #1137: it names the way on; an opening offers no step to take (#1178)
    assert (await read_run(api, w['draft']))['status'] == 'draft'
    # The draft stands, so the next year calculates on 2025 as finalized but is refused naming the draft.
    calculated = await calculate(api, w, w['run_2026'])
    assert (calculated['opening_balance'], calculated['opening_source_run_id']) == ('0.00', w['root'])
    refused = await finalize_answer(api, w, w['run_2026'])
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(STATEMENT_AFTER_STATEMENT, w['draft'])
    # Only finalizing the correction ends the refusal: 2026 opens with its closing balance and finalizes.
    own = await calculate(api, w, w['draft'])
    assert (own['opening_balance'], own['closing_balance']) == ('1.00', '601.00')
    await finalize(api, {**w, 'run': w['draft']})
    after = await calculate(api, w, w['run_2026'])
    assert (after['opening_balance'], after['opening_source_run_id'], after['closing_balance']) == ('601.00', w['draft'], '601.00')
    assert (await finalize_answer(api, w, w['run_2026'])).status_code == 200


@pytest.mark.engine_m4_20
async def test_a_correction_of_the_later_year_is_refused_alike(client_a_admin, seed_data):
    """2026 finalized first (no correction yet), then 2025 gets a correction draft: a correction of 2026 waits for it too."""
    api = client_a_admin
    w = await with_2026(api, await finalized_2025(api, seed_data))
    assert (await finalize_answer(api, w, w['run_2026'])).status_code == 200
    w = await with_correction_draft(api, w)
    later = await correction(api, w['run_2026'])
    refused = await finalize_answer(api, w, later)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(STATEMENT_AFTER_STATEMENT, w['draft'])
    assert (await read_run(api, later))['status'] == 'draft'
    # The way out: 2025' is finalized, then the correction of 2026 finalizes.
    await finalize(api, {**w, 'run': w['draft']})
    assert (await finalize_answer(api, w, later)).status_code == 200


# ---------------------------------------------------------------------------
# Vermögensbericht: user check (c), and a Vermögensbericht as the year before
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
async def test_a_vermoegensbericht_of_the_next_year_calculates_but_is_refused_until_the_correction_draft_of_2025_is_settled(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await with_correction_draft(api, await finalized_2025(api, seed_data))
    report = await asset_report(api, w, 2026)
    calculated = await calculate(api, w, report, REPORT)
    assert (calculated['opening_balance'], calculated['closing_balance']) == ('0.00', '0.00')
    root_before = await read_run(api, w['root'])
    refused = await finalize_answer(api, w, report, REPORT)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(REPORT_AFTER_STATEMENT, w['draft'])
    assert (await read_run(api, report))['status'] == 'draft' and await read_run(api, w['root']) == root_before
    await finalize(api, {**w, 'run': w['draft']})
    after = await calculate(api, w, report, REPORT)
    assert (after['opening_balance'], after['closing_balance']) == ('600.00', '600.00')
    done = await finalize_answer(api, w, report, REPORT)
    assert done.status_code == 200, done.text


@pytest.mark.engine_m4_20
async def test_a_vermoegensbericht_finalizes_with_the_old_opening_once_the_correction_draft_is_deleted(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await with_correction_draft(api, await finalized_2025(api, seed_data))
    report = await asset_report(api, w, 2026)
    assert (await finalize_answer(api, w, report, REPORT)).status_code == 409
    await delete_draft(api, w)
    calculated = await calculate(api, w, report, REPORT)
    assert (calculated['opening_balance'], calculated['opening_source_run_id']) == ('0.00', w['root'])
    done = await finalize_answer(api, w, report, REPORT)
    assert done.status_code == 200, done.text


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('refused_kind,message', [(WEG, STATEMENT_AFTER_REPORT), (REPORT, REPORT_AFTER_REPORT)],
                         ids=['jahresabrechnung-after-vermoegensbericht', 'vermoegensbericht-after-vermoegensbericht'])
async def test_a_statement_after_a_vermoegensbericht_with_a_correction_draft_is_refused_naming_the_report(
        client_a_admin, seed_data, refused_kind, message):
    """No Jahresabrechnung of 2025: the year before is a Vermögensbericht, finalized, with a correction draft."""
    api = client_a_admin
    w = _seed_weg(seed_data)
    w['root'] = await asset_report(api, w, 2025)
    await calculate(api, w, w['root'], REPORT)
    assert (await finalize_answer(api, w, w['root'], REPORT)).status_code == 200
    w['draft'] = await correction(api, w['root'])
    if refused_kind == WEG:
        later = await statement(api, w, 2026, plan=await plan(api, w, 2026, '16000.00'), finalized=False)
    else:
        later = await asset_report(api, w, 2026)
    assert (await calculate(api, w, later, refused_kind))['opening_balance'] == '0.00'
    refused = await finalize_answer(api, w, later, refused_kind)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(message, w['draft'])
    # Finalizing the correction of the Vermögensbericht is the way out.
    assert (await finalize_answer(api, w, w['draft'], REPORT)).status_code == 200
    assert (await finalize_answer(api, w, later, refused_kind)).status_code == 200


# ---------------------------------------------------------------------------
# Not refused
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
async def test_a_year_before_without_a_correction_is_no_reason_to_refuse(client_a_admin, seed_data):
    api = client_a_admin
    w = await with_2026(api, await finalized_2025(api, seed_data))
    assert (await finalize_answer(api, w, w['run_2026'])).status_code == 200


@pytest.mark.engine_m4_20
async def test_the_first_year_of_a_reserve_is_not_refused_for_a_year_that_does_not_exist(client_a_admin, seed_data):
    api = client_a_admin
    w = _seed_weg(seed_data)
    run = await statement(api, w, 2025, plan=await plan(api, w, 2025, '16000.00'), finalized=False)
    assert (await finalize_answer(api, w, run)).status_code == 200


@pytest.mark.engine_m4_20
async def test_a_correction_draft_two_years_before_is_not_the_year_before(client_a_admin, seed_data):
    """2024 and 2025 are finalized, then 2024 gets a correction draft: 2025 is the year before 2026, and it has none."""
    api = client_a_admin
    w = _seed_weg(seed_data)
    root_2024 = await statement(api, w, 2024, plan=await plan(api, w, 2024, '16000.00'))
    w['root'] = await statement(api, w, 2025, plan=await plan(api, w, 2025, '16000.00'))
    draft_2024 = await correction(api, root_2024)
    later = await statement(api, w, 2026, plan=await plan(api, w, 2026, '16000.00'), finalized=False)
    done = await finalize_answer(api, w, later)
    assert done.status_code == 200, done.text
    # The year right after the corrected one is the one that waits: a correction of 2025 names 2024.
    refused = await finalize_answer(api, w, await correction(api, w['root']))
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail']['code'] == CODE
    assert (refused.json()['detail']['previous_period_start'], refused.json()['detail']['correction_draft_id']) == (
        '2024-01-01', draft_2024)


@pytest.mark.engine_m4_20
async def test_a_draft_that_was_never_finalized_is_not_a_correction_draft(client_a_admin, seed_data):
    """A draft statement of 2025 (no finalized statement, no correction) is no year before whose figures could change."""
    api = client_a_admin
    w = _seed_weg(seed_data)
    await statement(api, w, 2025, plan=await plan(api, w, 2025, '16000.00'), finalized=False)
    later = await statement(api, w, 2026, plan=await plan(api, w, 2026, '16000.00'), finalized=False)
    await calculate(api, w, later)
    assert (await finalize_answer(api, w, later)).status_code == 200


# ---------------------------------------------------------------------------
# Which statement is the year before: the reserve's prior, on rows (issue rows (d) and (e), chains, scopes)
# ---------------------------------------------------------------------------
async def partial_scope(session, ids, capabilities=('read', 'prepare', 'approve')):
    """A Teil-Abrechnungskreis (not the whole property) of the property: its own reserve; the administrator holds `capabilities` on it."""
    ids['partial'] = uuid.uuid4()
    await session.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,
        origin,created_by) VALUES (:partial,:org,:property,'WEG','Reserve scope partial','2020-01-01',false,'REVIEWED',:actor)"""), ids)
    ids['unit'] = uuid.uuid4()
    await session.execute(text("INSERT INTO unit(id,organization_id,property_id,number,usage_type) VALUES (:unit,:org,:property,'7','WOHNUNG')"), ids)
    await session.execute(text("INSERT INTO accounting_scope_unit(organization_id,scope_id,unit_id,property_id) VALUES (:org,:partial,:unit,:property)"), ids)
    await session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:partial,:actor,CAST(:capabilities AS text[]),:actor,'Reviewed team assignment')"""), {**ids, 'capabilities': list(capabilities)})


# Rows: the chains (states root first, scope, kind, period), then the run that is finalized (kind, scope, period) and what it is
# refused for: the index of the correction draft among the chains' members as (chain, member), or None when it is not refused.
Y25, Y24, Y26 = ('2025-01-01', '2025-12-31'), ('2024-01-01', '2024-12-31'), ('2026-01-01', '2026-12-31')
ROWS = {
    # --- refused
    'jahresabrechnung-after-jahresabrechnung': ([(['finalized', 'draft'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), (0, 1)),
    'vermoegensbericht-after-jahresabrechnung': ([(['finalized', 'draft'], 'scope', WEG, Y25)], (REPORT, 'scope', Y26), (0, 1)),
    'jahresabrechnung-after-vermoegensbericht': ([(['finalized', 'draft'], 'scope', REPORT, Y25)], (WEG, 'scope', Y26), (0, 1)),
    'vermoegensbericht-after-vermoegensbericht': ([(['finalized', 'draft'], 'scope', REPORT, Y25)], (REPORT, 'scope', Y26), (0, 1)),
    'two-abrechnungskreise (d)': ([(['finalized', 'draft'], 'scope', WEG, Y25)], (WEG, 'second', Y26), (0, 1)),
    'two-abrechnungskreise-report': ([(['finalized', 'draft'], 'scope', WEG, Y25)], (REPORT, 'second', Y26), (0, 1)),
    'correction-of-a-correction': ([(['finalized', 'finalized', 'draft'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), (0, 2)),
    'own-reserve-of-a-teil-abrechnungskreis (e)': ([(['finalized', 'draft'], 'partial', WEG, Y25)], (WEG, 'partial', Y26), (0, 1)),
    # --- not refused
    'no-year-before': ([], (WEG, 'scope', Y26), None),
    'year-before-without-a-correction': ([(['finalized'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), None),
    'year-before-with-a-finalized-correction': ([(['finalized', 'finalized'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), None),
    'year-before-chain-of-three-finalized': ([(['finalized', 'finalized', 'finalized'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), None),
    'a-draft-that-was-never-finalized': ([(['draft'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), None),
    'correction-draft-two-years-before': (
        [(['finalized', 'draft'], 'second', WEG, Y24), (['finalized'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), None),
    'gap-to-the-year-before': ([(['finalized', 'draft'], 'second', WEG, Y24)], (WEG, 'scope', Y26), None),
    'a-draft-of-the-same-year': ([(['finalized', 'draft'], 'scope', WEG, Y26), (['finalized'], 'scope', WEG, Y25)], (WEG, 'scope', Y26), None),
    'sibling-teil-abrechnungskreis-does-not-feed-the-reserve': (
        [(['finalized'], 'scope', WEG, Y25), (['finalized', 'draft'], 'partial', WEG, Y25)], (WEG, 'scope', Y26), None),
    'whole-property-draft-does-not-feed-the-own-reserve (e)': (
        [(['finalized', 'draft'], 'scope', WEG, Y25)], (WEG, 'partial', Y26), None),
    'the-asset-report-of-a-period-with-a-statement-copies-its-ledger': (
        [(['finalized'], 'scope', WEG, Y25), (['finalized', 'draft'], 'second', WEG, Y24)], (REPORT, 'scope', Y25), None),
}


async def build_rows(session, scope_seed, chains, run):
    ids = await reserve_scopes(session, scope_seed)
    await partial_scope(session, ids)
    members = []
    for states, scope, kind, (start, end) in chains:
        members.append(await add_chain(session, ids, scope, states, start=start, end=end, kind=kind))
    kind, scope, (start, end) = run
    # The run that is finalized is a draft of the scope it is bound to; the correction of a later year is a draft correction.
    drafted = await add_statement(session, ids, scope, start, end, state='draft', kind=kind)
    return ids, members, drafted


@pytest.mark.engine_m4_19
@pytest.mark.parametrize('row', sorted(ROWS))
async def test_the_year_before_is_the_statement_whose_closing_balance_the_reserve_starts_with(migrator_session, scope_seed, row):
    chains, run, expected = ROWS[row]
    ids, members, drafted = await build_rows(migrator_session, scope_seed, chains, run)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        loaded = await SettlementRunRepository(session, ids['org']).get_by_id(drafted)
        found = await ReserveLedgerService(session, ids['org'], ids['actor']).source_correction_draft(loaded)
        if expected is None:
            assert found is None
            return
        chain, member = expected
        draft = members[chain][member]
        standing = members[chain][member - 1]
        assert found is not None
        assert (found.statement.id, found.draft_id) == (standing, draft)
        assert (found.statement.period_start, found.statement.period_end) == (date(2025, 1, 1), date(2025, 12, 31))
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.parametrize('row,message', [
    ('jahresabrechnung-after-jahresabrechnung', STATEMENT_AFTER_STATEMENT),
    ('vermoegensbericht-after-jahresabrechnung', REPORT_AFTER_STATEMENT),
    ('jahresabrechnung-after-vermoegensbericht', STATEMENT_AFTER_REPORT),
    ('vermoegensbericht-after-vermoegensbericht', REPORT_AFTER_REPORT),
    ('two-abrechnungskreise (d)', STATEMENT_AFTER_STATEMENT),
    ('correction-of-a-correction', STATEMENT_AFTER_STATEMENT),
    ('own-reserve-of-a-teil-abrechnungskreis (e)', STATEMENT_AFTER_STATEMENT),
])
async def test_finalizing_answers_409_with_the_code_the_period_the_draft_and_the_german_text(migrator_session, scope_seed, row, message):
    chains, run, expected = ROWS[row]
    ids, members, drafted = await build_rows(migrator_session, scope_seed, chains, run)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        service = WegSettlementService(session, ids['org'], ids['actor'])
        with pytest.raises(HTTPException) as refused:
            async with session.begin_nested():
                if run[0] == REPORT:
                    await service.finalize_asset_report(drafted, AssetReportInputs())
                else:
                    await service.finalize_weg(drafted)
        assert refused.value.status_code == 409
        assert refused.value.detail == refusal(message, members[expected[0]][expected[1]])
        # The refused statement is still a draft and nothing was written for it.
        state = (await session.execute(text('SELECT status,snapshot_sha256,finalized_at FROM settlement_run WHERE id=:id'), {'id': drafted})).one()
        assert tuple(state) == ('draft', None, None)
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.engine_m4_19
async def test_another_organizations_correction_draft_neither_refuses_nor_leaks_its_year(migrator_session, scope_seed, seed_data):
    """The query names the organization: asking as another organization about this property and this draft finds nothing."""
    from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
    ids, members, drafted = await build_rows(migrator_session, scope_seed, [(['finalized', 'draft'], 'scope', WEG, Y25)], (WEG, 'scope', Y26))
    session = migrator_session
    foreign = uuid.UUID(str(seed_data['org_b_id']))
    assert await ReserveLedgerRepository(session, foreign).correction_draft_id(members[0][0]) is None
    assert await ReserveLedgerRepository(session, ids['org']).correction_draft_id(members[0][0]) == members[0][1]
    # A draft correction of another property of the same organization is no year before of this property.
    other = {**ids, 'property': ids['other_property']}
    await add_chain(session, other, None, ['finalized', 'draft'], start=Y25[0], end=Y25[1])
    await actor(session, ids, 'actor')
    try:
        loaded = await SettlementRunRepository(session, ids['org']).get_by_id(drafted)
        found = await ReserveLedgerService(session, ids['org'], ids['actor']).source_correction_draft(loaded)
        assert found is not None and found.draft_id == members[0][1]
    finally:
        await session.execute(text('RESET ROLE'))


# ---------------------------------------------------------------------------
# Concurrency: the check runs under the financial-inputs lock that the creation of a correction takes too
# ---------------------------------------------------------------------------
async def hold_lock(holder, org):
    """Hold the financial-inputs lock of `org` in the open transaction of `holder`; returns the backend that holds it."""
    await holder.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'), {'key': f'financial-inputs:{org}'})
    return await holder.scalar(text('SELECT pg_backend_pid()'))


async def wait_for(holder, blocker, count):
    """Return when `count` requests wait for the lock that `blocker` holds."""
    for _ in range(500):
        if await holder.scalar(text("SELECT count(*) FROM pg_locks l WHERE l.locktype='advisory' AND NOT l.granted "
                                    "AND :blocker=ANY(pg_blocking_pids(l.pid))"), {'blocker': blocker}) >= count:
            return
        await asyncio.sleep(.01)
    raise AssertionError(f'{count} requests never waited for the financial-inputs lock')


@pytest.mark.engine_m4_20
@pytest.mark.parametrize('first', ['correction', 'finalization'])
async def test_a_correction_and_the_finalization_of_the_next_year_that_wait_for_the_lock_are_decided_in_the_order_they_got_it(
        client_a_admin, seed_data, first):
    """Exactly one of them goes first. A correction that got the lock first is seen by the finalization, which is refused naming
    it; a finalization that got it first is finalized on the statement as it stood, and the correction is created after it."""
    from tests.conftest import MIGRATOR_URL
    api = client_a_admin
    w = await with_2026(api, await finalized_2025(api, seed_data))
    await calculate(api, w, w['run_2026'])
    values = await attest(api, w, w['run_2026'])
    start = {
        'correction': lambda: api.post(f"/api/settlements/{w['root']}/correction"),
        'finalization': lambda: api.post(f"/api/weg-settlements/{w['run_2026']}/finalize", json=values),
    }
    order = [first, 'finalization' if first == 'correction' else 'correction']
    engine = create_async_engine(MIGRATOR_URL)
    tasks = []
    try:
        async with engine.connect() as holder:
            blocker = await hold_lock(holder, seed_data['org_a_id'])
            for count, name in enumerate(order, start=1):
                tasks.append(asyncio.create_task(start[name]()))
                await wait_for(holder, blocker, count)
            await holder.rollback()
        answers = dict(zip(order, [await asyncio.wait_for(task, 20) for task in tasks]))
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await engine.dispose()
    assert answers['correction'].status_code == 201, answers['correction'].text
    draft = answers['correction'].json()['id']
    finalized = answers['finalization']
    if first == 'correction':
        assert finalized.status_code == 409, finalized.text
        assert finalized.json()['detail'] == refusal(STATEMENT_AFTER_STATEMENT, draft)
        assert (await read_run(api, w['run_2026']))['status'] == 'draft'
    else:
        assert finalized.status_code == 200, finalized.text
        assert (await ledger(api, w['run_2026']))['opening_balance'] == '0.00'
        assert (await read_run(api, draft))['status'] == 'draft'
