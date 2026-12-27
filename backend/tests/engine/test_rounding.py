"""Unit tests for distribute_amount edge cases (ADR-0005 section 4.4)."""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from app.engine.rounding import DistributionError, distribute_amount

pytestmark = pytest.mark.no_db

ZERO_SUM = re.escape("Die Verteilungswerte oder eingetragenen Beträge ergeben zusammen 0, deshalb lässt sich der Betrag "
                     "nicht verteilen.")
NO_ADDRESSEE = re.escape("Für die Verteilung gibt es keinen Empfänger, deshalb lässt sich der Betrag nicht verteilen.")
NEGATIVE_WEIGHT = re.escape("Ein Verteilungswert oder ein eingetragener Betrag ist negativ, deshalb lässt sich der Betrag "
                            "nicht verteilen.")
FAILED_SPLIT = re.escape("Die centgenaue Verteilung ist fehlgeschlagen.")


class TestDistributeAmountEdgeCases:
    def test_single_addressee_gets_all(self):
        assert distribute_amount(Decimal("123.45"), [Decimal("7")]) == [Decimal("123.45")]

    def test_exact_division_no_extra_cents(self):
        # 1200 over 75/50/25 -> 600/400/200 (Golden test 1).
        result = distribute_amount(
            Decimal("1200.00"), [Decimal("75"), Decimal("50"), Decimal("25")]
        )
        assert result == [Decimal("600.00"), Decimal("400.00"), Decimal("200.00")]

    def test_largest_remainder_thirds(self):
        # 1000 / 3 -> 333.34 / 333.33 / 333.33 (Golden test 2). Tie-break by
        # stable input order gives the first addressee the extra cent.
        result = distribute_amount(Decimal("1000.00"), [Decimal("1")] * 3)
        assert result == [Decimal("333.34"), Decimal("333.33"), Decimal("333.33")]
        assert sum(result) == Decimal("1000.00")

    def test_remainder_goes_to_larger_share_first(self):
        # 100.00 over weights 2 and 1 -> exact 66.6667 / 33.3333.
        # floors 66.66 / 33.33, remainder 1 cent -> larger fractional? both
        # .6667 and .3333 -> larger frac is 66.66's .6667 -> gets the cent.
        result = distribute_amount(Decimal("100.00"), [Decimal("2"), Decimal("1")])
        assert result == [Decimal("66.67"), Decimal("33.33")]
        assert sum(result) == Decimal("100.00")

    def test_negative_total_credit(self):
        result = distribute_amount(Decimal("-1000.00"), [Decimal("1")] * 3)
        assert sum(result) == Decimal("-1000.00")
        for s in result:
            assert s in (Decimal("-333.33"), Decimal("-333.34"))

    def test_zero_total(self):
        result = distribute_amount(Decimal("0.00"), [Decimal("3"), Decimal("7")])
        assert result == [Decimal("0.00"), Decimal("0.00")]

    def test_zero_weight_sum_raises(self):
        with pytest.raises(DistributionError, match=ZERO_SUM):
            distribute_amount(Decimal("100.00"), [Decimal("0"), Decimal("0")])

    def test_empty_weights_raises(self):
        with pytest.raises(DistributionError, match=NO_ADDRESSEE):
            distribute_amount(Decimal("100.00"), [])

    def test_negative_weight_raises(self):
        with pytest.raises(DistributionError, match=NEGATIVE_WEIGHT):
            distribute_amount(Decimal("100.00"), [Decimal("1"), Decimal("-1")])

    def test_zero_weight_addressee_gets_zero(self):
        # A zero-weight addressee (e.g. Stellplatz at a Wohnflaeche key, if it
        # were included) gets 0; the rest split the total.
        result = distribute_amount(
            Decimal("100.00"), [Decimal("1"), Decimal("0"), Decimal("1")]
        )
        assert result[1] == Decimal("0.00")
        assert sum(result) == Decimal("100.00")

    def test_many_addressees_sum_exact(self):
        # 50 unequal weights, awkward total -> sum still exact.
        weights = [Decimal(i + 1) for i in range(50)]
        result = distribute_amount(Decimal("9999.97"), weights)
        assert sum(result) == Decimal("9999.97")
        assert len(result) == 50

    def test_deterministic_repeat(self):
        weights = [Decimal("7"), Decimal("11"), Decimal("13"), Decimal("17")]
        a = distribute_amount(Decimal("1234.56"), weights)
        b = distribute_amount(Decimal("1234.56"), weights)
        assert a == b


@pytest.mark.parametrize("total,weights,expected", [
    ("11.50", [(1341, 23), (959, 23)], ["6.71", "4.79"]),
    ("-11.50", [(1341, 23), (959, 23)], ["-6.71", "-4.79"]),
    ("0.01", [(1, 3), (1, 3), (1, 3)], ["0.01", "0.00", "0.00"]),
])
def test_rational_weights_keep_exact_remainder_ties_and_stable_cent_totals(total, weights, expected):
    from fractions import Fraction
    from app.engine.rounding import distribute_amount

    result = distribute_amount(Decimal(total), [Fraction(*w) for w in weights])
    assert result == [Decimal(amount) for amount in expected]
    assert sum(result) == Decimal(total)


# ===========================================================================
# rank_weights (#1275): the floors and the number of spare cents are exact, who takes a spare cent is ranked apart.
# ===========================================================================
def test_rank_weights_decide_who_takes_the_spare_cents_not_how_many_there_are():
    from fractions import Fraction

    # 0.02 over four equal exact weights: every exact share is 0.005, the floors are 0.00, so two cents are spare and
    # every remainder ties. The exact order gives them to the first two cells (the larger exact share, then the order).
    equal = [Fraction(1, 4)] * 4
    assert distribute_amount(Decimal("0.02"), equal) == [Decimal("0.01"), Decimal("0.01"), Decimal("0.00"), Decimal("0.00")]
    # The rank weights name the last cell and then the second as the larger shares (the second and third tie, the
    # earlier cell takes it): the same two spare cents, other cells. Floors and count are unchanged.
    ranked = [Decimal("0.2499999"), Decimal("0.25"), Decimal("0.25"), Decimal("0.2500001")]
    result = distribute_amount(Decimal("0.02"), equal, rank_weights=ranked)
    assert result == [Decimal("0.00"), Decimal("0.01"), Decimal("0.00"), Decimal("0.01")]
    assert sum(result) == Decimal("0.02")


def test_rank_weights_equal_to_the_weights_change_nothing():
    weights = [Decimal(w) for w in ("7", "11", "13", "17", "3")]
    for total in ("1234.56", "-1234.56", "0.03", "1000.00"):
        assert (distribute_amount(Decimal(total), weights, rank_weights=list(weights))
                == distribute_amount(Decimal(total), weights))


def test_a_rounded_rank_weight_cannot_refuse_a_split_that_the_exact_floors_settle():
    from fractions import Fraction

    # 18 equal units: the exact floors leave no spare cent. A quotient 1/18 rounded to 28 digits (the rank weight, as
    # engine m3.7.0 formed it) would have lost one cent per cell and been refused (#1265): it only ever ranks.
    exact = [Fraction(1, 18)] * 18
    rounded = [Decimal(1) / Decimal(18)] * 18
    assert distribute_amount(Decimal("21600.00"), exact, rank_weights=rounded) == [Decimal("1200.00")] * 18


def test_a_cell_whose_rounded_share_sits_just_below_its_exact_cent_is_not_given_a_second_cent():
    from fractions import Fraction

    # Weights 1, 1, 1, 1 and 2 (of 6) and 1.53: the last cell's exact share is exactly 0.51, as the rounded quotient
    # 2/6 its share is 0.50999.. . The exact floors 0.25 x 4 and 0.51 leave two spare cents, and the four equal
    # remainders (0.005) tie: the earlier cells take them. The last cell keeps 0.51 and is not ranked first for a cent
    # that its floor already holds.
    exact = [Fraction(w, 6) for w in (1, 1, 1, 1, 2)]
    ranked = [Decimal(w) / Decimal(6) for w in (1, 1, 1, 1, 2)]
    result = distribute_amount(Decimal("1.53"), exact, rank_weights=ranked)
    assert result == [Decimal("0.26"), Decimal("0.26"), Decimal("0.25"), Decimal("0.25"), Decimal("0.51")]


@pytest.mark.parametrize("rank_weights,message", [
    ([Decimal(1)] * 2, FAILED_SPLIT),
    ([Decimal(1), Decimal(-1), Decimal(1)], NEGATIVE_WEIGHT),
    ([Decimal(0)] * 3, ZERO_SUM),
])
def test_unusable_rank_weights_are_refused(rank_weights, message):
    with pytest.raises(DistributionError, match=message):
        distribute_amount(Decimal("1.00"), [Decimal(1)] * 3, rank_weights=rank_weights)
