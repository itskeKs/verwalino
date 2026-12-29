"""Read printed shares without rounding or inferring a missing denominator."""

import re
from decimal import Decimal
from fractions import Fraction

from app.declarations.schemas import (
    AllocationShare,
    DecimalValue,
    FractionValue,
    MeaFraction,
    PercentageValue,
    TextValue,
)

MAX_MEA_DENOMINATOR = 10**12

_DOT_GROUPS = r"[1-9][0-9]{0,2}(?:\.[0-9]{3})+"
_NUMBER = rf"(?:{_DOT_GROUPS}|[0-9]{{1,3}}(?: [0-9]{{3}})+|[0-9]+)(?:,[0-9]+)?|[0-9]+\.[0-9]+"
_SHARE = re.compile(
    rf"(?P<amount>{_NUMBER})(?:\s*(?P<percent>%)|\s*[/⁄]\s*(?P<base>{_NUMBER})"
    r"(?:\s*-?\s*(?:stel|tel))?)?(?:\s*(?:MEA|Miteigentumsanteil(?:en?)?))?\.?",
    re.IGNORECASE,
)


def _decimal(printed: str) -> Decimal:
    if "," in printed or re.fullmatch(_DOT_GROUPS, printed):
        printed = printed.replace(".", "").replace(",", ".")
    return Decimal(printed.replace(" ", ""))


def _read(printed: str, declared: int | None) -> tuple[Decimal, int] | None:
    match = _SHARE.fullmatch(" ".join(printed.split()))
    if not match:
        return None
    amount = _decimal(match["amount"])
    if match["percent"]:
        base = 100
    elif match["base"]:
        divisor = _decimal(match["base"])
        if divisor != int(divisor):
            return None
        base = int(divisor)
    else:
        base = declared
    if not base or base <= 0 or amount > base:
        return None
    return amount, base


def unit_share(printed: str, declared: int | None) -> MeaFraction | None:
    """Find the smallest power-of-ten expansion needed for this share."""
    parsed = _read(printed, declared)
    if parsed is None:
        return None
    amount, base = parsed
    ratio = Fraction(amount) / base
    denominator = declared if declared is not None else base
    while 0 < denominator <= MAX_MEA_DENOMINATOR:
        numerator = ratio * denominator
        if numerator.denominator == 1:
            return MeaFraction(numerator=numerator.numerator, denominator=denominator)
        denominator *= 10
    return None


def allocation_share(value: AllocationShare) -> AllocationShare:
    if isinstance(value, DecimalValue) and value.unit == "%":
        amount = Decimal(value.value)
    elif isinstance(value, TextValue):
        parsed = _read(value.value, None)
        if parsed is None:
            return value
        amount, base = parsed
        if "%" not in value.value:
            ratio = Fraction(amount) / base
            return FractionValue(kind="FRACTION", numerator=ratio.numerator, denominator=ratio.denominator)
    else:
        return value
    if not 0 <= amount <= 100:
        return value
    percent = format(amount, "f") if amount else "0"
    if "." in percent:
        percent = percent.rstrip("0").rstrip(".")
    return PercentageValue(kind="PERCENTAGE", value=percent)
