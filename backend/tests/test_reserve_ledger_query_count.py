"""The reserve ledger of a draft is read in a number of statements that does not grow with the Hausgeld payments (#1120).

The ledger of a draft takes the reserve cash of every Hausgeld payment since the first standing statement of the reserve from its
plan (`ReserveLedgerService._draft_lam`). A property of fifteen years and sixty units books thousands of such payments, and the
read runs in the request path on one CPU, so the database is asked per plan (its cells, the shares of its payments), never per payment.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text

from app.repositories.settlement_repo import SettlementRunRepository
from app.services.reserve_ledger_service import ReserveLedgerService
from tests.test_m4_weg import HV, RN, _draft_run, _finalize_statement, _owner_payment, _single_unit_weg
from tests.test_weg_payment_record import _organization_of
from tests.test_weg_record_rows import _plan
from tests.weg_record_clock import at, clock as clock  # noqa: F401

# The plan of every year costs 10.000,00 and puts 2.000,00 into the reserve: the Hausgeld instalment is 1.000,00 a month, so 1.000,00 is
# the one amount that is exactly an instalment of the plan (it carries the reserve instalment 166,67); every other amount is no
# instalment and carries the ratio of the whole year (700,00 carries 116,67).
AMOUNTS = ('1000.00', '700.00', '650.00', '300.00', '450.00', '800.00')


async def _draft_of_2027(api, seed, clock, per_year):
    """A new single-unit WEG and its draft statement 2027, with `per_year` Hausgeld payments of Anna in each of 2025, 2026 and 2027,
    the years 2025 and 2026 finalized: payments of three plans, the earlier ones read through the history, the last ones in the
    period of the draft; the first of each year is an exact instalment, the others are not."""
    w = await _single_unit_weg(api, seed, amount='10000.00', reserve='2000.00')
    plans = {2025: w['plan'], 2026: await _plan(api, w, 2026, '10000.00', '2000.00'),
             2027: await _plan(api, w, 2027, '10000.00', '2000.00')}
    for year in (2025, 2026, 2027):
        clock(at(f'{year}-12-20'))
        for month, amount in enumerate(AMOUNTS[:per_year], start=1):
            await _owner_payment(api, w, w['anna'], amount, HV, f'{year}-{month:02d}-10', assigned=(year, month))
        if year < 2027:
            clock(at(f'{year + 1}-01-20'))
            await _finalize_statement(api, await _draft_run(api, w, plans[year], year))
    return w, await _draft_run(api, w, plans[2027], 2027)


async def _read_of(app_rw_session, seed, run):
    """(the number of statements one read of the reserve ledger of `run` sends, the ledger)."""
    org = _organization_of(run)
    actor = text("SELECT set_config('app.current_org_id',:org,true), set_config('app.current_user_id',:actor,true)")
    await app_rw_session.execute(actor, {'org': str(org), 'actor': str(seed['user_a_admin_id'])})
    subject = await SettlementRunRepository(app_rw_session, org).get_by_id(uuid.UUID(run))
    service = ReserveLedgerService(app_rw_session, org, seed['user_a_admin_id'])
    statements = []
    bind = app_rw_session.sync_session.get_bind()

    def listener(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(bind, 'before_cursor_execute', listener)
    try:
        ledger = await service.read(subject)
    finally:
        event.remove(bind, 'before_cursor_execute', listener)
    return len(statements), ledger


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_one_read_of_a_draft_reserve_ledger_costs_the_same_statements_with_two_hausgeld_payments_a_year_and_with_six(
        client_a_admin, seed_data, app_rw_session, clock):
    """No query per payment: with two payments a year (six in all) and with six a year (eighteen in all), each year of both an exact
    instalment of its plan and amounts that are not, one read of the draft 2027 asks the database the same number of questions.
    Before, each payment cost the cells of its plan and, unless it was an instalment, a statement for its share (and one more for
    its plan where the draft has none of its own), so the count grew with the payments."""
    api = client_a_admin
    _, small = await _draft_of_2027(api, seed_data, clock, 2)
    _, large = await _draft_of_2027(api, seed_data, clock, 6)

    few, ledger_few = await _read_of(app_rw_session, seed_data, small)
    many, ledger_many = await _read_of(app_rw_session, seed_data, large)
    assert not ledger_few['frozen'] and not ledger_many['frozen']
    assert few == many, f'{few} statements with 6 payments, {many} with 18'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_one_read_of_an_asset_report_ledger_costs_the_same_statements_with_two_payments_a_year_and_with_six(
        client_a_admin, seed_data, app_rw_session, clock, monkeypatch):
    """The whole-plan-year rule of an asset report (#466) reads per open plan year, never per payment: the report of January to
    June 2027 over the same histories, with a Rücklagenanteil of 2027 so that the rule has something to take out."""
    from app.services import economic_plan_service, weg_settlement_service

    # The plans are final before the ledgers of their years, as the rule asks: they read the same clock.
    monkeypatch.setattr(economic_plan_service, 'datetime', weg_settlement_service.datetime)
    api = client_a_admin
    reports = []
    for per_year in (2, 6):
        clock(at('2024-12-01'))
        w, _ = await _draft_of_2027(api, seed_data, clock, per_year)
        clock(at('2027-07-01'))
        await _owner_payment(api, w, w['anna'], '2000.00', RN, '2027-06-10')
        report = await api.post('/api/weg-settlements/asset-reports', json={
            'property_id': w['property'], 'period_start': '2027-01-01', 'period_end': '2027-06-30'})
        assert report.status_code == 201, report.text
        reports.append(report.json()['id'])

    few, ledger_few = await _read_of(app_rw_session, seed_data, reports[0])
    many, ledger_many = await _read_of(app_rw_session, seed_data, reports[1])
    assert ledger_few['period_only']['taken'] and ledger_many['period_only']['taken']
    assert few == many, f'{few} statements with 7 payments, {many} with 19'
