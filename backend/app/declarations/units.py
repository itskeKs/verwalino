"""Merge unit readings before projecting them into the review's fixed core facts.

Rows with the same complete number are one unit. Every other row is a unit of its own, unless another answer states it
alike in every field: `docs/operations/declaration-imports.md`, "Units and shares".
"""

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from app.core.unit_numbers import normalize_unit_number
from app.declarations.batching import PageBatch
from app.declarations.evidence import normalize_evidence_text
from app.declarations.schemas import (
    UNREADABLE_MARKER,
    FactPayload,
    MeaFraction,
    ReconciliationOutput,
    TextValue,
    UnitRecord,
)
from app.declarations.shares import unit_share
from app.declarations.validation import ValidationIssue

type Page = tuple[str, int]

_GAP = re.compile(r"\[unreadable\]|\?|\.\.\.|\ufffd")
# A digit, or a single letter or Roman numeral at the end: „A“, „WE A“, „Haus II“, but not „o. Nr.“ or „k. A.“.
_ROMAN = re.compile(r"m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})")


def text_identity(field: str, value: str) -> str:
    if field == "number":
        return normalize_unit_number(value)
    normalized = normalize_evidence_text(value)
    if field in {"location", "building_part"}:
        return re.sub(r"(?<=\w) *, *(?=\w)", " ", normalized)
    return normalized


def matching_number(printed: str) -> str | None:
    """The number two rows can be matched on.

    A dash, a number with a gap or a word such as „Garage“ can stand in the rows of several units.
    """
    number = normalize_unit_number(printed)
    if _GAP.search(number):
        return None
    if re.search(r"\d", number):
        return number
    words = re.findall(r"[^\W\d_]+", number)
    if not words or any(len(word) < 2 for word in words[:-1]):
        return None
    return number if len(words[-1]) == 1 or _ROMAN.fullmatch(words[-1]) else None


def shown_number(printed: str) -> str | None:
    """A completely read number or name, also one that several units can share."""
    number = normalize_unit_number(printed)
    return number if re.search(r"[^\W_]", number) and not _GAP.search(number) else None


@dataclass(frozen=True, eq=False)
class UnitReading:
    """One model answer: the pages it was given, in their order, and whether each was given whole."""

    pages: Mapping[Page, bool]

    @classmethod
    def of(cls, batch: PageBatch) -> "UnitReading":
        parts = Counter((page.document_key, page.pdf_page) for page in batch.pages)
        return cls({
            (page.document_key, page.pdf_page): parts[page.document_key, page.pdf_page] == page.segment_count
            for page in batch.pages
        })


def _said(record: UnitRecord, share: MeaFraction | None) -> dict[str, object]:
    """What the row states, normalized. A field it leaves out or marks unreadable is not stated."""
    number = _GAP.sub(UNREADABLE_MARKER, normalize_unit_number(record.number))
    printed = normalize_evidence_text(record.share)
    values: dict[str, object] = {
        "number": number if re.search(r"[^\W_]", number.replace(UNREADABLE_MARKER, "")) else None,
        "usage_type": record.usage_type,
        "share": None if UNREADABLE_MARKER in printed else printed,
    }
    if share:
        values["share"] = Fraction(share.numerator, share.denominator)
    for field in ("location", "building_part"):
        values[field] = text_identity(field, getattr(record, field) or "")
    for field in ("area", "heated_area"):
        area = getattr(record, field)
        values[field] = (Decimal(area.value), area.unit) if area else None
    return {field: value for field, value in values.items() if value not in (None, "", UNREADABLE_MARKER)}


class _Row:
    """One unit record and the page it sits on."""

    def __init__(self, record: UnitRecord, share: MeaFraction | None):
        self.record = record
        self.number = matching_number(record.number)
        self.said = _said(record, share)
        self.reading = record._reading
        pages = list(self.reading.pages) if self.reading else []
        named = {(source.document_key, source.pdf_page) for source in record.evidence}
        cited = [page for page in pages if page in named]
        # A heading stands before its rows, so a row that cites several pages sits on the last one. A row that cites no
        # page of its request has no place and is never joined, but it can be a second reading of any of these pages.
        self.place = cited[-1] if cited else None
        self.cited = frozenset(cited or pages)
        # What the row quotes from its own page. An answer that starts on this page cannot cite an earlier heading.
        self.passages = [source.model_dump_json() for source in record.evidence
                         if (source.document_key, source.pdf_page) == self.place]


@dataclass(eq=False)
class _Unit:
    rows: list[_Row]
    numbered: bool = False

    def said(self, page: Page) -> dict[str, set]:
        said = defaultdict(set)
        for row in self.rows:
            if page in row.cited:
                for field, value in row.said.items():
                    said[field].add(value)
        return said


def _unnumbered(rows: list[_Row]) -> list[_Unit]:
    """The units of the rows without a complete number, by place.

    Rows of one answer are never joined. Rows of two answers are one row only when both were given the whole page and
    state it alike in every field, so equal rows count as often as the answer that lists most of them.
    """
    units: dict[object, _Unit] = {}
    listed: Counter = Counter()
    for row in sorted(rows, key=lambda row: (
        row.place or ("", 0), row.passages, row.record.model_dump_json(exclude={"evidence"}),
    )):
        key: object = row
        if row.place and row.reading.pages[row.place]:
            stated = (row.place, frozenset(row.said.items()))
            listed[row.reading, stated] += 1
            key = (stated, listed[row.reading, stated])
        units.setdefault(key, _Unit([])).rows.append(row)
    return list(units.values())


def _contradict(field: str, first: object, second: object) -> bool:
    """Whether two stated values cannot be true of one unit. A gap contradicts nothing."""
    if first == second:
        return False
    if field == "share" and (isinstance(first, str) or isinstance(second, str)):
        return False  # Text that code cannot read as a share cannot be compared.
    if not isinstance(first, str) or not isinstance(second, str):
        return True
    if field == "number" and any(shown_number(value) and not matching_number(value) for value in (first, second)):
        return False  # A name such as „Garage“ can stand in the row of any number.
    # What stands before the first gap and after the last one has to fit. A text without a gap has to fit as a whole.
    gaps = [UNREADABLE_MARKER in text for text in (first, second)]
    starts = [text.partition(UNREADABLE_MARKER)[0].strip(" ,") for text in (first, second)]
    ends = [text.rpartition(UNREADABLE_MARKER)[2].strip(" ,") for text in (first, second)]
    return not (
        (gaps[0] and starts[1].startswith(starts[0]) or gaps[1] and starts[0].startswith(starts[1]))
        and (gaps[0] and ends[1].endswith(ends[0]) or gaps[1] and ends[0].endswith(ends[1]))
    )


def _can_be_one(first: Mapping[str, set], second: Mapping[str, set]) -> bool:
    return all(
        any(not _contradict(field, a, b) for a in first[field] for b in second[field])
        for field in first.keys() & second.keys()
    )


def _doubtful(units: list[_Unit]) -> dict[_Unit, Page]:
    """The units that can be proposed twice because several answers read one page, each with that page.

    Without a row that lacks a complete number nothing is in doubt: a complete number is a unit of its own.
    """
    on_page = defaultdict(list)
    for unit in units:
        for page in {page for row in unit.rows for page in row.cited}:
            on_page[page].append(unit)
    doubtful: dict[_Unit, Page] = {}
    for page in sorted(on_page):
        here = on_page[page]
        said = {unit: unit.said(page) for unit in here}
        # The answers with a row of the unit that cites this page, and those that list the unit on this page.
        cited = {unit: {row.reading for row in unit.rows if page in row.cited} for unit in here}
        listed = {unit: {row.reading for row in unit.rows if row.place == page} for unit in here}
        answers = set().union(*cited.values())
        whole = {answer for answer in answers if answer.pages[page]}
        # The units that only some answers list. Without any the answers agree on the page.
        partial = {unit for unit in here if listed[unit] and listed[unit] != answers
                   or not unit.numbered and unit.rows[0].place is None}
        for unit in here:
            if unit.numbered:
                continue
            found = [unit] if listed[unit] and listed[unit] < whole else []
            for other in here:
                # An answer that lists the complete number on this page does not mean that unit by another row. Two rows
                # without a number are certainly two units only when they come from one and the same answer.
                apart = cited[unit] <= listed[other] if other.numbered else len(cited[unit] | cited[other]) == 1
                if other is not unit and partial & {unit, other} and not apart and _can_be_one(said[unit], said[other]):
                    found += [unit, other]
            doubtful = dict.fromkeys(found, page) | doubtful
    return doubtful


def _groups(records: list[UnitRecord], shares: Mapping[str, MeaFraction | None]) -> dict[str, list[_Unit]]:
    """The units by number, in an order that does not depend on the order of the answers."""
    by_kind = defaultdict(list)
    unnumbered = []
    for record in sorted(records, key=lambda record: record.model_dump_json()):
        row = _Row(record, shares[record.share])
        if row.number is None:
            unnumbered.append(row)
        else:
            by_kind[row.number, record.usage_type].append(row)

    groups = defaultdict(list)
    for (number, _), rows in sorted(by_kind.items()):
        parts = defaultdict(list)
        for row in rows:
            part = text_identity("building_part", row.record.building_part or "")
            parts["" if part == UNREADABLE_MARKER else part].append(row)
        # A missing part can only be assigned when there is at most one named part.
        groups_for_kind = [parts[key] for key in sorted(parts)] if len(parts.keys() - {""}) > 1 else [rows]
        groups[number].extend(_Unit(group, numbered=True) for group in groups_for_kind)
    for unit in _unnumbered(unnumbered):
        groups[shown_number(unit.rows[0].record.number) or UNREADABLE_MARKER].append(unit)
    return groups


_DOUBLE_READING = (
    "Seite {page} wurde mehrfach gelesen, mit unterschiedlichen Angaben zu ihren Einheiten. Bitte prüfen Sie an der "
    "Fundstelle, ob diese Einheit doppelt vorgeschlagen ist. Lehnen Sie einen doppelten Vorschlag ab oder korrigieren "
    "Sie die Angaben."
)


def _share_notice(printed: str) -> str:
    if normalize_evidence_text(printed) == UNREADABLE_MARKER:
        return "Der Miteigentumsanteil der Einheit ist im Dokument nicht lesbar."
    return f"Der Miteigentumsanteil der Einheit konnte nicht übernommen werden. Im Dokument steht „{printed[:80]}“."


def _facts(
    subject: str,
    unit: _Unit,
    shares: Mapping[str, MeaFraction | None],
    notices: list[ValidationIssue],
) -> list[FactPayload]:
    readings = defaultdict(list)
    invalid_shares = []
    for record in (row.record for row in unit.rows):
        for field in ("number", "usage_type", "location", "building_part"):
            text = getattr(record, field)
            if field == "number" and shown_number(text) is None:
                continue
            if text and normalize_evidence_text(text) != UNREADABLE_MARKER:
                readings[field, text_identity(field, text)].append((text, TextValue(kind="TEXT", value=text), record))
        for field in ("area", "heated_area"):
            area = getattr(record, field)
            if area is not None:
                readings[field, Decimal(area.value), area.unit].append((area.value, area, record))
        share = shares[record.share]
        if share is None:
            invalid_shares.append(record.share)
        else:
            readings["mea", Fraction(share.numerator, share.denominator)].append((record.share, share, record))

    if invalid_shares and not any(key[0] == "mea" for key in readings):
        notices.append(ValidationIssue("MEA_VALUE_TYPE_INVALID", "BLOCKER", _share_notice(min(invalid_shares)), subject))

    facts = []
    for key, alternatives in readings.items():
        raw, value, _ = min(alternatives, key=lambda item: item[0])
        sources = {
            source.model_dump_json(): source
            for _, _, record in alternatives
            for source in record.evidence
        }
        facts.append(FactPayload(
            subject_key=subject,
            field=key[0],
            raw_value=raw,
            normalized_value=value,
            confidence=min(record.confidence for _, _, record in alternatives),
            evidence=[sources[key] for key in sorted(sources)],
        ))
    return facts


def merge_units(
    records: list[UnitRecord], denominator: int | None
) -> tuple[list[FactPayload], int | None, list[ValidationIssue]]:
    # Bare numerators always refer to the declared scale, even when other readings expand it.
    shares = {printed: unit_share(printed, denominator) for printed in {record.share for record in records}}
    if denominator is not None:
        # Each reading needs a power of ten, so the largest scale fits all readable shares.
        denominator = max((share.denominator for share in shares.values() if share), default=denominator)
        for share in shares.values():
            if share is not None:
                share.numerator *= denominator // share.denominator
                share.denominator = denominator

    groups = _groups(records, shares)
    doubtful = _doubtful([unit for units in groups.values() for unit in units])
    facts = []
    notices: list[ValidationIssue] = []
    for number, units in sorted(groups.items()):
        printed = UNREADABLE_MARKER if number == UNREADABLE_MARKER else min(
            row.record.number for unit in units for row in unit.rows
        )
        suffix = 0
        for unit in units:
            subject = f"unit:{printed}"
            if len(units) > 1:
                suffix += 1
                while f"{number}#{suffix}" in groups:
                    suffix += 1
                subject += f"#{suffix}"
            facts.extend(_facts(subject, unit, shares, notices))
            if unit in doubtful:
                document, page = doubtful[unit]
                notices.append(ValidationIssue(
                    "UNIT_READINGS_DIFFER", "WARNING", _DOUBLE_READING.format(page=page), subject,
                    document_key=document, pdf_page=page,
                ))
    return facts, denominator, notices


def resolve_unit_references(output: ReconciliationOutput) -> ReconciliationOutput:
    subjects = defaultdict(set)
    for fact in output.facts:
        if fact.subject_key.startswith("unit:") and fact.field == "number" and isinstance(fact.normalized_value, TextValue):
            subjects[normalize_unit_number(fact.normalized_value.value)].add(fact.subject_key)

    def resolve(key: str) -> str:
        matches = subjects.get(normalize_unit_number(key.removeprefix("unit:")), set())
        return next(iter(matches)) if len(matches) == 1 else key

    result = output.model_copy(deep=True)
    for fact in result.facts:
        if fact.field == "unit_subject_key" and isinstance(fact.normalized_value, TextValue):
            fact.normalized_value.value = resolve(fact.normalized_value.value)
    for rule in result.rules:
        rule.scope.unit_subject_keys = list(dict.fromkeys(resolve(key) for key in rule.scope.unit_subject_keys))
    return result
