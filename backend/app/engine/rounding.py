"""Cost-distribution and calendar-assigned advance rounding rules (ADR-0005).

`distribute_amount(total, weights)` distributes a cent-exact total over n
addressees with non-negative exact weights, rounding each share to cent such
that the rounded shares sum EXACTLY back to the total.  This is the core
correctness guarantee of M3: "Sum of shares == total cost, no cent lost"
(a formal BGH requirement; ADR-0005 section 4.2).

Cost distributions route through this function. Year-only advances use the
separate calendar-month rule below: floor lease-covered monthly shares to cents,
assign the annual remainder to the last covered month, and split boundary months
only across the occupied lease days (all calendar days for Hausgeld).
Month-assigned advances and windows cutting balanced cost cells reuse the
same floored cumulative day-share differences. Adjacent periods reconcile
exactly for fixed lease dates, independently of draft or finalization order.
After date edits the Mietkonto layer substitutes frozen earlier credits.

Algorithm (ADR-0005, Entscheidung; Hamilton / Hare / Largest-Remainder):

  1. exact share        e_i = total * w_i / sum(w)          (exact Decimal)
  2. floor to cent      f_i = floor(e_i, 2)   -- toward -inf (see note below)
  3. whole-cent remnant k   = round((total - sum(f_i)) * 100)   (0 <= k < n)
  4. fractional rank    r_i = e_i - f_i        (the "lost" sub-cent, >= 0)
  5. give +0.01 to the k addressees with the largest r_i
     tie-break (deterministic, NOT random): larger e_i first, then by the
     caller-supplied stable input order (= unit/addressee id order).
  6. result c_i = f_i (+0.01 if selected).      => sum(c_i) == total exactly.

  The tenant statement split of a cost passes `rank_weights`: f_i and k stay exact, but r_i and e_i of step 4 and 5
  are those of the shares of the rank weights (the Decimal weights engine m3.7.0 handed over), so that an exact tie
  resolves as released and all statements of one cost come from one split (#1275, ADR-0005 amendment of 2026-12-10).

Why floor toward -inf (ROUND_FLOOR), not toward zero (ROUND_DOWN):
  Flooring toward -inf guarantees r_i = e_i - f_i is ALWAYS in [0, 0.01),
  for positive AND negative totals.  Then k is always a NON-NEGATIVE count of
  +0.01 cents to hand out, and the method is sign-consistent: a negative
  total (credit / Gutschrift) is handled by the identical code path, the
  "extra cent" simply moves the share toward zero.  ROUND_DOWN (toward zero)
  would make r_i negative for negative totals and break the invariant.
  This nails down the "negative amounts -- precise definition in
  implementation" open point of ADR-0005 section 4.4.

Determinism (ADR-0005 "not negotiable" #4): the tie-break is fully
deterministic, so finalizing the same inputs twice yields a bit-identical
result -> stable snapshot hash (ADR-0003).
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from fractions import Fraction

CENT = Decimal("0.01")


def round_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


class DistributionError(ValueError):
    """Raised when a distribution cannot be performed correctly.

    Deliberately fail-loud rather than silently producing a wrong split
    (m3-abrechnungs-engine.md section 2.6 / section 4.4): e.g. sum of weights
    is zero, or a weight is negative.
    """


def _floor_to_cent(value: Decimal | Fraction) -> Decimal:
    """Floor a Decimal or exact fraction to cents toward -inf (see module docstring)."""
    if isinstance(value, Fraction):
        cents = value * 100
        return Decimal(cents.numerator // cents.denominator) * CENT
    return value.quantize(CENT, rounding=ROUND_FLOOR)


def day_share_for_period(
    total: Decimal, source_start: date, source_end: date,
    period_start: date, period_end: date,
) -> Decimal:
    """Inclusive day share with stable cumulative cents; adjacent shares telescope.

    Used for boundary months of advances and for a window inside an already
    balanced source-cost cell. The last day receives the remaining cents.
    """
    start, end = max(source_start, period_start), min(source_end, period_end)
    if start > end:
        return Decimal("0.00")
    days = (source_end - source_start).days + 1
    before, through = (start - source_start).days, (end - source_start).days + 1
    return (_floor_to_cent(total * through / days)
            - _floor_to_cent(total * before / days))


def monthly_advance_share_for_period(
    total: Decimal, year: int, month: int, period_start: date, period_end: date,
    *, lease_start: date | None = None, lease_end: date | None = None,
) -> Decimal:
    """Split only between statements covering the same lease's month days."""
    start = max(date(year, month, 1), lease_start or date.min)
    end = min(date(year, month, monthrange(year, month)[1]), lease_end or date.max)
    return day_share_for_period(total, start, end, period_start, period_end)


def annual_advance_share_for_period(
    total: Decimal, year: int, period_start: date, period_end: date,
    *, lease_start: date | None = None, lease_end: date | None = None,
) -> Decimal:
    """Split over lease-covered months; the last month retains the remainder.

    Partial months use differences of cumulative day shares rounded down to
    cents. Adjacent windows therefore reconcile even when they split a month.
    With fixed lease dates, allocation is independent of other statements and
    finalization order. Frozen-credit substitution after edits lives in mietkonto.
    """
    if not period_start.year <= year <= period_end.year:
        return Decimal("0.00")
    start = max(date(year, 1, 1), lease_start or date.min)
    end = min(date(year, 12, 31), lease_end or date.max)
    if start > end:
        return Decimal("0.00")
    total = total.quantize(CENT)
    count = end.month - start.month + 1
    # Round the magnitude down so a negative total cannot leave a positive remainder.
    monthly = _floor_to_cent(abs(total) / count).copy_sign(total)
    result = Decimal("0.00")
    for month in range(start.month, end.month + 1):
        share = total - monthly * (count - 1) if month == end.month else monthly
        result += monthly_advance_share_for_period(share, year, month, period_start, period_end,
            lease_start=lease_start, lease_end=lease_end)
    return result


def advance_attributions_through(
    net_credit: Decimal, offset_credit: Decimal, *,
    combined: Decimal, unallocated: Decimal, operating: Decimal,
) -> tuple[Decimal, Decimal]:
    """Split a cumulative bucket credit into combined and unallocated amounts.

    Opposite signs offset by the same cumulative amount. Within each sign,
    split the rounded credit in fixed order so each share grows monotonically
    and adjacent windows telescope to the original booked amounts.
    """
    def portion(credit: Decimal, booked: Decimal, weight: Decimal) -> Decimal:
        return _floor_to_cent(Fraction(credit) * Fraction(weight) / Fraction(booked)) if booked else Decimal("0.00")

    combined_credit = unallocated_credit = Decimal("0.00")
    for sign in (1, -1):
        available = offset_credit + max(Decimal("0.00"), net_credit * sign)
        unallocated_weight = max(Decimal("0.00"), unallocated * sign)
        combined_weight = max(Decimal("0.00"), combined * sign)
        named_weight = combined_weight + max(Decimal("0.00"), operating * sign)
        unallocated_part = portion(available, named_weight + unallocated_weight, unallocated_weight)
        unallocated_credit += sign * unallocated_part
        combined_credit += sign * portion(available - unallocated_part, named_weight, combined_weight)
    return combined_credit, unallocated_credit


def _checked_weights(
    weights: list[Decimal | Fraction],
) -> tuple[list[Decimal | Fraction], Decimal | Fraction, bool]:
    """The weights as they are summed, their sum, and whether they are exact fractions.

    Rational heating weights must remain exact through remainder ranking: as soon as one weight is a Fraction all are.
    Decimal-only callers retain their existing calculation path. Refuses a negative weight and a sum of zero.
    """
    rational = any(isinstance(w, Fraction) for w in weights)
    if rational:
        weights = [Fraction(w) for w in weights]
    weight_sum = Fraction(0) if rational else Decimal(0)
    for i, w in enumerate(weights):
        if w < 0:
            raise DistributionError(
                "Ein Verteilungswert oder ein eingetragener Betrag ist negativ, deshalb lässt sich der Betrag nicht "
                "verteilen."
            )
        weight_sum += w

    if weight_sum == 0:
        raise DistributionError(
            "Die Verteilungswerte oder eingetragenen Beträge ergeben zusammen 0, deshalb lässt sich der Betrag nicht "
            "verteilen."
        )
    return weights, weight_sum, rational


def _exact_shares(
    total: Decimal, weights: list[Decimal | Fraction], weight_sum: Decimal | Fraction, rational: bool,
) -> list[Decimal | Fraction]:
    return [(Fraction(total) * w if rational else total * w) / weight_sum for w in weights]


def distribute_amount(
    total: Decimal,
    weights: list[Decimal | Fraction],
    *,
    rank_weights: list[Decimal | Fraction] | None = None,
) -> list[Decimal]:
    """Distribute `total` (cent-exact) over `weights` via Largest-Remainder.

    Args:
        total: the amount to distribute, exact to cent (Decimal). May be
            negative (credit) or zero.
        weights: non-negative exact weights, one per addressee, in a STABLE
            order (the caller is responsible for ordering by unit/addressee
            id so the tie-break is reproducible). At least one weight, and
            sum(weights) must be > 0.
        rank_weights: only for the tenant statement split of a cost (#1275, ADR-0005 amendment of 2026-12-10). The
            floors and the number of spare cents still come from `weights`; WHICH addressees receive a spare cent is
            decided by the shares of `rank_weights` (the larger remainder of that share over the floor, then the
            larger share, then the order) instead of the exact shares. Every other caller leaves it out and ranks by
            the exact shares.

    Returns:
        A list of cent-rounded Decimals, same length and order as `weights`,
        whose sum equals `total` EXACTLY.

    Raises:
        DistributionError: if weights is empty, any weight is negative, or
            sum(weights) == 0 (no silent zero-distribution -- section 4.4).
            `rank_weights` of another length, negative or all zero raise it too.
    """
    n = len(weights)
    if n == 0:
        raise DistributionError("Für die Verteilung gibt es keinen Empfänger, deshalb lässt sich der Betrag nicht verteilen.")

    weights, weight_sum, rational = _checked_weights(weights)

    total = total.quantize(CENT)

    # Trivial single-addressee case: everything goes to the one addressee.
    if n == 1:
        return [total]

    # Step 1 + 2: exact shares and their floors.
    exact_shares = _exact_shares(total, weights, weight_sum, rational)
    floors = [_floor_to_cent(e) for e in exact_shares]

    floor_sum = sum(floors, Decimal(0))

    # Step 3: remaining whole cents to hand out (always a non-negative int
    # because of ROUND_FLOOR; quantize to int via round to kill any 1e-27
    # Decimal noise from the division).
    remainder_cents_dec = ((total - floor_sum) / CENT).quantize(Decimal(1))
    k = int(remainder_cents_dec)

    if k < 0 or k >= n:
        # Should be impossible with ROUND_FLOOR + exact arithmetic; this is a
        # hard guard so a logic error never silently mis-distributes money.
        raise DistributionError("Die centgenaue Verteilung ist fehlgeschlagen.")

    result = list(floors)
    if k == 0:
        return result

    # Step 4 + 5: rank indices by largest fractional remainder, tie-broken by
    # larger exact share, then by stable input order (index). We sort a list
    # of indices; Python's sort is stable, so equal keys keep input order.
    ranked_shares = exact_shares
    if rank_weights is not None:
        if len(rank_weights) != n:
            raise DistributionError("Die centgenaue Verteilung ist fehlgeschlagen.")
        ranked_shares = _exact_shares(total, *_checked_weights(rank_weights))
    fractional = [ranked_shares[i] - (Fraction(floors[i]) if isinstance(ranked_shares[i], Fraction) else floors[i])
                  for i in range(n)]
    order = sorted(
        range(n),
        key=lambda i: (fractional[i], ranked_shares[i]),
        reverse=True,
    )

    for i in order[:k]:
        result[i] = result[i] + CENT

    return result
