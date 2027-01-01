"""A reserve share paid by a payer who holds no unit in the period is credited in the year of its value date (#917, engine m4.17.0).

The WEG Jahresabrechnung counts an owner's payment in the year it was received (#904). A separately paid reserve share
(`RUECKLAGENANTEIL`) counts as paid Hausgeld only up to the Soll Hausgeld left unpaid (`covered_reserve`), and a payer
without a Soll in the period has none: a seller paying after the year of the sale, and a buyer paying before his first
year, were credited nothing in any statement. Owner decision on #917, option (a): such a payer, who holds no unit of the
accounting scope in the period but owns or owned one of it at another time, is credited the reserve share in full, with
its sign, in the statement whose period contains its value date, with Soll 0,00 (the Hausgeld rule of #904), and the
credited amount leaves the reserve by the split-payer correction of the reserve ledger, so the payment counts once. A
payer who holds a unit in the period keeps the cap, and a person who never owned a unit is credited nothing.

Every expected figure is worked out by hand from the bank statement (what was received, with value date and sign), never
from the code. The sale of the examples is on 30.06.2025: Anna owns Jan to Jun of the plan year 2025 (Soll 6.000,00 of
12.000,00), Bernd Jul to Dec; the plan of 2026 (12.000,00) names Bernd. Over every statement and the reserve ledger the
money credited to the payers and the money the reserve keeps add up to the bank statement, once.
"""
from __future__ import annotations

import random
import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import psycopg2
import pytest
from sqlalchemy import text

from app.engine.payment_record import build_payment_record
from app.engine.reserve_ledger import Booked, record_ledger, reserve_totals
from app.repositories.weg_payment_year_repo import PreviousStatement, ledger_facts, reserve_cash_of
from app.services.payment_service import dated_plan_soll
from tests.test_m4_weg import (
    HV, RN, SYNC_URL, _book_payment, _compute_statement, _derived, _draft_run, _figures, _finalize_statement,
    _has_no_cost_share, _next_statement_run, _owner_payment, _roster, _sell_unit, _single_unit_weg,
)
from tests.test_weg_payment_transition import (
    AFTER, BEFORE, FINALIZED, OWNER, Y, _finalized_2025, _frozen, _frozen_paid, _received, _row, _rows, _storno,
    freeze_as_assigned_month_engine, has_payments_to_settle,
)
from tests.weg_record_clock import clock as clock
from tests.weg_statement import legacy_engine, statement_block

YEAR_2026 = (date(2026, 1, 1), date(2026, 12, 31))
SENTENCE_OF_A_PAYER_WITHOUT_UNIT = ('Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte '
                                    'Rücklagenzahlungen voll; kein Hausgeld-Soll begrenzt sie.')
SENTENCE_OF_THE_COVER = ('Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht bereits '
                         'durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage.')


# ---------------------------------------------------------------------------------------------------------------
# The arithmetic of one owner's paid Hausgeld (the sum of her payment record, `app.engine.payment_record`), no database
# ---------------------------------------------------------------------------------------------------------------
def _book(payments):
    """Payment rows as the repository returns them; a payment is (amount, type, direction, value date, assigned, reversed)."""
    rows = []
    for amount, payment_type, direction, value_date, assigned, reverse in payments:
        row = _row(payment_type, amount, value_date, assigned, direction=direction)
        rows.append(row)
        if reverse:
            rows.append(_storno(row, booked_at=AFTER))
    return rows


def _credit(rows, *, reserve_in_full, plan_soll=None, previous=None, period=YEAR_2026):
    """What the statement credits the owner: the paid Hausgeld of her payment record (`holds a unit` unless in full)."""
    return build_payment_record(rows, *period, statements=[] if previous is None else [previous], previous=previous,
                                plan_soll={} if plan_soll is None else {OWNER: plan_soll},
                                unit_owners={OWNER: not reserve_in_full}).paid(OWNER)


def _taken_out(ledger, owner=OWNER):
    """What the reserve ledger takes out of the reserve for the owner's credits: minus his split rows and the rows of the entries
    that take a credit back (`correction` `SPLIT_RESERVE` and `PINNED`); the cash, counter and kept rows are not part of it."""
    return -sum((Decimal(row['amount']) for row in ledger['entries'] if row.get('owner_profile_id') == str(owner)
                 and row.get('correction') in ('SPLIT_RESERVE', 'PINNED')), Decimal('0.00'))


# (payments, what the payer without a unit is credited, what a payer with a unit but without a Soll is credited): by hand.
CASES = {
    'reserve-share-for-the-year-of-the-sale': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1000.00', '0.00'),
    'reserve-share-for-a-later-year': ([('1000.00', RN, 'IN', '2026-05-02', (2027, 3), False)], '1000.00', '0.00'),
    'reserve-share-without-assignment': ([('1000.00', RN, 'IN', '2026-05-02', None, False)], '1000.00', '0.00'),
    'two-payments': ([('400.00', RN, 'IN', '2026-01-10', (2025, 6), False), ('600.00', RN, 'IN', '2026-06-01', (2025, 6), False)],
                     '1000.00', '0.00'),
    'beside-hausgeld': ([('500.00', HV, 'IN', '2026-01-05', (2025, 6), False), ('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)],
                        '1500.00', '500.00'),
    'refund-of-part': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False), ('300.00', RN, 'OUT', '2026-02-20', (2025, 6), False)],
                       '700.00', '0.00'),
    'refund-alone': ([('300.00', RN, 'OUT', '2026-02-20', (2025, 6), False)], '-300.00', '0.00'),
    # The value date lies in the year before: 2026 does not credit it. If that year was already finalized when the payment
    # was booked, no statement credits it (#1002, the same open question as for Hausgeld); the reserve ledger of 2026 lists it
    # as a late booking.
    'received-the-year-before': ([('1000.00', RN, 'IN', '2025-12-20', (2025, 6), False)], '0.00', '0.00'),
    'received-the-year-after': ([('1000.00', RN, 'IN', '2027-01-05', (2025, 6), False)], '0.00', '0.00'),
    'reversed': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), True)], '0.00', '0.00'),
}


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(CASES))
def test_a_payer_without_a_unit_is_credited_every_reserve_share_of_the_period_with_its_sign(case):
    payments, credited, _ = CASES[case]
    assert _credit(_book(payments), reserve_in_full=True) == Decimal(credited)


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(CASES))
def test_a_payer_with_a_unit_but_without_a_soll_still_gets_no_reserve_credit(case):
    payments, _, hausgeld_only = CASES[case]
    assert _credit(_book(payments), reserve_in_full=False, plan_soll=None) == Decimal(hausgeld_only)


@pytest.mark.no_db
@pytest.mark.parametrize('payments,soll,credited', [
    ([('1000.00', RN, 'IN', '2026-01-10', None, False)], '12000.00', '1000.00'),
    ([('12000.00', HV, 'IN', '2026-01-10', None, False), ('1000.00', RN, 'IN', '2026-01-11', None, False)], '12000.00', '12000.00'),
    ([('11500.00', HV, 'IN', '2026-01-10', None, False), ('1000.00', RN, 'IN', '2026-01-11', None, False)], '12000.00', '12000.00'),
    ([('1000.00', RN, 'IN', '2026-01-10', None, False), ('300.00', RN, 'OUT', '2026-02-20', None, False)], '12000.00', '700.00'),
    ([('300.00', RN, 'OUT', '2026-02-20', None, False)], '12000.00', '0.00'),
], ids=['unpaid-soll', 'soll-paid-by-hausgeld', 'soll-nearly-paid', 'refund-of-part', 'negative-net-adds-nothing'])
def test_a_payer_with_a_unit_keeps_the_cap_of_the_cover(payments, soll, credited):
    assert _credit(_book(payments), reserve_in_full=False, plan_soll=Decimal(soll)) == Decimal(credited)


@pytest.mark.no_db
def test_the_statements_of_consecutive_years_credit_a_payer_without_a_unit_what_the_bank_received():
    # Random Hausgeld and reserve payments of 2025 to 2027, some refunds, some reversed with their Storno, with any
    # assigned month: each year credits what was received in it, so the three years together are the bank's net.
    years = [(date(year, 1, 1), date(year, 12, 31)) for year in (2025, 2026, 2027)]
    for seed in range(12):
        chance = random.Random(seed)
        payments = []
        for _ in range(40):
            value_date = date(2025, 1, 1) + timedelta(days=chance.randrange(3 * 365))
            assigned = chance.choice([None, (2025, 6), (2026, 12), (2027, None), (2024, 1)])
            payments.append((f'{chance.randrange(100, 200000) / 100:.2f}', chance.choice([HV, RN, RN]),
                             'OUT' if chance.random() < 0.15 else 'IN', value_date.isoformat(), assigned, chance.random() < 0.2))
        rows = _book(payments)
        credited = sum((_credit(rows, reserve_in_full=True, period=period) for period in years), Decimal('0.00'))
        assert credited == _received(rows, years[0][0], years[-1][1]), seed
        # The property is not vacuous: reserve shares are among the payments, and the cap would have dropped them.
        assert any(row.payment_type == RN for row in rows)
        assert sum((_credit(rows, reserve_in_full=False, plan_soll=None, period=period) for period in years),
                   Decimal('0.00')) != credited, seed


@pytest.mark.no_db
@pytest.mark.parametrize('holds_unit,ever_owned,plan_soll,in_full', [
    (False, True, '0.00', True),     # a seller after the sale, a buyer before his first day
    (True, True, '0.00', False),     # a unit in the period: the cap holds, also with a dated Soll of 0,00
    (True, True, '6000.00', False),  # a unit and a Soll
    (False, True, '6000.00', False),  # no unit but a Soll to cap by (a unit whose dated charges are all zero keeps its line)
    (False, False, '0.00', False),   # a person who never owned a unit of the scope: capped, credited nothing
])
def test_only_a_payer_without_a_unit_and_without_a_soll_who_owned_one_at_another_time_is_credited_in_full(
        holds_unit, ever_owned, plan_soll, in_full):
    from app.engine.reserve_ledger import reserve_credited_in_full

    assert reserve_credited_in_full(holds_unit=holds_unit, ever_owned=ever_owned, plan_soll=Decimal(plan_soll)) is in_full


# (payments, the finalized year's frozen paid figure, booked before its finalization), by hand.
TRANSITIONS = {
    # Y = 2025, finalized 01.02.2026 by m4.11.0 with Anna's Soll of 6.000,00; 1.000,00 of reserve share received on
    # 10.01.2026 for June 2025 and booked before it: Y credited the 1.000,00 against her unpaid Soll, 2026 leaves them out.
    'credited-by-the-finalized-year': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1000.00', '0.00'),
    # Booked after the finalization, which never saw it: 2026 credits it in full.
    'booked-after-the-finalization': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), True)], '0.00', '1000.00'),
    # The Soll of 6.000,00 was paid in full by Hausgeld, so Y's cover credited the reserve share nothing, but Y counted it by
    # the assigned month, and that is what 2026 leaves out: 2026 credits nothing, so the ledger keeps the 1.000,00.
    'above-the-cap-of-the-finalized-year': ([('6000.00', HV, 'IN', '2025-06-05', (2025, 6), False),
                                             ('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '6000.00', '0.00'),
}


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(TRANSITIONS))
def test_the_transition_of_a_year_counted_by_the_assigned_month_leaves_a_payer_without_a_unit_each_payment_once(case):
    payments, frozen_paid, expected = TRANSITIONS[case]
    rows = _rows(payments)
    previous = _frozen(frozen_paid, plan_soll='6000.00')
    assert _credit(rows, reserve_in_full=True, previous=previous) - _credit(rows, reserve_in_full=False, previous=previous) \
        == Decimal(expected)
    # What the reserve ledger takes out of the reserve for it is the ledger's own claim (`test_the_reserve_ledger_after_a_year_
    # counted_by_the_assigned_month_corrects_what_the_statement_credits`), which reads the same record.


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(CASES))
def test_the_ledger_takes_out_of_the_reserve_what_the_statement_credits_of_the_reserve_shares(case):
    # What the statement credits a payer without a unit beyond what a payer with a unit and no Soll is credited is the reserve
    # shares, by hand in the table; the ledger of the same record takes exactly that out of the reserve, by its split row.
    payments, credited, hausgeld_only = CASES[case]
    rows = _book(payments)
    ledger, record = _ledger_of(rows, held=SELLER)
    assert record.paid(OWNER) == Decimal(credited)
    assert _taken_out(ledger) == Decimal(credited) - Decimal(hausgeld_only)


# ---------------------------------------------------------------------------------------------------------------
# The reserve ledger of the period, without a database: the payment and its correction
# ---------------------------------------------------------------------------------------------------------------
def _ledger_of(rows, *, held, previous=None, soll=None, year=None):
    """The reserve ledger of a draft statement 2026 for Anna and Bernd and the payment record it was computed from, as
    `ReserveLedgerService.read_with_record` computes them (#1120), over the two pure functions it calls: `build_payment_record`
    and `record_ledger`.

    `rows` are the booked owner payments of the property with their Stornos, as the repository returns them; `held` is what the
    ownership history says (owner id -> holds a unit in the period; an owner missing from it never owned one) and `soll` the dated
    Soll of the plan (Bernd owes 12.000,00 by default). `year` is the standing statement 2025 the ledger opens from, as an older
    engine froze it: the ledger it booked (`entries`, `closing`) beside `previous`, the statement as the repository reads it
    (what it froze of the payments); the ledger of the record then lists what that ledger listed once. Without `year` no
    statement stands before 2026.
    """
    bernd, unit = uuid.UUID(int=8), uuid.UUID(int=100)
    shares = {(unit, bernd): (Decimal('12000.00'), Decimal('12000.00'))} if soll is None else soll
    statements, others = [], []
    if year is not None:
        frozen = ledger_facts(year['entries'], Y.period_start, Y.period_end, opening=Decimal('0.00'),
                              closing=Decimal(year['closing']))
        previous = replace(previous, id=uuid.uuid4(), ledger=frozen)
        statements = [previous]
        others = [Booked(statement=previous, ledger=frozen, placed=False, finalized_at=previous.finalized_at,
                         root_finalized_at=previous.finalized_at,
                         members=((previous.finalized_at, previous.finalized_at, frozen.closing),))]
    # No planned reserve: the reserve share of a Hausgeld payment is 0,00, whatever a finalized ledger lists of it comes first.
    cash = reserve_cash_of(rows, statements, {row.id: Decimal('0.00') for row in rows if row.payment_type == HV})
    record = build_payment_record(
        rows, *YEAR_2026, statements=statements, previous=previous if previous is not None and previous.by_assigned_month else None,
        plan_soll=dated_plan_soll(shares), unit_owners=held, lam={m: amount for m, amount in cash.items() if amount is not None},
        planned={})
    booked, opening, opening_corrections = record_ledger(
        start=YEAR_2026[0], end=YEAR_2026[1], entries=record.entries, pinned=record.pinned, in_full=record.in_full,
        counters=record.counters, kept=record.kept, holders=record.holders, lam=cash, movements=rows, others=others, members=[],
        counted=record.counted)
    contributions, withdrawals, late_cash = (Decimal('0.00'),) * 3
    for row in booked:
        amount = Decimal(row['amount'])
        if row['kind'] == 'WITHDRAWAL':
            withdrawals += amount
        elif row['kind'] == 'LATE_CASH':
            late_cash += amount
        elif row['kind'] != 'UNASSIGNED':
            contributions += amount
    return {**reserve_totals(opening, contributions, withdrawals, Decimal('0.00'), late_cash),
            'opening_corrections': format(opening_corrections, '.2f'), 'entries': booked}, record


def _corrections(ledger):
    return [(row['amount'], row['owner_profile_id'], row['reason']) for row in ledger['entries'] if row.get('correction')]


def _of_owner(ledger, owner=OWNER):
    """The rows of the owner as (kind, amount, what it is): a payment's cash row says 'payment', every other row its reason."""
    return sorted((row['kind'], row['amount'], row['reason'] if row.get('correction') else 'payment')
                  for row in ledger['entries'] if row.get('owner_profile_id') == str(owner))


SELLER = {OWNER: False, uuid.UUID(int=8): True}   # Anna sold, Bernd holds the unit
FORMER_OWNER_REASON = 'Rücklagenanteil in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben'


@pytest.mark.no_db
@pytest.mark.parametrize('payments,correction,held', [
    # Bank 1.000,00 on 10.01.2026: the statement credits Anna 1.000,00, the reserve contribution of the payment is taken out.
    ([('1000.00', RN, 'IN', '2026-01-10')], '-1000.00', SELLER),
    # 1.000,00 received and 300,00 refunded: she is credited the net 700,00, and the ledger corrects the net.
    ([('1000.00', RN, 'IN', '2026-01-10'), ('300.00', RN, 'OUT', '2026-02-20')], '-700.00', SELLER),
    # A refund alone is a credit taken back of -300,00: the ledger gives back what the refund took out of the reserve.
    ([('300.00', RN, 'OUT', '2026-02-20')], '300.00', SELLER),
], ids=['one-payment', 'refund-of-part', 'refund-alone'])
def test_the_reserve_ledger_shows_the_payment_of_a_payer_without_a_unit_and_its_correction_netting_to_zero(
        payments, correction, held):
    rows = [_row(RN, amount, value_date, (2025, 6), direction=direction) for amount, _, direction, value_date in payments]
    ledger, _ = _ledger_of(rows, held=held)
    assert _corrections(ledger) == [(correction, str(OWNER), FORMER_OWNER_REASON)]
    kept = sum((Decimal(row['amount']) for row in ledger['entries'] if row['kind'] == 'CONTRIBUTION'), Decimal('0.00'))
    # The payment and its correction net to 0,00: the reserve grows by none of the money the statement credits.
    assert (kept, ledger['contributions_total'], ledger['closing_balance']) == (Decimal('0.00'), '0.00', '0.00')
    assert sum(1 for row in ledger['entries'] if row.get('payment_id')) == len(payments)


@pytest.mark.no_db
@pytest.mark.parametrize('held,contributions,why', [
    ({OWNER: True, uuid.UUID(int=8): True}, '1000.00', 'holds the unit without a dated Soll: the cap holds, no credit, no correction'),
    ({uuid.UUID(int=8): True}, '1000.00', 'never owned a unit: listed with the notice, credited nothing, no correction'),
])
def test_the_reserve_ledger_corrects_nothing_for_a_payer_the_statement_does_not_credit_in_full(held, contributions, why):
    ledger, record = _ledger_of([_row(RN, '1000.00', '2026-01-10', (2025, 6))], held=held)
    assert record.paid(OWNER) == Decimal('0.00')
    assert _corrections(ledger) == [], why
    assert (ledger['contributions_total'], ledger['closing_balance']) == (contributions, contributions)


# The ledger 2025 as an engine that booked by value date froze it, for the payments of the table that the finalization saw
# (value date 2025, booked before it): the Hausgeld as a row of 0,00 (no planned reserve), a reserve share as its signed amount.
def _frozen_ledger_rows(rows):
    return [{'kind': 'CONTRIBUTION', 'date': row.value_date.isoformat(),
             'amount': format((row.amount if row.direction == 'IN' else -row.amount) if row.payment_type == RN else 0, '.2f'),
             'payment_id': str(row.id), 'owner_profile_id': str(OWNER)}
            for row in rows if row.value_date.year == 2025 and row.booked_at == BEFORE]


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(TRANSITIONS))
def test_the_reserve_ledger_after_a_year_counted_by_the_assigned_month_corrects_what_the_statement_credits(case):
    # 2026 credits Anna what the transition leaves of her reserve share, and the reserve keeps the rest, once. By hand: the
    # ledger 2025 (value-date window) lists nothing of a share valued 2026, so the 1.000,00 enter the reserve of 2026 as cash
    # and leave it by the split row of what 2026 credits (0,00 / 1.000,00 / 0,00 in the table's order), so the reserve of 2026
    # keeps 1.000,00 / nothing / 1.000,00.
    payments, frozen_paid, credited = TRANSITIONS[case]
    rows = _rows(payments)
    previous = _frozen(frozen_paid, plan_soll='6000.00')
    ledger, record = _ledger_of(rows, held=SELLER, previous=previous,
                                year={'closing': '0.00', 'entries': _frozen_ledger_rows(rows)})
    assert record.paid(OWNER) == Decimal(credited)
    assert [amount for amount, _, _ in _corrections(ledger)] == ([f'-{credited}'] if Decimal(credited) else [])
    assert ledger['contributions_total'] == format(Decimal('1000.00') - Decimal(credited), '.2f')


@pytest.mark.no_db
def test_a_payer_with_a_dated_soll_keeps_the_split_payer_correction_of_the_cover():
    # Bernd owes 12.000,00 and paid 1.000,00 of reserve share: the cover credits it against his unpaid Soll (by hand
    # 1.000,00), the ledger corrects the covered 1.000,00 (no planned reserve to keep), with the reason of the cover.
    bernd = uuid.UUID(int=8)
    row = _row(RN, '1000.00', '2026-03-05', (2026, 3))
    row.owner_profile_id = bernd
    ledger, _ = _ledger_of([row], held={OWNER: False, bernd: True})
    assert _corrections(ledger) == [('-1000.00', str(bernd), 'Rücklagenanteil bereits im Hausgeld-Soll enthalten')]
    assert ledger['contributions_total'] == '0.00'


# After a year counted by the assigned month (m4.11.0): Anna sold on 30.06.2025, Soll of 2025 6.000,00 (the Hausgeld of a
# year that ends 31.12.2025 is credited to her in 2025, whatever it paid), and Y = the statement of 2025, finalized
# 01.02.2026. 2026 credits her every reserve share that Y did not count: the ledger of 2026 must take exactly that out of the
# reserve, wherever the money sits: as late cash of 2026 (booked after Y), in the frozen ledger of 2025, or already out
# of the reserve by the cover of 2025. A case is (hausgeld paid in 2025, the reserve share (value date, assigned month, booked
# after Y), what 2026 credits, the rows of Anna in the ledger of 2026 (kind, amount, what it is), the opening balance), by hand.
COVER_REASON = 'Rücklagenanteil bereits im Hausgeld-Soll enthalten'
AFTER_THE_FINALIZATION = {
    # Soll 6.000,00 paid by Hausgeld, 1.000,00 of reserve share received 20.11.2025 and booked after Y: Y never saw it, 2026
    # credits it (1.000,00) and the ledger lists it as late cash and takes it out: 6.000,00 + 1.000,00 + 0,00 = 7.000,00.
    'booked-after-the-finalization': ('6000.00', ('2025-11-20', (2025, 11), True), '1000.00',
                                      [('LATE_CASH', '1000.00', 'payment'), ('LATE_CASH', '-1000.00', FORMER_OWNER_REASON)], '0.00'),
    # 1.000,00 received 20.12.2025 for January 2026 and booked before Y: Y could not count it, 2026 catches it up (1.000,00),
    # the frozen ledger of 2025 keeps it and the ledger of 2026 takes it out: 6.000,00 + 1.000,00 + 0,00 = 7.000,00.
    'received-in-december-for-january': ('6000.00', ('2025-12-20', (2026, 1), False), '1000.00',
                                         [('LATE_CASH', '-1000.00', FORMER_OWNER_REASON)], '1000.00'),
    # Soll 6.000,00 paid only by 4.000,00 of Hausgeld, 1.000,00 received 20.11.2025 and booked after Y: Y never saw it, 2026
    # credits it in full (1.000,00, Anna holds no unit and has no Soll in 2026, so the cap of the cover of 2025 does not
    # apply) and the ledger takes it out as it takes out any credit of a payer without a unit, and its row says so: 4.000,00 +
    # 1.000,00 + 0,00 = 5.000,00.
    'booked-after-the-finalization-soll-unpaid': ('4000.00', ('2025-11-20', (2025, 11), True), '1000.00',
                                                  [('LATE_CASH', '1000.00', 'payment'),
                                                   ('LATE_CASH', '-1000.00', FORMER_OWNER_REASON)], '0.00'),
    # Soll 6.000,00 paid by 4.000,00 of Hausgeld, 1.000,00 received 20.12.2025 for January 2026 and booked before Y: the
    # frozen ledger of 2025 covered the unpaid Soll with it (it saw the cash by value date, 1.000,00 out) although Y, counting by
    # the assigned month, did not credit it; 2026 carries it and credits it (1.000,00). What Y's split took out for a share it
    # does not hold is no figure of the split rule over what Y holds (none of it): 2026 cannot tell whether the share left the
    # reserve already and refuses (R1, parts), naming 2025 (#1120; ADR 0018, readability). Its way out, in the database case
    # below: 2025 corrected by the new engine lists the share and takes nothing out for it (it does not hold it), and 2026 takes
    # it out once: 4.000,00 + 1.000,00 + 0,00 = 5.000,00.
    'received-in-december-for-january-soll-unpaid': ('4000.00', ('2025-12-20', (2026, 1), False), '1000.00',
                                                     [('LATE_CASH', '-1000.00', FORMER_OWNER_REASON)], '1000.00'),
}
# The cases whose 2026 refuses until 2025 is corrected (R1, parts): the split of Y took out a share Y does not hold.
REFUSED_UNTIL_2025_IS_CORRECTED = {'received-in-december-for-january-soll-unpaid'}


def _after_the_finalization(case):
    """(rows of the ledger's payments, the year's frozen ledger, rows of the statement, the bank's net) of a case."""
    paid, (value_date, assigned, late), credited, expected, opening = AFTER_THE_FINALIZATION[case]
    hausgeld = _row(HV, paid, '2025-06-05', (2025, 6))
    reserve = _row(RN, '1000.00', value_date, assigned, booked_at=AFTER if late else BEFORE)
    entries = [{'kind': 'CONTRIBUTION', 'date': '2025-06-05', 'amount': '0.00', 'payment_id': str(hausgeld.id),
                'owner_profile_id': str(OWNER)}]
    if not late:
        entries.append({'kind': 'CONTRIBUTION', 'date': value_date, 'amount': '1000.00', 'payment_id': str(reserve.id),
                        'owner_profile_id': str(OWNER)})
        if Decimal(paid) < Decimal('6000.00'):
            entries.append({'kind': 'CONTRIBUTION', 'date': '2025-12-31', 'amount': '-1000.00', 'owner_profile_id': str(OWNER),
                            'reason': COVER_REASON, 'correction': 'SPLIT_RESERVE'})
    # What 2025 kept of the money: the opening balance of 2026, by hand in the table.
    year = {'closing': opening, 'entries': entries, 'soll': '6000.00'}
    return [hausgeld, reserve], year, expected, Decimal(paid) + Decimal('1000.00')


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(AFTER_THE_FINALIZATION))
def test_the_reserve_ledger_takes_out_of_the_reserve_what_2026_credits_of_a_share_the_finalized_year_did_not_count(case):
    paid, _, credited, expected, opening = AFTER_THE_FINALIZATION[case]
    payments, year, _, bank = _after_the_finalization(case)
    previous = _frozen(paid, plan_soll='6000.00')
    if case in REFUSED_UNTIL_2025_IS_CORRECTED:
        from app.engine.payment_placement import PARTS, R1, RecordRefusal

        with pytest.raises(RecordRefusal) as refused:
            _ledger_of(payments, held=SELLER, previous=previous, year=year)
        assert (refused.value.code, refused.value.reason, refused.value.statement.period_start.year) == (R1, PARTS, 2025)
        return
    # The statement 2026 credits what the bank received and Y did not count: worked out by hand in the table, and read from
    # the payment record the ledger below is computed from, so the ledger is held to the same figure.
    ledger, record = _ledger_of(payments, held=SELLER, previous=previous, year=year)
    assert record.paid(OWNER) == Decimal(credited)
    assert _of_owner(ledger) == sorted(expected)
    assert ledger['opening_balance'] == opening
    # The statement of 2026 shows no reserve contribution of Anna (no line, no notice): her contribution rows net to 0,00.
    assert ledger['contributions_total'] == '0.00'
    assert sum((Decimal(row['amount']) for row in ledger['entries'] if row['kind'] == 'CONTRIBUTION'), Decimal('0.00')) == 0
    # What the statements credited and what the reserve keeps of the money are the bank's net, once.
    assert Decimal(paid) + Decimal(credited) + Decimal(ledger['closing_balance']) == bank
    assert ledger['closing_balance'] == '0.00'


@pytest.mark.no_db
def test_the_shares_of_the_period_and_the_caught_up_ones_are_each_taken_out_by_their_own_row():
    # Soll 6.000,00 paid by Hausgeld; 1.000,00 of reserve share received 20.11.2025 and booked after Y (caught up), and
    # 500,00 received 01.03.2026. By hand: 2026 credits 1.500,00; the 500,00 of the period leave by a contribution row, the
    # 1.000,00 of the finalized year by a late-cash row, so the contribution rows of Anna net to 0,00 (no line on her
    # statement), the reserve keeps nothing: 6.000,00 + 1.500,00 + 0,00 = the 7.500,00 of the bank.
    payments, year, _, _ = _after_the_finalization('booked-after-the-finalization')
    payments.append(_row(RN, '500.00', '2026-03-01', (2026, 3)))
    ledger, _ = _ledger_of(payments, held=SELLER, previous=_frozen('6000.00', plan_soll='6000.00'), year=year)
    assert _of_owner(ledger) == sorted([('CONTRIBUTION', '500.00', 'payment'), ('CONTRIBUTION', '-500.00', FORMER_OWNER_REASON),
                                        ('LATE_CASH', '1000.00', 'payment'), ('LATE_CASH', '-1000.00', FORMER_OWNER_REASON)])
    assert (ledger['contributions_total'], ledger['late_cash_total'], ledger['closing_balance']) == ('0.00', '0.00', '0.00')


@pytest.mark.no_db
@pytest.mark.parametrize('engine', ['m4.3.0', 'm4.0.0'])
def test_a_year_whose_paid_figure_was_typed_in_does_not_stop_the_ledger_of_the_next_year(engine):
    # A year finalized by an engine before m4.4.0 typed its paid figure in: nothing of it can be read, and a statement reads
    # nothing of it for a payment that no month of that year names. Anna's 1.000,00 of 10.01.2026 are in no way touched by it:
    # the statement 2026 credits her the 1.000,00 (no unit, no Soll) and the ledger takes them out, as it does after any other
    # year. By hand: bank 1.000,00 = credited 1.000,00 + reserve 0,00. The record is built, nothing is refused.
    payments = [_row(RN, '1000.00', '2026-01-10', (2026, 1))]
    ledger, record = _ledger_of(payments, held=SELLER, previous=PreviousStatement(Y.period_start, Y.period_end, FINALIZED, engine),
                                year={'closing': '0.00', 'entries': []})
    assert record.paid(OWNER) == Decimal('1000.00')
    assert _of_owner(ledger) == sorted([('CONTRIBUTION', '1000.00', 'payment'), ('CONTRIBUTION', '-1000.00', FORMER_OWNER_REASON)])
    assert (ledger['opening_balance'], ledger['contributions_total'], ledger['closing_balance']) == ('0.00', '0.00', '0.00')


# ---------------------------------------------------------------------------------------------------------------
# The PDF says it
# ---------------------------------------------------------------------------------------------------------------
def _frozen_statement(version, owners, *, transition=False):
    """A frozen statement with one result per owner, (number, kind, Soll), and one line each.

    The kind is what the ownership history of the payload says: `holds` a unit in the period, `former` (owned it up to
    31.12.2024) or `never`.
    """
    unit_id = uuid.UUID(int=100)
    owner_ids = {number: uuid.UUID(int=number) for number, _, _ in owners}
    periods = [{'owner_profile_id': str(owner_ids[number]), 'unit_id': str(unit_id),
                'from': '2025-01-01' if kind == 'holds' else '2020-01-01', 'to': None if kind == 'holds' else '2024-12-31'}
               for number, kind, _ in owners if kind != 'never']
    payload = {'run_type': 'WEG_JAHRESABRECHNUNG', 'engine_version': version,
        'period': {'start': '2025-01-01', 'end': '2025-12-31'},
        'inputs': {'units': [{'id': str(unit_id), 'number': '1'}], 'owner_periods': periods,
                   **({'payment_transition': {'previous_period': {'start': '2024-01-01', 'end': '2024-12-31'}}} if transition else {})},
        'result': {'owners': [{'owner_profile_id': str(owner_ids[number]), 'owner_cost_total': '0.00',
            'abrechnungsspitze': '0.00', 'plan_soll': soll, 'paid': '1000.00', 'account_balance': '-1000.00',
            'payment_amount': '-1000.00'} for number, _, soll in owners]}}
    run = SimpleNamespace(snapshot_payload=payload, snapshot_sha256=None, engine_version=version,
                          period_start=date(2025, 1, 1), period_end=date(2025, 12, 31))
    lines = [SimpleNamespace(addressee_owner_profile_id=owner_ids[number], line_type='OWNER_COST_TOTAL',
                             label='Summe anteilige Kosten (Ist)', amount=Decimal('0.00'), sort_order=number)
             for number, _, _ in owners]
    return run, lines


def _squash(text):
    """Text without any white space: a line of the PDF may break at a hyphen or between any two words."""
    return ''.join(text.split())


SENTENCE_AFTER_A_TRANSITION = (
    'Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte Rücklagenzahlungen voll, soweit die '
    'Abrechnung des vorherigen Zeitraums sie nicht bereits berücksichtigt hat; kein Hausgeld-Soll begrenzt sie.')


@pytest.mark.no_db
@pytest.mark.parametrize('version,kind,soll,transition,sentence', [
    ('m4.16.0', 'former', '0.00', False, SENTENCE_OF_THE_COVER),   # finalized before the rule: its PDF stays as it was
    ('m4.17.0', 'former', '0.00', False, SENTENCE_OF_A_PAYER_WITHOUT_UNIT),
    ('m4.18.0', 'former', '0.00', False, SENTENCE_OF_A_PAYER_WITHOUT_UNIT),
    ('m4.12.0', 'former', '0.00', False, SENTENCE_OF_THE_COVER),
    ('m4.17.0', 'holds', '0.00', False, SENTENCE_OF_THE_COVER),    # a unit in the period: the cap, and its sentence, hold
    ('m4.17.0', 'never', '0.00', False, SENTENCE_OF_THE_COVER),    # never owned a unit: capped, credited nothing
    ('m4.17.0', 'former', '6000.00', False, SENTENCE_OF_THE_COVER),  # a Soll to cap by
    # After a year counted by the assigned month that year's credit stays out: the sentence says so.
    ('m4.17.0', 'former', '0.00', True, SENTENCE_AFTER_A_TRANSITION),
    ('m4.17.0', 'holds', '0.00', True, SENTENCE_OF_THE_COVER),
])
def test_the_pdf_says_that_reserve_shares_count_in_full_only_where_they_do(version, kind, soll, transition, sentence):
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html

    html = _squash(build_weg_jahresabrechnung_html(*_frozen_statement(version, [(1, kind, soll)], transition=transition)))
    sentences = (SENTENCE_OF_THE_COVER, SENTENCE_OF_A_PAYER_WITHOUT_UNIT, SENTENCE_AFTER_A_TRANSITION)
    # Exactly one of the three, replaced and not repeated beside another.
    assert [_squash(candidate) in html for candidate in sentences] == [candidate == sentence for candidate in sentences]


@pytest.mark.no_db
def test_the_rendered_pdf_gives_each_owner_the_sentence_of_the_rule_that_applies_to_the_owner():
    from app.services.weg_jahresabrechnung_pdf import render_weg_jahresabrechnung_pdf
    from tests.test_reserve_ledger import pdf_text

    # Owner 1 owned the unit before, owner 2 never, owner 3 holds it: one note of each kind, and the page's lines still read
    # as before.
    text = pdf_text(render_weg_jahresabrechnung_pdf(*_frozen_statement(
        'm4.17.0', [(1, 'former', '0.00'), (2, 'never', '0.00'), (3, 'holds', '0.00')])))
    assert _squash(text).count(_squash(SENTENCE_OF_A_PAYER_WITHOUT_UNIT)) == 1
    assert _squash(text).count(_squash(SENTENCE_OF_THE_COVER)) == 2
    assert text.count('Hausgeld gezahlt 1.000,00 EUR') == 3


# ---------------------------------------------------------------------------------------------------------------
# The statements, as the page asks for them (the API): the example of the issue and its neighbours
# ---------------------------------------------------------------------------------------------------------------
async def _ledger(api, run):
    response = await api.get(f'/api/weg-settlements/{run}/reserve-ledger')
    assert response.status_code == 200, response.text
    return response.json()


def _cash_rows(ledger, payment):
    return [(row['kind'], row['amount'], row['owner_profile_id']) for row in ledger['entries'] if row.get('payment_id') == payment]


def _correction_rows(ledger):
    """The split-payer corrections of the ledger: (amount, owner, reason)."""
    return [(row['amount'], row['owner_profile_id'], row['reason']) for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE']


def _block_corrections(ledger):
    return [(row['unit_id'], row['since'], row.get('owner_profile_id'), row['amount'], row['reason'])
            for row in ledger['entries'] if row.get('correction') == 'SPLIT_RESERVE']


def _owner_rows(ledger, w, owner):
    """The rows of the owner's cash and the split rows of her group, which are keyed by block and not by owner."""
    return [row for row in ledger['entries'] if row.get('owner_profile_id') == owner
            or (row.get('unit_id') == w['unit'] and row.get('since') == '2020-01-01')]


def _net_contributions(ledger):
    """What the reserve keeps of all cash of the period: the contribution rows of every owner net (here only the seller pays)."""
    return sum((Decimal(row['amount']) for row in ledger['entries'] if row['kind'] == 'CONTRIBUTION'), Decimal('0.00'))


def _paid_of(statement, owner):
    """The paid Hausgeld of the owner on a frozen statement of either engine."""
    if statement.get('block_results'):
        return Decimal(statement_block(statement, owner)['paid'])
    return _frozen_paid(statement, owner)


def _frozen_owner(run, owner):
    """The owner's result as the finalized payload froze it."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_payload->'result'->'owners' FROM settlement_run WHERE id=%s", (run,))
        rows = [row for row in cursor.fetchone()[0] or [] if row['owner_profile_id'] == owner]
    assert len(rows) == 1, f"Expected one owner row for {owner} in the payload of {run}, got {len(rows)}: a block statement has none"
    return rows[0]


async def _issue_example(api, seed_data):
    """The example of the issue: Anna sold on 30.06.2025 and paid 1.000,00 of reserve share for June 2025 on 10.01.2026.

    Bernd, the buyer, paid 3.000,00 of Hausgeld on 05.03.2026. The bank received 4.000,00. By hand: 2025 credits Anna
    nothing (6.000,00 owed, as it stood on 31.12.), 2026 credits her the 1.000,00 received in it (Soll 0,00, a credit of
    1.000,00) and Bernd his 3.000,00; the reserve ledger of 2026 shows her payment of 1.000,00 and its correction of
    -1.000,00, so the reserve grows by none of the money she is credited: credited 1.000,00 + reserve 0,00 = the 1.000,00
    of the bank, once.
    """
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    payment = await _owner_payment(api, w, anna, '1000.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(api, w, bernd, '3000.00', HV, '2026-03-05', assigned=(2026, 3))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    return w, anna, bernd, payment, run_2025, run_2026


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_reserve_share_paid_by_the_seller_after_the_year_of_the_sale_is_credited_once_in_the_year_it_was_received(
        client_a_admin, seed_data):
    api = client_a_admin
    w, anna, bernd, payment, run_2025, run_2026 = await _issue_example(api, seed_data)
    assert await _roster(api, run_2025) == await _roster(api, run_2026) == sorted([anna, bernd])
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '0.00'}
    assert await _derived(api, run_2026) == {anna: '1000.00', bernd: '3000.00'}
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert _figures(first, anna) == ('6000.00', '0.00', '6000.00')
    assert _figures(first, bernd) == ('6000.00', '0.00', '6000.00')
    assert _figures(second, anna) == ('0.00', '1000.00', '-1000.00')
    assert second[anna]['period'] is None and second[anna]['payment_amount'] == '-1000.00'
    assert _has_no_cost_share(second, anna)
    assert _figures(second, bernd) == ('12000.00', '3000.00', '9000.00')
    assert Decimal(first[anna]['paid']) + Decimal(second[anna]['paid']) == Decimal('1000.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_reserve_ledger_shows_the_sellers_payment_and_its_correction_so_the_reserve_grows_by_none_of_it(
        client_a_admin, seed_data):
    api = client_a_admin
    w, anna, bernd, payment, run_2025, run_2026 = await _issue_example(api, seed_data)
    credited = Decimal((await _compute_statement(api, run_2025))[anna]['paid']) + Decimal(
        (await _compute_statement(api, run_2026))[anna]['paid'])
    ledger_2026, ledger_2025 = await _ledger(api, run_2026), await _ledger(api, run_2025)
    # The payment in the year of its value date and the correction that takes it out again.
    assert _cash_rows(ledger_2026, payment) == [('CONTRIBUTION', '1000.00', anna)]
    assert _block_corrections(ledger_2026) == [(w['unit'], '2020-01-01', None, '-1000.00', FORMER_OWNER_REASON)]
    assert (ledger_2026['contributions_total'], ledger_2026['closing_balance']) == ('0.00', '0.00')
    assert (ledger_2025['contributions_total'], _cash_rows(ledger_2025, payment)) == ('0.00', [])
    # What the statements credit Anna and what the reserve keeps of her cash is the one payment of the bank, once.
    assert credited + sum(Decimal(book['contributions_total']) for book in (ledger_2025, ledger_2026)) == Decimal('1000.00')
    # The asset report of the period counts it once, too: its ledger is the same computation.
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert report.status_code == 201, report.text
    ledger_report = await _ledger(api, report.json()['id'])
    assert (ledger_report['contributions_total'], ledger_report['closing_balance']) == ('0.00', '0.00')
    assert _block_corrections(ledger_report) == _block_corrections(ledger_2026)


ENGINES = [pytest.param('owner-walk', marks=pytest.mark.engine_m4_19), pytest.param('blocks', marks=pytest.mark.engine_m4_20)]


@pytest.mark.parametrize('engine', ENGINES)
@pytest.mark.asyncio
async def test_the_finalized_statement_of_the_seller_has_her_credit_no_contribution_line_and_no_notice_and_says_why(
        client_a_admin, seed_data, engine):
    from tests.test_reserve_ledger import pdf_text

    # The PDF of a statement of m4.19.0 says why the cap does not apply to her; a block statement has no PDF yet (409, part F).
    api = client_a_admin
    w, anna, bernd, payment, run_2025, run_2026 = await _issue_example(api, seed_data)
    finalized = await _finalize_statement(api, run_2026)
    blocks = engine == 'blocks'
    assert finalized['engine_version'] == ('m4.20.0' if blocks else 'm4.19.1')
    owners = ({anna: statement_block(finalized, anna), bernd: statement_block(finalized, bernd)} if blocks
              else {row['owner_profile_id']: row for row in finalized['owner_results']})
    assert _figures(owners, anna) == ('0.00', '1000.00', '-1000.00') and _figures(owners, bernd) == ('12000.00', '3000.00', '9000.00')
    # The reserve development shows no contribution of 2026, she has no line „Zuführung Erhaltungsrücklage (Ihr Anteil)“, and
    # the frozen result carries no notice about the owner assignment for her.
    reserve = [(line['addressee_owner_profile_id'], line['amount']) for line in finalized['lines']
               if line['line_type'] == 'RESERVE_CONTRIBUTION']
    assert reserve == [(None, '0.00')]
    assert not (owners[anna].get('reserve_notice') if blocks else _frozen_owner(run_2026, anna).get('reserve_notice'))
    frozen_ledger = await _ledger(api, run_2026)
    corrections = ([(w['unit'], '2020-01-01', None, '-1000.00', FORMER_OWNER_REASON)] if blocks
                   else [('-1000.00', anna, FORMER_OWNER_REASON)])
    assert (frozen_ledger['frozen'], frozen_ledger['contributions_total'],
            _block_corrections(frozen_ledger) if blocks else _correction_rows(frozen_ledger)) == (True, '0.00', corrections)
    if blocks:
        return
    text = pdf_text((await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content)
    assert ('Hausgeld-Soll laut Wirtschaftsplan 0,00 EUR\nHausgeld gezahlt 1.000,00 EUR\n'
            'Rückstand / Guthaben aus Hausgeld -1.000,00 EUR') in text[text.index('Anna Alt'):]
    # Her block says why the cap does not apply to her; Bernd's block keeps the sentence of the cover.
    assert _squash(text).count(_squash(SENTENCE_OF_A_PAYER_WITHOUT_UNIT)) == 1
    assert _squash(text).count(_squash(SENTENCE_OF_THE_COVER)) == 1


@pytest.mark.parametrize('engine', ENGINES)
@pytest.mark.asyncio
async def test_a_booking_after_the_finalization_leaves_the_statement_of_the_seller_as_it_was(client_a_admin, seed_data, engine):
    # GoBD: payload, digest and PDF stay as they were (a block statement has no PDF yet).
    api = client_a_admin
    w, anna, bernd, payment, run_2025, run_2026 = await _issue_example(api, seed_data)
    finalized = await _finalize_statement(api, run_2026)
    blocks = engine == 'blocks'
    pdf = None if blocks else (await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content
    await _owner_payment(api, w, bernd, '400.00', HV, '2026-04-01', assigned=(2026, 4))
    reloaded = (await api.get(f'/api/weg-settlements/{run_2026}')).json()
    key = 'block_results' if blocks else 'owner_results'
    assert finalized[key] and reloaded[key] == finalized[key] and reloaded['snapshot_sha256'] == finalized['snapshot_sha256']
    if not blocks:
        assert (await api.get(f'/api/weg-settlements/{run_2026}/pdf')).content == pdf


# (payments of Anna, paid in 2025, paid in 2026, what the reserve ledgers of 2025 and of 2026 keep of her cash), by hand.
SELLER_CASES = {
    # 1.000,00 received, 300,00 refunded: the net 700,00 is credited, and the ledger corrects the net: it keeps nothing.
    'refund-of-part': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6)), ('300.00', RN, 'OUT', '2026-02-20', (2025, 6))],
                       '0.00', '700.00', '0.00', '0.00'),
    # 400,00 on 20.12.2025 (she owned the unit in 2025: the cover credits it against her unpaid 6.000,00, and the ledger of
    # 2025 takes the covered 400,00 out) and 600,00 on 10.01.2026 (no unit, no Soll: credited in full, and taken out): the
    # 1.000,00 of the bank are credited, each in the year it was received, and the reserve keeps none of them.
    'paid-in-both-years': ([('400.00', RN, 'IN', '2025-12-20', (2025, 6)), ('600.00', RN, 'IN', '2026-01-10', (2025, 6))],
                           '400.00', '600.00', '0.00', '0.00'),
}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(SELLER_CASES))
async def test_the_statements_of_both_years_credit_a_sellers_reserve_shares_what_the_bank_received(
        client_a_admin, seed_data, case):
    api = client_a_admin
    payments, paid_2025, paid_2026, kept_2025, kept_2026 = SELLER_CASES[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    for amount, payment_type, direction, value_date, assigned in payments:
        await _owner_payment(api, w, anna, amount, payment_type, value_date, direction=direction, assigned=assigned)
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert first[anna]['paid'] == paid_2025
    assert sorted(second) == sorted([anna, bernd])
    assert second[anna]['paid'] == paid_2026 and _figures(second, bernd) == ('12000.00', '0.00', '12000.00')
    ledger_2025, ledger_2026 = await _ledger(api, run_2025), await _ledger(api, run_2026)
    assert (ledger_2025['contributions_total'], ledger_2026['contributions_total']) == (kept_2025, kept_2026)
    # The bank statement: what the statements credit her and what the reserve keeps of her cash is what she paid, once.
    bank = _received(_book([(a, t, d, v, s, False) for a, t, d, v, s in payments]), date(2025, 1, 1), date(2026, 12, 31))
    assert Decimal(first[anna]['paid']) + Decimal(second[anna]['paid']) + sum(Decimal(book['contributions_total']) for book in (ledger_2025, ledger_2026)) == bank


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_reversed_reserve_share_of_a_seller_leaves_a_zero_block_and_no_roster_entry(client_a_admin, seed_data):
    # 1.000,00 received on 10.01.2026 and reversed: the bank kept nothing, so no statement credits her, the roster lists only the
    # buyer (nothing to settle), and the reserve ledger shows the payment and its Storno as zero.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, w['anna'], '1000.00', RN, '2026-01-10', assigned=(2025, 6), reverse=True)
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == [bernd]
    assert await _derived(api, run_2026) == {bernd: '0.00'}
    assert (await _ledger(api, run_2026))['contributions_total'] == '0.00'
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, w['anna']) == ('0.00', '0.00', '0.00')
    assert _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_buyer_who_pays_a_reserve_share_before_his_first_year_is_credited_in_the_year_of_the_payment(
        client_a_admin, seed_data):
    # Bernd owns from 01.01.2026 and pays 1.000,00 of reserve share for January on 28.12.2025: 2025 credits him with Soll
    # 0,00, 2026 shows what he paid in it (nothing), together the 1.000,00 of the bank (the rule of #904 for his Hausgeld).
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-31', '2026-01-01')
    await _owner_payment(api, w, bernd, '1000.00', RN, '2025-12-28', assigned=(2026, 1))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _roster(api, run_2025) == sorted([anna, bernd]) and await _roster(api, run_2026) == [bernd]
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '1000.00'}
    assert await _derived(api, run_2026) == {bernd: '0.00'}
    first, second = await _compute_statement(api, run_2025), await _compute_statement(api, run_2026)
    assert _figures(first, anna) == ('12000.00', '0.00', '12000.00')
    assert _figures(first, bernd) == ('0.00', '1000.00', '-1000.00')
    assert first[bernd]['period'] is None and _has_no_cost_share(first, bernd)
    assert _figures(second, bernd) == ('12000.00', '0.00', '12000.00')
    assert Decimal(first[bernd]['paid']) + Decimal(second[bernd]['paid']) == Decimal('1000.00')
    # His payment is a contribution of 2025 that the 2025 statement credits to him: the ledger takes it out, so the reserve
    # keeps none of the 1.000,00 and 2026 has nothing of it.
    ledger_2025, ledger_2026 = await _ledger(api, run_2025), await _ledger(api, run_2026)
    assert _block_corrections(ledger_2025) == [(w['unit'], '2026-01-01', None, '-1000.00', FORMER_OWNER_REASON)]
    assert (ledger_2025['contributions_total'], ledger_2026['contributions_total']) == ('0.00', '0.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_former_co_owners_receive_one_joint_reserve_credit_and_the_buyer_is_unchanged(
        client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data, co_owner=True)
    anna, carla = w['anna'], w['carla']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, '400.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(api, w, carla, '600.00', RN, '2026-02-01', assigned=(2025, 6))
    run_2025, run_2026 = await _draft_run(api, w, w['plan'], 2025), await _next_statement_run(api, w)
    assert await _derived(api, run_2025) == {anna: '0.00', carla: '0.00', bernd: '0.00'}
    assert await _derived(api, run_2026) == {anna: '400.00', carla: '600.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert statement[anna] is statement[carla]
    assert _figures(statement, anna) == ('0.00', '1000.00', '-1000.00')
    assert _figures(statement, bernd) == ('12000.00', '0.00', '12000.00')
    # The two credits leave the reserve in one correction for the former group.
    ledger = await _ledger(api, run_2026)
    assert _block_corrections(ledger) == [(w['unit'], '2020-01-01', None, '-1000.00', FORMER_OWNER_REASON)]
    assert ledger['contributions_total'] == '0.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_buyer_who_holds_the_unit_keeps_the_cap_while_the_seller_is_credited_in_full(client_a_admin, seed_data):
    # In 2026 Bernd owes 12.000,00 and pays 12.000,00 of Hausgeld and 1.000,00 of reserve share on 05.03.2026: the Soll is
    # paid, so the cover credits nothing more (by hand 12.000,00, a balance of 0,00); the seller's 1.000,00 of the same
    # day are credited in full.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, bernd, '12000.00', HV, '2026-03-05', assigned=(2026, 3))
    await _owner_payment(api, w, bernd, '1000.00', RN, '2026-03-05', assigned=(2026, 3))
    await _owner_payment(api, w, anna, '1000.00', RN, '2026-03-05', assigned=(2025, 6))
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {anna: '1000.00', bernd: '12000.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, bernd) == ('12000.00', '12000.00', '0.00')
    assert _figures(statement, anna) == ('0.00', '1000.00', '-1000.00')
    # The bank received 14.000,00: 13.000,00 are credited (12.000,00 to Bernd, 1.000,00 to Anna); Bernd's reserve share is
    # above the cover and stays in the reserve, Anna's leaves it with her credit: the reserve keeps 1.000,00.
    ledger = await _ledger(api, run_2026)
    assert _block_corrections(ledger) == [(w['unit'], '2020-01-01', None, '-1000.00', FORMER_OWNER_REASON)]
    assert ledger['contributions_total'] == '1000.00'


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_an_owner_who_holds_the_unit_without_a_dated_soll_still_gets_no_reserve_credit(client_a_admin, seed_data):
    # Bernd buys on 20.12.2025, after the last due date of the plan: he holds the unit on the key date and owes no installment
    # (Soll 0,00, no entry). The rule of #917 is for the payer without a unit; his 500,00 of reserve share on 22.12.2025 stay
    # outside the cover, as the owner decision on the cover (1(b)) says: an owner without a plan Soll receives no reserve credit.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-12-19', '2025-12-20')
    await _owner_payment(api, w, bernd, '500.00', RN, '2025-12-22', assigned=(2025, 12))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    assert await _roster(api, run_2025) == sorted([anna, bernd])
    assert await _derived(api, run_2025) == {anna: '0.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2025)
    assert statement[bernd]['plan_soll'] == '0.00' and statement[bernd]['period'] is not None
    # Nothing is credited to him, so the reserve keeps his 500,00 and the ledger corrects nothing.
    ledger = await _ledger(api, run_2025)
    assert (_correction_rows(ledger), ledger['contributions_total']) == ([], '500.00')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_credited_reserve_share_is_credited_by_no_other_statement_and_by_every_copy_of_its_year_once(
        client_a_admin, seed_data):
    # Following statement, parallel draft, correction, superseded statement: the 1.000,00 received on 10.01.2026 are credited
    # once by each statement of 2026 and by none of 2027; a payer with nothing to settle is on no statement.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, '1000.00', RN, '2026-01-10', assigned=(2025, 6))
    run_a = await _next_statement_run(api, w)
    plan = (await api.get(f'/api/weg-settlements/{run_a}')).json()['economic_plan_id']
    run_b = await _draft_run(api, w, plan, 2026)
    expected = {anna: '1000.00', bernd: '0.00'}
    assert await _derived(api, run_a) == await _derived(api, run_b) == expected
    finalized = await _finalize_statement(api, run_a)
    assert await _derived(api, run_b) == expected
    correction = await api.post(f'/api/settlements/{run_a}/correction')
    assert correction.status_code == 201, correction.text
    assert await _derived(api, correction.json()['id']) == expected
    frozen = (await api.get(f'/api/weg-settlements/{run_a}')).json()
    assert finalized['block_results'] and (frozen['block_results'], frozen['snapshot_sha256']) == (
        finalized['block_results'], finalized['snapshot_sha256'])
    run_2027 = await _next_statement_run(api, w, year=2027)
    assert await _roster(api, run_2027) == [bernd]
    assert await _derived(api, run_2027) == {bernd: '0.00'}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_former_owners_reserve_share_stays_with_its_own_property_and_organization(
        client_a_admin, client_b_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    other, foreign = await _single_unit_weg(api, seed_data), await _single_unit_weg(client_b_admin, seed_data)
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    other_buyer = await _sell_unit(api, other['unit'], '2025-06-30', '2025-07-01')
    foreign_buyer = await _sell_unit(client_b_admin, foreign['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, w['anna'], '1000.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(api, other, other['anna'], '700.00', RN, '2026-01-10', assigned=(2025, 6))
    await _owner_payment(client_b_admin, foreign, foreign['anna'], '800.00', RN, '2026-01-10', assigned=(2025, 6))
    run, other_run = await _next_statement_run(api, w), await _next_statement_run(api, other)
    foreign_run = await _next_statement_run(client_b_admin, foreign)
    assert await _derived(api, run) == {w['anna']: '1000.00', bernd: '0.00'}
    assert await _derived(api, other_run) == {other['anna']: '700.00', other_buyer: '0.00'}
    assert await _derived(client_b_admin, foreign_run) == {foreign['anna']: '800.00', foreign_buyer: '0.00'}
    assert sorted(await _roster(api, run)) == sorted([w['anna'], bernd])


# ---------------------------------------------------------------------------------------------------------------
# The year end after a statement that counted by the assigned month (#907): the reserve share of a payer without a unit
# ---------------------------------------------------------------------------------------------------------------
# (payments booked by Anna, what 2025 credited by the old rule, on the roster of 2026, paid in 2026, what the reserve ledger of
# 2026 keeps of her cash, whether credits and reserve add up to the bank), by hand. 2025 is finalized by m4.11.0 with Anna's
# Soll of 6.000,00 (sale on 30.06.2025). The reserve ledger takes out of the reserve what 2026 credits, no more.
TRANSITION_CASES = {
    # Received 10.01.2026 for June 2025 and booked before the finalization: 2025 credited the 1.000,00 against her unpaid
    # Soll, 2026 leaves them out and credits nothing, so the ledger keeps the payment. The year 2025 took the same money as a
    # credit, which its own ledger (a payment of 2026) cannot take out: recorded on the inbox, the same on main (a year
    # finalized by the assigned month and a payment received in the next year), and no sum over the bank is claimed here.
    'credited-by-the-finalized-year': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '1000.00', False, None, '1000.00', False),
    # Booked after it: 2025 never saw it, 2026 credits it in full (Soll 0,00, a credit of 1.000,00) and the ledger takes it
    # out: credited 1.000,00 + reserve 0,00 = the 1.000,00 of the bank.
    'booked-after-the-finalization': ([('1000.00', RN, 'IN', '2026-01-10', (2025, 6), True)], '0.00', True, '1000.00', '0.00', True),
    # 6.000,00 of Hausgeld paid the Soll in full, so the cover of 2025 credited the 1.000,00 of reserve share nothing: that
    # is how 2025 froze it, and 2026 leaves what 2025 counted out and credits nothing. The ledger keeps the 1.000,00:
    # 6.000,00 credited + 1.000,00 in the reserve = the 7.000,00 of the bank.
    'above-the-cap-of-the-finalized-year': ([('6000.00', HV, 'IN', '2025-06-05', (2025, 6), False),
                                             ('1000.00', RN, 'IN', '2026-01-10', (2025, 6), False)], '6000.00', False, None, '1000.00', True),
}


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(TRANSITION_CASES))
async def test_the_statement_after_a_year_counted_by_the_assigned_month_credits_a_sellers_reserve_share_once(
        client_a_admin, seed_data, case):
    api = client_a_admin
    payments, credited, listed, paid_2026, in_the_reserve, adds_up = TRANSITION_CASES[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    run_2025 = await _finalized_2025(api, w, payments, credited)
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == (sorted([anna, bernd]) if listed else [bernd])
    assert await _derived(api, run_2026) == ({anna: paid_2026, bernd: '0.00'} if listed else {bernd: '0.00'})
    statement = await _compute_statement(api, run_2026)
    if listed:
        assert _figures(statement, anna) == ('0.00', paid_2026, f'-{paid_2026}')
    frozen = _frozen_paid((await api.get(f'/api/weg-settlements/{run_2025}')).json(), anna)
    assert frozen == Decimal(credited)
    # The reserve ledger is read, not assumed: it keeps what 2026 does not credit of her reserve share.
    kept = _net_contributions(await _ledger(api, run_2026))
    assert kept == Decimal(in_the_reserve)
    if adds_up:
        bank = _received(_book([(a, t, d, v, s, False) for a, t, d, v, s, _ in payments]), date(2025, 1, 1), date(2026, 12, 31))
        assert frozen + Decimal(paid_2026 or '0.00') + kept == bank


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_hausgeld_refund_and_a_reserve_share_of_a_seller_in_the_year_after_the_sale_are_credited_together(
        client_a_admin, seed_data):
    # Anna sold on 31.12.2024; on 05.01.2025 she is refunded 100,00 of Hausgeld and pays 500,00 of reserve share (before the
    # decision on #917 the cap credited her -100,00: `test_zero_dated_soll_is_no_soll_for_the_reserve_ledger` held that
    # scenario, now it holds a payer who keeps the unit). By hand: the bank's net is 500,00 - 100,00 = 400,00. The 2025
    # statement credits her -100,00 + 500,00 = 400,00 with Soll 0,00, and the reserve ledger shows her payment of 500,00 and
    # its correction of -500,00, net 0,00: credited 400,00 + reserve 0,00 = the 400,00 of the bank.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2024-12-31', '2025-01-01')
    await _book_payment(api, w, anna, '100.00', HV, '2025-01-05', direction='OUT')
    await _book_payment(api, w, anna, '500.00', RN, '2025-01-05')
    run = await _draft_run(api, w, w['plan'], 2025)
    assert await _derived(api, run) == {anna: '400.00', bernd: '0.00'}
    ledger = await _ledger(api, run)
    # Her group's block (the unit since 01.01.2020) is credited the 400,00 and her 500,00 leave the reserve by the block's row.
    assert _block_corrections(ledger) == [(w['unit'], '2020-01-01', None, '-500.00', FORMER_OWNER_REASON)]
    assert (ledger['contributions_total'], _net_contributions(ledger)) == ('0.00', Decimal('0.00'))


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(AFTER_THE_FINALIZATION))
async def test_the_ledger_of_the_year_after_takes_out_a_share_of_the_seller_that_the_statement_of_that_year_credits(
        client_a_admin, seed_data, case):
    # Anna sold on 30.06.2025, 2025 was finalized by m4.11.0 with her Soll of 6.000,00. The table has the hand figures: what
    # she paid of Hausgeld, the one reserve share of 1.000,00 and when it was received and booked, what 2026 credits her and
    # what the ledger of 2026 shows of her. The credits of both statements and what the reserve keeps of the money add up to
    # the bank's net, once: 6.000,00 + 1.000,00 + 0,00 = 7.000,00 (4.000,00 + 1.000,00 + 0,00 = 5.000,00 where Hausgeld
    # left 2.000,00 of the Soll unpaid, which the cover of the reserve share fills in the ledger of 2025 where it was booked in
    # time).
    api = client_a_admin
    paid, (value_date, assigned, late), credited, expected, opening = AFTER_THE_FINALIZATION[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    payments = [(paid, HV, 'IN', '2025-06-05', (2025, 6), False), ('1000.00', RN, 'IN', value_date, assigned, late)]
    run_2025 = await _finalized_2025(api, w, payments, paid)
    run_2026 = await _next_statement_run(api, w)
    if case in REFUSED_UNTIL_2025_IS_CORRECTED:
        refused = await api.post(f'/api/weg-settlements/{run_2026}/compute', json={'paid_advances': []})
        assert refused.status_code == 422, refused.text
        detail = refused.json()['detail']
        assert (detail['code'], detail['previous_period_start']) == ('weg_older_statement_correction_required', '2025-01-01')
        assert 'ihre Rücklagenbuchungen eine Zahlung anders aufteilen als ihre Zahlungsübersicht' in detail['message']
        # the way out: 2025 corrected by the new engine, which lists the share without taking it out (it does not hold it)
        correction = await api.post(f'/api/settlements/{run_2025}/correction')
        assert correction.status_code == 201, correction.text
        corrected = await _finalize_statement(api, correction.json()['id'])
        assert _paid_of(corrected, anna) == Decimal(paid)
        assert (await _ledger(api, corrected['id']))['closing_balance'] == '1000.00'
        run_2025 = corrected['id']
    assert await _derived(api, run_2026) == {anna: credited, bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, anna) == ('0.00', credited, f'-{credited}')
    assert _has_no_cost_share(statement, anna)
    frozen = _paid_of((await api.get(f'/api/weg-settlements/{run_2025}')).json(), anna)
    assert frozen == Decimal(paid)
    ledger_2025, ledger_2026 = await _ledger(api, run_2025), await _ledger(api, run_2026)
    assert (ledger_2025['closing_balance'], ledger_2026['opening_balance']) == (opening, opening)
    assert sorted((row['kind'], row['amount'], row['reason'] if row.get('correction') else 'payment')
                  for row in _owner_rows(ledger_2026, w, anna)) == sorted(expected)
    # No reserve contribution of hers on the statement: the contribution rows net to 0,00.
    assert (ledger_2026['contributions_total'], _net_contributions(ledger_2026)) == ('0.00', Decimal('0.00'))
    assert ledger_2026['closing_balance'] == '0.00'
    bank = _received(_book([(a, t, d, v, s, False) for a, t, d, v, s, _ in payments]), date(2025, 1, 1), date(2026, 12, 31))
    assert frozen + Decimal(credited) + Decimal(ledger_2026['closing_balance']) == bank
    # The statement finalizes with her credit, no line „Zuführung Erhaltungsrücklage (Ihr Anteil)“ and no notice for her.
    finalized = await _finalize_statement(api, run_2026)
    owners = {anna: statement_block(finalized, anna)}
    assert _figures(owners, anna) == ('0.00', credited, f'-{credited}')
    assert [(line['addressee_owner_profile_id'], line['amount']) for line in finalized['lines']
            if line['line_type'] == 'RESERVE_CONTRIBUTION'] == [(None, '0.00')]
    assert not owners[anna].get('reserve_notice')


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('version', ['m4.3.0', None])
async def test_a_year_whose_paid_figure_was_typed_in_leaves_the_ledger_of_the_next_year_readable_and_writable(
        client_a_admin, seed_data, version):
    # 2025 was finalized by an engine before m4.4.0 (or without a version): it typed its paid figure in, which nothing can read.
    # The statement of 2026 reads nothing of 2025 for a share that no month of 2025 names (#1118: unknown is refused only where
    # an amount is read), so it calculates, and so does the ledger from its record (#1120). By hand: Anna holds no unit and has
    # no Soll in 2026, so the 1.000,00 she paid on 10.01.2026 are credited to her in full and leave the reserve by her split
    # row: bank 1.000,00 = credited 1.000,00 + reserve 0,00. The ledger writes read it first.
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _finalized_2025(api, w, [], '0.00', version=version)
    payment = await _owner_payment(api, w, anna, '1000.00', RN, '2026-01-10', assigned=(2026, 1))
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {anna: '1000.00', bernd: '0.00'}
    ledger = await _ledger(api, run_2026)
    assert _cash_rows(ledger, payment) == [('CONTRIBUTION', '1000.00', anna)]
    assert _block_corrections(ledger) == [(w['unit'], '2020-01-01', None, '-1000.00', FORMER_OWNER_REASON)]
    assert (ledger['opening_balance'], ledger['contributions_total'], ledger['closing_balance']) == ('0.00', '0.00', '0.00')
    report = await api.post('/api/weg-settlements/asset-reports', json={
        'property_id': w['property'], 'period_start': '2026-01-01', 'period_end': '2026-12-31'})
    assert report.status_code == 201, report.text
    assert (await _ledger(api, report.json()['id']))['closing_balance'] == '0.00'
    # A write reads the ledger first: it gets past the read and meets its own refusal (an opening balance is imported in the
    # first reserve year only), not the refusal of the year before.
    opening = await api.post(f'/api/weg-settlements/{run_2026}/reserve-ledger/overrides', json={
        'component': 'OPENING', 'amount': '10.00', 'reason': 'Synthetic opening'})
    assert (opening.status_code, opening.json()['detail']['code']) == (422, 'RESERVE_OPENING_IMPORT_ONLY')


@pytest.mark.asyncio
async def test_who_holds_a_unit_is_decided_per_accounting_scope_of_one_weg(client_a_admin, seed_data, app_rw_session):
    # Two Abrechnungskreise of one WEG: unit 1 (sold by Anna on 30.06.2025 to Bernd) is in the first, unit 2 (Anna still holds
    # it) in the second. The statement of the first scope has no Soll for Anna in 2026 and no unit of hers: her late reserve
    # share of unit 1 is credited there. In the second scope she holds a unit and keeps the cap; the sibling's unit does not
    # make her a holder of the first (the policy of the database limits `unit` and `ownership_history` to the scope's units).
    from app.engine.reserve_ledger import reserve_credited_in_full
    from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
    from tests.test_weg_cost_payment import read_as_app

    api = client_a_admin
    prop = await api.post('/api/properties', json={'name': 'WEG Zwei Kreise', 'management_type': 'WEG', 'mea_denominator': 1000})
    assert prop.status_code == 201, prop.text
    property_id = prop.json()['id']
    units = []
    for number in ('1', '2'):
        unit = await api.post('/api/units', json={'property_id': property_id, 'number': number,
                                                  'usage_type': 'WOHNUNG', 'mea': '500', 'area': '50'})
        assert unit.status_code == 201, unit.text
        units.append(unit.json()['id'])
    person = await api.post('/api/persons', json={'first_name': 'Anna', 'last_name': 'Zweikreis'})
    assert person.status_code == 201, person.text
    owner = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
    assert owner.status_code == 201, owner.text
    anna = owner.json()['id']
    for unit in units:
        response = await api.post('/api/ownership', json={'unit_id': unit, 'owner_profile_id': anna, 'valid_from': '2020-01-01'})
        assert response.status_code == 201, response.text
    bernd = await _sell_unit(api, units[0], '2025-06-30', '2025-07-01')
    scopes = {'one': str(uuid.uuid4()), 'two': str(uuid.uuid4())}
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        for key, unit in (('one', units[0]), ('two', units[1])):
            cursor.execute(
                "INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by) "
                "VALUES (%s,%s,%s,'WEG',%s,'2025-01-01',false,'REVIEWED',%s)",
                (scopes[key], str(seed_data['org_a_id']), property_id, f'Abrechnungskreis {key}', str(seed_data['user_a_admin_id'])))
            cursor.execute("INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id) VALUES (%s,%s,%s,%s)",
                           (str(seed_data['org_a_id']), scopes[key], property_id, unit))
    await read_as_app(app_rw_session, seed_data)
    repository = CoverageDeclarationRepository(app_rw_session, seed_data['org_a_id'])
    year_2026 = SimpleNamespace(property_id=uuid.UUID(property_id), period_start=YEAR_2026[0], period_end=YEAR_2026[1])

    async def decided(scope):
        """Who holds a unit of the scope in 2026, and whom the statement of the scope credits in full."""
        await app_rw_session.execute(text("SELECT set_config('app.current_scope_id', :scope, true)"), {'scope': scope})
        owners = await repository.unit_owners(year_2026)
        return owners, {who for who, holds in owners.items() if reserve_credited_in_full(
            holds_unit=holds, ever_owned=True, plan_soll=Decimal('0.00'))}

    assert await decided(scopes['one']) == ({anna: False, bernd: True}, {anna})
    assert await decided(scopes['two']) == ({anna: True}, set())
    # Without a selected scope the property is one: she holds unit 2, so nobody is credited in full.
    assert await decided('') == ({anna: True, bernd: True}, set())


# ---------------------------------------------------------------------------------------------------------------
# A reserve share reversed (Storno) after the finalization of a year counted by the assigned month (#907)
# ---------------------------------------------------------------------------------------------------------------
# Anna sold on 30.06.2025, Soll of 2025 6.000,00. She paid Hausgeld on 05.06.2025 and 1.000,00 of reserve share on 10.06.2025
# for June 2025, both booked before 2025 was finalized (m4.11.0, finalized 01.02.2026), and the share was reversed after it.
# The bank's net is what she paid of Hausgeld. 2025 credited her the Hausgeld and what its cover took of the share (`covered_
# reserve`: the share up to the Soll left unpaid, the rest of it stays in the frozen ledger of 2025); 2026 takes back from her
# exactly that cover part and no more, and the reserve of 2026 loses the share once: through the Storno, plus what the cover of
# 2025 had taken out of it already, which the ledger gives back (the row of the pinned entry). The statements
# and the reserve then add up to the bank's net, once. A case is (Hausgeld paid, what 2025 credited, what 2026 credits, her rows
# in the ledger of 2026 (kind, amount, what it is), the opening balance of 2026), by hand. The ledger of 2026 books the Storno
# of the share as late cash (what the ledger of 2025 listed of it, taken out again) and, where 2025 credited part of the share
# by its cover, one row of its own that gives back what that cover took out of the reserve (a pinned entry).
TAKEN_BACK_REASON = 'Rücklagenanteil zurückgenommen (Zahlung vom 10.06.2025)'
REVERSED_AFTER_THE_FINALIZATION = {
    # Soll 6.000,00 paid in full by Hausgeld: the cover of 2025 took nothing of the share (2025: 6.000,00), the frozen ledger
    # keeps its 1.000,00. 2026 takes back 0,00 (not the 1.000,00 of the share), the Storno takes the 1.000,00 out of the
    # reserve: 6.000,00 + 0,00 + 0,00 in the reserve = the 6.000,00 of the bank.
    'share-above-the-cover': ('6000.00', '6000.00', '0.00', [('LATE_CASH', '-1000.00', 'payment')], '1000.00'),
    # Soll 6.000,00 paid by 5.000,00 of Hausgeld: the cover took the whole share (2025: 5.000,00 + 1.000,00), and the
    # ledger of 2025 kept 0,00 of it. 2026 takes back the 1.000,00; its ledger nets to 0,00 through the Storno (-1.000,00) and
    # what the cover took out of the reserve, given back (+1.000,00): 6.000,00 - 1.000,00 + 0,00 = the 5.000,00 of the bank.
    'share-covered-in-full': ('5000.00', '6000.00', '-1000.00',
                              [('LATE_CASH', '-1000.00', 'payment'), ('LATE_CASH', '1000.00', TAKEN_BACK_REASON)], '0.00'),
    # Soll 6.000,00 paid by 5.400,00 of Hausgeld: the cover took 600,00 of the share (2025: 5.400,00 + 600,00), the ledger of
    # 2025 kept the other 400,00. 2026 takes back the 600,00 the cover credited; its ledger opens with 400,00 and nets to 0,00
    # through the Storno (-1.000,00) and the cover's 600,00 given back: 6.000,00 - 600,00 + 0,00 = the 5.400,00 of the bank.
    'share-covered-in-part': ('5400.00', '6000.00', '-600.00',
                              [('LATE_CASH', '-1000.00', 'payment'), ('LATE_CASH', '600.00', TAKEN_BACK_REASON)], '400.00'),
}


def _reversed_share(case):
    """(the rows as the repository returns them, the previous statement Y, the credit of 2026, the bank's net) of a case."""
    paid, credited_2025, credited_2026, _, _ = REVERSED_AFTER_THE_FINALIZATION[case]
    rows = _book([(paid, HV, 'IN', '2025-06-05', (2025, 6), False), ('1000.00', RN, 'IN', '2025-06-10', (2025, 6), True)])
    return rows, _frozen(credited_2025, plan_soll='6000.00', rows=rows), Decimal(credited_2026), Decimal(paid)


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(REVERSED_AFTER_THE_FINALIZATION))
def test_the_statement_takes_back_of_a_reversed_reserve_share_what_the_finalized_year_credited_of_it(case):
    rows, previous, credited_2026, bank = _reversed_share(case)
    assert _credit(rows, reserve_in_full=True, previous=previous) == credited_2026
    # Both statements together are the bank's net, the share being reversed.
    assert previous.paid[OWNER] + credited_2026 == bank == _received(rows, date(2025, 1, 1), date(2026, 12, 31))


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(REVERSED_AFTER_THE_FINALIZATION))
def test_the_reserve_ledger_adds_no_row_for_what_the_statement_takes_back_of_a_reversed_share(case):
    paid, credited_2025, credited_2026, expected, opening = REVERSED_AFTER_THE_FINALIZATION[case]
    rows, previous, _, bank = _reversed_share(case)
    hausgeld, share, storno = rows
    entries = [{'kind': 'CONTRIBUTION', 'date': '2025-06-05', 'amount': '0.00', 'payment_id': str(hausgeld.id), 'owner_profile_id': str(OWNER)},
               {'kind': 'CONTRIBUTION', 'date': '2025-06-10', 'amount': '1000.00', 'payment_id': str(share.id), 'owner_profile_id': str(OWNER)}]
    covered = Decimal(credited_2025) - Decimal(paid)
    if covered:
        entries.append({'kind': 'CONTRIBUTION', 'date': '2025-12-31', 'amount': format(-covered, '.2f'), 'owner_profile_id': str(OWNER),
                        'reason': COVER_REASON, 'correction': 'SPLIT_RESERVE'})
    year = {'closing': opening, 'entries': entries, 'soll': '6000.00'}
    ledger, record = _ledger_of(rows, held=SELLER, previous=previous, year=year)
    assert record.paid(OWNER) == Decimal(credited_2026)
    assert _of_owner(ledger) == sorted(expected)
    # Nothing is added to the reserve: it opens with what 2025 kept of the share and closes at 0,00, once.
    assert (ledger['opening_balance'], ledger['contributions_total'], ledger['closing_balance']) == (opening, '0.00', '0.00')
    assert Decimal(credited_2025) + Decimal(credited_2026) + Decimal(ledger['closing_balance']) == bank


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(REVERSED_AFTER_THE_FINALIZATION))
async def test_a_reserve_share_reversed_after_the_finalization_is_taken_back_of_the_seller_as_far_as_the_finalized_year_credited_it(
        client_a_admin, seed_data, clock, case):
    api = client_a_admin
    clock(BEFORE)
    paid, credited_2025, credited_2026, expected, opening = REVERSED_AFTER_THE_FINALIZATION[case]
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, paid, HV, '2025-06-05', assigned=(2025, 6))
    share = await _owner_payment(api, w, anna, '1000.00', RN, '2025-06-10', assigned=(2025, 6))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {anna: credited_2025})
    clock(AFTER)
    reversed_share = await api.post(f'/api/payments/{share}/reverse', json={'note': 'Synthetic: reversed after the finalization'})
    assert reversed_share.status_code == 201, reversed_share.text
    run_2026 = await _next_statement_run(api, w)
    assert await _derived(api, run_2026) == {anna: credited_2026, bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    soll, paid_2026, balance = _figures(statement, anna)
    assert (Decimal(soll), Decimal(paid_2026), Decimal(balance)) == (Decimal('0.00'), Decimal(credited_2026), Decimal('0.00') - Decimal(credited_2026))
    assert _has_no_cost_share(statement, anna)
    assert _frozen_paid((await api.get(f'/api/weg-settlements/{run_2025}')).json(), anna) == Decimal(credited_2025)
    ledger_2025, ledger_2026 = await _ledger(api, run_2025), await _ledger(api, run_2026)
    assert (ledger_2025['closing_balance'], ledger_2026['opening_balance']) == (opening, opening)
    assert sorted((row['kind'], row['amount'], row['reason'] if row.get('correction') else 'payment')
                  for row in _owner_rows(ledger_2026, w, anna)) == sorted(expected)
    assert (ledger_2026['contributions_total'], _net_contributions(ledger_2026), ledger_2026['closing_balance']) == (
        '0.00', Decimal('0.00'), '0.00')
    # The statements and the reserve add up to the bank's net, once: the share was reversed, so only the Hausgeld is left.
    assert Decimal(credited_2025) + Decimal(credited_2026) + Decimal(ledger_2026['closing_balance']) == Decimal(paid)


# ---------------------------------------------------------------------------------------------------------------
# Review round 4: what a former owner paid is credited or kept once, whatever becomes of her reserve shares after the year end
# ---------------------------------------------------------------------------------------------------------------
# The walk: Anna sold on 30.06.2025 (Soll 2025 6.000,00), 2025 was finalized by m4.11.0 on 01.02.2026. It goes over what she
# paid in 2025 (Hausgeld 6.000,00, 5.400,00 or 5.000,00 and a reserve share of 1.000,00 on 10.06.2025), what becomes of the
# share after the finalization (it stays, or it is reversed) and what she pays or gets back in 2026. A row is judged by the bank
# alone: what 2025 credited her, what 2026 credits her and what the reserve keeps of her money add up to what the bank
# received from her, to the cent; the figures of each row are worked out by hand, never read from the code.
#
# 2025 credits her 6.000,00 in every row: the Hausgeld and the part of the share its cover took, which is only the Soll left
# unpaid (0,00 / 600,00 / 1.000,00 of the share); the reserve keeps the rest of the share, 1.000,00 / 400,00 / 0,00. 2026
# credits her the cash she pays in it, in full and with its sign (Soll 0,00). A share of 2025 that is reversed after the
# finalization is taken back by exactly what 2025 credited of it (0,00 / 600,00 / 1.000,00) and the reserve keeps nothing of it.
# No payment of hers in 2026 stays in the reserve: the contribution rows of the ledger of 2026 net to 0,00.
HAUSGELD_2025 = ('6000.00', '5400.00', '5000.00')
SHARE_OF_2025 = ('1000.00', RN, 'IN', '2025-06-10', (2025, 6))
# What she pays or gets back in 2026, booked after the finalization: (amount, type, direction, value date, assigned month,
# reversed at once).
CASH_OF_2026 = {
    'no-new-cash': [],
    'share-of-400': [('400.00', RN, 'IN', '2026-01-15', (2026, 1), False)],
    'share-of-1000': [('1000.00', RN, 'IN', '2026-01-15', (2026, 1), False)],
    'share-of-1000-reversed-again': [('1000.00', RN, 'IN', '2026-01-15', (2026, 1), True)],
    'share-of-1000-and-a-refund-of-300': [('1000.00', RN, 'IN', '2026-01-15', (2026, 1), False),
                                          ('300.00', RN, 'OUT', '2026-02-20', (2026, 2), False)],
    'refund-of-300-of-the-share-of-2025': [('300.00', RN, 'OUT', '2026-02-20', (2025, 6), False)],
}
# What 2026 credits her for Hausgeld 6.000,00 / 5.400,00 / 5.000,00, when the share of 2025 stays and when it is reversed.
CREDITS_2026 = {
    'no-new-cash': (('0.00', '0.00', '0.00'), ('0.00', '-600.00', '-1000.00')),
    'share-of-400': (('400.00', '400.00', '400.00'), ('400.00', '-200.00', '-600.00')),
    'share-of-1000': (('1000.00', '1000.00', '1000.00'), ('1000.00', '400.00', '0.00')),
    'share-of-1000-reversed-again': (('0.00', '0.00', '0.00'), ('0.00', '-600.00', '-1000.00')),
    'share-of-1000-and-a-refund-of-300': (('700.00', '700.00', '700.00'), ('700.00', '100.00', '-300.00')),
    # A refund is a credit taken back: -300,00, and the take-back of a reversed share comes on top.
    'refund-of-300-of-the-share-of-2025': (('-300.00', '-300.00', '-300.00'), ('-300.00', '-900.00', '-1300.00')),
}
# What the reserve closes 2026 with, no reserve being planned: what 2025 kept of a share that stays, otherwise nothing.
CLOSING_2026 = (('1000.00', '400.00', '0.00'), ('0.00', '0.00', '0.00'))


def _matrix():
    walk = {}
    for column, hausgeld in enumerate(HAUSGELD_2025):
        for state, share in enumerate(('kept', 'reversed')):
            for cash, payments in CASH_OF_2026.items():
                walk[f'hausgeld-{hausgeld[:-3]}-share-{share}-{cash}'] = {
                    'before': [(hausgeld, HV, 'IN', '2025-06-05', (2025, 6)), SHARE_OF_2025],
                    'after': ([('reverse', 1)] if share == 'reversed' else []) + [('book', *payment) for payment in payments],
                    'credit_2025': '6000.00', 'credit_2026': CREDITS_2026[cash][state][column],
                    'closing': CLOSING_2026[state][column]}
    return walk


def _with_a_planned_reserve(hausgeld, cash, credit_2026, closing, reserve_part):
    # The plan 2025 of 13.200,00 (12.000,00 of cost, 1.200,00 of reserve) gives Anna a Soll of 6.600,00 for January to June, so
    # the cover of 2025 takes 600,00 of the share where Hausgeld 6.000,00 leaves that unpaid, and 2025 credits 6.600,00; the share
    # is reversed after the finalization. Her Hausgeld carries a reserve share of 1/11 (`reserve_part`: 545,45 of 6.000,00,
    # 600,00 of 6.600,00), which the reserve keeps (the closing balance) and the statement credits as Hausgeld, so the bank's net
    # is what the credits and the reserve hold less that share.
    return {'reserve': '1200.00', 'reserve_part': reserve_part, 'credit_2025': '6600.00',
            'before': [(hausgeld, HV, 'IN', '2025-06-05', (2025, 6)), SHARE_OF_2025],
            'after': [('reverse', 1)] + [('book', *payment) for payment in cash],
            'credit_2026': credit_2026, 'closing': closing}


def _share_and_refund_of_2025(hausgeld, credit_2026, closing):
    # 1.000,00 of reserve share and 1.000,00 of it refunded in 2025 (nothing for the cover to take, 2025 credits the Hausgeld),
    # the refund reversed after the finalization: the bank has the share, which the statement never credited.
    return {'before': [(hausgeld, HV, 'IN', '2025-06-05', (2025, 6)), SHARE_OF_2025,
                       ('1000.00', RN, 'OUT', '2025-06-20', (2025, 6))],
            'after': [('reverse', 2)], 'credit_2025': hausgeld, 'credit_2026': credit_2026, 'closing': closing}


WALK = {
    **_matrix(),
    # Round 2 (a): Soll paid by Hausgeld, 1.000,00 of reserve share received 20.11.2025 and booked after the finalization,
    # which 2025 never saw: 2026 credits it and the reserve keeps none of it: 6.000,00 + 1.000,00 + 0,00 = 7.000,00.
    'share-of-november-booked-after-the-finalization': {
        'before': [('6000.00', HV, 'IN', '2025-06-05', (2025, 6))],
        'after': [('book', '1000.00', RN, 'IN', '2025-11-20', (2025, 11), False)],
        'credit_2025': '6000.00', 'credit_2026': '1000.00', 'closing': '0.00'},
    # Round 2 (b): 1.000,00 received 20.12.2025 for January 2026 and booked before the finalization: 2025 cannot count it
    # (its frozen ledger keeps it), 2026 credits it and the reserve gives it up: 6.000,00 + 1.000,00 + 0,00 = 7.000,00.
    'share-of-december-for-january': {
        'before': [('6000.00', HV, 'IN', '2025-06-05', (2025, 6)), ('1000.00', RN, 'IN', '2025-12-20', (2026, 1))],
        'after': [], 'credit_2025': '6000.00', 'credit_2026': '1000.00', 'closing': '0.00'},
    # The refund of 2025 reversed after the finalization returns money 2025 never credited. Soll paid: the share is above the
    # cap, 2026 credits 0,00 and the reserve keeps the 1.000,00: 6.000,00 + 0,00 + 1.000,00 = 7.000,00. Soll left unpaid by
    # 1.000,00: the take-back of the refund takes the parts the year froze of the pair (the refund covered nothing, so paid 0,00
    # and out 0,00: the pair nets) and does not cover the Soll again, as it did before the parts were frozen per entry (#1119): 2026
    # credits 0,00 and the reserve keeps the 1.000,00, 5.000,00 + 0,00 + 1.000,00 = the 6.000,00 of the bank. A correction of 2025
    # counts the share with the cover it has now.
    'refund-of-2025-reversed-after-the-finalization-soll-paid': _share_and_refund_of_2025('6000.00', '0.00', '1000.00'),
    'refund-of-2025-reversed-after-the-finalization-soll-unpaid': _share_and_refund_of_2025('5000.00', '0.00', '1000.00'),
    # With a planned reserve, by hand. Hausgeld 6.000,00: 2025 credits 6.000,00 + 600,00, the reversal takes the 600,00 back
    # (-600,00) and the reserve keeps the 545,45 of her Hausgeld: 6.600,00 - 600,00 + 545,45 - 545,45 = the 6.000,00 of the bank.
    # Hausgeld 6.600,00: the cover took nothing, 2026 credits 0,00 and the reserve keeps 600,00. New cash of hers in 2026 is
    # credited and leaves the reserve whatever the take-back nets against it: 400,00 -> -200,00, 1.000,00 -> +400,00, the
    # reserve keeps the same 545,45.
    'planned-reserve-hausgeld-6000-share-reversed': _with_a_planned_reserve('6000.00', [], '-600.00', '545.45', '545.45'),
    'planned-reserve-hausgeld-6600-share-reversed': _with_a_planned_reserve('6600.00', [], '0.00', '600.00', '600.00'),
    'planned-reserve-hausgeld-6000-share-reversed-share-of-400': _with_a_planned_reserve(
        '6000.00', CASH_OF_2026['share-of-400'], '-200.00', '545.45', '545.45'),
    'planned-reserve-hausgeld-6000-share-reversed-share-of-1000': _with_a_planned_reserve(
        '6000.00', CASH_OF_2026['share-of-1000'], '400.00', '545.45', '545.45'),
}


def _bank(walk):
    """What the bank received from her, net, by hand: a payment that was reversed is no money."""
    reversed_ = {event[1] for event in walk['after'] if event[0] == 'reverse'}
    payments = [payment for index, payment in enumerate(walk['before']) if index not in reversed_]
    payments += [event[1:6] for event in walk['after'] if event[0] == 'book' and not event[6]]
    return sum((Decimal(amount) if direction == 'IN' else -Decimal(amount) for amount, _, direction, _, _ in payments),
               Decimal('0.00'))


def _walk_rows(walk):
    """The rows of the repository for a walk: 2025 booked before the finalization, the rest after it."""
    rows = [_row(payment_type, amount, value_date, assigned, direction=direction)
            for amount, payment_type, direction, value_date, assigned in walk['before']]
    for event in walk['after']:
        if event[0] == 'reverse':
            rows.append(_storno(rows[event[1]], booked_at=AFTER))
            continue
        _, amount, payment_type, direction, value_date, assigned, at_once = event
        rows.append(_row(payment_type, amount, value_date, assigned, direction=direction, booked_at=AFTER))
        if at_once:
            rows.append(_storno(rows[-1], booked_at=AFTER))
    return rows


def _credit_of(rows, previous):
    """What the statement 2026 credits her (Hausgeld and reserve shares), as `_credit` does."""
    return _credit(rows, reserve_in_full=True, previous=previous)


def _frozen_year_2025(walk, rows):
    """The ledger 2025 froze for the walk: her payments by value date and the cover of the Soll left unpaid."""
    entries, kept = [], Decimal('0.00')
    for row in rows[:len(walk['before'])]:
        signed = row.amount if row.direction == 'IN' else -row.amount
        share = signed if row.payment_type == RN else Decimal('0.00')
        entries.append({'kind': 'CONTRIBUTION', 'date': row.value_date.isoformat(), 'amount': format(share, '.2f'),
                        'payment_id': str(row.id), 'owner_profile_id': str(OWNER)})
        kept += share
    covered = Decimal(walk['credit_2025']) - sum((row.amount for row in rows if row.payment_type == HV), Decimal('0.00'))
    if covered:
        entries.append({'kind': 'CONTRIBUTION', 'date': '2025-12-31', 'amount': format(-covered, '.2f'), 'owner_profile_id': str(OWNER),
                        'reason': COVER_REASON, 'correction': 'SPLIT_RESERVE'})
    return {'closing': format(kept - covered, '.2f'), 'entries': entries, 'soll': '6000.00'}


@pytest.mark.no_db
@pytest.mark.parametrize('case', [name for name, walk in WALK.items() if 'reserve' not in walk])
def test_the_statement_the_roster_and_the_ledger_read_the_same_credit_of_a_former_owners_reserve_shares(case):
    walk = WALK[case]
    rows = _walk_rows(walk)
    previous = _frozen(walk['credit_2025'], plan_soll='6000.00', rows=rows)
    credit = _credit_of(rows, previous)
    assert credit == Decimal(walk['credit_2026'])
    # The roster names her whenever the statement credits her something (the arguments are the ones the repository derives).
    assert has_payments_to_settle(rows, *YEAR_2026, previous, in_full=True) or not credit
    ledger, record = _ledger_of(rows, held=SELLER, previous=previous, year=_frozen_year_2025(walk, rows))
    assert record.paid(OWNER) == credit
    assert (ledger['contributions_total'], ledger['closing_balance']) == ('0.00', walk['closing'])
    assert Decimal(walk['credit_2025']) + credit + Decimal(ledger['closing_balance']) == _bank(walk)


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(WALK))
async def test_every_euro_a_former_owner_paid_is_credited_or_kept_by_the_reserve_once_whatever_becomes_of_her_reserve_shares(
        client_a_admin, seed_data, clock, case):
    api = client_a_admin
    clock(BEFORE)
    walk = WALK[case]
    w = await _single_unit_weg(api, seed_data, reserve=walk.get('reserve', '0.00'))
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    booked = [await _owner_payment(api, w, anna, amount, payment_type, value_date, direction=direction, assigned=assigned)
              for amount, payment_type, direction, value_date, assigned in walk['before']]
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    # What the statement of 2025 credits her, by hand; it is frozen as an engine that counted by the assigned month froze it.
    credit_2025 = _frozen_paid((await api.get(f'/api/weg-settlements/{run_2025}')).json(), anna)
    assert credit_2025 == Decimal(walk['credit_2025'])
    freeze_as_assigned_month_engine(run_2025, {anna: walk['credit_2025']})
    clock(AFTER)
    for event in walk['after']:
        if event[0] == 'reverse':
            response = await api.post(f'/api/payments/{booked[event[1]]}/reverse', json={'note': 'Synthetic: reversed after the finalization'})
            assert response.status_code == 201, response.text
            continue
        _, amount, payment_type, direction, value_date, assigned, at_once = event
        await _owner_payment(api, w, anna, amount, payment_type, value_date, direction=direction, assigned=assigned, reverse=at_once)
    run_2026 = await _next_statement_run(api, w)
    statement = await _compute_statement(api, run_2026)
    credit_2026 = Decimal(statement[anna]['paid']) if anna in statement else Decimal('0.00')
    assert credit_2026 == Decimal(walk['credit_2026'])
    assert anna in statement or not credit_2026, 'a payer the statement credits is on its roster'
    assert Decimal((await _derived(api, run_2026)).get(anna, '0.00')) == credit_2026
    ledger = await _ledger(api, run_2026)
    # The reserve of her money: nothing of what she is credited stays in it. The credits and the reserve are what the bank
    # received, but for the reserve share of the Hausgeld that a planned reserve adds to both.
    assert (ledger['contributions_total'], ledger['closing_balance']) == ('0.00', walk['closing'])
    assert credit_2025 + credit_2026 + Decimal(ledger['closing_balance']) - Decimal(walk.get('reserve_part', '0.00')) == _bank(walk)
    assert bernd in statement


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_former_owner_whose_share_was_reversed_is_credited_the_share_she_pays_again_in_the_next_year(client_a_admin, seed_data, clock):
    # Soll 6.000,00 paid as Hausgeld; her share of 1.000,00 of 10.06.2025 was booked before 2025 was finalized (m4.11.0) and
    # is reversed after it; she pays a new share of 1.000,00 on 15.01.2026. By hand: the cover of 2025 took nothing of the
    # share, so nothing is taken back: 2026 credits +1.000,00 and the reserve closes at 0,00 (the old share is gone with its
    # Storno): 6.000,00 + 1.000,00 + 0,00 = the 7.000,00 of the bank.
    api = client_a_admin
    clock(BEFORE)
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    bernd = await _sell_unit(api, w['unit'], '2025-06-30', '2025-07-01')
    await _owner_payment(api, w, anna, '6000.00', HV, '2025-06-05', assigned=(2025, 6))
    share = await _owner_payment(api, w, anna, '1000.00', RN, '2025-06-10', assigned=(2025, 6))
    run_2025 = await _draft_run(api, w, w['plan'], 2025)
    clock(FINALIZED)
    with legacy_engine():
        await _finalize_statement(api, run_2025)
    freeze_as_assigned_month_engine(run_2025, {anna: '6000.00'})
    clock(AFTER)
    assert (await api.post(f'/api/payments/{share}/reverse', json={'note': 'Synthetic: reversed after the finalization'})).status_code == 201
    await _owner_payment(api, w, anna, '1000.00', RN, '2026-01-15', assigned=(2026, 1))
    run_2026 = await _next_statement_run(api, w)
    assert await _roster(api, run_2026) == sorted([anna, bernd])
    assert await _derived(api, run_2026) == {anna: '1000.00', bernd: '0.00'}
    statement = await _compute_statement(api, run_2026)
    assert _figures(statement, anna) == ('0.00', '1000.00', '-1000.00')
    ledger = await _ledger(api, run_2026)
    assert (ledger['opening_balance'], ledger['contributions_total'], ledger['closing_balance']) == ('1000.00', '0.00', '0.00')
    assert Decimal('6000.00') + Decimal('1000.00') + Decimal(ledger['closing_balance']) == Decimal('7000.00')


# Hausgeld 5.000,00 of the Soll 6.000,00: the cover of 2025 took the whole share (credited 6.000,00, nothing kept), the share
# is reversed after the finalization (2026 takes back 1.000,00), and she pays again in 2026. The bank has 5.000,00 plus the new
# cash; her own cash of 2026 leaves the reserve whatever the take-back nets against it, so the reserve closes at 0,00.
NEW_CASH_AFTER_A_TAKE_BACK = {
    # 400,00 of new share: credit -1.000,00 + 400,00 = -600,00; 6.000,00 - 600,00 + 0,00 = the 5.400,00 of the bank.
    'share-of-400': ('400.00', '-600.00'),
    # The share booked again as 1.000,00: credit -1.000,00 + 1.000,00 = 0,00; 6.000,00 + 0,00 + 0,00 = the 6.000,00 of the bank.
    'share-booked-again': ('1000.00', '0.00'),
}


@pytest.mark.no_db
@pytest.mark.parametrize('case', list(NEW_CASH_AFTER_A_TAKE_BACK))
def test_the_own_cash_of_a_former_owner_leaves_the_reserve_whatever_a_take_back_nets_against_it(case):
    amount, credit = NEW_CASH_AFTER_A_TAKE_BACK[case]
    walk = {'before': [('5000.00', HV, 'IN', '2025-06-05', (2025, 6)), SHARE_OF_2025],
            'after': [('reverse', 1), ('book', amount, RN, 'IN', '2026-01-15', (2026, 1), False)], 'credit_2025': '6000.00'}
    rows = _walk_rows(walk)
    previous = _frozen('6000.00', plan_soll='6000.00', rows=rows)
    assert _credit_of(rows, previous) == Decimal(credit)
    ledger, record = _ledger_of(rows, held=SELLER, previous=previous, year=_frozen_year_2025(walk, rows))
    assert record.paid(OWNER) == Decimal(credit)
    # Her new cash and the credit it carries leave the reserve by her split row; the Storno of the old share takes its cash out
    # and gives back what the cover of 2025 took out of it: the reserve of 2026 closes at 0,00 as it opened.
    assert _of_owner(ledger) == sorted([
        ('CONTRIBUTION', amount, 'payment'), ('CONTRIBUTION', f'-{amount}', FORMER_OWNER_REASON),
        ('LATE_CASH', '-1000.00', 'payment'), ('LATE_CASH', '1000.00', TAKEN_BACK_REASON)])
    assert (ledger['opening_balance'], ledger['contributions_total'], ledger['closing_balance']) == ('0.00', '0.00', '0.00')
