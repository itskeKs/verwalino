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
