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
#   belong to its owners on the key date, the last day of the settlement period.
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
    # Without a co-owner the base owner is a sole owner and may carry any value, or none.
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

    @settings(max_examples=150)
    @given(
        seat_weights=st.lists(st.integers(min_value=1, max_value=40), min_size=2, max_size=4),
        scale=st.sampled_from([1, 100]),
        changes=st.lists(st.lists(st.integers(min_value=1, max_value=364), max_size=2), min_size=4, max_size=4),
        meas=st.lists(mea_values(), min_size=2, max_size=3),
        cost=money_amounts(min_eur=1, max_eur=50000),
    )
    def test_accepted_scales_charge_every_owner_on_the_key_date_its_exact_share_within_one_cent(
        self, seat_weights, scale, changes, meas, cost
    ):
        """Unit 0 has one co-owner per seat; a seat may change hands during the year. The seat
        shares add up to 1 (or 100) as stored (six decimals), so every day is accepted. The owner
        of each seat on the key date is charged within a cent of cost * unit key share * seat
        fraction (an earlier holder of the seat is charged nothing), and everything is charged
        exactly once."""
        from fractions import Fraction

        shares = [(Decimal(w) / Decimal(sum(seat_weights)) * scale).quantize(Decimal("0.000001"))
                  for w in seat_weights]
        units = tuple(UnitInput(id=_U(10 + i), number=str(i), usage_type="WOHNUNG", mea=m)
                      for i, m in enumerate(meas))
        owners = []
        exact = {}  # owner -> exact share of the whole cost, as a Fraction
        mea_total = sum((Fraction(m) for m in meas), Fraction(0))
        share_total = sum((Fraction(s) for s in shares), Fraction(0))
        next_id = 100
        for seat, share in enumerate(shares):
            starts = [date(2000, 1, 1)] + [YEAR_START + timedelta(days=d) for d in sorted(set(changes[seat]))]
            ends = [s - timedelta(days=1) for s in starts[1:]] + [None]
            for start, end in zip(starts, ends):
                owner, next_id = _U(next_id), next_id + 1
                owners.append(OwnerPeriodInput(unit_id=_U(10), owner_profile_id=owner, valid_from=start,
                                               valid_to=end, mea_share=share))
                if end is None:  # the holder of the seat on 31.12.
                    exact[owner] = (Fraction(cost) * Fraction(meas[0]) / mea_total
                                    * Fraction(share) / share_total)
        for i in range(1, len(meas)):
            owner, next_id = _U(next_id), next_id + 1
            owners.append(OwnerPeriodInput(unit_id=_U(10 + i), owner_profile_id=owner,
                                           valid_from=date(2000, 1, 1), valid_to=None))
            exact[owner] = Fraction(cost) * Fraction(meas[i]) / mea_total
        pos = (
            WegCostPositionInput(
                cost_entry_id=_U(50), category_id=_U(99), category_code="GRUNDSTEUER", label="x",
                gross_amount=cost, service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="UMLAGEFAEHIG",
            ),
        )
        r = compute_weg_jahresabrechnung(WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=_U(1), name="WEG", management_type="WEG"),
            units=units, owner_periods=tuple(owners), cost_positions=pos, plan_advances=(),
        ))
        assert sum((o.owner_cost_total for o in r.owners), Decimal("0.00")) == cost
        assert sum(exact.values(), Fraction(0)) == Fraction(cost)
        assert {o.owner_profile_id for o in r.owners} == set(exact)
        for o in r.owners:
            assert abs(Fraction(o.owner_cost_total) - exact[o.owner_profile_id]) < Fraction(1, 100)
