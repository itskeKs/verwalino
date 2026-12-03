"""Which statement stands for a period of a WEG reserve: the one definition and what reads it (issue #1067).

No database: the fragments of `app.repositories.weg_statement_chain` are read as text, the readers are scanned for the
definition, and `ReserveLedgerService.read` is run over fake history rows to show which statement an asset report copies,
which refusal two chains of one period get and which ledger a WEG statement computes. The same rows are decided by the
database in `test_weg_standing_statement.py`.
"""
import inspect
import re
from datetime import date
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
                weg_statement_chain.scope_sql(alias),
                weg_statement_chain.chain_root_sql(f'{alias}.id', f'{alias}.organization_id')):
        assert sql.count('(') == sql.count(')') and '{' not in sql and '}' not in sql
        assert f'{alias}.organization_id' in sql
    standing = ' '.join(weg_statement_chain.standing_sql(alias).split())
    assert f"{alias}.status = 'finalized'" in standing
    assert f"w_s.id = {alias}.superseded_by_id AND w_s.status = 'finalized'" in standing
    # Nothing a reader needs is bound by the fragment: a reader brings its own parameters.
    assert ':' not in weg_statement_chain.standing_sql(alias) and ':' not in weg_statement_chain.counting_sql(alias)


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


def statement(identifier, kind=WEG, closing='500.00', start=START, end=END):
    return S(id=identifier, run_type=kind, status='finalized', period_start=start, period_end=end, management_mandate_id=None,
             snapshot_payload={'reserve_ledger': {'closing_balance': closing, 'entries': []}})


def scope(identifier, whole_property=True):
    return S(id=identifier, whole_property=whole_property, scope_type='WEG')


def draft(kind=WEG, start=START, end=END):
    return S(id='draft', run_type=kind, status='draft', period_start=start, period_end=end, management_mandate_id=None,
             economic_plan_id=None)


def ledger_service(rows, current=None):
    service = ReserveLedgerService(None, 'org', 'actor')
    service.repo = S(finalized=AsyncMock(return_value=rows), current_scope=AsyncMock(return_value=current),
                     plans=AsyncMock(return_value=[]), owner_units=AsyncMock(return_value={}),
                     entries=AsyncMock(return_value=[]), payments=AsyncMock(return_value=[]))
    return service


@pytest.mark.asyncio
async def test_a_weg_statement_never_copies_the_ledger_of_its_own_chain():
    # The standing statement of the period is the root while its correction is a draft: the correction computes its own.
    root = statement('root', closing='0.00')
    ledger = await ledger_service([(root, None)]).read(draft(WEG))
    assert ledger['frozen'] is False and ledger['opening_balance'] == '0.00'


@pytest.mark.asyncio
async def test_a_second_weg_statement_of_the_period_computes_its_own_ledger_too():
    ledger = await ledger_service([(statement('first', closing='900.00'), None)]).read(draft(WEG))
    assert ledger['frozen'] is False and ledger['closing_balance'] == '0.00'


@pytest.mark.asyncio
async def test_an_asset_report_copies_the_ledger_of_the_standing_weg_statement_of_its_period():
    ledger = await ledger_service([(statement('root', closing='500.00'), None)]).read(draft(REPORT))
    assert ledger['frozen'] is True and ledger['closing_balance'] == '500.00'


@pytest.mark.asyncio
async def test_an_asset_report_does_not_copy_another_asset_report():
    ledger = await ledger_service([(statement('report', REPORT, closing='900.00'), None)]).read(draft(REPORT))
    assert ledger['frozen'] is False and ledger['closing_balance'] == '0.00'


@pytest.mark.asyncio
async def test_an_asset_report_does_not_copy_a_statement_of_another_accounting_scope():
    rows = [(statement('other', closing='900.00'), scope('b', whole_property=False))]
    ledger = await ledger_service(rows, scope('a', whole_property=False)).read(draft(REPORT))
    assert ledger['frozen'] is False and ledger['closing_balance'] == '0.00'


@pytest.mark.asyncio
async def test_the_next_period_opens_with_the_closing_of_the_standing_statement():
    rows = [(statement('root', closing='500.00'), None), (statement('older', closing='7.00', start=date(2024, 1, 1),
                                                                    end=date(2024, 12, 31)), None)]
    ledger = await ledger_service(rows).read(draft(WEG, date(2026, 1, 1), date(2026, 12, 31)))
    assert ledger['opening_balance'] == '500.00' and ledger['opening_source_run_id'] == 'root'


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


@pytest.mark.asyncio
async def test_the_refusal_names_the_newest_period_that_two_scopes_both_hold():
    rows = [(statement('c1', start=date(2026, 1, 1), end=date(2026, 12, 31)), scope('a')),
            (statement('c2', start=date(2026, 1, 1), end=date(2026, 12, 31)), scope('b')),
            (statement('b1'), scope('a')), (statement('b2'), scope('b'))]
    with pytest.raises(HTTPException) as refused:
        await ledger_service(rows, scope('a')).read(draft(WEG, date(2027, 1, 1), date(2027, 12, 31)))
    assert (refused.value.detail['previous_period_start'], refused.value.detail['previous_period_end']) == ('2026-01-01', '2026-12-31')
    assert refused.value.detail['message'].startswith('Für den Zeitraum 01.01.2026 bis 31.12.2026 ')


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
