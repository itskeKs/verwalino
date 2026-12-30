"""Merge unit readings before projecting them into the review's fixed core facts.

A row with a number that names one unit is matched on that number. Every other row is identified by the page it was
read on: `docs/operations/declaration-imports.md`, "Units and shares".
"""

import operator
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import combinations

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
type Said = dict[str, frozenset]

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


def _said(record: UnitRecord, share: MeaFraction | None) -> Said:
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
    return {field: frozenset({value}) for field, value in values.items() if value not in (None, "", UNREADABLE_MARKER)}


class _Row:
    """One unit record and the page it sits on."""

    def __init__(self, record: UnitRecord, share: MeaFraction | None):
        self.record = record
        self.said = _said(record, share)
        self.reading = record._reading
        pages = list(self.reading.pages) if self.reading else []
        named = {(source.document_key, source.pdf_page) for source in record.evidence}
        cited = [page for page in pages if page in named]
        # A heading stands before its rows, so a row that cites several pages sits on the last one. A row that cites no
        # page of its request has no place and is never joined, but it can be a second reading of any of these pages.
        self.place = cited[-1] if cited else None
        self.cited = frozenset(cited or pages)


@dataclass(eq=False)
class _Unit:
    rows: list[_Row]
    numbered: bool = False

    def readings(self, page: Page | None = None) -> set[UnitReading]:
        return {row.reading for row in self.rows if page is None or page in row.cited}

    def sits_on(self, page: Page) -> bool:
        return any(row.place == page for row in self.rows)

    def said(self, page: Page) -> Said:
        said: dict[str, frozenset] = defaultdict(frozenset)
        for row in self.rows:
            if page in row.cited:
                for field, values in row.said.items():
                    said[field] |= values
        return dict(said)

    def apart_from(self, other: "_Unit", page: Page) -> bool:
        """No answer lists both, so both can be readings of one row of the page."""
        scope = page if self.numbered or other.numbered else None
        return not (self.numbered and other.numbered) and self.readings(scope).isdisjoint(other.readings(scope))


def _within(field: str, part: object, whole: object) -> bool:
    """Whether `part` says nothing that `whole` does not say."""
    if part == whole:
        return True
    if not isinstance(part, str) or not isinstance(whole, str):
        return False
    if UNREADABLE_MARKER in part:
        # Only the unreadable marker is a wildcard. Match the literal pieces in order.
        start, *middle, end = (piece.strip() for piece in part.split(UNREADABLE_MARKER))
        if not whole.startswith(start) or not whole.endswith(end):
            return False
        offset = len(start)
        for piece in middle:
            index = whole.find(piece, offset)
            if index < 0:
                return False
            offset = index + len(piece)
        return offset <= len(whole) - len(end)
    return field == "number" and matching_number(part) is None and matching_number(whole) is not None


def _adds_nothing(part: Said, whole: Said) -> bool:
    return all(
        any(_within(field, value, other) for other in whole.get(field, ())) for field in part for value in part[field]
    )


def _agree(first: Said, second: Said) -> bool:
    return all(
        all(_within(field, a, b) or _within(field, b, a) for a in first[field] for b in second[field])
        for field in first.keys() & second.keys()
    )


def _partners(rows: Iterable[int], options: Mapping[int, list[int]]) -> dict[int, int]:
    """Give as many rows as possible a partner of their own."""
    taken: dict[int, int] = {}

    def assign(row: int, tried: set[int]) -> bool:
        free = next((other for other in options[row] if other not in taken), None)
        if free is not None:
            taken[free] = row
            return True
        for other in options[row]:
            if other not in tried:
                tried.add(other)
                if assign(taken[other], tried):
                    taken[other] = row
                    return True
        return False

    for row in rows:
        assign(row, set())
    return {row: other for other, row in taken.items()}


def _pairs(
    units: Sequence[Said], left: set[int], right: set[int], near: Mapping[int, set[int]],
) -> list[tuple[int, int]]:
    """Pair a group of rows that two readings of one page state without contradiction.

    Every row of the shorter reading is a row of the longer one. Where that leaves a choice between different units,
    only the rows both readings state alike are paired.
    """

    def options(row: int, others: set[int], fits: Callable[[Said, Said], bool]) -> list[int]:
        said = units[row]
        found = [other for other in near[row] & others if fits(said, units[other])]
        return sorted(found, key=lambda other: (said != units[other], other))

    def alike(rows: set[int], others: set[int]) -> list[tuple[int, int]]:
        return list(_partners(sorted(rows), {row: options(row, others, operator.eq) for row in rows}).items())

    pairs: list[tuple[int, int]] = []
    rest = [left, right]
    while True:
        rest.sort(key=len)
        bound = [tuple(rest), tuple(rest[::-1])] if len(rest[0]) == len(rest[1]) else [tuple(rest)]
        for rows, others in bound:
            # The other reading says everything these rows say: its rows are the units, whoever belongs to whom.
            found = _partners(sorted(rows), {row: options(row, others, _adds_nothing) for row in rows})
            if len(found) == len(rows):
                return [*pairs, *found.items()]
        possible = {row: options(row, others, _agree) for rows, others in bound for row in sorted(rows)}
        if not all(possible.values()):
            return alike(left, right)  # At least one reading missed a row.
        certain = next((
            (row, others[0]) for row, others in possible.items()
            if all(units[other] == units[others[0]] for other in others)
        ), None)
        if certain is None:
            return [*pairs, *alike(*rest)]
        pairs.append(certain)
        rest = [rows - set(certain) for rows in rest]


def _join_page(units: list[_Unit], page: Page, earlier: set[UnitReading], later: UnitReading) -> None:
    here = [unit for unit in units if unit.sits_on(page)]
    said = [unit.said(page) for unit in here]
    near: dict[int, set[int]] = defaultdict(set)
    # A numbered unit can also cite this page as a heading in a different request.
    # Only readings that actually placed a row here can supply a partner.
    placed = [{row.reading for row in unit.rows if row.place == page} for unit in here]
    previous = [i for i, seen in enumerate(placed) if seen & earlier and later not in here[i].readings(page)]
    current = {i for i, seen in enumerate(placed) if later in seen}
    for a in previous:
        for b in current:
            if here[a].apart_from(here[b], page) and _agree(said[a], said[b]):
                near[a].add(b)
                near[b].add(a)
    while near:
        group, queue = set(), [next(iter(near))]
        while queue:
            if (row := queue.pop()) not in group:
                group.add(row)
                queue.extend(near[row])
        left = group - current
        for a, b in _pairs(said, left, group - left, near):
            keep, drop = (here[a], here[b]) if here[a].numbered else (here[b], here[a])
            keep.rows.extend(drop.rows)
            units.remove(drop)
        near = {row: others for row, others in near.items() if row not in group}


def _join_readings(units: list[_Unit], readings: Sequence[UnitReading]) -> None:
    """Join the rows of different answers that are one row of a page.

    Rows of one answer are never joined. Rows of two answers are one row only when both answers were given the whole
    page the row sits on and only one result is possible there.
    """
    for index, later in enumerate(readings):
        for page, whole in later.pages.items():
            earlier = {reading for reading in readings[:index] if reading.pages.get(page)}
            if whole and earlier:
                _join_page(units, page, earlier, later)


def _doubtful(units: list[_Unit]) -> dict[_Unit, Page]:
    """The units without a matching number that may be a second proposal for a row of a page read more than once."""
    doubtful: dict[_Unit, Page] = {}
    readings = {row.reading for unit in units for row in unit.rows if row.reading}
    given = Counter(page for reading in readings for page in reading.pages)
    for page in sorted(page for page, count in given.items() if count > 1):
        here = [unit for unit in units if any(page in row.cited for row in unit.rows)]
        said = {unit: unit.said(page) for unit in here}
        clear = {unit for unit in here if not unit.numbered and unit not in doubtful}
        for first, second in combinations(here, 2):
            if not clear:
                break
            if not first.readings(page).isdisjoint(second.readings(page)):
                continue  # One answer lists both, so they are two units.
            both = first.sits_on(page) and second.sits_on(page)
            if both or (first.sits_on(page) or second.sits_on(page)) and _agree(said[first], said[second]):
                # When they are two units, a third one that could be either is the one too many.
                third = {
                    unit for unit in clear if both and _agree(said[unit], said[first]) and _agree(said[unit], said[second])
                }
                found = clear & {first, second, *third}
                doubtful |= dict.fromkeys(found, page)
                clear -= found
    return doubtful


def _groups(records: list[UnitRecord], shares: Mapping[str, MeaFraction | None]) -> dict[str, list[_Unit]]:
    by_kind = defaultdict(list)
    units = []
    for record in sorted(records, key=lambda row: (row.model_dump_json(exclude={"evidence"}), row.model_dump_json())):
        row = _Row(record, shares[record.share])
        number = matching_number(record.number)
        if number is None:
            units.append(_Unit([row]))
        else:
            by_kind[number, record.usage_type].append(row)

    numbered = defaultdict(list)
    for (number, _), readings in sorted(by_kind.items()):
        parts = defaultdict(list)
        for row in readings:
            part = text_identity("building_part", row.record.building_part or "")
            parts["" if part == UNREADABLE_MARKER else part].append(row)
        # A missing part can only be assigned when there is at most one named part.
        groups = [parts[key] for key in sorted(parts)] if len(parts.keys() - {""}) > 1 else [readings]
        numbered[number].extend(_Unit(rows, numbered=True) for rows in groups)
    units.extend(unit for group in numbered.values() for unit in group)
    _join_readings(units, list(dict.fromkeys(record._reading for record in records if record._reading)))
    others = defaultdict(list)
    for unit in units:
        if not unit.numbered:
            names = {shown_number(row.record.number) for row in unit.rows} - {None}
            others[min(names, default=UNREADABLE_MARKER)].append(unit)
    for group in others.values():
        # By place, so that the order does not depend on the batches.
        group.sort(key=lambda unit: min((row.place or ("", 0), row.record.model_dump_json()) for row in unit.rows))
    return {**numbered, **others}


_DOUBLE_READING = (
    "Seite {page} wurde mehrfach gelesen, mit unterschiedlichen Angaben zu ihren Einheiten. Bitte prüfen Sie an der "
    "Fundstelle, ob diese Einheit doppelt vorgeschlagen ist, und lehnen Sie einen doppelten Vorschlag ab."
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
    number = matching_number if unit.numbered else shown_number
    for record in (row.record for row in unit.rows):
        for field in ("number", "usage_type", "location", "building_part"):
            text = getattr(record, field)
            if field == "number" and number(text) is None:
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

    # A completed text supersedes its partial spelling, retaining the sources of both.
    for field in ("location", "building_part"):
        texts = [key[1] for key in readings if key[0] == field]
        for part in texts:
            if UNREADABLE_MARKER not in part:
                continue
            complete = [text for text in texts if UNREADABLE_MARKER not in text and _within(field, part, text)]
            if len(complete) == 1:
                alternatives = readings[field, complete[0]]
                raw, value, _ = alternatives[0]
                alternatives.extend((raw, value, record) for _, _, record in readings.pop((field, part)))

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
            row.record.number for unit in units for row in unit.rows if normalize_unit_number(row.record.number) == number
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
