"""The per-unit direct amounts of one cost in ALL standing tenant statements never pass on more than the cost (#1357).

#1344 refuses a sum above the cost inside one statement. A statement carries only the amounts of its own unit, so two
statements of 80,00 EUR each charge 160,00 EUR on a cost of 100,00 EUR without either one being above it. The
checks compare reserved inputs and rounded charges over the current position and the standing statement chains.

What is counted, by m3 section 2.5 and 5.2 (every expected value below is written down by hand, none comes from the code):
- MANUELLER_BETRAG: the amount of a UNIT for the whole service period, split by days between the unit's tenants
  and the vacancy. The statements of the tenants of one unit carry the same unit amount; it is passed on once.
  For historical inputs with different amounts for one unit, the larger amount bounds the reservation.
  The rounded charge check uses the actual amounts of independent statements even if their input is identical.
- EXTERNE_ABRECHNUNG: the charge selected by the engine is a full amount for a statement, whether dated or undated.
  The charges of independent statements add up. A finalized original and its pending correction are alternatives.
- A statement that states nothing for the cost, or whose facts the others state in full, adds nothing and is not refused.
- The sign follows the cost (a credit note may not be credited beyond its amount); a lower sum is not refused.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import ast
import re
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import product
from pathlib import Path

import pytest

from app.engine.distribution import (
    DirectAmountsAcrossStatementsExceedCostError,
    _standing_direct_bounds,
    direct_amount_facts,
    require_charged_total_across_statements,
    require_direct_total_across_statements,
)
from app.engine.rounding import DistributionError
from app.engine.types import (
    DIRECT_KEYS,
    CostPositionInput,
    ExternalAmountInput,
    ManualAmountInput,
)

pytestmark = pytest.mark.no_db

D = Decimal
UNIT_1, UNIT_2, UNIT_3 = (uuid.UUID(int=1000 + i) for i in range(3))
THIS, FIRST, SECOND, THIRD = (uuid.UUID(int=2000 + i) for i in range(4))
JAN_JUN = (date(2025, 1, 1), date(2025, 6, 30))
JUL_DEC = (date(2025, 7, 1), date(2025, 12, 31))


def position(key: str | None, amounts=(), *, gross: str = "100.00", **more) -> CostPositionInput:
    """A cost of `gross` on `key` that states `amounts`: (unit, amount) or (unit, amount, (from, to)) rows."""
    rows = [(row[0], D(row[1]), row[2] if len(row) > 2 else (None, None)) for row in amounts]
    return CostPositionInput(
        cost_entry_id=uuid.UUID(int=7000), category_id=None, category_code="GARTENPFLEGE", label="Gartenpflege",
        gross_amount=D(gross), service_period_from=date(2025, 1, 1), service_period_to=date(2025, 12, 31),
        tenant_distribution_key=key, tenant_apportionable=more.pop("tenant_apportionable", "UMLAGEFAEHIG"),
        manual_amounts=tuple(ManualAmountInput(unit_id=u, amount=a) for u, a, _ in rows) if key == "MANUELLER_BETRAG" else (),
        external_amounts=tuple(ExternalAmountInput(unit_id=u, tenant_amount=a, period_from=p[0], period_to=p[1])
                               for u, a, p in rows) if key == "EXTERNE_ABRECHNUNG" else (),
        **more)


def message(cost: str, others: str, own: str, total: str, once: bool = False) -> str:
    return (
        f"Von der Kostenposition „Gartenpflege“ dürfen höchstens {cost} € umgelegt werden. In anderen Abrechnungen sind "
        f"dafür schon {others} € eingetragen, in dieser Abrechnung {own} €; zusammen sind das {total} €."
        + (" Der Betrag einer Einheit, den mehrere Abrechnungen derselben Einheit tragen, zählt nur einmal." if once else "")
        + " Bitte korrigieren Sie die Beträge je Einheit, damit die Summe über alle Abrechnungen diesen Betrag nicht übersteigt.")


def check(own: CostPositionInput, **others: CostPositionInput) -> None:
    ids = {"first": FIRST, "second": SECOND, "third": THIRD}
    require_direct_total_across_statements(own, THIS, direct_amount_facts(own, THIS),
        {ids[name]: [direct_amount_facts(other, ids[name])] for name, other in others.items()})


def refused(own: CostPositionInput, **others: CostPositionInput) -> DirectAmountsAcrossStatementsExceedCostError:
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as caught:
        check(own, **others)
    return caught.value


# ===========================================================================
# The guard: every direct key, one case each; a new direct key fails here until it is given a definition and a case.
# ===========================================================================
def test_the_direct_keys_are_the_two_that_have_a_case_here():
    assert DIRECT_KEYS == {"EXTERNE_ABRECHNUNG", "MANUELLER_BETRAG"}


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_every_direct_key_states_facts_for_an_amount(key):
    assert direct_amount_facts(position(key, [(UNIT_1, "80.00")]), THIS) != {}


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_every_direct_key_refuses_the_amounts_of_two_statements_that_pass_the_cost(key):
    """Hand figures: 80,00 in the other statement + 80,00 here = 160,00 on a cost of 100,00."""
    caught = refused(position(key, [(UNIT_2, "80.00")]), first=position(key, [(UNIT_1, "80.00")]))
    assert str(caught) == message("100,00", "80,00", "80,00", "160,00")
    assert caught.refusal() == {
        "code": "direct_amounts_across_statements_exceed_cost", "cost_entry_id": str(uuid.UUID(int=7000)),
        "other_total": "80.00", "own_total": "80.00", "direct_total": "160.00", "cost_total": "100.00",
        "message": message("100,00", "80,00", "80,00", "160,00")}
    assert isinstance(caught, DistributionError)


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_every_direct_key_accepts_amounts_that_stay_within_the_cost(key):
    check(position(key, [(UNIT_2, "20.00")]), first=position(key, [(UNIT_1, "80.00")]))      # 100,00 = the cost
    check(position(key, [(UNIT_2, "19.99")]), first=position(key, [(UNIT_1, "80.00")]))      # below the cost


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_every_direct_key_refuses_one_cent_above_the_cost(key):
    caught = refused(position(key, [(UNIT_2, "20.01")]), first=position(key, [(UNIT_1, "80.00")]))
    assert (caught.other_total, caught.own_total, caught.total) == (D("80.00"), D("20.01"), D("100.01"))


def test_a_direct_key_without_a_definition_is_refused_and_not_read_as_no_amounts():
    refusal = "Für die Kostenposition „Gartenpflege“ lassen sich die Beträge nicht über mehrere Abrechnungen prüfen."
    with pytest.raises(DistributionError, match=re.escape(refusal)):
        direct_amount_facts(replace(position("MANUELLER_BETRAG"), tenant_distribution_key="EINE_NEUE_ART"), THIS)


@pytest.mark.parametrize("old_key", sorted(DIRECT_KEYS))
def test_cost_versions_keep_their_own_key_when_the_current_key_changes(old_key):
    new_key, = DIRECT_KEYS - {old_key}
    caught = refused(position(new_key, [(UNIT_1, "20.01")]), first=position(old_key, [(UNIT_1, "80.00")]))
    assert (caught.other_total, caught.own_total, caught.total) == (D("80.00"), D("20.01"), D("100.01"))


def test_alternatives_can_reserve_external_charges_even_when_their_manual_facts_are_already_shared():
    manual = position("MANUELLER_BETRAG", [(UNIT_1, "50.00")])
    external = position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00")])
    pending = {FIRST: [direct_amount_facts(manual, FIRST), direct_amount_facts(external, FIRST)],
               SECOND: [direct_amount_facts(manual, SECOND)]}
    # The independent 50,00 manual fact remains if the correction switches to external; reserve 50,00 + 40,00.
    own = position("EXTERNE_ABRECHNUNG", [(UNIT_2, "10.00")])
    require_direct_total_across_statements(own, THIS, direct_amount_facts(own, THIS), pending)
    excessive = position("EXTERNE_ABRECHNUNG", [(UNIT_2, "10.01")])
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as caught:
        require_direct_total_across_statements(excessive, THIS, direct_amount_facts(excessive, THIS), pending)
    assert (caught.value.other_total, caught.value.total) == (D("90.00"), D("100.01"))


@pytest.mark.parametrize("direction", [1, -1], ids=["charges", "credits"])
def test_reservation_refusal_reports_the_other_versions_in_its_witness(direction):
    own = position("MANUELLER_BETRAG", [(UNIT_1, 80 * direction)], gross=str(100 * direction))
    alternate = position("EXTERNE_ABRECHNUNG", [(UNIT_1, 30 * direction)])
    # The other original reserves the same manual amount; its correction reserves external amounts.
    # Their standalone maximum is 80. The combination at 110 must use the 30 alternative.
    other = {FIRST: [direct_amount_facts(own, FIRST), direct_amount_facts(alternate, FIRST)]}
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_direct_total_across_statements(own, THIS, direct_amount_facts(own, THIS), other)
    assert (refused.value.other_total, refused.value.own_total, refused.value.total) == (
        30 * direction, 80 * direction, 110 * direction)
    assert "zählt nur einmal" not in str(refused.value)


def reserved_total_oracle(groups, direction):
    """Enumerate one reachable selection per chain. Each flat-period or external run appears once per selection."""
    totals = []
    for selection in product(*groups):
        facts = {fact for version in selection for fact in version}
        totals.append(sum(
            (max(version[fact] * direction for version in selection if fact in version) for fact in facts), D(0),
        ))
    return max(totals) * direction


@pytest.mark.parametrize("direction", [1, -1], ids=["charges", "credits"])
def test_direct_reservations_follow_reachable_choices(direction):
    def manual(amount, period=None):
        cost = position("MANUELLER_BETRAG", [(UNIT_1, amount * direction)])
        if period is not None:
            cost = replace(cost, service_period_from=period[0], service_period_to=period[1])
        return direct_amount_facts(cost, FIRST)

    def external(statement, amount):
        cost = position("EXTERNE_ABRECHNUNG", [(UNIT_1, amount * direction)])
        return direct_amount_facts(cost, statement)

    original = manual(60)
    moved = manual(50, JAN_JUN)
    first, second = external(FIRST, 20), external(SECOND, 20)
    empty = manual(0)
    opposing = manual(-12)
    # Fixed statement 3 reserves X and Z as well as its own 1.00. The other options overlap in Y.
    a, b, c, x, y, z = (("unit", uuid.UUID(int=9000 + number), *JAN_JUN) for number in range(6))
    overlapping = (
        ({a: D(direction), x: D(30 * direction), y: D(30 * direction)}, external(FIRST, 10)),
        ({b: D(direction), y: D(30 * direction), z: D(30 * direction)}, external(SECOND, 10)),
        ({c: D(direction), x: D(30 * direction), z: D(30 * direction)},),
    )
    cases = (
        (overlapping, 102),
        (((original, first), (original, second)), 80),
        (((original, moved), (original, moved)), 110),
        (((original, first), (original,)), 80),
        (((original, empty), (original, empty)), 60),
        (((original, first), (original, second), (empty,)), 80),
        (((original, original), (empty,), (moved, empty)), 110),
        (((empty,), (empty,)), 0),
        (((opposing,), (moved, empty)), 38),
        (((opposing, empty), (moved,)), 50),
    )
    for groups, expected in cases:
        assert reserved_total_oracle(groups, direction) == expected * direction
        assert _standing_direct_bounds(groups, D(100 * direction))[:2] == (expected * direction,) * 2, groups


@pytest.mark.parametrize("direction", [1, -1], ids=["charges", "credits"])
def test_large_coupled_reservations_accept_a_safe_bound_or_report_uncertainty(direction):
    own_facts = {("run", THIS): D(direction)}
    shared = ("unit", UNIT_1, *JAN_JUN)
    others = {}
    for number in range(7):
        statement = uuid.UUID(int=8000 + number)
        others[statement] = [{shared: D(30 * direction)}, {("run", statement): D(10 * direction)}]
    groups = [*others.values(), (own_facts,)]
    assert reserved_total_oracle(groups, direction) == 91 * direction
    assert _standing_direct_bounds(groups, D(101 * direction))[:2] == (31 * direction, 101 * direction)

    fits = position("EXTERNE_ABRECHNUNG", gross=str(101 * direction))
    require_direct_total_across_statements(fits, THIS, own_facts, others)
    current = replace(fits, gross_amount=D(95 * direction))
    with pytest.raises(DistributionError, match="nicht sicher geprüft") as refused:
        require_direct_total_across_statements(current, THIS, own_facts, others)
    assert not isinstance(refused.value, DirectAmountsAcrossStatementsExceedCostError)
    assert "101,00" not in str(refused.value)

    current = replace(fits, gross_amount=D(25 * direction))
    with pytest.raises(DistributionError, match="31,00 € erreichen") as proved:
        require_direct_total_across_statements(current, THIS, own_facts, others)
    assert "101,00" not in str(proved.value)


# ===========================================================================
# Many statements, the sum of all of them
# ===========================================================================
def test_fifty_statements_of_two_euros_pass_the_cost_of_one_hundred_and_the_next_one_does_not():
    flats = [uuid.UUID(int=5000 + i) for i in range(51)]
    ids = [uuid.UUID(int=6000 + i) for i in range(50)]
    positions = [position("MANUELLER_BETRAG", [(unit, "2.00")]) for unit in flats]
    others = {ids[i]: [direct_amount_facts(positions[i], ids[i])] for i in range(49)}
    require_direct_total_across_statements(positions[49], THIS, direct_amount_facts(positions[49], THIS), others)
    others[ids[49]] = [direct_amount_facts(positions[49], ids[49])]
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as caught:
        require_direct_total_across_statements(positions[50], THIS, direct_amount_facts(positions[50], THIS), others)
    assert (caught.value.other_total, caught.value.total) == (D("100.00"), D("102.00"))


# ===========================================================================
# MANUELLER_BETRAG: the amount of a unit counts once
# ===========================================================================
class TestManualAmountOfAUnit:
    def test_two_tenants_of_one_flat_carry_the_same_flat_amount_and_it_is_passed_on_once(self):
        """Flat 1 changes tenants on 1 July and 60,00 is typed in both statements; flat 2 carries 40,00: 60 + 40 = 100."""
        own = position("MANUELLER_BETRAG", [(UNIT_1, "60.00")])
        check(own, first=position("MANUELLER_BETRAG", [(UNIT_1, "60.00")]),
              second=position("MANUELLER_BETRAG", [(UNIT_2, "40.00")]))

    def test_the_same_flat_amount_is_not_a_reason_to_refuse_even_when_the_others_are_beyond_the_cost(self):
        """The statement adds nothing the others do not state already, so it is not what is wrong: 90 + 60 are the others'."""
        own = position("MANUELLER_BETRAG", [(UNIT_1, "60.00")])
        check(own, first=position("MANUELLER_BETRAG", [(UNIT_1, "60.00")]),
              second=position("MANUELLER_BETRAG", [(UNIT_2, "90.00")]))

    def test_a_larger_amount_for_the_same_flat_counts_in_full_and_the_message_says_it_counts_once(self):
        """Flat 1: 60,00 in one statement and 80,00 here count 80,00; with flat 2's 40,00 that is 120,00 (not 180,00)."""
        caught = refused(position("MANUELLER_BETRAG", [(UNIT_1, "80.00")]),
                         first=position("MANUELLER_BETRAG", [(UNIT_1, "60.00")]),
                         second=position("MANUELLER_BETRAG", [(UNIT_2, "40.00")]))
        assert str(caught) == message("100,00", "100,00", "80,00", "120,00", once=True)

    def test_a_smaller_amount_for_the_same_flat_is_covered_by_the_larger_one_that_stands(self):
        """The other statement states 80,00 for flat 1 and 20,00 for flat 2 (100,00); 50,00 for flat 1 here adds nothing."""
        check(position("MANUELLER_BETRAG", [(UNIT_1, "50.00")]),
              first=position("MANUELLER_BETRAG", [(UNIT_1, "80.00"), (UNIT_2, "20.00")]))

    def test_several_rows_of_one_flat_inside_a_statement_add_up_as_the_engine_adds_them(self):
        """33,33 + 33,33 + 33,34 for flat 1 are 100,00 of the flat; another flat's 0,01 on top is one cent above the cost."""
        flat_one = [(UNIT_1, "33.33"), (UNIT_1, "33.33"), (UNIT_1, "33.34")]
        check(position("MANUELLER_BETRAG", flat_one), first=position("MANUELLER_BETRAG", [(UNIT_2, "0.00")]))
        caught = refused(position("MANUELLER_BETRAG", flat_one), first=position("MANUELLER_BETRAG", [(UNIT_2, "0.01")]))
        assert (caught.other_total, caught.own_total, caught.total) == (D("0.01"), D("100.00"), D("100.01"))

    def test_amounts_of_three_statements_of_three_flats_are_summed(self):
        """40 + 35 + 30 = 105 on 100."""
        caught = refused(position("MANUELLER_BETRAG", [(UNIT_3, "30.00")]),
                         first=position("MANUELLER_BETRAG", [(UNIT_1, "40.00")]),
                         second=position("MANUELLER_BETRAG", [(UNIT_2, "35.00")]))
        assert str(caught) == message("100,00", "75,00", "30,00", "105,00")


# ===========================================================================
# EXTERNE_ABRECHNUNG: every selected charge belongs to its own statement
# ===========================================================================
class TestExternalAmounts:
    def test_undated_amounts_of_two_tenants_of_one_flat_add_up(self):
        """A statement per tenant of flat 1: 40,00 for the first half-year, 60,00 for the second (what the metering
        service charged each): 100,00 on a cost of 100,00 passes, 60,01 does not."""
        check(position("EXTERNE_ABRECHNUNG", [(UNIT_1, "60.00")]), first=position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00")]))
        caught = refused(position("EXTERNE_ABRECHNUNG", [(UNIT_1, "60.01")]), first=position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00")]))
        assert str(caught) == message("100,00", "40,00", "60,01", "100,01")

    def test_dated_amounts_charged_in_full_on_different_statements_are_additive(self):
        caught = refused(position("EXTERNE_ABRECHNUNG", [(UNIT_1, "60.00", JAN_JUN)]),
                         first=position("EXTERNE_ABRECHNUNG", [(UNIT_1, "60.00", JAN_JUN)]))
        assert (caught.other_total, caught.own_total, caught.total) == (D("60.00"), D("60.00"), D("120.00"))

    def test_dated_amounts_of_other_periods_or_flats_add_up(self):
        caught = refused(position("EXTERNE_ABRECHNUNG", [(UNIT_1, "60.00", JUL_DEC)]),
                         first=position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00", JAN_JUN), (UNIT_2, "10.00", JUL_DEC)]))
        assert (caught.other_total, caught.total) == (D("50.00"), D("110.00"))

    def test_a_dated_and_an_undated_amount_of_a_flat_are_two_facts(self):
        caught = refused(position("EXTERNE_ABRECHNUNG", [(UNIT_1, "50.00")]),
                         first=position("EXTERNE_ABRECHNUNG", [(UNIT_1, "51.00", JAN_JUN)]))
        assert caught.total == D("101.00")


# ===========================================================================
# Unknown is not zero; zero adds nothing
# ===========================================================================
class TestWhatAStatementStates:
    def test_a_statement_that_states_no_amount_for_the_cost_contributes_nothing_and_is_not_refused(self):
        """The others already pass the cost (80 + 90); a statement without an amount has not charged any of it."""
        check(position("MANUELLER_BETRAG"), first=position("MANUELLER_BETRAG", [(UNIT_1, "80.00")]),
              second=position("MANUELLER_BETRAG", [(UNIT_2, "90.00")]))

    def test_a_zero_amount_adds_nothing_and_a_cent_does(self):
        full = position("MANUELLER_BETRAG", [(UNIT_1, "100.00")])
        check(position("MANUELLER_BETRAG", [(UNIT_2, "0.00")]), first=full)
        refused(position("MANUELLER_BETRAG", [(UNIT_2, "0.01")]), first=full)

    def test_a_statement_with_no_other_statement_is_the_business_of_the_check_of_one_statement(self):
        own = position("MANUELLER_BETRAG", [(UNIT_1, "150.00")])
        require_direct_total_across_statements(own, THIS, direct_amount_facts(own, THIS), {})

    def test_another_statement_that_states_nothing_for_the_cost_is_no_one(self):
        check(position("MANUELLER_BETRAG", [(UNIT_1, "100.00")]), first=position("MANUELLER_BETRAG"))


# ===========================================================================
# The limit and the sign are the ones of one statement (direct_amounts_cap)
# ===========================================================================
class TestTheLimit:
    @pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
    def test_a_tenant_share_limits_the_amounts_of_all_statements_together(self, key):
        """A cost of 1.000,00 with a tenant share of 700,00 (CO2): 500,00 + 200,00 pass, 500,00 + 201,00 do not."""
        more = dict(gross="1000.00", tenant_apportionable="TEILWEISE_PRUEFEN", apportionable_tenant_amount=D("700.00"))
        check(position(key, [(UNIT_2, "200.00")], **more), first=position(key, [(UNIT_1, "500.00")], **more))
        caught = refused(position(key, [(UNIT_2, "201.00")], **more), first=position(key, [(UNIT_1, "500.00")], **more))
        assert str(caught) == message("700,00", "500,00", "201,00", "701,00")

    @pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
    def test_a_credit_note_is_not_credited_beyond_its_amount_over_all_statements(self, key):
        """A credit note of -100,00: -60,00 and -40,00 pass, -60,00 and -40,01 do not (beyond it is below it)."""
        credit = dict(gross="-100.00")
        check(position(key, [(UNIT_2, "-40.00")], **credit), first=position(key, [(UNIT_1, "-60.00")], **credit))
        caught = refused(position(key, [(UNIT_2, "-40.01")], **credit), first=position(key, [(UNIT_1, "-60.00")], **credit))
        assert (caught.other_total, caught.own_total, caught.total, caught.cost_total) == (
            D("-60.00"), D("-40.01"), D("-100.01"), D("-100.00"))

    def test_a_larger_amount_for_the_same_flat_counts_in_the_direction_of_a_credit_note(self):
        """The credit counts the amount furthest below zero: -60,00 and -80,00 for flat 1 are -80,00, with -30,00 -110,00."""
        credit = dict(gross="-100.00")
        caught = refused(position("MANUELLER_BETRAG", [(UNIT_1, "-80.00")], **credit),
                         first=position("MANUELLER_BETRAG", [(UNIT_1, "-60.00")], **credit),
                         second=position("MANUELLER_BETRAG", [(UNIT_2, "-30.00")], **credit))
        assert caught.total == D("-110.00")

    def test_an_unknown_tenant_share_is_refused_as_for_one_statement(self):
        refusal = ("Für die Kostenposition „Gartenpflege“ fehlt der umlagefähige Betrag. "
                   "Bitte ergänzen Sie ihn an der Kostenposition.")
        with pytest.raises(DistributionError, match=re.escape(refusal)):
            check(position("MANUELLER_BETRAG", [(UNIT_2, "10.00")], gross="1000.00", tenant_apportionable="TEILWEISE_PRUEFEN"),
                  first=position("MANUELLER_BETRAG", [(UNIT_1, "10.00")], gross="1000.00", tenant_apportionable="TEILWEISE_PRUEFEN"))

    def test_sub_cent_amounts_of_an_older_saved_statement_are_named_exactly(self):
        caught = refused(position("MANUELLER_BETRAG", [(UNIT_2, "20.004")]), first=position("MANUELLER_BETRAG", [(UNIT_1, "80.00")]))
        assert str(caught) == message("100,00", "80,00", "20,004", "100,004")


# ===========================================================================
# The WEG statement states no per-unit amounts today; the day it does, it needs this rule (#1357, out of scope)
# ===========================================================================
def test_the_weg_service_states_no_per_unit_direct_amounts_so_no_weg_instance_of_the_class_exists():
    """The WEG engine reads `external_amounts` / `manual_amounts` of a position, but its service never fills them
    (`weg_settlement_service.py` builds `WegCostPositionInput` without them). The day it does, owner amounts of one cost
    are stated per statement and need their own cross-statement rule: this test fails then, on purpose, and names it."""
    source = (Path(__file__).resolve().parents[2] / "app/services/weg_settlement_service.py").read_text()
    found = [number for number, line in enumerate(source.splitlines(), 1)
             if re.search(r"\b(external_amounts|manual_amounts|ExternalAmountInput|ManualAmountInput)\b", line)]
    assert not found, (f"weg_settlement_service.py:{found} supplies per-unit direct amounts to the WEG engine: add the "
                       f"rule of #1357 for owner statements (amounts of one cost across statements) and extend this guard")


@pytest.mark.parametrize(("cap", "first", "second", "own", "total"), [
    ("90.05", "50.03", "30.02", "10.01", "90.06"),
    ("-100.00", "-50.00", "-10.00", "-40.01", "-100.01"),
    ("0.00", "0.00", "0.00", "0.01", "0.01"),
    ("0.00", "0.00", "0.00", "-0.01", "-0.01"),
])
def test_actual_rounded_charges_use_the_cost_direction_and_add_across_chains(cap, first, second, own, total):
    current = position("MANUELLER_BETRAG", gross=cap)
    others = {FIRST: [D(first)], SECOND: [D(second)]}
    require_charged_total_across_statements(current, THIS, D(cap) - D(first) - D(second), others)
    require_charged_total_across_statements(current, THIS, D(0), others)
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_charged_total_across_statements(current, THIS, D(own), others)
    assert refused.value.total == D(total)


@pytest.mark.parametrize("direction", [1, -1], ids=["charges", "credits"])
@pytest.mark.parametrize(("choices", "expected"), [
    pytest.param((-100, 0), 140, id="independent-draft"),
    pytest.param((-100,), 40, id="standing-original"),
    pytest.param((-100, 25), 165, id="pending-correction"),
])
def test_rounded_charge_limit_uses_the_worst_reachable_selection(direction, choices, expected):
    cap, own = D(120 * direction), D(40 * direction)
    current = position("WOHNFLAECHE", gross=str(cap))
    others = {FIRST: [D(amount * direction) for amount in choices], SECOND: [D(100 * direction)]}
    reachable = tuple(own + sum(selection, D(0)) for selection in product(*others.values()))
    worst = max(reachable, key=lambda total: total * direction)
    assert worst == expected * direction
    if worst * direction > abs(cap):
        with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
            require_charged_total_across_statements(current, THIS, own, others, finalizing=True)
        assert refused.value.total == worst
    else:
        require_charged_total_across_statements(current, THIS, own, others, finalizing=True)


@pytest.mark.parametrize("sign", [1, -1])
def test_a_weighted_successor_keeps_the_explicit_tenant_cap_in_the_cost_direction(sign):
    current = position("WOHNFLAECHE", gross=str(100 * sign), tenant_apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN",
                       apportionable_tenant_amount=D("60.00") * sign)
    others = {FIRST: [D("40.00") * sign]}
    require_charged_total_across_statements(current, THIS, D("19.99") * sign, others)
    require_charged_total_across_statements(current, THIS, D("20.00") * sign, others)
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_charged_total_across_statements(current, THIS, D("50.00") * sign, others)
    assert refused.value.total == D("90.00") * sign
    assert refused.value.cost_total == D("60.00") * sign


def test_the_actual_charge_uses_the_larger_pending_alternative_and_finalization_replaces_the_original():
    current = position("WOHNFLAECHE")
    pending = {FIRST: [D("70.00"), D("80.00")]}
    require_charged_total_across_statements(current, THIS, D("20.00"), pending)
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_charged_total_across_statements(current, THIS, D("20.01"), pending)
    assert refused.value.other_total == D("80.00")

    replacing = {THIS: [D("80.00")], FIRST: [D("30.00")]}
    require_charged_total_across_statements(current, THIS, D("70.00"), replacing)
    require_charged_total_across_statements(current, THIS, D("70.00"), replacing, finalizing=True)
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError):
        require_charged_total_across_statements(current, THIS, D("70.01"), replacing, finalizing=True)


@pytest.mark.parametrize("sign", [1, -1])
def test_finalizing_a_zero_replacement_checks_the_remaining_rounded_charges(sign):
    current = position("MANUELLER_BETRAG", gross=str(40 * sign))
    pending = {THIS: [D("49.58") * sign], FIRST: [D("50.41") * sign, D("10.00") * sign], SECOND: [None]}

    require_charged_total_across_statements(current, THIS, D(0), pending)
    require_charged_total_across_statements(current, SECOND, D(0), pending, finalizing=True)
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_charged_total_across_statements(current, THIS, D(0), pending, finalizing=True)
    assert (refused.value.other_total, refused.value.own_total, refused.value.total) == (
        D("50.41") * sign, D(0), D("50.41") * sign)

    fits = {**pending, FIRST: [D("40.00") * sign]}
    require_charged_total_across_statements(current, THIS, D(0), fits, finalizing=True)


@pytest.mark.parametrize("key", [*sorted(DIRECT_KEYS), "WOHNFLAECHE", None])
@pytest.mark.parametrize("sign", [1, -1])
def test_non_recoverable_cost_refuses_retained_charges_and_credits_when_replaced(key, sign):
    current = position(key, gross=str(100 * sign), tenant_apportionable="NICHT_UMLAGEFAEHIG")
    replacing = {THIS: [D("49.59") * sign]}
    # The 184-day tenant still holds 50.41 euros; its draft correction at zero does not release it.
    pending = {**replacing, FIRST: [D("50.41") * sign, D(0)]}
    require_charged_total_across_statements(current, THIS, D(0), pending)
    require_charged_total_across_statements(current, THIS, D(0), {**replacing, FIRST: [D(0)]}, finalizing=True)
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_charged_total_across_statements(current, THIS, D(0), pending, finalizing=True)
    assert (refused.value.other_total, refused.value.own_total, refused.value.total, refused.value.cost_total) == (
        D("50.41") * sign, D(0), D("50.41") * sign, D(0))
    opposite = {**pending, SECOND: [D("-50.41") * sign]}
    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError):
        require_charged_total_across_statements(current, THIS, D(0), opposite, finalizing=True)


@pytest.mark.parametrize("sign", [1, -1], ids=["charges", "credits"])
def test_a_recorded_zero_cost_line_still_checks_the_remaining_cost_when_replaced(sign):
    current = position("MANUELLER_BETRAG", gross=str(100 * sign), tenant_apportionable="NICHT_UMLAGEFAEHIG")
    pending = {THIS: [D(0)], FIRST: [D(80 * sign)], SECOND: [None]}
    require_charged_total_across_statements(current, THIS, D(0), pending)
    require_charged_total_across_statements(current, SECOND, D(0), pending, finalizing=True)
    require_charged_total_across_statements(current, THIS, D(0), {THIS: [D(0)]}, finalizing=True)

    with pytest.raises(DirectAmountsAcrossStatementsExceedCostError) as refused:
        require_charged_total_across_statements(current, THIS, D(0), pending, finalizing=True)
    assert (refused.value.other_total, refused.value.own_total, refused.value.total, refused.value.cost_total) == (
        D(80 * sign), D(0), D(80 * sign), D(0))


def test_direct_amount_readers_and_tenant_engine_callers_use_the_reviewed_path():
    app = Path(__file__).resolve().parents[2] / "app"
    amount_fields = {"manual_amounts", "external_amounts"}
    actual_readers = set()
    engine_callers = set()
    for path in app.rglob("*.py"):
        source = path.read_text()
        if not any(term in source for term in amount_fields | {"compute_bk_settlement"}):
            continue
        syntax = list(ast.walk(ast.parse(source)))
        engine_names = {"compute_bk_settlement"}
        engine_names.update(node.asname for node in syntax if isinstance(node, ast.alias)
                            and node.name == "compute_bk_settlement" and node.asname)
        for function in syntax:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            location = (path.relative_to(app).as_posix(), function.name)
            for node in ast.walk(function):
                if ((isinstance(node, ast.Attribute) and node.attr in amount_fields)
                        or (isinstance(node, ast.Constant) and node.value in amount_fields)
                        or (isinstance(node, ast.keyword) and node.arg in amount_fields)):
                    actual_readers.add(location)
                if ((isinstance(node, ast.Name) and node.id in engine_names)
                        or (isinstance(node, ast.Attribute) and node.attr == "compute_bk_settlement")):
                    engine_callers.add(location)

    # Snapshot functions only freeze inputs. The WEG calculation has no service supplying direct inputs.
    # The tenant repository, service and engine readers belong to the same guarded calculation path.
    assert actual_readers == {
        ("engine/distribution.py", "_direct_items"),
        ("engine/distribution.py", "distribute_position"),
        ("engine/distribution.py", "effective_total"),
        ("engine/snapshot.py", "build_snapshot_payload"),
        ("engine/snapshot.py", "build_weg_snapshot_payload"),
        ("engine/weg.py", "_effective_total"),
        ("engine/weg.py", "_distribute_one_position"),
        ("repositories/settlement_repo.py", "standing_direct_amounts"),
        ("services/settlement_service.py", "_correction_group"),
        ("services/settlement_service.py", "_require_group_direct_amounts"),
        ("api/settlements.py", "to_member"),
        ("services/settlement_service.py", "_load_engine_input"),
        ("services/settlement_service.py", "_require_direct_amounts_across_statements"),
        ("services/settlement_service.py", "decode_compute_extras"),
    }
    assert engine_callers == {
        ("engine/settlement.py", "compute_bk_settlement"),
        ("services/settlement_service.py", "_compute_engine"),
    }


@pytest.mark.parametrize("bad_amount", ["80.001", "NaN", "Infinity"])
def test_group_request_rejects_non_cent_or_non_finite_manual_amounts(bad_amount):
    from app.api.settlements import CorrectionGroupPreviewIn
    from pydantic import ValidationError

    members = [{"run_id": str(uuid.uuid4())}, {"run_id": str(uuid.uuid4()), "manual_amounts": [
        {"cost_entry_id": str(uuid.uuid4()), "unit_id": str(uuid.uuid4()), "amount": bad_amount}]}]
    with pytest.raises(ValidationError):
        CorrectionGroupPreviewIn.model_validate({"members": members})


def test_group_request_distinguishes_saved_and_cleared_amounts_and_limits_members():
    from app.api.settlements import CorrectionGroupPreviewIn, CorrectionGroupFinalizeIn
    from pydantic import ValidationError

    first = {"run_id": str(uuid.uuid4())}
    second = {"run_id": str(uuid.uuid4()), "manual_amounts": [], "external_amounts": []}
    members = CorrectionGroupPreviewIn.model_validate({"members": [first, second]}).members
    assert members[0].to_member().manual_amounts is None
    assert members[0].to_member().external_amounts is None
    assert members[1].to_member().manual_amounts == []
    assert members[1].to_member().external_amounts == []
    for invalid in ([first], [first, first], [{"run_id": str(uuid.uuid4())} for _ in range(11)]):
        with pytest.raises(ValidationError):
            CorrectionGroupPreviewIn.model_validate({"members": invalid})
    with pytest.raises(ValidationError):
        CorrectionGroupFinalizeIn.model_validate({"members": [first, second], "preview_digest": "wrong"})


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
@pytest.mark.parametrize("other_unit_only", [False, True])
def test_group_requires_direct_amount_for_its_unit_and_preserves_explicit_zero(key, other_unit_only):
    from fastapi import HTTPException
    from app.engine.types import PropertyInput, SettlementInput, UnitInput, LeasePeriodInput
    from app.services.settlement_service import _require_group_direct_amounts

    blank = position(key, [(UNIT_2, "10.00")] if other_unit_only else [])
    zero = position(key, [(UNIT_1, "0.00"), (UNIT_2, "10.00")])
    inp = SettlementInput(
        period_start=JAN_JUN[0], period_end=JUL_DEC[1],
        property=PropertyInput(uuid.uuid4(), "Group fixture", "MIET"),
        target_lease_agreement_id=THIS,
        units=(UnitInput(UNIT_1, "01", "WOHNUNG", area=D(50)), UnitInput(UNIT_2, "02", "WOHNUNG", area=D(50))),
        lease_periods=(LeasePeriodInput(THIS, UNIT_1, FIRST, JAN_JUN[0], JUL_DEC[1]),
                       LeasePeriodInput(SECOND, UNIT_2, THIRD, JAN_JUN[0], JUL_DEC[1])),
        owner_periods=(), cost_positions=(blank,), advance_payments_total=D(0))
    with pytest.raises(HTTPException) as exc:
        _require_group_direct_amounts(inp, UNIT_1)
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "correction_group_direct_amount_required"
    assert exc.value.detail["cost_entry_id"] == str(blank.cost_entry_id)
    _require_group_direct_amounts(replace(inp, cost_positions=(zero,)), UNIT_1)
    _require_group_direct_amounts(replace(inp, cost_positions=(replace(blank, tenant_apportionable="NICHT_UMLAGEFAEHIG"),)), UNIT_1)


@pytest.mark.asyncio
@pytest.mark.parametrize("fiscal_start", [1, 10], ids=["single-period", "fiscal-boundary"])
async def test_group_requires_external_amount_for_the_target_lease_window(monkeypatch, fiscal_start):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.engine.types import PropertyInput, SettlementInput, UnitInput, LeasePeriodInput
    from app.services.financial_input_policy import FinancialInputPolicy
    from app.services.payment_service import PaymentService
    from app.services.settlement_service import ComputeExtras, SettlementService

    cost = position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00", JAN_JUN)], gross="80.00")
    inp = SettlementInput(
        period_start=JUL_DEC[0], period_end=JUL_DEC[1],
        property=PropertyInput(uuid.uuid4(), "Group fixture", "MIET", fiscal_year_start_month=fiscal_start),
        target_lease_agreement_id=SECOND,
        units=(UnitInput(UNIT_1, "01", "WOHNUNG", area=D(50)),),
        lease_periods=(LeasePeriodInput(FIRST, UNIT_1, THIRD, *JAN_JUN),
                       LeasePeriodInput(SECOND, UNIT_1, THIS, *JUL_DEC)),
        owner_periods=(), cost_positions=(cost,), advance_payments_total=D(0))
    run = SimpleNamespace(unit_id=UNIT_1, lease_agreement_id=SECOND,
        period_start=JUL_DEC[0], period_end=JUL_DEC[1],
        advance_payments_source="MANUAL", heating_advance_payments_source="MANUAL",
        advance_payments_total=D(0), heating_advance_payments_total=D(0))
    service = SettlementService(None, uuid.uuid4(), uuid.uuid4())
    monkeypatch.setattr(FinancialInputPolicy, "require", AsyncMock())
    monkeypatch.setattr(PaymentService, "uncredited_nk_advance_total", AsyncMock(return_value=D(0)))
    monkeypatch.setattr(service, "_advance_modes_for_run", AsyncMock(return_value=set()))
    load = AsyncMock(return_value=inp)
    monkeypatch.setattr(service, "_load_engine_input", load)

    with pytest.raises(HTTPException) as exc:
        await service._compute_engine(run, ComputeExtras(), finalizing=True, across_statements=False)
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "correction_group_direct_amount_required"
    assert exc.value.detail["cost_entry_id"] == str(cost.cost_entry_id)

    corrected = position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00", JUL_DEC)], gross="80.00")
    load.return_value = replace(inp, cost_positions=(corrected,))
    _, result = await service._compute_engine(run, ComputeExtras(), finalizing=True, across_statements=False)
    assert [line.amount for line in result.lines if line.line_type == "COST"] == [D("40.00")]
    zero = position("EXTERNE_ABRECHNUNG", [(UNIT_1, "40.00", JAN_JUN), (UNIT_1, "0.00", JUL_DEC)], gross="80.00")
    load.return_value = replace(inp, cost_positions=(zero,))
    _, result = await service._compute_engine(run, ComputeExtras(), finalizing=True, across_statements=False)
    assert [line.amount for line in result.lines if line.line_type == "COST"] == [D("0.00")]


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot_kind", ["recorded-version", "legacy-lines", "legacy-amounts"])
@pytest.mark.parametrize(("correction", "other_status", "joint", "cost_corrected", "guidance"), [
    (True, "finalized", False, False, "same"),
    (True, "finalized", False, True, "joint"),
    (False, "finalized", False, True, "same"),
    (True, "draft", False, True, "same"),
    (True, "finalized", True, True, "same"),
    (True, "pending-first", False, True, "joint"),
    (True, "finalized-first", False, True, "joint"),
    (True, "pending-first", False, False, "same"),
    (True, "finalized-first", False, False, "same"),
    (True, "unknown-original", False, True, "conditional"),
])
async def test_manual_amount_conflict_guides_linked_single_corrections(
    monkeypatch, snapshot_kind, correction, other_status, joint, cost_corrected, guidance,
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.repositories.cost_entry_repo import CostChainMember, CostEntryRepository
    from app.repositories.settlement_repo import StandingDirectAmounts
    from app.services.settlement_service import SettlementService, _engine_refusals

    cost = position("MANUELLER_BETRAG", [(UNIT_1, "80.00")], gross="80.00" if cost_corrected else "100.00")
    version = CostChainMember(cost.cost_entry_id, cost.tenant_distribution_key,
        cost.service_period_from, cost.service_period_to)
    previous = replace(version, id=uuid.UUID(int=7001)) if cost_corrected else version
    recorded = [{"cost_entry_id": str(previous.id), "tenant_distribution_key": previous.tenant_distribution_key,
                 "tenant_apportionable": "UMLAGEFAEHIG"}] if snapshot_kind == "recorded-version" else None
    lines = ([{"cost_entry_id": str(previous.id), "line_type": "COST", "amount": "50.41"}]
             if snapshot_kind != "legacy-amounts" else None)
    row = StandingDirectAmounts(FIRST, UNIT_1, SECOND, other_status == "finalized", *JUL_DEC,
        [{"cost_entry_id": str(previous.id), "unit_id": str(UNIT_1), "amount": "100.00"}],
        [], lines, recorded, None)
    run = SimpleNamespace(id=THIS, unit_id=UNIT_1, lease_agreement_id=THIRD, property_id=uuid.uuid4())
    inp = SimpleNamespace(cost_positions=(cost,), period_start=JAN_JUN[0], period_end=JAN_JUN[1])
    result = SimpleNamespace(period_inputs=(), lines=())
    service = SettlementService(None, uuid.uuid4(), uuid.uuid4())
    members = [version, previous] if cost_corrected else [version]
    monkeypatch.setattr(CostEntryRepository, "confirmed_chain_members", AsyncMock(return_value={cost.cost_entry_id: members}))
    standing = [row]
    if other_status == "pending-first":
        standing.append(replace(row, finalized=True))
    elif other_status == "finalized-first":
        standing.insert(0, replace(row, finalized=True))
    elif other_status == "unknown-original":
        standing.append(replace(row, finalized=True, manual_amounts=[], result_lines=None, cost_positions=None))
    monkeypatch.setattr(service._runs, "standing_direct_amounts", AsyncMock(return_value=standing))
    monkeypatch.setattr(service._runs, "corrected_run", AsyncMock(
        return_value=SimpleNamespace(status="finalized") if correction else None))
    with pytest.raises(HTTPException) as exc, _engine_refusals():
        await service._require_direct_amounts_across_statements(
            run, inp, result, finalizing=False, joint=frozenset({SECOND}) if joint else frozenset())
    assert exc.value.status_code == 422
    detail = exc.value.detail
    assert detail["code"] == "manual_amount_differs_across_statements"
    assert detail["cost_entry_id"] == str(cost.cost_entry_id)
    assert "100,00 €" in detail["message"]
    if guidance == "joint":
        assert "Die andere Abrechnung enthält noch die frühere Fassung der Kostenposition." in detail["message"]
        assert "Erstellen oder öffnen Sie auch die Korrekturabrechnung" in detail["message"]
        assert "Korrekturen gemeinsam finalisieren" in detail["message"]
        assert "Bitte verwenden Sie denselben Betrag." not in detail["message"]
    elif guidance == "conditional":
        assert "Bitte verwenden Sie denselben Betrag." in detail["message"]
        assert "Falls die Kostenposition korrigiert wurde" in detail["message"]
        assert "Korrekturen gemeinsam finalisieren" in detail["message"]
    else:
        assert detail["message"].endswith("Bitte verwenden Sie denselben Betrag.")
        assert "Korrekturen gemeinsam finalisieren" not in detail["message"]


def test_blank_manual_amount_tells_the_clerk_where_to_enter_it():
    from fastapi import HTTPException
    from app.engine.distribution import distribute_position
    from app.services.settlement_service import _engine_refusals

    with pytest.raises(HTTPException) as exc, _engine_refusals():
        distribute_position(position("MANUELLER_BETRAG"), [], {})
    assert exc.value.status_code == 422
    assert exc.value.detail == (
        "Berechnung nicht möglich: Für die Kostenposition „Gartenpflege“ sind keine manuellen Beträge eingetragen. "
        "Bitte geben Sie die Beträge der betroffenen Einheiten unter „Strukturierte Eingaben“ ein.")


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_group_edits_preserve_saved_amounts_for_other_units(key):
    from app.services.settlement_service import _merge_group_amounts, ExternalAmountEntry, ManualAmountEntry

    amount_entry = ManualAmountEntry if key == "MANUELLER_BETRAG" else ExternalAmountEntry
    cost = uuid.uuid4()
    saved = [amount_entry(cost, UNIT_1, D(70)), amount_entry(cost, UNIT_2, D(10))]
    edited = [amount_entry(cost, UNIT_1, D(60))]
    assert _merge_group_amounts(saved, edited, UNIT_1) == [saved[1], edited[0]]
    assert _merge_group_amounts(saved, [], UNIT_1) == [saved[1]]
    assert _merge_group_amounts(saved, None, UNIT_1) == saved
    explicit = amount_entry(cost, UNIT_2, D(20))
    assert _merge_group_amounts(saved, [*edited, explicit], UNIT_1) == [*edited, explicit]
