"""Generous list search: what was typed and what is stored are folded letter by letter, the same way.

A search ignores capitals, reads ä, ö, ü and accented letters as the plain letter and ß as ss: „armel“ finds „Ärmel“ and
„strasse“ finds „Oswaldstraße“. German also writes ae, oe and ue for the umlauts, so both sides are compared a second time
in that spelling: „aermel“ finds „Ärmel“ too. A letter is only ever replaced on its own, never a pair of letters, so whatever
contains the typed text literally is still found.

Every search a user types into goes through `matches()`; tests/test_search_fold_guard.py fails on a LIKE written beside it.
"""
import re
import unicodedata

from sqlalchemy import collate, func, literal_column, or_

# Only for the lower case: with ICU „Ä“ becomes „ä“ whatever the locale of the database is.
_LOWER_CASE_COLLATION = "de-DE-x-icu"

_UMLAUTS_SPELLED = (("ä", "ae"), ("ö", "oe"), ("ü", "ue"))
# The accents, as they stand beside their letter in the decomposed form (NFD). Python and PostgreSQL read this pattern alike.
_ACCENTS = r"[\u0300-\u036f]"
# Letters whose stroke is part of the letter, so that decomposing leaves them as they are.
_STROKED, _PLAIN = "đħıłøŧ", "dhilot"


def fold(text: str, spelled: bool = False) -> str:
    """`text` as a search compares it; with `spelled`, the umlauts read ae, oe and ue instead of a, o and u."""
    # NFC first, so that an umlaut typed as two characters is one letter when it is spelled out.
    text = unicodedata.normalize("NFC", text).lower()
    for umlaut, pair in _UMLAUTS_SPELLED if spelled else ():
        text = text.replace(umlaut, pair)
    text = re.sub(_ACCENTS, "", unicodedata.normalize("NFD", text))
    return text.translate(str.maketrans(_STROKED, _PLAIN)).replace("ß", "ss")


def _folded(column, spelled: bool):
    """The SQL side of `fold()`."""
    expression = func.lower(collate(column, _LOWER_CASE_COLLATION))
    for umlaut, pair in _UMLAUTS_SPELLED if spelled else ():
        expression = func.replace(expression, umlaut, pair)
    expression = func.regexp_replace(func.normalize(expression, literal_column("NFD")), _ACCENTS, "", "g")
    return func.replace(func.translate(expression, _STROKED, _PLAIN), "ß", "ss")


def matches(columns, typed: str):
    """WHERE clause of a search: one of the text `columns` contains `typed`, in either spelling of the umlauts."""
    conditions = []
    for spelled in (False, True):
        # Escape SQL wildcards: a user's % or _ is literal search input.
        needle = fold(typed, spelled).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions += [_folded(column, spelled).like(f"%{needle}%", escape="\\") for column in columns]
    return or_(*conditions)
