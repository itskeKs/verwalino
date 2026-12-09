"""The parts of the payment record: `paid`, `levy` and `out` of every entry, and what an older statement is read as (#1119, ADR 0018).

Every expected figure is worked out by hand from the rules of the issue, never from the code: a Hausgeld payment is `paid` at its
cash and a Sonderzahlung `levy`; a reserve share that no pin took the place of shares what the Hausgeld leaves of the Soll unpaid
(`covered_reserve`), each share at most its cash, and what leaves the reserve for it (`out`) is `reserve_contribution_correction`,
each at most its `paid` and any excess on the last; a payer credited in full has `paid = out = cash`. A pinned entry takes the
negated parts that the other standing statements hold of its unit (a payment with its Storno), and an older statement is read
only for the owners whose split its ledger booked is what that rule gives over its holdings.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from app.engine.payment_placement import (
    PARTS, PENDING, R1, ROW, Ledger, Placement, RecordRefusal, Statement, allocate_split, cents,
)
from app.engine.payment_record import (
    TAKEN_BACK, RECEIVED, RecordEntry, build_payment_record, exactly_once, oracle, reproduce_record,
    unreproduced_fields,
)
from app.engine.payment_refusals import refusal_detail

pytestmark = pytest.mark.no_db

D = Decimal
OWNER = uuid.UUID(int=7)
HV, RN, LEVY = "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG"
Y25, Y26, Y27 = ((date(y, 1, 1), date(y, 12, 31)) for y in (2025, 2026, 2027))
Z = D("0.00")


def when(text: str) -> datetime:
    return datetime.fromisoformat(text if "T" in text else text + "T12:00").replace(tzinfo=timezone.utc)


def pay(value_date, booked, *, kind=HV, amount="600.00", direction="IN", assigned=None):
    year, month = assigned if assigned else (None, None)
    return SimpleNamespace(
        id=uuid.uuid4(), owner_profile_id=OWNER, payment_type=kind, direction=direction, amount=D(amount), period_year=year,
        period_month=month, value_date=date.fromisoformat(value_date), status="booked", booked_at=when(booked),
        reversed_by_id=None, reverses_id=None)


def storno(original, booked):
    row = SimpleNamespace(**{**vars(original), "id": uuid.uuid4(), "direction": "OUT" if original.direction == "IN" else "IN",
                             "booked_at": when(booked), "reversed_by_id": None, "reverses_id": original.id})
    original.reversed_by_id = row.id
    return row


def entry(movement, role, cash, paid="0.00", levy="0.00", out="0.00"):
    return RecordEntry(OWNER, movement.id, movement.payment_type, role, D(cash), D(paid), D(levy), D(out))


def statement(period, finalized, version, *, entries=None, paid=None, soll="12000.00", ledger=None, owners=None, chain=None):
    ident = uuid.uuid4()
    return Statement(period[0], period[1], when(finalized), version, paid=paid, plan_soll={OWNER: D(soll)}, id=ident,
                     chain=chain or ident, entries=entries, ledger=ledger, unit_owners=owners)


def placement(statements, rows, period=Y27, chain=None):
    return Placement(rows, statements, period, chain, reproduce=reproduce_record, unreproduced=unreproduced_fields)


# --------------------------------------------------------------------------------------------------------- the split rule
def test_the_shares_share_what_the_hausgeld_leaves_of_the_soll_each_at_most_its_cash_and_out_is_the_correction():
    # Soll 12.000, Hausgeld 11.000: 1.000 left, so a share of 600 and one of 400 are covered in full, and 1.000 leaves the reserve.
    paid, out = allocate_split([("a", D("600.00")), ("b", D("400.00"))], D("11000.00"), D("12000.00"), False, Z, Z)
    assert (paid, out) == ({"a": D("600.00"), "b": D("400.00")}, {"a": D("600.00"), "b": D("400.00")})
    # Hausgeld 11.500: 500 left; the first share takes it (cover order), the second is covered with nothing (row 28).
    paid, out = allocate_split([("a", D("600.00")), ("b", D("400.00"))], D("11500.00"), D("12000.00"), False, Z, Z)
    assert (paid, out) == ({"a": D("500.00"), "b": Z}, {"a": D("500.00")})
    # Hausgeld 12.000: nothing is left, nothing is covered, nothing leaves the reserve (row 30).
    assert allocate_split([("a", D("1000.00"))], D("12000.00"), D("12000.00"), False, Z, Z) == ({"a": Z}, {})


def test_what_the_reserve_part_of_the_hausgeld_exceeds_the_plan_by_leaves_the_reserve_too_on_the_last_share():
    # Covered 100, the Hausgeld contributed 500 to the reserve and the plan has none: 100 + 500 - 0 = 600 leaves, but the share
    # was paid 100, so the 500 more sit on the last (only) share.
    paid, out = allocate_split([("a", D("100.00"))], D("11900.00"), D("12000.00"), False, D("500.00"), Z)
    assert (paid, out) == ({"a": D("100.00")}, {"a": D("600.00")})
    # Two shares, covered 300: 200 and 100; the correction of 300 + 50 - 10 = 340 is 200 + 100, the 40 more go on the last.
    paid, out = allocate_split([("a", D("200.00")), ("b", D("400.00"))], D("11700.00"), D("12000.00"), False, D("50.00"), D("10.00"))
    assert (paid, out) == ({"a": D("200.00"), "b": D("100.00")}, {"a": D("200.00"), "b": D("140.00")})


def test_cents_by_hand_the_plan_part_of_seven_eightythirds():
    # L15: Soll 12.000,00, Hausgeld 10.800,01, a share of 1.200,00; the plan part is 7/83. The reserve part of the Hausgeld is
    # 10.800,01 x 7/83 = 910,8441 -> 910,84; the planned contribution 12.000 x 7/83 = 1.012,0482 -> 1.012,05; the cover is the
    # 1.199,99 the Hausgeld leaves; out = 1.199,99 + 910,84 - 1.012,05 = 1.098,78.
    hausgeld_share = cents(Fraction(D("10800.01")) * 7 / 83)
    planned = cents(Fraction(12000) * 7 / 83)
    assert (hausgeld_share, planned) == (D("910.84"), D("1012.05"))
    paid, out = allocate_split([("sh", D("1200.00"))], D("10800.01"), D("12000.00"), False, hausgeld_share, planned)
    assert (paid, out) == ({"sh": D("1199.99")}, {"sh": D("1098.78")})


@pytest.mark.parametrize("value,expected", [
    (Fraction(5, 1000), "0.01"), (Fraction(-5, 1000), "-0.01"), (Fraction(4, 1000), "0.00"), (Fraction(2, 3), "0.67"),
    (Fraction(-2, 3), "-0.67"), (Fraction(1234567, 1000), "1234.57"), (Fraction(0), "0.00")])
def test_an_exact_amount_is_rounded_once_to_the_cent_half_away_from_zero(value, expected):
    assert str(cents(value)) == expected


def test_a_payer_credited_in_full_has_paid_and_out_at_the_cash_of_each_share_with_its_sign():
    paid, out = allocate_split([("a", D("400.00")), ("b", D("-100.00"))], Z, Z, True, D("50.00"), D("10.00"))
    assert (paid, out) == ({"a": D("400.00"), "b": D("-100.00")}, {"a": D("400.00"), "b": D("-100.00")})


def test_no_soll_covers_nothing_and_a_negative_share_is_paid_nothing():
    assert allocate_split([("a", D("500.00"))], Z, None, False, Z, Z) == ({"a": Z}, {})
    # A refund of a share (the sign is negative): no cover, no out, and it does not lower what the positive ones are covered by
    assert allocate_split([("a", D("-100.00"))], D("11000.00"), D("12000.00"), False, Z, Z) == ({"a": Z}, {})


def test_the_record_gives_every_entry_its_parts_hausgeld_at_cash_levy_at_cash_the_share_by_the_split_rule():
    hausgeld, levy, share = pay("2026-02-01", "2026-02-01", amount="11000.00"), pay("2026-03-01", "2026-03-01", kind=LEVY, amount="500.00"), \
        pay("2026-04-01", "2026-04-01", kind=RN, amount="1000.00")
    record = build_payment_record([hausgeld, levy, share], *Y26, plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True},
                                  lam={hausgeld.id: D("1100.00")}, planned={OWNER: D("1200.00")})
    # the cover is the 1.000 the Hausgeld leaves; out = 1.000 + 1.100 (the reserve part of the Hausgeld) - 1.200 (planned) = 900
    assert [(e.type, str(e.cash), str(e.paid), str(e.levy), str(e.out)) for e in record.entries] == [
        (HV, "11000.00", "11000.00", "0.00", "0.00"), (RN, "1000.00", "1000.00", "0.00", "900.00"),
        (LEVY, "500.00", "0.00", "500.00", "0.00")]
    assert record.payload()[1]["out"] == "900.00"


# ----------------------------------------------------------------------------------------------- a pin against older statements
def _row16(older_ledger_split="1000.00", version="m4.17.0"):
    """Row 16: 2025 Hausgeld 11.000 and a share of 1.000 (Soll 12.000), the share reversed on 10.02.2026, read by 2026."""
    hausgeld, share = pay("2025-06-01", "2025-06-01", amount="11000.00"), pay("2025-11-20", "2025-11-20", kind=RN, amount="1000.00")
    q = storno(share, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", version, paid={OWNER: D("12000.00")}, ledger=Ledger(split={OWNER: D(older_ledger_split)}),
                    owners={OWNER: True})
    return [hausgeld, share, q], y25, q


def test_an_older_statement_whose_split_is_what_the_rule_gives_is_readable_and_the_take_back_takes_its_parts():
    rows, y25, q = _row16()
    record = build_payment_record(rows, *Y26, statements=[y25], plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True})
    assert [(e.role, str(e.cash), str(e.paid), str(e.out)) for e in record.entries if e.type == RN] == [
        (TAKEN_BACK, "-1000.00", "-1000.00", "-1000.00")]
    assert record.paid(OWNER) == D("-1000.00")


def test_an_older_statement_whose_ledger_booked_another_split_than_the_rule_refuses_the_take_back_naming_it():
    # v0.4.0 booked no split at all: the owner's share parts in it are unknown (L11), not zero
    rows, y25, q = _row16(older_ledger_split="0.00", version="m4.4.0")
    with pytest.raises(RecordRefusal) as refusal:
        build_payment_record(rows, *Y26, statements=[y25], plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True})
    assert (refusal.value.code, refusal.value.statement, refusal.value.reason) == (R1, y25, PARTS)
    detail = refusal_detail(refusal.value)
    assert detail["code"] == "weg_older_statement_correction_required" and detail["previous_period_start"] == "2025-01-01"
    assert "ihre Rücklagenbuchungen eine Zahlung anders aufteilen als ihre Zahlungsübersicht" in detail["message"]


def test_a_unit_that_an_unreadable_statement_holds_no_share_of_is_read_at_zero_not_refused():
    # unknown versus zero: v0.4.0's statement is unreadable for the shares of the owner, but a Hausgeld payment it holds has its
    # cash as parts, and a payment it does not count at all is provably not held
    hausgeld, p = pay("2025-06-01", "2025-06-01", amount="11000.00"), pay("2025-12-10", "2025-12-10")
    q = storno(p, "2026-02-10T13:00")
    share = pay("2025-11-20", "2025-11-20", kind=RN, amount="1000.00")
    y25 = statement(Y25, "2026-01-20", "m4.4.0", paid={OWNER: D("12000.00")}, ledger=Ledger(), owners={OWNER: True})
    record = build_payment_record([hausgeld, share, p, q], *Y26, statements=[y25], plan_soll={OWNER: D("12000.00")},
                                  unit_owners={OWNER: True})
    assert [(e.type, e.role, str(e.paid)) for e in record.entries] == [(HV, TAKEN_BACK, "-600.00")]


# --------------------------------------------------------------------------------------------------------- the late rows
def _late_row_world(listed_extra=False):
    """2025 (m4.17.0): Hausgeld 11.000 + a share of 1.000; the share is reversed in 2026, and the ledger of 2026 lists the Storno as
    a late booking and re-covers 2025: a late split row that puts 1.000 back into the reserve (`Ledger.late` holds what a row took
    out of the reserve, so -1.000)."""
    hausgeld, share = pay("2025-06-01", "2025-06-01", amount="11000.00"), pay("2025-11-20", "2025-11-20", kind=RN, amount="1000.00")
    q = storno(share, "2026-02-10T13:00")
    other = pay("2025-12-10", "2026-02-12", amount="300.00") if listed_extra else None
    y25 = statement(Y25, "2026-01-20", "m4.17.0", paid={OWNER: D("12000.00")}, ledger=Ledger(split={OWNER: D("1000.00")}),
                    owners={OWNER: True})
    listed = frozenset({q.id} | ({other.id} if other else set()))
    y26 = statement(Y26, "2026-12-20", "m4.17.0", paid={OWNER: D("0.00")}, owners={OWNER: True},
                    ledger=Ledger(late=((OWNER, date(2025, 12, 31), D("-1000.00")),), late_listed=listed))
    rows = [hausgeld, share, q] + ([other] if other else [])
    return rows, y25, y26, q, other


def test_a_late_split_row_of_exactly_one_unit_is_not_read_by_a_pin_unless_its_statement_counted_the_unit_itself():
    rows, y25, y26, q, _ = _late_row_world()
    reader = placement([y25, y26], rows)
    unit = reader.unit_of(q)
    # 2026 holds none of the unit (its engine counts q in 2025, the share's year): the row is not anchored and not read (the
    # reserve ledger of the next part books its counter-entry), so the unit holds what 2025 holds: paid 1.000, out 1.000
    assert reader.unit_parts(OWNER, unit, [y25, y26]) == (D("1000.00"), Z, D("1000.00"))
    assert [row[:3] for row in reader.late_attribution(y26)] == [(OWNER, frozenset({q.id}), D("-1000.00"))]


def test_an_anchored_late_row_is_part_of_the_out_of_its_unit_and_the_take_back_in_2027_has_out_zero():
    # L01: 2026 (a transition year, main's record) holds the Storno itself, cash -1.000 and paid 0, and its ledger puts the 1.000
    # of 2025 back into the reserve by a late row. The unit holds 2025's paid 1.000 and out 1.000, 2026's paid 0 and out 0 and the
    # row, -1.000 of out: so the take-back that 2027 books has paid -1.000 and out 0 (the reserve has the 1.000 back already)
    rows, y25, _, q, _ = _late_row_world()
    held = (RecordEntry(OWNER, q.id, RN, TAKEN_BACK, D("-1000.00"), D("0.00"), D("0.00"), None),)    # main's record froze no out
    y26 = Statement(*Y26, when("2026-12-20"), "m4.18.0", paid={OWNER: Z}, plan_soll={OWNER: D("12000.00")}, id=uuid.uuid4(),
                    chain=uuid.uuid4(), entries=held, unit_owners={OWNER: True},
                    ledger=Ledger(late=((OWNER, date(2025, 12, 31), D("-1000.00")),), late_listed=frozenset({q.id})))
    reader = placement([y25, y26], rows)
    assert reader.unit_parts(OWNER, reader.unit_of(q), [y25, y26]) == (D("1000.00"), Z, Z)
    record = build_payment_record(rows + [pay("2027-03-01", "2027-03-01", amount="12000.00")], *Y27, statements=[y25, y26],
                                  plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True})
    assert [(e.role, str(e.cash), str(e.paid), str(e.levy), str(e.out)) for e in record.entries if e.type == RN] == [
        (TAKEN_BACK, "0.00", "-1000.00", "0.00", "0.00")]


def test_a_late_row_of_several_units_cannot_be_attributed_and_the_pin_refuses_naming_its_statement():
    rows, y25, y26, q, other = _late_row_world(listed_extra=True)
    reader = placement([y25, y26], rows)
    with pytest.raises(Exception) as unknown:
        reader.unit_parts(OWNER, reader.unit_of(q), [y25, y26])
    assert unknown.value.refusal.reason == ROW and unknown.value.refusal.statement is y26
    detail = refusal_detail(unknown.value.refusal)
    assert "eine nachträgliche Buchung mehrerer Zahlungen in einem Betrag über die Rücklage verrechnet hat" in detail["message"]
    # the way out of the refusal names the year and the draft: the same message without a draft says that it is to be created
    assert "legen Sie für die Abrechnung 01.01.2026 bis 31.12.2026 einen Korrekturentwurf an" in detail["message"]


def test_the_refusal_of_a_pair_that_is_still_open_has_its_own_text():
    detail = refusal_detail(RecordRefusal(R1, statement(Y26, "2026-12-20", "m4.17.0"), reason=PENDING))
    assert "ihr Teil einer stornierten Zahlung noch offen ist" in detail["message"]


# --------------------------------------------------------------------------------------------------- R4: the older year to correct
Y24, Y28 = ((date(y, 1, 1), date(y, 12, 31)) for y in (2024, 2028))
PLAN = {OWNER: D("12000.00")}


def _netted_pair_world(direction="IN", late_years=(2026,), listed=("sh", "q", "other")):
    """A Rücklagenanteil of 1.000 (a refund for `direction` OUT) of December 2024 that is booked for January 2025 after 2024 was
    finalized, and its Storno on the same day. 2025 (m4.10.0) holds both halves, and its correction 2025' (this engine) counts the pair
    netted. Each year of `late_years` (m4.10.0) books one late split row for 2024 that lists `listed` of the late payments of 2024
    (the pair and `other`, 400,00 of July 2024): a row of several units, so the part of the pair that the row holds cannot be
    attributed. Returns (rows, statements by name, the pair, `other`)."""
    sh = pay("2024-12-10", "2025-06-01", kind=RN, amount="1000.00", direction=direction, assigned=(2025, 1))
    q = storno(sh, "2025-06-01T12:00")
    other = pay("2024-07-10", "2026-01-10", kind=RN, amount="400.00", assigned=(2024, 7))
    names = {"sh": sh, "q": q, "other": other}
    cash = D("1000.00") if direction == "IN" else D("-1000.00")
    root25 = statement(Y25, "2025-06-02", "m4.10.0")
    held = (entry(sh, "netted", cash), entry(q, "netted", -cash))
    statements = {"y24": statement(Y24, "2025-02-01", "m4.10.0"), "y25": root25,
                  "y25c": Statement(*Y25, when("2026-03-01"), "m4.19.0", paid={OWNER: Z}, plan_soll=PLAN, id=uuid.uuid4(),
                                    chain=root25.chain, entries=held, unit_owners={OWNER: True}, ledger=Ledger())}
    for year in late_years:
        statements[f"y{year % 100}"] = statement(
            ((date(year, 1, 1), date(year, 12, 31))), f"{year}-02-01", "m4.10.0", chain=None,
            ledger=Ledger(late=((OWNER, date(2024, 12, 31), D("400.00")),), late_listed=frozenset(names[n].id for n in listed)))
    return [sh, q, other], statements, (sh, q), other


def _record(rows, statements, period, chain=None):
    return build_payment_record(rows, *period, statements=list(statements.values()), chain=chain, plan_soll=PLAN,
                                unit_owners={OWNER: True})


def _refused(rows, statements, period, chain=None):
    with pytest.raises(RecordRefusal) as refusal:
        _record(rows, statements, period, chain)
    return refusal.value


@pytest.mark.parametrize("direction", ["IN", "OUT"])
def test_a_netted_pair_whose_part_a_late_row_of_several_units_holds_makes_every_other_year_wait_for_that_year(direction):
    # By hand: the pair nets in 2025' (cash 1.000 and -1.000), but what 2026's late split row took out of the reserve cannot be told
    # to the pair or to `other`, so the pair's `out` is open: 2025' counts it by its own rule (deferred, nothing pinned) and no
    # new year and no further correction of a statement of this engine may be finalized before 2026 is corrected, whichever way
    # the pair was booked (R4). A correction of a year an older engine finalized is a step on the way out and is not refused.
    rows, statements, (sh, q), other = _netted_pair_world(direction)
    reader = placement(list(statements.values()), rows, period=Y27)
    pinned, deferred = reader.pins_of(statements["y25c"])
    assert pinned == set() and deferred == {sh.id: statements["y26"], q.id: statements["y26"]}
    for period, chain in ((Y27, None), (Y28, None), (Y25, statements["y25"].chain)):
        refusal = _refused(rows, statements, period, chain)
        assert (refusal.code, refusal.reason, refusal.statement, refusal.owner_id) == (R1, PENDING, statements["y26"], OWNER)
    _record(rows, statements, Y24, statements["y24"].chain)
    # the way out: the correction of 2026 is not refused, and the year after it computes once 2026 stands corrected (its
    # correction drops the late row: the pair is then pinned to what the others hold of it, nothing)
    _record(rows, statements, Y26, statements["y26"].chain)
    corrected = Statement(*Y26, when("2026-05-02"), "m4.19.0", paid={OWNER: Z}, plan_soll=PLAN, id=uuid.uuid4(),
                          chain=statements["y26"].chain, entries=(), unit_owners={OWNER: True}, ledger=Ledger())
    statements["y26c"] = corrected
    reader = placement(list(statements.values()), rows, period=Y27)
    assert reader.pins_of(statements["y25c"])[0] == {sh.id, q.id} and reader.deferred_of(statements["y25c"]) == set()
    assert [(e.movement_id, e.role, str(e.paid), str(e.out)) for e in _record(rows, statements, Y27).entries] == [
        (other.id, "carried", "400.00", "400.00")]


@pytest.mark.parametrize("listed", [("sh", "other"), ("q", "other"), ("sh", "q", "other")])
def test_it_does_not_matter_which_half_of_the_pair_the_late_row_lists(listed):
    # one half of a unit in the row's payments is enough: the row names the unit together with another one
    rows, statements, _, _ = _netted_pair_world(listed=listed)
    refusal = _refused(rows, statements, Y27)
    assert (refusal.reason, refusal.statement) == (PENDING, statements["y26"])


def test_a_late_row_of_exactly_the_pair_leaves_nothing_open_and_no_year_waits():
    # unknown versus zero: a row that lists only the pair is attributed to it (and not read by a pin: not anchored), so the pair is
    # pinned, not deferred, and nothing waits
    rows, statements, (sh, q), other = _netted_pair_world(listed=("sh", "q"))
    reader = placement(list(statements.values()), rows, period=Y27)
    assert reader.pins_of(statements["y25c"])[0] == {sh.id, q.id} and reader.deferred_of(statements["y25c"]) == set()
    assert [str(e.paid) for e in _record(rows, statements, Y27).entries] == ["400.00"]


def test_an_older_year_that_is_unreadable_for_the_owner_but_holds_nothing_of_the_pair_makes_no_year_wait():
    # unknown versus zero, on the split: 2026 booked another split than the rule gives for its share (unreadable for the owner) and
    # lists no late row; it holds nothing of the pair, so it is read at zero and the pair is pinned
    rows, statements, (sh, q), other = _netted_pair_world(late_years=())
    mine = pay("2026-03-01", "2026-03-01", kind=RN, amount="400.00")
    statements["y26"] = statement(Y26, "2026-12-20", "m4.10.0", ledger=Ledger(split={OWNER: D("999.00")}))
    reader = placement(list(statements.values()), rows + [mine], period=Y27)
    assert reader.pins_of(statements["y25c"])[0] == {sh.id, q.id} and reader.deferred_of(statements["y25c"]) == set()
    _record(rows + [mine], statements, Y27)


def test_two_older_years_that_cannot_be_read_are_named_in_the_order_of_their_periods_and_corrected_in_any_order():
    # 2026 and 2027 both book a late row of several units for the pair: the pair waits for 2026 first, then for 2027 once 2026
    # stands corrected; the correction of either year is a step on the way out and is never refused (review round 2)
    rows, statements, (sh, q), other = _netted_pair_world(late_years=(2026, 2027))
    assert _refused(rows, statements, Y28).statement is statements["y26"]
    _record(rows, statements, Y27, statements["y27"].chain)
    _record(rows, statements, Y26, statements["y26"].chain)

    def corrected(period, chain, finalized):
        return Statement(*period, when(finalized), "m4.19.0", paid={OWNER: Z}, plan_soll=PLAN, id=uuid.uuid4(), chain=chain,
                         entries=(), unit_owners={OWNER: True}, ledger=Ledger())

    later_first = {**statements, "y27c": corrected(Y27, statements["y27"].chain, "2027-05-02")}
    assert _refused(rows, later_first, Y28).statement is statements["y26"]
    _record(rows, later_first, Y26, statements["y26"].chain)
    statements["y26c"] = corrected(Y26, statements["y26"].chain, "2026-05-02")
    assert _refused(rows, statements, Y28).statement is statements["y27"]
    _record(rows, statements, Y27, statements["y27"].chain)


# ------------------------------------------------------------------------------------------------------- the paid-only take-back
def _l01_world():
    """L01: 2025 (m4.10.0) credits a share of 1.000 (paid 1.000, out 1.000); 2026 (m4.18.0 of main, a transition year) takes the Storno
    back in cash (cash -1.000, paid 0) and puts the 1.000 back into the reserve by a late row. The pair nets in cash and not in
    `paid`, so 2027 takes back 1.000 of `paid` with a cash of 0 and an out of 0."""
    hausgeld, share = pay("2025-06-01", "2025-06-01", amount="11000.00"), pay("2025-11-20", "2025-11-20", kind=RN, amount="1000.00")
    q = storno(share, "2026-02-10T13:00")
    y25 = statement(Y25, "2026-01-20", "m4.10.0", paid={OWNER: D("12000.00")}, ledger=Ledger(split={OWNER: D("1000.00")}))
    held = (RecordEntry(OWNER, q.id, RN, TAKEN_BACK, D("-1000.00"), D("0.00"), D("0.00"), None),)
    y26 = Statement(*Y26, when("2026-12-20"), "m4.18.0", paid={OWNER: Z}, plan_soll={OWNER: D("12000.00")}, id=uuid.uuid4(),
                    chain=uuid.uuid4(), entries=held, unit_owners={OWNER: True},
                    ledger=Ledger(late=((OWNER, date(2025, 12, 31), D("-1000.00")),), late_listed=frozenset({q.id})))
    return [hausgeld, share, q], y25, y26, q


def test_a_storno_that_an_older_statement_took_back_in_cash_only_is_taken_back_in_paid_with_cash_zero():
    rows, y25, y26, q = _l01_world()
    record = build_payment_record(rows + [pay("2027-03-01", "2027-03-01", amount="12000.00")], *Y27, statements=[y25, y26],
                                  plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True})
    assert [(e.role, str(e.cash), str(e.paid), str(e.levy), str(e.out)) for e in record.entries if e.type == RN] == [
        (TAKEN_BACK, "0.00", "-1000.00", "0.00", "0.00")]
    assert record.paid(OWNER) == D("11000.00")        # 12.000 of Hausgeld, 1.000 taken back (the table: 12.000 / 12.000 / 11.000)
    # the entry is stored although its cash is nothing (its paid is not), and it counts the Storno for the statement's chain
    assert [e.cash for e in record.entries if e.movement_id == q.id] == [Z]


def test_nothing_is_taken_back_in_paid_when_the_pair_netted_inside_one_statement_or_the_paid_nets():
    # both halves in one statement (2026 holds the share and its Storno): that statement credited nothing, no take-back
    rows, y25, y26, q = _l01_world()
    share = rows[1]
    both = (RecordEntry(OWNER, share.id, RN, "netted", D("1000.00"), D("0.00"), D("0.00"), None),
            RecordEntry(OWNER, q.id, RN, "netted", D("-1000.00"), D("0.00"), D("0.00"), None))
    netted = Statement(*Y26, when("2026-12-20"), "m4.18.0", paid={OWNER: Z}, plan_soll={OWNER: D("12000.00")}, id=uuid.uuid4(),
                       chain=uuid.uuid4(), entries=both, unit_owners={OWNER: True})
    record = build_payment_record(rows, *Y27, statements=[netted], plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True})
    assert record.entries == ()


# ------------------------------------------------------------------------------------------------------ the invariant and the oracle
def _pair(p_paid, q_paid, p_out, q_out):
    payment = pay("2025-11-20", "2025-11-20", kind=RN, amount="1000.00")
    q = storno(payment, "2026-02-10T13:00")
    a = statement(Y25, "2026-01-20", "m4.19.0", paid={OWNER: D(p_paid)}, entries=(entry(payment, RECEIVED, "1000.00", p_paid, out=p_out),))
    b = statement(Y26, "2026-12-20", "m4.19.0", paid={OWNER: D(q_paid)}, entries=(entry(q, TAKEN_BACK, "-1000.00", q_paid, out=q_out),))
    return [payment, q], [a, b]


def test_a_reversed_pair_nets_to_nothing_in_paid_and_in_out_over_the_standing_statements():
    rows, standing = _pair("1000.00", "-1000.00", "1000.00", "-1000.00")
    assert exactly_once(rows, standing, reader=placement(standing, rows)) == []
    # out is frozen as 0 on the take-back (or equal to paid where it is not): the pair does not net in out
    rows, standing = _pair("1000.00", "-1000.00", "1000.00", "0.00")
    found = exactly_once(rows, standing, reader=placement(standing, rows))
    assert len(found) == 1 and "does not net in its parts" in found[0] and "out 1000.00" in found[0]
    rows, standing = _pair("1000.00", "-500.00", "1000.00", "-1000.00")
    assert "paid 500.00" in exactly_once(rows, standing, reader=placement(standing, rows))[0]


def test_the_oracle_recomputes_the_split_of_a_statement_from_its_record_alone():
    hausgeld, share = pay("2026-02-01", "2026-02-01", amount="11500.00"), pay("2026-04-01", "2026-04-01", kind=RN, amount="1000.00")
    good = (entry(hausgeld, RECEIVED, "11500.00", "11500.00"), entry(share, RECEIVED, "1000.00", "500.00", out="500.00"))
    x = statement(Y26, "2026-12-20", "m4.19.0", entries=good)
    reader = placement([x], [hausgeld, share], period=Y27)
    assert oracle(x, reader) == []
    for wrong in (entry(share, RECEIVED, "1000.00", "1000.00", out="500.00"),      # a share paid beyond the cover
                  entry(share, RECEIVED, "1000.00", "500.00", out="0.00"),         # out never frozen
                  entry(share, RECEIVED, "1000.00", "500.00", out="1000.00")):     # out beyond what the rule gives
        x = statement(Y26, "2026-12-20", "m4.19.0", entries=(good[0], wrong))
        assert oracle(x, placement([x], [hausgeld, share], period=Y27))


def test_a_statement_that_froze_its_parts_is_read_through_its_record_and_not_through_the_late_rows_of_its_ledger():
    # the same 2026 with an `out` frozen on its entry (the record of the new engine): the take-back itself carries the out it
    # mirrors, so the late row of its ledger, which the older engine booked for the same thing, is no second part of the unit
    rows, y25, _, q, _ = _late_row_world()
    held = (RecordEntry(OWNER, q.id, RN, TAKEN_BACK, D("-1000.00"), D("-1000.00"), D("0.00"), D("-1000.00")),)
    y26 = Statement(*Y26, when("2026-12-20"), "m4.18.0", paid={OWNER: D("-1000.00")}, plan_soll={OWNER: D("12000.00")},
                    id=uuid.uuid4(), chain=uuid.uuid4(), entries=held, unit_owners={OWNER: True},
                    ledger=Ledger(late=((OWNER, date(2025, 12, 31), D("-1000.00")),), late_listed=frozenset({q.id})))
    reader = placement([y25, y26], rows)
    assert Placement.froze_parts(y26)
    assert reader.unit_parts(OWNER, reader.unit_of(q), [y25, y26]) == (Z, Z, Z)        # 1.000 - 1.000 each of paid and out


# ------------------------------------------------------------------------------------- a record without entries froze nothing
def _of_main(entries, ledger, *, paid=Z):
    """A statement of 2026 by the engine of `main` (m4.18.0, the record has an `out` only where it was frozen)."""
    return Statement(*Y26, when("2026-12-20"), "m4.18.0", paid={OWNER: paid}, plan_soll={OWNER: D("12000.00")}, id=uuid.uuid4(),
                     chain=uuid.uuid4(), entries=entries, unit_owners={OWNER: True}, ledger=ledger)


def _held(movement, out, cash="-1000.00", role=TAKEN_BACK):
    return RecordEntry(OWNER, movement.id, movement.payment_type, role, D(cash), D(cash), Z, None if out is None else D(out))


def _records_of_2026(q, other):
    """The records that 2026 may hold of the Storno `q` and of the late booking `other` (300,00): none at all (an older engine),
    none yet (no entries), every entry with its `out` frozen (0,00 is a frozen `out`), and one entry that froze none."""
    taken, rest = _held(q, "-1000.00"), _held(other, None, "300.00", "received")
    return {"older engine": None, "no entries": (), "all frozen": (taken,), "mixed": (taken, rest)}


@pytest.mark.parametrize("kind,froze", [("older engine", False), ("no entries", False), ("all frozen", True), ("mixed", False)])
def test_a_statement_froze_its_parts_only_where_it_holds_entries_and_each_of_them_carries_its_out(kind, froze):
    rows, _, y26, q, other = _late_row_world(listed_extra=True)
    assert Placement.froze_parts(_of_main(_records_of_2026(q, other)[kind], y26.ledger)) is froze


def test_an_out_of_zero_is_frozen_and_an_empty_list_is_no_record_of_one():
    rows, _, y26, q, other = _late_row_world()
    assert Placement.froze_parts(_of_main([_held(q, "0.00")], y26.ledger)) is True
    assert Placement.froze_parts(_of_main([], y26.ledger)) is False


@pytest.mark.parametrize("kind", ["older engine", "no entries", "mixed"])
def test_a_late_row_of_several_units_is_read_for_every_statement_that_froze_no_parts_and_refuses_the_pin(kind):
    # 2025 holds the share (paid 1.000, out 1.000), its Storno q is booked in 2026 and 2026's ledger books one late split row of
    # -1.000 for q and the late Hausgeld payment `other` together (a row of two units: what it took out of the reserve cannot be
    # told to either). 2026 holds no part of the unit of q that is frozen, so its row is read, cannot be attributed, and a pin of
    # the unit refuses naming 2026 (before the fix the row of a record without entries was not read and the pin gave 1.000/1.000)
    rows, y25, y26, q, other = _late_row_world(listed_extra=True)
    held = _of_main(_records_of_2026(q, other)[kind], y26.ledger)
    reader = placement([y25, held], rows)
    with pytest.raises(Exception) as unknown:
        reader.unit_parts(OWNER, reader.unit_of(q), [y25, held])
    assert unknown.value.refusal.reason == ROW and unknown.value.refusal.statement is held


def test_a_late_row_of_several_units_is_not_read_for_a_statement_that_froze_the_out_of_every_entry():
    rows, y25, y26, q, other = _late_row_world(listed_extra=True)
    held = _of_main(_records_of_2026(q, other)["all frozen"], y26.ledger)
    reader = placement([y25, held], rows)
    # the take-back itself carries the out it mirrors: 1.000 - 1.000 each of paid and out, and no row is attributed to anything
    assert reader.unit_parts(OWNER, reader.unit_of(q), [y25, held]) == (Z, Z, Z)


def test_a_late_row_of_exactly_one_unit_moves_no_figure_when_the_record_has_no_entries():
    # By hand, over three years: 2025 took 1.000 out of the reserve for the share, 2026's late row put 1.000 back (-1.000), and 2027
    # takes the Storno back (out -1.000) while its counter-entry books the row's 1.000 out again: 1.000 - 1.000 - 1.000 + 1.000 = 0
    # is what the reserve holds of the share, whether 2026 froze nothing (no entries) or never had a record. The row belongs to
    # the unit alone and 2026 holds none of it, so it is not part of the unit's out (not anchored) in either reading.
    rows, y25, y26, q, _ = _late_row_world()
    for entries in ((), None):
        held = _of_main(entries, y26.ledger)
        reader = placement([y25, held], rows)
        assert reader.unit_parts(OWNER, reader.unit_of(q), [y25, held]) == (D("1000.00"), Z, D("1000.00"))
        assert [row[:3] for row in reader.late_attribution(held)] == [(OWNER, frozenset({q.id}), D("-1000.00"))]
        record = build_payment_record(rows + [pay("2027-03-01", "2027-03-01", amount="12000.00")], *Y27, statements=[y25, held],
                                      plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True})
        assert [(e.role, str(e.cash), str(e.paid), str(e.out)) for e in record.entries if e.type == RN] == [
            (TAKEN_BACK, "-1000.00", "-1000.00", "-1000.00")]
        assert [counter[3] for counter in record.counters] == [D("-1000.00")]
        assert D("1000.00") + D("-1000.00") + D("-1000.00") - record.counters[0][3] == 0


def _share_beside_a_record_of_2025(kind):
    """2025 (m4.18.0) books a split of 1.000,00 for a Rücklagenanteil of 1.000,00 (its ledger lists the share, `lam`) that its
    record does not hold; the record is `kind`: none at all, no entries, or one Hausgeld payment of 2025 (11.000,00) with its `out`
    frozen. 2026 holds a Hausgeld payment of 11.000,00 (Soll 12.000,00) and carries the share."""
    share, hausgeld = pay("2025-11-20", "2025-11-20", kind=RN, amount="1000.00"), pay("2026-03-01", "2026-03-01", amount="11000.00")
    early = pay("2025-06-01", "2025-06-01", amount="11000.00")
    entries = {"older engine": None, "no entries": (), "all frozen": (_held(early, "0.00", "11000.00", RECEIVED),)}[kind]
    older = Statement(*Y25, when("2026-01-20"), "m4.18.0", paid={OWNER: Z}, plan_soll={OWNER: D("12000.00")}, id=uuid.uuid4(),
                      chain=uuid.uuid4(), entries=entries, unit_owners={OWNER: True},
                      ledger=Ledger(split={OWNER: D("1000.00")}, lam={share.id: D("1000.00")}))
    return older, lambda: build_payment_record(
        [early, share, hausgeld], *Y26, statements=[older], plan_soll={OWNER: D("12000.00")}, unit_owners={OWNER: True},
        lam={hausgeld.id: D("1100.00")}, planned={OWNER: D("1200.00")})


@pytest.mark.parametrize("kind", ["no entries", "older engine"])
def test_a_share_that_a_statement_without_frozen_parts_booked_a_split_for_is_not_carried_a_second_time(kind):
    # By hand: the Hausgeld of 11.000,00 leaves 1.000,00 of the Soll, so the carried share is covered in full (paid 1.000,00) and
    # leaves 1.000,00 + 1.100,00 (the reserve part of the Hausgeld) - 1.200,00 (planned) = 900,00 of the reserve. 2025's ledger took
    # 1.000,00 out of it for the same share already, so 1.900,00 would leave for a share of 1.000,00 (before the fix, when 2025's
    # record without entries counted as frozen and its split was not read). 2025's split cannot be read for the owner (its record
    # holds nothing of the share, the rule gives 0,00 for the 1.000,00 booked), so 2026 refuses naming it.
    older, record = _share_beside_a_record_of_2025(kind)
    with pytest.raises(RecordRefusal) as refusal:
        record()
    assert (refusal.value.code, refusal.value.statement, refusal.value.reason, refusal.value.owner_id) == (R1, older, PARTS, OWNER)


def test_a_share_beside_a_statement_that_froze_every_out_is_read_by_that_record_and_carried_as_before():
    _, record = _share_beside_a_record_of_2025("all frozen")
    assert [(e.role, str(e.cash), str(e.paid), str(e.out)) for e in record().entries if e.type == RN] == [
        ("carried", "1000.00", "1000.00", "900.00")]


def test_the_first_period_whose_root_froze_its_parts_skips_a_root_without_entries():
    # The Storno q is booked on 10.02.2026, so the walk starts at 2026: a root that froze its parts ends it
    # there, one that froze none (an older engine, no entries, an entry without `out`) hands it on to 2027, which has no root yet.
    rows, y25, y26, q, other = _late_row_world()
    records = {"older engine": None, "no entries": (), "no out": (_held(q, None),), "all frozen": (_held(q, "-1000.00"),)}
    for kind, entries in records.items():
        held = _of_main(entries, y26.ledger)
        assert placement([y25, held], rows)._t2(q) == (Y26 if kind == "all frozen" else Y27), kind
