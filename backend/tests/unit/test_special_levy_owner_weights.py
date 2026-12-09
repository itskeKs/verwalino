"""The weights of the owners of a special levy are exact fractions (#1265); what the table shows stays as it was."""
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from app.engine.rounding import distribute_amount
from app.services.special_levy_service import SpecialLevyService

pytestmark = pytest.mark.no_db


def owners(*shares):
    return [SimpleNamespace(mea_share=None if share is None else Decimal(share)) for share in shares]


def test_a_sole_owner_carries_the_unit_weight_as_written():
    [(shown, exact)] = SpecialLevyService._owner_weights(Decimal("300.000000"), owners(None))
    assert (str(shown), exact) == ("300.000000", Fraction(300))


def test_co_owners_split_the_unit_weight_exactly_and_the_table_shows_the_decimals_as_before():
    # 300 by 50 and 50: 150 each, written with the scale of the quotient as before.
    pairs = SpecialLevyService._owner_weights(Decimal("300.000000"), owners("50.000000", "50.000000"))
    assert [(str(shown), exact) for shown, exact in pairs] == [("150.000000", Fraction(150))] * 2


def test_the_thirds_of_a_unit_add_up_to_the_unit_weight_exactly():
    # 100 among three owners of 33.3333 each: a third each. The decimal quotient (33.33..33, 28 digits) falls short of the
    # third and the three do not add up to 100; the exact weights do.
    pairs = SpecialLevyService._owner_weights(Decimal("100.000000"), owners("33.3333", "33.3333", "33.3333"))
    assert [exact for _, exact in pairs] == [Fraction(100, 3)] * 3
    assert sum((exact for _, exact in pairs), Fraction(0)) == 100
    assert sum((shown for shown, _ in pairs), Decimal(0)) != Decimal(100)


@pytest.mark.parametrize("shares", [("1", "3"), ("1", "1", "3", "7"), ("33.3333", "33.3333", "33.3334"), ("0.25", "0.75")])
def test_every_owner_weight_is_a_fraction_of_the_unit_by_the_share_over_the_sum(shares):
    pairs = SpecialLevyService._owner_weights(Decimal("250"), owners(*shares))
    total = sum(Fraction(share) for share in shares)
    assert [exact for _, exact in pairs] == [Fraction(250) * Fraction(share) / total for share in shares]


def test_equal_thirds_of_equal_units_are_not_refused_for_remainder_cents():
    # Two units of 200 and one of 100, each of the first two among three equal owners: 3,000.00 gives 600.00 to the
    # single owner of the 100 and 400.00 to each of the six others. The decimal weights lost a cent per cell here.
    weights = [exact for unit, shares in ((Decimal(100), (None,)), (Decimal(200), ("33.3333",) * 3), (Decimal(200), ("33.3333",) * 3))
               for _, exact in SpecialLevyService._owner_weights(unit, owners(*shares))]
    assert distribute_amount(Decimal("3000.00"), weights) == [Decimal("600.00")] + [Decimal("400.00")] * 6
