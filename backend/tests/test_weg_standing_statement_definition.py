"""Which statement stands for a period of a WEG reserve: the one definition and what reads it (issue #1067).

No database: the fragments of `app.repositories.weg_statement_chain` are read as text, the readers are scanned for the
definition, and `ReserveLedgerService.read` is run over fake history rows to show which statement an asset report copies,
which refusal two chains of one period get and which ledger a WEG statement computes. The same rows are decided by the
database in `test_weg_standing_statement.py`.
"""
import inspect
import re
from datetime import date, datetime, timezone
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.repositories import weg_statement_chain
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.settlement_repo import SettlementRunRepository
from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from app.services.reserve_ledger_service import ReserveLedgerService

pytestmark = pytest.mark.no_db

START, END = date(2025, 1, 1), date(2025, 12, 31)
WEG, REPORT = 'WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT'
CONFLICT_MESSAGE = ('Für den Zeitraum 01.01.2025 bis 31.12.2025 gibt es finalisierte WEG-Abrechnungen zweier Abrechnungskreise '
                    'dieses Objekts. Die Rücklagenentwicklung lässt sich darauf nicht berechnen.')


@pytest.mark.parametrize('alias', ['settlement_run', 'r', 'o'])
def test_the_fragments_are_balanced_name_their_alias_and_leave_no_placeholder(alias):
    for sql in (weg_statement_chain.standing_sql(alias), weg_statement_chain.counting_sql(alias),
                weg_statement_chain.scope_sql(alias), weg_statement_chain.correction_draft_sql(alias),
                weg_statement_chain.chain_root_sql(f'{alias}.id', f'{alias}.organization_id')):
        assert sql.count('(') == sql.count(')') and '{' not in sql and '}' not in sql
        assert f'{alias}.organization_id' in sql
    standing = ' '.join(weg_statement_chain.standing_sql(alias).split())
    assert f"{alias}.status = 'finalized'" in standing
    assert f"w_s.id = {alias}.superseded_by_id AND w_s.status = 'finalized'" in standing
    # Nothing a reader needs is bound by the fragment: a reader brings its own parameters.
    assert ':' not in weg_statement_chain.standing_sql(alias) and ':' not in weg_statement_chain.counting_sql(alias)
    assert ':' not in weg_statement_chain.correction_draft_sql(alias)


@pytest.mark.parametrize('alias', ['settlement_run', 'r'])
def test_the_correction_draft_is_the_draft_that_the_pointer_of_a_standing_statement_names(alias):
    """The complement of the finalized successor that ends a standing member: the same pointer, a successor that is a draft (#1117)."""
    draft = ' '.join(weg_statement_chain.correction_draft_sql(alias).split())
    assert f"w_d.organization_id = {alias}.organization_id AND w_d.id = {alias}.superseded_by_id AND w_d.status = 'draft'" in draft
    assert draft.startswith('(SELECT w_d.id FROM settlement_run w_d')


def test_no_inner_alias_of_a_fragment_can_capture_the_alias_of_a_reader():
    # A reader names its run `settlement_run`, `r` or `o`; every alias inside a fragment starts with `w_`.
    sql = weg_statement_chain.counting_sql('o') + weg_statement_chain.standing_sql('o')
    inner = set(re.findall(r'(?:FROM|JOIN)\s+(?:settlement_run|accounting_scope_binding)\s+(\w+)', sql))
    assert inner and all(name.startswith('w_') for name in inner)


READERS = {
    'ReserveLedgerRepository.finalized': ReserveLedgerRepository.finalized,
    'WegPaymentYearRepository.previous_statement': WegPaymentYearRepository.previous_statement,
    'WegCostPaymentRepository.frozen_charges': WegCostPaymentRepository.frozen_charges,
    'SettlementRunRepository._has_conflicting_weg_period': SettlementRunRepository._has_conflicting_weg_period,
}


@pytest.mark.parametrize('name', sorted(READERS))
def test_each_reader_of_the_standing_statement_uses_the_one_definition(name):
    source = inspect.getsource(READERS[name])
    code = '\n'.join(line for line in source.splitlines() if not line.lstrip().startswith(('#', '"""')))
    assert re.search(r'\bstanding(_sql)?\(', code), f'{name} does not read the standing definition'
    assert 'superseded_by_id' not in code, f'{name} decides what stands by the pointer of a correction itself'


def test_the_reader_of_a_correction_draft_uses_the_one_definition_and_the_prior_is_chosen_in_one_place():
    code = '\n'.join(line for line in inspect.getsource(ReserveLedgerRepository.correction_draft_id).splitlines()
                     if not line.lstrip().startswith(('#', '"""')))
    assert 'correction_draft_sql(' in code and 'superseded_by_id' not in code
    # The statement whose closing balance a reserve starts with is chosen by `_opening_source` alone: the opening balance, the
    # asset report's copy and the refusal to finalize read it from there.
    for name in ('read_with_record', 'source_correction_draft'):
        assert '_opening_source(' in inspect.getsource(getattr(ReserveLedgerService, name)), name
    choice = 'next((r for r, sphere in compatible if r.period_end < run.period_start)'
    assert inspect.getsource(ReserveLedgerService).count(choice) == 1 and choice in inspect.getsource(ReserveLedgerService._opening_source)


def test_the_refusal_to_finalize_is_one_function_that_both_finalizations_call_once():
    """Issue #1139: the year before (#1117) and the copied statement of the same period are answered by one function, one place."""
    from app.services import weg_settlement_service
    from app.services.weg_settlement_service import WegSettlementService
    module = inspect.getsource(weg_settlement_service)
    assert module.count('.source_correction_draft(') == 1
    for name in ('finalize_weg', 'finalize_asset_report'):
        assert inspect.getsource(getattr(WegSettlementService, name)).count('self._require_reserve_source_settled(') == 1, name
    refusal = inspect.getsource(WegSettlementService._require_reserve_source_settled)
    for code in ('weg_previous_year_correction_draft', 'weg_period_correction_draft'):
        assert module.count(f"'{code}'") == 1 and f"'{code}'" in refusal, code


def statement(identifier, kind=WEG, closing='500.00', start=START, end=END, opening='0.00'):
    finalized = datetime(end.year + 1, 1, 10, 12, tzinfo=timezone.utc)
    return S(id=identifier, run_type=kind, status='finalized', period_start=start, period_end=end, management_mandate_id=None,
             finalized_at=finalized, created_at=finalized, engine_version='m4.18.0',
             snapshot_payload={'reserve_ledger': {'opening_balance': opening, 'closing_balance': closing, 'entries': []}})


def scope(identifier, whole_property=True):
    return S(id=identifier, whole_property=whole_property, scope_type='WEG')


def draft(kind=WEG, start=START, end=END):
    return S(id='draft', run_type=kind, status='draft', period_start=start, period_end=end, management_mandate_id=None,
             economic_plan_id=None, property_id='property')


def ledger_service(rows, current=None):
    """The service over a fake repository; the payment record of the draft is empty (#1120: the ledger is computed from it, which
    needs the database) and every statement is a chain of its own."""
    from app.engine.payment_record import PaymentRecord

    service = ReserveLedgerService(None, 'org', 'actor')
    service.repo = S(finalized=AsyncMock(return_value=rows), current_scope=AsyncMock(return_value=current),
                     plans=AsyncMock(return_value=[]), owner_units=AsyncMock(return_value={}),
                     entries=AsyncMock(return_value=[]), payments=AsyncMock(return_value=[]),
                     chain_members=AsyncMock(return_value={}))
    service._record = AsyncMock(return_value=PaymentRecord())
    return service


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_weg_statement_never_copies_the_ledger_of_its_own_chain():
    # The standing statement of the period is the root while its correction is a draft: the correction computes its own.
    root = statement('root', closing='0.00')
    ledger = await ledger_service([(root, None)]).read(draft(WEG))
    assert ledger['frozen'] is False and ledger['opening_balance'] == '0.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_second_weg_statement_of_the_period_computes_its_own_ledger_too():
    ledger = await ledger_service([(statement('first', closing='900.00'), None)]).read(draft(WEG))
    assert ledger['frozen'] is False and ledger['closing_balance'] == '0.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_an_asset_report_copies_the_ledger_of_the_standing_weg_statement_of_its_period():
    ledger = await ledger_service([(statement('root', closing='500.00'), None)]).read(draft(REPORT))
    assert ledger['frozen'] is True and ledger['closing_balance'] == '500.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_an_asset_report_does_not_copy_another_asset_report():
    ledger = await ledger_service([(statement('report', REPORT, closing='900.00'), None)]).read(draft(REPORT))
    assert ledger['frozen'] is False and ledger['closing_balance'] == '0.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_an_asset_report_does_not_copy_a_statement_of_another_accounting_scope():
    rows = [(statement('other', closing='900.00'), scope('b', whole_property=False))]
    ledger = await ledger_service(rows, scope('a', whole_property=False)).read(draft(REPORT))
    assert ledger['frozen'] is False and ledger['closing_balance'] == '0.00'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_next_period_opens_with_the_closing_of_the_standing_statement():
    # 2025 opened at the 7,00 the year before closed with; the next period opens at what the standing statements add up to
    # (#1120): 0,00 + 7,00 + (500,00 - 7,00) = 500,00, the closing of the standing statement
    rows = [(statement('root', closing='500.00', opening='7.00'), None), (statement('older', closing='7.00', start=date(2024, 1, 1),
                                                                                       end=date(2024, 12, 31)), None)]
    ledger = await ledger_service(rows).read(draft(WEG, date(2026, 1, 1), date(2026, 12, 31)))
    assert ledger['opening_balance'] == '500.00' and ledger['opening_source_run_id'] == 'root'


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('current', [scope('a'), scope('b')])
async def test_standing_statements_of_two_whole_property_scopes_of_one_period_refuse_every_computation(current):
    rows = [(statement('first'), scope('a')), (statement('second', closing='900.00'), scope('b'))]
    for run in (draft(WEG, date(2026, 1, 1), date(2026, 12, 31)), draft(REPORT, date(2026, 1, 1), date(2026, 12, 31)), draft(REPORT)):
        with pytest.raises(HTTPException) as refused:
            await ledger_service(rows, current).read(run)
        assert refused.value.status_code == 409
        assert refused.value.detail == {'code': 'RESERVE_PERIOD_CONFLICT', 'previous_period_start': '2025-01-01',
                                        'previous_period_end': '2025-12-31', 'message': CONFLICT_MESSAGE}


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_the_refusal_names_the_newest_period_that_two_scopes_both_hold():
    rows = [(statement('c1', start=date(2026, 1, 1), end=date(2026, 12, 31)), scope('a')),
            (statement('c2', start=date(2026, 1, 1), end=date(2026, 12, 31)), scope('b')),
            (statement('b1'), scope('a')), (statement('b2'), scope('b'))]
    with pytest.raises(HTTPException) as refused:
        await ledger_service(rows, scope('a')).read(draft(WEG, date(2027, 1, 1), date(2027, 12, 31)))
    assert (refused.value.detail['previous_period_start'], refused.value.detail['previous_period_end']) == ('2026-01-01', '2026-12-31')
    assert refused.value.detail['message'].startswith('Für den Zeitraum 01.01.2026 bis 31.12.2026 ')


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
@pytest.mark.parametrize('rows,current', [
    # An annual statement and an asset report of one period are not two statements.
    ([(statement('annual'), scope('a')), (statement('report', REPORT), scope('b'))], scope('a')),
    # Two scopes, two periods.
    ([(statement('2025'), scope('a')), (statement('2024', start=date(2024, 1, 1), end=date(2024, 12, 31)), scope('b'))], scope('a')),
    # The other scope is not part of this reserve: it is not whole-property.
    ([(statement('first'), scope('a')), (statement('second'), scope('b', whole_property=False))], scope('a')),
    # The computing scope is not whole-property either, so it sees its own statements only.
    ([(statement('first'), scope('a', whole_property=False)), (statement('second'), scope('b'))], scope('a', whole_property=False)),
], ids=['annual-and-report', 'two-periods', 'other-scope-narrow', 'own-scope-narrow'])
async def test_other_rows_are_no_conflict(rows, current):
    ledger = await ledger_service(rows, current).read(draft(WEG, date(2026, 1, 1), date(2026, 12, 31)))
    assert ledger['frozen'] is False


# ---------------------------------------------------------------------------
# The statement whose closing balance the reserve starts with, and its correction draft (issue #1117)
# ---------------------------------------------------------------------------
def prior_service(rows, current=None, drafts=None):
    """`ledger_service` whose repository knows `drafts`: statement id -> id of its correction draft."""
    service = ledger_service(rows, current)
    service.repo.correction_draft_id = AsyncMock(side_effect=lambda statement_id: (drafts or {}).get(statement_id))
    return service


def draft_of(start, end, kind=WEG):
    return draft(kind, start, end)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', [WEG, REPORT])
async def test_the_refusal_asks_for_the_correction_draft_of_the_statement_the_opening_balance_comes_from(kind):
    rows = [(statement('2025', closing='500.00'), None), (statement('2024', closing='7.00', start=date(2024, 1, 1), end=date(2024, 12, 31)), None)]
    service = prior_service(rows, drafts={'2025': 'draft-2025', '2024': 'draft-2024'})
    found = await service.source_correction_draft(draft_of(date(2026, 1, 1), date(2026, 12, 31), kind))
    assert (found.statement.id, found.draft_id) == ('2025', 'draft-2025')
    service.repo.correction_draft_id.assert_awaited_once_with('2025')
    # The same statement gives the opening balance of the ledger.
    assert (await service.read(draft_of(date(2026, 1, 1), date(2026, 12, 31), kind)))['opening_source_run_id'] == '2025'


@pytest.mark.asyncio
async def test_no_correction_draft_no_refusal_and_a_gap_is_left_to_the_ledger():
    rows = [(statement('2025'), None)]
    assert await prior_service(rows).source_correction_draft(draft_of(date(2026, 1, 1), date(2026, 12, 31))) is None
    # 2025 is not the year before 2027: the ledger answers `RESERVE_PERIOD_GAP`, the refusal to finalize does not guess.
    service = prior_service(rows, drafts={'2025': 'draft-2025'})
    assert await service.source_correction_draft(draft_of(date(2027, 1, 1), date(2027, 12, 31))) is None
    service.repo.correction_draft_id.assert_not_awaited()
    with pytest.raises(HTTPException) as gap:
        await service.read(draft_of(date(2027, 1, 1), date(2027, 12, 31)))
    assert gap.value.detail['code'] == 'RESERVE_PERIOD_GAP'
    assert await prior_service([]).source_correction_draft(draft_of(date(2026, 1, 1), date(2026, 12, 31))) is None


@pytest.mark.asyncio
async def test_an_asset_report_that_copies_the_ledger_of_its_period_reads_no_year_before():
    rows = [(statement('2025'), None), (statement('2024', start=date(2024, 1, 1), end=date(2024, 12, 31)), None)]
    service = prior_service(rows, drafts={'2024': 'draft-2024'})
    assert await service.source_correction_draft(draft_of(START, END, REPORT)) is None
    # It asks for the draft of the statement it copies and of no other (#1139).
    service.repo.correction_draft_id.assert_awaited_once_with('2025')


@pytest.mark.asyncio
async def test_an_asset_report_that_copies_the_ledger_of_its_period_waits_for_the_correction_draft_of_that_statement():
    """Issue #1139: the statement whose ledger is copied is the source, as the year before is for a statement that does not copy."""
    rows = [(statement('2025'), None), (statement('2024', start=date(2024, 1, 1), end=date(2024, 12, 31)), None)]
    service = prior_service(rows, drafts={'2025': 'draft-2025', '2024': 'draft-2024'})
    found = await service.source_correction_draft(draft_of(START, END, REPORT))
    assert (found.statement.id, found.draft_id, found.copied) == ('2025', 'draft-2025', True)
    service.repo.correction_draft_id.assert_awaited_once_with('2025')
    # The ledger it reads is the one of the same statement.
    assert (await service.read(draft_of(START, END, REPORT)))['closing_balance'] == '500.00'


@pytest.mark.asyncio
async def test_a_weg_statement_never_waits_for_a_draft_of_its_own_period():
    """A Jahresabrechnung computes its own ledger: the draft of the statement of its period (its own chain) refuses nothing."""
    rows = [(statement('2025'), None)]
    service = prior_service(rows, drafts={'2025': 'draft-2025'})
    assert await service.source_correction_draft(draft_of(START, END, WEG)) is None
    service.repo.correction_draft_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_year_before_is_not_a_copy():
    """The two cases are told apart by what the answer says, so that the refusal can name the right period and code."""
    rows = [(statement('2025'), None)]
    found = await prior_service(rows, drafts={'2025': 'draft-2025'}).source_correction_draft(draft_of(date(2026, 1, 1), date(2026, 12, 31), REPORT))
    assert (found.statement.id, found.draft_id, found.copied) == ('2025', 'draft-2025', False)


@pytest.mark.asyncio
@pytest.mark.parametrize('rows,current,run_scope_kind,expected', [
    # Another whole-property scope of the reserve feeds it (one reserve, Kreis A until 2025, Kreis B from 2026).
    ([(statement('a2025'), scope('a'))], scope('b'), WEG, 'a2025'),
    # A scope that is not the whole property is another reserve: it neither feeds the whole-property run ...
    ([(statement('p2025'), scope('p', whole_property=False))], scope('a'), WEG, None),
    # ... nor is fed by it.
    ([(statement('a2025'), scope('a'))], scope('p', whole_property=False), WEG, None),
    ([(statement('p2025'), scope('p', whole_property=False))], scope('p', whole_property=False), WEG, 'p2025'),
], ids=['other-whole-property-scope', 'teil-does-not-feed-whole', 'whole-does-not-feed-teil', 'teil-feeds-itself'])
async def test_only_the_statements_of_the_reserve_of_the_run_are_its_year_before(rows, current, run_scope_kind, expected):
    drafts = {row.id: f'draft-{row.id}' for row, _ in rows}
    service = prior_service(rows, current, drafts)
    found = await service.source_correction_draft(draft_of(date(2026, 1, 1), date(2026, 12, 31), run_scope_kind))
    assert (found.statement.id if found else None) == expected
