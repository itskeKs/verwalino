"""Which statement counts a movement, by its engine's rule and the booking time, with no amount (#1118, ADR 0018).

Every expected value is worked out by hand from the rule of the engine that froze the statement: m4.18.0 and later by their
record, m4.12.0 to m4.17.x by the value date (a transition year after a year counted by the assigned month leaves out what
that year counted and adds what it left out, and only where its payload holds `inputs.payment_transition`), m4.4.0 to m4.11.x
and before by the assigned month (a root before m4.10.0 has no levy block and closes the Sonderzahlungen of its period).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.engine.payment_placement import R1, R6, R7, RecordRefusal, Statement
from app.engine.payment_record import (
    CARRIED, KEPT, RECEIVED, ROUNDING, TAKEN_BACK, RecordEntry, build_payment_record, exactly_once, reproduce_record,
    unreproduced_fields,
)
from app.engine.payment_refusals import refusal_detail
from app.engine.payment_placement import Placement

pytestmark = pytest.mark.no_db

D = Decimal
OWNER = uuid.UUID(int=7)
HV, RN, LEVY = "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG"
Y25, Y26 = (date(2025, 1, 1), date(2025, 12, 31)), (date(2026, 1, 1), date(2026, 12, 31))
Y27 = (date(2027, 1, 1), date(2027, 12, 31))


def when(text: str) -> datetime:
    return datetime.fromisoformat(text if "T" in text else text + "T12:00").replace(tzinfo=timezone.utc)


def pay(value_date, booked, *, kind=HV, amount="600.00", assigned=None, direction="IN"):
    year, month = assigned if assigned else (None, None)
    return SimpleNamespace(
        id=uuid.uuid4(), owner_profile_id=OWNER, payment_type=kind, direction=direction, amount=D(amount), period_year=year,
        period_month=month, value_date=date.fromisoformat(value_date), status="booked", booked_at=when(booked),
        reversed_by_id=None, reverses_id=None)


def statement(period, finalized, version, *, entries=None, transition=None, paid=None, plan=None):
    entries = None if entries is None else tuple(RecordEntry(OWNER, movement.id, movement.payment_type, RECEIVED, D("600.00"))
                                                 for movement in entries)
    return Statement(period[0], period[1], when(finalized), version, paid=paid, plan_soll=plan, id=uuid.uuid4(),
                     chain=uuid.uuid4(), entries=entries, transition=transition)


def placement(*statements, rows=(), period=Y26):
    return Placement(list(rows), statements, period, None, reproduce=reproduce_record, unreproduced=unreproduced_fields)


# ---------------------------------------------------------------------------------------------------- m4.18.0 and later
@pytest.mark.parametrize("version", ["m4.18.0", "m4.19.0"])
def test_a_statement_with_a_record_counts_exactly_what_its_record_holds(version):
    held, other = pay("2025-03-10", "2025-03-10"), pay("2025-04-10", "2025-04-10")
    x = statement(Y25, "2026-01-20", version, entries=[held])
    p = placement(x)
    assert p.counts(x, held) and not p.counts(x, other)          # booked before its finalization and dated in its period, yet not held


# ---------------------------------------------------------------------------------------------- m4.12.0 to m4.17.x
def test_a_value_date_statement_counts_what_was_booked_before_its_finalization_and_dated_in_its_period():
    x = statement(Y25, "2026-01-20", "m4.17.0")
    p = placement(x)
    assert p.counts(x, pay("2025-12-31", "2026-01-10"))
    assert not p.counts(x, pay("2025-12-31", "2026-01-21"))       # booked after: it never saw it
    assert not p.counts(x, pay("2026-01-01", "2026-01-10"))       # dated in the next year
    assert not p.counts(x, pay("2024-12-31", "2025-01-10"))


def test_a_transition_year_leaves_out_what_the_assigned_month_year_counted_and_adds_what_it_left_out():
    am = statement(Y25, "2026-01-20", "m4.10.0")
    transition = statement(Y26, "2026-12-20", "m4.17.0", transition=Y25)
    p = placement(am, transition)
    december_in_january = pay("2026-01-05", "2025-12-30", assigned=(2025, 12))     # the year before counted it
    january_in_december = pay("2025-12-28", "2025-12-28", assigned=(2026, 1))      # the year before left it out: carried
    late = pay("2025-11-20", "2026-03-01", assigned=(2025, 11))                    # booked after its finalization
    plain = pay("2026-03-05", "2026-03-05", assigned=(2026, 3))
    assert p.counts(am, december_in_january) and not p.counts(transition, december_in_january)
    assert not p.counts(am, january_in_december) and p.counts(transition, january_in_december)
    assert p.counts(transition, late) and not p.counts(am, late)
    assert p.counts(transition, plain)


def test_a_transition_year_carries_a_levy_payment_of_the_year_before_also_after_a_year_without_levy_block():
    # `payment_transition.net_received_in_period` gates only what is left out on the levy block, never what is caught up.
    am = statement(Y25, "2026-01-20", "m4.4.0")
    transition = statement(Y26, "2026-12-20", "m4.17.0", transition=Y25)
    late_levy = pay("2025-11-20", "2026-03-01", kind=LEVY, assigned=(2025, 11))
    p = placement(am, transition)
    assert p.counts(transition, late_levy)
    assert reproduce_record([late_levy], *Y26, previous=SimpleNamespace(
        period_start=Y25[0], period_end=Y25[1], finalized_at=am.finalized_at, credited_levy_payments=False,
        lists=lambda owner: True, soll_of=lambda owner: None, paid=None, plan_soll=None, levy_paid=None)).entries[0].role == CARRIED


def test_a_transition_year_that_read_nothing_counts_by_value_date_alone_and_one_that_read_the_root_reads_it():
    am = statement(Y25, "2026-01-20", "m4.10.0")
    p_value = pay("2025-12-20", "2025-12-20", assigned=(2026, 1))                  # assigned to January 2026: the root left it out
    unkeyed = statement(Y26, "2027-01-20", "m4.17.0")                              # row T1: no key, it read no predecessor
    keyed = statement(Y26, "2027-01-20", "m4.17.0", transition=Y25)                # row Q3m: the root while its correction was a draft
    assert not placement(am, unkeyed).counts(unkeyed, p_value)
    assert placement(am, keyed).counts(keyed, p_value)
    # The member it read is the newest finalized one at its finalization: a correction finalized later is not it.
    correction = statement(Y25, "2027-02-01", "m4.10.0")
    reading = placement(am, correction, keyed)
    assert reading.read(keyed) is am


# ---------------------------------------------------------------------------------------------- m4.4.0 to m4.11.x and before
@pytest.mark.parametrize("version", ["m4.3.0", "m4.4.0", "m4.10.0", "m4.11.0"])
def test_an_assigned_month_statement_counts_a_payment_by_the_month_it_names(version):
    x = statement(Y25, "2026-01-20", version)
    p = placement(x)
    assert p.counts(x, pay("2026-01-05", "2026-01-10", assigned=(2025, 12)))      # December 2025, received in January
    assert not p.counts(x, pay("2025-12-28", "2025-12-28", assigned=(2026, 1)))   # January 2026, received in December
    assert not p.counts(x, pay("2025-12-28", "2026-01-21", assigned=(2025, 12)))  # booked after its finalization
    assert p.counts(x, pay("2025-06-05", "2025-06-05", assigned=None))            # no assignment: its value date


@pytest.mark.parametrize("version,counts,credits", [("m4.4.0", True, False), ("m4.3.0", True, False), ("m4.10.0", False, True)])
def test_a_root_before_the_levy_block_closes_every_levy_payment_of_its_period_whenever_booked_and_credits_none(
        version, counts, credits):
    x = statement(Y25, "2026-01-20", version)
    p = placement(x)
    late = pay("2025-11-20", "2026-03-01", kind=LEVY, assigned=(2025, 11))
    assert p.counts(x, late) is counts                                            # a version with a block ignores a late booking
    assert p.counts(x, pay("2025-11-20", "2025-11-20", kind=LEVY, assigned=(2025, 11)), credit=True) is credits


OTHER = uuid.UUID(int=8)


def storno_of(payment, booked):
    q = SimpleNamespace(**{**vars(payment), "id": uuid.uuid4(), "direction": "OUT", "booked_at": when(booked),
                           "reversed_by_id": None, "reverses_id": payment.id})
    payment.reversed_by_id = q.id
    return q


@pytest.mark.parametrize("version", ["m4.3.0", "m4.4.0", "m4.10.0", "m4.11.0"])
def test_an_assigned_month_statement_credits_only_an_owner_it_lists_and_closes_the_payment_of_any(version):
    # Review round 2 of #1145. The roster of such a year froze `paid_advances`: an owner missing from it (Bernd, who holds the
    # unit from the next year) was credited nothing, though the year counted his December payment by its month and closed it.
    # Listed with 0,00 is another thing: the roster named him, so the year credited what it counted of his payments.
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    unlisted = statement(Y25, "2026-01-20", version, paid={OTHER: D("7200.00")})
    listed_with_nothing = statement(Y25, "2026-01-20", version, paid={OTHER: D("7200.00"), OWNER: D("0.00")})
    froze_nothing = statement(Y25, "2026-01-20", version)                            # `paid` None: unknown counts as listed
    reading = placement(unlisted, listed_with_nothing, froze_nothing)
    for x in (unlisted, listed_with_nothing, froze_nothing):
        assert reading.counts(x, p)                                                  # it closes the payment either way
    assert not reading.counts(unlisted, p, credit=True)
    assert reading.counts(listed_with_nothing, p, credit=True) and reading.counts(froze_nothing, p, credit=True)


def test_a_value_date_statement_credits_what_it_counts_whatever_its_roster_says():
    x = statement(Y25, "2026-01-20", "m4.17.0", paid={OTHER: D("7200.00")})
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    assert placement(x).counts(x, p, credit=True)                                    # it names every payer (`payers`)


def test_the_storno_of_a_payment_that_no_statement_credited_lands_where_the_payment_does():
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    q = storno_of(p, "2026-02-10T13:00")
    transition = statement(Y26, "2026-02-20", "m4.17.0", transition=Y25)
    unlisted = statement(Y25, "2026-01-20", "m4.10.0", paid={OTHER: D("7200.00")})
    listed = statement(Y25, "2026-01-20", "m4.10.0", paid={OTHER: D("7200.00"), OWNER: D("600.00")})
    assert not placement(unlisted, transition, rows=[p, q]).credited_before(p, q)
    # Nobody credited the payment, so it is carried by the first period after 2025 without a finalized statement (#1164), and its
    # Storno with it: here 2026, while the transition year of 2026 left both to the year before.
    open_26 = placement(unlisted, rows=[p, q])
    assert open_26.target(p) == open_26.target(q) == Y26
    closed_26 = placement(unlisted, transition, rows=[p, q], period=Y27)
    assert closed_26.target(p) == closed_26.target(q) == Y27
    assert placement(listed, transition, rows=[p, q]).credited_before(p, q)
    assert placement(listed, transition, rows=[p, q]).target(q) == Y26               # the year credited it: its Storno is booked here
    assert placement(listed, transition, rows=[p, q]).target(p) == Y25


# ------------------------------------------------------------------------ a payment the year before did not credit (#1164)
@pytest.mark.parametrize("direction", ["IN", "OUT"])
@pytest.mark.parametrize("version", ["m4.3.0", "m4.4.0", "m4.10.0", "m4.11.0"])
def test_an_assigned_month_year_leaves_a_payment_it_did_not_credit_to_the_first_period_without_a_statement(version, direction):
    # Bernd (OWNER) holds the unit from 2026: the roster of 2025 names Anna only, yet it counted and closed his payment of
    # 20.12.2025 (booked before it was finalized). It credited nothing, so the payment, or a refund to him, is carried by 2026.
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12), direction=direction)
    root = statement(Y25, "2026-01-20", version, paid={OTHER: D("7200.00")})
    reading = placement(root, rows=[p])
    assert reading.counts(root, p) and not reading.counts(root, p, credit=True)
    assert not reading.closes(root, p)
    assert reading.target(p) == Y26
    assert reading.late_root(p) is root                                              # the statement that closed the year is named


@pytest.mark.parametrize("roster", [None, {OTHER: D("7200.00"), OWNER: D("0.00")}, {OWNER: D("600.00")}],
                         ids=["unknown", "listed with 0,00", "listed"])
def test_an_assigned_month_year_that_names_the_owner_or_froze_no_roster_closes_his_payment(roster):
    # Unknown counts as listed (`paid` None) and so does a roster that names the owner with 0,00: the year credited what it
    # counted of his payments, so it closes the payment and the later periods carry nothing.
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    root = statement(Y25, "2026-01-20", "m4.10.0", paid=roster)
    reading = placement(root, rows=[p])
    assert reading.closes(root, p) and reading.target(p) == Y25 and reading.late_root(p) is None


@pytest.mark.parametrize("version", ["m4.12.0", "m4.17.0"])
def test_a_value_date_year_names_every_payer_so_it_closes_the_payment_of_an_owner_off_its_roster(version):
    p = pay("2025-12-20", "2025-12-20")
    root = statement(Y25, "2026-01-20", version, paid={OTHER: D("7200.00")})
    reading = placement(root, rows=[p])
    assert reading.closes(root, p) and reading.target(p) == Y25


@pytest.mark.parametrize("version,carried", [("m4.4.0", False), ("m4.10.0", True), ("m4.11.0", True)])
def test_a_levy_payment_of_an_owner_the_year_does_not_list_is_carried_only_where_the_year_had_a_levy_block(version, carried):
    # A year before m4.10.0 credits no Sonderzahlung of anyone and closes them all (row C5); with a levy block it credits the
    # owners of its roster only, so the levy payment of any other is carried like a payment of his.
    p = pay("2025-11-20", "2025-11-20", kind=LEVY, assigned=(2025, 11))
    root = statement(Y25, "2026-01-20", version, paid={OTHER: D("7200.00")})
    reading = placement(root, rows=[p])
    assert reading.closes(root, p) is not carried
    assert reading.target(p) == (Y26 if carried else Y25)


@pytest.mark.parametrize("roster,target", [({OTHER: D("7200.00")}, Y25), ({OTHER: D("7200.00"), OWNER: D("600.00")}, Y26)],
                         ids=["not on the roster", "on the roster"])
def test_a_later_assigned_month_year_holds_the_payment_of_an_earlier_period_only_where_it_credited_the_owner(roster, target):
    # A December prepayment of 20.12.2025 assigned to January 2026 is counted by 2026 (m4.10.0), finalized before 2025 is. Where
    # the roster of 2026 names the owner, 2026 credited it and holds it ("closed there"); where it does not, nobody holds it and
    # the statement of its own period, 2025, counts it.
    p = pay("2025-12-20", "2025-12-20", assigned=(2026, 1))
    later = statement(Y26, "2026-02-20", "m4.10.0", paid=roster)
    assert placement(later, rows=[p], period=Y25).counts(later, p)
    assert placement(later, rows=[p], period=Y25).target(p) == target


def test_a_payment_the_year_did_not_credit_is_carried_after_a_year_that_left_it_out_too_and_held_once_over_all_statements():
    # 2025 (m4.10.0, roster of Anna) closed the payment of Bernd without crediting it and 2026 (m4.17.0, a transition year)
    # left it to the year before: nobody holds it. 2027 carries it, 2025 stays what it was and its correction counts none of it.
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    root = Statement(*Y25, when("2026-01-20"), "m4.10.0", paid={OTHER: D("7200.00")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    transition = Statement(*Y26, when("2026-12-20"), "m4.17.0", paid={OTHER: D("7200.00")}, plan_soll={}, id=uuid.uuid4(),
                           chain=uuid.uuid4(), transition=Y25)
    assert exactly_once([p], [root, transition], settled={p.id}) != []               # the defect: nothing holds the payment
    record = build_payment_record([p], *Y27, statements=[root, transition])
    assert [(e.role, str(e.cash), e.closed_by) for e in record.entries] == [(CARRIED, "600.00", root.id)]
    assert build_payment_record([p], *Y25, statements=[root, transition], chain=root.chain).entries == ()
    frozen = Statement(*Y27, when("2028-01-20"), "m4.19.0", paid={OWNER: D("600.00")}, id=uuid.uuid4(), chain=uuid.uuid4(),
                       entries=record.entries)
    assert exactly_once([p], [root, transition, frozen], settled={p.id}) == []


def test_a_statement_of_this_engine_finalized_without_the_payment_is_passed_and_a_correction_that_holds_it_leaves_nothing_to_carry():
    # Statements finalized before the rule held the payment in no statement (2026 of this engine, no entry) or in the correction
    # of 2025 (it counted what its root closed). The first holds none, so 2027 carries it; the second holds all of it, so the
    # cash of the statement after it is 0,00 and it is counted once.
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    root = Statement(*Y25, when("2026-01-20"), "m4.10.0", paid={OTHER: D("7200.00")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    empty_26 = Statement(*Y26, when("2027-01-20"), "m4.19.0", paid={}, id=uuid.uuid4(), chain=uuid.uuid4(), entries=())
    assert [(e.role, str(e.cash)) for e in build_payment_record([p], *Y27, statements=[root, empty_26]).entries] == [(CARRIED, "600.00")]
    correction = Statement(*Y25, when("2026-03-01"), "m4.19.0", paid={OWNER: D("600.00")}, id=uuid.uuid4(), chain=root.chain,
                           entries=(RecordEntry(OWNER, p.id, HV, RECEIVED, D("600.00"), paid=D("600.00")),))
    assert build_payment_record([p], *Y26, statements=[root, correction]).entries == ()
    assert exactly_once([p], [correction], settled={p.id}) == []


@pytest.mark.parametrize("first", ["the correction of 2025", "2027"])
def test_a_payment_no_standing_statement_holds_is_shown_by_two_drafts_and_kept_by_the_one_finalized_first(first):
    # The history of the review of #1164: 2025 (m4.10.0, roster of Anna only) counted the payment of Bernd (OWNER) of 20.12.2025
    # and credited it to nobody; 2026 was finalized by m4.19.0 before this rule and holds no entry of it. Nothing holds the 600,00 €
    # (Σ 0,00 € against the bank's 600,00 €), so the draft of the correction of 2025 (it keeps what its root counted where a later
    # statement relied on it, `Placement.relied`: `received`) and the draft of 2027 (`carried`, the year that closed it named) both show it. Whichever is finalized first keeps it; the
    # other shows 0,00 € (no entry), so that the standing statements hold 600,00 € once, never 1.200,00 €.
    p = pay("2025-12-20", "2025-12-20", assigned=(2025, 12))
    root = Statement(*Y25, when("2026-01-20"), "m4.10.0", paid={OTHER: D("7200.00")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    empty_26 = Statement(*Y26, when("2027-01-20"), "m4.19.0", paid={}, id=uuid.uuid4(), chain=uuid.uuid4(), entries=())
    statements = [root, empty_26]

    def correction_of_2025(read):
        return build_payment_record([p], *Y25, statements=read, chain=root.chain)

    def period_2027(read):
        return build_payment_record([p], *Y27, statements=read)

    def held(record):
        return [(e.role, str(e.cash), e.closed_by) for e in record.entries if e.movement_id == p.id]

    assert held(correction_of_2025(statements)) == [(RECEIVED, "600.00", None)]
    assert held(period_2027(statements)) == [(CARRIED, "600.00", root.id)]
    assert exactly_once([p], [root, empty_26], settled={p.id}) != []                 # nothing holds it yet

    if first == "2027":
        final_27 = Statement(*Y27, when("2028-01-20"), "m4.19.0", paid={OWNER: D("600.00")}, id=uuid.uuid4(), chain=uuid.uuid4(),
                             entries=period_2027(statements).entries)
        assert held(correction_of_2025([*statements, final_27])) == []                   # the correction shows nothing of it any more
        standing = [root, empty_26, final_27]
    else:
        final_correction = Statement(*Y25, when("2027-01-21"), "m4.19.0", paid={OWNER: D("600.00")}, id=uuid.uuid4(), chain=root.chain,
                                     entries=correction_of_2025(statements).entries)
        assert held(period_2027([*statements, final_correction])) == []                  # 2027 carries nothing of it
        standing = [final_correction, empty_26]
    assert exactly_once([p], standing, settled={p.id}) == []                         # 600,00 € once = the bank's


def test_a_transition_year_after_a_year_that_did_not_list_the_owner_leaves_out_nothing_of_his_payment():
    # A payment of 05.01.2026 assigned to December 2025 and booked before 2025 was finalized: the year counted it by its month
    # but, with the owner off its roster, credited nothing; the transition year `payment_transition.net_received_in_period` read
    # it as `listed=False` and holds it whole (600,00), so it counts it, and the correction of 2025 must not.
    r = pay("2026-01-05", "2026-01-10", assigned=(2025, 12))
    transition = statement(Y26, "2026-12-20", "m4.17.0", transition=Y25)
    unlisted = statement(Y25, "2026-01-20", "m4.10.0", paid={OTHER: D("7200.00")})
    listed = statement(Y25, "2026-01-20", "m4.10.0", paid={OTHER: D("7200.00"), OWNER: D("600.00")})
    assert placement(unlisted, transition).counts(transition, r)
    assert not placement(listed, transition).counts(transition, r)                   # the year credited it: left out of 2026
    assert not placement(unlisted, transition).left_out(transition, unlisted, r)
    assert placement(listed, transition).left_out(transition, listed, r)
    assert build_payment_record([r], *Y25, statements=[unlisted, transition], chain=unlisted.chain).entries == ()


# ---------------------------------------------------------------------------------------------- cash and refusals
def test_the_cash_of_a_late_booking_is_its_whole_amount_and_of_a_storno_what_the_standing_statements_hold():
    p, q = pay("2025-11-20", "2025-11-20"), pay("2025-11-20", "2026-02-10", direction="OUT")
    p.reversed_by_id, q.reverses_id = q.id, p.id
    credited = statement(Y25, "2026-01-20", "m4.18.0", entries=[p])
    record = build_payment_record([p, q], *Y26, statements=[credited])
    assert [(e.role, str(e.cash)) for e in record.entries] == [(TAKEN_BACK, "-600.00")]


def test_a_remainder_outside_zero_and_the_amount_refuses_naming_the_statement_that_holds_the_movement():
    # A payment of 600,00 dated in 2026 that a statement of 2025 holds 900,00 of (an engine that over-counted): the new
    # statement of 2026 counts it by its value date and would have to hold -300,00 of it: it refuses, naming 2025.
    payment = pay("2026-03-05", "2026-03-05")
    over = Statement(*Y25, when("2026-12-20"), "m4.18.0", id=uuid.uuid4(), chain=uuid.uuid4(), entries=(
        RecordEntry(OWNER, payment.id, HV, RECEIVED, D("900.00")),))
    with pytest.raises(RecordRefusal) as refusal:
        build_payment_record([payment], *Y26, statements=[over])
    assert (refusal.value.code, refusal.value.statement) == (R6, over)
    assert refusal_detail(refusal.value)["previous_period_start"] == "2025-01-01"


def test_a_payment_is_kept_by_the_fact_that_another_chain_counts_its_storno_never_by_an_amount_of_that_chain():
    # 2021 by m4.10.0 counts `p`; `q`, its Storno, is booked in 2022 and counted by 2022 (m4.17.0, a transition year that read
    # 2021) whose frozen figure the rule does not reproduce. Correcting 2021 needs nothing of that figure for the cash: the
    # correction keeps `p` at 600,00 (the hold of 2022 on `p` is none: it left `p` to 2021) and the role `kept` is a fact, so it
    # computes. Asking 2022 what it holds of `q` for the role refused R6 naming 2022, a statement the correction needs nothing
    # of, while 2022's own correction waited for 2021's: neither could be finalized. Its parts need that figure (#1119): the
    # correction of an older chain counts its own half then (deferred, `Placement.pins_of`), so 2021' finalizes and 2022's
    # correction pins against it.
    y21, y22 = (date(2021, 1, 1), date(2021, 12, 31)), (date(2022, 1, 1), date(2022, 12, 31))
    p, q = pay("2021-03-10", "2021-03-10", assigned=(2021, 3)), pay("2021-03-10", "2022-02-10", direction="OUT")
    p.reversed_by_id, q.reverses_id = q.id, p.id
    am = Statement(*y21, when("2022-01-20"), "m4.10.0", paid={OWNER: D("600.00")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    transition = Statement(*y22, when("2022-12-20"), "m4.17.0", paid={OWNER: D("1.00")}, plan_soll={}, id=uuid.uuid4(),
                           chain=uuid.uuid4(), transition=y21)
    record = build_payment_record([p, q], *y21, statements=[am, transition], chain=am.id)
    assert [(e.movement_id, e.role, str(e.cash), str(e.paid)) for e in record.entries] == [(p.id, KEPT, "600.00", "600.00")]
    # The statement that does hold the Storno still reads what 2021 holds, and refuses where that is not reproduced.
    unread = Statement(*y21, when("2022-01-20"), "m4.10.0", paid={OWNER: D("1.00")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    with pytest.raises(RecordRefusal) as refusal:
        build_payment_record([p, q], *y22, statements=[unread, transition])
    assert (refusal.value.code, refusal.value.statement) == (R6, unread)


def test_a_statement_that_is_not_reproduced_refuses_only_for_a_payment_it_counts():
    am = Statement(*Y25, when("2026-01-20"), "m4.3.0", paid={OWNER: D("1.00")}, plan_soll={OWNER: D("12000.00")}, id=uuid.uuid4())
    counted = pay("2026-01-05", "2026-01-10", assigned=(2025, 12))      # the year counted it (its figure is typed in: R7)
    not_counted = pay("2026-03-05", "2026-03-05", assigned=(2026, 3))
    with pytest.raises(RecordRefusal) as refusal:
        build_payment_record([counted], *Y26, statements=[am])
    assert (refusal.value.code, refusal_detail(refusal.value)["code"]) == (R7, "weg_previous_year_payments_unknown")
    assert [str(e.cash) for e in build_payment_record([not_counted], *Y26, statements=[am]).entries] == ["600.00"]


def test_a_late_levy_payment_of_a_year_without_levy_block_refuses_with_the_message_of_the_older_statement():
    root = Statement(*Y25, when("2026-01-20"), "m4.4.0", paid={OWNER: D("0.00")}, id=uuid.uuid4(), chain=uuid.uuid4())
    late = pay("2025-11-20", "2026-03-01", kind=LEVY, assigned=(2025, 11))
    with pytest.raises(RecordRefusal) as refusal:
        build_payment_record([late], *Y26, statements=[root])
    assert (refusal.value.code, refusal.value.statement) == (R1, root)
    draft = uuid.uuid4()
    without = refusal_detail(refusal.value)
    assert without["message"] == (
        "Die Abrechnung 01.01.2025 bis 31.12.2025 wurde mit einer älteren Programmversion finalisiert. Diese Abrechnung lässt "
        "sich darauf nicht sicher aufbauen, weil sie eine nachträglich gebuchte Sonderzahlung ohne Sonderumlage ausweist. Bitte "
        "legen Sie für die Abrechnung 01.01.2025 bis 31.12.2025 einen Korrekturentwurf an, finalisieren Sie ihn und berechnen "
        "Sie diese Abrechnung danach erneut.")
    assert "correction_draft_id" not in without
    with_draft = refusal_detail(refusal.value, draft)
    assert with_draft["correction_draft_id"] == str(draft)
    assert with_draft["message"] == (
        "Die Abrechnung 01.01.2025 bis 31.12.2025 wurde mit einer älteren Programmversion finalisiert. Diese Abrechnung lässt "
        "sich darauf nicht sicher aufbauen, weil sie eine nachträglich gebuchte Sonderzahlung ohne Sonderumlage ausweist. Für "
        "die Abrechnung 01.01.2025 bis 31.12.2025 gibt es bereits einen Korrekturentwurf. Bitte finalisieren Sie diesen "
        "Korrekturentwurf oder löschen Sie ihn und legen Sie einen neuen an; berechnen Sie diese Abrechnung danach erneut.")
    assert (with_draft["code"], with_draft["previous_period_start"], with_draft["previous_period_end"]) == (
        "weg_older_statement_correction_required", "2025-01-01", "2025-12-31")


def test_a_payment_of_a_month_cut_by_the_period_end_is_counted_in_part_by_the_year_and_its_rest_goes_on():
    # Y = 15.03.2025 to 14.03.2026 cuts March 2026 after 14 of 31 days. 3.100,00 € for March 2026, received in November
    # 2025 and credited by Y (finalized 01.02.2026): Y credited 14/31 = 1.400,00 €, the rest of 1.700,00 € is carried by the
    # next period, whose root is not finalized (it lands there, #1118) with the cash that no statement holds.
    cut_y, cut_p = (date(2025, 3, 15), date(2026, 3, 14)), (date(2026, 3, 15), date(2027, 3, 14))
    march = pay("2025-11-10", "2025-11-10", amount="3100.00", assigned=(2026, 3))
    y = Statement(*cut_y, when("2026-02-01"), "m4.10.0", paid={OWNER: D("1400.00")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    record = build_payment_record([march], *cut_p, statements=[y], previous=y)
    assert [(e.role, str(e.cash)) for e in record.entries] == [(CARRIED, "1700.00")]
    assert placement(y, rows=[march], period=cut_p).holdings(y)[0] == {march.id: D("1400.00")}


def test_a_rounding_entry_stays_in_its_statements_figure_and_out_of_every_remainder():
    cut_y, cut_p = (date(2025, 3, 15), date(2026, 3, 14)), (date(2026, 3, 15), date(2027, 3, 14))
    one, two = pay("2026-03-05", "2025-11-05", amount="100.01", assigned=(2026, 3)), pay("2026-03-06", "2025-11-06", amount="100.01", assigned=(2026, 3))
    y = Statement(*cut_y, when("2026-02-01"), "m4.10.0", paid={OWNER: D("90.33")}, plan_soll={}, id=uuid.uuid4(), chain=uuid.uuid4())
    record = build_payment_record([one, two], *cut_p, statements=[y], previous=y)
    assert [(e.role, str(e.cash)) for e in record.entries] == [(CARRIED, "54.85"), (CARRIED, "54.85"), (ROUNDING, "-0.01")]
    assert record.paid(OWNER) == D("109.69")
    frozen = Statement(*cut_p, when("2027-03-20"), "m4.18.0", paid={OWNER: record.paid(OWNER)}, id=uuid.uuid4(),
                       chain=uuid.uuid4(), entries=record.entries)
    # The statement after it holds nothing of the cent: a payment of the next period computes whole.
    later = pay("2027-04-05", "2027-04-05", assigned=(2027, 4))
    nxt = build_payment_record([one, two, later], date(2027, 3, 15), date(2028, 3, 14), statements=[y, frozen])
    assert [(e.role, str(e.cash)) for e in nxt.entries] == [(RECEIVED, "600.00")]
    assert exactly_once([one, two, later], [y, frozen], settled=set()) == []
