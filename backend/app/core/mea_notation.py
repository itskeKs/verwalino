"""What a German thousands dot looks like in a typed MEA, read the same way by every MEA input (#1037, #1058).

"1.000" is one thousand in German writing and 1 as a decimal, so a typed text that can be a thousands dot is refused
instead of guessed. The ownership share (a decimal, which can also be written with a comma) and the unit's MEA (a
whole number) each word their own refusal, but they decide what looks like a thousands dot here and nowhere else.
"""
import re

# One to three digits, the first not a zero, then a dot and exactly three digits.
_THOUSANDS_START = r"[1-9]\d{0,2}"
_THOUSANDS_GROUP = r"\.\d{3}"

# One group: "1.000", "12.125". For a share, which is also a decimal, this is ambiguous: one thousand or 1.000.
# Any other dot stays a decimal point there, so the six decimals the API returns ("300.000000", "12.125000") round-trip.
THOUSANDS_DOT = re.compile(_THOUSANDS_START + _THOUSANDS_GROUP)

# One or more groups: "1.000", "10.000", "1.000.000". For a whole number only the thousands reading exists.
THOUSANDS_NOTATION = re.compile(_THOUSANDS_START + "(?:" + _THOUSANDS_GROUP + ")+")
