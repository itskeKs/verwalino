"""Merge unit readings before projecting them into the review's fixed core facts."""

import re
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from app.core.unit_numbers import normalize_unit_number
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


def text_identity(field: str, value: str) -> str:
    if field == "number":
        return normalize_unit_number(value)
    normalized = normalize_evidence_text(value)
    if field in {"location", "building_part"}:
        return re.sub(r"(?<=\w) *, *(?=\w)", " ", normalized)
    return normalized


def _unreadable_groups(records: list[UnitRecord], shares: dict[str, MeaFraction | None]) -> list[list[UnitRecord]]:
    # Never merge two unreadable rows within one answer, even identical rows.
    # Across answers match the kth occurrence of the same normalized fields
    # (ignoring citations and confidence), keeping the maximum multiplicity.
    # Readable numbers still group by number, kind and unambiguous building part.
    counts = defaultdict(int)
    groups = defaultdict(list)
    for record in records:
        share = shares[record.share]
        fraction = Fraction(share.numerator, share.denominator) if share else normalize_evidence_text(record.share)
        texts = tuple(
            "" if value == UNREADABLE_MARKER else value
            for value in (text_identity("location", record.location or ""),
                          text_identity("building_part", record.building_part or ""))
        )
        areas = tuple((Decimal(area.value), area.unit) if area else None for area in (record.area, record.heated_area))
        key = (record.usage_type, fraction, texts, areas)
        counts[record._answer, key] += 1
        groups[key, counts[record._answer, key]].append(record)
    return [groups[key] for key in sorted(groups, key=repr)]


def _groups(records: list[UnitRecord], shares: dict[str, MeaFraction | None]) -> dict[str, list[list[UnitRecord]]]:
    by_kind = defaultdict(list)
    unreadable = []
    distinct = {}
    for record in records:
        if normalize_unit_number(record.number) == UNREADABLE_MARKER:
            unreadable.append(record)
        else:
            distinct[record.model_dump_json()] = record
    for identity in sorted(distinct):
        record = distinct[identity]
        by_kind[normalize_unit_number(record.number), record.usage_type].append(record)

    groups = defaultdict(list)
    if unreadable:
        groups[UNREADABLE_MARKER] = _unreadable_groups(unreadable, shares)
    for (number, _), readings in sorted(by_kind.items()):
        parts = defaultdict(list)
        for record in readings:
            part = text_identity("building_part", record.building_part or "")
            parts["" if part == UNREADABLE_MARKER else part].append(record)
        # A missing part can only be assigned when there is at most one named part.
        if len(parts.keys() - {""}) > 1:
            groups_for_kind = [parts[key] for key in sorted(parts)]
        else:
            groups_for_kind = [readings]
        groups[number].extend(groups_for_kind)
    return groups


def _share_notice(printed: str) -> str:
    if normalize_evidence_text(printed) == UNREADABLE_MARKER:
        return "Der Miteigentumsanteil der Einheit ist im Dokument nicht lesbar."
    return f"Der Miteigentumsanteil der Einheit konnte nicht übernommen werden. Im Dokument steht „{printed[:80]}“."


def _facts(
    subject: str,
    records: list[UnitRecord],
    shares: dict[str, MeaFraction | None],
    notices: dict[str, str],
) -> list[FactPayload]:
    readings = defaultdict(list)
    invalid_shares = []
    for record in records:
        for field in ("number", "usage_type", "location", "building_part"):
            text = getattr(record, field)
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
        notices[subject] = _share_notice(min(invalid_shares))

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
) -> tuple[list[FactPayload], int | None, dict[str, str]]:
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
    facts = []
    notices = {}
    for number, units in sorted(groups.items()):
        printed = min(record.number for group in units for record in group)
        suffix = 0
        for group in units:
            subject = f"unit:{printed}"
            if len(units) > 1:
                suffix += 1
                while f"{number}#{suffix}" in groups:
                    suffix += 1
                subject += f"#{suffix}"
            facts.extend(_facts(subject, group, shares, notices))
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
