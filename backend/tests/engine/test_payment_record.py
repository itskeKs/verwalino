"""The payment record of a WEG statement (#1062, engine m4.18.0): which payments and Stornos a statement counted.

Every expected figure is worked out by hand from the counting rule of the statement (a payment counts in the year of
its value date, #904; after a year counted by the assigned month the transition of #907 leaves out what that year
credited and catches up what it could not count; a separately paid reserve share covers only the Soll the Hausgeld left
unpaid, or counts in full for a payer without a unit, #917) and from the bank statement, never from the code. The
record decides no amount of its own: its sums are the figures the statement already showed.
"""
from __future__ import annotations

import random
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.engine.payment_record import (
    CARRIED, NETTED, RECEIVED, ROUNDING, TAKEN_BACK, build_payment_record, reproduce_record, unreproduced_fields,
)
from app.engine.payment_transition import net_received_in_period
from app.engine.reserve_ledger import covered_reserve
from app.repositories.weg_payment_year_repo import PreviousStatement
from tests.test_weg_payment_transition import (
    AFTER, BASES, BEFORE, FINALIZED, HV, LEVY, OWNER, RN, Y, YEAR_2026, _random_payments, _row, _storno,
)

pytestmark = pytest.mark.no_db

D = Decimal
SOLL = {OWNER: D('12000.00')}
HOLDS = {OWNER: True}          # the owner holds a unit in the period
NO_UNIT = {OWNER: False}       # owned one at another time, holds none in the period (#917)


def _record(rows, *, previous=None, plan_soll=None, unit_owners=HOLDS, period=YEAR_2026):
    return build_payment_record(rows, *period, statements=[] if previous is None else [previous], previous=previous,
                                plan_soll=plan_soll or {}, unit_owners=unit_owners)


def _shape(record):
    """(role, type, cash, paid, levy) of the entries, as strings, in the order the record keeps them."""
    return [(e.role, e.type, str(e.cash), str(e.paid), str(e.levy)) for e in record.entries]


def _by_movement(record, row):
    return [e for e in record.entries if e.movement_id == row.id]


# --- the plain year: value date, Hausgeld, levy, sign ---------------------------------------------------------------
def test_a_payment_of_the_period_is_one_received_entry_whose_cash_is_the_whole_payment():
    hausgeld, levy = _row(HV, '600.00', '2026-03-05', (2026, 3)), _row(LEVY, '800.00', '2026-04-01', (2026, 4))
    record = _record([hausgeld, levy])
    assert _shape(record) == [(RECEIVED, HV, '600.00', '600.00', '0.00'), (RECEIVED, LEVY, '800.00', '0.00', '800.00')]
    assert [e.movement_id for e in record.entries] == [hausgeld.id, levy.id]
    assert (record.paid(OWNER), record.levy(OWNER), record.payers) == (D('600.00'), D('800.00'), {OWNER})


def test_a_payment_outside_the_period_and_a_draft_are_no_entries():
    rows = [_row(HV, '600.00', '2025-12-31', (2025, 12)), _row(HV, '600.00', '2027-01-01', (2027, 1)),
            _row(HV, '600.00', '2026-05-01', (2026, 5), status='draft')]
    assert _record(rows).entries == ()


def test_the_year_boundary_is_the_value_date_not_the_assigned_month():
    rows = [_row(HV, '600.00', '2026-01-01', (2025, 12)), _row(HV, '700.00', '2026-12-31', (2027, 1))]
    assert [e.cash for e in _record(rows).entries] == [D('600.00'), D('700.00')]


def test_an_owner_without_movements_has_no_entries_not_zero_entries():
    record = _record([_row(HV, '600.00', '2025-06-01', (2025, 6))])
    assert (record.entries, record.payers, record.paid(OWNER), record.levy(OWNER)) == ((), frozenset(), D('0.00'), D('0.00'))
    assert _record([]).payload() == []


@pytest.mark.parametrize('payment_type,paid,levy', [(HV, '-200.00', '0.00'), (LEVY, '0.00', '-200.00')])
def test_a_refund_booked_as_an_out_payment_is_a_negative_received_entry(payment_type, paid, levy):
    refund = _row(payment_type, '200.00', '2026-02-10', (2026, 2), direction='OUT')
    record = _record([_row(payment_type, '600.00', '2026-01-05', (2026, 1)), refund])
    assert [(e.role, str(e.cash)) for e in _by_movement(record, refund)] == [(RECEIVED, '-200.00')]
    assert (record.paid(OWNER), record.levy(OWNER)) == (D(paid) + (D('600.00') if payment_type == HV else 0),
                                                        D(levy) + (D('600.00') if payment_type == LEVY else 0))


# --- pairs ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('storno_booked', [BEFORE, AFTER, AFTER.replace(year=2027)])
def test_a_payment_and_its_storno_net_whenever_the_storno_was_booked_and_are_no_payer(storno_booked):
    # Today's counting, unchanged: a payment reversed at any time is no payment of its period. Both rows are `netted`.
    original = _row(HV, '600.00', '2026-12-20', (2026, 12))
    storno = _storno(original, booked_at=storno_booked)
    record = _record([original, storno])
    assert _shape(record) == [(NETTED, HV, '600.00', '600.00', '0.00'), (NETTED, HV, '-600.00', '-600.00', '0.00')]
    assert [e.movement_id for e in record.entries] == [original.id, storno.id]
    assert (record.paid(OWNER), record.payers) == (D('0.00'), frozenset())


def test_a_pair_of_an_out_payment_nets_with_the_opposite_sign():
    original = _row(HV, '200.00', '2026-02-10', (2026, 2), direction='OUT')
    record = _record([original, _storno(original, booked_at=AFTER)])
    assert [str(e.cash) for e in record.entries] == ['-200.00', '200.00']
    assert {e.role for e in record.entries} == {NETTED}


def test_a_chain_payment_storno_replacement_counts_the_replacement_once():
    first = _row(HV, '600.00', '2026-02-05', (2026, 2))
    storno = _storno(first, booked_at=BEFORE)
    replacement = _row(HV, '600.00', '2026-02-06', (2026, 2))
    record = _record([first, storno, replacement])
    assert [(e.movement_id, e.role) for e in record.entries] == [
        (first.id, NETTED), (storno.id, NETTED), (replacement.id, RECEIVED)]
    assert (record.paid(OWNER), record.payers) == (D('600.00'), {OWNER})


def test_a_netted_reserve_share_stays_outside_the_cover():
    original = _row(RN, '500.00', '2026-02-05', (2026, 2))
    record = _record([original, _storno(original, booked_at=AFTER), _row(HV, '11000.00', '2026-06-01', (2026, 6))],
                     plan_soll=SOLL)
    assert [(e.role, e.type, str(e.paid)) for e in record.entries if e.type == RN] == [
        (NETTED, RN, '0.00'), (NETTED, RN, '0.00')]
    assert record.paid(OWNER) == D('11000.00')


# --- the cover of a separately paid reserve share --------------------------------------------------------------------
def test_a_partly_covered_share_is_distributed_over_the_positive_shares_in_order_each_at_most_its_cash():
    # Hausgeld 11.500 against a Soll of 12.000: 500 of the Soll is left, the shares make 1.000, the cover is 500. The
    # earlier share (value date 10.03.) takes it, the later one (10.09.) is left in the reserve.
    later = _row(RN, '400.00', '2026-09-10', (2026, 9))
    earlier = _row(RN, '600.00', '2026-03-10', (2026, 3))
    record = _record([later, _row(HV, '11500.00', '2026-02-01', (2026, 2)), earlier], plan_soll=SOLL)
    shares = [(e.movement_id, str(e.cash), str(e.paid)) for e in record.entries if e.type == RN]
    assert shares == [(earlier.id, '600.00', '500.00'), (later.id, '400.00', '0.00')]
    assert record.paid(OWNER) == D('11500.00') + covered_reserve(D('11500.00'), D('1000.00'), D('12000.00')) == D('12000.00')


def test_the_cover_goes_to_the_shares_in_value_date_booking_and_id_order_whatever_the_order_given():
    day = '2026-03-10'
    first = _row(RN, '300.00', day, (2026, 3), booked_at=BEFORE)
    second = _row(RN, '300.00', day, (2026, 3), booked_at=AFTER)
    for rows in ([first, second], [second, first]):
        record = _record(rows + [_row(HV, '11800.00', '2026-02-01', (2026, 2))], plan_soll=SOLL)
        assert [(e.movement_id, str(e.paid)) for e in record.entries if e.type == RN] == [
            (first.id, '200.00'), (second.id, '0.00')]


def test_a_share_without_a_soll_or_beyond_it_is_cash_in_the_reserve_not_paid():
    share = _row(RN, '1000.00', '2026-03-10', (2026, 3))
    assert _record([share]).paid(OWNER) == D('0.00')                       # no Soll: never credited
    assert _record([share], plan_soll={OWNER: D('0.00')}).paid(OWNER) == D('0.00')
    met = _record([share, _row(HV, '12000.00', '2026-02-01', (2026, 2))], plan_soll=SOLL)
    assert (met.paid(OWNER), [str(e.paid) for e in met.entries if e.type == RN]) == (D('12000.00'), ['0.00'])


def test_a_payer_without_a_unit_is_credited_in_full_with_the_sign_of_each_share():
    # #917: no Soll to cap by, so every share counts in full and each entry's paid is its cash.
    rows = [_row(RN, '400.00', '2026-01-15', (2026, 1)), _row(RN, '100.00', '2026-02-10', (2026, 2), direction='OUT')]
    record = _record(rows, unit_owners=NO_UNIT)
    assert [(str(e.cash), str(e.paid)) for e in record.entries] == [('400.00', '400.00'), ('-100.00', '-100.00')]
    assert record.paid(OWNER) == D('300.00')
    # A person who never owned a unit is capped and credited nothing; one who holds a unit keeps the cap.
    assert _record(rows, unit_owners={}).paid(OWNER) == D('0.00')
    assert _record(rows, unit_owners=HOLDS, plan_soll={OWNER: D('0.00')}).paid(OWNER) == D('0.00')


# --- the transition after a year counted by the assigned month (#907) ------------------------------------------------
def test_a_payment_received_in_the_finalized_year_for_a_later_month_is_a_carried_entry():
    # Paid 28.12.2025 for January 2026: Y credited nothing of it, the statement catches up all 600,00.
    carried = _row(HV, '600.00', '2025-12-28', (2026, 1))
    record = _record([carried], previous=Y)
    assert [(e.role, e.movement_id, str(e.cash), str(e.paid)) for e in record.entries] == [
        (CARRIED, carried.id, '600.00', '600.00')]
    assert record.payers == {OWNER}


def test_a_payment_booked_after_the_finalization_is_carried_whole_whatever_month_it_is_assigned_to():
    late = _row(HV, '600.00', '2025-11-20', (2025, 11), booked_at=AFTER)
    assert [(e.role, str(e.cash)) for e in _record([late], previous=Y).entries] == [(CARRIED, '600.00')]
    # Received in the year itself it is simply received, the year before never saw it.
    january = _row(HV, '600.00', '2026-01-05', (2025, 12), booked_at=AFTER)
    assert [(e.role, str(e.cash)) for e in _record([january], previous=Y).entries] == [(RECEIVED, '600.00')]


def test_what_the_finalized_year_credited_of_a_payment_received_in_the_period_is_left_out_so_nothing_is_stored():
    december = _row(HV, '600.00', '2026-01-05', (2025, 12))     # Y credited all 600,00 of it
    record = _record([december], previous=Y)
    assert (record.entries, record.payers, record.paid(OWNER)) == ((), frozenset(), D('0.00'))
    # Part of it: 1.200 for the whole year 2025 paid in February 2026: Y credited all, nothing is left.
    year = _row(HV, '1200.00', '2026-02-01', (2025, None))
    assert _record([year], previous=Y).entries == ()
    # Half credited: a payment of 1.200 for 2026 paid in February 2026 is received here in full, Y credited none of it.
    other = _row(HV, '1200.00', '2026-02-01', (2026, None))
    assert [str(e.cash) for e in _record([other], previous=Y).entries] == ['1200.00']


def test_a_credit_the_finalized_year_gave_to_a_payment_reversed_after_its_finalization_is_a_taken_back_entry():
    original = _row(HV, '600.00', '2025-11-20', (2025, 11))     # Y credited 600,00
    storno = _storno(original, booked_at=AFTER)
    record = _record([original, storno], previous=Y)
    assert [(e.role, e.movement_id, str(e.cash), str(e.paid)) for e in record.entries] == [
        (TAKEN_BACK, storno.id, '-600.00', '-600.00')]
    assert (record.paid(OWNER), record.payers) == (D('-600.00'), {OWNER})


def test_only_what_the_finalized_year_credited_of_a_reversed_payment_is_taken_back():
    # Paid in November 2025 for January 2026: Y credited nothing of it, so the Storno takes nothing back. The payment
    # was booked after the year end of its value date and lands here as a late booking (#1002), its Storno with it: a
    # pair of this statement, `netted`, that no figure shows.
    original = _row(HV, '600.00', '2025-11-20', (2026, 1))
    pair = _record([original, _storno(original, booked_at=AFTER)], previous=Y)
    assert [(e.role, str(e.cash)) for e in pair.entries] == [(NETTED, '600.00'), (NETTED, '-600.00')]
    assert (pair.paid(OWNER), pair.payers) == (D('0.00'), frozenset())
    # A refund (OUT) of 100,00 that Y credited (-100,00) and that was reversed afterwards: +100,00 comes back.
    refund = _row(HV, '100.00', '2025-12-10', (2025, 12), direction='OUT')
    record = _record([refund, _storno(refund, booked_at=AFTER)], previous=Y)
    assert [(e.role, str(e.cash)) for e in record.entries] == [(TAKEN_BACK, '100.00')]


def test_a_payment_reversed_before_the_finalization_was_never_credited_and_stays_with_its_own_year():
    early = _row(HV, '600.00', '2025-11-20', (2025, 11))
    storno = _storno(early, booked_at=BEFORE)
    assert _record([early, storno], previous=Y).entries == ()
    # Received in the new year and reversed before the finalization: a pair of this statement, `netted`.
    new = _row(HV, '600.00', '2026-03-05', (2026, 3))
    assert {e.role for e in _record([new, _storno(new, booked_at=BEFORE)], previous=Y).entries} == {NETTED}


def test_a_month_cut_by_the_year_end_leaves_one_rounding_entry_per_owner_and_type():
    # Y = 15.03.2025 to 14.03.2026 cuts March 2026 after 14 of 31 days. Two payments of 100,01 for March 2026 make one
    # bucket of 200,02; Y credited 14/31 of it rounded once, 90,33. Each payment alone is credited 45,16, so 0,01 is
    # left: P credits 109,69 = 2 x 54,85 - 0,01.
    cut_y = PreviousStatement(date(2025, 3, 15), date(2026, 3, 14), FINALIZED, 'm4.11.0')
    cut_p = (date(2026, 3, 15), date(2027, 3, 14))
    one, two = (_row(HV, '100.01', day, (2026, 3)) for day in ('2026-03-05', '2026-03-06'))
    record = _record([one, two], previous=cut_y, period=cut_p)
    assert [(e.role, e.movement_id, str(e.cash)) for e in record.entries] == [
        (CARRIED, one.id, '54.85'), (CARRIED, two.id, '54.85'), (ROUNDING, None, '-0.01')]
    assert record.paid(OWNER) == D('109.69')
    assert _record([one, two], previous=cut_y, period=cut_p).payload() == record.payload()


def test_a_payer_credited_in_full_takes_back_what_the_cover_of_the_finalized_year_took_of_a_reversed_share():
    # Y froze Hausgeld 5.500 and a Soll of 6.000 for her: of a share of 1.000 its cover credited 500. Reversed after the
    # finalization, 500 is taken back, not 1.000 (the marginal cover), and she is credited in full with her sign.
    from app.engine.payment_placement import Ledger

    previous = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0',
                                 paid={OWNER: D('6000.00')}, plan_soll={OWNER: D('6000.00')},
                                 ledger=Ledger(split={OWNER: D('500.00')}))      # its ledger booked the 500,00 that left the reserve
    hausgeld = _row(HV, '5500.00', '2025-06-01', (2025, 6))
    share = _row(RN, '1000.00', '2025-11-20', (2025, 11))
    rows = [hausgeld, share, _storno(share, booked_at=AFTER)]
    record = _record(rows, previous=previous, unit_owners=NO_UNIT)
    # Y held the whole share of 1.000 as cash and the Storno takes all of it back (#1118); what comes off the paid figure of
    # the payer is what Y credited of it, and what left the reserve for it (#1119, the parts of Y read as its ledger booked them).
    assert [(e.role, e.type, str(e.cash), str(e.paid), str(e.out)) for e in record.entries] == [
        (TAKEN_BACK, RN, '-1000.00', '-500.00', '-500.00')]
    assert record.paid(OWNER) == D('-500.00')
    assert unreproduced_fields(OWNER, rows, previous) == []


def test_a_payer_credited_in_full_whose_share_the_cover_never_credited_stays_on_the_statement_with_no_entry():
    # Y froze Hausgeld 6.000 against a Soll of 6.000: its cover credited nothing of the share. Its cash of 1.000 is taken
    # back, its paid part is 0,00, and she is named on the statement all the same (the roster of today).
    previous = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0',
                                 paid={OWNER: D('6000.00')}, plan_soll={OWNER: D('6000.00')})
    hausgeld = _row(HV, '6000.00', '2025-06-01', (2025, 6))
    share = _row(RN, '1000.00', '2025-11-20', (2025, 11))
    record = _record([hausgeld, share, _storno(share, booked_at=AFTER)], previous=previous, unit_owners=NO_UNIT)
    assert [(e.role, str(e.cash), str(e.paid)) for e in record.entries] == [(TAKEN_BACK, '-1000.00', '0.00')]
    assert (record.paid(OWNER), record.payers) == (D('0.00'), {OWNER})
    # A payer with a unit is capped and read by the assigned month: the reversed credit of 1.000 names her as well.
    assert _record([hausgeld, share, _storno(share, booked_at=AFTER)], previous=previous).payers == {OWNER}


def test_an_owner_the_finalized_year_did_not_list_had_nothing_credited_and_nothing_is_left_out():
    previous = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0', paid={})
    december = _row(HV, '600.00', '2026-01-05', (2025, 12))
    assert [(e.role, str(e.cash)) for e in _record([december], previous=previous).entries] == [(RECEIVED, '600.00')]


def test_a_finalized_year_that_cannot_be_reproduced_is_named_per_owner_and_field():
    off = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0', paid={OWNER: D('500.00')},
                            plan_soll={OWNER: D('12000.00')}, levy_paid={OWNER: D('0.00')})
    december = _row(HV, '600.00', '2026-01-05', (2025, 12))
    assert unreproduced_fields(OWNER, [december], off) == [(OWNER, 'paid_advances')]
    fine = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0', paid={OWNER: D('600.00')},
                             plan_soll={OWNER: D('12000.00')})
    assert unreproduced_fields(OWNER, [december], fine) == []
    levy = _row(LEVY, '800.00', '2026-01-15', (2025, 12))
    nothing = PreviousStatement(Y.period_start, Y.period_end, FINALIZED, 'm4.11.0', paid={OWNER: D('0.00')})
    assert unreproduced_fields(OWNER, [levy], nothing) == [(OWNER, 'levy_paid')]
    # Payments that do not exist: the year froze 600,00 of Hausgeld for an owner with no rows at all.
    assert unreproduced_fields(OWNER, [], off) == [(OWNER, 'paid_advances')]


# --- other owners, determinism, payload -------------------------------------------------------------------------------
def test_a_second_owner_does_not_leak_into_the_record_of_the_first():
    other = uuid.UUID(int=8)
    mine = _row(HV, '600.00', '2026-03-05', (2026, 3))
    theirs = _row(HV, '900.00', '2026-03-05', (2026, 3))
    theirs.owner_profile_id = other
    record = _record([theirs, mine], unit_owners={OWNER: True, other: True})
    assert [(e.owner_profile_id, e.movement_id) for e in record.entries] == sorted(
        [(OWNER, mine.id), (other, theirs.id)], key=lambda item: str(item[0]))
    assert (record.paid(OWNER), record.paid(other), record.payers) == (D('600.00'), D('900.00'), {OWNER, other})


def test_the_record_is_the_same_whatever_the_order_of_the_rows_and_serializes_to_strings():
    rows = _random_payments(Y, YEAR_2026, HV, 3) + _random_payments(Y, YEAR_2026, RN, 4)
    shuffled = list(rows)
    random.Random(1).shuffle(shuffled)
    first, second = _record(rows, previous=Y, plan_soll=SOLL), _record(shuffled, previous=Y, plan_soll=SOLL)
    assert first.payload() == second.payload() and first.entries
    for entry in first.payload():
        assert set(entry) == {'owner_profile_id', 'movement_id', 'type', 'role', 'cash', 'paid', 'levy', 'out'}
        assert all(isinstance(v, str) or v is None for v in entry.values())
        assert entry['cash'] == format(D(entry['cash']), '.2f')


# --- the record's sums are today's figures (the differential against the arithmetic it replaces) ------------------------
def _today(rows, previous, period, plan_soll, in_full):
    """The paid Hausgeld and levy of one owner as the derivation the record replaced computed them (#907, #917)."""
    listed = previous is None or previous.lists(OWNER)
    soll_prev = None if previous is None else previous.soll_of(OWNER)
    hausgeld = net_received_in_period(rows, HV, *period, previous, listed=listed)
    reserve = net_received_in_period(rows, RN, *period, previous, listed=listed, credited_in_full=in_full,
                                     cover_soll=soll_prev)
    levy = net_received_in_period(rows, LEVY, *period, previous, listed=listed)
    if in_full:
        return hausgeld + reserve, levy
    return (hausgeld if plan_soll is None else hausgeld + covered_reserve(hausgeld, reserve, plan_soll)), levy


def _frozen_by_the_rule(year, rows):
    """The year before as an assigned-month engine froze it over these payments: the figures its own rule gives.

    Its ledger booked the split that the split rule gives over what it holds (the one a reader needs to read its parts, #1119:
    what these tests look at are the paid figures, the readability of an assigned-month year is the guard rows' business)."""
    from dataclasses import replace

    from app.engine.payment_placement import Ledger, Placement
    from app.engine.payment_transition import credited_before

    hausgeld, reserve = credited_before(rows, HV, year), credited_before(rows, RN, year)
    statement = PreviousStatement(year.period_start, year.period_end, FINALIZED, 'm4.11.0',
                                  paid={OWNER: hausgeld + covered_reserve(hausgeld, reserve, D('6000.00'))},
                                  plan_soll={OWNER: D('6000.00')}, levy_paid={OWNER: credited_before(rows, LEVY, year)})
    reader = Placement(rows, [statement], (year.period_start, year.period_end), None, reproduce=reproduce_record,
                       unreproduced=unreproduced_fields)
    rule = reader._split_rule(statement, OWNER, [(*item, None) for item in reader._derived(statement)])
    return replace(statement, ledger=Ledger(split={OWNER: sum(rule[1].values(), D('0.00'))}))


def _roster_today(rows, previous, period, in_full):
    """Whether the roster of a statement named the owner as a payer before the record: after a year counted by the
    assigned month by what her payments net to (`has_payments_to_settle`), otherwise because one of them counts."""
    if previous is None:
        return any(p.status == 'booked' and p.reversed_by_id is None and p.reverses_id is None
                   and period[0] <= p.value_date <= period[1] for p in rows)

    def net(payment_type, full):
        return net_received_in_period(rows, payment_type, *period, previous, listed=previous.lists(OWNER),
                                      credited_in_full=full, cover_soll=previous.soll_of(OWNER))

    return any(net(t, in_full) != 0 for t in (HV, RN, LEVY)) or (in_full and net(RN, False) != 0)


@pytest.mark.parametrize('base', list(BASES))
@pytest.mark.parametrize('with_previous', [False, True])
@pytest.mark.parametrize('mode', ['holds-with-soll', 'holds-without-soll', 'in-full'])
def test_the_sums_of_the_record_are_the_figures_the_derivation_gave_over_random_payments(mode, with_previous, base):
    year, period = BASES[base]
    soll = {'holds-with-soll': D('6000.00'), 'holds-without-soll': None, 'in-full': None}[mode]
    unit_owners = NO_UNIT if mode == 'in-full' else HOLDS
    for seed in range(40):
        rows = [row for payment_type in (HV, RN, LEVY) for row in _random_payments(year, period, payment_type, seed)]
        everything = rows
        if mode == 'in-full':
            # The paid part of a reserve share of a payer credited in full that a year counted by the assigned month
            # partly credited and that was reversed afterwards is frozen per entry with the parts (#1119); the cash is
            # the one the placement gives. Here the shares that were reversed are left out of the comparison.
            reversed_shares = {r.id for r in rows if r.payment_type == RN and r.reversed_by_id is not None}
            rows = [r for r in rows if r.payment_type != RN or (r.id not in reversed_shares and r.reverses_id not in reversed_shares)]
        previous = _frozen_by_the_rule(year, everything) if with_previous else None
        # The arithmetic of the engines the placement reads older statements by gives today's figures over every payment.
        legacy = reproduce_record(everything, *period, previous=previous, plan_soll={} if soll is None else {OWNER: soll},
                                  unit_owners=unit_owners)
        assert (legacy.paid(OWNER), legacy.levy(OWNER)) == _today(everything, previous, period, soll, mode == 'in-full'), (mode, seed)
        if with_previous:
            previous = _frozen_by_the_rule(year, rows)
        record = build_payment_record(rows, *period, statements=[] if previous is None else [previous], previous=previous,
                                      plan_soll={} if soll is None else {OWNER: soll}, unit_owners=unit_owners)
        paid, levy = _today(rows, previous, period, soll, mode == 'in-full')
        assert (record.paid(OWNER), record.levy(OWNER)) == (paid, levy), (mode, seed)
        rounding = [e for e in record.entries if e.role == ROUNDING]
        # Each payment of a bucket loses at most half a cent when it is rounded on its own instead of once with the rest.
        assert all(abs(e.cash) <= D('0.005') * sum(1 for r in rows if r.payment_type == e.type) for e in rounding), (mode, seed)
        assert len({(e.owner_profile_id, e.type) for e in rounding}) == len(rounding)
        assert (OWNER in record.payers) == _roster_today(rows, previous, period, mode == 'in-full'), (mode, seed)
