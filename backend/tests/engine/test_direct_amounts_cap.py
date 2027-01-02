"""Per-unit direct amounts (MANUELLER_BETRAG, EXTERNE_ABRECHNUNG) never pass on more than the cost (#1344).

The effective total of a direct-key position is the sum of the amounts the case worker typed, and the old plausibility
check compared that sum with itself, so a single unit with 150,00 EUR on an invoice of 100,00 EUR was charged in full
(§ 556 BGB: only incurred costs may be passed on). The engines now compare the sum with the amount the position may
pass on: the gross amount, or in the tenant engine the explicit apportionable_tenant_amount of a cost that has one. A
sum above it is refused with a structured error; a sum below it is not (a run may describe only a window of the cost,
a unit may carry no amount, the landlord may pass on less).

Hand figures: 2025 has 365 days, Jan-Jun 181 days and Jul-Dec 184 days. Every expected value is written down here.

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.engine.distribution import (
    ApportionableAmountExceedsCostError,
    DirectAmountsExceedCostError,
    direct_amounts_cap,
    effective_total,
    require_direct_sum_within_cost,
)
from app.engine.rounding import DistributionError
from app.engine.settlement import compute_bk_settlement
from app.engine.types import (
    APPORTIONABLE_AMOUNT_REQUIRED,
    DIRECT_KEYS,
    WEIGHTED_KEYS,
    CostPositionInput,
    ExternalAmountInput,
    HouseholdInput,
    LeasePeriodInput,
    ManualAmountInput,
    OwnerPeriodInput,
    PropertyInput,
    SettlementInput,
    UnitInput,
    WegCostPositionInput,
    WegSettlementInput,
)
from app.engine.weg import compute_weg_jahresabrechnung
from tests.engine.test_settlement_windows import example as heating_example
from tests.engine.weg_support import with_unit_plan

pytestmark = pytest.mark.no_db

YEAR_START, YEAR_END = date(2025, 1, 1), date(2025, 12, 31)
JUNE_END, JULY_START = date(2025, 6, 30), date(2025, 7, 1)
OWNER = uuid.UUID(int=9000)
D = Decimal


def _id(base: int, index: int = 0) -> uuid.UUID:
    return uuid.UUID(int=base + index)


def _message(label: str, cost: str, direct: str) -> str:
    return (
        f"Von der Kostenposition „{label}“ dürfen höchstens {cost} € umgelegt werden, die eingetragenen Beträge "
        f"je Einheit ergeben aber zusammen {direct} €. Bitte korrigieren Sie die Beträge je Einheit, damit ihre "
        f"Summe diesen Betrag nicht übersteigt."
    )


# ===========================================================================
# Tenant engine: a statement of `count` flats, each let to its own tenant for the whole of 2025.
# ===========================================================================
def _flats(count: int, *, split_year: bool = False):
    """(units, leases, owners): unit i has id _id(1000, i); lease i of unit i has id _id(2000, i).

    With `split_year` every unit has a second tenant from 1 July (lease id _id(3000, i)).
    """
    units = tuple(UnitInput(id=_id(1000, i), number=str(i + 1), usage_type="WOHNUNG", area=D("50"), mea=D("100"))
                  for i in range(count))
    end = JUNE_END if split_year else YEAR_END
    leases = [LeasePeriodInput(lease_agreement_id=_id(2000, i), unit_id=_id(1000, i), tenant_profile_id=_id(5000, i),
                               valid_from=YEAR_START, valid_to=end) for i in range(count)]
    if split_year:
        leases += [LeasePeriodInput(lease_agreement_id=_id(3000, i), unit_id=_id(1000, i),
                                    tenant_profile_id=_id(6000, i), valid_from=JULY_START, valid_to=YEAR_END)
                   for i in range(count)]
    owners = tuple(OwnerPeriodInput(unit_id=_id(1000, i), owner_profile_id=OWNER, valid_from=date(2000, 1, 1),
                                    valid_to=None) for i in range(count))
    return units, tuple(leases), owners


def _position(key, gross, *, manual=(), external=(), apportionable="UMLAGEFAEHIG", apportionable_amount=None,
              label="Kosten"):
    """A whole-year cost on `key`; manual are (unit index, amount), external (unit index, amount, from, to)."""
    return CostPositionInput(
        cost_entry_id=_id(50), category_id=_id(99), category_code="X", label=label, gross_amount=D(gross),
        service_period_from=YEAR_START, service_period_to=YEAR_END, tenant_distribution_key=key,
        tenant_apportionable=apportionable,
        apportionable_tenant_amount=None if apportionable_amount is None else D(apportionable_amount),
        manual_amounts=tuple(ManualAmountInput(unit_id=_id(1000, i), amount=D(amount)) for i, amount in manual),
        external_amounts=tuple(ExternalAmountInput(unit_id=_id(1000, i), tenant_amount=D(amount),
                                                   period_from=start, period_to=end)
                               for i, amount, start, end in external),
    )


def _statement(position, flats, target_lease):
    units, leases, owners = flats
    return compute_bk_settlement(SettlementInput(
        period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(id=_id(1), name="Haus", management_type="MIET"),
        target_lease_agreement_id=target_lease, units=units, lease_periods=leases, owner_periods=owners,
        cost_positions=(position,), advance_payments_total=D("0.00"),
    ))


def _charged(position, flats, target_lease):
    return _statement(position, flats, target_lease).total_cost


def _refused(position, flats):
    with pytest.raises(DistributionError) as raised:
        _statement(position, flats, _id(2000, 0))
    return raised.value


def _manual(gross, *amounts, **more):
    return _position("MANUELLER_BETRAG", gross, manual=list(enumerate(amounts)), **more)


def _external(gross, *amounts, **more):
    return _position("EXTERNE_ABRECHNUNG", gross, external=[(i, a, None, None) for i, a in enumerate(amounts)], **more)


class TestTenantManualAmounts:
    def test_an_unknown_unit_amount_is_refused_before_the_pool_is_split(self):
        position = _position("MANUELLER_BETRAG", "100.00", manual=[(0, "10.00"), (1, "80.00")])
        error = _refused(position, _flats(1))
        assert "enthalten eine Einheit, die nicht zur Abrechnung gehört" in str(error)

    def test_a_single_unit_amount_of_150_against_a_cost_of_100_is_refused(self):
        # The case of the issue: nothing is charged, the refusal names the cost and both sums.
        error = _refused(_manual("100.00", "150.00"), _flats(2))
        assert isinstance(error, DirectAmountsExceedCostError)
        assert str(error) == _message("Kosten", "100,00", "150,00")
        assert (error.direct_total, error.cost_total) == (D("150.00"), D("100.00"))
        assert error.refusal() == {
            "code": "direct_amounts_exceed_cost", "cost_entry_id": str(_id(50)),
            "direct_total": "150.00", "cost_total": "100.00", "message": _message("Kosten", "100,00", "150,00"),
        }

    def test_amounts_of_60_and_40_for_a_cost_of_100_are_charged_as_entered(self):
        flats = _flats(2)
        position = _manual("100.00", "60.00", "40.00")
        assert _charged(position, flats, _id(2000, 0)) == D("60.00")
        assert _charged(position, flats, _id(2000, 1)) == D("40.00")

    @pytest.mark.parametrize("amounts", [("60.00", "50.00"), ("100.01", "0.00"), ("100.00", "0.01")])
    def test_a_sum_above_the_cost_is_refused_by_a_cent_too(self, amounts):
        error = _refused(_manual("100.00", *amounts), _flats(2))
        assert isinstance(error, DirectAmountsExceedCostError)
        assert error.cost_total == D("100.00") and error.direct_total == sum(map(D, amounts))

    def test_several_rows_of_one_unit_are_one_sum(self):
        position = _position("MANUELLER_BETRAG", "100.00", manual=[(0, "70.00"), (0, "40.00")])
        assert isinstance(_refused(position, _flats(1)), DirectAmountsExceedCostError)

    def test_a_sum_below_the_cost_is_charged_as_entered_and_a_unit_without_an_amount_is_not_charged(self):
        # 60,00 of 100,00 are passed on to the first flat; the second has no amount (unknown, not zero): no charge.
        flats = _flats(2)
        position = _manual("100.00", "60.00")
        assert _charged(position, flats, _id(2000, 0)) == D("60.00")
        assert _charged(position, flats, _id(2000, 1)) == D("0.00")

    def test_a_zero_amount_next_to_the_whole_cost_is_charged_as_entered(self):
        flats = _flats(2)
        position = _manual("100.00", "100.00", "0.00")
        assert _charged(position, flats, _id(2000, 0)) == D("100.00")
        assert _charged(position, flats, _id(2000, 1)) == D("0.00")

    def test_thirds_that_add_up_to_the_cost_pass_and_thirds_rounded_up_do_not(self):
        flats = _flats(3)
        legacy = _manual("100.00", "33.333", "33.333", "33.334")
        charges = [_charged(legacy, flats, _id(2000, i)) for i in range(3)]
        assert charges == [D("33.33")] * 3
        assert sum(charges) == D("99.99")
        exact = _manual("100.00", "33.33", "33.33", "33.34")
        assert sum((_charged(exact, flats, _id(2000, i)) for i in range(3)), D("0.00")) == D("100.00")
        error = _refused(_manual("100.00", "33.34", "33.34", "33.34"), flats)
        assert isinstance(error, DirectAmountsExceedCostError)
        assert error.direct_total == D("100.02")
        assert str(error) == _message("Kosten", "100,00", "100,02")

    def test_a_cost_of_zero_passes_on_nothing(self):
        error = _refused(_manual("0.00", "0.01"), _flats(2))
        assert isinstance(error, DirectAmountsExceedCostError)
        assert str(error) == _message("Kosten", "0,00", "0,01")

    def test_the_label_of_the_cost_is_named(self):
        error = _refused(_manual("100.00", "150.00", label="Grundsteuer"), _flats(1))
        assert str(error) == _message("Grundsteuer", "100,00", "150,00")

    def test_a_credit_note_may_not_be_credited_beyond_its_amount(self):
        error = _refused(_manual("-100.00", "-150.00"), _flats(1))
        assert isinstance(error, DirectAmountsExceedCostError)
        assert str(error) == _message("Kosten", "-100,00", "-150,00")

    def test_a_large_number_of_units_adds_up_exactly(self):
        # 120 flats of 0,83 EUR are 99,60 EUR: within a cost of 100,00; one more cent per flat is 120,00 over it.
        flats = _flats(120)
        within = _manual("100.00", *["0.83"] * 120)
        assert sum((_charged(within, flats, _id(2000, i)) for i in range(120)), D("0.00")) == D("99.60")
        error = _refused(_manual("100.00", *["0.84"] * 120), flats)
        assert isinstance(error, DirectAmountsExceedCostError) and error.direct_total == D("100.80")


class TestTenantExternalAmounts:
    def test_an_external_sum_above_the_cost_is_refused_and_one_equal_to_it_is_charged(self):
        flats = _flats(2)
        error = _refused(_external("100.00", "70.00", "40.00"), flats)
        assert isinstance(error, DirectAmountsExceedCostError)
        assert str(error) == _message("Kosten", "100,00", "110,00")
        position = _external("100.00", "60.00", "40.00")
        assert (_charged(position, flats, _id(2000, 0)), _charged(position, flats, _id(2000, 1))) == (D("60.00"), D("40.00"))

    def test_amounts_per_occupancy_period_add_up_over_all_periods(self):
        # One flat, a tenant change on 1 July: 240,00 + 360,00 are the 600,00 of the cost, 361,00 is one euro too much.
        flats = _flats(1, split_year=True)

        def position(second):
            return _position("EXTERNE_ABRECHNUNG", "600.00", external=[
                (0, "240.00", YEAR_START, JUNE_END), (0, second, JULY_START, YEAR_END)])

        assert _charged(position("360.00"), flats, _id(2000, 0)) == D("240.00")
        assert _charged(position("360.00"), flats, _id(3000, 0)) == D("360.00")
        error = _refused(position("361.00"), flats)
        assert isinstance(error, DirectAmountsExceedCostError) and error.direct_total == D("601.00")

    @pytest.mark.parametrize("apportionable", ["TEILWEISE_PRUEFEN", "UMLAGEFAEHIG_EXTERN_PRUEFEN"])
    def test_the_tenant_relevant_amount_of_the_cost_is_the_limit(self, apportionable):
        # Gross 1.000,00, of which 700,00 are the tenant share: 750,00 of external amounts are 50,00 too much.
        flats = _flats(2)
        error = _refused(_external("1000.00", "600.00", "150.00", apportionable=apportionable,
                                   apportionable_amount="700.00"), flats)
        assert isinstance(error, DirectAmountsExceedCostError)
        assert (error.direct_total, error.cost_total) == (D("750.00"), D("700.00"))
        assert str(error) == _message("Kosten", "700,00", "750,00")
        position = _external("1000.00", "600.00", "100.00", apportionable=apportionable, apportionable_amount="700.00")
        assert (_charged(position, flats, _id(2000, 0)), _charged(position, flats, _id(2000, 1))) == (D("600.00"), D("100.00"))

    def test_a_manual_amount_is_limited_by_the_tenant_share_too(self):
        position = _manual("1000.00", "750.00", apportionable="TEILWEISE_PRUEFEN", apportionable_amount="700.00")
        assert isinstance(_refused(position, _flats(1)), DirectAmountsExceedCostError)

    def test_an_apportionable_amount_that_does_not_count_for_the_class_does_not_limit(self):
        # UMLAGEFAEHIG passes on the gross amount whatever a stale apportionable amount says (as effective_total reads it).
        position = _manual("1000.00", "900.00", apportionable="UMLAGEFAEHIG", apportionable_amount="700.00")
        assert _charged(position, _flats(1), _id(2000, 0)) == D("900.00")

    def test_a_tenant_share_that_was_not_entered_is_limited_by_the_gross_amount(self):
        position = _external("1000.00", "1000.01", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN")
        error = _refused(position, _flats(1))
        assert isinstance(error, DirectAmountsExceedCostError) and error.cost_total == D("1000.00")
        assert _charged(_external("1000.00", "1000.00", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN"),
                        _flats(1), _id(2000, 0)) == D("1000.00")


def _share_message(label: str, share: str, cost: str) -> str:
    return (
        f"Der umzulegende Anteil der Kostenposition „{label}“ beträgt {share} €. Er muss zwischen 0,00 € und dem "
        f"Betrag der Position ({cost} €) liegen. Bitte korrigieren Sie den umlagefähigen Anteil der Kostenposition."
    )


def _weighted(gross, **more):
    return _position("WOHNFLAECHE", gross, **more)


class TestTenantShareBeyondTheCost:
    """The tenant share is a part of the cost (m2 section 2.1, m3 section 6.2): never more, never of the other sign."""

    @pytest.mark.parametrize("apportionable", ["GEMISCHT_PRUEFEN", "TEILWEISE_PRUEFEN"])
    def test_a_manual_amount_is_not_passed_on_above_the_cost_through_a_share_above_the_cost(self, apportionable):
        # The case of the review: a cost of 1.000,00 with a tenant share of 1.200,00 and 1.200,00 typed charged 1.200,00.
        error = _refused(_manual("1000.00", "1200.00", apportionable=apportionable, apportionable_amount="1200.00"),
                         _flats(2))
        assert isinstance(error, ApportionableAmountExceedsCostError)
        assert str(error) == _share_message("Kosten", "1.200,00", "1.000,00")
        assert error.refusal() == {
            "code": "apportionable_amount_exceeds_cost", "cost_entry_id": str(_id(50)),
            "apportionable_amount": "1200.00", "cost_total": "1000.00",
            "message": _share_message("Kosten", "1.200,00", "1.000,00"),
        }

    def test_an_external_amount_is_not_passed_on_above_the_cost_through_a_share_above_the_cost(self):
        error = _refused(_external("1000.00", "1200.00", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN",
                                   apportionable_amount="1200.00"), _flats(2))
        assert isinstance(error, ApportionableAmountExceedsCostError)
        assert (error.apportionable_amount, error.cost_total) == (D("1200.00"), D("1000.00"))

    @pytest.mark.parametrize("apportionable", ["GEMISCHT_PRUEFEN", "TEILWEISE_PRUEFEN"])
    def test_a_weighted_key_is_not_apportioned_above_the_cost_either(self, apportionable):
        error = _refused(_weighted("1000.00", apportionable=apportionable, apportionable_amount="1200.00"), _flats(2))
        assert isinstance(error, ApportionableAmountExceedsCostError)
        assert str(error) == _share_message("Kosten", "1.200,00", "1.000,00")

    @pytest.mark.parametrize("apportionable", ["GEMISCHT_PRUEFEN", "TEILWEISE_PRUEFEN"])
    def test_a_share_up_to_the_cost_is_apportioned_as_determined(self, apportionable):
        # Two equal flats: 600,00 -> 300,00 + 300,00; the whole cost 1.000,00 -> 500,00 + 500,00; a known zero share
        # charges nothing (zero is a determined share, unlike a missing one).
        flats = _flats(2)
        for share, each in (("600.00", "300.00"), ("1000.00", "500.00"), ("0.00", "0.00")):
            position = _weighted("1000.00", apportionable=apportionable, apportionable_amount=share)
            assert (_charged(position, flats, _id(2000, 0)), _charged(position, flats, _id(2000, 1))) == (D(each), D(each))

    def test_a_manual_amount_within_a_share_within_the_cost_is_charged_as_entered(self):
        position = _manual("1000.00", "500.00", "200.00", apportionable="TEILWEISE_PRUEFEN", apportionable_amount="700.00")
        flats = _flats(2)
        assert (_charged(position, flats, _id(2000, 0)), _charged(position, flats, _id(2000, 1))) == (D("500.00"), D("200.00"))

    def test_a_credit_note_share_may_not_pass_the_credit_note(self):
        flats = _flats(2)
        error = _refused(_weighted("-100.00", apportionable="TEILWEISE_PRUEFEN", apportionable_amount="-150.00"), flats)
        assert isinstance(error, ApportionableAmountExceedsCostError)
        assert str(error) == _share_message("Kosten", "-150,00", "-100,00")
        within = _weighted("-100.00", apportionable="TEILWEISE_PRUEFEN", apportionable_amount="-60.00")
        assert (_charged(within, flats, _id(2000, 0)), _charged(within, flats, _id(2000, 1))) == (D("-30.00"), D("-30.00"))

    @pytest.mark.parametrize("gross,share", [("1000.00", "-10.00"), ("-100.00", "10.00")])
    def test_a_share_of_the_other_sign_than_the_cost_is_refused(self, gross, share):
        # A cost never turns into a credit for the tenant, and a credit note never into a charge.
        error = _refused(_weighted(gross, apportionable="GEMISCHT_PRUEFEN", apportionable_amount=share), _flats(1))
        assert isinstance(error, ApportionableAmountExceedsCostError)

    @pytest.mark.parametrize("apportionable", sorted(APPORTIONABLE_AMOUNT_REQUIRED))
    @pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
    def test_an_unknown_share_on_a_direct_key_is_refused_exactly_as_on_a_weighted_key(self, key, apportionable):
        # The cost of 1.000,00 charged 1.000,00 (CO2: with the landlord's share) when the share was not entered.
        flats = _flats(2)
        direct = _position(key, "1000.00", apportionable=apportionable,
                           manual=[(0, "1000.00")] if key == "MANUELLER_BETRAG" else (),
                           external=[(0, "1000.00", None, None)] if key == "EXTERNE_ABRECHNUNG" else ())
        weighted = _weighted("1000.00", apportionable=apportionable)
        on_direct, on_weighted = _refused(direct, flats), _refused(weighted, flats)
        assert type(on_direct) is type(on_weighted) is DistributionError
        assert str(on_direct) == str(on_weighted)
        assert str(on_direct) == ("Für die Kostenposition „Kosten“ fehlt der umlagefähige Betrag. "
                                  "Bitte ergänzen Sie ihn an der Kostenposition.")

    def test_an_unknown_share_of_the_external_heating_statement_is_limited_by_the_gross_amount(self):
        # UMLAGEFAEHIG_EXTERN_PRUEFEN: its per-unit external amounts are the tenant share (m3 sections 5.2 and 6.2),
        # so the share need not be entered; the cost is still the most it may pass on.
        flats = _flats(2)
        assert _charged(_external("1000.00", "400.00", "600.00", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN"),
                        flats, _id(2000, 1)) == D("600.00")


def _keyed_flats(count: int):
    """`_flats` whose units carry the base of every weighted key: area, heated area, MEA, consumption and persons."""
    units, leases, owners = _flats(count)
    return tuple(replace(u, heated_area=u.area, consumption=u.area, household=(HouseholdInput(YEAR_START, 2),))
                 for u in units), leases, owners


class TestExternalReviewShareOnWeightedKeys:
    """UMLAGEFAEHIG_EXTERN_PRUEFEN with a determined tenant share: the share is the pool of a weighted key (#1367).

    Hand figures: two equal flats let for the whole of 2025 bear half of the pool each; the pool is the share.
    """

    @pytest.mark.parametrize("key", sorted(WEIGHTED_KEYS))
    @pytest.mark.parametrize("gross,share,each", [
        ("100.00", "60.00", "30.00"),      # the case of the issue: 60,00 of 100,00 are the tenant share
        ("100.00", "100.00", "50.00"),     # a share equal to the cost is the whole cost
        ("100.00", "0.00", "0.00"),        # a determined zero is not an unknown share: nothing is charged
        ("100.00", "0.01", None),          # one cent: it goes to one unit; the pool is still 0,01
        ("-100.00", "-60.00", "-30.00"),   # a credit note: the credit share is the pool
        ("-100.00", "-100.00", "-50.00"),
        ("-100.00", "0.00", "0.00"),
    ])
    def test_the_determined_share_is_the_pool_and_not_the_gross_amount(self, key, gross, share, each):
        position = _position(key, gross, apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN", apportionable_amount=share)
        flats = _keyed_flats(2)
        charged = [_charged(position, flats, _id(2000, i)) for i in range(2)]
        assert sum(charged, D("0.00")) == D(share)
        if each is not None:
            assert charged == [D(each), D(each)]

    @pytest.mark.parametrize("key", sorted(WEIGHTED_KEYS))
    def test_an_uneven_share_of_four_digits_is_distributed_to_the_cent(self, key):
        # 3 equal flats: 1.000,00 of 1.500,00 are the share; 333,33 each and the spare cent to the first flat.
        position = _position(key, "1500.00", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN",
                             apportionable_amount="1000.00")
        flats = _keyed_flats(3)
        charged = [_charged(position, flats, _id(2000, i)) for i in range(3)]
        assert sorted(charged) == [D("333.33"), D("333.33"), D("333.34")]
        assert sum(charged, D("0.00")) == D("1000.00")

    @pytest.mark.parametrize("key", sorted(WEIGHTED_KEYS))
    @pytest.mark.parametrize("class_", ["UMLAGEFAEHIG_EXTERN_PRUEFEN", "UMLAGEFAEHIG", "MANUELL_PRUEFEN"])
    def test_a_cost_without_a_determined_share_is_charged_as_before(self, key, class_):
        # Unknown is not zero: the gross amount is the pool (m3 section 6.2), as before the share was read.
        position = _position(key, "100.00", apportionable=class_)
        flats = _keyed_flats(2)
        assert [_charged(position, flats, _id(2000, i)) for i in range(2)] == [D("50.00"), D("50.00")]

    @pytest.mark.parametrize("key", sorted(WEIGHTED_KEYS))
    @pytest.mark.parametrize("class_", ["UMLAGEFAEHIG", "MANUELL_PRUEFEN"])
    def test_a_saved_share_on_a_fully_apportionable_cost_does_not_limit_it(self, key, class_):
        # A surplus share saved while the class was another one: these classes pass on the gross amount (m3 section 6.2).
        position = _position(key, "100.00", apportionable=class_, apportionable_amount="60.00")
        flats = _keyed_flats(2)
        assert [_charged(position, flats, _id(2000, i)) for i in range(2)] == [D("50.00"), D("50.00")]

    @pytest.mark.parametrize("key", sorted(WEIGHTED_KEYS))
    @pytest.mark.parametrize("gross,share", [
        ("100.00", "110.00"), ("100.00", "100.01"), ("100.00", "-10.00"),
        ("-100.00", "-110.00"), ("-100.00", "-100.01"), ("-100.00", "10.00"), ("0.00", "0.01"),
    ])
    def test_a_share_beyond_the_cost_is_refused(self, key, gross, share):
        position = _position(key, gross, apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN", apportionable_amount=share)
        error = _refused(position, _keyed_flats(2))
        assert isinstance(error, ApportionableAmountExceedsCostError)
        assert (error.apportionable_amount, error.cost_total) == (D(share), D(gross))

    @pytest.mark.parametrize("apportionable,gross,share", [
        (apportionable, gross, share)
        for apportionable in ("GEMISCHT_PRUEFEN", "TEILWEISE_PRUEFEN", "UMLAGEFAEHIG_EXTERN_PRUEFEN", "UMLAGEFAEHIG",
                              "MANUELL_PRUEFEN")
        for gross, share in (("100.00", "60.00"), ("100.00", "0.00"), ("-100.00", "-60.00"), ("100.00", None))
        if share is not None or apportionable not in APPORTIONABLE_AMOUNT_REQUIRED  # an unknown share is refused
    ])
    def test_a_weighted_key_and_a_direct_key_pass_on_the_same_amount_of_the_cost(self, apportionable, gross, share):
        # One decision: what a direct key may pass on (the cap) is what a weighted key distributes (the pool).
        weighted = _weighted(gross, apportionable=apportionable, apportionable_amount=share)
        assert effective_total(weighted) == direct_amounts_cap(weighted)

    def test_the_commercial_preallocation_is_taken_from_the_share(self):
        # Vorwegabzug Gewerbe 50 % of the pool: the pool is the 60,00 share, so the flat bears half of the other 30,00.
        units, leases, owners = _flats(2)
        units = (units[0], replace(units[1], usage_type="GEWERBE"))
        position = replace(_weighted("100.00", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN", apportionable_amount="60.00"),
                           commercial_share_percent=D("50.00"), commercial_reason="Measured commercial burden")
        assert _charged(position, (units, leases, owners), _id(2000, 0)) == D("30.00")
        assert _charged(position, (units, leases, owners), _id(2000, 1)) == D("30.00")


class TestInternalHeatingShareBeyondTheCost:
    """The one other reader that takes the tenant share as the pool: a heating position with consumption slices."""

    @staticmethod
    def statement(share, key, apportionable="TEILWEISE_PRUEFEN", gross=None):
        inp = heating_example(heating=True)  # gross 10.000,00, two equal flats: the second one bears half of any pool
        position = replace(inp.cost_positions[0], tenant_apportionable=apportionable,
                           apportionable_tenant_amount=None if share is None else D(share),
                           tenant_distribution_key=key)
        if gross is not None:
            position = replace(position, gross_amount=D(gross))
        second_flat = inp.lease_periods[2].lease_agreement_id
        return compute_bk_settlement(replace(inp, target_lease_agreement_id=second_flat, cost_positions=(position,)))

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    def test_a_share_above_the_cost_is_refused(self, key):
        with pytest.raises(ApportionableAmountExceedsCostError) as raised:
            self.statement("12000.00", key)
        assert (raised.value.apportionable_amount, raised.value.cost_total) == (D("12000.00"), D("10000.00"))

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    def test_a_share_within_the_cost_is_the_pool(self, key):
        # 8.000,00 of 10.000,00 are the tenant share; the flat with half of the area and of the consumption bears 4.000,00.
        assert self.statement("8000.00", key).total_cost == D("4000.00")

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    @pytest.mark.parametrize("share,borne", [("6000.00", "3000.00"), ("10000.00", "5000.00"), ("0.00", "0.00")])
    def test_the_determined_share_of_the_external_review_class_is_the_pool_too(self, key, share, borne):
        assert self.statement(share, key, "UMLAGEFAEHIG_EXTERN_PRUEFEN").total_cost == D(borne)

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    def test_a_credit_share_may_not_pass_the_credit_and_a_credit_pool_stays_refused_by_the_heating_pool(self, key):
        # The heating pool takes no negative total (calculate_heating_costs), with a credit share as with a credit gross
        # amount before: the share beyond the credit is refused first, a valid credit share by that existing rule.
        with pytest.raises(ApportionableAmountExceedsCostError):
            self.statement("-12000.00", key, "UMLAGEFAEHIG_EXTERN_PRUEFEN", gross="-10000.00")
        refusal = re.escape("Heizkosten: Der Wert für „Gesamtkosten“ muss eine Zahl ab 0 sein.")
        with pytest.raises(DistributionError, match=refusal):
            self.statement("-6000.00", key, "UMLAGEFAEHIG_EXTERN_PRUEFEN", gross="-10000.00")
        with pytest.raises(DistributionError, match=refusal):
            self.statement(None, key, "UMLAGEFAEHIG", gross="-10000.00")

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    def test_a_share_above_the_cost_of_the_external_review_class_is_refused(self, key):
        with pytest.raises(ApportionableAmountExceedsCostError) as raised:
            self.statement("12000.00", key, "UMLAGEFAEHIG_EXTERN_PRUEFEN")
        assert (raised.value.apportionable_amount, raised.value.cost_total) == (D("12000.00"), D("10000.00"))

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    @pytest.mark.parametrize("apportionable", ["UMLAGEFAEHIG_EXTERN_PRUEFEN", "UMLAGEFAEHIG", "MANUELL_PRUEFEN"])
    def test_a_cost_without_a_determined_share_is_the_whole_pool_as_before(self, key, apportionable):
        assert self.statement(None, key, apportionable).total_cost == D("5000.00")

    @pytest.mark.parametrize("key", ["WOHNFLAECHE", "EXTERNE_ABRECHNUNG"])
    @pytest.mark.parametrize("apportionable", ["UMLAGEFAEHIG", "MANUELL_PRUEFEN"])
    def test_a_saved_share_on_a_fully_apportionable_cost_does_not_limit_the_pool(self, key, apportionable):
        assert self.statement("6000.00", key, apportionable).total_cost == D("5000.00")


class TestTheRefusalNamesTheExactFigures:
    def test_sums_that_differ_by_less_than_a_cent_are_not_shown_as_equal(self):
        # 100,004 against 100,00: the message used to read "höchstens 100,00 € ... zusammen 100,00 €".
        error = _refused(_manual("100.00", "100.004"), _flats(1))
        assert isinstance(error, DirectAmountsExceedCostError)
        assert str(error) == _message("Kosten", "100,00", "100,004")

    def test_whole_cent_sums_keep_two_decimals(self):
        assert str(_refused(_manual("100.00", "150.5"), _flats(1))) == _message("Kosten", "100,00", "150,50")


class TestTheLimit:
    """The limit and its sign rule on their own (the engines call exactly these)."""

    def position(self, gross, **more):
        return _position("MANUELLER_BETRAG", gross, **more)

    @pytest.mark.parametrize("gross,direct,refused", [
        ("100.00", "100.00", False), ("100.00", "99.99", False), ("100.00", "100.01", True),
        ("100.00", "-10.00", False),   # a net credit stays the job of distribute_amount, not of the limit
        ("-100.00", "-100.00", False), ("-100.00", "-99.99", False), ("-100.00", "-100.01", True),
        ("0.00", "0.00", False), ("0.00", "0.01", True),
    ])
    def test_the_sum_may_not_pass_the_cost_in_its_own_direction(self, gross, direct, refused):
        position = self.position(gross)
        if refused:
            with pytest.raises(DirectAmountsExceedCostError):
                require_direct_sum_within_cost(position, D(direct), direct_amounts_cap(position))
        else:
            require_direct_sum_within_cost(position, D(direct), direct_amounts_cap(position))

    def test_the_limit_is_the_gross_amount_unless_the_class_has_an_explicit_tenant_share(self):
        assert direct_amounts_cap(self.position("100.00")) == D("100.00")
        assert direct_amounts_cap(self.position("100.00", apportionable="TEILWEISE_PRUEFEN", apportionable_amount="30.00")) == D("30.00")
        assert direct_amounts_cap(self.position("100.00", apportionable="GEMISCHT_PRUEFEN", apportionable_amount="0.00")) == D("0.00")
        # The external statement's own per-unit amounts are the share: without an entered one the gross amount limits.
        assert direct_amounts_cap(self.position("100.00", apportionable="UMLAGEFAEHIG_EXTERN_PRUEFEN")) == D("100.00")

    @pytest.mark.parametrize("apportionable", sorted(APPORTIONABLE_AMOUNT_REQUIRED))
    def test_an_unknown_tenant_share_is_no_limit_at_all_it_is_refused(self, apportionable):
        # Unknown is neither zero nor the gross amount (m3 sections 2.6 item 5 and 6.2).
        with pytest.raises(DistributionError) as raised:
            direct_amounts_cap(self.position("100.00", apportionable=apportionable))
        assert type(raised.value) is DistributionError

    @pytest.mark.parametrize("gross,share,within", [
        ("1000.00", "1000.00", True), ("1000.00", "999.99", True), ("1000.00", "0.00", True),
        ("1000.00", "1000.01", False), ("1000.00", "1200.00", False), ("1000.00", "-0.01", False),
        ("-100.00", "-100.00", True), ("-100.00", "-60.00", True), ("-100.00", "0.00", True),
        ("-100.00", "-100.01", False), ("-100.00", "-150.00", False), ("-100.00", "0.01", False),
        ("0.00", "0.00", True), ("0.00", "0.01", False),
    ])
    @pytest.mark.parametrize("apportionable", ["GEMISCHT_PRUEFEN", "TEILWEISE_PRUEFEN", "UMLAGEFAEHIG_EXTERN_PRUEFEN"])
    def test_a_tenant_share_lies_between_zero_and_the_cost(self, apportionable, gross, share, within):
        position = self.position(gross, apportionable=apportionable, apportionable_amount=share)
        if within:
            assert direct_amounts_cap(position) == D(share)
        else:
            with pytest.raises(ApportionableAmountExceedsCostError):
                direct_amounts_cap(position)


# ===========================================================================
# WEG engine: two units of 600 and 400 MEA, one owner each.
# ===========================================================================
def _weg(position):
    units = (UnitInput(id=_id(11), number="1", usage_type="WOHNUNG", mea=D("600")),
             UnitInput(id=_id(12), number="2", usage_type="WOHNUNG", mea=D("400")))
    owners = (OwnerPeriodInput(unit_id=_id(11), owner_profile_id=_id(21), valid_from=date(2000, 1, 1), valid_to=None),
              OwnerPeriodInput(unit_id=_id(12), owner_profile_id=_id(22), valid_from=date(2000, 1, 1), valid_to=None))
    return with_unit_plan(WegSettlementInput(
        period_start=YEAR_START, period_end=YEAR_END,
        property=PropertyInput(id=_id(1), name="WEG Haus", management_type="WEG"),
        units=units, owner_periods=owners, cost_positions=(position,), plan_advances=()))


def _weg_position(key, gross, amounts, *, reserve="0.00", label="Bewirtschaftung"):
    return WegCostPositionInput(
        cost_entry_id=_id(50), category_id=_id(99), category_code="HEIZUNG", label=label, gross_amount=D(gross),
        service_period_from=YEAR_START, service_period_to=YEAR_END, owner_distribution_key=key,
        cost_group="UMLAGEFAEHIG", reserve_funded_amount=D(reserve),
        manual_amounts=tuple(ManualAmountInput(unit_id=_id(11 + i), amount=D(a)) for i, a in enumerate(amounts)),
        external_amounts=tuple(ExternalAmountInput(unit_id=_id(11 + i), tenant_amount=D(a))
                               for i, a in enumerate(amounts)),
    )


def _owner_cost(result, owner):
    return next(o for o in result.owners if o.owner_profile_id == _id(owner)).owner_cost_total


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
class TestWegDirectAmounts:
    def test_owner_amounts_of_150_against_a_cost_of_100_are_refused(self, key):
        with pytest.raises(DistributionError) as raised:
            compute_weg_jahresabrechnung(_weg(_weg_position(key, "100.00", ["150.00"])))
        assert isinstance(raised.value, DirectAmountsExceedCostError)
        assert str(raised.value) == _message("Bewirtschaftung", "100,00", "150,00")
        assert (raised.value.direct_total, raised.value.cost_total) == (D("150.00"), D("100.00"))

    def test_owner_amounts_of_60_and_40_for_a_cost_of_100_are_charged_as_entered(self, key):
        result = compute_weg_jahresabrechnung(_weg(_weg_position(key, "100.00", ["60.00", "40.00"])))
        assert (_owner_cost(result, 21), _owner_cost(result, 22)) == (D("60.00"), D("40.00"))
        assert result.cost_total == D("100.00")

    def test_one_cent_above_the_cost_is_refused(self, key):
        with pytest.raises(DirectAmountsExceedCostError):
            compute_weg_jahresabrechnung(_weg(_weg_position(key, "100.00", ["60.00", "40.01"])))

    def test_the_limit_is_the_gross_amount_not_what_the_reserve_left_to_the_owners(self, key):
        # 1.000,00 with 400,00 financed from the reserve: 700,00 + 300,00 are the gross cost (owners bear 600,00),
        # 700,00 + 400,00 are 100,00 above it.
        result = compute_weg_jahresabrechnung(_weg(_weg_position(key, "1000.00", ["700.00", "300.00"], reserve="400.00")))
        assert (_owner_cost(result, 21), _owner_cost(result, 22)) == (D("420.00"), D("180.00"))
        with pytest.raises(DirectAmountsExceedCostError) as raised:
            compute_weg_jahresabrechnung(_weg(_weg_position(key, "1000.00", ["700.00", "400.00"], reserve="400.00")))
        assert (raised.value.direct_total, raised.value.cost_total) == (D("1100.00"), D("1000.00"))

    def test_a_cost_of_zero_passes_on_nothing(self, key):
        with pytest.raises(DirectAmountsExceedCostError):
            compute_weg_jahresabrechnung(_weg(_weg_position(key, "0.00", ["0.01", "0.00"])))

    def test_a_credit_note_may_not_be_credited_beyond_its_amount(self, key):
        with pytest.raises(DirectAmountsExceedCostError) as raised:
            compute_weg_jahresabrechnung(_weg(_weg_position(key, "-100.00", ["-150.00"])))
        assert str(raised.value) == _message("Bewirtschaftung", "-100,00", "-150,00")


# ===========================================================================
# The guard: every direct key is covered in both engines, and none accepts a sum above the cost.
# ===========================================================================
TENANT_CASES = {
    "MANUELLER_BETRAG": lambda: (_manual("100.00", "150.00"), _flats(1)),
    "EXTERNE_ABRECHNUNG": lambda: (_external("100.00", "150.00"), _flats(1)),
}
WEG_CASES = {
    "MANUELLER_BETRAG": lambda: _weg(_weg_position("MANUELLER_BETRAG", "100.00", ["150.00"])),
    "EXTERNE_ABRECHNUNG": lambda: _weg(_weg_position("EXTERNE_ABRECHNUNG", "100.00", ["150.00"])),
}


def test_every_direct_key_has_a_case_in_both_engines():
    # A new direct key in DIRECT_KEYS fails here until both engines have a case for it below.
    assert set(TENANT_CASES) == DIRECT_KEYS
    assert set(WEG_CASES) == DIRECT_KEYS


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_the_tenant_engine_refuses_a_direct_sum_above_the_cost(key):
    position, flats = TENANT_CASES[key]()
    assert position.tenant_distribution_key == key
    with pytest.raises(DirectAmountsExceedCostError):
        _statement(position, flats, _id(2000, 0))


@pytest.mark.parametrize("key", sorted(DIRECT_KEYS))
def test_the_weg_engine_refuses_a_direct_sum_above_the_cost(key):
    inp = WEG_CASES[key]()
    assert inp.cost_positions[0].owner_distribution_key == key
    with pytest.raises(DirectAmountsExceedCostError):
        compute_weg_jahresabrechnung(inp)


def test_a_position_replaced_to_stay_within_the_cost_is_accepted_again():
    # The refusal is the sum, not the key: the same position with the sum at the cost computes.
    position, flats = TENANT_CASES["MANUELLER_BETRAG"]()
    position = replace(position, manual_amounts=(ManualAmountInput(unit_id=_id(1000, 0), amount=D("100.00")),))
    assert _charged(position, flats, _id(2000, 0)) == D("100.00")
