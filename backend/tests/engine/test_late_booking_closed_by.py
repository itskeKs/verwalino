"""`closed_by` of a `carried` or `kept` entry: the root of the statement that closed the year of a late payment (#1122, part G of #1002).

Every expected value is worked out by hand from the rule, never read off the code: a payment booked after the statement of its
value-date year was finalized lands, `carried`, in the first later period whose root counts it or that has none (the late step,
#1118), and the entry freezes the root of the statement of the value-date period that closed the year without it as `closed_by`
(a bare id), so that page and PDF can say which year was already closed. The root, not a correction of it. The correction of the year
that carried the payment keeps it (`kept`) once a later year holds its Storno, and names the same root. A late refund (an outgoing
payment, cash negative) counts negative in the statement that carries it and names the root like a credit does (#1260); a late pair
that nets in the statement is `netted`, not `carried`, and a record without a late step names nothing.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.engine.payment_placement import KEPT, NETTED, Placement, Statement
from app.engine.payment_record import (
    CARRIED, RECEIVED, ROUNDING, TAKEN_BACK, RecordEntry, build_payment_record, entries_payload,
)
from tests.engine.test_payment_parts import (
    HV, LEVY, OWNER, RN, Y25, Y26, Y27, entry, pay, placement, statement, storno, when,
)

pytestmark = pytest.mark.no_db

D = Decimal
SOLL7200, SOLL12000 = {OWNER: D("7200.00")}, {OWNER: D("12000.00")}
KEYS = {"owner_profile_id", "movement_id", "type", "role", "cash", "paid", "levy", "out"}


def entry_of(record, movement):
    found = [e for e in record.entries if e.movement_id == movement.id]
    assert len(found) == 1, found
    return found[0]


def row_of(record, movement):
    return next(row for row in entries_payload(record.entries) if row["movement_id"] == str(movement.id))


def test_the_user_check_of_the_issue_the_november_payment_booked_after_2025_was_finalized_names_the_root_of_2025():
    # Soll 7.200,00: 2025 is finalized on 15.02.2026 with the December payment only; the November payment of 600,00 (value date
    # 20.11.2025) is booked on 01.03.2026. 2026 carries it once, and its entry names the statement that closed 2025.
    december, november, january = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01"), pay("2026-01-10", "2026-01-10")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, november, january], *Y26, statements=[y25], plan_soll=SOLL7200,
                                  unit_owners={OWNER: True})
    late = entry_of(record, november)
    assert (late.role, str(late.cash), str(late.paid), late.closed_by) == (CARRIED, "600.00", "600.00", y25.id)
    assert (entry_of(record, january).role, entry_of(record, january).closed_by) == (RECEIVED, None)
    assert str(record.paid(OWNER)) == "1200.00"        # 600,00 of January and the 600,00 of November, once
    frozen = row_of(record, november)
    assert frozen["closed_by"] == str(y25.id) and set(frozen) == KEYS | {"closed_by"}      # a bare id, beside the keys of before
    assert set(row_of(record, january)) == KEYS


def test_a_correction_of_the_closed_year_that_does_not_count_the_payment_leaves_the_root_the_one_that_is_named():
    # row 21: 2025 is corrected after the booking (2025'), the correction does not count the payment either; 2026 names the root
    # that closed the year, not the member that stands now
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    root = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    correction = Statement(*Y25, when("2026-03-11"), "m4.19.0", id=uuid.uuid4(), chain=root.chain, plan_soll=SOLL7200,
                           entries=(entry(december, "kept", "600.00", "600.00"),))
    for given in ([root, correction], [correction, root]):
        record = build_payment_record([december, november], *Y26, statements=given, plan_soll=SOLL7200, unit_owners={OWNER: True})
        assert entry_of(record, november).closed_by == root.id != correction.id


def test_a_correction_of_the_year_that_carried_the_payment_names_the_same_root_again():
    # 2026 carried the payment (named 2025's root); 2026' is built on that chain: its entry names the same root
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    first = build_payment_record([december, november], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y26 = statement(Y26, "2026-12-20", "m4.19.0", soll="7200.00", entries=first.entries)
    assert entry_of(first, november).closed_by == y25.id
    again = build_payment_record([december, november], *Y26, statements=[y25, y26], chain=y26.chain, plan_soll=SOLL7200,
                                 unit_owners={OWNER: True})
    assert (entry_of(again, november).role, entry_of(again, november).closed_by) == (CARRIED, y25.id)


def _years_of_row_21k(storno_of="november"):
    """2025 closed without the November payment; 2026 carried it (and named the root of 2025); 2027 took the Storno of `storno_of`
    back. (the rows, the statements 2025, 2026 and 2027 as they were frozen, the Storno)"""
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    q = storno({"november": november, "december": december}[storno_of], "2027-02-10T13:00")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    first = build_payment_record([december, november], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y26 = statement(Y26, "2026-12-20", "m4.19.0", soll="7200.00", entries=first.entries)
    second = build_payment_record([december, november, q], *Y27, statements=[y25, y26], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y27 = statement(Y27, "2027-03-20", "m4.19.0", soll="7200.00", entries=second.entries)
    return december, november, q, (y25, y26, y27)


def test_the_correction_of_the_year_that_carried_a_payment_keeps_it_and_names_the_same_root_when_a_later_year_took_its_storno_back():
    # row 21k: 2026 carried the November payment (600,00, value date 20.11.2025, booked 01.03.2026) and named the root of 2025; the
    # payment is reversed on 10.02.2027 and 2027 takes it back. The correction 2026' keeps the payment (`kept`, its Storno is held by
    # another chain), counts the 600,00 as before, and names the root of 2025 again: the key comes from the late step, not from 2026
    december, november, q, (y25, y26, y27) = _years_of_row_21k()
    assert [e.closed_by for e in y26.entries if e.movement_id == november.id] == [y25.id]       # what 2026 froze
    for given in ([y25, y26, y27], [y27, y26, y25]):
        corrected = build_payment_record([december, november, q], *Y26, statements=given, chain=y26.chain, plan_soll=SOLL7200,
                                         unit_owners={OWNER: True})
        kept = entry_of(corrected, november)
        assert (kept.role, str(kept.cash), kept.closed_by) == (KEPT, "600.00", y25.id)
        assert row_of(corrected, november)["closed_by"] == str(y25.id) and set(row_of(corrected, november)) == KEYS | {"closed_by"}
        assert str(corrected.paid(OWNER)) == "600.00"       # the kept payment is still counted by 2026' (no January and February here)
        assert [e.movement_id for e in corrected.entries] == [november.id]


def test_a_storno_of_another_payment_leaves_the_late_payment_carried_by_the_correction_and_named_all_the_same():
    # the Storno of the December payment (not of the late one): 2026' counts the November payment as `carried`, with its key as before
    december, november, q, (y25, y26, y27) = _years_of_row_21k("december")
    corrected = build_payment_record([december, november, q], *Y26, statements=[y25, y26, y27], chain=y26.chain,
                                     plan_soll=SOLL7200, unit_owners={OWNER: True})
    late = entry_of(corrected, november)
    assert (late.role, str(late.cash), late.closed_by) == (CARRIED, "600.00", y25.id)


def test_a_kept_payment_of_its_own_period_is_no_late_one_and_names_no_year(monkeypatch):
    # row 3: the December payment, received by 2025 and reversed on 10.02.2026, is kept by the correction 2025' (2026 holds its Storno).
    # Its value date lies in the period, so the late step placed nothing: no key, though an older engine's root may fail to close a payment
    # of its own period (a year assigned without a month past a fiscal year end), which `late_root` would then name; the entry does not
    december = pay("2025-12-10", "2025-12-10")
    q = storno(december, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    first = build_payment_record([december, q], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y26 = statement(Y26, "2026-02-20", "m4.19.0", soll="7200.00", entries=first.entries)
    args = dict(statements=[y25, y26], chain=y25.chain, plan_soll=SOLL7200, unit_owners={OWNER: True})
    corrected = build_payment_record([december, q], *Y25, **args)
    assert [(e.role, e.closed_by) for e in corrected.entries] == [(KEPT, None)]
    assert all("closed_by" not in row for row in entries_payload(corrected.entries))
    monkeypatch.setattr(Placement, "late_root", lambda self, movement: y25)
    forced = build_payment_record([december, q], *Y25, **args)
    assert [(e.role, e.closed_by) for e in forced.entries] == [(KEPT, None)]


def test_a_payment_that_two_statements_passed_names_the_root_of_the_year_of_its_value_date():
    # T1: the payment of 20.12.2025 is counted by neither 2025 nor 2026 (both are closed without it) and lands in 2027; the year
    # that was closed without it is 2025, the year of its value date, not 2026 that it passed on the way
    december, other = pay("2025-12-10", "2025-12-10"), pay("2026-06-10", "2026-06-10")
    p = pay("2025-12-20", "2027-02-01")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    y26 = statement(Y26, "2027-01-20", "m4.19.0", soll="7200.00", entries=(entry(other, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, other, p], *Y27, statements=[y25, y26], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert (entry_of(record, p).role, str(entry_of(record, p).cash), entry_of(record, p).closed_by) == (CARRIED, "600.00", y25.id)


def test_a_late_share_at_cover_nothing_is_carried_with_its_whole_cash_and_names_the_year_it_was_paid_for():
    # row 30: Soll 12.000,00; 2025 Hausgeld 11.000,00 finalized; a share of 1.000,00 (value date 20.11.2025) is booked on 01.03.2026;
    # 2026 has Hausgeld 12.000,00, which covers its Soll, so the share is covered by nothing: cash 1.000,00, paid 0,00
    hausgeld, share, hausgeld26 = pay("2025-06-01", "2025-06-01", amount="11000.00"), pay(
        "2025-11-20", "2026-03-01", kind=RN, amount="1000.00"), pay("2026-03-05", "2026-03-05", amount="12000.00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(hausgeld, RECEIVED, "11000.00", "11000.00"),))
    record = build_payment_record([hausgeld, share, hausgeld26], *Y26, statements=[y25], plan_soll=SOLL12000, unit_owners={OWNER: True})
    late = entry_of(record, share)
    assert (late.role, str(late.cash), str(late.paid), str(late.out), late.closed_by) == (CARRIED, "1000.00", "0.00", "0.00", y25.id)
    assert str(record.paid(OWNER)) == "12000.00"


def test_a_late_share_partly_covered_names_the_year_and_keeps_its_cash_and_its_cover_apart():
    # Soll 12.000,00; 2026 Hausgeld 11.500,00 leaves 500,00: the share of 1.000,00 is carried with cash 1.000,00 and paid 500,00
    hausgeld, share, hausgeld26 = pay("2025-06-01", "2025-06-01", amount="11500.00"), pay(
        "2025-11-20", "2026-03-01", kind=RN, amount="1000.00"), pay("2026-03-05", "2026-03-05", amount="11500.00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", entries=(entry(hausgeld, RECEIVED, "11500.00", "11500.00"),))
    record = build_payment_record([hausgeld, share, hausgeld26], *Y26, statements=[y25], plan_soll=SOLL12000, unit_owners={OWNER: True})
    late = entry_of(record, share)
    assert (late.role, str(late.cash), str(late.paid), str(late.out), late.closed_by) == (CARRIED, "1000.00", "500.00", "500.00", y25.id)


def test_a_late_sonderzahlung_is_carried_by_its_levy_and_names_the_year():
    # a Sonderumlage payment of 1.000,00 (value date 15.11.2025) booked on 01.02.2026, after a 2025 of m4.19.0 (which has a levy block)
    december, levy = pay("2025-12-10", "2025-12-10"), pay("2025-11-15", "2026-02-01", kind=LEVY, amount="1000.00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, levy], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    late = entry_of(record, levy)
    assert (late.role, str(late.cash), str(late.levy), str(late.paid), late.closed_by) == (CARRIED, "1000.00", "1000.00", "0.00", y25.id)
    assert row_of(record, levy)["closed_by"] == str(y25.id)


def test_a_late_refund_counts_negative_and_names_the_root_that_closed_its_year():
    # a refund of 200,00 (outgoing, value date 05.12.2025) booked on 10.02.2026 after 2025 was finalized: 2026 counts it, cash -200,00,
    # and the entry names the statement that closed 2025 without it, like the entry of a late credit does (#1260)
    december, refund, january = pay("2025-12-10", "2025-12-10"), pay(
        "2025-12-05", "2026-02-10", amount="200.00", direction="OUT"), pay("2026-01-10", "2026-01-10")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, refund, january], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    late = entry_of(record, refund)
    assert (late.role, str(late.cash), str(late.paid), late.closed_by) == (CARRIED, "-200.00", "-200.00", y25.id)
    assert str(record.paid(OWNER)) == "400.00"          # 600,00 of January less the refund of 200,00: the counting is what it was
    assert row_of(record, refund)["closed_by"] == str(y25.id) and set(row_of(record, refund)) == KEYS | {"closed_by"}
    assert set(row_of(record, january)) == KEYS


def test_a_partial_refund_names_the_root_with_its_own_negative_cash():
    # 2025 holds the December payment of 600,00; 50,00 of it are paid back (value date 20.12.2025) and booked on 10.02.2026: cash -50,00
    december, refund = pay("2025-12-10", "2025-12-10"), pay("2025-12-20", "2026-02-10", amount="50.00", direction="OUT")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, refund], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    late = entry_of(record, refund)
    assert (late.role, str(late.cash), str(late.paid), late.closed_by) == (CARRIED, "-50.00", "-50.00", y25.id)
    assert str(record.paid(OWNER)) == "-50.00"


def test_a_late_refund_and_a_late_credit_of_one_owner_both_name_the_root_in_the_order_of_their_value_dates():
    # 2025 holds the December payment only; the November payment (20.11.2025) and a refund of 200,00 (05.12.2025) are both booked on
    # 01.03.2026: 2026 carries both, the credit +600,00 and the refund -200,00, and both name the statement that closed 2025
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    refund = pay("2025-12-05", "2026-03-01", amount="200.00", direction="OUT")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, november, refund], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert [(e.movement_id, e.role, str(e.cash), e.closed_by) for e in record.entries] == [
        (november.id, CARRIED, "600.00", y25.id), (refund.id, CARRIED, "-200.00", y25.id)]
    assert str(record.paid(OWNER)) == "400.00"


def test_a_refund_of_its_own_period_names_no_year():
    # received in its own period: the late step placed nothing, so the entry has the payload it always had
    inside = pay("2026-01-10", "2026-01-10", amount="200.00", direction="OUT")
    record = build_payment_record([inside], *Y26, statements=[], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert [(e.role, str(e.cash), e.closed_by) for e in record.entries] == [(RECEIVED, "-200.00", None)]
    assert all("closed_by" not in row for row in entries_payload(record.entries))


def test_a_late_refund_and_its_storno_in_the_same_statement_net_and_name_no_year():
    # a refund of 200,00 booked on 10.02.2026 after 2025 was finalized and reversed on 10.03.2026, before 2026 is finalized: the pair
    # nets in 2026 (both `netted`), so nothing is named and nothing is counted
    december, refund = pay("2025-12-10", "2025-12-10"), pay("2025-12-05", "2026-02-10", amount="200.00", direction="OUT")
    q = storno(refund, "2026-03-10")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, refund, q], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert [(e.role, str(e.cash), e.closed_by) for e in record.entries] == [("netted", "-200.00", None), ("netted", "200.00", None)]
    assert str(record.paid(OWNER)) == "0.00"
    assert all("closed_by" not in row for row in entries_payload(record.entries))


def _years_of_a_late_refund():
    """2025 closed without the refund of 200,00 (value date 05.12.2025); 2026 carried it (and named the root of 2025); 2027 took its
    Storno of 10.02.2027 back. (the rows, the refund, its Storno, the statements 2025, 2026 and 2027 as they were frozen)"""
    december, refund = pay("2025-12-10", "2025-12-10"), pay("2025-12-05", "2026-02-10", amount="200.00", direction="OUT")
    q = storno(refund, "2027-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    first = build_payment_record([december, refund], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y26 = statement(Y26, "2026-12-20", "m4.19.0", soll="7200.00", entries=first.entries)
    second = build_payment_record([december, refund, q], *Y27, statements=[y25, y26], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y27 = statement(Y27, "2027-03-20", "m4.19.0", soll="7200.00", entries=second.entries)
    return december, refund, q, (y25, y26, y27)


def test_the_correction_of_the_year_that_carried_a_late_refund_keeps_it_and_names_the_same_root_when_a_later_year_took_its_storno_back():
    # the refund of 200,00 is carried by 2026 and reversed on 10.02.2027: 2027 takes the Storno (+200,00), the correction 2026' keeps
    # the refund (`kept`, its Storno is held by another chain), counts -200,00 as before and names the root of 2025 again
    december, refund, q, (y25, y26, y27) = _years_of_a_late_refund()
    assert [e.closed_by for e in y26.entries if e.movement_id == refund.id] == [y25.id]
    # 2027 gives the refund back (+200,00) and names 2026, the statement that charged it, and no closed year of its own
    assert [(e.role, str(e.cash), e.charged_by, e.closed_by) for e in y27.entries if e.movement_id == q.id] == [
        (TAKEN_BACK, "200.00", (y26.id,), None)]
    corrected = build_payment_record([december, refund, q], *Y26, statements=[y25, y26, y27], chain=y26.chain, plan_soll=SOLL7200,
                                     unit_owners={OWNER: True})
    kept = entry_of(corrected, refund)
    assert (kept.role, str(kept.cash), kept.closed_by) == (KEPT, "-200.00", y25.id)
    assert row_of(corrected, refund)["closed_by"] == str(y25.id)
    assert str(corrected.paid(OWNER)) == "-200.00"


def test_a_late_payment_and_its_storno_in_the_same_statement_net_and_name_no_year():
    # row 22: the November payment booked on 01.03.2026 and reversed on 10.03.2026, before 2026 is finalized: both `netted`
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    q = storno(november, "2026-03-10")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, november, q], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert [(e.role, str(e.cash), e.closed_by) for e in record.entries if e.movement_id in (november.id, q.id)] == [
        ("netted", "600.00", None), ("netted", "-600.00", None)]
    assert all("closed_by" not in row for row in entries_payload(record.entries))


def test_a_late_payment_reversed_and_booked_again_in_the_same_statement_names_only_the_second_one():
    # chain: the November payment booked on 01.03.2026 is reversed on 10.03.2026 and booked again on 12.03.2026, all before 2026 is
    # finalized: the first pair nets (nothing), the second payment is carried and names the root of 2025
    december, first, again = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01"), pay("2025-11-20", "2026-03-12")
    q = storno(first, "2026-03-10")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    record = build_payment_record([december, first, q, again], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert [(e.movement_id, e.role, e.closed_by) for e in record.entries if e.movement_id != december.id] == [
        (first.id, "netted", None), (q.id, "netted", None), (again.id, CARRIED, y25.id)]
    assert str(record.paid(OWNER)) == "600.00"


def test_the_storno_of_a_carried_payment_in_a_later_statement_names_the_year_that_credited_it_not_a_closed_year():
    # 2026 carried the November payment (named 2025's root); it is reversed on 10.02.2027: 2027 takes it back and names 2026, the
    # statement that credited it (#1121), with no `closed_by` of its own; 2026 keeps what it froze
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    first = build_payment_record([december, november], *Y26, statements=[y25], plan_soll=SOLL7200, unit_owners={OWNER: True})
    y26 = statement(Y26, "2026-12-20", "m4.19.0", soll="7200.00", entries=first.entries)
    q = storno(november, "2027-02-10T13:00")
    record = build_payment_record([december, november, q], *Y27, statements=[y25, y26], plan_soll=SOLL7200, unit_owners={OWNER: True})
    taken = entry_of(record, q)
    assert (taken.role, str(taken.cash), str(taken.paid), taken.credited_by, taken.closed_by) == (
        TAKEN_BACK, "-600.00", "-600.00", (y26.id,), None)
    assert "closed_by" not in row_of(record, q)
    assert row_of(first, november)["closed_by"] == str(y25.id)


def test_a_payment_dated_in_the_period_or_in_a_year_without_statement_names_no_year():
    # received in its own period: no late step; value date in a year no statement closed: nothing was closed
    inside, before = pay("2026-01-10", "2026-01-10"), pay("2024-12-10", "2026-02-01")
    record = build_payment_record([inside, before], *Y26, statements=[], plan_soll=SOLL7200, unit_owners={OWNER: True})
    assert [(e.role, e.closed_by) for e in record.entries] == [(RECEIVED, None)]


def test_late_root_names_the_closing_root_only_for_a_payment_a_closed_year_left_out():
    december, november = pay("2025-12-10", "2025-12-10"), pay("2025-11-20", "2026-03-01")
    q = storno(december, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-02-15", "m4.19.0", soll="7200.00", entries=(entry(december, RECEIVED, "600.00", "600.00"),))
    reader = placement([y25], [december, november, q], period=Y26)
    assert reader.late_root(november) is y25            # the year was closed without it
    assert reader.late_root(december) is None           # the year counts it: nothing was left out
    assert reader.late_root(q) is None                  # a Storno lands by its booking day, not by a value date
    assert placement([], [december, november], period=Y26).late_root(november) is None      # no statement closed the year


def test_an_entry_without_a_closed_year_has_the_payload_it_always_had():
    # a record frozen before this key (every statement of m4.18.0 or older, a #907 catch-up included) and every other role: no key
    p = pay("2025-11-20", "2026-03-01")
    row = entries_payload([RecordEntry(OWNER, p.id, HV, CARRIED, D("600.00"), D("600.00"))])[0]
    assert set(row) == KEYS
    for role in (RECEIVED, NETTED, TAKEN_BACK, ROUNDING):
        named = RecordEntry(OWNER, p.id, HV, role, D("600.00"), D("600.00"), closed_by=uuid.uuid4())
        assert set(entries_payload([named])[0]) == KEYS, role          # only a carried or a kept entry freezes it
    kept = RecordEntry(OWNER, p.id, HV, KEPT, D("600.00"), D("600.00"), closed_by=uuid.uuid4())
    assert set(entries_payload([kept])[0]) == KEYS | {"closed_by"}
    assert set(entries_payload([RecordEntry(OWNER, p.id, HV, KEPT, D("600.00"), D("600.00"))])[0]) == KEYS
