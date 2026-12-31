"""Merge unit readings before projecting them into the review's fixed core facts.

A row with a number that names one unit is matched on that number. Every other row is identified by the page it was
read on: `docs/operations/declaration-imports.md`, "Units and shares".
"""

import functools
import operator
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import combinations, permutations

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


@dataclass(eq=False)
class _Unit:
    rows: list[_Row]
    numbered: bool = False

    def readings(self, page: Page | None = None) -> set[UnitReading]:
        return {row.reading for row in self.rows if page is None or page in row.cited}

    def sits_on(self, page: Page) -> bool:
        return any(row.place == page for row in self.rows)

    def listed_by(self, page: Page) -> frozenset[UnitReading]:
        """The answers with a row of the unit on this page."""
        return frozenset(row.reading for row in self.rows if row.place == page)

    def unnumbered(self, page: Page) -> list[_Row]:
        """The rows on this page that belong to the unit for another reason than their number."""
        return [row for row in self.rows if row.place == page and row.number is None]

    def said(self, page: Page | None = None) -> Said:
        said: dict[str, frozenset] = defaultdict(frozenset)
        for row in self.rows:
            if page is None or page in row.cited:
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


def _join_next(units: list[_Unit], page: Page, earlier: set[UnitReading], later: UnitReading) -> None:
    said = [unit.said(page) for unit in units]
    near: dict[int, set[int]] = defaultdict(set)
    # A numbered unit can also cite this page as a heading in a different request.
    # Only readings that actually placed a row here can supply a partner.
    listed = [unit.listed_by(page) for unit in units]
    previous = [i for i, seen in enumerate(listed) if seen & earlier and later not in units[i].readings(page)]
    current = {i for i, seen in enumerate(listed) if later in seen}
    for a in previous:
        for b in current:
            if units[a].apart_from(units[b], page) and _agree(said[a], said[b]):
                near[a].add(b)
                near[b].add(a)
    dropped = set()
    while near:
        group, queue = set(), [next(iter(near))]
        while queue:
            if (row := queue.pop()) not in group:
                group.add(row)
                queue.extend(near[row])
        left = group - current
        for a, b in _pairs(said, left, group - left, near):
            keep, drop = (a, b) if units[a].numbered else (b, a)
            units[keep].rows.extend(units[drop].rows)
            dropped.add(drop)
        near = {row: others for row, others in near.items() if row not in group}
    units[:] = [unit for i, unit in enumerate(units) if i not in dropped]


def _in_order(here: list[_Unit], page: Page, readings: Sequence[UnitReading]) -> list[tuple[int, ...]]:
    """Join the answers one after the other. A result is the units that became one, the one they are added to first."""
    index = {row: i for i, unit in enumerate(here) for row in unit.rows}
    joined = [_Unit([*unit.rows], unit.numbered) for unit in here]
    for position, later in enumerate(readings):
        _join_next(joined, page, set(readings[:position]), later)
    return [tuple(dict.fromkeys(index[row] for row in unit.rows)) for unit in joined]


def _in_every_order(here: list[_Unit], results: list[list[tuple[int, ...]]]) -> tuple[list[list[int]], set[int]]:
    """The rows that are one unit in every result, and the members of the units that some result joins further."""
    members = sorted(i for block in results[0] for i in block)
    # Equal rows of one answer can stand for each other. A unit that every result contains gets the same ones each time.
    first: dict[object, int] = {}
    kind: dict[int, int] = {}
    for i in members:
        row = here[i].rows[0]
        same = i if here[i].numbered else (row.reading, row.cited, frozenset(row.said.items()))
        kind[i] = first.setdefault(same, i)
    named = [Counter(tuple(sorted(kind[i] for i in block)) for block in result) for result in results]
    shared = functools.reduce(operator.and_, named)
    orders = []
    for names in named:
        free = defaultdict(list)
        for i in reversed(members):
            free[kind[i]].append(i)
        order = [*sorted(shared.elements()), *sorted((names - shared).elements())]
        blocks = [{free[key].pop() for key in name} for name in order]
        orders.append({i: block for block in blocks for i in block})
    common = {i: set.intersection(*(blocks[i] for blocks in orders)) for i in members}
    return (
        [sorted(block, key=lambda i: (not here[i].numbered, i)) for i, block in common.items() if i == min(block)],
        {i for i, block in common.items() if any(blocks[i] != block for blocks in orders)},
    )


def _join_page(units: list[_Unit], page: Page, readings: Sequence[UnitReading]) -> set[_Unit]:
    """Join the rows of the answers that held the whole page, and return the units these answers do not settle.

    The result stands when the units say the same in every order of the answers. Otherwise only the rows that are one
    unit in every order are joined. A page lies in at most two core requests and one recheck, so there are six orders.
    """
    here = [unit for unit in units if unit.sits_on(page)]
    if all(unit.numbered for unit in here):
        return set()
    orders = [{i: block for block in _in_order(here, page, order) for i in block} for order in permutations(readings)]

    def states(block: tuple[int, ...]) -> frozenset:
        said = _Unit([row for i in block for row in here[i].rows]).said()
        return frozenset(
            (field, value) for field, values in said.items() for value in values
            if not any(value != other and _within(field, value, other) for other in values)
        )

    unsettled: set[_Unit] = set()
    dropped: set[_Unit] = set()
    rest = set(range(len(here)))
    while rest:
        # Everything that some order joins, directly or through another row.
        group, queue = set(), [min(rest)]
        while queue:
            if (i := queue.pop()) not in group:
                group.add(i)
                queue.extend(other for blocks in orders for other in blocks[i])
        rest -= group
        results = [list(dict.fromkeys(blocks[i] for i in sorted(group))) for blocks in orders]
        found: Iterable[Sequence[int]] = results[0]
        if any(Counter(map(states, result)) != Counter(map(states, results[0])) for result in results[1:]):
            found, differ = _in_every_order(here, results)
            unsettled |= {here[i] for i in differ}
        for keep, *others in found:
            for other in others:
                here[keep].rows.extend(here[other].rows)
                dropped.add(here[other])
    units[:] = [unit for unit in units if unit not in dropped]
    return unsettled - dropped


def _join_readings(units: list[_Unit], readings: Sequence[UnitReading]) -> dict[_Unit, Page]:
    """Join the rows of different answers that are one row of a page, and name the page of what they do not settle.

    Rows of one answer are never joined. Rows of two answers are one row only when both answers were given the whole
    page the row sits on and only one result is possible there.
    """
    unsettled: dict[_Unit, Page] = {}
    for page in sorted({page for reading in readings for page in reading.pages}):
        given = [reading for reading in readings if reading.pages.get(page)]
        if len(given) > 1:
            for unit in _join_page(units, page, given):
                unsettled.setdefault(unit, page)
    return unsettled


def _doubtful(units: list[_Unit], unsettled: Mapping[_Unit, Page]) -> dict[_Unit, Page]:
    """The units that may be a second proposal for a row of a page read more than once."""
    doubtful = dict(unsettled)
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
            if first.sits_on(page) and second.sits_on(page):
                # When they are two units, a third one that could be either is the one too many.
                found = {unit for unit in clear if _agree(said[unit], said[first]) and _agree(said[unit], said[second])}
            elif (first.sits_on(page) or second.sits_on(page)) and _agree(said[first], said[second]):
                found = clear & {first, second}
            else:
                continue
            doubtful |= dict.fromkeys(found, page)
            clear -= found

        # When one answer lists every unit of the page, none is too many. Otherwise the units that no answer lists
        # together are in doubt: two of them, or three when every answer lists only two of these.
        listed = {unit: unit.listed_by(page) for unit in here if unit.sits_on(page)}
        together: set[frozenset] = set()
        for seen in listed.values():
            together |= {seen, *(seen & other for other in together)}
        apart = {unit for unit, seen in listed.items() if any(other and seen.isdisjoint(other) for other in together)}
        if apart and given[page] > 2:
            # Some answer missed a row, so a joined row can also be a unit that its own answer does not list.
            apart |= {unit for unit in listed for row in unit.unnumbered(page) if any(
                row.reading not in seen and _agree(row.said, said[other])
                for other, seen in listed.items() if other is not unit
            )}
        # A unit that is matched on its number alone is no second proposal. When only such units are in doubt, the
        # others of the page carry the notice.
        matched = {unit for unit in listed if unit.unnumbered(page)}
        if apart and not apart & matched and page not in {doubtful.get(unit) for unit in here}:
            apart = matched
        for unit in apart & matched:
            doubtful.setdefault(unit, page)
    return doubtful


def _in_fixed_order(records: list[UnitRecord]) -> tuple[list[UnitRecord], list[UnitReading]]:
    """The records and their answers by content, so that nothing depends on the order the answers came in."""
    rows = sorted(
        (record.model_dump_json(exclude={"evidence"}), record.model_dump_json(), i) for i, record in enumerate(records)
    )
    answers = defaultdict(list)
    for _, content, i in rows:
        if reading := records[i]._reading:
            answers[reading].append(content)
    readings = sorted(answers, key=lambda reading: (-len(reading.pages), list(reading.pages), answers[reading]))
    rank = {reading: i for i, reading in enumerate(readings)}
    rows.sort(key=lambda row: (*row[:2], rank.get(records[row[2]]._reading, -1)))
    return [records[i] for *_, i in rows], readings


def _groups(
    records: list[UnitRecord], shares: Mapping[str, MeaFraction | None]
) -> tuple[dict[str, list[_Unit]], dict[_Unit, Page]]:
    by_kind = defaultdict(list)
    units = []
    records, readings = _in_fixed_order(records)
    for record in records:
        row = _Row(record, shares[record.share])
        if row.number is None:
            units.append(_Unit([row]))
        else:
            by_kind[row.number, record.usage_type].append(row)

    numbered = defaultdict(list)
    for (number, _), rows in sorted(by_kind.items()):
        parts = defaultdict(list)
        for row in rows:
            part = text_identity("building_part", row.record.building_part or "")
            parts["" if part == UNREADABLE_MARKER else part].append(row)
        # A missing part can only be assigned when there is at most one named part.
        groups = [parts[key] for key in sorted(parts)] if len(parts.keys() - {""}) > 1 else [rows]
        numbered[number].extend(_Unit(group, numbered=True) for group in groups)
    units.extend(unit for group in numbered.values() for unit in group)
    unsettled = _join_readings(units, readings)
    others = defaultdict(list)
    for unit in units:
        if not unit.numbered:
            names = {shown_number(row.record.number) for row in unit.rows} - {None}
            others[min(names, default=UNREADABLE_MARKER)].append(unit)
    for group in others.values():
        # By place, so that the order does not depend on the batches.
        group.sort(key=lambda unit: min((row.place or ("", 0), row.record.model_dump_json()) for row in unit.rows))
    return {**numbered, **others}, unsettled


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

    groups, unsettled = _groups(records, shares)
    doubtful = _doubtful([unit for units in groups.values() for unit in units], unsettled)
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
