"""Golden tests -- hand-computed Soll results, exact cents (section 9.1).

Each test is a fully hand-checked scenario; it asserts NOT only the end total
but the individual settlement-line amounts, key bases and time shares against
the hand computation, so a compensating double error cannot slip through.

The arithmetic for every value is shown inline in comments so a reviewer (or
auditor) can re-derive each cent by hand.  2025 is a non-leap year (365 days):
Jan-Jun = 181 days, Jul-Dec = 184; Jan-Mar = 90, Apr-Jul = 122, Aug-Dec = 153.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.engine.canonical import canonical_sha256
from app.engine.settlement import compute_bk_settlement
from app.engine.snapshot import build_snapshot_payload
from app.engine.types import (
    CostPositionInput,
    ExternalAmountInput,
    LeasePeriodInput,
    OwnerPeriodInput,
    PeriodOverlapError,
    PropertyInput,
    SettlementInput,
    UnitInput,
)

pytestmark = pytest.mark.no_db

YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


@pytest.mark.parametrize("amount", ["3650.00", "1000.01", "-1000.01"])
def test_short_windows_reconcile_successive_leases_and_owner_vacancy(amount):
    from app.engine.distribution import distribute_position
    from app.engine.periods import build_unit_cover

    inp = TestGolden3TenantChange()._scenario(_U(21), Decimal("0.00"))
    leases = [replace(inp.lease_periods[0], valid_to=date(2025, 9, 30)),
              replace(inp.lease_periods[1], valid_from=date(2025, 10, 1))]
    # A second unit is vacant all year, with an uneven area share.
    units = [inp.units[0], replace(inp.units[0], id=_U(12), area=Decimal("37"))]
    owners = [*inp.owner_periods, replace(inp.owner_periods[0], unit_id=_U(12))]
    covers = {u.id: build_unit_cover(u.id, YEAR_START, YEAR_END, leases, owners) for u in units}
    pos = replace(inp.cost_positions[0], gross_amount=Decimal(amount))
    full = distribute_position(pos, units, covers)
    windows = [(YEAR_START, date(2025, 9, 30)), (date(2025, 10, 1), YEAR_END)]
    short = [c for start, end in windows for c in distribute_position(
        pos, units, covers, period_start=start, period_end=end)]
    assert sum(c.amount for c in short) == Decimal(amount)
    for unit in units:
        for lease in (None, _U(21), _U(22)):
            assert sum(c.amount for c in short if c.unit_id == unit.id and c.cover.lease_agreement_id == lease) == sum(
                c.amount for c in full if c.unit_id == unit.id and c.cover.lease_agreement_id == lease)


def test_annual_source_in_explicit_ninety_day_window_costs_only_nine_hundred():
    inp = TestGolden3TenantChange()._scenario(_U(21), Decimal("0.00"))
    pos = replace(inp.cost_positions[0], gross_amount=Decimal("3650.00"))
    result = compute_bk_settlement(replace(inp, period_end=date(2025, 3, 31), cost_positions=(pos,)))
    assert result.total_cost == Decimal("900.00")
    assert result.computation[0].time_share_total_days == 365


def test_explicit_january_september_and_october_december_windows_keep_owner_case():
    inp = TestGolden3TenantChange()._scenario(_U(21), Decimal("0.00"))
    leases = (replace(inp.lease_periods[0], valid_to=date(2025, 9, 30)),
              replace(inp.lease_periods[1], valid_from=date(2025, 10, 1)))
    inp = replace(inp, lease_periods=leases, cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal("3650.00")),))
    a = compute_bk_settlement(replace(inp, period_end=date(2025, 9, 30)))
    b = compute_bk_settlement(replace(inp, target_lease_agreement_id=_U(22), period_start=date(2025, 10, 1)))
    assert (a.total_cost, b.total_cost) == (Decimal("2730.00"), Decimal("920.00"))
    assert a.total_cost + b.total_cost == Decimal("3650.00")


def test_undated_external_amount_matches_only_the_clipped_run_occupancy():
    inp = TestGolden3TenantChange()._scenario(_U(21), Decimal("0.00"))
    pos = replace(inp.cost_positions[0], tenant_distribution_key="EXTERNE_ABRECHNUNG",
                  external_amounts=(ExternalAmountInput(unit_id=inp.units[0].id, tenant_amount=Decimal("240.00")),))
    result = compute_bk_settlement(replace(inp, period_end=date(2025, 6, 30), cost_positions=(pos,)))
    assert result.total_cost == Decimal("240.00")


@pytest.mark.parametrize("amount", ["1000.01", "-1000.01"])
def test_many_short_windows_cutting_source_cells_reconcile_every_unit(amount):
    from datetime import timedelta
    from app.engine.distribution import distribute_position
    from app.engine.periods import build_unit_cover

    inp = TestGolden1FlaecheTrivial()._scenario(_U(21))
    pos = replace(inp.cost_positions[0], gross_amount=Decimal(amount))
    covers = {u.id: build_unit_cover(u.id, YEAR_START, YEAR_END, list(inp.lease_periods), list(inp.owner_periods)) for u in inp.units}
    full = distribute_position(pos, list(inp.units), covers)
    windows = [YEAR_START, date(2025, 3, 15), date(2025, 6, 23), date(2025, 12, 17), date(2026, 1, 1)]
    short = [c for start, stop in zip(windows, windows[1:]) for c in distribute_position(
        pos, list(inp.units), covers, period_start=start, period_end=stop - timedelta(days=1))]
    for unit in inp.units:
        assert sum(c.amount for c in short if c.unit_id == unit.id) == sum(c.amount for c in full if c.unit_id == unit.id)
    assert sum(c.amount for c in short) == Decimal(amount)


def _U(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


class TestGoldenCommercialPreallocation:
    def scenario(self):
        inp = TestGolden1FlaecheTrivial()._scenario(_U(21))
        units = tuple(replace(u, area=Decimal(area), usage_type=usage) for u, area, usage in zip(
            inp.units, ('60', '75', '65'), ('GEWERBE', 'WOHNUNG', 'WOHNUNG')))
        return replace(inp, units=units, cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('1200.00')),))

    @pytest.mark.parametrize('rule', [{}, {'commercial_share_percent': Decimal('50')}, {'commercial_amount': Decimal('600.00')}])
    def test_shop_and_flats_reconcile_with_and_without_an_explicit_rule(self, rule):
        inp = self.scenario()
        if rule:
            rule = {**rule, 'commercial_reason': 'Gastronomie, Restmüll 2 × 1.100 l'}
            inp = replace(inp, cost_positions=(replace(inp.cost_positions[0], **rule),))
        results = [compute_bk_settlement(replace(inp, target_lease_agreement_id=l.lease_agreement_id)) for l in inp.lease_periods]
        assert [r.total_cost for r in results] == list(map(Decimal, ('600.00', '321.43', '278.57') if rule else ('360', '450', '390')))
        assert sum(r.total_cost for r in results) == Decimal('1200.00')
        if rule:
            for result in results:
                assert 'Vorwegabzug Gewerbe 600,00 € – Gastronomie, Restmüll 2 × 1.100 l' in result.lines[0].note
                frozen = build_snapshot_payload(inp, result)['inputs']['cost_positions'][0]
                assert frozen['commercial_reason'] == rule['commercial_reason']

    def test_several_commercial_units_and_other_eligible_uses_keep_exact_group_cents(self):
        inp = self.scenario()
        units = (*inp.units, replace(inp.units[0], id=_U(14), number='4', area=Decimal('40')))
        # The non-commercial remainder includes supported parking/other units.
        units = (units[0], replace(units[1], usage_type='STELLPLATZ'), replace(units[2], usage_type='SONSTIGE'), units[3])
        leases = (*inp.lease_periods, replace(inp.lease_periods[0], lease_agreement_id=_U(24), unit_id=_U(14)))
        pos = replace(inp.cost_positions[0], gross_amount=Decimal('1200.01'),
            commercial_share_percent=Decimal('50'), commercial_reason='Measured commercial burden')
        inp = replace(inp, units=units, lease_periods=leases, cost_positions=(pos,))
        amounts = [compute_bk_settlement(replace(inp, target_lease_agreement_id=l.lease_agreement_id)).total_cost for l in leases]
        assert amounts == list(map(Decimal, ('360.01', '321.43', '278.57', '240.00')))
        assert sum(amounts) == Decimal('1200.01')

    def test_only_the_already_apportionable_amount_is_split(self):
        inp = self.scenario()
        pos = replace(inp.cost_positions[0], gross_amount=Decimal('2000'), tenant_apportionable='GEMISCHT_PRUEFEN',
            apportionable_tenant_amount=Decimal('1200'), commercial_amount=Decimal('600'), commercial_reason='Commercial waste')
        inp = replace(inp, cost_positions=(pos,))
        amounts = [compute_bk_settlement(replace(inp, target_lease_agreement_id=l.lease_agreement_id)).total_cost for l in inp.lease_periods]
        assert amounts == list(map(Decimal, ('600', '321.43', '278.57')))

    @pytest.mark.parametrize('rule', [
        {'commercial_share_percent': Decimal('50'), 'commercial_reason': '  '},
        {'commercial_share_percent': Decimal('101'), 'commercial_reason': 'Reason'},
        {'commercial_amount': Decimal('1200.01'), 'commercial_reason': 'Reason'},
        {'commercial_amount': Decimal('600'), 'commercial_share_percent': Decimal('50'), 'commercial_reason': 'Reason'},
    ])
    def test_invalid_commercial_rules_fail_loudly(self, rule):
        from app.engine.settlement import EngineValidationError
        inp = self.scenario()
        with pytest.raises(EngineValidationError, match='Vorwegabzug'):
            compute_bk_settlement(replace(inp, cost_positions=(replace(inp.cost_positions[0], **rule),)))

    def test_no_commercial_unit_keeps_the_former_result(self):
        inp = self.scenario()
        inp = replace(inp, units=tuple(replace(u, usage_type='WOHNUNG') for u in inp.units))
        assert compute_bk_settlement(inp).total_cost == Decimal('360.00')

    @pytest.mark.parametrize('amount,commercial', [('1200.02', '600.01'), ('0.03', '0.02'), ('0.00', '0.00')])
    def test_percentage_and_fixed_source_cents_agree_across_fiscal_boundaries(self, amount, commercial):
        inp = self.scenario()
        end = date(2027, 12, 31)
        inp = replace(inp, property=replace(inp.property, fiscal_year_start_month=7), period_end=end,
            lease_periods=tuple(replace(lease, valid_to=None) for lease in inp.lease_periods),
            units=tuple(replace(u, consumption=u.area) for u in inp.units))
        amounts = []
        for rule in ({'commercial_share_percent': Decimal('50')}, {'commercial_amount': Decimal(commercial)}):
            pos = replace(inp.cost_positions[0], gross_amount=Decimal(amount), service_period_to=end, tenant_distribution_key='VERBRAUCH',
                commercial_reason='Commercial burden', **rule)
            results = [compute_bk_settlement(replace(inp, cost_positions=(pos,),
                target_lease_agreement_id=l.lease_agreement_id)) for l in inp.lease_periods]
            amounts.append([result.total_cost for result in results])
            for part in results[0].period_results:
                assert Decimal(0) <= part.lines[0].amount <= part.lines[0].total_amount
        assert amounts[0][0] == Decimal(commercial)
        assert amounts[0] == amounts[1]
        assert sum(amounts[0]) == Decimal(amount)

    @pytest.mark.parametrize('key', ['WOHNFLAECHE', 'PERSONENZAHL', 'VERBRAUCH'])
    def test_group_cents_survive_tenant_changes_vacancy_and_adjacent_windows(self, key):
        from app.engine.periods import build_unit_cover
        from app.engine.types import HouseholdInput
        inp = self.scenario()
        units = tuple(replace(u, consumption=u.area, household=(HouseholdInput(YEAR_START, 1),
            HouseholdInput(YEAR_START, 1, True))) for u in inp.units)
        leases = (replace(inp.lease_periods[0], valid_to=date(2025, 9, 30)),
            inp.lease_periods[1], replace(inp.lease_periods[2], valid_from=date(2025, 3, 1)),
            replace(inp.lease_periods[0], lease_agreement_id=_U(24), valid_from=date(2025, 10, 1)))
        pos = replace(inp.cost_positions[0], gross_amount=Decimal('1200.01'), tenant_distribution_key=key,
            commercial_share_percent=Decimal('50'), commercial_reason='Commercial burden')
        inp = replace(inp, units=units, lease_periods=leases, cost_positions=(pos,))
        results = [compute_bk_settlement(replace(inp, target_lease_agreement_id=l.lease_agreement_id)) for l in leases]
        vacancy = sum(v.amount for v in results[0].vacancy_attribution)
        assert results[0].total_cost + results[3].total_cost == Decimal('600.01')
        assert results[1].total_cost + results[2].total_cost + vacancy == Decimal('600.00')
        for lease, whole in zip(leases, results):
            windows = [(YEAR_START, date(2025, 5, 13)), (date(2025, 5, 14), YEAR_END)]
            parts = [compute_bk_settlement(replace(inp, target_lease_agreement_id=lease.lease_agreement_id,
                period_start=a, period_end=b)) for a, b in windows]
            assert sum(r.total_cost for r in parts) == whole.total_cost
        # The unchanged cover builder still attributes the vacant flat to its owner.
        assert build_unit_cover(units[2].id, YEAR_START, YEAR_END, list(leases), list(inp.owner_periods))[0].kind == 'VACANCY'


def _cost_lines(result):
    return {ln.category_code: ln for ln in result.lines if ln.line_type == "COST"}


def _line(result, line_type):
    return next(ln for ln in result.lines if ln.line_type == line_type)


# ===========================================================================
# Golden 1: trivial Flaeche -- 1200 over 75/50/25 -> 600/400/200
# ===========================================================================
class TestGolden1FlaecheTrivial:
    def _scenario(self, target):
        prop = _U(1)
        u1, u2, u3 = _U(11), _U(12), _U(13)
        l1, l2, l3 = _U(21), _U(22), _U(23)
        own = _U(31)
        units = tuple(
            UnitInput(id=u, number=str(i + 1), usage_type="WOHNUNG", area=a, mea=a)
            for i, (u, a) in enumerate(
                [(u1, Decimal("75")), (u2, Decimal("50")), (u3, Decimal("25"))]
            )
        )
        leases = tuple(
            LeasePeriodInput(
                lease_agreement_id=l,
                unit_id=u,
                tenant_profile_id=_U(40 + i),
                valid_from=YEAR_START,
                valid_to=YEAR_END,
            )
            for i, (l, u) in enumerate([(l1, u1), (l2, u2), (l3, u3)])
        )
        owners = tuple(
            OwnerPeriodInput(unit_id=u, owner_profile_id=own, valid_from=date(2000, 1, 1), valid_to=None)
            for u in (u1, u2, u3)
        )
        pos = (
            CostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="GRUNDSTEUER",
                label="Grundsteuer",
                gross_amount=Decimal("1200.00"),
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                tenant_distribution_key="WOHNFLAECHE",
                tenant_apportionable="UMLAGEFAEHIG",
            ),
        )
        return SettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=prop, name="Haus", management_type="MIET"),
            target_lease_agreement_id=target,
            units=units,
            lease_periods=leases,
            owner_periods=owners,
            cost_positions=pos,
            advance_payments_total=Decimal("0.00"),
        )

    def test_three_units(self):
        # 1200 * 75/150 = 600 ; * 50/150 = 400 ; * 25/150 = 200.
        r1 = compute_bk_settlement(self._scenario(_U(21)))
        r2 = compute_bk_settlement(self._scenario(_U(22)))
        r3 = compute_bk_settlement(self._scenario(_U(23)))
        assert _cost_lines(r1)["GRUNDSTEUER"].amount == Decimal("600.00")
        assert _cost_lines(r2)["GRUNDSTEUER"].amount == Decimal("400.00")
        assert _cost_lines(r3)["GRUNDSTEUER"].amount == Decimal("200.00")
        # Key base recorded for the rechenweg.
        ln = _cost_lines(r1)["GRUNDSTEUER"]
        assert ln.distribution_base_total == Decimal("150.000000")
        assert ln.distribution_base_share == Decimal("75.000000")
        assert ln.total_amount == Decimal("1200.00")
        # sum of the three tenant shares == G
        assert (
            _cost_lines(r1)["GRUNDSTEUER"].amount
            + _cost_lines(r2)["GRUNDSTEUER"].amount
            + _cost_lines(r3)["GRUNDSTEUER"].amount
        ) == Decimal("1200.00")


@pytest.mark.parametrize("advance,heating,advance_rounded,heating_rounded,operating_subtotal,heating_subtotal,balance", [
    # Costs 600.00; 100.125 -> 100.13 and 20.125 -> 20.13 (half-even would give .12 for both).
    #   Betriebskosten abzueglich Vorauszahlungen 600.00 - 100.13 = 499.87; Heizkosten 0.00 - 20.13 = -20.13;
    #   balance 600.00 - 100.13 - 20.13 = 479.74 = 499.87 - 20.13.
    ("100.125", "20.125", "100.13", "20.13", "499.87", "-20.13", "479.74"),
    # Net refunds: -100.125 -> -100.13 and -20.125 -> -20.13 (the tie goes to the larger magnitude, as for a positive
    # value). 600.00 + 100.13 = 700.13; 0.00 + 20.13 = 20.13; balance 600.00 + 100.13 + 20.13 = 720.26.
    ("-100.125", "-20.125", "-100.13", "-20.13", "700.13", "20.13", "720.26"),
])
def test_advance_payments_on_a_half_cent_round_commercially(
    advance, heating, advance_rounded, heating_rounded, operating_subtotal, heating_subtotal, balance,
):
    inp = replace(TestGolden1FlaecheTrivial()._scenario(_U(21)),
                  advance_payments_total=Decimal(advance), heating_advance_payments_total=Decimal(heating))
    result = compute_bk_settlement(inp)
    assert result.total_cost == Decimal("600.00")
    assert (result.advance_payments_total, result.heating_advance_payments_total) == (
        Decimal(advance_rounded), Decimal(heating_rounded))
    by_label = {line.label: line.amount for line in result.lines if line.label}
    assert by_label["Betriebskosten abzüglich Vorauszahlungen"] == Decimal(operating_subtotal)
    assert by_label["Heizkosten abzüglich Vorauszahlungen"] == Decimal(heating_subtotal)
    assert result.balance == Decimal(balance)
    # The balance is the cost total less both advances, and the two subtotals add up to it.
    assert result.balance == result.total_cost - result.advance_payments_total - result.heating_advance_payments_total
    assert Decimal(operating_subtotal) + Decimal(heating_subtotal) == result.balance


# ===========================================================================
# Golden 3: unterjaehriger Mieterwechsel (the core ADR-0004 case)
# ===========================================================================
class TestGolden3TenantChange:
    def _scenario(self, target, advance):
        prop = _U(1)
        unit = _U(11)
        la, lb = _U(21), _U(22)
        own = _U(31)
        units = (
            UnitInput(id=unit, number="1", usage_type="WOHNUNG", area=Decimal("100"), mea=Decimal("100")),
        )
        leases = (
            LeasePeriodInput(
                lease_agreement_id=la,
                unit_id=unit,
                tenant_profile_id=_U(41),
                valid_from=date(2025, 1, 1),
                valid_to=date(2025, 6, 30),
                tenant_name="Mieter A",
            ),
            LeasePeriodInput(
                lease_agreement_id=lb,
                unit_id=unit,
                tenant_profile_id=_U(42),
                valid_from=date(2025, 7, 1),
                valid_to=date(2025, 12, 31),
                tenant_name="Mieter B",
            ),
        )
        owners = (
            OwnerPeriodInput(unit_id=unit, owner_profile_id=own, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            CostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="GRUNDSTEUER",
                label="Grundsteuer",
                gross_amount=Decimal("1200.00"),
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                tenant_distribution_key="WOHNFLAECHE",
                tenant_apportionable="UMLAGEFAEHIG",
            ),
        )
        return SettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=prop, name="Haus", management_type="MIET"),
            target_lease_agreement_id=target,
            units=units,
            lease_periods=leases,
            owner_periods=owners,
            cost_positions=pos,
            advance_payments_total=advance,
        )

    def test_overlapping_leases_are_refused_naming_the_unit(self):
        # Tenant A until 31 July, tenant B from 1 July: the refusal says at which unit.
        inp = self._scenario(_U(21), Decimal("0.00"))
        first, second = inp.lease_periods
        with pytest.raises(PeriodOverlapError) as refused:
            compute_bk_settlement(replace(inp, lease_periods=(replace(first, valid_to=date(2025, 7, 31)), second)))
        assert str(refused.value) == (
            "Bei Einheit 1: Zwei Mietverhältnisse überschneiden sich (im berechneten Zeitraum 01.01.2025 bis 31.07.2025 "
            "und 01.07.2025 bis 31.12.2025). Bitte prüfen Sie Beginn und Ende der Mietverträge.")

    def test_tenant_a_and_b_day_exact(self):
        # A: 1200 * 181/365 = 595.0684... -> 595.07
        # B: 1200 * 184/365 = 604.9315... -> 604.93 ; A + B == 1200.00 exactly.
        rA = compute_bk_settlement(self._scenario(_U(21), Decimal("600.00")))
        rB = compute_bk_settlement(self._scenario(_U(22), Decimal("600.00")))
        a = _cost_lines(rA)["GRUNDSTEUER"]
        b = _cost_lines(rB)["GRUNDSTEUER"]
        assert a.amount == Decimal("595.07")
        assert a.time_share_days == 181
        assert a.time_share_total_days == 365
        assert b.amount == Decimal("604.93")
        assert b.time_share_days == 184
        assert a.amount + b.amount == Decimal("1200.00")
        # Soll - Vorauszahlung: A 595.07 - 600.00 = -4.93 (Guthaben)
        assert rA.balance == Decimal("-4.93")
        assert _line(rA, "BALANCE").label == "Guthaben"
        # B 604.93 - 600.00 = 4.93 (Nachzahlung)
        assert rB.balance == Decimal("4.93")
        assert _line(rB, "BALANCE").label == "Nachzahlung"

    def test_no_vacancy_between_back_to_back_leases(self):
        rA = compute_bk_settlement(self._scenario(_U(21), Decimal("0.00")))
        # Auszug 30.06 / Einzug 01.07 -> no vacancy at all (section 3.4).
        assert rA.vacancy_attribution == ()


# ===========================================================================
# Golden 4: Leerstand -> Eigentuemer
# ===========================================================================
class TestGolden4Vacancy:
    def _scenario(self, target):
        prop = _U(1)
        unit = _U(11)
        la, lb = _U(21), _U(22)
        own = _U(31)
        units = (
            UnitInput(id=unit, number="1", usage_type="WOHNUNG", area=Decimal("100"), mea=Decimal("100")),
        )
        # A: 01.01-31.03 (90), Vacancy 01.04-31.05 (61), B: 01.06-31.12 (214).
        leases = (
            LeasePeriodInput(
                lease_agreement_id=la,
                unit_id=unit,
                tenant_profile_id=_U(41),
                valid_from=date(2025, 1, 1),
                valid_to=date(2025, 3, 31),
            ),
            LeasePeriodInput(
                lease_agreement_id=lb,
                unit_id=unit,
                tenant_profile_id=_U(42),
                valid_from=date(2025, 6, 1),
                valid_to=date(2025, 12, 31),
            ),
        )
        owners = (
            OwnerPeriodInput(unit_id=unit, owner_profile_id=own, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            CostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="GRUNDSTEUER",
                label="Grundsteuer",
                gross_amount=Decimal("1200.00"),
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                tenant_distribution_key="WOHNFLAECHE",
                tenant_apportionable="UMLAGEFAEHIG",
            ),
        )
        return SettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=prop, name="Haus", management_type="MIET"),
            target_lease_agreement_id=target,
            units=units,
            lease_periods=leases,
            owner_periods=owners,
            cost_positions=pos,
            advance_payments_total=Decimal("0.00"),
        )

    def test_vacancy_goes_to_owner_not_tenant(self):
        # A: 1200 * 90/365 = 295.89 ; B: 1200 * 214/365 = 703.56 ;
        # vacancy: 1200 * 61/365 = 200.55 -> owner. Sum = 1200.00.
        rA = compute_bk_settlement(self._scenario(_U(21)))
        rB = compute_bk_settlement(self._scenario(_U(22)))
        assert _cost_lines(rA)["GRUNDSTEUER"].amount == Decimal("295.89")
        assert _cost_lines(rA)["GRUNDSTEUER"].time_share_days == 90
        assert _cost_lines(rB)["GRUNDSTEUER"].amount == Decimal("703.56")
        assert _cost_lines(rB)["GRUNDSTEUER"].time_share_days == 214
        # Vacancy attributed to the owner, 61 days, not in either tenant bill.
        own = _U(31)
        vac = [v for v in rA.vacancy_attribution if v.cost_entry_id == _U(50)]
        assert len(vac) == 1
        assert vac[0].days == 61
        assert vac[0].owner_profile_id == own
        assert vac[0].amount == Decimal("200.55")
        # Completeness: tenant A + tenant B + vacancy == G.
        assert (
            _cost_lines(rA)["GRUNDSTEUER"].amount
            + _cost_lines(rB)["GRUNDSTEUER"].amount
            + vac[0].amount
        ) == Decimal("1200.00")


# ===========================================================================
# Golden 6: Leistungszeitraum ueber Jahresgrenze (belongs by service_period)
# ===========================================================================
class TestGolden6CrossYear:
    def test_december_2025_service_in_2025_settlement(self):
        # An invoice dated Jan 2026 but with service period Dec 2025 belongs in
        # the 2025 settlement (via service_period, not invoice_date; SDD 14).
        # Here the position's service period is fully Dec 2025 -> fully inside
        # the 2025 settlement; the single tenant bears 100%.
        prop = _U(1)
        unit = _U(11)
        la = _U(21)
        own = _U(31)
        units = (
            UnitInput(id=unit, number="1", usage_type="WOHNUNG", area=Decimal("100"), mea=Decimal("100")),
        )
        leases = (
            LeasePeriodInput(
                lease_agreement_id=la,
                unit_id=unit,
                tenant_profile_id=_U(41),
                valid_from=date(2024, 1, 1),
                valid_to=None,
            ),
        )
        owners = (
            OwnerPeriodInput(unit_id=unit, owner_profile_id=own, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            CostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="HEIZUNG_NACH",
                label="Heizung Nachberechnung Dez 2025",
                gross_amount=Decimal("300.00"),
                service_period_from=date(2025, 12, 1),
                service_period_to=date(2025, 12, 31),
                tenant_distribution_key="WOHNFLAECHE",
                tenant_apportionable="UMLAGEFAEHIG",
            ),
        )
        inp = SettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=prop, name="Haus", management_type="MIET"),
            target_lease_agreement_id=la,
            units=units,
            lease_periods=leases,
            owner_periods=owners,
            cost_positions=pos,
            advance_payments_total=Decimal("0.00"),
        )
        r = compute_bk_settlement(inp)
        ln = _cost_lines(r)["HEIZUNG_NACH"]
        # service period 31 days, tenant occupies all of it -> full 300.00.
        assert ln.amount == Decimal("300.00")
        assert ln.time_share_days == 31
        assert ln.time_share_total_days == 31


# ===========================================================================
# Golden 7: externe Abrechnung mit Zwischenablesung bei Mieterwechsel
# ===========================================================================
class TestGolden7ExternalWithMidYearReading:
    def test_external_amounts_assigned_per_occupancy_not_time_split(self):
        # Heating external: A's slice = 240.00, B's slice = 360.00 (Zwischen-
        # ablesung at the change). These are assigned DIRECTLY -- NOT re-split
        # by days (that is the point of EXTERNE_ABRECHNUNG, section 5.2).
        prop = _U(1)
        unit = _U(11)
        la, lb = _U(21), _U(22)
        own = _U(31)
        units = (
            UnitInput(id=unit, number="1", usage_type="WOHNUNG", area=Decimal("100"), mea=Decimal("100")),
        )
        leases = (
            LeasePeriodInput(
                lease_agreement_id=la,
                unit_id=unit,
                tenant_profile_id=_U(41),
                valid_from=date(2025, 1, 1),
                valid_to=date(2025, 6, 30),
            ),
            LeasePeriodInput(
                lease_agreement_id=lb,
                unit_id=unit,
                tenant_profile_id=_U(42),
                valid_from=date(2025, 7, 1),
                valid_to=date(2025, 12, 31),
            ),
        )
        owners = (
            OwnerPeriodInput(unit_id=unit, owner_profile_id=own, valid_from=date(2000, 1, 1), valid_to=None),
        )
        pos = (
            CostPositionInput(
                cost_entry_id=_U(50),
                category_id=_U(99),
                category_code="HEIZUNG",
                label="Heizung/Warmwasser",
                gross_amount=Decimal("600.00"),
                service_period_from=YEAR_START,
                service_period_to=YEAR_END,
                tenant_distribution_key="EXTERNE_ABRECHNUNG",
                tenant_apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN",
                external_amounts=(
                    ExternalAmountInput(
                        unit_id=unit,
                        tenant_amount=Decimal("240.00"),
                        period_from=date(2025, 1, 1),
                        period_to=date(2025, 6, 30),
                    ),
                    ExternalAmountInput(
                        unit_id=unit,
                        tenant_amount=Decimal("360.00"),
                        period_from=date(2025, 7, 1),
                        period_to=date(2025, 12, 31),
                    ),
                ),
            ),
        )

        def run(t):
            return compute_bk_settlement(
                SettlementInput(
                    period_start=YEAR_START,
                    period_end=YEAR_END,
                    property=PropertyInput(id=prop, name="Haus", management_type="MIET"),
                    target_lease_agreement_id=t,
                    units=units,
                    lease_periods=leases,
                    owner_periods=owners,
                    cost_positions=pos,
                    advance_payments_total=Decimal("0.00"),
                )
            )

        rA = run(la)
        rB = run(lb)
        # A bears exactly its external slice (240.00), NOT 600*181/365.
        assert _cost_lines(rA)["HEIZUNG"].amount == Decimal("240.00")
        assert _cost_lines(rB)["HEIZUNG"].amount == Decimal("360.00")
        assert _cost_lines(rA)["HEIZUNG"].note == "extern abgerechnet (Messdienst)"
        assert _cost_lines(rA)["HEIZUNG"].amount + _cost_lines(rB)["HEIZUNG"].amount == Decimal("600.00")


# ===========================================================================
# Golden 5 + 8: Mischobjekt (exit) + snapshot/hash determinism
# ===========================================================================
class TestGolden5ExitScenario:
    """The DIRECT image of the M3 exit criterion (section 9.1 #5).

    Mischobjekt, 4 units:
      U1 WOHNUNG area 80, mea 300, consumption 30 -- tenant A (Jan-Jun) / B (Jul-Dec)
      U2 WOHNUNG area 60, mea 250, consumption 20 -- owner-occupied all year (no lease)
      U3 WOHNUNG area 50, mea 200, consumption 10 -- C (Jan-Mar), VACANCY (Apr-Jul), D (Aug-Dec)
      U4 GEWERBE  area 100, mea 250, consumption 40 -- tenant E all year
    sum(area) = 290, sum(mea) = 1000, sum(consumption) = 100.

    Positions (different keys + CO2 + Hausmeister + non-apportionable):
      GRUNDSTEUER 2900 WOHNFLAECHE; MUELL 480 EINHEIT; WASSER 600 VERBRAUCH;
      HEIZUNG 950 EXTERNE_ABRECHNUNG (per occupancy slice);
      CO2 (eff 350) WOHNFLAECHE TEILWEISE_PRUEFEN;
      HAUSMEISTER (eff 720) WOHNFLAECHE GEMISCHT_PRUEFEN;
      VERWALTERKOSTEN 1200 MEA NICHT_UMLAGEFAEHIG (must NOT appear).
    """

    def _scenario(self, target, advance):
        prop = _U(1)
        u1, u2, u3, u4 = _U(11), _U(12), _U(13), _U(14)
        lA, lB, lC, lD, lE = _U(21), _U(22), _U(23), _U(24), _U(25)
        own = _U(31)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", area=Decimal("80"), mea=Decimal("300"), consumption=Decimal("30")),
            UnitInput(id=u2, number="2", usage_type="WOHNUNG", area=Decimal("60"), mea=Decimal("250"), consumption=Decimal("20")),
            UnitInput(id=u3, number="3", usage_type="WOHNUNG", area=Decimal("50"), mea=Decimal("200"), consumption=Decimal("10")),
            UnitInput(id=u4, number="4", usage_type="GEWERBE", area=Decimal("100"), mea=Decimal("250"), consumption=Decimal("40")),
        )
        leases = (
            LeasePeriodInput(lease_agreement_id=lA, unit_id=u1, tenant_profile_id=_U(41), valid_from=date(2025, 1, 1), valid_to=date(2025, 6, 30), tenant_name="Mieter A"),
            LeasePeriodInput(lease_agreement_id=lB, unit_id=u1, tenant_profile_id=_U(42), valid_from=date(2025, 7, 1), valid_to=date(2025, 12, 31), tenant_name="Mieter B"),
            LeasePeriodInput(lease_agreement_id=lC, unit_id=u3, tenant_profile_id=_U(43), valid_from=date(2025, 1, 1), valid_to=date(2025, 3, 31), tenant_name="Mieter C"),
            LeasePeriodInput(lease_agreement_id=lD, unit_id=u3, tenant_profile_id=_U(44), valid_from=date(2025, 8, 1), valid_to=date(2025, 12, 31), tenant_name="Mieter D"),
            LeasePeriodInput(lease_agreement_id=lE, unit_id=u4, tenant_profile_id=_U(45), valid_from=date(2025, 1, 1), valid_to=date(2025, 12, 31), tenant_name="Gewerbe E"),
        )
        owners = tuple(
            OwnerPeriodInput(unit_id=u, owner_profile_id=own, valid_from=date(2000, 1, 1), valid_to=None)
            for u in (u1, u2, u3, u4)
        )
        cat = _U(99)
        positions = (
            CostPositionInput(cost_entry_id=_U(50), category_id=cat, category_code="GRUNDSTEUER", label="Grundsteuer", gross_amount=Decimal("2900.00"), service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key="WOHNFLAECHE", tenant_apportionable="UMLAGEFAEHIG"),
            CostPositionInput(cost_entry_id=_U(51), category_id=cat, category_code="MUELL", label="Muellabfuhr", gross_amount=Decimal("480.00"), service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key="EINHEIT", tenant_apportionable="UMLAGEFAEHIG"),
            CostPositionInput(cost_entry_id=_U(52), category_id=cat, category_code="WASSER", label="Kaltwasser", gross_amount=Decimal("600.00"), service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key="VERBRAUCH", tenant_apportionable="UMLAGEFAEHIG"),
            CostPositionInput(
                cost_entry_id=_U(53), category_id=cat, category_code="HEIZUNG", label="Heizung/Warmwasser", gross_amount=Decimal("950.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                tenant_distribution_key="EXTERNE_ABRECHNUNG", tenant_apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN",
                external_amounts=(
                    ExternalAmountInput(unit_id=u1, tenant_amount=Decimal("210.00"), period_from=date(2025, 1, 1), period_to=date(2025, 6, 30)),
                    ExternalAmountInput(unit_id=u1, tenant_amount=Decimal("190.00"), period_from=date(2025, 7, 1), period_to=date(2025, 12, 31)),
                    ExternalAmountInput(unit_id=u3, tenant_amount=Decimal("100.00"), period_from=date(2025, 1, 1), period_to=date(2025, 3, 31)),
                    ExternalAmountInput(unit_id=u3, tenant_amount=Decimal("150.00"), period_from=date(2025, 8, 1), period_to=date(2025, 12, 31)),
                    ExternalAmountInput(unit_id=u4, tenant_amount=Decimal("300.00"), period_from=date(2025, 1, 1), period_to=date(2025, 12, 31)),
                ),
            ),
            CostPositionInput(cost_entry_id=_U(54), category_id=cat, category_code="CO2", label="CO2-Kosten (Mieteranteil)", gross_amount=Decimal("500.00"), service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key="WOHNFLAECHE", tenant_apportionable="TEILWEISE_PRUEFEN", apportionable_tenant_amount=Decimal("350.00")),
            CostPositionInput(cost_entry_id=_U(55), category_id=cat, category_code="HAUSMEISTER", label="Hausmeister (umlagefaehiger Anteil)", gross_amount=Decimal("1000.00"), service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key="WOHNFLAECHE", tenant_apportionable="GEMISCHT_PRUEFEN", apportionable_tenant_amount=Decimal("720.00")),
            CostPositionInput(cost_entry_id=_U(56), category_id=cat, category_code="VERWALTERKOSTEN", label="WEG-Verwalter", gross_amount=Decimal("1200.00"), service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key="MEA", tenant_apportionable="NICHT_UMLAGEFAEHIG"),
        )
        return SettlementInput(
            period_start=YEAR_START,
            period_end=YEAR_END,
            property=PropertyInput(id=prop, name="Mischhaus", management_type="MISCH"),
            target_lease_agreement_id=target,
            units=units,
            lease_periods=leases,
            owner_periods=owners,
            cost_positions=positions,
            advance_payments_total=advance,
        )

    def test_tenant_a_full_bill(self):
        # Tenant A = U1, Jan-Jun (181/365). Hand computation:
        #   GRUNDSTEUER U1 = 2900*80/290 = 800.00; A = 800*181/365 = 396.71
        #   MUELL U1 = 480/4 = 120.00; A = 120*181/365 = 59.51
        #   WASSER U1 = 600*30/100 = 180.00; A = 180*181/365 = 89.26
        #   HEIZUNG A (external direct) = 210.00
        #   CO2 U1 = 350*80/290 = 96.5517...; A = *181/365 = 47.88
        #   HAUSMEISTER U1 = 720*80/290 = 198.6206...; A = *181/365 = 98.49
        #   VERWALTERKOSTEN: NOT apportionable -> absent.
        #   total = 396.71+59.51+89.26+210.00+47.88+98.49 = 901.85
        r = compute_bk_settlement(self._scenario(_U(21), Decimal("700.00")))
        cl = _cost_lines(r)
        assert "VERWALTERKOSTEN" not in cl  # I-F
        assert cl["GRUNDSTEUER"].amount == Decimal("396.71")
        assert cl["MUELL"].amount == Decimal("59.51")
        assert cl["WASSER"].amount == Decimal("89.26")
        assert cl["HEIZUNG"].amount == Decimal("210.00")
        assert cl["CO2"].amount == Decimal("47.88")
        assert cl["HAUSMEISTER"].amount == Decimal("98.49")
        assert r.total_cost == Decimal("901.85")
        # Soll - Vorauszahlung 700 -> 201.85 Nachzahlung.
        assert r.balance == Decimal("201.85")
        assert _line(r, "BALANCE").label == "Nachzahlung"
        # CO2 / Hausmeister notes (BGH hint on partial apportionment).
        assert cl["CO2"].note == "nur Mieteranteil (CO2)"
        assert cl["HAUSMEISTER"].note == "nur umlagefähiger Anteil"
        assert cl["CO2"].total_amount == Decimal("350.00")  # effective, not gross 500

    def test_gewerbe_no_vorwegabzug(self):
        # M3-A5: Gewerbe E participates by the chosen key like any unit; no
        # automatic Vorwegabzug. U4 GRUNDSTEUER = 2900*100/290 = 1000.00.
        r = compute_bk_settlement(self._scenario(_U(25), Decimal("1500.00")))
        assert _cost_lines(r)["GRUNDSTEUER"].amount == Decimal("1000.00")
        assert _cost_lines(r)["WASSER"].amount == Decimal("240.00")  # 600*40/100

    def test_vacancy_unit_owner_bears_gap(self):
        # U3: C (90 days) + D (153 days) + vacancy (122 days -> owner) = full
        # U3 share. For GRUNDSTEUER U3 full = 2900*50/290 = 500.00:
        #   C = 500*90/365 = 123.29 ; D = 500*153/365 = 209.59 ;
        #   vacancy = 500*122/365 = 167.12 -> owner. 123.29+209.59+167.12 = 500.00
        rC = compute_bk_settlement(self._scenario(_U(23), Decimal("200.00")))
        rD = compute_bk_settlement(self._scenario(_U(24), Decimal("300.00")))
        assert _cost_lines(rC)["GRUNDSTEUER"].amount == Decimal("123.29")
        assert _cost_lines(rD)["GRUNDSTEUER"].amount == Decimal("209.59")
        gs_vac = [
            v
            for v in rC.vacancy_attribution
            if v.cost_entry_id == _U(50) and v.unit_id == _U(13)
        ]
        assert len(gs_vac) == 1
        assert gs_vac[0].days == 122
        assert gs_vac[0].amount == Decimal("167.12")
        assert gs_vac[0].owner_profile_id == _U(31)
        assert (
            _cost_lines(rC)["GRUNDSTEUER"].amount
            + _cost_lines(rD)["GRUNDSTEUER"].amount
            + gs_vac[0].amount
        ) == Decimal("500.00")

    def test_snapshot_hash_deterministic(self):
        # Golden 8: finalize the same inputs twice -> identical hash.
        inp = self._scenario(_U(21), Decimal("700.00"))
        r1 = compute_bk_settlement(inp)
        r2 = compute_bk_settlement(inp)
        h1 = canonical_sha256(build_snapshot_payload(inp, r1))
        h2 = canonical_sha256(build_snapshot_payload(inp, r2))
        assert h1 == h2
        assert len(h1) == 64


def persons_scenario(year=2026):
    from app.engine.types import HouseholdInput
    start, end = date(year, 1, 1), date(year, 12, 31)
    inp = TestGolden1FlaecheTrivial()._scenario(_U(21))
    return replace(inp, period_start=start, period_end=end,
        units=(replace(inp.units[0], household=(HouseholdInput(start, 2), HouseholdInput(date(year, 6, 1), 3))),
               replace(inp.units[1], household=(HouseholdInput(start, 1, True), HouseholdInput(date(year, 3, 1), 1)))),
        lease_periods=(replace(inp.lease_periods[0], valid_from=start, valid_to=None),
                       replace(inp.lease_periods[1], valid_from=date(year, 3, 1), valid_to=None)),
        owner_periods=inp.owner_periods[:2],
        cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal('1250.00'),
            service_period_from=start, service_period_to=end, tenant_distribution_key='PERSONENZAHL'),))


def test_person_days_include_household_changes_and_owner_vacancy_once():
    inp = persons_scenario()
    anna = compute_bk_settlement(inp)
    bernd = compute_bk_settlement(replace(inp, target_lease_agreement_id=_U(22)))
    line = anna.lines[0]
    assert line.distribution_base_share == 944
    assert line.distribution_base_total == 1309
    assert '944' in line.note and 'Personentage' in line.note
    assert bernd.lines[0].distribution_base_share == 306
    assert (anna.total_cost, bernd.total_cost) == (Decimal('901.45'), Decimal('292.21'))
    assert sum(v.amount for v in anna.vacancy_attribution) == Decimal('56.34')
    assert anna.total_cost + bernd.total_cost + sum(v.amount for v in anna.vacancy_attribution) == Decimal('1250.00')
    snapshot = build_snapshot_payload(inp, anna)
    assert snapshot['inputs']['units'][0]['household'][1]['persons'] == 3
    assert snapshot['result']['lines'][0]['distribution_base_share'] == '944.000000'


@pytest.mark.parametrize('vacancy,missing_from', [(False, '01.03.2026'), (True, '01.01.2026')])
def test_person_days_never_substitute_the_other_household_stream(vacancy, missing_from):
    from app.engine.rounding import DistributionError
    inp = persons_scenario()
    unit = replace(inp.units[1], household=tuple(r for r in inp.units[1].household if r.is_vacancy != vacancy))
    with pytest.raises(DistributionError, match=f'Handeingabe erforderlich: Personenzahl für Einheit 2 ab {missing_from} fehlt'):
        compute_bk_settlement(replace(inp, units=(inp.units[0], unit)))


@pytest.mark.parametrize('year,expected_days', [(2026, 47), (2024, 49)])
def test_person_days_weight_mid_month_changes_and_leap_day(year, expected_days):
    from app.engine.types import HouseholdInput
    inp = persons_scenario(year)
    start, end = date(year, 2, 1), date(year, 2, 29 if year == 2024 else 28)
    inp = replace(inp, period_start=start, period_end=end,
        units=(replace(inp.units[0], household=(HouseholdInput(start, 1), HouseholdInput(date(year, 2, 10), 2))),
               replace(inp.units[1], household=(HouseholdInput(start, 1, True),))),
        cost_positions=(replace(inp.cost_positions[0], service_period_from=start, service_period_to=end),))
    result = compute_bk_settlement(inp)
    assert result.lines[0].distribution_base_share == expected_days
    assert result.lines[0].distribution_base_total == expected_days + (end - start).days + 1


def test_person_days_split_successive_tenants_by_counts_not_just_days():
    from app.engine.types import HouseholdInput
    inp = persons_scenario()
    unit = replace(inp.units[0], household=(HouseholdInput(inp.period_start, 1), HouseholdInput(date(2026, 7, 1), 3)))
    leases = (replace(inp.lease_periods[0], valid_to=date(2026, 6, 30)),
              replace(inp.lease_periods[1], unit_id=unit.id, valid_from=date(2026, 7, 1)))
    inp = replace(inp, units=(unit,), lease_periods=leases)
    first = compute_bk_settlement(inp)
    second = compute_bk_settlement(replace(inp, target_lease_agreement_id=_U(22)))
    assert first.lines[0].distribution_base_share == 181
    assert second.lines[0].distribution_base_share == 552
    assert (first.total_cost, second.total_cost) == (Decimal('308.66'), Decimal('941.34'))


def test_person_days_explicit_zero_is_present_and_constant_counts_keep_the_ratio():
    from app.engine.types import HouseholdInput
    inp = persons_scenario()
    inp = replace(inp, lease_periods=(inp.lease_periods[0], replace(inp.lease_periods[1], valid_from=inp.period_start)))
    inp = replace(inp, units=tuple(replace(u, household=(HouseholdInput(inp.period_start, n),)) for u, n in zip(inp.units, (0, 2))))
    assert compute_bk_settlement(inp).total_cost == 0
    assert compute_bk_settlement(replace(inp, target_lease_agreement_id=_U(22))).total_cost == Decimal('1250.00')
    inp = replace(inp, units=tuple(replace(u, household=(HouseholdInput(inp.period_start, n),)) for u, n in zip(inp.units, (2, 3))))
    assert compute_bk_settlement(inp).total_cost == Decimal('500.00')


@pytest.mark.parametrize('amount', ['1250.00', '1000.01', '-1000.01'])
def test_person_days_short_windows_reconcile_across_a_household_change(amount):
    inp = persons_scenario()
    inp = replace(inp, cost_positions=(replace(inp.cost_positions[0], gross_amount=Decimal(amount)),))
    full = compute_bk_settlement(inp)
    first = compute_bk_settlement(replace(inp, period_end=date(2026, 4, 15)))
    second = compute_bk_settlement(replace(inp, period_start=date(2026, 4, 16)))
    assert first.total_cost + second.total_cost == full.total_cost
    assert first.lines[0].distribution_base_share + second.lines[0].distribution_base_share == 944


@pytest.mark.parametrize('counts,total,expected', [
    ((1, 2, 3), '150.03', ('25.00', '50.01', '75.02')),
    ((1, 4, 7), '100.00', ('8.33', '33.33', '58.34')),
    ((1, 4, 7), '1000.00', ('83.33', '333.33', '583.34')),
])
def test_person_days_keep_exact_remainder_ties_for_three_constant_counts(counts, total, expected):
    from app.engine.types import HouseholdInput
    inp = TestGolden1FlaecheTrivial()._scenario(_U(21))
    inp = replace(inp, units=tuple(replace(u, household=(HouseholdInput(YEAR_START, n),)) for u, n in zip(inp.units, counts)),
        cost_positions=(replace(inp.cost_positions[0], tenant_distribution_key='PERSONENZAHL', gross_amount=Decimal(total)),))
    assert [compute_bk_settlement(replace(inp, target_lease_agreement_id=lease.lease_agreement_id)).total_cost
            for lease in inp.lease_periods] == [Decimal(value) for value in expected]
