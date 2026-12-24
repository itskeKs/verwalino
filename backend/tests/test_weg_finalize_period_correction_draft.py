"""A Vermögensbericht is not finalized while the Jahresabrechnung of its own period has a correction draft (issue #1139; owner decision of
2026-12-07 on #1139, by the rule of 2026-12-06 on #916 that #1117 built for the year before).

A Vermögensbericht computes no reserve of its own: it copies the ledger of the Jahresabrechnung that stands for its period and
accounting scope. A finalized Jahresabrechnung stands while its correction is a draft (#1067), so a Vermögensbericht finalized then
would freeze the reserve of the statement that is about to be corrected and keep it after the correction is finalized. Finalizing it
is refused with 409 `weg_period_correction_draft`, naming the period; calculating stays possible. The statement that is copied is the
one `ReserveLedgerService.read` takes (`_opening_source`), the correction draft is asked by the one function that #1117 asks it with
for the year before (`source_correction_draft`).

Hand figures, the same WEG as in the file of #1117 (Anton holds 60 % of the property, the plan has no reserve part, so the reserve
moves only by the split-payer rule `R_c = min(max(R, 0), max(Soll - H, 0))` that takes `R_c + share(H) - planned reserve` out):
  * 2025: plan 4.000,00 + 16.000,00 = 20.000,00 -> Soll of Anton 12.000,00; Hausgeld H = 11.000,00, Rücklagenanteil R = 1.000,00;
    R_c = min(1.000, 12.000 - 11.000) = 1.000: paid 12.000,00, reserve out -1.000,00, closing 0,00 (1.000,00 in, 1.000,00 out).
  * 2025 corrected: plan 4.000,00 + 15.000,00 = 19.000,00 -> Soll 11.400,00; R_c = min(1.000, 400) = 400: paid 11.400,00, reserve out
    -400,00, closing 600,00 (1.000,00 in, 400,00 out).
  * A Vermögensbericht of 2025 calculated while the correction is a draft copies the standing statement: closing 0,00; once the
    correction is finalized it copies the correction: closing 600,00. The difference of 600,00 is what finalizing it in between would
    have frozen wrongly. The issue's own figures (Soll 11.500,00, closing 500,00, difference 500,00) are in
    `features/weg_finalize_period_correction_draft.feature`, where one owner holds the whole property.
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
from tests.conftest import MIGRATOR_URL
from tests.test_financial_scope_boundary import actor, scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_reserve_ledger import finalize
from tests.test_weg_finalize_previous_correction_draft import (
    REPORT, WEG, Y24, Y25, Y26, asset_report, attest, audit_rows, build_rows, calculate, delete_draft, finalize_answer, finalized_2025,
    hold_lock, paid_of_anton, post_finalize, read_run, stored, wait_for, with_correction_draft)
from tests.test_weg_standing_statement import add_chain, correction, ledger

pytestmark = pytest.mark.asyncio

CODE = 'weg_period_correction_draft'
# The text of the issue, word for word.
REFUSAL_TEXT = ('Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis '
                '31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.')


def refusal(draft, start='2025-01-01', end='2025-12-31'):
    return {'code': CODE, 'message': REFUSAL_TEXT, 'period_start': start, 'period_end': end, 'correction_draft_id': str(draft)}


# ---------------------------------------------------------------------------
# What the user sees: user check (a) and (b) of the issue
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
async def test_the_vermoegensbericht_is_refused_while_the_jahresabrechnung_of_its_period_has_a_correction_draft_and_follows_it_once_it_is_finalized(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await with_correction_draft(api, await finalized_2025(api, seed_data))
    report = await asset_report(api, w, 2025)
    # It calculates: the reserve is the ledger of the Jahresabrechnung that stands, closing 0,00 (1.000,00 in, 1.000,00 out).
    calculated = await calculate(api, w, report, REPORT)
    assert (calculated['opening_balance'], calculated['closing_balance']) == ('0.00', '0.00')
    values = await attest(api, w, report, REPORT)
    root_before, draft_before, report_before = await read_run(api, w['root']), await read_run(api, w['draft']), await read_run(api, report)
    runs = {'root': w['root'], 'draft': w['draft'], 'report': report}
    rows_before = {key: await stored(migrator_session, run) for key, run in runs.items()}
    audits_before = await audit_rows(migrator_session, seed_data['org_a_id'])
    refused = await post_finalize(api, report, values, REPORT)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(w['draft'])
    # Nothing was finalized or changed: the refused draft, the statement of 2025 and its correction draft are as they were.
    assert (await read_run(api, report))['status'] == 'draft'
    assert await read_run(api, report) == report_before
    assert await read_run(api, w['root']) == root_before and await read_run(api, w['draft']) == draft_before
    assert {key: await stored(migrator_session, run) for key, run in runs.items()} == rows_before
    assert rows_before['root'][2:] == ('finalized', uuid.UUID(w['draft'])) and rows_before['report'][2] == 'draft'
    assert await audit_rows(migrator_session, seed_data['org_a_id']) == audits_before
    # Calculating is not refused, and neither is the correction itself: it finalizes (paid 11.400,00, closing 600,00).
    assert (await calculate(api, w, report, REPORT))['closing_balance'] == '0.00'
    own = await calculate(api, w, w['draft'])
    assert (own['opening_balance'], own['closing_balance']) == ('0.00', '600.00')
    await finalize(api, {**w, 'run': w['draft']})
    assert await paid_of_anton(api, w, w['draft']) == '11400.00'
    # The Vermögensbericht now copies the correction, 600,00, and finalizes with it.
    after = await calculate(api, w, report, REPORT)
    assert (after['opening_balance'], after['closing_balance']) == ('0.00', '600.00')
    done = await finalize_answer(api, w, report, REPORT)
    assert done.status_code == 200, done.text
    assert (await ledger(api, report))['closing_balance'] == '600.00'
    # The statement of 2025 that was corrected is as finalized.
    assert (await read_run(api, w['root']))['snapshot_sha256'] == root_before['snapshot_sha256']


@pytest.mark.engine_m4_20
async def test_the_vermoegensbericht_finalizes_with_the_reserve_of_the_statement_once_the_correction_draft_is_deleted(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await with_correction_draft(api, await finalized_2025(api, seed_data))
    report = await asset_report(api, w, 2025)
    assert (await finalize_answer(api, w, report, REPORT)).status_code == 409
    await delete_draft(api, w)
    calculated = await calculate(api, w, report, REPORT)
    assert (calculated['opening_balance'], calculated['closing_balance']) == ('0.00', '0.00')
    done = await finalize_answer(api, w, report, REPORT)
    assert done.status_code == 200, done.text
    assert (await ledger(api, report))['closing_balance'] == '0.00'
    # 2025 still shows what it was finalized with: paid 12.000,00 €.
    assert await paid_of_anton(api, w, w['root']) == '12000.00'
    assert (await api.get(f"/api/weg-settlements/{w['draft']}")).status_code == 404


@pytest.mark.engine_m4_20
async def test_a_vermoegensbericht_finalized_before_the_correction_draft_existed_is_neither_refused_nor_changed(
        client_a_admin, seed_data, migrator_session):
    api = client_a_admin
    w = await finalized_2025(api, seed_data)
    report = await asset_report(api, w, 2025)
    await calculate(api, w, report, REPORT)
    assert (await finalize_answer(api, w, report, REPORT)).status_code == 200
    before = await read_run(api, report), await stored(migrator_session, report), await ledger(api, report)
    w = await with_correction_draft(api, w)
    # The correction draft does not touch the finalized Vermögensbericht: payload, digest, API response and ledger as they were.
    assert (await read_run(api, report), await stored(migrator_session, report), await ledger(api, report)) == before
    assert before[2]['closing_balance'] == '0.00'
    # A correction of that Vermögensbericht is a new finalization and waits for the draft like any Vermögensbericht of the period.
    later = await correction(api, report)
    refused = await finalize_answer(api, w, later, REPORT)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == refusal(w['draft'])
    await finalize(api, {**w, 'run': w['draft']})
    assert (await finalize_answer(api, w, later, REPORT)).status_code == 200
    assert (await ledger(api, later))['closing_balance'] == '600.00'


@pytest.mark.engine_m4_20
async def test_a_jahresabrechnung_of_the_period_without_a_correction_draft_is_no_reason_to_refuse(client_a_admin, seed_data):
    api = client_a_admin
    w = await finalized_2025(api, seed_data)
    report = await asset_report(api, w, 2025)
    assert (await calculate(api, w, report, REPORT))['closing_balance'] == '0.00'
    assert (await finalize_answer(api, w, report, REPORT)).status_code == 200


# ---------------------------------------------------------------------------
# Which statement is copied: the rows (statements in Abrechnungskreise of one property)
# ---------------------------------------------------------------------------
# Rows: the chains (states root first, scope, kind, period), then the Vermögensbericht that is finalized (kind, scope, period) and the
# correction draft among the chains' members as (chain, member) when it is refused for it, None when it is not.
ROWS = {
    # --- refused
    'jahresabrechnung-with-a-correction-draft': ([(['finalized', 'draft'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25), (0, 1)),
    'correction-of-a-correction': ([(['finalized', 'finalized', 'draft'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25), (0, 2)),
    'the-copy-wins-over-a-draft-of-the-year-before': (
        [(['finalized', 'draft'], 'scope', WEG, Y25), (['finalized', 'draft'], 'second', WEG, Y24)], (REPORT, 'scope', Y25), (0, 1)),
    # --- not refused
    'jahresabrechnung-without-a-correction': ([(['finalized'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25), None),
    'finalized-correction': ([(['finalized', 'finalized'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25), None),
    'chain-of-three-finalized': ([(['finalized', 'finalized', 'finalized'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25), None),
    'a-draft-that-was-never-finalized': ([(['draft'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25), None),
    'no-jahresabrechnung-of-the-period': ([], (REPORT, 'scope', Y25), None),
    # Another period: the year before is the case of #1117 (a Vermögensbericht that copies reads no year before), the year after
    # is no source of this reserve.
    'draft-of-the-year-before-while-the-period-is-copied': (
        [(['finalized'], 'scope', WEG, Y25), (['finalized', 'draft'], 'second', WEG, Y24)], (REPORT, 'scope', Y25), None),
    'draft-of-the-year-after': ([(['finalized'], 'scope', WEG, Y25), (['finalized', 'draft'], 'scope', WEG, Y26)], (REPORT, 'scope', Y25), None),
    # Another Abrechnungskreis than the one of the Vermögensbericht: its statement is not copied.
    'draft-in-another-whole-property-abrechnungskreis': ([(['finalized', 'draft'], 'second', WEG, Y25)], (REPORT, 'scope', Y25), None),
    'draft-in-a-teil-abrechnungskreis': ([(['finalized', 'draft'], 'partial', WEG, Y25)], (REPORT, 'scope', Y25), None),
}


@pytest.mark.engine_m4_19
@pytest.mark.parametrize('row', sorted(ROWS))
async def test_the_statement_a_vermoegensbericht_copies_is_the_one_whose_correction_draft_it_waits_for(migrator_session, scope_seed, row):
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
        assert found is not None
        assert (found.statement.id, found.draft_id, found.copied) == (members[chain][member - 1], members[chain][member], True)
        assert (found.statement.period_start, found.statement.period_end) == (date(2025, 1, 1), date(2025, 12, 31))
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.parametrize('row', [name for name in sorted(ROWS) if ROWS[name][2] is not None])
async def test_finalizing_answers_409_with_the_code_the_period_the_draft_and_the_german_text(migrator_session, scope_seed, row):
    chains, run, expected = ROWS[row]
    ids, members, drafted = await build_rows(migrator_session, scope_seed, chains, run)
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        service = WegSettlementService(session, ids['org'], ids['actor'])
        with pytest.raises(HTTPException) as refused:
            async with session.begin_nested():
                await service.finalize_asset_report(drafted, AssetReportInputs())
        assert refused.value.status_code == 409
        assert refused.value.detail == refusal(members[expected[0]][expected[1]])
        # The refused Vermögensbericht is still a draft and nothing was written for it.
        state = (await session.execute(text('SELECT status,snapshot_sha256,finalized_at FROM settlement_run WHERE id=:id'), {'id': drafted})).one()
        assert tuple(state) == ('draft', None, None)
    finally:
        await session.execute(text('RESET ROLE'))


async def test_without_a_statement_of_its_period_the_year_before_is_still_the_case_of_1117(migrator_session, scope_seed):
    """No Jahresabrechnung of 2025 is copied, so the reserve starts with the year before: the refusal of #1117, with its own code
    and its own fields, and not the one of this issue."""
    ids, members, drafted = await build_rows(migrator_session, scope_seed, [(['finalized', 'draft'], 'second', WEG, Y24)], (REPORT, 'scope', Y25))
    session = migrator_session
    await actor(session, ids, 'actor')
    try:
        with pytest.raises(HTTPException) as refused:
            async with session.begin_nested():
                await WegSettlementService(session, ids['org'], ids['actor']).finalize_asset_report(drafted, AssetReportInputs())
        assert refused.value.status_code == 409
        assert refused.value.detail == {
            'code': 'weg_previous_year_correction_draft', 'previous_period_start': '2024-01-01', 'previous_period_end': '2024-12-31',
            'correction_draft_id': str(members[0][1]),
            'message': ('Dieser Vermögensbericht kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2024 bis '
                        '31.12.2024 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht schon jetzt.')}
    finally:
        await session.execute(text('RESET ROLE'))


@pytest.mark.engine_m4_19
async def test_a_correction_draft_of_another_property_is_no_reason_to_refuse(migrator_session, scope_seed):
    ids, members, drafted = await build_rows(migrator_session, scope_seed, [(['finalized'], 'scope', WEG, Y25)], (REPORT, 'scope', Y25))
    session = migrator_session
    # The same period of another property of the organization has a correction draft; the property of the report has none.
    await add_chain(session, {**ids, 'property': ids['other_property']}, None, ['finalized', 'draft'], start=Y25[0], end=Y25[1])
    await actor(session, ids, 'actor')
    try:
        loaded = await SettlementRunRepository(session, ids['org']).get_by_id(drafted)
        assert await ReserveLedgerService(session, ids['org'], ids['actor']).source_correction_draft(loaded) is None
    finally:
        await session.execute(text('RESET ROLE'))


# ---------------------------------------------------------------------------
# Concurrency: the check runs under the financial-inputs lock that the creation of a correction takes too
# ---------------------------------------------------------------------------
@pytest.mark.engine_m4_20
@pytest.mark.parametrize('first', ['correction', 'finalization'])
async def test_a_correction_and_the_finalization_of_the_vermoegensbericht_that_wait_for_the_lock_are_decided_in_the_order_they_got_it(
        client_a_admin, seed_data, first):
    """Exactly one of them goes first. A correction that got the lock first is seen by the finalization, which is refused naming it;
    a finalization that got it first is finalized on the statement as it stood (closing 0,00), and the correction is created after it."""
    api = client_a_admin
    w = await finalized_2025(api, seed_data)
    report = await asset_report(api, w, 2025)
    await calculate(api, w, report, REPORT)
    values = await attest(api, w, report, REPORT)
    start = {
        'correction': lambda: api.post(f"/api/settlements/{w['root']}/correction"),
        'finalization': lambda: api.post(f'/api/weg-settlements/asset-reports/{report}/finalize', json=values),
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
        assert finalized.json()['detail'] == refusal(draft)
        assert (await read_run(api, report))['status'] == 'draft'
    else:
        assert finalized.status_code == 200, finalized.text
        assert (await ledger(api, report))['closing_balance'] == '0.00'
        assert (await read_run(api, report))['status'] == 'finalized' and (await read_run(api, draft))['status'] == 'draft'
