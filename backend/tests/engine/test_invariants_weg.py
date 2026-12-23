"""Property-based invariants for the M4 WEG engine (m4 section 9.2, I4-A..I4-H).

The objective, model-independent measuring stick: these hold for ANY valid
input, not just the hand-picked Golden scenarios. Hypothesis generates
adversarial inputs.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st

from app.engine.rounding import CENT, distribute_amount
from app.engine.periods import build_owner_cover, time_factor
from app.engine.snapshot import build_weg_snapshot_payload
from app.engine.types import (
    OwnerAdvanceInput,
    OwnerLevyInput,
    OwnerPeriodInput,
    PlannedCostInput,
    PropertyInput,
    ReserveInput,
    UnitInput,
    WegSettlementInput,
    WegCostPositionInput,
    WirtschaftsplanInput,
)
from tests.engine.weg_support import compute_with_unit_plan as compute_weg_jahresabrechnung, with_unit_plan
from app.engine.wirtschaftsplan import compute_wirtschaftsplan

pytestmark = [pytest.mark.no_db, pytest.mark.slow]

YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


def _U(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def money_amounts(min_eur=0, max_eur=100000):
    return st.integers(min_value=min_eur * 100, max_value=max_eur * 100).map(
        lambda c: (Decimal(c) / 100).quantize(CENT)
    )


def mea_values():
    return st.integers(min_value=1, max_value=10000).map(lambda x: Decimal(x))


# ===========================================================================
# I4-A: Σ Eigentuemeranteile == Gesamtkosten (the most fundamental, ADR-0005).
# ===========================================================================
class TestI4A_SumEqualsTotal:
    @settings(max_examples=200)
    @given(
        meas=st.lists(mea_values(), min_size=1, max_size=8),
        cost=money_amounts(min_eur=1),
    )
    def test_owner_shares_sum_to_cost(self, meas, cost):
        n = len(meas)
        units = tuple(
            UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
            for i, m in enumerate(meas)
        )
        owners = tuple(
            OwnerPeriodInput(
                unit_id=_U(10 + i),
                owner_profile_id=_U(100 + i),
                valid_from=date(2000, 1, 1),
                valid_to=None,
            )
            for i in range(n)
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="GRUNDSTEUER",
                label="x",
                gross_amount=cost,
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                owner_distribution_key="MEA",
                cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units,
            owner_periods=owners,
            cost_positions=pos,
            plan_advances=(),
        )
        r = compute_weg_jahresabrechnung(inp)
        s = sum((o.owner_cost_total for o in r.owners), Decimal("0.00"))
        assert s == cost
        assert r.cost_total == cost


# ===========================================================================
# I4-C: Abrechnungsspitze == cost + planned reserve - plan advance - levy Soll (per unit AND Σ, no drift).
# ===========================================================================
class TestI4C_SpitzeIstMinusSoll:
    @settings(max_examples=200)
    @given(
        meas=st.lists(mea_values(), min_size=1, max_size=6),
        cost=money_amounts(min_eur=1),
        reserve=money_amounts(),
        soll_seed=st.lists(money_amounts(min_eur=0, max_eur=50000), min_size=1, max_size=6),
        levy=money_amounts(max_eur=50000),
    )
    def test_spitze_equals_ist_minus_soll(self, meas, cost, reserve, soll_seed, levy):
        n = len(meas)
        units = tuple(
            UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
            for i, m in enumerate(meas)
        )
        owners = tuple(
            OwnerPeriodInput(unit_id=_U(10 + i), owner_profile_id=_U(100 + i), valid_from=date(2000, 1, 1), valid_to=None)
            for i in range(n)
        )
        plan = tuple(
            OwnerAdvanceInput(owner_profile_id=_U(100 + i), plan_advance_total=soll_seed[i % len(soll_seed)])
            for i in range(n)
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="HEIZUNG", label="x",
                gross_amount=cost, service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=plan,
            plan_reserve=tuple(OwnerAdvanceInput(_U(100 + i), amount)
                for i, amount in enumerate(distribute_amount(reserve, meas))),
            # One special levy (#405), allocated to the owners by the levy's own largest remainder.
            special_levies=tuple(OwnerLevyInput(_U(100 + i), _U(60), _U(10 + i), date(2025, 6, 1), amount)
                for i, amount in enumerate(distribute_amount(levy, meas))),
        )
        inp = with_unit_plan(inp)
        r = compute_weg_jahresabrechnung(inp)
        # Planned reserve and levy are Soll, while costs stay separate. One owner per unit here: the owner
        # receives the unit's Spitze, the unit's Soll is the owner's (#899).
        for o in r.owners:
            assert o.abrechnungsspitze == o.owner_cost_total + o.plan_reserve_soll - o.plan_advance - o.levy_soll
        for u in r.units:
            assert u.abrechnungsspitze == u.cost_total + u.plan_reserve_soll - u.plan_advance - u.levy_soll
            assert sum((x.amount for x in u.recipients), Decimal("0.00")) == u.abrechnungsspitze
        # No drift over units and owners, including the planned reserve and the levy.
        sum_spitze = sum((o.abrechnungsspitze for o in r.owners), Decimal("0.00"))
        assert sum(o.levy_soll for o in r.owners) == levy
        assert sum_spitze == sum((u.abrechnungsspitze for u in r.units), Decimal("0.00"))
        assert sum_spitze == (r.cost_total + sum((o.plan_reserve_soll for o in r.owners), Decimal("0.00"))
                              - r.plan_advances_total - levy)
        assert r.abrechnungsspitze_total == sum_spitze
        # The frozen payload alone rebuilds every unit's Spitze: result cost total plus the frozen Soll
        # inputs (planned reserve, Hausgeld, levies), to the cent (#449, #899).
        payload = build_weg_snapshot_payload(inp, r)
        inputs = payload["inputs"]
        for frozen in payload["result"]["units"]:
            unit = frozen["unit_id"]
            planned = next((x for x in inputs["plan_units"] if x["unit_id"] == unit), None) or {}
            rebuilt = (Decimal(frozen["cost_total"])
                       + Decimal(planned.get("plan_reserve_total", "0.00"))
                       - Decimal(planned.get("plan_advance_total", "0.00"))
                       - sum((Decimal(x["amount"]) for x in inputs.get("special_levies", [])
                              if x["unit_id"] == unit), Decimal("0.00")))
            assert rebuilt == Decimal(frozen["abrechnungsspitze"])


# ===========================================================================
# I4-D: Reserve development consistent; reserve never in OWNER_COST_TOTAL.
# ===========================================================================
class TestI4D_ReserveConsistent:
    @settings(max_examples=150)
    @given(
        opening=money_amounts(min_eur=0, max_eur=100000),
        withdrawal=money_amounts(min_eur=0, max_eur=50000),
        contribution=money_amounts(min_eur=0, max_eur=50000),
        cost=money_amounts(min_eur=1, max_eur=50000),
    )
    def test_reserve_development_and_isolation(self, opening, withdrawal, contribution, cost):
        u1 = _U(11)
        o1 = _U(21)
        units = (UnitInput(id=u1, number="1", usage_type="WOHNUNG", mea=Decimal("1000")),)
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(91), category_code="GARTENPFLEGE", label="x",
                gross_amount=cost, service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
            WegCostPositionInput(
                cost_entry_id=_U(51), category_id=_U(93), category_code="ERHALTUNGSRUECKLAGE", label="r",
                gross_amount=contribution, service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="NICHT_UMLAGEFAEHIG", reserve_relevant=True,
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
            reserve=ReserveInput(opening_balance=opening, withdrawals_total=withdrawal),
        )
        r = compute_weg_jahresabrechnung(inp)
        dev = r.reserve
        # Development invariant.
        assert dev.closing_balance == dev.opening_balance + dev.contributions_total - dev.withdrawals_total
        assert dev.contributions_total == contribution
        # The reserve contribution is NEVER in owner_cost_total (only the cost).
        o1r = r.owners[0]
        assert o1r.owner_cost_total == cost
        assert o1r.subtotal_reserve == contribution
        # cost_total excludes the reserve.
        assert r.cost_total == cost


# ===========================================================================
# I4-E: owner time factors over a unit decomposition sum to exactly 1.
# ===========================================================================
class TestI4E_OwnerTimeFactorsSumToOne:
    @settings(max_examples=200)
    @given(split_day=st.integers(min_value=1, max_value=363))
    def test_owner_change_factors_sum_to_one(self, split_day):
        u1 = _U(11)
        seller, buyer = _U(21), _U(22)
        change = YEAR_START + timedelta(days=split_day)
        last_seller_day = change - timedelta(days=1)
        owners = [
            OwnerPeriodInput(unit_id=u1, owner_profile_id=seller, valid_from=YEAR_START, valid_to=last_seller_day),
            OwnerPeriodInput(unit_id=u1, owner_profile_id=buyer, valid_from=change, valid_to=None),
        ]
        cover = build_owner_cover(u1, YEAR_START, YEAR_END, owners)
        total = sum(
            (time_factor(YEAR_START, YEAR_END, s.start, s.end) for s in cover),
            Decimal(0),
        )
        assert total == Decimal(1)


# ===========================================================================
# I4-G: plan monthly rates sum exactly to the annual advance per owner.
# ===========================================================================
class TestI4G_PlanMonthlyRatesSumExact:
    @settings(max_examples=200)
    @given(
        meas=st.lists(mea_values(), min_size=1, max_size=6),
        cost=money_amounts(min_eur=1, max_eur=200000),
        reserve=money_amounts(min_eur=0, max_eur=50000),
    )
    def test_monthly_rates_sum_to_annual(self, meas, cost, reserve):
        n = len(meas)
        units = tuple(
            UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
            for i, m in enumerate(meas)
        )
        owners = tuple(
            OwnerPeriodInput(unit_id=_U(10 + i), owner_profile_id=_U(100 + i), valid_from=date(2000, 1, 1), valid_to=None)
            for i in range(n)
        )
        planned = (
            PlannedCostInput(
                category_id=_U(91), category_code="HEIZUNG", label="x",
                planned_amount=cost, distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WirtschaftsplanInput(
            plan_year=2025, period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, planned_costs=planned,
            reserve_contribution_total=reserve,
        )
        r = compute_wirtschaftsplan(inp)
        for o in r.owners:
            assert len(o.monthly_rates) == 12
            assert sum(o.monthly_rates, Decimal("0.00")) == o.annual_advance
        # Σ annual advances == total volume (no cent drift over owners).
        s = sum((o.annual_advance for o in r.owners), Decimal("0.00"))
        assert s == r.total_advance_volume
        assert r.total_advance_volume == cost + reserve


    @settings(max_examples=200)
    @given(
        offset=st.integers(min_value=0, max_value=364),
        length=st.integers(min_value=1, max_value=366),
        meas=st.lists(mea_values(), min_size=1, max_size=4),
        cost=money_amounts(min_eur=0, max_eur=200000),
        reserve=money_amounts(min_eur=0, max_eur=50000),
    )
    def test_any_accepted_plan_period_charges_exactly_the_plan_in_its_months(
        self, offset, length, meas, cost, reserve
    ):
        """#602: for every accepted plan period the instalments of the plan engine and the
        ledger are the same one per calendar month (at most twelve), and everything charged
        to all owners over all months is exactly the planned volume."""
        from hypothesis import assume

        from app.engine.mietkonto import OwnerAdvanceChargeInput, owner_expected_charges
        from app.engine.periods import plan_instalment_count, validate_settlement_period

        start = YEAR_START + timedelta(days=offset)
        end = start + timedelta(days=length - 1)
        try:
            validate_settlement_period(start, end)
        except ValueError:
            assume(False)
        units = tuple(
            UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
            for i, m in enumerate(meas)
        )
        owners = tuple(
            OwnerPeriodInput(unit_id=_U(10 + i), owner_profile_id=_U(100 + i),
                             valid_from=date(2000, 1, 1), valid_to=None)
            for i in range(len(meas))
        )
        planned = (
            PlannedCostInput(category_id=_U(91), category_code="HEIZUNG", label="x",
                             planned_amount=cost, distribution_key="MEA", cost_group="UMLAGEFAEHIG"),
        )
        plan = compute_wirtschaftsplan(WirtschaftsplanInput(
            plan_year=start.year, period_start=start, period_end=end,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, planned_costs=planned,
            reserve_contribution_total=reserve,
        ))
        count = plan_instalment_count(start, end)
        assert 1 <= count <= 12
        lines = [OwnerAdvanceChargeInput(o.owner_profile_id, o.unit_id, o.annual_advance)
                 for o in plan.owners]
        charged = Decimal("0.00")
        for o in plan.owners:
            assert len(o.monthly_rates) == count
            assert sum(o.monthly_rates, Decimal("0.00")) == o.annual_advance
            charges = owner_expected_charges(lines, o.owner_profile_id, start, end,
                                             plan_start=start, plan_end=end)
            assert [c.amount for c in charges] == [r for r in o.monthly_rates if r]
            charged += sum((c.amount for c in charges), Decimal("0.00"))
        assert charged == plan.total_advance_volume == cost + reserve


# ===========================================================================
# I4-I: a service period crossing the year boundary is windowed day-accurately:
# the adjacent yearly settlements together charge exactly the gross amount.
# ===========================================================================
class TestI4I_CrossYearWindowsSumToGross:
    @settings(max_examples=150)
    @given(
        meas=st.lists(mea_values(), min_size=1, max_size=6),
        gross=money_amounts(min_eur=1),
        sp_from=st.dates(min_value=date(2025, 1, 1), max_value=date(2025, 12, 31)),
        sp_to=st.dates(min_value=date(2026, 1, 1), max_value=date(2026, 12, 31)),
    )
    def test_adjacent_year_settlements_sum_to_gross(self, meas, gross, sp_from, sp_to):
        n = len(meas)
        units = tuple(
            UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
            for i, m in enumerate(meas)
        )
        owners = tuple(
            OwnerPeriodInput(
                unit_id=_U(10 + i),
                owner_profile_id=_U(100 + i),
                valid_from=date(2000, 1, 1),
                valid_to=None,
            )
            for i in range(n)
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GEBAEUDEVERSICHERUNG",
                label="x", gross_amount=gross, service_period_from=sp_from, service_period_to=sp_to,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        totals = []
        for year in (2025, 2026):
            inp = WegSettlementInput(
                period_start=date(year, 1, 1),
                period_end=date(year, 12, 31),
                property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
                units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
            )
            r = compute_weg_jahresabrechnung(inp)
            # Within each settlement the owners carry the windowed total exactly.
            assert sum((o.owner_cost_total for o in r.owners), Decimal("0.00")) == r.cost_total
            totals.append(r.cost_total)
        # Adjacent years telescope: cumulative cents never lose or double a cent.
        assert totals[0] + totals[1] == gross


# ===========================================================================
# I4-H: determinism (same input -> identical canonical payload + hash).
# ===========================================================================
class TestI4H_Determinism:
    @settings(max_examples=80)
    @given(
        meas=st.lists(mea_values(), min_size=1, max_size=5),
        cost=money_amounts(min_eur=1),
    )
    def test_payload_hash_stable(self, meas, cost):
        from app.engine.canonical import canonical_sha256
        from app.engine.snapshot import build_weg_snapshot_payload

        n = len(meas)
        units = tuple(
            UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
            for i, m in enumerate(meas)
        )
        owners = tuple(
            OwnerPeriodInput(unit_id=_U(10 + i), owner_profile_id=_U(100 + i), valid_from=date(2000, 1, 1), valid_to=None)
            for i in range(n)
        )
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER", label="x",
                gross_amount=cost, service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        inp = WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=pos, plan_advances=(),
        )
        r1 = compute_weg_jahresabrechnung(inp)
        r2 = compute_weg_jahresabrechnung(inp)
        h1 = canonical_sha256(build_weg_snapshot_payload(inp, r1))
        h2 = canonical_sha256(build_weg_snapshot_payload(inp, r2))
        assert h1 == h2


# ===========================================================================
# I4-J: the owners of a unit on the key date always bear exactly the unit's share (#404, #899).
#   Co-owner shares are ratios of any positive scale; a sole owner weighs 1. The costs of a unit
#   belong to its owners on the key date, the last day of the settlement period. An owner may hold
#   several rows of a unit (a seat changes hands and returns, the share changes its scale), and the
#   unit's amount is split once among the owners of the key date, never row by row (#747).
# ===========================================================================
def _share_values():
    """Any positive share with the six decimals the column stores, from 0.000001 to 1000."""
    return st.integers(min_value=1, max_value=10**9).map(lambda n: Decimal(n) / Decimal(10**6))


@st.composite
def _owner_timelines(draw):
    """A gap-free timeline of one unit: a base owner for the whole period plus co-owners
    over random stretches, each with its own positive share on any scale."""
    unit = _U(11)
    co_owners = draw(st.integers(min_value=0, max_value=4))
    # Without a co-owner the base owner is a sole owner; the span helpers below accept any value, or
    # none (the statement itself refuses one on the key date, Golden 16).
    base_share = draw(_share_values() if co_owners else st.one_of(st.none(), _share_values()))
    owners = [OwnerPeriodInput(unit_id=unit, owner_profile_id=_U(100), valid_from=date(2000, 1, 1),
                               valid_to=None, mea_share=base_share)]
    for i in range(co_owners):
        start = draw(st.dates(min_value=date(2024, 6, 1), max_value=date(2026, 6, 1)))
        end = draw(st.one_of(st.none(), st.dates(min_value=start, max_value=date(2026, 6, 1))))
        owners.append(OwnerPeriodInput(unit_id=unit, owner_profile_id=_U(101 + i), valid_from=start,
                                       valid_to=end, mea_share=draw(_share_values())))
    return unit, owners


class TestI4J_UnitOwnersBearTheUnitShare:
    @settings(max_examples=300)
    @given(timeline=_owner_timelines())
    def test_the_owners_on_the_key_date_bear_exactly_the_unit_for_any_positive_scale(self, timeline):
        from fractions import Fraction

        from app.engine.weg import _key_date_recipients, _unit_owner_spans

        unit_id, owners = timeline
        unit = UnitInput(id=unit_id, number="1", usage_type="WOHNUNG", mea=Decimal(1))
        cover = build_owner_cover(unit_id, YEAR_START, YEAR_END, owners)
        spans = _unit_owner_spans(unit, cover)
        # The spans tile the settlement period without gap or overlap ...
        assert spans[0].start == YEAR_START and spans[-1].end == YEAR_END
        assert all(a.end + timedelta(days=1) == b.start for a, b in zip(spans, spans[1:]))
        # ... in every span the owners' fractions are exactly the whole unit ...
        assert all(sum(span.fractions.values(), Fraction(0)) == 1 for span in spans)
        # ... so the owners of the key date, and only they, bear the unit: a sole owner all of it, co-owners
        # their share over the sum of the shares active on that day, whatever the scale.
        recipients = dict(_key_date_recipients(unit, cover, spans, YEAR_END))
        active = [o for o in owners if o.valid_from <= YEAR_END and (o.valid_to is None or o.valid_to >= YEAR_END)]
        assert set(recipients) == {o.owner_profile_id for o in active}
        assert sum(recipients.values(), Fraction(0)) == 1
        if len(active) > 1:
            total = sum((Fraction(o.mea_share) for o in active), Fraction(0))
            assert recipients == {o.owner_profile_id: Fraction(o.mea_share) / total for o in active}

    @settings(max_examples=250)
    @given(
        seat_weights=st.lists(st.integers(min_value=1, max_value=40), min_size=2, max_size=4),
        scales=st.tuples(st.sampled_from([1, 100]), st.sampled_from([1, 100])),
        scale_day=st.one_of(st.none(), st.integers(min_value=1, max_value=364)),
        changes=st.lists(st.lists(st.integers(min_value=1, max_value=364), max_size=3), min_size=4, max_size=4),
        meas=st.lists(mea_values(), min_size=2, max_size=3),
        shared_owner=st.booleans(),
        cost=money_amounts(min_eur=1, max_eur=50000),
        credit=st.booleans(),
    )
    def test_owners_with_several_rows_bear_the_key_date_share_within_the_two_step_rounding(
        self, seat_weights, scales, scale_day, changes, meas, shared_owner, cost, credit
    ):
        """Unit 0 has one co-owner seat per weight; a seat is held by one of two owners that take turns
        (so every owner has several rows, never two at once) and every row starts again at `scale_day`
        with the other scale (0.7 / 0.3 until the day, 30 / 70 from it). The seat shares add up to 1
        (or 100) as stored in six decimals on every day, so every day is accepted. Optionally the
        sole owner of unit 1 also holds the seat that is open on 31.12. (an owner of two units), and
        the position may be a credit.

        The unit's amount goes to the owners of the key date and is split once (ADR-0005), so:
        - the owners' amounts add up to the position and, unit by unit, to the unit's amount to the cent;
        - the owners of the key date, and only they, are charged;
        - the unit's amount is within one cent of its exact share (largest remainder), an owner's amount
          within one cent of its exact share per unit plus its fraction of the unit's one cent (the
          unit's cent and the cent of the split), never the drift of rows rounded one by one."""
        from fractions import Fraction

        sign = -1 if credit else 1
        amount = sign * cost
        unit_ids = [_U(10 + i) for i in range(len(meas))]
        key_scale = scales[1] if scale_day is not None else scales[0]
        owners = []
        holder_on_key_date = {}  # seat -> owner
        seat_share_on_key_date = {}
        total_weight = sum(seat_weights)
        for seat, weight in enumerate(seat_weights):
            def share_at(scale, weight=weight):
                return (Decimal(weight) / Decimal(total_weight) * scale).quantize(Decimal("0.000001"))

            days = sorted(set(changes[seat]))
            bounds = sorted(set(days) | ({scale_day} if scale_day is not None else set()))
            starts = [date(2000, 1, 1)] + [YEAR_START + timedelta(days=d) for d in bounds]
            ends = [s - timedelta(days=1) for s in starts[1:]] + [None]
            turn = 0
            for index, (start, end) in enumerate(zip(starts, ends)):
                if index and bounds[index - 1] in days:
                    turn += 1  # the seat changes hands
                holder = _U(100 + 2 * seat + turn % 2)
                scale = scales[1] if scale_day is not None and index and bounds[index - 1] >= scale_day else scales[0]
                owners.append(OwnerPeriodInput(unit_id=unit_ids[0], owner_profile_id=holder, valid_from=start,
                                               valid_to=end, mea_share=share_at(scale)))
                if end is None:
                    holder_on_key_date[seat] = holder
                    seat_share_on_key_date[seat] = share_at(key_scale)
        sole = {}
        for i in range(1, len(meas)):
            owner = holder_on_key_date[0] if shared_owner and i == 1 else _U(300 + i)
            sole[i] = owner
            owners.append(OwnerPeriodInput(unit_id=unit_ids[i], owner_profile_id=owner,
                                           valid_from=date(2000, 1, 1), valid_to=None))
        units = tuple(UnitInput(id=unit_ids[i], number=str(i), usage_type="WOHNUNG", mea=m)
                      for i, m in enumerate(meas))
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER", label="x",
                gross_amount=amount, service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        r = compute_weg_jahresabrechnung(WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=tuple(owners), cost_positions=pos, plan_advances=(),
        ))

        mea_total = sum((Fraction(m) for m in meas), Fraction(0))
        exact_unit = [Fraction(amount) * Fraction(m) / mea_total for m in meas]
        share_total = sum((Fraction(s) for s in seat_share_on_key_date.values()), Fraction(0))
        # fractions[owner] = [(unit index, fraction of that unit)] on the key date
        fractions: dict = {}
        for seat, owner in holder_on_key_date.items():
            fractions.setdefault(owner, []).append((0, Fraction(seat_share_on_key_date[seat]) / share_total))
        for i, owner in sole.items():
            fractions.setdefault(owner, []).append((i, Fraction(1)))

        charged = {o.owner_profile_id: o.owner_cost_total for o in r.owners}
        assert set(charged) == set(fractions)  # the owners of the key date, and only they
        assert sum(charged.values(), Decimal("0.00")) == amount == r.cost_total
        for index, unit in enumerate(sorted(r.units, key=lambda u: int(u.unit_number))):
            # the unit's amount is its exact share to the cent, and its owners' amounts add up to it
            assert abs(Fraction(unit.cost_total) - exact_unit[index]) < Fraction(1, 100)
            assert sum((x.amount for x in unit.recipients), Decimal("0.00")) == unit.cost_total
        for owner, parts in fractions.items():
            exact = sum((exact_unit[i] * f for i, f in parts), Fraction(0))
            # a sole owner of a unit carries only the unit's own rounding, a co-owner also the split's
            bound = sum((Fraction(1, 100) * (f + (f < 1)) for _, f in parts), Fraction(0))
            assert abs(Fraction(charged[owner]) - exact) < bound


@given(st.data(), st.integers(2, 6), st.integers(100000, 999999))
@settings(max_examples=60, deadline=None)
def test_block_shares_never_move_money(data, count, cents):
    from dataclasses import replace
    from app.engine.mietkonto import OwnerAdvanceChargeInput
    from app.engine.payment_blocks import BlockInputs, RecordPart, block_soll
    from app.engine.payment_record import build_payment_record
    from app.engine.types import WegBlockInput
    from app.engine.unit_account import Block, unit_expected_charges
    from app.engine.weg import compute_weg_jahresabrechnung as compute
    from app.services.weg_settlement_service import WegSettlementService
    from tests.engine.test_golden_weg import TestGolden1MeaTrivial
    from tests.weg_block_rows import Blocks, NEW

    base = TestGolden1MeaTrivial()._scenario()
    world = Blocks()
    units, first, second, groups, levy, advances = [], [], [], {}, [], []
    parts, charges, shares = {}, {}, {}
    for i in range(count):
        u = _U(100+i)
        units.append(UnitInput(id=u, number=str(i), usage_type='WOHNUNG', mea=Decimal(data.draw(st.integers(1, 500)))))
        change = YEAR_START + timedelta(days=data.draw(st.integers(1, 364)))
        for j, (start, end) in enumerate([(YEAR_START, change-timedelta(days=1)), (change, None)]):
            b = Block(u, start)
            n = data.draw(st.integers(1, 4))
            groups[b] = tuple(_U(1000+i*10+j*5+k) for k in range(n))
            for history in (first, second):
                cuts = [0, *sorted(data.draw(st.sets(st.integers(1, 99999), min_size=n-1, max_size=n-1))), 100000]
                history.extend(OwnerPeriodInput(u, owner, start, end, Decimal(cuts[k+1]-cuts[k])/1000)
                               for k, owner in enumerate(groups[b]))
            amount = CENT * data.draw(st.integers(-10000, 80000).filter(bool))
            world.owner_ids['b'] = groups[b][0]
            row = world.rows[world.pay(amount, u, day=str(start))]
            parts[row.id] = (RecordPart(u, amount, (None, None, row.payment_type), None, None, groups[b][0], start),)
            levy.extend(OwnerLevyInput(owner, _U(200+i*2+j), u, start, Decimal(25)) for owner in groups[b])
        owner = groups[Block(u, YEAR_START)][0]
        annual = CENT * data.draw(st.integers(10000, 90000))
        advances.append(OwnerAdvanceInput(owner, annual))
        shares[u, owner] = annual, annual
        charges[u] = unit_expected_charges([OwnerAdvanceChargeInput(owner, u, annual)], u, YEAR_START, YEAR_END,
                                            plan_start=YEAR_START, plan_end=YEAR_END)

    plans = WegSettlementService(None, _U(1), _U(2))._plan_units(shares, [])

    def statement(history):
        facts = BlockInputs(history, parts, charges, charges, (), {}, frozenset(charges), YEAR_START, YEAR_END)
        record = build_payment_record(world.rows.values(), YEAR_START, YEAR_END, engine=NEW, blocks=facts)
        soll = block_soll(history, charges)
        assert all(f.plan_soll == soll.get(b, 0) for b, f in record.blocks.items())
        inputs = WegBlockInput(hausgeld_soll=soll, paid=record.paid_by_block(), levy_paid=record.levy_by_block(),
                               reserve_paid={}, record_blocks=frozenset(record.blocks), owners=groups)
        inp = replace(base, units=tuple(units), owner_periods=tuple(history), blocks=inputs, engine_version=NEW,
                      cost_positions=(replace(base.cost_positions[0], gross_amount=cents*CENT),),
                      special_levies=tuple(levy), plan_advances=tuple(advances), plan_units=plans)
        result = compute(inp)
        assert sum(x.paid_advances for x in result.blocks) == sum(e.paid for e in record.entries)
        assert {u.unit_id: u.plan_advance for u in result.units} == {u.unit_id: u.plan_advance_total for u in plans}
        return result

    r = statement(first)
    assert r == statement(second)
    assert sum(x.owner_cost_total for x in r.blocks) == r.cost_total == cents*CENT
    assert sum(x.abrechnungsspitze for x in r.blocks) == r.abrechnungsspitze_total
    assert sum(x.plan_advance for x in r.blocks) == sum(u.plan_advance_total for u in plans)
    assert [x.unit_id for x in r.blocks if x.cost_lines] == [u.id for u in units]
    assert all(x.payment_amount == x.abrechnungsspitze + x.account_balance + x.levy_balance for x in r.blocks)
