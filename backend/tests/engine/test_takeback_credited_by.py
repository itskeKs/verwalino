"""`credited_by` of a `taken_back` entry: the standing statements that credited the payment it takes back (#1121, part F of #916), and
`charged_by`, the standing statements that charged the refund it gives back (#1260).

Every expected value is worked out by hand from the rule, never read off the code: a `taken_back` entry pins the negated parts
(`paid`, `levy`, `out`) that the other standing statements of the reserve hold of its unit (the payment and its Storno), and it
freezes which of them they were, in period order, as `credited_by` (bare ids), so that page and PDF can say which year credited what
is taken back. Only a statement whose `paid` or `levy` of the unit is not nothing credited it, and only one that credited, not one
that took a part of it back. A record without a pin, or whose pin holds no `paid` and no `levy`, names none.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.engine.payment_placement import Statement
from app.engine.payment_record import (
    RECEIVED, TAKEN_BACK, RecordEntry, build_payment_record, entries_payload, reproduce_record,
)
from tests.test_weg_payment_transition import AFTER, HV as TRANSITION_HV, Y, YEAR_2026, _row, _storno
from tests.engine.test_payment_parts import (
    HV, LEVY, OWNER, RN, Y25, Y26, Y27, Z, _late_row_world, entry, pay, placement, statement, storno, when,
)

pytestmark = pytest.mark.no_db

D = Decimal
SOLL = {OWNER: D("12000.00")}


def take_back_of(record, kind):
    found = [e for e in record.entries if e.type == kind and e.role == TAKEN_BACK]
    assert len(found) == 1, found
    return found[0]


def test_a_take_back_of_a_hausgeld_payment_names_the_statement_that_credited_it_and_the_payload_freezes_it_as_a_bare_id():
    # 2025 credited the December payment of 600,00 (paid 600,00); it is reversed on 10.02.2026; 2026 takes it back: paid -600,00
    december = pay("2025-12-10", "2025-12-10")
    q = storno(december, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, q, pay("2026-01-10", "2026-01-10")], *Y26, statements=[y25], plan_soll=SOLL,
                                  unit_owners={OWNER: True})
    taken = take_back_of(record, HV)
    assert (str(taken.cash), str(taken.paid), taken.credited_by) == ("-600.00", "-600.00", (y25.id,))
    frozen = next(row for row in entries_payload(record.entries) if row["role"] == TAKEN_BACK)
    assert frozen["credited_by"] == [str(y25.id)]
    assert set(frozen) == {"owner_profile_id", "movement_id", "type", "role", "cash", "paid", "levy", "out", "credited_by"}


def test_a_sonderzahlung_take_back_names_its_crediting_statement_and_takes_its_levy_back():
    # Row 15: a Sonderumlage payment of 1.000,00 credited by 2025 (levy 1.000,00) and reversed on 10.02.2026
    levy = pay("2025-11-15", "2025-11-15", kind=LEVY, amount="1000.00")
    q = storno(levy, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(levy, RECEIVED, "1000.00", levy="1000.00"),))
    record = build_payment_record([levy, q], *Y26, statements=[y25], plan_soll=SOLL, unit_owners={OWNER: True})
    taken = take_back_of(record, LEVY)
    assert (str(taken.cash), str(taken.paid), str(taken.levy), taken.credited_by) == ("-1000.00", "0.00", "-1000.00", (y25.id,))


def test_a_share_take_back_names_the_year_that_credited_its_cover_and_its_paid_is_not_its_cash():
    # Row 28: Hausgeld 11.500,00, shares of 600,00 and 400,00 (the cover is 500,00); the first share is reversed on 10.02.2026.
    # 2026 takes back cash -600,00 but the paid and out -500,00 that 2025 credited.
    hausgeld = pay("2025-06-01", "2025-06-01", amount="11500.00")
    s1, s2 = pay("2025-09-10", "2025-09-10", kind=RN, amount="600.00"), pay("2025-10-10", "2025-10-10", kind=RN, amount="400.00")
    q = storno(s1, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(
        entry(hausgeld, RECEIVED, "11500.00", "11500.00"), entry(s1, RECEIVED, "600.00", "500.00", out="500.00"),
        entry(s2, RECEIVED, "400.00")))
    record = build_payment_record([hausgeld, s1, s2, q, pay("2026-03-01", "2026-03-01", amount="12000.00")], *Y26, statements=[y25],
                                  plan_soll=SOLL, unit_owners={OWNER: True})
    taken = take_back_of(record, RN)
    assert (str(taken.cash), str(taken.paid), str(taken.out), taken.credited_by) == ("-600.00", "-500.00", "-500.00", (y25.id,))


def test_l01_names_2025_that_credited_the_share_and_not_2026_that_holds_the_storno_in_cash_with_a_paid_of_nothing():
    # L01: 2025 (m4.17.0) credited the share (paid 1.000,00); 2026 (main's record, a transition year) holds the Storno, cash
    # -1.000,00 and paid 0,00. 2027 takes back paid -1.000,00 and names 2025 only: 2026 credited nothing of it.
    rows, y25, _, q, _ = _late_row_world()
    held = (RecordEntry(OWNER, q.id, RN, TAKEN_BACK, D("-1000.00"), D("0.00"), D("0.00"), None),)
    y26 = Statement(*Y26, when("2026-12-20"), "m4.18.0", paid={OWNER: Z}, plan_soll=SOLL, id=uuid.uuid4(), chain=uuid.uuid4(),
                    entries=held, unit_owners={OWNER: True})
    record = build_payment_record(rows + [pay("2027-03-01", "2027-03-01", amount="12000.00")], *Y27, statements=[y25, y26],
                                  plan_soll=SOLL, unit_owners={OWNER: True})
    taken = take_back_of(record, RN)
    assert (str(taken.cash), str(taken.paid), taken.credited_by) == ("0.00", "-1000.00", (y25.id,))


def test_several_crediting_statements_are_named_in_period_order_whatever_the_order_they_are_given_in():
    # 600,00 of Hausgeld: 400,00 credited by 2025 and the 200,00 left by 2026 (a #907 carry), reversed in 2027: the take-back is
    # paid -600,00 and names 2025 then 2026
    p = pay("2025-12-10", "2025-12-10")
    q = storno(p, "2027-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "400.00", "400.00"),))
    y26 = statement(Y26, "2026-12-20", "m4.19.0", entries=(entry(p, "carried", "200.00", "200.00"),))
    for given in ([y25, y26], [y26, y25]):
        record = build_payment_record([p, q], *Y27, statements=given, plan_soll=SOLL, unit_owners={OWNER: True})
        taken = take_back_of(record, HV)
        assert (str(taken.cash), str(taken.paid), taken.credited_by) == ("-600.00", "-600.00", (y25.id, y26.id))


def test_a_reversed_refund_gives_a_debit_back_so_it_names_the_charging_statement_and_no_crediting_one():
    # Soll 7.200,00; 2025 paid 7.200,00 and refunded 200,00 on 05.12.2025 (paid 7.000,00, the refund's own paid -200,00); in 2026
    # January's 600,00 is paid and the refund is reversed on 11.02.2026. 2025 charged the owner 200,00, so the Storno gives it back:
    # the take-back is paid +200,00 and 2026 has paid 600,00 + 200,00 = 800,00. That is no credit taken back (no `credited_by`); the
    # entry names the statement that charged the refund as `charged_by` (#1260)
    soll = {OWNER: D("7200.00")}
    refund = pay("2025-12-05", "2025-12-05", amount="200.00", direction="OUT")
    q = storno(refund, "2026-02-11T13:00")
    january = pay("2026-01-10", "2026-01-10")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(refund, RECEIVED, "-200.00", "-200.00"),))
    record = build_payment_record([refund, q, january], *Y26, statements=[y25], plan_soll=soll, unit_owners={OWNER: True})
    taken = take_back_of(record, HV)
    assert (str(taken.cash), str(taken.paid), taken.credited_by, taken.charged_by) == ("200.00", "200.00", (), (y25.id,))
    assert str(record.paid(OWNER)) == "800.00"          # the counting is what it was
    frozen = next(row for row in entries_payload(record.entries) if row["role"] == TAKEN_BACK)
    assert frozen["charged_by"] == [str(y25.id)] and "credited_by" not in frozen
    assert set(frozen) == {"owner_profile_id", "movement_id", "type", "role", "cash", "paid", "levy", "out", "charged_by"}
    reader = placement([y25], [refund, q, january], period=Y26)
    assert reader.credited_by(reader.unit_of(q)) == () and reader.charged_by(reader.unit_of(q)) == (y25.id,)


def test_a_reversed_refund_of_a_sonderzahlung_names_the_charging_statement_its_levy_is_given_back():
    # Row 15 turned round: 2025 refunded 1.000,00 of the levy (levy -1.000,00) and the refund is reversed in 2026: levy +1.000,00
    soll = {OWNER: D("12000.00")}
    refund = pay("2025-11-15", "2025-11-15", kind=LEVY, amount="1000.00", direction="OUT")
    q = storno(refund, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(refund, RECEIVED, "-1000.00", levy="-1000.00"),))
    record = build_payment_record([refund, q], *Y26, statements=[y25], plan_soll=soll, unit_owners={OWNER: True})
    taken = take_back_of(record, LEVY)
    assert (str(taken.cash), str(taken.paid), str(taken.levy), taken.credited_by, taken.charged_by) == (
        "1000.00", "0.00", "1000.00", (), (y25.id,))
    assert all("credited_by" not in row for row in entries_payload(record.entries))


def test_a_partly_refunded_payment_reversed_gives_back_the_part_that_was_refunded_and_names_the_charging_statement():
    # 2025 refunded 50,00 of the Hausgeld (paid -50,00); the refund is reversed in 2026: paid +50,00, named 2025
    soll = {OWNER: D("7200.00")}
    refund = pay("2025-12-20", "2025-12-20", amount="50.00", direction="OUT")
    q = storno(refund, "2026-02-11T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(refund, RECEIVED, "-50.00", "-50.00"),))
    record = build_payment_record([refund, q], *Y26, statements=[y25], plan_soll=soll, unit_owners={OWNER: True})
    taken = take_back_of(record, HV)
    assert (str(taken.cash), str(taken.paid), taken.charged_by) == ("50.00", "50.00", (y25.id,))


def test_the_storno_of_a_refund_that_charged_the_owner_nothing_names_none_and_freezes_no_key():
    # a refund of a share that the cover left at paid 0,00 (row 14r) charged nothing: nothing to name, no key, no line of 0,00
    refund = pay("2025-12-05", "2025-12-05", kind=RN, amount="200.00", direction="OUT")
    q = storno(refund, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(refund, RECEIVED, "-200.00", "0.00"),))
    reader = placement([y25], [refund, q], period=Y26)
    assert reader.charged_by(reader.unit_of(q)) == ()
    frozen = entries_payload([RecordEntry(OWNER, q.id, RN, TAKEN_BACK, D("200.00"), D("0.00"), D("0.00"), D("0.00"))])
    assert "charged_by" not in frozen[0]


def test_several_charging_statements_are_named_in_period_order_whatever_the_order_they_are_given_in():
    # a refund of 600,00 of which 400,00 were charged by 2025 and 200,00 by 2026 (a #907 carry), reversed in 2027: paid +600,00
    p = pay("2025-12-10", "2025-12-10", direction="OUT")
    q = storno(p, "2027-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "-400.00", "-400.00"),))
    y26 = statement(Y26, "2026-12-20", "m4.19.0", entries=(entry(p, "carried", "-200.00", "-200.00"),))
    for given in ([y25, y26], [y26, y25]):
        record = build_payment_record([p, q], *Y27, statements=given, plan_soll=SOLL, unit_owners={OWNER: True})
        taken = take_back_of(record, HV)
        assert (str(taken.cash), str(taken.paid), taken.credited_by, taken.charged_by) == ("600.00", "600.00", (), (y25.id, y26.id))


def test_a_statement_that_gave_a_part_of_the_refund_back_is_not_named_as_charging_it():
    # 2025 charged 600,00; 2026 gave 200,00 of it back by its own Storno entry (paid +200,00): 2027 gives the 400,00 that remain back and
    # names 2025, not 2026
    p = pay("2025-12-10", "2025-12-10", direction="OUT")
    q = storno(p, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "-600.00", "-600.00"),))
    y26 = statement(Y26, "2026-12-20", "m4.19.0", entries=(entry(q, TAKEN_BACK, "200.00", "200.00"),))
    reader = placement([y25, y26], [p, q], period=Y27)
    assert reader.charged_by(reader.unit_of(q)) == (y25.id,) and reader.credited_by(reader.unit_of(q)) == ()


def test_a_statement_that_holds_both_halves_of_a_refund_pair_and_nets_it_charged_nothing_and_is_not_named():
    p = pay("2025-12-10", "2025-12-10", direction="OUT")
    q = storno(p, "2025-12-20")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, "netted", "-600.00"), entry(q, "netted", "600.00")))
    reader = placement([y25], [p, q], period=Y26)
    assert reader.charged_by(reader.unit_of(q)) == ()


def test_a_refund_and_its_storno_booked_in_the_same_year_net_there_and_name_no_statement():
    # a refund booked on 05.02.2026 and reversed on 10.03.2026, before 2026 is finalized: the pair nets (`netted`), no take-back
    refund = pay("2026-02-05", "2026-02-05", amount="200.00", direction="OUT")
    q = storno(refund, "2026-03-10")
    record = build_payment_record([refund, q], *Y26, statements=[], plan_soll=SOLL, unit_owners={OWNER: True})
    assert [e.role for e in record.entries] == ["netted", "netted"]
    assert all("charged_by" not in row and "credited_by" not in row for row in entries_payload(record.entries))


def test_a_statement_that_took_a_part_of_the_credit_back_is_not_named_as_crediting_it():
    # 2025 credited 600,00; 2026 took 200,00 of it back by its own Storno entry (paid -200,00): 2027 takes back the 400,00 that
    # remain and names 2025, not 2026
    p = pay("2025-12-10", "2025-12-10")
    q = storno(p, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "600.00", "600.00"),))
    y26 = statement(Y26, "2026-12-20", "m4.19.0", entries=(entry(q, TAKEN_BACK, "-200.00", "-200.00"),))
    reader = placement([y25, y26], [p, q], period=Y27)
    assert reader.credited_by(reader.unit_of(q)) == (y25.id,)
    assert reader.unit_parts(OWNER, reader.unit_of(q), [y25, y26]) == (D("400.00"), Z, Z)


def test_a_statement_that_holds_both_halves_of_a_pair_and_nets_it_credited_nothing_and_is_not_named():
    p = pay("2025-12-10", "2025-12-10")
    q = storno(p, "2025-12-20")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, "netted", "600.00"), entry(q, "netted", "-600.00")))
    reader = placement([y25], [p, q], period=Y26)
    assert reader.credited_by(reader.unit_of(q)) == ()


def test_a_take_back_of_a_payment_that_no_statement_credited_names_none_and_freezes_no_key():
    # a take-back whose other statements hold paid 0,00 and levy 0,00 of the unit has nothing to name
    p = pay("2025-12-10", "2025-12-10")
    q = storno(p, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "600.00", "0.00"),))
    reader = placement([y25], [p, q], period=Y26)
    assert reader.credited_by(reader.unit_of(q)) == ()
    frozen = entries_payload([RecordEntry(OWNER, q.id, HV, TAKEN_BACK, D("-600.00"), D("0.00"), D("0.00"), D("0.00"))])
    assert "credited_by" not in frozen[0]


def test_only_the_statements_given_are_ever_named_so_another_reserve_is_never_read():
    # `statements` is the reserve of the statement (the repository reads no other property and no other scope with an account of
    # its own): a statement that is not passed in cannot be named, however old or whichever year it is
    p = pay("2025-12-10", "2025-12-10")
    q = storno(p, "2026-02-10T13:00")
    ours = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "600.00", "600.00"),))
    foreign = statement(Y25, "2026-01-21", "m4.19.0", entries=())
    record = build_payment_record([p, q], *Y26, statements=[ours], plan_soll=SOLL, unit_owners={OWNER: True})
    assert foreign.id not in take_back_of(record, HV).credited_by == (ours.id,)


def test_a_standing_correction_is_the_statement_that_is_named_not_the_root_it_replaces():
    # 2025 and its correction 2025' (the standing member) both hold the payment; 2026 reads the standing member
    p = pay("2025-12-10", "2025-12-10")
    q = storno(p, "2026-02-10T13:00")
    root = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(p, RECEIVED, "600.00", "600.00"),))
    correction = Statement(*Y25, when("2026-03-01"), "m4.19.0", id=uuid.uuid4(), chain=root.chain,
                           entries=(entry(p, "kept", "600.00", "600.00"),))
    record = build_payment_record([p, q], *Y26, statements=[root, correction], plan_soll=SOLL, unit_owners={OWNER: True})
    assert take_back_of(record, HV).credited_by == (correction.id,)


def test_an_entry_without_credited_by_has_the_payload_it_always_had():
    # the record of a statement of m4.19.0 frozen before this key (staging only) and every other role: no key, same keys as before
    p = pay("2025-12-10", "2025-12-10")
    row = entries_payload([entry(p, RECEIVED, "600.00", "600.00")])[0]
    assert set(row) == {"owner_profile_id", "movement_id", "type", "role", "cash", "paid", "levy", "out"}
    assert set(entries_payload([RecordEntry(OWNER, p.id, HV, TAKEN_BACK, D("-600.00"), D("-600.00"))])[0]) == set(row)


def test_an_entry_without_charged_by_has_the_payload_it_always_had_and_only_a_take_back_freezes_the_key():
    # the key is the one of a `taken_back` entry; every other role names none whatever it holds, and an entry that names none has none
    p, charged = pay("2025-12-10", "2025-12-10"), (uuid.uuid4(),)
    row = entries_payload([entry(p, RECEIVED, "600.00", "600.00")])[0]
    for role in (RECEIVED, "carried", "kept", "netted", "rounding"):
        named = RecordEntry(OWNER, p.id, HV, role, D("600.00"), D("600.00"), charged_by=charged)
        assert set(entries_payload([named])[0]) == set(row), role
    assert set(entries_payload([RecordEntry(OWNER, p.id, HV, TAKEN_BACK, D("200.00"), D("200.00"), charged_by=charged)])[0]) == set(
        row) | {"charged_by"}
    assert set(entries_payload([RecordEntry(OWNER, p.id, HV, TAKEN_BACK, D("200.00"), D("200.00"))])[0]) == set(row)



def test_a_907_take_back_of_the_reproduction_of_m418_names_no_statement_and_freezes_no_key():
    # the reproduction of the rule of m4.12.0 to m4.18.0 (`reproduce_record`, what a statement of m4.18.0 froze): Y credited 600,00 of
    # a payment reversed after its finalization, the transition year takes it back, and no entry of it ever names a statement
    original = _row(TRANSITION_HV, "600.00", "2025-11-20", (2025, 11))
    record = reproduce_record([original, _storno(original, booked_at=AFTER)], *YEAR_2026, previous=Y)
    assert [(e.role, str(e.cash), e.credited_by) for e in record.entries] == [(TAKEN_BACK, "-600.00", ())]
    assert all("credited_by" not in row for row in entries_payload(record.entries))
