"""Cash reserve development, cent rounding and deterministic planning."""
from datetime import date
from decimal import Decimal as D

import pytest

from app.engine.rounding import distribute_amount
from app.engine.reserve_ledger import (
    hausgeld_instalment_reserve, hausgeld_paid_month, money, planned_reserve_entries, reserve_totals,
)

pytestmark = pytest.mark.no_db


def test_commercial_rounding_and_signed_override_preserve_the_balance():
    assert money(D("1000.005")) == D("1000.01")
    totals = reserve_totals(D("20000"), D("6000"), D("8000"), D("-0.005"))
    assert totals["closing_balance"] == "17999.99"
    assert totals["overdrawn"] is False


def test_overdrawn_cash_reserve_is_flagged_without_clipping():
    assert reserve_totals(D("1"), D("0"), D("2"), D("0")) == {
        "opening_balance": "1.00", "contributions_total": "0.00",
        "withdrawals_total": "2.00", "overrides_total": "0.00",
        "late_cash_total": "0.00",
        "closing_balance": "-1.00", "overdrawn": True,
    }


def test_plan_is_split_by_frozen_owner_unit_weights_then_months():
    cells = [("u2", "o2", D("1")), ("u1", "o1", D("1")), ("u3", "o3", D("1"))]
    rows = planned_reserve_entries(D("1000"), cells, date(2025, 4, 1), date(2026, 3, 31))
    assert rows == planned_reserve_entries(D("1000"), list(reversed(cells)), date(2025, 4, 1), date(2026, 3, 31))
    assert len(rows) == 36
    assert sum((D(row["amount"]) for row in rows), D(0)) == D("1000.00")
    assert sum((D(row["amount"]) for row in rows if row["unit_id"] == "u1"), D(0)) == D("333.34")
    assert rows[-1]["date"] == "2026-03-01"


@pytest.mark.parametrize("start,end,dates", [
    (date(2025, 7, 1), date(2025, 9, 30), ["2025-07-01", "2025-08-01", "2025-09-01"]),
    (date(2025, 7, 1), date(2025, 7, 31), ["2025-07-01"]),
    (date(2025, 11, 15), date(2026, 2, 14), ["2025-11-15", "2025-12-15", "2026-01-15", "2026-02-14"]),
    # The last month is only partly covered: its row is dated no later than the plan end.
    (date(2025, 7, 15), date(2025, 9, 10), ["2025-07-15", "2025-08-15", "2025-09-10"]),
    (date(2025, 7, 15), date(2025, 7, 15), ["2025-07-15"]),
    # A start day that a shorter month does not have is clamped to that month's last day.
    (date(2025, 1, 31), date(2025, 4, 30), ["2025-01-31", "2025-02-28", "2025-03-31", "2025-04-30"]),
])
def test_a_short_plan_schedules_its_planned_reserve_only_in_its_own_months(start, end, dates):
    # The one owner's reserve share of 1,000.01 is scheduled over the plan's months, the first
    # months carry the spare cents, and no row is dated after the plan end (#602).
    rows = planned_reserve_entries(D("1000.01"), [("u1", "o1", D("1"))], start, end)
    assert [row["date"] for row in rows] == dates
    assert max(row["date"] for row in rows) <= str(end)
    assert sum((D(row["amount"]) for row in rows), D(0)) == D("1000.01")
    amounts = [D(row["amount"]) for row in rows]
    assert amounts == sorted(amounts, reverse=True) and max(amounts) - min(amounts) <= D("0.01")


def test_a_three_month_plan_schedules_three_equal_reserve_instalments():
    rows = planned_reserve_entries(D("1200.00"), [("u1", "o1", D("1"))], date(2025, 7, 1), date(2025, 9, 30))
    assert [(row["date"], row["amount"]) for row in rows] == [
        ("2025-07-01", "400.00"), ("2025-08-01", "400.00"), ("2025-09-01", "400.00")]


def test_a_plan_of_twelve_months_keeps_twelve_reserve_instalments():
    rows = planned_reserve_entries(D("1200.00"), [("u1", "o1", D("1"))], date(2025, 7, 15), date(2026, 7, 14))
    # Twelve months from the 15th: the twelfth row falls on 15.06., inside the plan.
    assert [row["date"] for row in rows][0] == "2025-07-15" and rows[-1]["date"] == "2026-06-15"
    assert len(rows) == 12 and {row["amount"] for row in rows} == {"100.00"}


@pytest.mark.parametrize("amount", [D("NaN"), D("Infinity")])
def test_nonfinite_money_is_rejected(amount):
    with pytest.raises(ValueError):
        money(amount)



def test_late_cash_is_a_separate_signed_balance_component():
    totals = reserve_totals(D('26000'), D('0'), D('0'), D('0'), D('999'))
    assert totals['closing_balance'] == '26999.00'
    assert totals['contributions_total'] == '0.00'
    assert totals['late_cash_total'] == '999.00'



def test_asset_report_lists_late_cash_after_opening_balance():
    from app.engine.vermoegensbericht import build_vermoegensbericht
    from app.engine.types import VermoegensberichtInput, ReserveInput, PropertyInput
    result = build_vermoegensbericht(VermoegensberichtInput(
        period_start=date(2026, 1, 1), period_end=date(2026, 12, 31),
        property=PropertyInput(id='synthetic', name='Synthetic WEG', management_type='WEG'),
        reserve=ReserveInput(opening_balance=D('100'), withdrawals_total=D('0'), late_cash_total=D('10')),
        reserve_contributions_total=D('0'), bank_balances=(), receivables=(), payables=()))
    lines = sorted(result.lines, key=lambda row: row.sort_order)
    assert lines[0].line_type == 'RESERVE_OPENING'
    assert lines[1].label == 'Nachträgliche Buchungen zum abgeschlossenen Jahr'


@pytest.mark.parametrize('corrections,note', [
    ('500.00', 'Anfangsbestand laut Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: 500,00 €'),
    ('-4000.00', 'Anfangsbestand laut Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: -4.000,00 €'),
    ('0.00', 'Anfangsbestand laut Rücklagenbuch'),
    (None, 'Anfangsbestand laut Rücklagenbuch'),
])
def test_the_asset_report_names_the_adjustment_of_its_opening_as_the_statement_does(corrections, note):
    # A Vermögensbericht of a year without Jahresabrechnung computes its ledger from the record (#1120), whose opening may hold an
    # adjustment from corrections of earlier statements (`opening_corrections`): its line „Erhaltungsruecklage Anfangsbestand“, on
    # the page and in the PDF, names it with its sign in the words of the statement's line; a ledger without it (an older engine,
    # or no adjustment) keeps the note it had.
    from app.engine.vermoegensbericht import build_vermoegensbericht
    from app.engine.types import VermoegensberichtInput, ReserveInput, PropertyInput
    result = build_vermoegensbericht(VermoegensberichtInput(
        period_start=date(2027, 1, 1), period_end=date(2027, 12, 31),
        property=PropertyInput(id='synthetic', name='Synthetic WEG', management_type='WEG'),
        reserve=ReserveInput(opening_balance=D('500'), withdrawals_total=D('0')), reserve_contributions_total=D('0'),
        bank_balances=(), receivables=(), payables=(),
        reserve_ledger={} if corrections is None else {'opening_corrections': corrections}))
    opening = next(line for line in result.lines if line.line_type == 'RESERVE_OPENING')
    assert (opening.amount, opening.note) == (D('500.00'), note)


def test_asset_report_selects_late_cash_and_adjustments_by_structured_type():
    from dataclasses import replace
    from types import SimpleNamespace
    from app.engine.vermoegensbericht import build_vermoegensbericht
    from app.engine.types import VermoegensberichtInput, ReserveInput, PropertyInput
    from app.services.vermoegensbericht_pdf import build_vermoegensbericht_html
    result = build_vermoegensbericht(VermoegensberichtInput(
        period_start=date(2026, 1, 1), period_end=date(2026, 12, 31),
        property=PropertyInput(id='synthetic', name='Synthetic WEG', management_type='WEG'),
        reserve=ReserveInput(opening_balance=D('26000'), withdrawals_total=D('0'), late_cash_total=D('999'), overrides_total=D('-99')),
        reserve_contributions_total=D('0'), bank_balances=(), receivables=(), payables=()))
    # Changing human-readable notes must not change financial row selection.
    lines = [replace(line, note='Reviewed cash component') for line in result.lines]
    run = SimpleNamespace(period_start=date(2026, 1, 1), period_end=date(2026, 12, 31),
                          snapshot_sha256=None, snapshot_payload=None)
    html = build_vermoegensbericht_html(run, lines)
    assert 'Nachträgliche Buchungen zum abgeschlossenen Jahr' in html
    assert '999,00 EUR' in html and '-99,00 EUR' in html and '26.900,00 EUR' in html
    closing = next(line for line in result.lines if line.line_type == 'RESERVE_CLOSING')
    assert 'Korrekturen' in closing.note and 'Nachträgliche Buchungen' in closing.note


# ---------------------------------------------------------------------------------------------------------------
# A Hausgeld payment of exactly one instalment carries the plan's reserve instalment of its month (#1156)
# ---------------------------------------------------------------------------------------------------------------
YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def lines(*rows):
    """Plan cells as the reserve ledger reads them: (unit, owner, reserve, annual Hausgeld)."""
    return ([{"unit_id": u, "owner_profile_id": o, "amount": reserve} for u, o, reserve, _ in rows],
            [{"unit_id": u, "owner_profile_id": o, "annual_advance": hausgeld} for u, o, _, hausgeld in rows])


def instalment(cash, payer, units, cells, month):
    """The reserve instalment of `cash` paid for `month` of the plan year 2025."""
    return hausgeld_instalment_reserve(D(cash), payer, set(units), *cells, *YEAR, 2025, month)


def test_the_twelve_instalments_of_a_year_carry_the_yearly_reserve_cut_by_hand_in_the_order_of_the_plan():
    # 1000.00 / 12 = 83.3333...: twelve whole cents of 83.33 are 999.96, the 0.04 left are four cents, one for each of the
    # first four instalments (ties go to the earlier month, as in the plan's own instalments).
    cells = lines(("u1", "o1", "1000.00", "12000.00"))
    shares = [instalment("1000.00", "o1", ["u1"], cells, month) for month in range(1, 13)]
    assert shares == [D("83.34")] * 4 + [D("83.33")] * 8
    assert sum(shares) == D("1000.00")


def test_a_refund_of_exactly_an_instalment_takes_back_exactly_its_reserve_instalment():
    cells = lines(("u1", "o1", "1000.00", "12000.00"))
    assert instalment("-1000.00", "o1", ["u1"], cells, 1) == D("-83.34")
    assert instalment("-1000.00", "o1", ["u1"], cells, 5) == D("-83.33")


@pytest.mark.parametrize("cash", ["500.00", "1000.01", "999.99", "2000.00", "12000.00", "-500.00"])
def test_any_other_amount_than_the_instalment_keeps_the_ratio_of_the_whole_year(cash):
    assert instalment(cash, "o1", ["u1"], lines(("u1", "o1", "1000.00", "12000.00")), 1) is None


@pytest.mark.parametrize("year,month", [(2024, 12), (2026, 1)])
def test_a_month_that_is_no_instalment_of_the_plan_keeps_the_ratio_of_the_whole_year(year, month):
    cells = lines(("u1", "o1", "1000.00", "12000.00"))
    assert hausgeld_instalment_reserve(D("1000.00"), "o1", {"u1"}, *cells, *YEAR, year, month) is None


def test_a_plan_of_three_months_has_one_instalment_per_month_and_no_other_month():
    # Advance 3,100.00 = 1,033.34 + 1,033.33 + 1,033.33, reserve 100.00 = 33.34 + 33.33 + 33.33.
    cells = lines(("u1", "o1", "100.00", "3100.00"))
    period = (date(2025, 7, 1), date(2025, 9, 30))
    assert [hausgeld_instalment_reserve(D(cash), "o1", {"u1"}, *cells, *period, 2025, month)
            for cash, month in (("1033.34", 7), ("1033.33", 8), ("1033.33", 9))] == [D("33.34"), D("33.33"), D("33.33")]
    assert hausgeld_instalment_reserve(D("1033.33"), "o1", {"u1"}, *cells, *period, 2025, 7) is None  # July's is 1,033.34
    for year, month in ((2025, 6), (2025, 10)):
        assert hausgeld_instalment_reserve(D("1033.34"), "o1", {"u1"}, *cells, *period, year, month) is None


def test_a_mid_month_year_has_twelve_instalments_and_the_thirteenth_month_has_none():
    cells = lines(("u1", "o1", "1000.00", "12000.00"))
    period = (date(2025, 3, 15), date(2026, 3, 14))
    assert hausgeld_instalment_reserve(D("1000.00"), "o1", {"u1"}, *cells, *period, 2025, 3) == D("83.34")
    assert hausgeld_instalment_reserve(D("1000.00"), "o1", {"u1"}, *cells, *period, 2026, 2) == D("83.33")
    assert hausgeld_instalment_reserve(D("1000.00"), "o1", {"u1"}, *cells, *period, 2026, 3) is None


def test_co_owners_carry_their_own_reserve_instalments_and_a_payer_without_a_line_the_units():
    # Unit u1 of A and B, 50 each: Hausgeld 6,000.00 and reserve 500.00 a year each, so 500.00 a month for each, of which
    # 41.67 in January to August and 41.66 in September to December (500.00 / 12 = 41.6666...: eight cents left).
    cells = lines(("u1", "A", "500.00", "6000.00"), ("u1", "B", "500.00", "6000.00"))
    own = [instalment("500.00", "A", ["u1"], cells, month) for month in range(1, 13)]
    assert own == [D("41.67")] * 8 + [D("41.66")] * 4 and sum(own) == D("500.00")
    # One co-owner paying the whole unit's 1,000.00, or a buyer who owns no line of the plan, carries both cells.
    assert instalment("1000.00", "A", ["u1"], cells, 1) == D("83.34")
    assert instalment("1000.00", "buyer", ["u1"], cells, 12) == D("83.32")
    assert instalment("500.00", "buyer", ["u1"], cells, 1) is None


def test_a_payer_of_two_units_pays_both_instalments_and_other_units_do_not_count():
    # Unit u1 (600): Hausgeld 7,200.00, reserve 600.00; u2 (400): Hausgeld 4,800.00, reserve 400.00; u3 of someone else.
    cells = lines(("u1", "o1", "600.00", "7200.00"), ("u2", "o1", "400.00", "4800.00"), ("u3", "o2", "999.00", "9999.00"))
    assert instalment("1000.00", "o1", ["u1", "u2"], cells, 1) == D("50.00") + D("33.34")
    assert instalment("600.00", "o1", ["u1"], cells, 1) == D("50.00")
    assert instalment("1000.00", "o1", ["u3"], cells, 1) is None  # the instalment of u3 is 833.25, not 1,000.00


def test_a_plan_without_reserve_has_a_zero_instalment_and_a_payer_of_no_plan_unit_has_none():
    # Zero is a known amount, not an unknown one: the payment is assigned and carries 0.00.
    assert instalment("1000.00", "o1", ["u1"], lines(("u1", "o1", "0.00", "12000.00")), 3) == D("0.00")
    assert hausgeld_instalment_reserve(D("1000.00"), "o1", {"u1"}, [], lines(("u1", "o1", "0.00", "12000.00"))[1], *YEAR, 2025, 3) == D("0.00")
    assert instalment("1000.00", "o1", ["u9"], lines(("u1", "o1", "1000.00", "12000.00")), 3) is None


@pytest.mark.parametrize("reserve,hausgeld,start,end", [
    ("1000.00", "12000.00", date(2025, 1, 1), date(2025, 12, 31)),
    ("1000.03", "9999.99", date(2025, 1, 1), date(2025, 12, 31)),
    ("0.07", "12.00", date(2025, 1, 1), date(2025, 12, 31)),
    ("100.00", "3100.00", date(2025, 7, 1), date(2025, 9, 30)),
    ("2399.99", "7777.77", date(2025, 3, 15), date(2026, 3, 14)),
], ids=["twelve-months", "odd-cents", "less-than-a-cent-a-month", "three-months", "mid-month-year"])
def test_paying_every_instalment_carries_the_whole_reserve_to_the_cent(reserve, hausgeld, start, end):
    cells = lines(("u1", "o1", reserve, hausgeld))
    count = min((end.year - start.year) * 12 + end.month - start.month + 1, 12)
    instalments = distribute_amount(D(hausgeld), [D(1)] * count)  # what the plan charges each month
    shares = [hausgeld_instalment_reserve(cash, "o1", {"u1"}, *cells, start, end,
              start.year + (start.month - 1 + k) // 12, (start.month - 1 + k) % 12 + 1) for k, cash in enumerate(instalments)]
    assert None not in shares
    assert sum(shares) == D(reserve)


@pytest.mark.parametrize("named,value_date,expected", [
    ((2025, 3), date(2025, 6, 2), (2025, 3)),
    ((None, None), date(2025, 6, 2), (2025, 6)),
    ((2025, None), date(2025, 6, 2), (2025, 6)),
    ((None, 3), date(2025, 6, 2), (2025, 6)),
    ((2024, 12), date(2025, 1, 10), (2024, 12)),
])
def test_a_hausgeld_payment_pays_the_month_it_names_else_the_month_of_its_value_date(named, value_date, expected):
    assert hausgeld_paid_month(*named, value_date) == expected


# ------------------------------------------------------------------------------------- the ledger of the record (#1120, R2)
# One owner, the statement of 2027 (`record_ledger` over its record) and the standing ledgers of 2025 and 2026 written out by hand:
# a share `p` of 1.000,00 dated 20.11.2025 and its Storno `q`. Each refusal names the older statement to correct first; the way out
# of each is a guard row (Q3m, L09: `tests/weg_record_rows.py`).
import uuid as _uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.engine.payment_placement import LISTED, OPENING, R1, Ledger, RecordRefusal
from app.engine.payment_record import RecordEntry
from app.engine.reserve_ledger import Booked, record_ledger

_OWNER = _uuid.UUID(int=0xABC0)
_START, _END = date(2027, 1, 1), date(2027, 12, 31)


def _at(day: str) -> datetime:
    return datetime.fromisoformat(day + "T12:00").replace(tzinfo=timezone.utc)


def _share(name: str, amount: str, value_date: str, booked: str, *, reverses=None, owner=_OWNER, kind="RUECKLAGENANTEIL"):
    return SimpleNamespace(id=_uuid.uuid5(_uuid.NAMESPACE_URL, name), owner_profile_id=owner, payment_type=kind,
                           direction="OUT" if amount.startswith("-") else "IN", amount=D(amount.lstrip("-")),
                           value_date=date.fromisoformat(value_date), booked_at=_at(booked), status="booked",
                           reverses_id=reverses.id if reverses is not None else None, reversed_by_id=None)


def _booked(year: int, finalized: str, version: str, cash: dict, *, opening="0.00", closing="0.00", members=None,
            typed=False, run_type="WEG_JAHRESABRECHNUNG") -> Booked:
    statement = SimpleNamespace(id=_uuid.uuid5(_uuid.NAMESPACE_URL, f"{year}/{finalized}"), period_start=date(year, 1, 1),
                                period_end=date(year, 12, 31), finalized_at=_at(finalized), engine_version=version,
                                run_type=run_type)
    ledger = Ledger(cash={m: D(a) for m, a in cash.items()}, opening=D(opening), closing=D(closing))
    members = members or ((_at(finalized), _at(finalized), D(closing)),)
    return Booked(statement, ledger, version >= "m4.19.0", _at(finalized), members[0][0], members, typed=typed)


def _ledger(movements, others, *, entries=(), counted=(), holders=None, members=()):
    return record_ledger(start=_START, end=_END, entries=entries, pinned=set(), in_full=set(), counters=(), kept=(),
                         holders=holders or {}, lam={}, movements=movements, others=others, members=members, counted=counted)


def _taken_back(q):
    return (RecordEntry(_OWNER, q.id, "RUECKLAGENANTEIL", "taken_back", D("0.00")),)


def test_r2_refuses_a_movement_the_other_ledgers_list_twice_and_names_the_older_one_that_lists_it_last():
    # clause 1: `p` is carried by 2027, but 2025' (an older correction) and 2026 both list it: 2.000,00 against its 1.000,00
    p = _share("p", "1000.00", "2025-11-20", "2026-02-01")
    y25, y26 = _booked(2025, "2026-04-01", "m4.17.0", {p.id: "1000.00"}), _booked(2026, "2026-03-20", "m4.17.0", {p.id: "1000.00"})
    with pytest.raises(RecordRefusal) as refused:
        _ledger([p], [y25, y26], counted={p.id})
    assert (refused.value.code, refused.value.reason, refused.value.statement.period_start.year) == (R1, LISTED, 2025)
    # listed once, or not at all: no refusal, and the row is what the others leave of its reserve cash
    assert _ledger([p], [y25], counted={p.id})[0] == []
    rows, _, _ = _ledger([p], [], counted={p.id})
    assert [(row["kind"], row["amount"]) for row in rows] == [("LATE_CASH", "1000.00")]


def test_r2_refuses_a_storno_whose_payment_is_listed_twice_or_whose_storno_is_listed_without_its_payment():
    p = _share("p", "1000.00", "2025-11-20", "2025-11-20")
    q = _share("q", "-1000.00", "2025-11-20", "2026-02-10", reverses=p)
    # clause 2, first half: the payment listed twice by the other ledgers (and once more it would be by this one)
    twice = [_booked(2025, "2026-01-20", "m4.17.0", {p.id: "1000.00"}), _booked(2026, "2026-12-20", "m4.17.0", {p.id: "1000.00"})]
    with pytest.raises(RecordRefusal) as refused:
        _ledger([p, q], twice, entries=_taken_back(q), counted={q.id})
    assert (refused.value.reason, refused.value.statement.period_start.year) == (LISTED, 2026)
    # clause 2, second half: the Storno listed by another ledger while no ledger lists its payment
    alone = [_booked(2026, "2026-12-20", "m4.17.0", {q.id: "-1000.00"})]
    with pytest.raises(RecordRefusal) as refused:
        _ledger([p, q], alone, entries=_taken_back(q), counted={q.id})
    assert (refused.value.reason, refused.value.statement.period_start.year) == (LISTED, 2026)
    # the payment listed once: the Storno takes it out once
    rows, _, _ = _ledger([p, q], twice[:1], entries=_taken_back(q), counted={q.id})
    assert [(row["payment_id"], row["amount"]) for row in rows] == [(str(q.id), "-1000.00")]


def test_r2_refuses_a_movement_an_older_record_holds_and_no_ledger_lists_unless_the_own_chain_listed_it():
    # clause 3: 2025 by an older engine holds `p` (its record counts it) but no standing ledger lists it (the gap of a
    # superseded root): listing it here would repair older data
    p = _share("p", "1000.00", "2025-11-20", "2025-11-20")
    y25 = _booked(2025, "2026-01-20", "m4.17.0", {})
    holders = {p.id: (y25.statement,)}
    with pytest.raises(RecordRefusal) as refused:
        _ledger([p], [y25], counted={p.id}, holders=holders)
    assert (refused.value.reason, refused.value.statement.period_start.year) == (LISTED, 2025)
    # continuity: a member of the own chain listed it, so this correction lists it again; no refusal
    rows, _, _ = _ledger([p], [y25], counted={p.id}, holders=holders, members=(Ledger(cash={p.id: D("1000.00")}),))
    assert [row["amount"] for row in rows] == ["1000.00"]


def test_r3_refuses_only_where_an_older_correction_replaced_the_year_the_later_one_opened_at():
    # 2025 closed at 0,00 and 2026 opened there; 2025' (an older correction created after 2026 was finalized) closes at 500,00
    y25 = _booked(2025, "2026-04-02", "m4.17.0", {}, closing="500.00",
                  members=((_at("2026-01-20"), _at("2026-01-20"), D("0.00")), (_at("2026-04-02"), _at("2026-04-01"), D("500.00"))))
    y26 = _booked(2026, "2026-03-20", "m4.17.0", {}, opening="0.00", closing="0.00")
    with pytest.raises(RecordRefusal) as refused:
        _ledger([], [y25, y26])
    assert (refused.value.reason, refused.value.statement.period_start.year) == (OPENING, 2026)
    # Q3a: the correction was created before 2026 was finalized, and 2026 opened at the closing of the member that stood
    early = _booked(2025, "2026-04-02", "m4.17.0", {}, closing="500.00",
                    members=((_at("2026-01-20"), _at("2026-01-20"), D("0.00")), (_at("2026-04-02"), _at("2026-02-01"), D("500.00"))))
    assert _ledger([], [early, y26])[1:] == (D("500.00"), D("500.00"))
    # nothing replaced 2025: the standing sum carries the difference, no refusal
    alone = _booked(2025, "2026-01-20", "m4.17.0", {}, closing="500.00")
    assert _ledger([], [alone, y26])[1:] == (D("500.00"), D("500.00"))


def test_r3_refuses_where_the_later_year_did_not_open_at_the_closing_that_stood_although_the_correction_was_created_before():
    # The exemption of Q3a asks two things: the correction of 2025 was created before 2026 was finalized, and 2026 opened at the
    # closing of the member of 2025 that stood then. Here only the first holds: 2025 closes at 1.000,00, its correction 2025' (an
    # older engine) is created on 01.02.2026 and finalized on 02.04.2026 at 1.000,00; 2026, finalized on 20.03.2026, opened at 0,00
    # (it found no year before: before PR #1068 a root whose correction was a draft was left out) and closes at 500,00. Whether the
    # 0,00 lacks the 1.000,00 cannot be told, so R3 names 2026; its correction 2026' by m4.19.0 opens at 1.000,00 and closes at
    # 1.500,00, and 2027 opens at 1.500,00, the bank's 1.000,00 + 500,00, with no adjustment.
    y25 = _booked(2025, "2026-04-02", "m4.17.0", {}, closing="1000.00",
                  members=((_at("2026-01-20"), _at("2026-01-20"), D("1000.00")), (_at("2026-04-02"), _at("2026-02-01"), D("1000.00"))))
    y26 = _booked(2026, "2026-03-20", "m4.17.0", {}, opening="0.00", closing="500.00")
    with pytest.raises(RecordRefusal) as refused:
        _ledger([], [y25, y26])
    assert (refused.value.reason, refused.value.statement.period_start.year) == (OPENING, 2026)
    corrected = _booked(2026, "2026-05-04", "m4.19.0", {}, opening="1000.00", closing="1500.00")
    assert _ledger([], [y25, corrected])[1:] == (D("1500.00"), D("0.00"))


def test_an_owner_payment_of_a_year_only_an_asset_report_closed_booked_after_the_report_is_listed_by_the_next_ledger():
    # 2026 has no Jahresabrechnung, only a Vermögensbericht finalized on 20.01.2027. Anna's Rücklagenanteil `r` of 600,00 dated
    # 20.11.2026 is booked on 01.02.2027. No payment record reads an asset report, so the record of 2027 does not count `r`, and the
    # report, finalized before, could not list it: the ledger of 2027 lists its whole reserve cash late (+600,00, dated its value
    # date), as it lists a late withdrawal.
    r = _share("r", "600.00", "2026-11-20", "2027-02-01")
    report = _booked(2026, "2027-01-20", "m4.19.0", {}, run_type="VERMOEGENSBERICHT")
    rows, _, _ = _ledger([r], [report])
    assert [(row["kind"], row.get("component"), row["date"], row["amount"], row["payment_id"]) for row in rows] == [
        ("LATE_CASH", "CONTRIBUTION", "2026-11-20", "600.00", str(r.id))]
    # booked before the report was finalized: the report lists it (+600,00), nothing is left for 2027
    early = _share("r", "600.00", "2026-11-20", "2027-01-10")
    listed_by_report = _booked(2026, "2027-01-20", "m4.19.0", {early.id: "600.00"}, run_type="VERMOEGENSBERICHT")
    assert _ledger([early], [listed_by_report])[0] == []
    # a Jahresabrechnung of 2026 instead: its successor's record decides (`counted`), not this rule
    assert _ledger([r], [_booked(2026, "2027-01-20", "m4.19.0", {})])[0] == []


# ------------------------------------------------------------- a typed opening (v0.1.x), review round 1 of PR #1182
# Before the reserve ledger the manager typed the opening of every statement (`reserve_opening_balance`; `Booked.typed`). The sum
# of the standing statements cannot tell a typed opening that is not the closing of the year before from what a correction of an
# earlier year moved, so it would show the typed difference as „Anpassung aus Korrekturen früherer Abrechnungen“. Such a statement
# is named (the refusal of R3, „ihr Anfangsbestand nicht zum Endbestand des Vorjahres passt“); its correction by the current engine
# opens at the closing of the year before and books its year from the payments.
def _typed(year: int, finalized: str, opening: str, closing: str) -> Booked:
    return _booked(year, finalized, "m4.3.0", {}, opening=opening, closing=closing, typed=True)


def _opening(others, year=2027):
    """(the opening, `opening_corrections`) of the statement of `year` over the standing statements `others`, with no movements."""
    return record_ledger(start=date(year, 1, 1), end=date(year, 12, 31), entries=(), pinned=set(), in_full=set(), counters=(),
                         kept=(), holders={}, lam={}, movements=(), others=others, members=())[1:]


def _named(others, year=2027):
    with pytest.raises(RecordRefusal) as refused:
        _opening(others, year)
    return refused.value.code, refused.value.reason, refused.value.statement.period_start.year


def test_a_typed_opening_that_is_not_the_closing_of_the_year_before_is_refused_naming_its_year():
    y25 = _typed(2025, "2026-01-20", "0.00", "1000.00")
    # The shape of the review: 2025 closes at 1.000,00, 2026 typed 5.000,00 and closes at 5.500,00. `main` opened 2027 at 5.500,00,
    # the sum at 0 + 1.000 + 500 = 1.500,00 with -4.000,00 shown as an adjustment from corrections; neither is a booked figure.
    assert _named([y25, _typed(2026, "2027-01-20", "5000.00", "5500.00")]) == (R1, OPENING, 2026)
    # The way out: 2026 corrected by the current engine (it no longer stands) opens at 1.000,00 and books its year (+500,00).
    assert _opening([y25, _booked(2026, "2027-03-01", "m4.19.0", {}, opening="1000.00", closing="1500.00")]) == (
        D("1500.00"), D("0.00"))
    # Read as before: the first statement's typed opening, and a typed opening that is the closing of the year before.
    assert _opening([_typed(2025, "2026-01-20", "3000.00", "3500.00")]) == (D("3500.00"), D("0.00"))
    assert _opening([y25, _typed(2026, "2027-01-20", "1000.00", "1500.00")]) == (D("1500.00"), D("0.00"))
    # A derived opening that is not the closing (the shape of the calculation review: 2026 by an older engine opened at 0,00 and
    # closes at 500,00, nothing replaced 2025): the sum, 0 + 1.000 + 500 = 1.500,00, of which 1.000,00 adjustment, as before.
    assert _opening([_booked(2025, "2026-01-20", "m4.17.0", {}, closing="1000.00"),
                     _booked(2026, "2026-03-20", "m4.17.0", {}, opening="0.00", closing="500.00")]) == (D("1500.00"), D("1000.00"))
    # In the middle of a longer chain: 2024 (first) closes 1.000,00, 2025 typed 1.000,00 meets it and closes 1.200,00, 2026 typed
    # 4.000,00 does not and closes 4.300,00, 2027 by an older engine opened there and closes 4.400,00: 2028 names 2026.
    chain = [_typed(2024, "2025-01-20", "0.00", "1000.00"), _typed(2025, "2026-01-20", "1000.00", "1200.00"),
             _typed(2026, "2027-01-20", "4000.00", "4300.00"),
             _booked(2027, "2028-01-20", "m4.17.0", {}, opening="4300.00", closing="4400.00")]
    assert _named(chain, 2028) == (R1, OPENING, 2026)
    # The year before was finalized after the typed year (no member of it stood then): its closing alone counts.
    assert _named([_typed(2025, "2027-02-01", "0.00", "1000.00"), _typed(2026, "2027-01-20", "5000.00", "5500.00")]) == (
        R1, OPENING, 2026)
    # No statement for 2024: the standing statement before the typed year is its year before all the same.
    assert _named([_typed(2023, "2024-01-20", "0.00", "1000.00"), _typed(2025, "2026-01-20", "3000.00", "3200.00")]) == (
        R1, OPENING, 2025)


def test_a_typed_opening_that_met_the_year_before_as_it_stood_then_reads_a_later_correction_of_that_year_as_an_adjustment():
    # 2025 closed at 1.000,00 when 2026 was finalized, and 2026 typed exactly that; then 2025 was corrected by the current engine
    # (closes 1.200,00: 200,00 more were booked for 2025). The 200,00 come from a correction of an earlier statement: 2027 opens at
    # 0 + 1.200 + (1.500 - 1.000) = 1.700,00 with an adjustment of +200,00, no refusal.
    y25 = _booked(2025, "2027-03-01", "m4.19.0", {}, closing="1200.00",
                  members=((_at("2026-01-20"), _at("2026-01-20"), D("1000.00")), (_at("2027-03-01"), _at("2027-02-15"), D("1200.00"))))
    assert _opening([y25, _typed(2026, "2027-01-20", "1000.00", "1500.00")]) == (D("1700.00"), D("200.00"))


def test_two_typed_gaps_are_named_one_at_a_time_and_their_corrections_lead_out():
    # 2024 (first) closes 1.000,00; 2025 typed 3.000,00, closes 3.500,00; 2026 typed 6.000,00, closes 6.200,00.
    y24, y26 = _typed(2024, "2025-01-20", "0.00", "1000.00"), _typed(2026, "2027-01-20", "6000.00", "6200.00")
    assert _named([y24, _typed(2025, "2026-01-20", "3000.00", "3500.00"), y26]) == (R1, OPENING, 2025)
    # 2025' by the current engine opens at 1.000,00 and books +500,00: closes 1.500,00. 2026 typed 6.000,00, neither the 1.500,00
    # of 2025' nor the 3.500,00 that 2025 closed at when 2026 was finalized: named next.
    y25 = _booked(2025, "2027-03-01", "m4.19.0", {}, opening="1000.00", closing="1500.00",
                  members=((_at("2026-01-20"), _at("2026-01-20"), D("3500.00")), (_at("2027-03-01"), _at("2027-02-20"), D("1500.00"))))
    assert _named([y24, y25, y26]) == (R1, OPENING, 2026)
    # 2026' opens at 1.500,00 and books +200,00: 2027 opens at 1.000 + 500 + 200 = 1.700,00, the bank's, with no adjustment.
    assert _opening([y24, y25, _booked(2026, "2027-04-01", "m4.19.0", {}, opening="1500.00", closing="1700.00")]) == (
        D("1700.00"), D("0.00"))


def test_a_typed_gap_and_an_older_refusal_at_once_name_one_year_the_earliest_pair_first_and_r2_after_the_opening():
    # With R3: 2024 (first) closes 1.000,00; 2025 typed 4.000,00 (a gap), closes 4.200,00; 2026 by an older engine opened at 4.200,00
    # and closed at 4.300,00 (20.01.2027), 2027 opened there and closes 4.400,00 (20.01.2028); 2026' by an older engine, created
    # after 2027 was finalized, closes 4.500,00 (R3 for 2027). 2028 names the earliest pair first: 2025.
    y24 = _typed(2024, "2025-01-20", "0.00", "1000.00")
    y26 = _booked(2026, "2028-02-10", "m4.17.0", {}, opening="4200.00", closing="4500.00",
                  members=((_at("2027-01-20"), _at("2027-01-20"), D("4300.00")), (_at("2028-02-10"), _at("2028-02-01"), D("4500.00"))))
    y27 = _booked(2027, "2028-01-20", "m4.17.0", {}, opening="4300.00", closing="4400.00")
    assert _named([y24, _typed(2025, "2026-01-20", "4000.00", "4200.00"), y26, y27], 2028) == (R1, OPENING, 2025)
    # 2025' by the current engine opens at 1.000,00 and books +200,00. 2026' opened at the old 4.200,00 (a gap that a correction by
    # the current engine left: the sum carries it); 2027 is still apart from 2026' (R3): named next.
    y25 = _booked(2025, "2028-03-01", "m4.19.0", {}, opening="1000.00", closing="1200.00")
    assert _named([y24, y25, y26, y27], 2028) == (R1, OPENING, 2027)
    # 2027' by the current engine opens at 4.500,00 and books +100,00: 2028 opens at 1.000 + 200 + 300 + 100 = 1.600,00, what the
    # payments of the four years hold; the -3.000,00 against 2027' is the typed gap that 2025' took out, an adjustment from a correction.
    y27c = _booked(2027, "2028-04-01", "m4.19.0", {}, opening="4500.00", closing="4600.00")
    assert _opening([y24, y25, y26, y27c], 2028) == (D("1600.00"), D("-3000.00"))
    # With R2: 2023 (first) closes 1.000,00, 2024 typed 3.000,00 (a gap); 2025 and 2026 by an older engine both list the share `p`
    # that 2027 carries (R2, naming 2025). The opening is checked first: 2024; after 2024' (current engine, 1.000,00), R2: 2025.
    p = _share("p", "1000.00", "2025-11-20", "2026-02-01")
    listers = [_booked(2025, "2026-04-01", "m4.17.0", {p.id: "1000.00"}, opening="3000.00", closing="4000.00"),
               _booked(2026, "2026-03-20", "m4.17.0", {p.id: "1000.00"}, opening="4000.00", closing="5000.00")]
    y23 = _typed(2023, "2024-01-20", "0.00", "1000.00")
    with pytest.raises(RecordRefusal) as refused:
        _ledger([p], [y23, _typed(2024, "2025-01-20", "3000.00", "3000.00"), *listers], counted={p.id})
    assert (refused.value.reason, refused.value.statement.period_start.year) == (OPENING, 2024)
    with pytest.raises(RecordRefusal) as refused:
        _ledger([p], [y23, _booked(2024, "2026-05-01", "m4.19.0", {}, opening="1000.00", closing="1000.00"), *listers],
                counted={p.id})
    assert (refused.value.reason, refused.value.statement.period_start.year) == (LISTED, 2025)


def test_block_split_and_pinned_rows():
    from tests.weg_block_rows import Blocks, BC
    w = Blocks()
    w.pay(480)
    name = w.pay(120, owner="c", kind="R")
    x = w.fin()
    assert x.ledger.block_split == {BC: 96}
    assert "owner_profile_id" not in w.lines[-1]
    w.reverse(name)
    y = w.fin(2027)
    assert y.ledger.block_pinned == {(y.entries[0].movement_id, BC): -96}
    assert w.lines[-1]["amount"] == "96.00"


@pytest.mark.asyncio
async def test_older_database_ledger_keeps_its_original_projection(monkeypatch):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from app.repositories import weg_payment_year_repo as repo
    import re
    from app.repositories.weg_payment_year_repo import _ledger_rows_sql, ledger_facts
    # The projection at 44a253ad included the correction but omitted its movement.
    # Thus only cash, planned and split rows reached their respective readers.
    old = _ledger_rows_sql("m4.19.0")
    assert all(f"'{key}'" not in old for key in ('movement_id', 'unit_id', 'since', 'row_period_end'))
    p = _uuid.UUID(int=1)
    common = dict(kind='LATE_CASH', component='CONTRIBUTION', owner_profile_id=str(_OWNER),
                  date='2026-12-31', payment_id=None)
    rows = [dict(common, correction=kind, amount='-10.00', movement_id=str(p))
            for kind in ('PINNED', 'COUNTER', 'KEPT')]
    rows.append(dict(common, correction='SPLIT_RESERVE', amount='-5.00'))
    rows.append(dict(common, payment_id=str(p), amount='50.00'))
    keys = re.findall(r"'([a-z_]+)', e->>", old)
    projection = [{key: row.get(key) for key in keys} for row in rows]
    row = SimpleNamespace(id=p, chain=p, period_start=_START, period_end=_END,
                          finalized_at=None, inputs=None, scope_id=None, engine_version="m4.19.0",
                          ledger_rows=json.dumps(projection))
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(all=lambda: [row])
    reader = Mock(wraps=ledger_facts)
    monkeypatch.setattr(repo, "ledger_facts", reader)
    statement, = await repo.WegPaymentYearRepository(session, p).statements(p, None, None)
    reader.assert_called_once_with(projection, _START, _END, blocked=False)
    facts = statement.ledger
    assert vars(facts) == vars(Ledger(lam={p: D('50')}, late=((_OWNER, date(2026, 12, 31), D('5')),),
                                     late_listed=frozenset({p}), cash={p: D('50')}))


def test_block_database_ledger_reads_counter_period_and_movement():
    from app.repositories.weg_payment_year_repo import _ledger_rows_sql, ledger_facts
    assert "'row_period_end'" in _ledger_rows_sql("m4.20.0")
    p = _uuid.UUID(int=1)
    row = dict(kind='LATE_CASH', component='CONTRIBUTION', owner_profile_id=str(_OWNER),
               date='2026-12-31', correction='COUNTER', amount='10.00', movement_id=str(p), row_period_end='2027-12-31')
    facts = ledger_facts([row], _START, _END, blocked=True)
    assert facts.countered == frozenset({(_OWNER, date(2026, 12, 31), p, _END)})


@pytest.mark.parametrize('listing', ['report', 'own_member'])
def test_block_record_supplies_reserve_cash_for_ledger_only_movements(listing):
    from app.engine.payment_record import build_payment_record
    from tests.weg_block_rows import Blocks
    w = Blocks()
    name = w.pay(50, day='2026-12-01', month=(2026, 12))
    p = w.rows[name]
    p.booked_at = _at('2027-02-01')
    report = _booked(2026, '2027-01-20', 'm4.19.0', {}, run_type='VERMOEGENSBERICHT')
    others = [report] if listing == 'report' else []
    members = [Ledger(cash={p.id: D('10')})] if listing == 'own_member' else []
    record = build_payment_record([p], _START, _END, engine='m4.20.0', blocks=w.inputs(2027))
    assert not record.entries and p.id not in record.counted
    args = dict(start=_START, end=_END, entries=(), pinned=set(), in_full=set(), counters=(), kept=(),
                holders={}, movements=[p], others=others, members=members, counted=set())
    rows, _, _ = record_ledger(**args, lam=record.lam)
    expected, _, _ = record_ledger(**args, lam={p.id: D('10')})
    assert rows == expected
    assert [(r['kind'], r['amount']) for r in rows] == [('LATE_CASH', '10.00')]


def test_block_split_read_uses_the_statement_period():
    from app.repositories.weg_payment_year_repo import ledger_facts
    from tests.weg_block_rows import BC
    row = dict(kind='LATE_CASH', component='CONTRIBUTION', correction='SPLIT_RESERVE',
               unit_id=str(BC.unit_id), since=BC.since.isoformat(), amount='-10.00')
    assert ledger_facts([dict(row, date=str(_END))], _START, _END).block_split == {BC: D(10)}
    # §3.7 always dates block splits the statement's end; an earlier date is
    # not a block split of the statement being read.
    assert ledger_facts([dict(row, date='2026-12-31')], _START, _END).block_split == {}
