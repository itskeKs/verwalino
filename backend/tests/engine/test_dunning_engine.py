"""Pure engine tests for the M7 dunning module.

No DB, no I/O -- tests the pure functions in app.engine.dunning against
hand-computed expected values. Covers:
  - Overdue detection with various grace periods
  - Escalation level computation (1 -> 2 -> 3 -> capped)
  - Fee calculation (defaults + custom)
  - Dunning assembly (golden test: arrears -> notice with correct amounts)
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date
from decimal import Decimal
from random import Random
from uuid import UUID

import pytest

from app.engine.dunning import (
    MAX_LEVEL,
    MissingBaseInterestRate,
    OverdueItem,
    assemble_dunning,
    dunning_account,
    dunning_fee,
    find_overdue_items,
    is_dated_yearless,
    item_identity,
    item_key,
    next_dunning_level,
    open_item_identity,
)
from app.engine.mietkonto import (
    ExpectedCharge,
    OpenItem,
    PaymentInput,
    account_statement,
    special_levy_expected_charges,
)

pytestmark = pytest.mark.no_db


# ---------------------------------------------------------------------------
# find_overdue_items
# ---------------------------------------------------------------------------
class TestFindOverdueItems:
    def _make_item(self, year: int, month: int, ptype: str,
                    soll: str, ist: str, open_amt: str) -> OpenItem:
        return OpenItem(
            period_year=year, period_month=month, payment_type=ptype,
            soll=Decimal(soll), ist=Decimal(ist), open_amount=Decimal(open_amt),
        )

    def test_arrears_only(self):
        """Only items with open_amount > 0 are overdue."""
        items = [
            self._make_item(2025, 3, "KALTMIETE", "500.00", "0.00", "500.00"),
            self._make_item(2025, 3, "NK_VORAUSZAHLUNG", "100.00", "50.00", "50.00"),
            self._make_item(2025, 1, "KALTMIETE", "500.00", "500.00", "0.00"),    # balanced
            self._make_item(2025, 2, "KALTMIETE", "500.00", "600.00", "-100.00"), # credit
        ]
        overdue = find_overdue_items(items, date(2025, 7, 1))
        assert len(overdue) == 2
        assert all(it.open_amount > 0 for it in overdue)

    def test_grace_period_excludes_recent(self):
        """Grace period pushes the deadline forward."""
        items = [
            self._make_item(2025, 6, "KALTMIETE", "500.00", "0.00", "500.00"),
        ]
        # Due June 1; grace 30 days -> deadline July 1; ref June 15 -> not overdue
        assert len(find_overdue_items(items, date(2025, 6, 15), grace_days=30)) == 0
        # ref July 2 -> past deadline -> overdue
        assert len(find_overdue_items(items, date(2025, 7, 2), grace_days=30)) == 1

    def test_sorted_output(self):
        """Output is sorted by (year, month, type)."""
        items = [
            self._make_item(2025, 5, "NK_VORAUSZAHLUNG", "100.00", "0.00", "100.00"),
            self._make_item(2025, 3, "KALTMIETE", "500.00", "0.00", "500.00"),
            self._make_item(2025, 4, "KALTMIETE", "500.00", "0.00", "500.00"),
        ]
        overdue = find_overdue_items(items, date(2025, 7, 1))
        keys = [(it.period_year, it.period_month, it.payment_type) for it in overdue]
        assert keys == sorted(keys)

    def test_empty_input(self):
        assert find_overdue_items([], date(2025, 7, 1)) == []


# ---------------------------------------------------------------------------
# next_dunning_level
# ---------------------------------------------------------------------------
class TestNextDunningLevel:
    def test_escalation_chain(self):
        assert next_dunning_level(0) == 1
        assert next_dunning_level(1) == 2
        assert next_dunning_level(2) == 3

    def test_capped_at_max(self):
        assert next_dunning_level(3) == MAX_LEVEL
        assert next_dunning_level(100) == MAX_LEVEL


# ---------------------------------------------------------------------------
# dunning_fee
# ---------------------------------------------------------------------------
class TestDunningFee:
    def test_defaults(self):
        assert dunning_fee(1) == Decimal("0.00")
        assert dunning_fee(2) == Decimal("2.50")
        assert dunning_fee(3) == Decimal("2.50")

    def test_unknown_level_returns_zero(self):
        assert dunning_fee(99) == Decimal("0.00")

    def test_custom_overrides(self):
        custom = {1: Decimal("1.00"), 2: Decimal("3.50")}
        assert dunning_fee(1, custom) == Decimal("1.00")
        assert dunning_fee(2, custom) == Decimal("3.50")
        # Level 3 not in custom -> 0.00
        assert dunning_fee(3, custom) == Decimal("0.00")


# ---------------------------------------------------------------------------
# assemble_dunning
# ---------------------------------------------------------------------------
class TestAssembleDunning:
    def _items_2_months(self) -> list[OverdueItem]:
        return [
            OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00")),
            OverdueItem(2025, 3, "NK_VORAUSZAHLUNG", Decimal("100.00"), Decimal("0.00"), Decimal("100.00")),
            OverdueItem(2025, 4, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00")),
            OverdueItem(2025, 4, "NK_VORAUSZAHLUNG", Decimal("100.00"), Decimal("0.00"), Decimal("100.00")),
        ]

    def test_golden_level1(self):
        """Golden: 2 months arrears, no prior -> level 1, fee 0, total = principal."""
        result = assemble_dunning(self._items_2_months(), 0, date(2025, 7, 1))
        assert result is not None
        assert result.level == 1
        assert result.principal_amount == Decimal("1200.00")
        assert result.fee_amount == Decimal("0.00")
        assert result.total_amount == Decimal("1200.00")
        assert result.due_date == date(2025, 7, 15)
        assert len(result.overdue_items) == 4

    def test_level2_with_fee(self):
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))]
        result = assemble_dunning(items, 1, date(2025, 7, 15))
        assert result is not None
        assert result.level == 2
        assert result.fee_amount == Decimal("2.50")
        assert result.total_amount == Decimal("502.50")

    def test_level3_with_fee(self):
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))]
        result = assemble_dunning(items, 2, date(2025, 8, 1))
        assert result is not None
        assert result.level == 3
        assert result.fee_amount == Decimal("2.50")
        assert result.total_amount == Decimal("502.50")

    def test_empty_returns_none(self):
        assert assemble_dunning([], 0, date(2025, 7, 1)) is None

    def test_override_fee(self):
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))]
        result = assemble_dunning(items, 0, date(2025, 7, 1), override_fee=Decimal("7.77"))
        assert result is not None
        assert result.fee_amount == Decimal("7.77")
        assert result.total_amount == Decimal("507.77")

    def test_override_level(self):
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))]
        result = assemble_dunning(items, 0, date(2025, 7, 1), override_level=3)
        assert result is not None
        assert result.level == 3
        assert result.fee_amount == Decimal("2.50")

    def test_snapshot_serializable(self):
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))]
        result = assemble_dunning(items, 0, date(2025, 7, 1))
        assert result is not None
        snap = result.items_snapshot()
        assert len(snap) == 1
        assert snap[0]["period_year"] == 2025
        assert snap[0]["open_amount"] == "500.00"
        # JSON-serializable (str values)
        import json
        json.dumps(snap)

    def test_due_days_parameter(self):
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))]
        result = assemble_dunning(items, 0, date(2025, 7, 1), due_days=30)
        assert result is not None
        assert result.due_date == date(2025, 7, 31)

    def test_decimal_discipline_no_float(self):
        """All amounts must be Decimal, never float."""
        items = [OverdueItem(2025, 3, "KALTMIETE", Decimal("333.33"), Decimal("0.00"), Decimal("333.33"))]
        result = assemble_dunning(items, 0, date(2025, 7, 1))
        assert result is not None
        assert isinstance(result.principal_amount, Decimal)
        assert isinstance(result.fee_amount, Decimal)
        assert isinstance(result.total_amount, Decimal)


def test_t35_interest_700_sixty_calendar_days():
    item = OverdueItem(
        period_year=2026, period_month=1, payment_type="RENT",
        soll=Decimal("700.00"), ist=Decimal("0.00"),
        open_amount=Decimal("700.00"), due_date=date(2026, 1, 1),
    )
    result = assemble_dunning(
        [item], 0, date(2026, 3, 2), rate_periods=_rates("2.50"),
    )
    assert result.interest_amount == Decimal("8.63")
    assert result.total_amount == Decimal("708.63")
    assert result.interest_snapshot == {
        "premium": 5, "reference_date": "2026-03-02", "items": [{
            "payment_type": "RENT", "period_year": 2026, "period_month": 1,
            "due_date": "2026-01-01", "days": 60,
            "interest_start": "2026-01-02", "principal": "700.00", "interest": "8.63",
            "segments": [{"start": "2026-01-02", "end": "2026-03-02", "days": 60,
                          "principal": "700.00", "base_interest_rate": "2.50",
                          "annual_rate": "7.50", "interest": "8.63"}],
        }],
    }


def _rates(base):
    return ((date(2026, 1, 1), Decimal(base)),)


def _t35_item(amount="700.00", due=date(2026, 1, 1)):
    return OverdueItem(2026, 1, "SONDERZAHLUNG", Decimal(amount), Decimal("0"), Decimal(amount), due)


@pytest.mark.parametrize("base,expected", [("-0.88", "4.74"), ("2.50123456789", "8.63"), ("-5.00", "0.00")])
def test_t35_exact_rates_without_intermediate_rounding(base, expected):
    result = assemble_dunning([_t35_item()], 0, date(2026, 3, 2), rate_periods=_rates(base))
    assert result.interest_amount == Decimal(expected)
    assert result.interest_snapshot["items"][0]["segments"][0]["base_interest_rate"] == base
    assert Decimal(result.interest_snapshot["items"][0]["segments"][0]["annual_rate"]) == Decimal(base) + Decimal("5")


def test_t35_calendar_days_independent_of_grace_and_separate_dues():
    items = [_t35_item(due=date(2026, 1, 15)), _t35_item(due=date(2026, 2, 25)), _t35_item(due=date(2026, 3, 3))]
    result = assemble_dunning(items, 2, date(2026, 3, 2), rate_periods=_rates("2.50"))
    assert [i["days"] for i in result.interest_snapshot["items"]] == [46, 5, 0]
    assert result.interest_amount == Decimal("7.34")
    assert result.total_amount == Decimal("2109.84")
    assert sum(Decimal(i["interest"]) for i in result.interest_snapshot["items"]) == result.interest_amount


def test_t35_half_up_and_sum_of_rounded_positions():
    # 36.50 * 5% / 365 = 0.005 per day: each item rounds UP, never bankers' rounding.
    result = assemble_dunning([_t35_item("36.50"), _t35_item("36.50")], 0, date(2026, 1, 2), rate_periods=_rates("0"))
    assert result.interest_amount == Decimal("0.02")
    assert result.total_amount == Decimal("73.02")


def test_t35_does_not_round_percentage_before_calculation():
    result = assemble_dunning([_t35_item("1000000.00")], 0, date(2026, 1, 2), rate_periods=_rates("2.50123456789"))
    assert result.interest_snapshot["items"][0]["segments"][0]["annual_rate"] == "7.50123456789"
    assert result.interest_amount == Decimal("205.51")


def test_absent_half_year_does_not_extend_the_previous_rate():
    with pytest.raises(MissingBaseInterestRate) as failure:
        assemble_dunning([_t35_item()], 0, date(2026, 7, 1), rate_periods=_rates("1.27"))
    assert failure.value.valid_from == date(2026, 7, 1)


@pytest.mark.parametrize("amount,fee,base", [
    ("1000000000000", "0", None), ("999999999999.99", "0.01", None),
    ("999999999999.99", "0", Decimal("2.50")),
    ("700", "NaN", None), ("700", "Infinity", None),
])
def test_t35_money_overflow_or_nonfinite_rejected(amount, fee, base):
    with pytest.raises(ValueError):
        assemble_dunning([_t35_item(amount)], 0, date(2026, 3, 2), override_fee=Decimal(fee), rate_periods=_rates(str(base)) if base is not None else None)


def test_t35_legacy_and_zero_rate_are_distinct():
    legacy = assemble_dunning([_t35_item()], 0, date(2026, 3, 2))
    assert legacy.interest_amount == Decimal("0.00")
    assert legacy.interest_snapshot is None
    with_rate = assemble_dunning([_t35_item()], 0, date(2026, 3, 2), rate_periods=_rates("0"))
    assert with_rate.interest_amount == Decimal("5.75")


def test_t35_is_independent_of_callers_decimal_precision_and_rounding():
    from decimal import ROUND_DOWN, localcontext
    with localcontext() as ctx:
        ctx.prec = 6
        ctx.rounding = ROUND_DOWN
        result = assemble_dunning([_t35_item()], 0, date(2026, 3, 2), rate_periods=_rates("2.50"))
        assert result.interest_amount == Decimal("8.63")
        assert result.total_amount == Decimal("708.63")
        assert dunning_fee(1, {1: Decimal("999999999999.99")}) == Decimal("999999999999.99")


def test_t35_grace_only_filters_and_does_not_subtract_interest_days():
    item = OpenItem(2026, 1, 'KALTMIETE', Decimal('700.00'), Decimal('0.00'), Decimal('700.00'), due_date=date(2026, 1, 1))
    overdue = find_overdue_items([item], date(2026, 3, 2), grace_days=30)
    result = assemble_dunning(overdue, 0, date(2026, 3, 2), rate_periods=_rates("2.50"))
    assert result.interest_snapshot['items'][0]['days'] == 60
    assert result.interest_amount == Decimal('8.63')


def test_april_rent_due_date_drives_overdue_detection_and_interest():
    import uuid
    from app.engine.mietkonto import LeaseChargeInput, tenant_expected_charges, account_statement
    lease = LeaseChargeInput(uuid.uuid4(), date(2026, 1, 1), None, Decimal('700'), Decimal('0'))
    charges = tenant_expected_charges(lease, date(2026, 4, 1), date(2026, 4, 30))
    rent = charges[0]
    assert rent.due_date == date(2026, 4, 7)
    items = list(account_statement(charges, []).open_items)
    assert find_overdue_items(items, date(2026, 4, 7)) == []
    overdue = find_overdue_items(items, date(2026, 4, 8))
    assert len(overdue) == 1 and overdue[0].due_date == date(2026, 4, 7)


def test_mid_month_rent_allows_three_working_days_from_the_lease_start():
    import uuid
    from app.engine.mietkonto import LeaseChargeInput, tenant_expected_charges
    lease = LeaseChargeInput(uuid.uuid4(), date(2026, 4, 15), None, Decimal('700'), Decimal('100'))
    charges = tenant_expected_charges(lease, date(2026, 4, 1), date(2026, 4, 30))
    assert charges[0].amount == Decimal('373.33')
    assert all(charge.due_date == date(2026, 4, 17) for charge in charges)


def test_saturday_move_in_rent_is_not_dunned_until_after_wednesdays_deadline():
    import uuid
    from app.engine.mietkonto import LeaseChargeInput, tenant_expected_charges, account_statement
    lease = LeaseChargeInput(uuid.UUID(int=93), date(2026, 4, 11), None, Decimal('900'), Decimal('0'))
    charges = tenant_expected_charges(lease, date(2026, 4, 1), date(2026, 4, 30))
    assert charges[0].amount == Decimal('600.00')
    items = list(account_statement(charges, []).open_items)
    for reference_date in (date(2026, 4, 12), date(2026, 4, 15)):
        assert assemble_dunning(find_overdue_items(items, reference_date), 0, reference_date,
            override_fee=Decimal('0'), rate_periods=_rates("2.50")) is None
    reference_date = date(2026, 4, 16)
    notice = assemble_dunning(find_overdue_items(items, reference_date), 0, reference_date,
        override_fee=Decimal('0'), rate_periods=_rates("2.50"))
    assert notice is not None
    assert notice.principal_amount == Decimal('600.00')
    assert notice.interest_amount == Decimal('0.12')
    assert notice.interest_snapshot['items'][0]['days'] == 1


@pytest.mark.parametrize("payment_type", [
    "KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG", "HAUSGELD_VORSCHUSS", "SONDERZAHLUNG",
])
def test_new_interest_rows_freeze_the_first_interest_day(payment_type):
    item = OverdueItem(2026, 4, payment_type, Decimal("100"), Decimal("0"), Decimal("100"), date(2026, 4, 7))
    notice = assemble_dunning([item], 0, date(2026, 4, 8), rate_periods=_rates("1.27"))
    assert notice.interest_snapshot["items"][0]["interest_start"] == "2026-04-08"
    assert notice.interest_amount == Decimal("0.02")


@pytest.mark.parametrize(("premium", "interest", "parts"), [
    (5, "3.64", ["1.44", "2.20"]),
    (9, "5.91", ["2.36", "3.55"]),
])
def test_april_arrears_cross_the_published_july_rate(premium, interest, parts):
    item = _t35_item("100.00", date(2026, 4, 7))
    result = assemble_dunning(
        [item], 1, date(2026, 10, 31),
        rate_periods=((date(2026, 1, 1), Decimal("1.27")), (date(2026, 7, 1), Decimal("1.52"))),
        premium=premium,
    )
    assert result.fee_amount == Decimal("2.50")
    assert result.interest_amount == Decimal(interest)
    segments = result.interest_snapshot["items"][0]["segments"]
    assert [(row["start"], row["end"], row["days"], row["interest"]) for row in segments] == [
        ("2026-04-08", "2026-06-30", 84, parts[0]),
        ("2026-07-01", "2026-10-31", 123, parts[1]),
    ]


@pytest.mark.parametrize("premium", [5, 9])
def test_snapshot_stores_the_rule_of_the_premium_only_when_the_caller_names_one(premium):
    from app.engine.dunning import PREMIUM_RULE_UNIT_USAGE

    item = _t35_item("100.00", date(2026, 4, 7))
    kwargs = dict(rate_periods=_rates("1.27") + ((date(2026, 7, 1), Decimal("1.52")),), premium=premium)
    named = assemble_dunning([item], 1, date(2026, 10, 31), premium_rule=PREMIUM_RULE_UNIT_USAGE, **kwargs)
    plain = assemble_dunning([item], 1, date(2026, 10, 31), **kwargs)
    assert named.interest_snapshot["premium_rule"] == PREMIUM_RULE_UNIT_USAGE == "unit_usage"
    assert {key: value for key, value in named.interest_snapshot.items() if key != "premium_rule"} == plain.interest_snapshot
    assert "premium_rule" not in plain.interest_snapshot
    assert named.interest_amount == plain.interest_amount


def test_partial_payment_reduces_the_principal_on_its_value_date():
    from uuid import uuid4
    from app.engine.mietkonto import ExpectedCharge, PaymentInput, account_statement

    cutoff = date(2026, 4, 30)
    charges = [ExpectedCharge(2026, 4, "KALTMIETE", Decimal("1234.56"), due_date=date(2026, 4, 7))]
    payments = [PaymentInput(uuid4(), "KALTMIETE", "IN", Decimal("234.56"), 2026, 4, value_date=date(2026, 4, 21))]
    account = account_statement(charges, payments)
    dated = account_statement(charges, payments, include_payment_dates=True)
    items = find_overdue_items(list(dated.open_items), cutoff)
    assert dated.balance == account.balance == Decimal("1000.00")
    assert items[0].open_amount == account.open_items[0].open_amount

    result = assemble_dunning(
        items, 0, cutoff,
        rate_periods=((date(2026, 1, 1), Decimal("1.27")),), premium=5,
    )
    assert result.principal_amount == Decimal("1000.00")
    assert result.interest_amount == Decimal("4.47")
    assert [(row["days"], row["principal"], row["interest"])
            for row in result.interest_snapshot["items"][0]["segments"]] == [
        (13, "1234.56", "2.76"), (10, "1000.00", "1.71"),
    ]


# ---------------------------------------------------------------------------
# Identity of an item across notices (#666)
# ---------------------------------------------------------------------------
OWNER = UUID(int=7)
LEVY_A_DUE = date(2026, 6, 5)
LEVY_B_DUE = date(2026, 6, 25)
LEVY_A = {"payment_type": "SONDERZAHLUNG", "period_year": 2026, "period_month": 6, "due_date": "2026-06-05"}
LEVY_B = {"payment_type": "SONDERZAHLUNG", "period_year": 2026, "period_month": 6, "due_date": "2026-06-25"}


def _two_june_levies(paid: str = "0.00"):
    """One owner's share of two special levies of 3000.00, due on 5 and 25 June 2026."""
    charges = special_levy_expected_charges(
        [(LEVY_A_DUE, Decimal("3000.00")), (LEVY_B_DUE, Decimal("3000.00"))],
        OWNER, date(2026, 6, 1), date(2026, 6, 30))
    payments = [PaymentInput(UUID(int=1), "SONDERZAHLUNG", "IN", Decimal(paid), 2026, 6, owner_profile_id=OWNER,
                             value_date=date(2026, 6, 20))] if Decimal(paid) else []
    return account_statement(charges, payments)


def test_two_levies_of_one_month_are_two_items_with_their_own_keys():
    overdue = find_overdue_items(list(_two_june_levies().open_items), date(2026, 6, 28))
    assert [(it.due_date, it.open_amount) for it in overdue] == [
        (LEVY_A_DUE, Decimal("3000.00")), (LEVY_B_DUE, Decimal("3000.00"))]
    assert [item_key(it) for it in overdue] == [LEVY_A, LEVY_B]


def test_paying_the_first_levy_leaves_the_second_one_with_its_own_key():
    statement = _two_june_levies(paid="3000.00")
    assert [(it.due_date, it.open_amount) for it in statement.open_items] == [
        (LEVY_A_DUE, Decimal("0.00")), (LEVY_B_DUE, Decimal("3000.00"))]
    overdue = find_overdue_items(list(statement.open_items), date(2026, 6, 28))
    assert [item_key(it) for it in overdue] == [LEVY_B]


def test_a_part_payment_does_not_change_the_key_of_the_item_it_reduces():
    for paid in ("1000.00", "4000.00"):
        overdue = find_overdue_items(list(_two_june_levies(paid).open_items), date(2026, 6, 28))
        assert [item_key(it) for it in overdue] == ([LEVY_A, LEVY_B] if paid == "1000.00" else [LEVY_B])


def test_the_key_a_notice_stores_is_the_key_the_next_notice_counts_with():
    overdue = find_overdue_items(list(_two_june_levies().open_items), date(2026, 6, 28))
    rows = assemble_dunning(overdue, 0, date(2026, 6, 28)).items_snapshot()
    assert [{name: row[name] for name in LEVY_A} for row in rows] == [LEVY_A, LEVY_B]


def test_an_item_with_a_year_and_no_due_date_has_none_in_its_key_and_an_item_without_a_year_has_its_value_date():
    undated = OverdueItem(2025, 3, "KALTMIETE", Decimal("500.00"), Decimal("0.00"), Decimal("500.00"))
    assert item_key(undated) == {"payment_type": "KALTMIETE", "period_year": 2025, "period_month": 3}
    # A booking without a year (a refund) is one item per value date (#1187): its due date is its value date, and it
    # tells two refunds of one type apart, whatever year a notice is made in.
    yearless = OverdueItem(None, None, "SONDERZAHLUNG", Decimal("10.00"), Decimal("0.00"), Decimal("10.00"),
                           due_date=date(2026, 3, 10))
    assert item_key(yearless) == {"payment_type": "SONDERZAHLUNG", "period_year": None, "period_month": None,
                                  "due_date": "2026-03-10"}
    assert item_key(replace(yearless, due_date=None)) == {"payment_type": "SONDERZAHLUNG", "period_year": None,
                                                          "period_month": None}


def test_an_item_stored_under_the_old_rule_keeps_the_key_it_had_and_is_never_the_key_of_a_dated_item():
    """A notice issued before #1187 stored a refund without a year as the year 0 and, as its due date, the first of January of
    the year it was made in. That row is read as it was (the key of an item with the year 0 has no due date), and a refund of
    the new rule that is valued exactly on that first of January has another key: no year at all, and the value date."""
    old = OverdueItem(0, None, "HAUSGELD_VORSCHUSS", Decimal("0.00"), Decimal("-50.00"), Decimal("50.00"),
                      due_date=date(2026, 1, 1))
    new = replace(old, period_year=None)
    assert item_key(old) == {"payment_type": "HAUSGELD_VORSCHUSS", "period_year": 0, "period_month": None}
    assert item_key(new) == {"payment_type": "HAUSGELD_VORSCHUSS", "period_year": None, "period_month": None,
                             "due_date": "2026-01-01"}
    assert item_identity(old) != item_identity(new)


def test_one_function_tells_a_dated_item_without_a_year_from_what_the_old_rule_stored():
    """No year at all and a due date: a booking without a period, dated by its value date. The year 0 is what the old rule
    stored for it (with the first of January of the clock year as its date), a year is a period, and no date dates nothing."""
    assert is_dated_yearless(None, date(2026, 3, 10)) and is_dated_yearless(None, "2026-03-10")
    assert not is_dated_yearless(0, "2026-01-01") and not is_dated_yearless(0, date(2026, 1, 1))
    assert not is_dated_yearless(None, None)
    assert not is_dated_yearless(2026, "2026-03-06") and not is_dated_yearless(2026, None)


@pytest.mark.parametrize("payment_type", [
    "KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG", "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "NACHZAHLUNG"])
def test_the_due_date_of_a_monthly_obligation_is_not_part_of_its_key(payment_type):
    """One item per month and type: its due date moves with the property's federal state, the key must not."""
    january = [OverdueItem(2026, 1, payment_type, Decimal("700.00"), Decimal("0.00"), Decimal("700.00"),
                           due_date=due) for due in (date(2026, 1, 6), date(2026, 1, 7))]
    assert [item_key(item) for item in january] == [
        {"payment_type": payment_type, "period_year": 2026, "period_month": 1}] * 2


def _joint_advance_charges():
    # April 2026: operating advance 150.00 (lease on a joint payment) and heating advance 90.00, both due 7 April.
    due = date(2026, 4, 7)
    return [ExpectedCharge(2026, 4, "NK_VORAUSZAHLUNG", Decimal("150.00"), due_date=due, combined_advance=True),
            ExpectedCharge(2026, 4, "HK_VORAUSZAHLUNG", Decimal("90.00"), due_date=due)]


def test_a_reversed_joint_receipt_reopens_the_heating_advance_as_its_own_item():
    receipt = PaymentInput(UUID(int=2), "NK_VORAUSZAHLUNG", "IN", Decimal("100.00"), 2026, 4, owner_profile_id=None,
                           combined_advance=True)
    joint = find_overdue_items(
        list(account_statement(_joint_advance_charges(), [receipt]).open_items), date(2026, 4, 20))
    assert [(it.payment_type, it.combined_advance, it.soll, it.open_amount) for it in joint] == [
        ("NK_VORAUSZAHLUNG", True, Decimal("240.00"), Decimal("140.00"))]
    stored, = assemble_dunning(joint, 0, date(2026, 4, 20)).items_snapshot()
    assert (stored["payment_type"], stored["combined_advance"], stored["due_date"]) == (
        "NK_VORAUSZAHLUNG", True, "2026-04-07")

    reversed_receipt = PaymentInput(UUID(int=2), "NK_VORAUSZAHLUNG", "IN", Decimal("100.00"), 2026, 4,
                                    combined_advance=True, is_reversed=True)
    split = find_overdue_items(
        list(account_statement(_joint_advance_charges(), [reversed_receipt]).open_items),
        date(2026, 4, 25))
    assert [item_key(it) for it in split] == [
        {"payment_type": "HK_VORAUSZAHLUNG", "period_year": 2026, "period_month": 4},
        {"payment_type": "NK_VORAUSZAHLUNG", "period_year": 2026, "period_month": 4}]


def _same_day_charges(second="3000.00"):
    # The first recorded levy has the larger UUID.
    return [ExpectedCharge(2026, 6, "SONDERZAHLUNG", Decimal(amount), due_date=LEVY_A_DUE,
                           special_levy_id=UUID(int=i)) for i, amount in [(2, "3000.00"), (1, second)]]


@pytest.mark.parametrize("paid,second,expected", [
    (0, "3000.00", [3000, 3000]), (1000, "3000.00", [2000, 3000]),
    (3000, "3000.00", [0, 3000]), (4000, "3000.00", [0, 2000]),
    (6000, "3000.00", [0, 0]), (7000, "3000.00", [0, -1000]),
    (3000, "3000.01", [0, Decimal("3000.01")]), (7000, "3000.00", [0, 0, 2000]),
])
def test_same_day_levies_split_in_recording_order_and_store_the_counting_key(paid, second, expected):
    charges = _same_day_charges(second)
    if len(expected) == 3:
        charges.insert(0, replace(charges[0], due_date=LEVY_B_DUE, special_levy_id=UUID(int=3)))
    payments = [PaymentInput(UUID(int=4), "SONDERZAHLUNG", "IN", Decimal(paid), 2026, 6)] if paid else []
    positions = account_statement(charges, payments).open_items
    assert [row.open_amount for row in positions] == expected
    assert [row.special_levy_id.int for row in positions] == [2, 1, 3][:len(expected)]
    day = date(2026, 6, 28)
    overdue = find_overdue_items(positions, day)
    assert len(overdue) == sum(value > 0 for value in expected)
    if overdue:
        rows = assemble_dunning(overdue, 0, day).items_snapshot()
        for item, row, pos in zip(overdue, rows, (p for p in positions if p.is_arrears), strict=True):
            key = item_key(item)
            assert key["_dunning_special_levy_id"] == str(pos.special_levy_id)
            assert {k: row[k] for k in key} == key


@pytest.mark.parametrize("paid,first,interest,total", [
    (0, [(23, "3000.00")], "11.85", "23.70"),
    (1000, [(14, "3000.00"), (9, "2000.00")], "10.31", "22.16"),
])
def test_same_day_levies_round_interest_once_per_levy(paid, first, interest, total):
    day = date(2026, 6, 28)
    payments = [PaymentInput(UUID(int=4), "SONDERZAHLUNG", "IN", Decimal(paid), 2026, 6,
                             value_date=date(2026, 6, 20))] if paid else []
    statement = dunning_account(_same_day_charges(), payments, as_of=day, include_payment_dates=True)
    notice = assemble_dunning(find_overdue_items(statement.open_items, day), 0, day,
                              rate_periods=((date(2026, 1, 1), Decimal("1.27")),))
    assert notice.interest_amount == Decimal(total)
    rows = notice.interest_snapshot["items"]
    assert [r["interest"] for r in rows] == [interest, "11.85"]
    assert [[(s["days"], s["principal"]) for s in r["segments"]] for r in rows] == [first, [(23, "3000.00")]]


def test_same_day_levy_ledgers_keep_unique_positions_and_conserve_each_days_totals():
    rng = Random(670)

    def totals(account):
        amounts = defaultdict(Decimal)
        for row in account.open_items:
            for field in ("soll", "ist", "open_amount"):
                amounts[row.period_year, row.due_date, field] += getattr(row, field)
        return amounts

    for _ in range(80):
        charges = [ExpectedCharge(2026, month, "SONDERZAHLUNG", Decimal(rng.randrange(1, 500001)) / 100,
                                  due_date=date(2026, month, due), special_levy_id=UUID(int=i))
                   for i, (month, due) in enumerate([(5, 5), (5, 5), (6, 5), (6, 5), (6, 25)], 1)]
        payments = [PaymentInput(UUID(int=i), "SONDERZAHLUNG", direction, Decimal(rng.randrange(1, 600001)) / 100,
                                 2026 if month else None, month, value_date=date(2026, 6, rng.randint(15, 20)))
                    for i, (direction, month) in enumerate([(d, m) for d in ("IN", "OUT") for m in (5, 6, None, None)])]
        day = date(2026, 6, 30)
        split = dunning_account(charges, payments, as_of=day)
        merged = dunning_account([replace(c, special_levy_id=None) for c in charges], payments, as_of=day)
        assert sum(p.period_year is not None for p in merged.open_items) == 3
        assert sum(p.period_year is not None for p in split.open_items) == len(charges)
        assert len({open_item_identity(p) for p in split.open_items}) == len(split.open_items)
        assert sum(p.open_amount for p in split.open_items) == split.soll_total - split.ist_total
        assert (split.soll_total, split.ist_total, split.balance) == (merged.soll_total, merged.ist_total, merged.balance)
        assert totals(split) == totals(merged)
