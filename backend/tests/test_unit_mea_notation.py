"""#1058: a unit's MEA is a whole number in ASCII digits; a thousands dot is refused, never read as a decimal point.

Pure functions, no database. `Decimal("1.000")` equals 1, so the old parser stored the "1.000" a German user typed
for one thousand as 1, a thousandth of the share, and every distribution that reads the unit's MEA was wrong.
"""
import pytest
from fastapi import HTTPException

from app.services.master_creation_service import _parse_mea_numerator
from app.services.master_import_service import FIELDS, parse_csv

pytestmark = pytest.mark.no_db


def refusal(typed):
    with pytest.raises(HTTPException) as refused:
        _parse_mea_numerator(typed)
    assert refused.value.status_code == 422
    return refused.value.detail


# The whole number each typed text would mean in German writing; the values are written out, not computed.
@pytest.mark.parametrize("typed,whole", [
    ("1.000", "1000"), ("10.000", "10000"), ("1.000.000", "1000000"), ("12.125", "12125"),
    ("999.999", "999999"), ("100.000", "100000"), (" 1.000 ", "1000"), ("\t12.125\n", "12125"),
])
def test_a_thousands_notation_is_refused_with_the_sentence_that_names_the_whole_number(typed, whole):
    assert refusal(typed) == {
        "code": "unit_mea_thousands_dot",
        "message": f"Der MEA-Anteil „{typed.strip()}“ enthält einen Punkt. Schreiben Sie ihn als ganze Zahl ohne Punkt: {whole}.",
    }


# Every other text that is not plain ASCII digits is refused too, with the code the unit form always had for it.
@pytest.mark.parametrize("typed", [
    "1,000", "1,5", "1.5", "1.0", "1.00", "1.0000", "1.000,5",  # a comma, or a dot that cannot be a thousands dot
    "250.000000",  # what the API lists for a stored MEA; the unit form therefore opens it as "250" (#1058)
    "+5", "-5", "-1.000", "+1.000", "01.000",  # a sign; a leading zero keeps a dotted text out of the thousands notation
    "1e3", "1E3", "1_000", "１０", "٣", "1 000", "1\u00a0000", "abc", "5m", "",  # exponent, underscore, other digits, inner space
    " ", "NaN", "Infinity", ".5", "5.",
])
def test_a_text_that_is_not_plain_digits_is_refused(typed):
    assert refusal(typed) == {"code": "MEA_MUST_BE_INTEGER",
                              "message": "Der MEA-Anteil muss eine ganze Zahl sein, die nur aus Ziffern besteht, zum Beispiel 250."}


@pytest.mark.parametrize("typed,mea", [
    ("1000", 1000), ("0", 0), (" 250 ", 250), ("\t250\n", 250), ("7", 7), ("0100", 100),
    ("1000000000000", 1_000_000_000_000),
])
def test_plain_digits_are_read_as_the_whole_number_they_spell(typed, mea):
    assert _parse_mea_numerator(typed) == mea


# One reading of a thousands dot for every MEA input (design rule 1): the ownership share and the unit's MEA take
# their pattern from the same place, so a change of what looks like a thousands dot changes both.
def test_the_unit_mea_and_the_ownership_share_read_one_thousands_dot_pattern():
    from app.api import ownership
    from app.core import mea_notation

    assert ownership.THOUSANDS_DOT is mea_notation.THOUSANDS_DOT


# The issue names the CSV master import, but its template has no MEA column: a unit row cannot carry a MEA, so
# "1.000" cannot reach a unit that way. Adding such a column must send its text through `_parse_mea_numerator`.
def test_the_csv_master_import_has_no_mea_column_so_no_row_can_carry_one():
    assert "mea" not in FIELDS
    parsed = parse_csv(";".join((*FIELDS, "mea")) + "\r\n" + ";".join(["unit", "U1", "P1", "", "", "", "", "", "1", "", "", "WOHNUNG",
                                                                       "", "", "", "", "", "1.000"]) + "\r\n")
    assert parsed["rows"] == []
    assert parsed["errors"] == [{"line": 1, "field": "header", "message":
        "Die Kopfzeile stimmt nicht mit der Vorlage überein. Bitte übernehmen Sie die Kopfzeile der Vorlage unverändert."}]
