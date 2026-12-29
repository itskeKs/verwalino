"""An asset report takes the reserve part of the Hausgeld once (#466, engine m4.19.1): a report of days inside a plan year
measures the Rücklagenanteile against the whole plan years, where the history of the reserve is plain; every other ledger is
today's.

No database: `tests.reserve_history` runs the ledger's own code over a property in memory. Unless a test says otherwise the
plan is 7,800 Hausgeld of which 3,600 reserve, and H 4,200 (reserve part 1,938.46) and R 3,600 are paid on 01.02.2025: the
reserve holds 3,600.00, today's report shows 5,538.46. The expected figures are derived by hand, never taken from the code.
"""
import random
from datetime import date as D, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.engine.payment_placement import R6, REMAINDER, RecordRefusal
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from app.services.payment_service import PaymentService
from app.services.reserve_ledger_service import ReserveLedgerService
from tests.reserve_history import (
    ANNA, AUG, CAL, FIS, H1, H2, H26, H26B, H27, H27B, MAR, ORG, UPDATE, USER, History, annual, assign, calendar_with,
    counter, engine, fiscal, half, hg, holds, manual, names, no_time, opening, plan, plans, quarter, ra, report, sold, sold_late,
    storno, twin, uid, wd, year,
)

pytestmark = pytest.mark.no_db

Y25, Y26 = year(2025), year(2026)
HF, RF = hg(), ra()
N, M = hg(day=D(2026, 2, 1), name='N'), ra(day=D(2026, 2, 1), name='M')
JAN = D(2026, 1, 15)


def closings(ledgers):
    return [x if isinstance(x, str) else x['closing_balance'] for x in ledgers]


def figures(ledger):
    """Every field but the named adjustment of the opening, which a ledger after a changed one shows."""
    return ledger if isinstance(ledger, str) else {k: v for k, v in ledger.items() if k != 'opening_corrections'}


async def play(monkeypatch, *steps, plan_set=CAL, holdings=ANNA, rule=True):
    return await History(monkeypatch, plan_set, holdings, rule=rule).play(*steps)


def check(ledgers, want):
    """The closing of each ledger; None stands for one the source gives no figure for."""
    assert len(ledgers) == len(want), closings(ledgers)
    assert [w and c for c, w in zip(closings(ledgers), want)] == want, closings(ledgers)


def split_rows(ledger):
    return [(row['date'], row['amount']) for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE']


# ------------------------------------------------------------------------------------------------------------ the issue
@pytest.mark.parametrize('period', [H1, quarter(2025, 1), (D(2025, 1, 1), D(2025, 11, 30))], ids=['H1', 'Q1', '11 months'])
async def test_the_issue_example_on_the_released_engine(monkeypatch, period):
    """No engine pin: an engine that leaves this report at 5,538.46 (the block ledger of m4.20.0 does not read the rule)
    must not be released without carrying it."""
    today, = await play(monkeypatch, HF, RF, report(period), rule=False)
    shown, = await play(monkeypatch, HF, RF, report(period))

    assert today['closing_balance'] == '5538.46'
    assert shown['closing_balance'] == shown['contributions_total'] == '3600.00'
    assert split_rows(shown) == [(str(period[1]), '-1938.46')]
    assert shown['period_only'] == {'opening_balance': '0.00', 'closing_balance': '5538.46',
                                    'taken': {str(uid('Anna')): '1938.46'}}
    assert shown['opening_corrections'] == '0.00'


async def test_calendar_reports_over_fiscal_plans(monkeypatch):
    n, m = hg(day=D(2025, 9, 1), name='N'), ra(day=D(2025, 9, 1), name='M')

    ledgers = await play(monkeypatch, HF, RF, report(Y25), n, m, report(Y25), report(Y26), plan_set=FIS)

    check(ledgers, ['3600.00', '7200.00', '7200.00'])


async def test_an_update_between_two_reports(monkeypatch):
    """The first half was finalized before the update and stays; the second takes the split once, and the third goes on."""
    first, second, third = await play(monkeypatch, HF, RF, report(H1), UPDATE, report(H2), report(H26))

    check([first, second, third], ['5538.46', '3600.00', '3600.00'])
    assert second['opening_balance'] == '5538.46' and split_rows(second) == [('2025-12-31', '-1938.46')]
    assert third['opening_balance'] == '3600.00' and third['opening_corrections'] == '0.00' and not split_rows(third)


async def test_an_annual_statement_after_reports_is_todays_and_names_the_difference(monkeypatch):
    """The annual statement never takes the rule: it opens at the sum the histories read, and says so."""
    steps = [HF, RF, report(H1), report(H2), annual(Y26), report(H27)]

    today = await play(monkeypatch, *steps, rule=False)
    shown = await play(monkeypatch, *steps)

    check(shown, ['3600.00', '3600.00', '5538.46', '3600.00'])
    assert figures(shown[2]) == figures(today[2])
    assert shown[2]['opening_corrections'] == '1938.46'
    # The annual statement ended the carry. Reusing the last report's 1,938.46 here would open at 3,600.00 with -1,938.46.
    assert shown[3]['opening_balance'] == '5538.46'
    assert shown[3]['opening_corrections'] == '0.00'


@pytest.mark.parametrize('holdings,steps,want', [
    (sold(D(2025, 1, 1)), [hg(owner='Bernd'), ra(owner='Bernd'), report(H1), report(H2)], ['3600.00', '3600.00']),
    (sold(D(2026, 1, 1)), [HF, RF, report(H1), report(H2), hg(day=D(2026, 2, 1), owner='Bernd', name='N'),
                           ra(day=D(2026, 2, 1), owner='Bernd', name='M'), report(H26)], ['3600.00', '3600.00', '7200.00']),
    (sold(D(2025, 12, 31)), [HF, RF, report(H1), report(H2)], ['5538.46', '5538.46']),
], ids=['sale on 01.01.', 'sale on the next 01.01.', 'sale on 31.12.: as today'])
async def test_sales_at_the_bounds_of_a_plan_year(monkeypatch, holdings, steps, want):
    check(await play(monkeypatch, *steps, holdings=holdings), want)


async def test_a_payer_with_a_unit_the_plan_does_not_name_keeps_his_share(monkeypatch):
    ledger, = await play(monkeypatch, HF, RF, ra('500', owner='Carla', name='C'), report(H1),
                         holdings=(holds('Anna'), holds('Carla', unit='v')))

    assert ledger['closing_balance'] == '4100.00'


@pytest.mark.parametrize('entries,shown,other', [
    ([], '3600.00', '5538.46'),
    ([manual(H1, '100')], '5638.46', '3600.00'),
], ids=['plain', 'hand correction'])
async def test_the_shown_opening_typed_back_changes_nothing(monkeypatch, entries, shown, other):
    """Only the opening displayed by the second report can be typed back. A hand correction keeps the full 5,538.46 plus 100."""
    history = History(monkeypatch)
    await history.play(HF, RF, *entries, report(H1))
    run = history.draft('VERMOEGENSBERICHT', *H2)
    service = ReserveLedgerService(history.session(), ORG, USER)
    monkeypatch.setattr(service.repo, 'has_finalized_opening_period', AsyncMock(return_value=False))
    before = list(history.entries)
    values = SimpleNamespace(reserve_opening_balance=Decimal(shown), reserve_contributions_total=None,
                             reserve_withdrawals_total=None, reserve_override_reason='Opening')

    await service.apply_typed_overrides(run, values)
    assert history.entries == before

    values.reserve_opening_balance = Decimal(other)
    with pytest.raises(HTTPException) as refusal:
        await service.apply_typed_overrides(run, values)
    assert refusal.value.detail['code'] == 'RESERVE_OPENING_IMPORT_ONLY'
    assert history.entries == before


@pytest.mark.parametrize('reason, code', [
    ('Opening checked', 'RESERVE_OPENING_IMPORT_ONLY'),
    ('', 'RESERVE_CORRECTION_REASON_REQUIRED'),
])
async def test_an_unavailable_calculation_still_allows_the_unchanged_head_at_attestation(monkeypatch, reason, code):
    history = History(monkeypatch)
    await history.play(HF, report(H1))
    run = history.draft('VERMOEGENSBERICHT', *H2)
    service = ReserveLedgerService(history.session(), ORG, USER)
    refusal = HTTPException(422, {'code': 'RESERVE_PLAN_REQUIRED'})
    monkeypatch.setattr(service, 'read', AsyncMock(side_effect=refusal))
    monkeypatch.setattr(service.repo, 'has_finalized_opening_period', AsyncMock(return_value=False))
    values = SimpleNamespace(reserve_opening_balance=Decimal('1938.46'), reserve_override_reason=reason)

    await service.apply_typed_overrides(run, values)
    values.reserve_opening_balance = Decimal('2000.00')
    with pytest.raises(HTTPException) as error:
        await service.apply_typed_overrides(run, values)
    assert error.value.status_code == 422
    assert error.value.detail['code'] == code
    assert not history.entries


# --------------------------------------------------------------------------------------- the sequences of the reviews
HALVES = [HF, RF, report(H1), report(H2)]
FIX = manual(Y26, '-1938.46')
F25 = fiscal(2025)
FIX25 = manual(F25, '-1938.46')
RIGHT, TODAY = '3600.00', '5538.46'
QUARTERS = [step for i, month in enumerate((2, 5, 8, 11), 1) for step in (
    hg('1050', D(2025, month, 1), name=f'H{i}'), ra('900', D(2025, month, 1), name=f'R{i}'), report(quarter(2025, i)))]


@pytest.mark.parametrize('plan_set,steps,want', [
    pytest.param(CAL, [*HALVES, FIX, annual(Y26), report(H27)], [RIGHT] * 4, id='r5 A1'),
    pytest.param(CAL, [*HALVES, FIX, annual(Y26), UPDATE, report(H27)], [TODAY, TODAY, RIGHT, RIGHT], id='r5 A2'),
    pytest.param(CAL, [*HALVES, FIX, annual(Y26), UPDATE, report(H27), report(H27B)], [TODAY, TODAY, RIGHT, RIGHT, RIGHT],
                 id='r5 A3'),
    pytest.param(FIS, [HF, RF, report(half(2024, 2)), report(H1), FIX25, annual(F25), report(H26B)],
                 ['0.00', RIGHT, RIGHT, RIGHT], id='r5 A4 fiscal'),
    # The annual statement is today's ledger, and the report above it too: 100.00 more than today's 5,538.46 (by hand 3,700.00).
    pytest.param(CAL, [*HALVES, manual(Y26, '100'), annual(Y26), report(H27)], [RIGHT, RIGHT, '5638.46', '5638.46'],
                 id='r5 A5 real money'),
    pytest.param(CAL, [*HALVES, annual(Y26), FIX, annual(Y26), report(H27)], [RIGHT, RIGHT, TODAY, RIGHT, RIGHT], id='r5 A6'),
    pytest.param(CAL, [*HALVES, FIX, annual(Y26), ra(day=D(2027, 2, 1), name='q'), report(H27)], [RIGHT, RIGHT, RIGHT, '7200.00'],
                 id='r5 A7'),
    pytest.param(CAL, [*HALVES, FIX, annual(Y26), UPDATE, report(H27)], [TODAY, TODAY, RIGHT, RIGHT], id='r5 B-1a'),
    pytest.param(CAL, [*HALVES, FIX, annual(Y26), report(H27)], [RIGHT] * 4, id='r5 B-1b'),
    pytest.param(CAL, [*HALVES, N, M, FIX, annual(Y26), report(H27), report(H27B)],
                 [RIGHT, RIGHT, '7200.00', '7200.00', '7200.00'], id='r5 B-1f'),
    pytest.param(FIS, [HF, RF, report(H1), FIX25, annual(F25), report(H26B)], [RIGHT] * 3, id='r5 B-1c fiscal'),
    pytest.param(FIS, [hg(day=D(2024, 9, 1)), ra(day=D(2024, 9, 1)), report(half(2024, 2)), report(H1), FIX25, annual(F25),
                       report(H26B)], [RIGHT] * 4, id='r5 B-1g fiscal'),
    # Round six: the two parts of conditions no other case noticed, and the round-three case that was lost.
    pytest.param(FIS, [opening(quarter(2025, 1), '1661.54'), HF, RF, report(quarter(2025, 1)), report(quarter(2025, 2)),
                       report(H2)], ['7200.00'] * 3, id='r6 typed opening in an earlier ledger (10a)'),
    pytest.param(CAL[:1], [HF, RF, report(H1), report(H2), N, assign('N', '0'), plans(CAL), UPDATE, report(H26), report(H26B)],
                 [TODAY] * 4, id='r6 Hausgeld assigned by hand in an open year (8d)'),
    pytest.param(CAL, [*QUARTERS, storno('R1'), storno('H2'), report(quarter(2025, 1)), report(quarter(2025, 2)), report(Y26)],
                 ['1384.62', '2769.24', RIGHT, RIGHT, '484.62', '1384.62', '4153.86'], id='r3 A1 (the last as today)'),
    # A report of a whole plan year holds its split row already: nothing is taken a second time.
    pytest.param(CAL, [HF, RF, report(Y25), annual(Y26), report(H27)], [RIGHT] * 3, id='report of the plan year, then a later year'),
    pytest.param(CAL, [HF, RF, report(Y25), annual(Y25), report(H26)], [RIGHT] * 3, id='report and statement of one period'),
    pytest.param(CAL, [HF, RF, report(Y25), N, M, report(H26), annual(Y25), report(H26B)], [RIGHT, '7200.00', RIGHT, '9138.46'],
                 id='statement below a later report: the report above it as today'),
    # Money received or paid back after the last day of a report does not count in it.
    pytest.param(CAL[:3], [HF, ra('6000', D(2025, 5, 1)), report(quarter(2025, 1)), report(quarter(2025, 2)),
                           report(quarter(2025, 3)), ra('-7000', D(2025, 11, 1), name='X'), report(quarter(2025, 4)), storno('X'),
                           report(H26)], ['1938.46', '6000.00', '6000.00', '938.46', '6000.00'], id='a refund and its Storno'),
    pytest.param(CAL, [ra('100'), ra('7000', AUG, name='X'), report(quarter(2025, 1))], ['100.00'],
                 id='a share paid after the last day'),
])
async def test_sequences_of_the_reviews(monkeypatch, plan_set, steps, want):
    check(await play(monkeypatch, *steps, plan_set=plan_set), want)


def back(amount, day):
    """A Rücklagenanteil booked as „Ausgang“."""
    return ra(f'-{amount}', day, name='b')


@pytest.mark.parametrize('plan_set,steps,want', [
    # Neither the reversed refund nor the reversal of a receipt is money taken out. Counting either OUT would keep 5,538.46.
    pytest.param(CAL, [*HALVES, back('500', JAN), storno('b'), report(H26)], [RIGHT] * 3, id='reversed refund'),
    pytest.param(CAL, [*HALVES, ra('500', JAN, name='b'), storno('b'), report(H26)], [RIGHT] * 3, id='reversal of receipt'),
    pytest.param(CAL, [HF, RF, report(H1), report(H2), back('1938.46', JAN), UPDATE, report(H26)], [TODAY, TODAY, RIGHT],
                 id='P1: R out in the next year'),
    pytest.param(CAL, [HF, RF, report(H1), report(H2), back('1938.46', JAN), annual(Y26), report(H27)], [RIGHT] * 4,
                 id='P2: R out in the next year, new from the start'),
    # An Entnahme inside the first open plan year is no answer to a later year's figure: it counts as money, as it is today.
    pytest.param(CAL, [HF, RF, report(H1), wd('1938.46', AUG), UPDATE, report(H2)], [TODAY, '1661.54'],
                 id='P4: Entnahme inside the plan year counts as money'),
    pytest.param(CAL, [HF, RF, report(H1), report(H2), wd('1938.46', JAN), annual(Y26), UPDATE, report(H27)],
                 [TODAY, TODAY, RIGHT, RIGHT], id='P5: Entnahme in the next year'),
    pytest.param(FIS, [HF, RF, report(H1), back('1938.46', AUG), UPDATE, report(H2)], [TODAY, RIGHT],
                 id='P8: fiscal plan, R out after it'),
    pytest.param(CAL, [HF, RF, report(H1), report(H2), back('3600', D(2026, 1, 1)), report(H26)], [RIGHT, RIGHT, '1938.46'],
                 id='F2: a refund of the next year, as today'),
    # A typed opening is money (no check can tell it apart, and it cannot be changed once the first ledger is final):
    # -1,938.46 typed against the defect is money taken out, so the new report shows 1,661.54 where today shows 3,600.00.
    pytest.param(CAL, [opening(H1, '-1938.46'), HF, RF, report(H1), UPDATE, report(H2)], [RIGHT, '1661.54'],
                 id='O1: a typed opening is money'),
    pytest.param(CAL, [opening(H1, '-1938.46'), HF, RF, report(H1), report(H2), UPDATE, annual(Y26), report(H27)],
                 [RIGHT, RIGHT, RIGHT, '1661.54'], id='O2: a typed opening is money after a closed year'),
])
async def test_bookings_and_openings_that_answer_the_defect(monkeypatch, plan_set, steps, want):
    check(await play(monkeypatch, *steps, plan_set=plan_set), want)


# ------------------------------------------------------------------------------- one history per condition, as today
def condition(id, steps, want, kept=(-1,), wrong=None, plan_set=CAL, holdings=ANNA):
    """`kept` are the ledgers that must be today's, `wrong` what the last of them showed without the condition."""
    return pytest.param(plan_set, holdings, steps, want, kept, wrong, id=id)


UPDATED = [engine(), UPDATE]
TWO_UNITS = (plan(Y25, more=[('v', '1200', '600')]),)


@pytest.mark.parametrize('plan_set,holdings,steps,want,kept,wrong', [
    condition('1 an annual statement', [*HALVES, annual(Y26), report(H27)], [None, None, '5538.46', None], kept=(2,)),
    condition('2 a block ledger (m4.20.0)', [engine('m4.20.0'), HF, RF, report(Y25), report(H26)], [RIGHT, RIGHT],
              kept=(0, 1), wrong='1661.54'),
    condition('3 a v0.1.x report below', [engine('v0.1', RIGHT), HF, RF, report(H1), *UPDATED, report(H2)], [RIGHT, RIGHT],
              wrong='1661.54'),
    condition('3 a v0.4.0 statement below', [engine('m4.4.0'), HF, RF, annual(Y25), *UPDATED, N, M, report(H26)],
              [None, '11076.92']),
    # The old chain leaves 5,538.46. In H1 the 4,800 receipt and 4,200 × 4,800 / 9,000 add 7,040.
    condition('3 an older engine first in a chain', [
        engine('v0.1'), hg(day=D(2025, 12, 13)), ra(day=D(2025, 12, 13)), names('R', 2026, 1), annual(Y25), *UPDATED,
        annual(Y25), N, ra('4800', D(2026, 2, 1), name='M'), report(H26)],
        [None, None, '12578.46'], wrong='10338.46', plan_set=(plan(Y25), plan(Y26, '9000', '4800'))),
    condition('4a a report over days another ledger covers', [HF, report(quarter(2025, 1)), RF, report(H1)],
              ['1938.46', '3600.00']),
    condition('4b a later ledger stands', [HF, RF, annual(Y25), report(H1), report(H2), report(H26)],
              [None, '0.00', '0.00', RIGHT], wrong='1661.54'),
    condition('4b a day no ledger covers', [report(H26), ra(), hg(day=AUG), report(H1), report(half(2026, 2))],
              ['0.00', RIGHT, RIGHT]),
    condition('5 an earlier ledger corrected after a later one', [*HALVES, report(H1), N, M, report(H26)],
              [RIGHT, RIGHT, '5538.46', '11076.92']),
    condition('6a two standing plans of one day', [twin(0), HF, RF, report(H1)], ['5538.46'], wrong='1661.54'),
    condition('6b no plan', [ra('500', D(2025, 11, 1)), report(H1), report(H2)], ['0.00', '0.00'], wrong='500.00',
              plan_set=(), holdings=sold(D(2025, 7, 1))),
    condition('7a plan replaced below a correction', [HF, RF, report(H1), plans(calendar_with('9000', '4800')), report(H1)],
              [RIGHT, '5840.00'], wrong='4800.00'),
    # Both corrections use the first finalization for the time check. The new plan gives
    # 4,200 × 4,800 / 9,000 = 2,240 in Hausgeld, plus 3,600 in reserve, without a whole-year deduction.
    condition('7a plan replaced below two corrections', [
        HF, RF, report(H1), plans(calendar_with('9000', '4800')), report(H1), report(H1)],
        [RIGHT, '5840.00', '5840.00'], kept=(1, 2), wrong='4800.00'),
    condition('7b plan replaced below a later report', [
        HF, ra('2000', D(2025, 4, 1)), report(H1), plans(calendar_with('9000', '4800')), ra('2800', AUG, name='R2'), report(H2)],
        ['3600.00', '6738.46'], wrong='4498.46'),
    condition('7c plan of a closed year replaced', [
        hg('1000', D(2025, 7, 18)), annual(Y25), plans(calendar_with('5000', '0')), N, M, report(H26)], ['461.54', '6000.00'],
        wrong='4061.54'),
    condition('7 plan replaced before correcting the statement', [
        hg('1000', D(2025, 7, 18)), annual(Y25), plans(calendar_with('5000', '0')), annual(Y25), N, M, report(H26)],
        ['461.54', '461.54', '6000.00'], wrong='4061.54'),
    condition('7 a plan without a time', [HF, RF, report(H1), no_time('plan', 0), report(H2)], [RIGHT, '5538.46']),
    condition('8a a correction typed in this report', [HF, RF, manual(H1, '-1938.46'), UPDATE, report(H1)], [RIGHT],
              wrong='1661.54'),
    condition('8b a correction typed in an earlier report', [
        HF, RF, manual(H1, '-1938.46'), report(H1), UPDATE, report(H2)], [RIGHT, RIGHT], wrong='1661.54'),
    condition('8b and taken back', [HF, RF, report(H1), manual(H2, '100'), counter(), report(H2)], [RIGHT, '5538.46']),
    condition('8c a correction typed in an annual statement', [*HALVES, FIX, annual(Y26), report(H27)],
              [None, None, None, RIGHT], wrong='1661.54'),
    condition('8d Hausgeld assigned by hand', [
        HF, RF, report(H1), report(H2), N, assign('N', '0'), plans(CAL), annual(Y26), UPDATE, report(H27)],
        [None, None, None, '5538.46'], plan_set=CAL[:1], wrong='3600.00'),
    condition('9 booked after the annual statement', [HF, RF, annual(Y25), storno('R'), report(Y26)], [RIGHT, '1938.46'],
              wrong='3876.92'),
    # The first statement closed at 3,600. The late 100 adds 46.15 and the new half adds 5,538.46.
    # Including that late Hausgeld in the next year's cover would leave 7,800 - 4,300 = 3,500 unpaid.
    # Taking 3,500 + 1,984.61 - 3,600 out of 9,184.61 would leave 7,300.
    condition('9 booked before correcting the annual statement', [
        RF, annual(Y25), hg('100'), annual(Y25), N, M, report(H26)], [RIGHT, RIGHT, '9184.61'], wrong='7300.00'),
    condition('9 dated 31 December and booked after the first annual statement', [
        RF, annual(Y25), hg('100', Y25[1]), annual(Y25), N, M, report(H26)], [RIGHT, RIGHT, '9184.61'], wrong='7300.00'),
    condition('9 a payment without a time', [HF, RF, no_time('payment', 'H'), annual(Y25), N, M, report(H26)],
              [None, '9138.46']),
    condition('10a a typed opening inside the plan year', [
        opening(H2, '1661.54'), hg(day=AUG), ra(day=AUG), report(H2)], ['7200.00'], wrong='5261.54'),
    condition('10b payments before the first ledger', [ra('7200'), ra('100', AUG, name='R2'), report(H2)], ['100.00'],
              wrong='-3600.00'),
    condition('11a a payer who did not hold all year', [
        report(H1), ra('2600', D(2025, 3, 5), owner='Bernd', name='B'), report(H2)], ['0.00', '2600.00'],
        holdings=sold(D(2026, 4, 1)), wrong='0.00'),
    condition('11b a payer of a closed year who did not hold all of it', [
        ra('1800', D(2025, 11, 1), owner='Bernd', name='a'), ra('1800', D(2026, 2, 1), owner='Bernd', name='b'),
        ra(day=D(2026, 2, 1), owner='Bernd', name='c'), annual(Y25), report(H26)], [None, '5400.00'],
        holdings=sold(D(2025, 7, 1)), wrong='3600.00'),
    condition('11c a sale the plan does not know', [
        sold_late(sold(D(2025, 1, 1))), ra(owner='Bernd'), report(H1), hg(owner='Bernd'), report(H2)],
        [RIGHT, '5538.46'], kept=(0, 1), wrong='0.00'),
    condition('11d a unit without owner', [HF, RF, report(H1)], ['5538.46'], plan_set=TWO_UNITS,
              holdings=(holds('Anna'), holds('Carla', until=MAR, unit='v'))),
    condition('money taken out after the first open plan year', [
        HF, RF, report(H1), report(H2), back('1938.46', JAN), UPDATE, report(H26)], [None, None, RIGHT], wrong='1661.54'),
])
async def test_a_history_that_is_not_plain_keeps_todays_ledger(monkeypatch, plan_set, holdings, steps, want, kept, wrong):
    today = await play(monkeypatch, *steps, plan_set=plan_set, holdings=holdings, rule=False)

    shown = await play(monkeypatch, *steps, plan_set=plan_set, holdings=holdings)

    check(shown, want)
    for index in kept:
        assert figures(shown[index]) == figures(today[index])
    assert wrong is None or closings(shown)[kept[-1]] != wrong


async def test_a_gap_between_earlier_reports_keeps_todays_ledger(monkeypatch):
    """A new gap would be refused at the second report. Model a historical gap on 1 July between two frozen reports
    with no July movements. Only the gap, not the order of finalization, prevents H1 2026 from holding out 1,938.46."""
    history = History(monkeypatch)
    await history.play(*HALVES)
    history.book[-1].period_start = D(2025, 7, 2)

    shown, = await history.play(report(H26))

    assert shown['closing_balance'] == TODAY
    assert 'period_only' not in shown


async def test_a_simulated_whole_year_record_refusal_keeps_todays_ledger(monkeypatch):
    """Simulate a refusal only at the whole-year calculation. The half-year record still succeeds."""
    steps = [HF, RF, annual(Y25), N, M, report(H26)]
    _, today = await play(monkeypatch, *steps, rule=False)
    calls = []

    def refuse(repo, known, plan, *, statements, **kwargs):
        calls.append((plan.period_start, plan.period_end))
        raise RecordRefusal(R6, statements[0], field='paid_advances', owner_id=uid('Anna'), reason=REMAINDER)

    monkeypatch.setattr(WegPaymentYearRepository, 'plan_year_record', refuse)
    _, shown = await play(monkeypatch, *steps)

    assert calls == [Y26]
    assert shown == today
    assert shown['closing_balance'] == '9138.46'


@pytest.mark.parametrize('branch', ['record', 'charges'])
async def test_one_of_two_open_plan_years_refusing_keeps_todays_ledger(monkeypatch, branch):
    """Only 2027 refuses. The 2026 record succeeds, but no partial deduction stands.
    The annual statement closed at 3,600 and each open year adds 1,938.46 + 3,600."""
    steps = [HF, RF, annual(Y25), N, M, report(H26), report(H26B),
             hg(day=D(2027, 2, 1), name='P'), ra(day=D(2027, 2, 1), name='Q')]
    *_, today = await play(monkeypatch, *steps, report(H27), rule=False)
    history = History(monkeypatch)
    await history.play(*steps)
    calls = []
    build = WegPaymentYearRepository.plan_year_record
    totals = PaymentService.owner_plan_charge_totals

    def refuse(repo, known, plan, *, statements, **kwargs):
        calls.append((plan.period_start, plan.period_end))
        if (plan.period_start, plan.period_end) == year(2027) and branch == 'record':
            raise RecordRefusal(R6, statements[0], field='paid_advances', owner_id=uid('Anna'), reason=REMAINDER)
        return build(repo, known, plan, statements=statements, **kwargs)

    async def charges(service, plan, start, end):
        if (start, end) == year(2027) and branch == 'charges':
            raise HTTPException(422, {'code': 'RESERVE_PLAN_REQUIRED'})
        return await totals(service, plan, start, end)

    monkeypatch.setattr(WegPaymentYearRepository, 'plan_year_record', refuse)
    monkeypatch.setattr(PaymentService, 'owner_plan_charge_totals', charges)
    shown, = await history.play(report(H27))

    assert calls == ([Y26, year(2027)] if branch == 'record' else [Y26])
    assert figures(shown) == figures(today)
    assert shown['closing_balance'] == '14676.92'
    assert 'period_only' not in shown
    assert not any(row.get('plan_year') for row in shown['entries'])


# ---------------------------------------------------------------------------------------------- the differential property
def random_history(rng):
    """Bookings, ledgers and what else a manager does over two and a half years, in the order of time."""
    plan_set = rng.choice([CAL, CAL, FIS])
    holdings = rng.choice([ANNA, ANNA, ANNA, sold(D(2025, 7, 1)), sold(D(2026, 1, 1))])
    steps, paid, day, start, updated = [], [], D(2025, 1, 1), D(2025, 1, 1), False
    for index in range(rng.randint(4, 14)):
        kind = rng.choices(['hg', 'ra', 'ledger', 'again', 'storno', 'wd', 'typed', 'plans', 'update', 'older'],
                           [5, 5, 7, 1, 1, 1, 1, 1, 1, 1])[0]
        day += timedelta(days=rng.randint(0, 45))
        owner = next(h.owner for h in holdings if h.since <= day and (h.until is None or day < h.until))
        if kind == 'hg':
            steps.append(hg(rng.choice(['4200', '650', '7800', '100']), day, owner, name=f'p{index}'))
            paid.append(f'p{index}')
        elif kind == 'ra':
            steps.append(ra(rng.choice(['3600', '900', '1800', '-700']), day, owner, name=f'p{index}'))
            paid.append(f'p{index}')
        elif kind in ('ledger', 'again'):
            months = rng.choice([3, 6, 12])
            months = 3 if (start.month - 1) % months else months
            after = D(start.year + (start.month - 1 + months) // 12, (start.month - 1 + months) % 12 + 1, 1)
            period = (start, after - timedelta(days=1))
            if kind == 'again':
                closed = [s for s in steps if s[0] == 'final']
                if closed:
                    steps.append(rng.choice(closed))
                continue
            steps.append(annual(period) if months == 12 and rng.random() < 0.7 else report(period))
            start, day = after, max(day, after - timedelta(days=30))
        elif kind == 'storno' and paid:
            steps.append(storno(paid.pop(rng.randrange(len(paid)))))
        elif kind == 'wd':
            steps.append(wd('500', day, name=f'w{index}'))
        elif kind == 'typed':
            after = start + timedelta(days=80)
            steps.append(manual((start, D(after.year, after.month, 1) - timedelta(days=1)), rng.choice(['100', '-100'])))
        elif kind == 'plans':
            steps.append(plans(calendar_with('9000', '4800')))
        elif kind == 'update' and not updated:
            steps.append(UPDATE)
            updated = True
        elif kind == 'older':
            steps.extend([engine('m4.18.0'), report((start, start + timedelta(days=13))), engine()])
    return plan_set, holdings, [*steps, report((start, start + timedelta(days=180)))]


def generated_histories():
    """Include the ingredients that random dates and a short run of bookings rarely or never produce."""
    rng = random.Random(466)
    for _ in range(600):
        yield random_history(rng)
    for steps in [
        [*HALVES, annual(Y26)],
        [HF, RF, annual(Y25), report(Y25)],
        [twin(0), HF, RF, report(H1)],
        [HF, RF, annual(Y25), report(H1), report(H2), report(H26)],
        [RF, annual(Y25), hg('100'), annual(Y25), N, M, report(H26)],
        [opening(H2, '100'), hg(day=AUG), ra(day=AUG), report(H2)],
        [ra('7200'), ra('100', AUG, name='R2'), report(H2)],
        [*HALVES, wd('500', JAN), report(H26)],
        [*HALVES, back('500', JAN), report(H26)],
        [*HALVES, report(H1), N, M, report(H26)],
        [HF, RF, report(H1), plans(calendar_with('9000', '4800')), report(H2)],
        [HF, RF, report(H1), manual(H2, '100'), report(H2)],
        [engine('m4.18.0'), HF, RF, report(H1), engine(), report(H1), report(H2)],
        [HF, RF, report(H1), report(quarter(2025, 1))],
        [report(H26), HF, RF, report(H1)],
    ]:
        yield CAL, ANNA, steps
    yield CAL[:1], ANNA, [*HALVES, N, assign('N', '0'), plans(CAL), annual(Y26), UPDATE, report(H27)]
    yield CAL, sold(D(2026, 4, 1)), [report(H1), ra('2600', MAR, owner='Bernd'), report(H2)]


def non_plain_reasons(plan_set, holdings, events, draft):
    """Read the generator's ingredients up to this draft. Event positions order bookings, plan changes and
    finalizations. Only successful finalizations enter events. The generator uses one unit, full-year plans
    and at most one sale. The plan change replaces 2025 and puts the property on calendar years."""
    _, kind, start, end = draft
    if kind == 'WEG_JAHRESABRECHNUNG':
        return {'annual'}
    if annual((start, end)) in events:
        return {'copied annual'}
    reasons = set()
    # One statement per period, annual preferred. Keep both the first and the last event of each chain.
    chains, older = {}, set()
    version = None
    for index, event in enumerate(events):
        if event[0] == 'engine':
            version = event[1]
        if event[0] == 'final':
            chains.setdefault(event, []).append(index)
            if version == 'm4.18.0':
                older.add(event)
    standing = {}
    for event in chains:
        period = event[2:]
        if period != (start, end) and (period not in standing or event[1] == 'WEG_JAHRESABRECHNUNG'):
            standing[period] = event
    periods = sorted(standing)
    if draft in older or any(event in older for event in standing.values()):
        reasons.add('older')
    if any(right >= start for left, right in periods):
        reasons.add('overlap or later')
    for a, b in zip(periods, periods[1:]):
        if a[1] + timedelta(days=1) != b[0]:
            reasons.add('gap or overlap')
        if chains[standing[a]][-1] > chains[standing[b]][-1]:
            reasons.add('order')
    closed = [p for p in periods if standing[p][1] == 'WEG_JAHRESABRECHNUNG']
    opened = [p for p in periods if p not in closed] + [(start, end)]
    first = min([start, *(left for left, _ in periods)])
    if any(event[0] == 'manual' and event[1] in [*periods, (start, end)] for event in events):
        reasons.add('hand entry')
    if any(event[0] == 'assign' for event in events):
        reasons.add('assignment')

    changes = [i for i, event in enumerate(events) if event[0] == 'plans']
    years = [period for period, _ in (CAL if changes else plan_set)]
    if changes:
        changed_years = [period for period, lines in events[changes[0]][1] if (period, lines) not in plan_set]
        # A correction shares the date of the first member for this check, even for the current period.
        for event, dates in chains.items():
            if event != standing.get(event[2:]) and event != draft:
                continue
            a, b = event[2:]
            if dates[0] < changes[0] and any(a <= right and b >= left for left, right in changed_years):
                reasons.add('replacement')
    if twin(0) in events and any(a <= Y25[1] and b >= Y25[0] for a, b in opened):
        reasons.add('twin')
    open_years = sorted(p for p in years if any(p[0] <= b and p[1] >= a for a, b in opened))
    for a, b in opened:
        covered = sum((min(b, right) - max(a, left)).days + 1 for left, right in open_years if left <= b and right >= a)
        if covered != (b - a).days + 1:
            reasons.add('missing plan')
    if not open_years:
        return reasons

    year_start, year_end = open_years[0]
    if year_start < first and any(event[0] == 'opening' and event[1] in [*periods, (start, end)] for event in events):
        reasons.add('opening')
    reversed_names = {event[1] for event in events if event[0] == 'storno'}
    payments = {event[1]: event for event in events if event[0] == 'pay'}
    for index, event in enumerate(events):
        if event[0] not in ('pay', 'storno'):
            continue
        _, name, payment_type, amount, day, owner = payments[event[1]]
        if owner and any(day <= p[1] and index > chains[standing[p]][0] for p in closed):
            reasons.add('late booking')
        if owner and year_start <= day < first:
            reasons.add('earlier payment')
        reserve = payment_type == 'RUECKLAGENANTEIL'
        if name not in reversed_names and year_end < day <= end and (not owner or reserve and amount < 0):
            reasons.add('outgoing')
        if reserve:
            holding = next(h for h in holdings if h.owner == owner)
            if any(a <= day <= b and (holding.since > a or holding.until and holding.until <= b)
                   for a, b in [*open_years, *closed]):
                reasons.add('sale')
    return reasons


async def test_every_ledger_is_todays_but_for_the_whole_plan_year_rows(monkeypatch):
    """A few hundred random histories, each computed twice. Without its whole-plan-year rows and balances every ledger equals
    today's in every field, so a ledger the rule does not touch is today's, and a refusal is today's. The opening names a
    difference only after a ledger that the rule changed."""
    touched = untouched = 0
    covered = set()
    for number, (plan_set, holdings, steps) in enumerate(generated_histories()):
        today = await play(monkeypatch, *steps, plan_set=plan_set, holdings=holdings, rule=False)
        history = History(monkeypatch, plan_set, holdings)
        shown = await history.play(*steps)

        assert len(shown) == len(today), (number, steps)
        events = []
        results = iter(zip(shown, today))
        for step in steps:
            if step[0] != 'final':
                events.append(step)
                continue
            new, old = next(results)
            if isinstance(new, str) or isinstance(old, str):
                assert new == old, (number, steps)
                continue
            reasons = non_plain_reasons(plan_set, holdings, events, step)
            events.append(step)
            opening_, contributions, withdrawals, overrides, late = (Decimal(new[k]) for k in (
                'opening_balance', 'contributions_total', 'withdrawals_total', 'overrides_total', 'late_cash_total'))
            assert Decimal(new['closing_balance']) == opening_ + contributions - withdrawals + overrides + late, (number, steps)
            if new.get('opening_corrections') != old.get('opening_corrections'):
                assert any('period_only' in x for x in shown if not isinstance(x, str) and x is not new), (number, steps)
            if reasons:
                covered.update(reasons)
                assert 'period_only' not in new, (number, reasons, steps)
                assert all('plan_year' not in row for row in new['entries']), (number, reasons, steps)
                assert figures(new) == figures(old), (number, reasons, steps)
                untouched += 1
                continue
            kept = new.get('period_only')
            rest = {k: v for k, v in new.items() if k != 'period_only'}
            if kept:
                rest.update({'entries': [row for row in new['entries'] if not row.get('plan_year')],
                             'opening_balance': kept['opening_balance'], 'closing_balance': kept['closing_balance'],
                             'contributions_total': old['contributions_total'], 'overdrawn': old['overdrawn']})
                touched += 1
            else:
                untouched += 1
            assert figures(rest) == figures(old), (number, steps)
    # The generator reaches both kinds often enough for the comparison to mean something.
    assert touched >= 100 and untouched >= 500, (touched, untouched)
    assert covered == {'annual', 'copied annual', 'older', 'overlap or later', 'gap or overlap', 'order', 'twin', 'missing plan',
                       'replacement', 'hand entry', 'assignment', 'late booking', 'opening', 'earlier payment',
                       'sale', 'outgoing'}
