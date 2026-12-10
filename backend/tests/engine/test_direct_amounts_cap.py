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

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.engine.distribution import (
    DirectAmountsExceedCostError,
    direct_amounts_cap,
    require_direct_sum_within_cost,
)
from app.engine.rounding import DistributionError
from app.engine.settlement import compute_bk_settlement
from app.engine.types import (
    DIRECT_KEYS,
    CostPositionInput,
    ExternalAmountInput,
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
        exact = _manual("100.00", "33.333", "33.333", "33.334")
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
        assert direct_amounts_cap(self.position("100.00", apportionable="TEILWEISE_PRUEFEN")) == D("100.00")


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
