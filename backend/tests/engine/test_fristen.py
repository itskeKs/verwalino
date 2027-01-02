"""Pure engine tests for the M9 Fristen module (app.engine.fristen).

No DB, no I/O -- tests the pure deadline arithmetic and classification against
hand-computed expected values. Covers:
  - bk_deadline = period_end + 12 months (HARD, section 556 III BGB).
  - status classification (OVERDUE / DUE / UPCOMING) around thresholds.
  - BK obligation relevance (MIET/MISCH + costs + tenant; finalized -> OK).
  - WEG Jahresabrechnung + Vermoegensbericht (provisional, two items).
  - Wirtschaftsplan for the coming year.
  - overdue items + retention anchors (nachrichtlich).
  - deterministic ordering of the assembled monitor.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import date

import pytest

from app.engine import fristen
from app.engine.fristen import (
    DUE_SOON_DAYS,
    KIND_BELEG_AUFBEWAHRUNG,
    KIND_BK_ABRECHNUNG,
    KIND_OFFENE_POSTEN,
    KIND_WEG_JAHRESABRECHNUNG,
    KIND_WEG_VERMOEGENSBERICHT,
    KIND_WIRTSCHAFTSPLAN,
    STATUS_DUE,
    STATUS_INFO,
    STATUS_OK,
    STATUS_OVERDUE,
    STATUS_UPCOMING,
    FiscalYearObligationInput,
    OverdueItemsInput,
    RetentionAnchorInput,
    WirtschaftsplanObligationInput,
    bk_deadline,
    build_fristenmonitor,
    evaluate_bk_obligations,
    evaluate_overdue_items,
    evaluate_retention_anchors,
    evaluate_weg_obligations,
    evaluate_wirtschaftsplan_obligations,
)

pytestmark = pytest.mark.no_db


@pytest.mark.parametrize("day", range(1, 29))
def test_owner_due_day_selects_a_calendar_day_before_shifting(day):
    selected = date(2026, 7, day)
    expected = selected
    while expected.weekday() >= 5:
        expected = date.fromordinal(expected.toordinal() + 1)
    assert fristen.owner_due_date(2026, 7, day) == expected


@pytest.mark.parametrize("year,month,day,state,expected", [
    (2026, 7, 3, None, date(2026, 7, 3)),
    (2026, 10, 3, None, date(2026, 10, 5)),
    (2026, 3, None, None, date(2026, 3, 2)),
    (2026, 5, 1, None, date(2026, 5, 4)),
    (2026, 1, 6, 'BY', date(2026, 1, 7)),
    (2026, 1, 6, None, date(2026, 1, 6)),
])
def test_owner_due_date_uses_the_approved_default_and_property_holidays(year, month, day, state, expected):
    assert fristen.owner_due_date(year, month, day, federal_state=state) == expected


@pytest.mark.parametrize('year,month,day,expected', [
    (2025, 2, 29, date(2025, 2, 28)),
    (2025, 2, 30, date(2025, 2, 28)),
    (2026, 2, 31, date(2026, 3, 2)),
    (2024, 2, 29, date(2024, 2, 29)),
    (2026, 4, 31, date(2026, 4, 30)),
    (2023, 12, 31, date(2024, 1, 2)),
])
def test_historical_owner_days_clamp_to_month_end_before_the_working_day_shift(year, month, day, expected):
    assert fristen.owner_due_date(year, month, day) == expected


@pytest.mark.parametrize('day', [0, 32])
def test_owner_due_date_does_not_clamp_invalid_calendar_day_values(day):
    with pytest.raises(ValueError):
        fristen.owner_due_date(2026, 7, day)


@pytest.mark.parametrize('day,state,expected', [
    (date(2026, 7, 15), None, date(2026, 7, 15)),    # a Wednesday stays
    (date(2026, 8, 15), None, date(2026, 8, 17)),    # Saturday
    (date(2026, 8, 16), None, date(2026, 8, 17)),    # Sunday
    (date(2026, 12, 25), None, date(2026, 12, 28)),  # Christmas Day, Saturday and Sunday after it
    (date(2027, 1, 6), None, date(2027, 1, 6)),      # Epiphany is no holiday everywhere ...
    (date(2027, 1, 6), 'BY', date(2027, 1, 7)),      # ... but in Bavaria
])
def test_next_working_day_is_the_day_itself_or_the_first_working_day_after_it(day, state, expected):
    assert fristen.next_working_day(day, state) == expected


@pytest.mark.parametrize('year,month,due_day,start,end,state,expected', [
    # Without a plan period the regular due date stands (3.8.2026 is the Monday after the Saturday 1st).
    (2026, 8, None, None, None, None, date(2026, 8, 3)),
    # A plan that begins after the regular due date: its first working day (#898).
    (2026, 7, None, date(2026, 7, 15), date(2026, 9, 10), None, date(2026, 7, 15)),
    (2026, 8, None, date(2026, 8, 15), date(2026, 10, 31), None, date(2026, 8, 17)),
    (2027, 1, None, date(2027, 1, 6), date(2027, 3, 31), 'BY', date(2027, 1, 7)),
    # A plan that begins before the regular due date or on it changes nothing.
    (2026, 8, None, date(2026, 8, 1), date(2026, 10, 31), None, date(2026, 8, 3)),
    (2026, 7, 20, date(2026, 7, 15), date(2026, 9, 10), None, date(2026, 7, 20)),
    # A plan that ends before the regular due date: its last day, which is no working day to shift.
    (2026, 9, 25, date(2026, 7, 15), date(2026, 9, 10), None, date(2026, 9, 10)),
    (2026, 8, 31, date(2026, 7, 1), date(2026, 8, 30), None, date(2026, 8, 30)),
    (2026, 7, 25, date(2026, 7, 15), date(2026, 7, 20), None, date(2026, 7, 20)),
    # A plan of two weekend days: the end wins over the move to Monday.
    (2026, 8, None, date(2026, 8, 15), date(2026, 8, 16), None, date(2026, 8, 16)),
])
def test_an_installment_is_due_inside_its_plan_period(year, month, due_day, start, end, state, expected):
    assert fristen.owner_installment_due_date(
        year, month, due_day, plan_start=start, plan_end=end, federal_state=state) == expected


# ---------------------------------------------------------------------------
# Date arithmetic
# ---------------------------------------------------------------------------
class TestDeadlineArithmetic:
    def test_bk_deadline_is_period_end_plus_12_months(self):
        # Calendar year 2024 -> deadline end of 2025 (section 556 III BGB).
        assert bk_deadline(date(2024, 12, 31)) == date(2025, 12, 31)

    def test_bk_deadline_mid_year_period(self):
        # Fiscal year ending 30.06.2024 -> 30.06.2025.
        assert bk_deadline(date(2024, 6, 30)) == date(2025, 6, 30)

    def test_add_months_clamps_leap_day(self):
        # 31.01 + 1 month -> 29.02 in a leap year (clamped, no overflow).
        assert fristen._add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
        # 31.01 + 1 month -> 28.02 in a non-leap year.
        assert fristen._add_months(date(2023, 1, 31), 1) == date(2023, 2, 28)

    def test_add_months_year_rollover(self):
        assert fristen._add_months(date(2024, 11, 30), 3) == date(2025, 2, 28)


# ---------------------------------------------------------------------------
# Status classification
# ---------------------------------------------------------------------------
class TestStatusClassification:
    def test_overdue_when_deadline_passed(self):
        assert fristen._status_for(date(2025, 1, 1), date(2025, 6, 1)) == STATUS_OVERDUE

    def test_due_within_threshold(self):
        # deadline exactly DUE_SOON_DAYS away -> DUE (inclusive).
        ref = date(2025, 1, 1)
        deadline = date.fromordinal(ref.toordinal() + DUE_SOON_DAYS)
        assert fristen._status_for(deadline, ref) == STATUS_DUE

    def test_due_today(self):
        assert fristen._status_for(date(2025, 6, 1), date(2025, 6, 1)) == STATUS_DUE

    def test_upcoming_beyond_threshold(self):
        ref = date(2025, 1, 1)
        deadline = date.fromordinal(ref.toordinal() + DUE_SOON_DAYS + 1)
        assert fristen._status_for(deadline, ref) == STATUS_UPCOMING


# ---------------------------------------------------------------------------
# BK obligations (section 556 III)
# ---------------------------------------------------------------------------
def _bk_ob(**kw) -> FiscalYearObligationInput:
    base = dict(
        property_id=uuid.uuid4(),
        property_name="Bahnhofstr 12",
        management_type="MIET",
        fiscal_year_label="2024",
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        has_confirmed_costs=True,
        has_tenant_lease=True,
        has_finalized_bk=False,
        has_finalized_weg_abrechnung=False,
        has_finalized_vermoegensbericht=False,
    )
    base.update(kw)
    return FiscalYearObligationInput(**base)


class TestBkObligations:
    def test_overdue_bk_obligation(self):
        # Period 2024 -> deadline 2025-12-31; reference 2026-06-02 -> OVERDUE.
        items = evaluate_bk_obligations([_bk_ob()], date(2026, 6, 2))
        assert len(items) == 1
        it = items[0]
        assert it.kind == KIND_BK_ABRECHNUNG
        assert it.due_date == date(2025, 12, 31)
        assert it.status == STATUS_OVERDUE
        assert it.is_statutory is True
        assert it.is_provisional is False

    def test_finalized_bk_is_ok(self):
        items = evaluate_bk_obligations(
            [_bk_ob(has_finalized_bk=True)], date(2026, 6, 2)
        )
        assert len(items) == 1
        assert items[0].status == STATUS_OK

    def test_no_obligation_without_costs(self):
        assert evaluate_bk_obligations(
            [_bk_ob(has_confirmed_costs=False)], date(2026, 6, 2)
        ) == []

    def test_no_obligation_without_tenant(self):
        # A pure-WEG year with no tenant lease has no BK statement.
        assert evaluate_bk_obligations(
            [_bk_ob(has_tenant_lease=False)], date(2026, 6, 2)
        ) == []

    def test_pure_weg_property_not_bk(self):
        assert evaluate_bk_obligations(
            [_bk_ob(management_type="WEG")], date(2026, 6, 2)
        ) == []

    def test_misch_property_is_bk_relevant(self):
        items = evaluate_bk_obligations(
            [_bk_ob(management_type="MISCH")], date(2026, 6, 2)
        )
        assert len(items) == 1
        assert items[0].kind == KIND_BK_ABRECHNUNG

    def test_far_future_upcoming_omitted(self):
        # period 2030 -> deadline 2031; reference 2026 -> > LOOK_AHEAD -> omitted.
        ob = _bk_ob(
            fiscal_year_label="2030",
            period_start=date(2030, 1, 1),
            period_end=date(2030, 12, 31),
        )
        assert evaluate_bk_obligations([ob], date(2026, 6, 2)) == []


# ---------------------------------------------------------------------------
# WEG obligations (provisional)
# ---------------------------------------------------------------------------
class TestWegObligations:
    def test_two_items_per_weg_year(self):
        ob = _bk_ob(management_type="WEG")
        items = evaluate_weg_obligations([ob], date(2026, 6, 2))
        kinds = {it.kind for it in items}
        assert kinds == {KIND_WEG_JAHRESABRECHNUNG, KIND_WEG_VERMOEGENSBERICHT}
        # Both provisional, neither statutory.
        assert all(it.is_provisional and not it.is_statutory for it in items)

    def test_finalized_both_ok(self):
        ob = _bk_ob(
            management_type="WEG",
            has_finalized_weg_abrechnung=True,
            has_finalized_vermoegensbericht=True,
        )
        items = evaluate_weg_obligations([ob], date(2026, 6, 2))
        assert all(it.status == STATUS_OK for it in items)

    def test_partial_finalized(self):
        # Abrechnung done, Vermoegensbericht missing -> one OK, one open.
        ob = _bk_ob(
            management_type="WEG",
            has_finalized_weg_abrechnung=True,
            has_finalized_vermoegensbericht=False,
        )
        items = evaluate_weg_obligations([ob], date(2026, 6, 2))
        by_kind = {it.kind: it for it in items}
        assert by_kind[KIND_WEG_JAHRESABRECHNUNG].status == STATUS_OK
        assert by_kind[KIND_WEG_VERMOEGENSBERICHT].status == STATUS_OVERDUE

    def test_miet_property_not_weg(self):
        assert evaluate_weg_obligations([_bk_ob(management_type="MIET")], date(2026, 6, 2)) == []


# ---------------------------------------------------------------------------
# Wirtschaftsplan (coming year)
# ---------------------------------------------------------------------------
class TestWirtschaftsplan:
    def _wp(self, year: int, finalized: bool) -> WirtschaftsplanObligationInput:
        return WirtschaftsplanObligationInput(
            property_id=uuid.uuid4(),
            property_name="Hauptstr 5",
            plan_year=year,
            has_finalized_plan=finalized,
        )

    def test_coming_year_plan_due(self):
        # plan year 2027, reference mid-2026 -> deadline 2027-01-01 -> within
        # look-ahead, > DUE_SOON_DAYS -> UPCOMING (or DUE near year end).
        items = evaluate_wirtschaftsplan_obligations(
            [self._wp(2027, False)], date(2026, 6, 2)
        )
        assert len(items) == 1
        assert items[0].kind == KIND_WIRTSCHAFTSPLAN
        assert items[0].is_provisional is True
        assert items[0].status in (STATUS_UPCOMING, STATUS_DUE)

    def test_finalized_plan_ok(self):
        items = evaluate_wirtschaftsplan_obligations(
            [self._wp(2027, True)], date(2026, 6, 2)
        )
        assert items[0].status == STATUS_OK

    def test_missing_past_plan_overdue(self):
        # plan year 2025, reference 2026 -> deadline 2025-01-01 passed -> OVERDUE.
        items = evaluate_wirtschaftsplan_obligations(
            [self._wp(2025, False)], date(2026, 6, 2)
        )
        assert items[0].status == STATUS_OVERDUE


# ---------------------------------------------------------------------------
# Wording: /fristen and „Heute“ print the reference and the detail as they are.
# ---------------------------------------------------------------------------
class TestWording:
    def _printed(self):
        day = date(2026, 6, 2)
        plan = WirtschaftsplanObligationInput(property_id=uuid.uuid4(), property_name="Hauptstr 5", plan_year=2025, has_finalized_plan=False)
        items = [
            *evaluate_bk_obligations([_bk_ob()], day),
            *evaluate_bk_obligations([_bk_ob(has_finalized_bk=True)], day),
            *evaluate_weg_obligations([_bk_ob(management_type="WEG")], day),
            *evaluate_weg_obligations([_bk_ob(management_type="WEG", has_finalized_weg_abrechnung=True, has_finalized_vermoegensbericht=True)], day),
            *evaluate_wirtschaftsplan_obligations([plan], day),
        ]
        return [f"{item.reference} | {item.detail}" for item in items]

    def test_no_english_no_marker_and_no_ascii_dash(self):
        printed = self._printed()
        assert len(printed) == 7
        assert [line for line in printed if re.search(r"\bsection\b|\[|PROVISORISCH|\(r\)| -- ", line)] == []

    def test_the_law_is_cited_with_a_section_sign(self):
        printed = self._printed()
        assert "Frist = Abrechnungszeitraum-Ende + 12 Monate (§ 556 Abs. 3 BGB)." in printed[0]
        assert any("Vermögensbericht (§ 28 Abs. 4 WEG) 2024" in line for line in printed)

    def test_an_open_weg_deadline_is_called_preliminary(self):
        printed = self._printed()
        assert sum("Vorläufige Frist" in line for line in printed) == 3


# ---------------------------------------------------------------------------
# Overdue items + retention (nachrichtlich)
# ---------------------------------------------------------------------------
class TestNachrichtlich:
    @pytest.mark.parametrize("count", [1, 3])
    def test_positive_open_item_count_is_overdue(self, count):
        items = evaluate_overdue_items(OverdueItemsInput(overdue_item_count=count))
        assert items[0].kind == KIND_OFFENE_POSTEN
        assert items[0].status == STATUS_OVERDUE
        assert items[0].due_date is None
        assert items[0].detail.startswith(f"{count} ")

    @pytest.mark.parametrize(("count", "sentence"), [
        (1, "1 überfälliger Posten (Mahnwesen prüfen)."),
        (24, "24 überfällige Posten (Mahnwesen prüfen)."),
    ])
    def test_the_overdue_items_are_counted_in_the_right_number(self, count, sentence):
        assert evaluate_overdue_items(OverdueItemsInput(overdue_item_count=count))[0].detail == sentence

    def test_no_overdue_items_ok(self):
        items = evaluate_overdue_items(OverdueItemsInput(overdue_item_count=0))
        assert items[0].status == STATUS_OK

    def test_retention_anchor_is_info(self):
        anchors = [
            RetentionAnchorInput(
                label="Belege (invoice_document)",
                earliest_retention_until=date(2033, 12, 31),
                document_count=5,
            )
        ]
        items = evaluate_retention_anchors(anchors, date(2026, 6, 2))
        assert items[0].kind == KIND_BELEG_AUFBEWAHRUNG
        assert items[0].status == STATUS_INFO
        assert items[0].detail == "5 freigegebene Belege; frühester Aufbewahrungsablauf 31.12.2033."
        single = evaluate_retention_anchors([replace(anchors[0], document_count=1)], date(2026, 6, 2))
        assert single[0].detail.startswith("1 freigegebener Beleg; ")

    def test_retention_anchor_no_documents(self):
        anchors = [
            RetentionAnchorInput(
                label="Belege", earliest_retention_until=None, document_count=0
            )
        ]
        items = evaluate_retention_anchors(anchors, date(2026, 6, 2))
        assert items[0].status == STATUS_INFO
        assert items[0].detail == "Noch keine freigegebenen Belege; die Aufbewahrungsfrist beginnt mit der Freigabe."


# ---------------------------------------------------------------------------
# Full monitor assembly + ordering
# ---------------------------------------------------------------------------
class TestBuildMonitor:
    def test_ordering_overdue_first(self):
        overdue_ob = _bk_ob()  # 2024 -> overdue at 2026
        upcoming_wp = WirtschaftsplanObligationInput(
            property_id=uuid.uuid4(),
            property_name="Hauptstr 5",
            plan_year=2027,
            has_finalized_plan=False,
        )
        monitor = build_fristenmonitor(
            fiscal_obligations=[overdue_ob],
            wirtschaftsplan_obligations=[upcoming_wp],
            overdue=OverdueItemsInput(overdue_item_count=2),
            retention_anchors=[
                RetentionAnchorInput("Belege", date(2033, 12, 31), 5)
            ],
            reference_date=date(2026, 6, 2),
        )
        assert [(it.kind, it.status) for it in monitor] == [
            (KIND_BK_ABRECHNUNG, STATUS_OVERDUE),
            (KIND_OFFENE_POSTEN, STATUS_OVERDUE),
            (KIND_WIRTSCHAFTSPLAN, STATUS_UPCOMING),
            (KIND_BELEG_AUFBEWAHRUNG, STATUS_INFO),
        ]

    def test_properties_that_tie_keep_the_order_the_caller_passes(self):
        # The service passes properties in German order; code points would put "Zoo" before "Ärger".
        monitor = build_fristenmonitor(
            fiscal_obligations=[_bk_ob(property_id=uuid.uuid4(), property_name=name) for name in ("Ärger", "Zoo")],
            wirtschaftsplan_obligations=[],
            overdue=OverdueItemsInput(overdue_item_count=0),
            retention_anchors=[],
            reference_date=date(2026, 6, 2),
        )
        assert [it.reference.split(" – ")[0] for it in monitor[:2]] == ["Ärger", "Zoo"]

    def test_deterministic(self):
        ob = _bk_ob()
        args = dict(
            fiscal_obligations=[ob],
            wirtschaftsplan_obligations=[],
            overdue=OverdueItemsInput(overdue_item_count=0),
            retention_anchors=[],
            reference_date=date(2026, 6, 2),
        )
        m1 = build_fristenmonitor(**args)
        m2 = build_fristenmonitor(**args)
        assert [(i.kind, i.reference, i.status) for i in m1] == [
            (i.kind, i.reference, i.status) for i in m2
        ]


@pytest.mark.parametrize('year,month,expected', [
    (2026, 4, date(2026, 4, 7)),
    (2026, 1, date(2026, 1, 6)),
    (2026, 8, date(2026, 8, 5)),
    (2026, 12, date(2026, 12, 3)),
    (2024, 4, date(2024, 4, 4)),
])
def test_rent_is_due_on_the_third_weekday_excluding_holidays(year, month, expected):
    assert fristen.third_working_day(year, month, fristen.public_holidays(year)) == expected


def test_bavarian_holidays_and_nationwide_fallback_are_distinct():
    nationwide = fristen.public_holidays(2026)
    bavaria = fristen.public_holidays(2026, 'BY')
    assert date(2026, 1, 6) in bavaria - nationwide
    assert date(2026, 6, 4) in bavaria - nationwide
    assert fristen.third_working_day(2026, 1, bavaria) == date(2026, 1, 7)
    assert fristen.third_working_day(2026, 6, bavaria) == date(2026, 6, 3)
    assert {date(2026, 12, 25), date(2026, 12, 26)} <= nationwide
    # Municipality-specific holidays cannot be derived from a state alone.
    assert date(2026, 8, 15) not in bavaria


@pytest.mark.parametrize('state,year,month,day,present', [
    ('BE', 2018, 3, 8, False), ('BE', 2019, 3, 8, True),
    ('MV', 2022, 3, 8, False), ('MV', 2023, 3, 8, True),
    ('TH', 2018, 9, 20, False), ('TH', 2019, 9, 20, True),
    ('NI', 2016, 10, 31, False), ('NI', 2017, 10, 31, True),
    ('NI', 2018, 10, 31, True), (None, 2017, 10, 31, True),
    (None, 2018, 10, 31, False), ('BE', 2020, 5, 8, True),
    ('BE', 2021, 5, 8, False), ('BE', 2025, 5, 8, True),
    ('BE', 2028, 6, 17, True), ('SN', 2026, 11, 18, True),
    ('SL', 2026, 8, 15, True), ('BY', 2026, 8, 8, False),
])
def test_holidays_respect_state_and_dated_introductions(state, year, month, day, present):
    assert (date(year, month, day) in fristen.public_holidays(year, state)) is present
