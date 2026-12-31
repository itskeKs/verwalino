"""Review decisions and the conditions that settle declaration blockers."""

from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cached_property

from pydantic import ValidationError

from app.core.unit_numbers import normalize_unit_number
from app.declarations.schemas import EvidencePayload, FactPayload, RulePayload, core_subject_prefix
from app.declarations.share_total import ShareFinding, ShareState, UnitShare, share_total
from app.declarations.validation import ValidationIssue, validate_allocation_formulas
from app.models.declaration_candidate import DeclarationCandidate, DeclarationCandidateIssue

TERMINAL = frozenset({"ACCEPTED", "CORRECTED", "REJECTED"})


@dataclass(frozen=True, slots=True)
class PropertyScale:
    confirmed: bool
    denominator: int | None
    confirmable: bool = True
    units: tuple[tuple[str, Decimal | None], ...] | None = None
    management_type: str | None = None

    @classmethod
    def from_property(cls, prop, units):
        confirmable = prop.mea_scale_status == "LEGACY_UNCONFIRMED"
        if confirmable and prop.management_type == "MIET":
            confirmable = any(unit.mea is not None for unit in units)
        return cls(
            prop.mea_scale_status == "CONFIRMED", prop.mea_denominator, confirmable,
            tuple((unit.number, unit.mea) for unit in units), prop.management_type,
        )


@dataclass(frozen=True, slots=True)
class Step:
    decisions: dict[uuid.UUID, tuple[str, object]]
    confirm: bool = False


@dataclass(frozen=True, slots=True)
class _Decision:
    id: uuid.UUID
    candidate_type: str
    operation: str
    subject_key: str
    field_key: str | None
    proposed_value_json: object
    previous_value_json: object
    review_status: str
    corrected_value_json: object


type Candidate = DeclarationCandidate | _Decision


@dataclass(frozen=True, slots=True)
class _EffectiveFact:
    candidate_id: uuid.UUID
    subject_key: str
    field: str
    value: object


@dataclass(frozen=True)
class _Entry:
    candidate: Candidate

    @cached_property
    def facts(self) -> tuple[_EffectiveFact, ...]:
        candidate = self.candidate
        if candidate.review_status == "REJECTED":
            return ()
        value = effective_value(candidate)
        if candidate.candidate_type in {"PROPERTY_FIELD", "UNIT_FIELD", "MEA_RESCALE"}:
            if candidate.field_key is not None:
                return (_EffectiveFact(candidate.id, candidate.subject_key, candidate.field_key, value),)
        elif candidate.candidate_type in {"UNIT_CREATE", "LEGAL_REFERENCE", "ASSIGNMENT"} and isinstance(value, dict):
            return tuple(
                _EffectiveFact(candidate.id, candidate.subject_key, field, field_value)
                for field, field_value in value.items() if isinstance(field, str)
            )
        return ()

    @cached_property
    def rule(self) -> RulePayload | None:
        return _rule_from_effective_value(self.candidate, effective_value(self.candidate))

    @cached_property
    def allocation(self) -> dict[str, ValidationIssue] | None:
        if self.rule is None:
            return None
        return {
            result.code: result
            for result in validate_allocation_formulas([self.rule])
            if result.severity == "BLOCKER"
        }


@dataclass(frozen=True)
class EffectiveGraph:
    """The deterministic review graph, except for explicit review-choice blockers."""

    mode: str
    scale: PropertyScale | None
    entries: dict[uuid.UUID, _Entry]
    _findings: dict[bool, ShareFinding | None] = field(default_factory=dict, init=False, repr=False, compare=False)

    @classmethod
    def from_candidates(
        cls, candidates: Sequence[DeclarationCandidate], *, mode: str, scale: PropertyScale | None
    ) -> "EffectiveGraph":
        return cls(mode, scale, {candidate.id: _Entry(candidate) for candidate in candidates})

    @cached_property
    def candidates_by_id(self) -> dict[uuid.UUID, Candidate]:
        return {key: entry.candidate for key, entry in self.entries.items()}

    @cached_property
    def facts(self) -> tuple[_EffectiveFact, ...]:
        return tuple(fact for entry in self.entries.values() for fact in entry.facts)

    def after(self, step: Step) -> "EffectiveGraph":
        """Share unchanged entries and their parsed values across hypothetical decisions."""
        entries = self.entries.copy()
        for key, (status, value) in step.decisions.items():
            row = entries[key].candidate
            entries[key] = _Entry(_Decision(
                key, row.candidate_type, row.operation, row.subject_key, row.field_key, row.proposed_value_json,
                row.previous_value_json, status, value if status == "CORRECTED" else None,
            ))
        scale = self.scale
        if step.confirm and scale:
            denominators = {denominator for _, (_, denominator) in _shares(EffectiveGraph(self.mode, scale, entries))}
            common = next(iter(denominators)) if len(denominators) == 1 else None
            scale = replace(scale, confirmed=True, denominator=scale.denominator or common or 1000)
        return EffectiveGraph(self.mode, scale, entries)

    @cached_property
    def rules(self) -> dict[uuid.UUID, RulePayload | None]:
        return {
            key: entry.rule for key, entry in self.entries.items()
            if entry.candidate.candidate_type == "RULE" and entry.candidate.review_status != "REJECTED"
        }

    @cached_property
    def allocation_issues(self) -> dict[uuid.UUID, dict[str, ValidationIssue] | None]:
        """Malformed historical rules cannot justify resolving an existing blocker."""
        return {key: self.entries[key].allocation for key in self.rules}

    def all_decided(self) -> bool:
        return all(candidate.review_status in TERMINAL for candidate in self.candidates_by_id.values())

    @cached_property
    def _shown_numbers(self) -> dict[str, str]:
        """The number each matched unit has at the property, by subject."""
        return {
            row.subject_key: number for row in self.candidates_by_id.values()
            if row.candidate_type == "UNIT_FIELD" and row.field_key == "number"
            and (number := _text_value(row.previous_value_json or row.proposed_value_json))
        }

    @property
    def _live_units(self) -> tuple[tuple[str, Decimal | None], ...] | None:
        return self.scale.units if self.mode == "EXISTING_PROPERTY" and self.scale else None

    @cached_property
    def _stored_shares(self) -> dict[str, list[Decimal | None]]:
        shares: dict[str, list[Decimal | None]] = {}
        for number, share in self._live_units or ():
            shares.setdefault(normalize_unit_number(number), []).append(share)
        return shares

    @cached_property
    def _share_writes(self) -> tuple[Candidate, ...]:
        """Active proposals that change a share, add a unit with a share or change the scale."""
        stored = self._stored_shares
        writes = []
        for row in self.candidates_by_id.values():
            if row.operation == "KEEP" or row.review_status == "REJECTED":
                continue
            value = effective_value(row)
            if _is_denominator(row):
                if self.mode == "EXISTING_PROPERTY" and (
                    not self.scale or not self.scale.confirmed
                    or _integer_value(value) != self.scale.denominator
                ):
                    writes.append(row)
            elif row.candidate_type == "UNIT_CREATE":
                if self.mode == "NEW_PROPERTY" or isinstance(value, dict) and "mea" in value:
                    writes.append(row)
            elif row.candidate_type == "UNIT_FIELD" and row.field_key == "mea":
                share = _mea_value(value)
                number = normalize_unit_number(self._shown_numbers.get(row.subject_key, ""))
                if number in stored:
                    if (
                        len(stored[number]) == 1 and share and self.scale.confirmed
                        and share == (stored[number][0], self.scale.denominator)
                    ):
                        continue
                elif share and share == _mea_value(row.previous_value_json):
                    continue
                writes.append(row)
        return tuple(writes)

    def mea_proposals(self) -> Iterator[Candidate]:
        return iter(self._share_writes)

    def touches_mea(self) -> bool:
        return bool(self._share_writes)

    @cached_property
    def _final_units(self) -> tuple[UnitShare, ...]:
        """Every unit after approval: stored units with their final share, then the new ones."""
        rows = list(self.candidates_by_id.values())
        proposals: dict[str, list[Candidate]] = {}
        for row in rows:
            if row.candidate_type == "UNIT_FIELD" and row.field_key == "mea":
                proposals.setdefault(row.subject_key, []).append(row)
        writes = {row.id for row in self._share_writes}
        units = []
        if self._live_units is not None:
            scale = self.scale.denominator if self.scale.confirmed else self._declared_denominator()
            matches: dict[str, list[Candidate]] = {}
            for subject in list(proposals):
                number = normalize_unit_number(self._shown_numbers.get(subject, ""))
                if number in self._stored_shares:
                    matches.setdefault(number, []).extend(proposals.pop(subject))
            for number, share in self._live_units:
                key = normalize_unit_number(number)
                active = [row for row in matches.get(key, ()) if row.id in writes]
                if active:
                    # A proposal that fits two stored units leaves the share of both open.
                    final = None
                    if len(self._stored_shares[key]) == 1:
                        final = _single_share(_mea_value(effective_value(row)) for row in active)
                    units.append(UnitShare(number, final, proposal_id=active[0].id))
                    continue
                valid = scale is not None and share is not None and 0 <= share <= scale and share == int(share)
                rejected = next((row.id for row in matches.get(key, ()) if row.review_status == "REJECTED"), None)
                units.append(UnitShare(
                    number, (int(share), scale) if valid and scale else None, stored=True, proposal_id=rejected,
                ))
        for row in rows:
            if row.candidate_type == "UNIT_CREATE" and row.review_status != "REJECTED":
                value = effective_value(row)
                value = value if isinstance(value, dict) else {}
                units.append(UnitShare(_text_value(value.get("number")), _mea_value(value.get("mea")), proposal_id=row.id))
        # Approval refuses a share for a unit the property does not have, so it is no unit here.
        for subject, group in proposals.items() if self._live_units is None else ():
            active = [row for row in group if row.operation != "KEEP" and row.review_status != "REJECTED"]
            if active:
                final = _single_share(_mea_value(effective_value(row)) for row in active)
            elif self.mode == "EXISTING_PROPERTY":
                # Without the property the rows are all that is known: a kept or rejected one leaves its share.
                final = _single_share(_mea_value(
                    row.proposed_value_json if row.operation == "KEEP" else row.previous_value_json
                ) for row in group)
            else:
                continue
            units.append(UnitShare(
                self._shown_numbers.get(subject), final, stored=not active, proposal_id=(active or group)[0].id,
            ))
        return tuple(units)

    def share_total(self, *, complete: bool = False) -> ShareFinding | None:
        new = self.mode == "NEW_PROPERTY"
        if complete in self._findings:
            return self._findings[complete]
        self._findings[complete] = share_total(ShareState(
            new=new, units=self._final_units, denominator=self._declared_denominator(),
            sev=self._management_type() == "SEV", complete=complete, changed=new or self.touches_mea(),
            units_read=self._units_read,
            read=self._units_read or any(map(_is_denominator, self.candidates_by_id.values())),
        ))
        return self._findings[complete]

    def denominator_proposals(self) -> Iterable[Candidate]:
        return (
            candidate for candidate in self.candidates_by_id.values()
            if _is_denominator(candidate) and candidate.operation != "KEEP"
            and candidate.review_status != "REJECTED"
        )

    def has_confirmation(self) -> bool:
        # A rescale changes an already confirmed denominator. Only a property
        # field can supply the original confirmation for a legacy property.
        return any(
            row.candidate_type == "PROPERTY_FIELD" and row.review_status in {"ACCEPTED", "CORRECTED"}
            for row in self.denominator_proposals()
        )

    def _issue_candidate(
        self, issue: DeclarationCandidateIssue
    ) -> Candidate | None:
        return self.candidates_by_id.get(issue.candidate_id) if issue.candidate_id else None

    def _fact_group_has_conflict(self, subject_key: str, field: str) -> bool:
        values = [
            fact.value for fact in self.facts
            if fact.subject_key == subject_key and fact.field == field
        ]
        if not values:
            return True
        if any(has_conflict(value) or _canonical_fact_value(subject_key, field, value) is None for value in values):
            return True
        canonical = {
            _canonical_fact_value(subject_key, field, value)
            for value in values
        }
        return len(canonical) != 1

    def _declared_denominator(self) -> int | None:
        values = [
            _integer_value(effective_value(row)) for row in self.denominator_proposals()
            if core_subject_prefix(row.subject_key) == "property"
        ]
        if not values and self.mode == "EXISTING_PROPERTY" and self.scale and self.scale.confirmed:
            return self.scale.denominator if self.scale.denominator and self.scale.denominator > 0 else None
        if not values and self.mode == "EXISTING_PROPERTY" and self.scale is None:
            # Without the live property, retain the scale that survives the decision.
            values = [
                _integer_value(row.proposed_value_json if row.operation == "KEEP" else row.previous_value_json)
                for row in self.candidates_by_id.values()
                if _is_denominator(row) and (
                    row.operation == "KEEP" or row.operation == "UPDATE" and row.review_status == "REJECTED"
                )
            ]
        if not values or any(value is None or value <= 0 for value in values):
            return None
        unique = set(values)
        return next(iter(unique)) if len(unique) == 1 else None

    def _management_type(self) -> str | None:
        rows = [
            row for row in self.candidates_by_id.values()
            if row.candidate_type == "PROPERTY_FIELD" and row.field_key == "management_type"
        ]
        values = {
            _text_value(effective_value(row)) for row in rows
            if row.operation != "KEEP" and row.review_status != "REJECTED"
        }
        if not values and self.scale:
            return self.scale.management_type
        if not values:
            # Review writes have no property access. A KEEP records the unchanged type.
            values = {_text_value(row.proposed_value_json) for row in rows if row.operation == "KEEP"}
        return next(iter(values)) if len(values) == 1 else None

    @cached_property
    def _units_read(self) -> bool:
        return any(
            row.candidate_type == "UNIT_CREATE" or row.candidate_type == "UNIT_FIELD" and row.field_key == "mea"
            for row in self.candidates_by_id.values()
        )

    def no_units_read(self) -> bool:
        return self.mode == "NEW_PROPERTY" and not self._units_read

    def _has_denominator(self, issue: DeclarationCandidateIssue) -> bool:
        return (self.mode == "EXISTING_PROPERTY" and not self.touches_mea()) or self._declared_denominator() is not None

    def _share_total_is_settled(self, issue: DeclarationCandidateIssue) -> bool:
        finding = self.share_total(complete=complete_mea_set(issue))
        # Without a denominator nothing is known about the sum, so no recorded sentence is settled.
        return finding is None or finding.code not in {issue.code, "MEA_DECLARED_DENOMINATOR_INVALID"}

    def _number_rows(self) -> Iterator[tuple[Candidate, str]]:
        active = {row.subject_key for row in self.candidates_by_id.values() if row.review_status != "REJECTED"}
        seen = set()
        for entry in self.entries.values():
            row = entry.candidate
            if row.subject_key not in active or core_subject_prefix(row.subject_key) != "unit":
                continue
            if row.candidate_type == "UNIT_FIELD" and row.field_key == "number":
                # Approval matches active subjects by their original number regardless of the decision.
                value = row.previous_value_json or row.proposed_value_json
            else:
                value = next((fact.value for fact in entry.facts if fact.field == "number"), None)
            number = _text_value(value)
            if number is not None and (row.subject_key, number) not in seen:
                seen.add((row.subject_key, number))
                yield row, number

    def _unit_numbers(self) -> list[str]:
        return [number for _, number in self._number_rows()]

    def _duplicate_rule_subject_is_resolved(
        self, issue: DeclarationCandidateIssue
    ) -> bool:
        candidate = self._issue_candidate(issue)
        if candidate is None or candidate.candidate_type != "RULE":
            return False
        colliding = [
            rule_candidate
            for rule_candidate in self.candidates_by_id.values()
            if rule_candidate.candidate_type == "RULE" and rule_candidate.subject_key == candidate.subject_key
        ]
        if len(colliding) < 2:
            return False
        if any(rule_candidate.review_status not in TERMINAL for rule_candidate in colliding):
            return False
        return sum(
            rule_candidate.review_status in {"ACCEPTED", "CORRECTED"}
            for rule_candidate in colliding
        ) <= 1


def effective_value(candidate: Candidate) -> object:
    if candidate.review_status == "CORRECTED" and candidate.corrected_value_json is not None:
        return candidate.corrected_value_json
    return candidate.proposed_value_json


def _stable_value_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _canonical_fact_value(subject_key: str, field: str, value: object) -> str | None:
    try:
        parsed = FactPayload(
            subject_key=subject_key,
            field=field,
            raw_value="review",
            normalized_value=value,
            confidence=1,
            evidence=[EvidencePayload(document_key="review", pdf_page=1, quote="review")],
        )
    except (ValidationError, ValueError, TypeError):
        return None
    return str(parsed.normalized_value.model_dump(mode="json"))


def _integer_value(value: object) -> int | None:
    if not isinstance(value, dict) or value.get("kind") != "INTEGER":
        return None
    raw = value.get("value")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else None


def _mea_value(value: object) -> tuple[int, int] | None:
    if not isinstance(value, dict) or value.get("kind") != "MEA":
        return None
    numerator, denominator = value.get("numerator"), value.get("denominator")
    if (
        isinstance(numerator, int) and not isinstance(numerator, bool) and numerator >= 0
        and isinstance(denominator, int) and not isinstance(denominator, bool) and denominator > 0
    ):
        return numerator, denominator
    return None


def _single_share(shares: Iterable[tuple[int, int] | None]) -> tuple[int, int] | None:
    distinct = set(shares)
    return distinct.pop() if len(distinct) == 1 else None


def _text_value(value: object) -> str | None:
    if not isinstance(value, dict) or value.get("kind") != "TEXT":
        return None
    raw = value.get("value")
    return raw if isinstance(raw, str) and raw.strip() else None


def _is_blank(value: object) -> bool:
    return value is None or isinstance(value, dict) and value.get("kind") == "TEXT" and _text_value(value) is None


def _rule_from_effective_value(
    candidate: Candidate, value: object
) -> RulePayload | None:
    if not isinstance(value, dict):
        return None
    try:
        return RulePayload.model_validate({
            **value,
            "subject_key": candidate.subject_key,
            "evidence": [EvidencePayload(document_key="review", pdf_page=1, quote="review")],
            "confidence": 1,
            "clarification_needed": value.get("clarification_needed", False),
        })
    except (ValidationError, ValueError, TypeError):
        return None


def has_conflict(value: object) -> bool:
    if isinstance(value, dict):
        return (isinstance(value.get("alternatives"), list) and len(value["alternatives"]) > 1) or any(has_conflict(item) for item in value.values())
    return isinstance(value, list) and any(has_conflict(item) for item in value)



def open_conflict_targets(targets: Iterable[str], candidates: Iterable[Candidate]) -> list[str]:
    """An absent target is still unresolved. Every variant of a known target needs a decision."""
    resolved = set()
    unresolved = set()
    for candidate in candidates:
        if candidate.candidate_type != "RULE":
            continue
        if candidate.review_status in {"REJECTED", "CORRECTED"}:
            resolved.add(candidate.subject_key)
        else:
            unresolved.add(candidate.subject_key)
    resolved -= unresolved
    return [target for target in targets if target not in resolved]


def _quote(graph, issue):
    candidate = graph._issue_candidate(issue)
    if issue.candidate_id is None:
        return graph.all_decided()
    return candidate is not None and candidate.review_status in TERMINAL


def _rejected(graph, issue):
    candidate = graph._issue_candidate(issue)
    return candidate is not None and candidate.review_status == "REJECTED"


def _known_targets(graph, issue):
    candidate = graph._issue_candidate(issue)
    if candidate is None:
        return False
    rule = graph.entries[candidate.id].rule
    if rule is None:
        return False
    subjects = {
        row.subject_key for row in graph.candidates_by_id.values() if row.review_status != "REJECTED"
    }
    return subjects.issuperset([
        *rule.scope.unit_subject_keys, *rule.supersedes_subject_keys, *rule.conflicts_with_subject_keys,
    ])


def _rule_conflict(graph, issue):
    candidate = graph._issue_candidate(issue)
    if candidate is None:
        return False
    rule = graph.entries[candidate.id].rule
    return rule is not None and (
        rule.proposed_status != "EFFECTIVE"
        or not open_conflict_targets(rule.conflicts_with_subject_keys, graph.candidates_by_id.values())
    )


def _assignment(graph, issue):
    candidate = graph._issue_candidate(issue)
    if candidate is None:
        return False
    value = effective_value(candidate)
    if not isinstance(value, dict):
        return False
    if "unit_subject_key" not in value:
        return True
    target = _text_value(value["unit_subject_key"])
    return any(
        row.subject_key == target and row.candidate_type in {"UNIT_CREATE", "UNIT_FIELD"}
        and row.review_status != "REJECTED"
        for row in graph.candidates_by_id.values()
    )


def _changed_number(graph, issue):
    candidate = graph._issue_candidate(issue)
    if candidate is None or candidate.review_status != "CORRECTED":
        return False
    old, new = candidate.proposed_value_json, candidate.corrected_value_json
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    before, after = _text_value(old.get("number")), _text_value(new.get("number"))
    return bool(before and after and normalize_unit_number(before) != normalize_unit_number(after))


def _scale(graph, issue):
    return bool(graph.scale and graph.scale.confirmed) or graph.has_confirmation() or not graph.touches_mea()


def _alternatives(graph, issue):
    candidate = graph._issue_candidate(issue)
    return candidate is not None and not has_conflict(effective_value(candidate))


def _fact_alternatives(graph, issue):
    candidate = graph._issue_candidate(issue)
    if candidate is None:
        return False
    if has_conflict(candidate.proposed_value_json):
        return candidate.review_status == "REJECTED" or _alternatives(graph, issue)
    # Older imports tied a fact conflict to the first proposal of the subject.
    fields = {fact.field for fact in graph.facts if fact.subject_key == candidate.subject_key}
    if not fields:
        return candidate.review_status == "REJECTED"
    return all(not graph._fact_group_has_conflict(candidate.subject_key, field) for field in fields)


def _mea_type(graph, issue):
    candidate = graph._issue_candidate(issue)
    if candidate is None:
        return False
    values = [
        fact.value for fact in graph.facts
        if fact.subject_key == candidate.subject_key and fact.field == "mea"
    ]
    if not values:
        return candidate.review_status == "REJECTED"
    return all(_mea_value(value) is not None for value in values)


def _allocation(graph, issue):
    entry = graph.entries.get(issue.candidate_id)
    if entry is None or entry.candidate.candidate_type != "RULE":
        return False
    current = entry.allocation
    return current is not None and issue.code not in current


def _unique_numbers(graph, issue):
    values = [normalize_unit_number(number) for number in graph._unit_numbers()]
    return len(values) == len(set(values))


def accept_refusal(candidate: Candidate) -> str | None:
    return "PROPOSAL_HAS_ALTERNATIVES" if has_conflict(candidate.proposed_value_json) else None


def _is_denominator(row: Candidate) -> bool:
    return row.candidate_type in {"PROPERTY_FIELD", "MEA_RESCALE"} and row.field_key == "mea_denominator"


def _number(value: int | Decimal) -> str:
    whole, _, fraction = format(value, ",f" if isinstance(value, Decimal) else ",d").partition(".")
    fraction = fraction.rstrip("0")
    return whole.replace(",", ".") + ("," + fraction if fraction else "")


def _share_values(graph, issue):
    finding = graph.share_total(complete=issue is not None and complete_mea_set(issue))
    return finding.values if finding else ""


def denominator_values(denominators: Iterable[int]) -> str:
    values = " und ".join(_number(value) for value in sorted(set(denominators)))
    return f"Nenner: {values}." if values else ""


def _duplicate_values(graph, issue):
    return duplicate_values(graph._unit_numbers())


def duplicate_values(numbers: Iterable[str]) -> str:
    spellings: dict[str, set[str]] = {}
    counts: Counter[str] = Counter()
    for number in numbers:
        key = normalize_unit_number(number)
        spellings.setdefault(key, set()).add(number)
        counts[key] += 1
    duplicates = [number for key in sorted(counts) if counts[key] > 1 for number in sorted(spellings[key])]
    return f"Mehrfach vorhanden: {', '.join(duplicates)}." if duplicates else ""


def _page_values(graph, issue):
    page = (issue.details_json or {}).get("pdf_page")
    return f"Betroffen ist Seite {page}." if isinstance(page, int) else ""


type Condition = Callable[[EffectiveGraph, DeclarationCandidateIssue], bool]
type Message = Callable[[EffectiveGraph, DeclarationCandidateIssue], str]
type Steps = Callable[[EffectiveGraph, DeclarationCandidateIssue], dict[str, list[Step]]]
type Say = Callable[[EffectiveGraph, DeclarationCandidateIssue, set[str]], str]

_OPEN = "Der Hinweis bleibt offen. Sie können Vorschläge erneut entscheiden oder korrigieren."
_ALL_DECIDED = "Der Hinweis entfällt, sobald alle Vorschläge entschieden sind."
_REJECT_RULE = "Bitte lehnen Sie die Regel ab."
_REJECT_PROPOSAL = "Bitte lehnen Sie den Vorschlag ab."


@dataclass(frozen=True, slots=True)
class Settlement:
    settled: Condition
    steps: Steps
    say: Say
    otherwise: str | Message = _OPEN
    values: Message | None = None
    prerequisite: Condition | None = None


def _can_confirm(graph: EffectiveGraph) -> bool:
    return bool(graph.mode == "EXISTING_PROPERTY" and graph.scale
                and not graph.scale.confirmed and graph.scale.confirmable)


def _changes(graph: EffectiveGraph, step: Step) -> Step | None:
    if step.confirm and not _can_confirm(graph):
        return None
    changes = {}
    for key, (status, value) in step.decisions.items():
        row = graph.candidates_by_id[key]
        if status == row.review_status and (status != "CORRECTED" or value == row.corrected_value_json):
            continue
        if status == "ACCEPTED" and accept_refusal(row):
            return None
        if status == "CORRECTED" and (value is None or has_conflict(value)):
            return None
        changes[key] = (status, value)
    return Step(changes, step.confirm) if changes or step.confirm else None


def settlement_hint(graph: EffectiveGraph, issue: DeclarationCandidateIssue) -> str:
    settlement = LIVE_SETTLEMENTS[issue.code]
    if settlement.prerequisite and not settlement.prerequisite(graph, issue):
        settlement = SETTLEMENTS["MEA_DECLARED_DENOMINATOR_INVALID"]
    surviving = set()
    for kind, steps in settlement.steps(graph, issue).items():
        for step in steps:
            changes = _changes(graph, step)
            if changes and settlement.settled(graph.after(changes), issue):
                if kind == "decide":
                    return settlement.say(graph, issue, {kind})
                surviving.add(kind)
                break
    if surviving:
        return settlement.say(graph, issue, surviving)
    return settlement.otherwise(graph, issue) if callable(settlement.otherwise) else settlement.otherwise


def _or_rejected(check: Condition) -> Condition:
    return lambda graph, issue: _rejected(graph, issue) or check(graph, issue)


def _collapse(value):
    if isinstance(value, dict):
        if isinstance(value.get("alternatives"), list) and value["alternatives"]:
            return _collapse(value["alternatives"][0])
        return {key: _collapse(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_collapse(item) for item in value]
    return value


def _correct(row, value):
    return Step({row.id: ("CORRECTED", value)})


def _reject(rows):
    return Step({row.id: ("REJECTED", None) for row in rows})


def _take(row):
    if accept_refusal(row):
        return ("CORRECTED", _collapse(row.proposed_value_json))
    return ("ACCEPTED", None)


def _decide_all(graph, issue):
    return {"decide": [Step({
        row.id: _take(row) for row in graph.candidates_by_id.values() if row.review_status not in TERMINAL
    })]}


def _quote_steps(graph, issue):
    if issue.candidate_id is None:
        return _decide_all(graph, issue)
    if row := graph._issue_candidate(issue):
        return {
            "accept": [Step({row.id: ("ACCEPTED", None)})],
            "correct": [_correct(row, _collapse(row.proposed_value_json))],
            "reject": [_reject([row])],
        }
    return {}


def _reject_only(graph, issue):
    row = graph._issue_candidate(issue)
    return {"reject": [_reject([row])]} if row else {}


def _rule_steps(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None:
        return {}
    steps = {"reject": [_reject([row])]}
    value = _collapse(effective_value(row))
    if not isinstance(value, dict):
        return steps
    if issue.code == "UNKNOWN_RULE_RELATION_TARGET":
        if isinstance(value.get("scope"), dict):
            value["scope"]["unit_subject_keys"] = []
        value["supersedes_subject_keys"] = []
    elif rule := graph.entries[row.id].rule:
        targets = set(rule.conflicts_with_subject_keys)
        steps["opposite"] = [_reject([
            other for other in graph.candidates_by_id.values()
            if other.candidate_type == "RULE" and other.subject_key in targets
            and other.review_status not in {"CORRECTED", "REJECTED"}
        ])]
    value["conflicts_with_subject_keys"] = []
    steps["correct"] = [_correct(row, value)]
    return steps


def _assignment_steps(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None:
        return {}
    steps = {"reject": [_reject([row])]}
    value = _collapse(effective_value(row))
    if isinstance(value, dict):
        for other in graph.candidates_by_id.values():
            if other.candidate_type in {"UNIT_CREATE", "UNIT_FIELD"} and other.review_status != "REJECTED":
                steps["correct"] = [_correct(row, {**value, "unit_subject_key": {"kind": "TEXT", "value": other.subject_key}})]
                break
    return steps


def _free_numbers(graph):
    used = {normalize_unit_number(number) for number in graph._unit_numbers()}
    index = 1
    while True:
        number = str(index)
        if normalize_unit_number(number) not in used:
            yield {"kind": "TEXT", "value": number}
        index += 1


def _ambiguous_steps(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None:
        return {}
    steps = {"reject": [_reject([row])]}
    value = _collapse(effective_value(row))
    if isinstance(value, dict) and _text_value(value.get("number")):
        steps["correct"] = [_correct(row, {**value, "number": next(_free_numbers(graph))})]
    return steps


def _field_value(row, field, value):
    if row.candidate_type == "UNIT_CREATE":
        current = _collapse(effective_value(row))
        return {**(current if isinstance(current, dict) else {}), field: value}
    return value


def _alternatives_steps(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None:
        return {}
    if issue.code == "CONFLICTING_ALTERNATIVES" or has_conflict(row.proposed_value_json):
        return {"correct": [_correct(row, _collapse(row.proposed_value_json))], "reject": [_reject([row])]}
    groups = {}
    for fact in graph.facts:
        if fact.subject_key == row.subject_key:
            groups.setdefault(fact.field, []).append(fact)
    corrections = {}
    surplus = set()
    for field, facts in groups.items():
        if not graph._fact_group_has_conflict(row.subject_key, field):
            continue
        value = _collapse(facts[0].value)
        for fact in facts:
            candidate = graph.candidates_by_id[fact.candidate_id]
            if fact != facts[0] or has_conflict(fact.value):
                surplus.add(candidate.id)
            if fact.value != value:
                corrections[candidate.id] = ("CORRECTED", _field_value(candidate, field, value))
    return {
        "other": [Step(corrections)],
        "reject": [_reject([graph.candidates_by_id[key] for key in surplus]), _reject([row])],
    }


def _share(numerator, denominator):
    return {"kind": "MEA", "numerator": numerator, "denominator": denominator}


def _mea_type_steps(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None:
        return {}
    invalid = [
        graph.candidates_by_id[fact.candidate_id] for fact in graph.facts
        if fact.subject_key == row.subject_key and fact.field == "mea" and _mea_value(fact.value) is None
    ]
    if not invalid:
        invalid = [row] if row.candidate_type == "UNIT_CREATE" or row.field_key == "mea" else []
    share = _share(0, graph._declared_denominator() or 1000)
    kind = "correct" if any(other.id == row.id for other in invalid) else "other"
    return {
        kind: [Step({other.id: ("CORRECTED", _field_value(other, "mea", share)) for other in invalid})],
        "reject": [_reject(invalid or [row])],
    }


def _allocation_steps(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None:
        return {}
    steps = {"reject": [_reject([row])]}
    rule = graph.entries[row.id].rule
    if rule is None or rule.effect.allocation_formula is None:
        return steps
    value = rule.model_dump(mode="json", exclude={"subject_key", "confidence", "evidence"})
    parts = value["effect"]["allocation_formula"]["parts"]
    for part in parts:
        part["share"] = {"kind": "FRACTION", "numerator": 1, "denominator": len(parts)}
    steps["correct"] = [_correct(row, value)]
    return steps


def _duplicate_number_steps(graph, issue):
    retained = {}
    surplus = []
    for row, number in graph._number_rows():
        key = normalize_unit_number(number)
        if key not in retained:
            retained[key] = row
        elif row.candidate_type != "UNIT_CREATE" and retained[key].candidate_type == "UNIT_CREATE":
            # Keep the stored unit and renumber the new one even when it came first.
            surplus.append(retained[key])
            retained[key] = row
        else:
            surplus.append(row)
    subjects = {row.subject_key for row in surplus}
    steps = {"reject": [_reject(
        row for row in graph.candidates_by_id.values()
        if row.subject_key in subjects and row.review_status != "REJECTED"
    )]}
    if all(row.candidate_type == "UNIT_CREATE" for row in surplus):
        numbers = _free_numbers(graph)
        steps["correct"] = [Step({
            row.id: ("CORRECTED", _field_value(row, "number", next(numbers))) for row in surplus
        })]
    return steps


def _duplicate_number_say(graph, issue, steps):
    if "correct" not in steps:
        return "Bitte lehnen Sie alle Vorschläge der überzähligen Einheit ab."
    return "Bitte korrigieren Sie die doppelten Nummern oder lehnen Sie die überzähligen Vorschläge ab."


def _colliding_rules(graph, issue):
    row = graph._issue_candidate(issue)
    if row is None or row.candidate_type != "RULE":
        return []
    return [
        other for other in graph.candidates_by_id.values()
        if other.candidate_type == "RULE" and other.subject_key == row.subject_key
        and other.review_status != "REJECTED"
    ]


def _duplicate_rule_steps(graph, issue):
    rows = _colliding_rules(graph, issue)
    if not rows:
        return {}
    # Any one variant can stand for keeping one. Prefer a decision already made.
    kept = next((row for row in rows if row.review_status in TERMINAL), None)
    chosen = kept or rows[0]
    others = _reject(row for row in rows if row.id != chosen.id).decisions
    steps = {"reject": [_reject(rows)]}
    if kept:
        steps["keep"] = [Step(others)]
    else:
        steps["correct"] = [Step({**others, chosen.id: ("CORRECTED", _collapse(chosen.proposed_value_json))})]
        if all(accept_refusal(row) is None for row in rows):
            steps["accept"] = [Step({**others, chosen.id: ("ACCEPTED", None)})]
    return steps


def _denominator_steps(graph, issue):
    active = list(graph.denominator_proposals())
    missing = graph.scale and graph.scale.units is not None and issue.code != "MEA_CANONICAL_SCALE_UNCONFIRMED"
    if not active and _can_confirm(graph) and not missing:
        return {"confirm": [Step({}, confirm=True)]}
    rows = active or [row for row in graph.candidates_by_id.values() if _is_denominator(row) and row.operation != "KEEP"]
    if not rows:
        if _can_confirm(graph):
            return {"confirm": [Step({}, confirm=True)], "reject_shares": [_reject(graph.mea_proposals())]}
        if graph.mode == "NEW_PROPERTY":
            return {}
        return {"reject_shares": [_reject(graph.mea_proposals())]}
    steps = {"accept": [], "correct": []}
    if missing and graph._declared_denominator() is None:
        steps["reject_all"] = [_reject(graph.mea_proposals())]
    if active:
        steps["reject"] = [_reject(active)]
        steps["reject_confirm"] = [Step(_reject(active).decisions, confirm=True)]
    # Keeping one valid denominator and dropping its competitors is a single decision set.
    for row in rows:
        decisions = _reject(other for other in active if other.id != row.id).decisions
        if (value := _integer_value(row.proposed_value_json)) and value > 0:
            steps["accept"].append(Step({**decisions, row.id: ("ACCEPTED", None)}))
        steps["correct"].append(Step({**decisions, row.id: ("CORRECTED", {"kind": "INTEGER", "value": 1000})}))
        if len(active) > 1:
            break
    return steps


def _shares(graph):
    for fact in graph.facts:
        row = graph.candidates_by_id[fact.candidate_id]
        if row.operation != "KEEP" and fact.field == "mea" and (share := _mea_value(fact.value)):
            yield row, share
    # Approval leaves these shares in place even after a correction or rejection.
    for row in graph.candidates_by_id.values():
        if row.operation == "KEEP" and row.candidate_type == "UNIT_FIELD" and row.field_key == "mea":
            if share := _mea_value(row.proposed_value_json):
                yield row, share


def _rejected_shares(graph, *kinds):
    return [
        row for row in graph.candidates_by_id.values()
        if row.operation != "KEEP" and row.review_status == "REJECTED" and row.candidate_type in kinds
        and (row.candidate_type == "UNIT_CREATE" or row.field_key == "mea")
    ]


def _mixed_steps(graph, issue):
    declared = graph._declared_denominator()
    if any(unit.stored and unit.share and unit.share[1] != declared for unit in graph._final_units):
        # Stored units stay on the old scale: only their own proposals or the old scale settle this.
        steps = {"reject_all": [_reject(graph.mea_proposals())]}
        if rejected := _rejected_shares(graph, "UNIT_FIELD"):
            steps["restore"] = [Step({row.id: _take(row) for row in rejected})]
        return steps
    shares = list(_shares(graph))
    deviating = [
        (row, numerator) for row, (numerator, denominator) in shares
        if denominator != declared and row.operation != "KEEP"
    ]
    steps = {
        "correct": [Step({
            row.id: ("CORRECTED", _field_value(row, "mea", _share(numerator, declared)))
            for row, numerator in deviating
        })],
        "reject": [_reject(row for row, _ in deviating)],
    }
    denominators = {denominator for _, (_, denominator) in shares}
    if len(denominators) == 1:
        steps["denominator"] = [Step({
            row.id: ("CORRECTED", {"kind": "INTEGER", "value": next(iter(denominators))})
            for row in graph.denominator_proposals()
        })]
    return steps


def _missing_share_steps(graph, issue):
    return {"reject_all": [_reject(graph.mea_proposals())]}


def _total_steps(graph, issue):
    denominator = graph._declared_denominator()
    if denominator is None:
        return {}
    units = graph._final_units
    total = sum(unit.share[0] for unit in units if unit.share)
    available = denominator - sum(unit.share[0] for unit in units if unit.share and unit.stored)
    writes = {row.id for row in graph.mea_proposals()}
    rows = [
        row for row in graph.candidates_by_id.values()
        if row.candidate_type == "UNIT_CREATE" and row.review_status != "REJECTED"
        or row.id in writes and not _is_denominator(row)
    ]

    def shared_out(rows):
        return Step({
            row.id: ("CORRECTED", _field_value(row, "mea", _share(max(available, 0) if index == 0 else 0, denominator)))
            for index, row in enumerate(rows)
        })

    steps = {"correct": [shared_out(rows)]}
    if graph._live_units is not None:
        steps["reject_all"] = [_reject(graph.mea_proposals())]
    # Removing less than the excess cannot clear even a partial total.
    steps["reject"] = [
        _reject([row]) for row in rows
        if not (share := _mea_value(_share_of(row))) or 0 < total - denominator <= share[0]
    ]
    if total < denominator and (rejected := _rejected_shares(graph, "UNIT_CREATE", "UNIT_FIELD")):
        steps["restore"] = [Step({row.id: _take(row)}) for row in rejected]
        if len(rejected) > 1:
            steps["restore_all"] = [Step({row.id: _take(row) for row in rejected})]
        if not rows:
            steps["restore_correct"] = [shared_out(rejected)]
    return steps


def _share_of(row):
    value = effective_value(row)
    return value.get("mea") if row.candidate_type == "UNIT_CREATE" and isinstance(value, dict) else value


def _quote_say(graph, issue, kinds):
    if issue.candidate_id is None:
        return _ALL_DECIDED
    if "accept" not in kinds:
        return "Bitte vergleichen Sie die Werte mit der Seite. " + _ALTERNATIVES_HINT
    return "Bitte vergleichen Sie den Wert mit der Seite und akzeptieren, korrigieren oder lehnen Sie ihn ab."


def _assignment_say(graph, issue, kinds):
    if "correct" not in kinds:
        return "Bitte lehnen Sie die Zuordnung ab."
    value = effective_value(graph._issue_candidate(issue))
    target = _text_value(value.get("unit_subject_key"))
    if target:
        number = re.sub(r"#\d+$", "", target.removeprefix("unit:"))
        matches = [n for n in graph._unit_numbers() if normalize_unit_number(n) == normalize_unit_number(number)]
        if len(matches) > 1:
            return (f"Die Zuordnung nennt die Einheit „{number}“, die es in diesem Import mehrfach gibt. "
                    "Bitte geben Sie den Einheiten unterschiedliche Nummern oder lehnen Sie die Zuordnung ab.")
    return "Bitte korrigieren Sie die Zuordnung auf eine Einheit dieses Imports oder lehnen Sie sie ab."


def _conflict_say(graph, issue, kinds):
    if "correct" not in kinds:
        if "opposite" in kinds:
            return "Bitte lehnen Sie diese oder die widersprechende Regel ab."
        return _REJECT_RULE
    if "opposite" in kinds:
        return ("Bitte lehnen Sie diese oder die widersprechende Regel ab, oder korrigieren Sie diese Regel "
                "so, dass der Widerspruch entfällt.")
    return "Bitte korrigieren Sie diese Regel so, dass der Widerspruch entfällt, oder lehnen Sie sie ab."


def _alternatives_say(graph, issue, kinds):
    if "other" in kinds:
        suffix = " oder lehnen Sie sie ab" if "reject" in kinds else ""
        return "Bitte korrigieren Sie die Vorschläge mit abweichenden Fassungen auf einen Wert" + suffix + "."
    return _ALTERNATIVES_HINT if "correct" in kinds else _REJECT_PROPOSAL


def _mea_type_say(graph, issue, kinds):
    if "other" in kinds:
        suffix = " oder lehnen Sie ihn ab" if "reject" in kinds else ""
        return "Bitte korrigieren Sie den Vorschlag „Miteigentumsanteil“ dieser Einheit auf Zähler und Nenner" + suffix + "."
    if "correct" not in kinds:
        return _REJECT_PROPOSAL
    return "Bitte korrigieren Sie den Miteigentumsanteil auf Zähler und Nenner oder lehnen Sie den Vorschlag ab."


def _duplicate_rule_say(graph, issue, kinds):
    rows = _colliding_rules(graph, issue)
    kept = sum(row.review_status in {"ACCEPTED", "CORRECTED"} for row in rows)
    if kept > 1:
        return "Bitte behalten Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab."
    if kept == 1:
        return "Bitte lehnen Sie die übrigen dieser Regeln ab."
    if "accept" not in kinds:
        return "Bitte korrigieren Sie höchstens eine dieser Regeln auf eine gültige Fassung und lehnen Sie die anderen ab."
    return "Bitte akzeptieren oder korrigieren Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab."


_NEW_PROPERTY = "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden."
_CONFIRM = "bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“"


def _denominator_otherwise(graph, issue):
    return _NEW_PROPERTY + " " + _OPEN if graph.mode == "NEW_PROPERTY" else _OPEN


def _denominator_title(row):
    return "Neue MEA-Skala" if row.candidate_type == "MEA_RESCALE" else "MEA-Nenner"


def _denominator_say(graph, issue, kinds):
    active = list(graph.denominator_proposals())
    if len(active) > 1:
        return "Bitte behalten Sie einen Vorschlag für den MEA-Nenner, korrigieren Sie ihn bei Bedarf und lehnen Sie die übrigen Vorschläge ab."
    if "confirm" in kinds:
        if "reject_shares" in kinds:
            return "Das Objekt hat keinen bestätigten MEA-Nenner. Bitte " + _CONFIRM + " oder lehnen Sie alle Vorschläge mit einem Miteigentumsanteil ab."
        return "Bitte " + _CONFIRM + "."
    if "reject_shares" in kinds:
        return "Das Objekt hat keinen bestätigten MEA-Nenner. Bitte lehnen Sie alle Vorschläge mit einem Miteigentumsanteil ab."
    row = active[0] if active else next(
        row for row in graph.candidates_by_id.values() if _is_denominator(row) and row.operation != "KEEP"
    )
    title = _denominator_title(row)
    proposal = f"den {'abgelehnten ' if not active else ''}Vorschlag „{title}“"
    prefix = _NEW_PROPERTY + " " if not active and graph.mode == "NEW_PROPERTY" else ""
    if "accept" in kinds and "correct" in kinds:
        message = f"Bitte akzeptieren oder korrigieren Sie {proposal}"
    elif "accept" in kinds:
        message = f"Bitte akzeptieren Sie {proposal}"
    elif "correct" in kinds:
        message = f"Bitte korrigieren Sie {proposal} auf einen gültigen Nenner"
    elif "reject_confirm" in kinds:
        return f"Bitte lehnen Sie {proposal} ab und " + _CONFIRM + "."
    else:
        return f"Bitte lehnen Sie {proposal} ab."
    if "reject_confirm" in kinds:
        message += ", oder lehnen Sie ihn ab und " + _CONFIRM
    elif "reject" in kinds:
        message += " oder lehnen Sie ihn ab"
    if "reject_all" in kinds:
        message += " oder lehnen Sie alle Änderungen an Anteilen und Skala ab"
    return prefix + message + "."


_REJECT_SHARES = "lehnen Sie alle Änderungen an Anteilen und Skala ab"


def _mixed_say(graph, issue, kinds):
    if "reject_all" in kinds:
        restore = "nehmen Sie die abgelehnten Anteile wieder auf oder " if "restore" in kinds else ""
        return f"Bitte {restore}{_REJECT_SHARES}."
    declared = _number(graph._declared_denominator())
    if "denominator" in kinds:
        common = _number(next(denominator for _, (_, denominator) in _shares(graph)))
        suffix = f" oder die Anteile auf den Nenner {declared}" if "correct" in kinds else ""
        titles = {_denominator_title(row) for row in graph.denominator_proposals()}
        proposals = f"den Vorschlag „{titles.pop()}“" if len(titles) == 1 else (
            "die Vorschläge „MEA-Nenner“ und „Neue MEA-Skala“"
        )
        return f"Bitte korrigieren Sie {proposals} auf {common}{suffix}."
    if "correct" not in kinds:
        return "Bitte lehnen Sie die abweichenden Vorschläge ab."
    suffix = " oder lehnen Sie diese Vorschläge ab" if "reject" in kinds else ""
    return f"Bitte korrigieren Sie die abweichenden Anteile auf den Nenner {declared}{suffix}."


def _missing_share_say(graph, issue, kinds):
    if issue.candidate_id is not None:
        return ""  # The sentence already names the proposal to take back.
    # The property only takes a share on a confirmed scale, and a changed scale needs every share anew.
    if graph.scale.confirmed and graph._declared_denominator() == graph.scale.denominator:
        return f"Bitte ergänzen Sie die Anteile beim Objekt oder {_REJECT_SHARES}."
    return f"Bitte {_REJECT_SHARES}."


def _total_otherwise(graph, issue):
    if graph.no_units_read():
        return "Bitte legen Sie unter „Objekte“ das Objekt und anschließend die Einheiten manuell an."
    return _OPEN


def _total_say(graph, issue, kinds):
    actions = []
    shares = list(_shares(graph))
    editable = [row for row, _ in shares if row.operation != "KEEP"]
    if kinds == {"correct", "reject"} and len(editable) == 1 and len(shares) > 1:
        value = effective_value(editable[0])
        if editable[0].candidate_type == "UNIT_CREATE" and isinstance(value, dict) and (number := _text_value(value.get("number"))):
            return f"Bitte korrigieren Sie den Anteil für Einheit {number} oder lehnen Sie diesen Vorschlag ab."
    if "correct" in kinds:
        actions.append("korrigieren Sie falsch gelesene oder fehlende Anteile")
    if "reject" in kinds:
        actions.append("lehnen Sie einen überzähligen Vorschlag ab")
    elif "reject_all" in kinds:
        actions.append(_REJECT_SHARES)
    if "restore" in kinds or "restore_all" in kinds:
        units = "eine abgelehnte Einheit" if "restore" in kinds else "die abgelehnten Einheiten"
        actions.append(f"nehmen Sie {units} wieder auf")
    elif "restore_correct" in kinds:
        actions.append("nehmen Sie abgelehnte Einheiten mit korrigierten Anteilen wieder auf")
    return "Bitte " + " oder ".join(actions) + "."


def _correction_or_rejection(both, reject):
    return lambda graph, issue, kinds: both if "correct" in kinds else reject


_ALTERNATIVES_HINT = "Bitte speichern Sie die richtige Fassung als Korrektur oder lehnen Sie den Vorschlag ab."


SETTLEMENTS: dict[str, Settlement] = {
    "EVIDENCE_QUOTE_NOT_FOUND": Settlement(_quote, _quote_steps, _quote_say, values=_page_values),
    "EVIDENCE_PAGE_OUT_OF_RANGE": Settlement(
        _rejected, _reject_only,
        lambda graph, issue, steps: "Bitte lehnen Sie den Vorschlag ab. Ohne gültige Fundstelle kann er nicht übernommen werden.",
        values=_page_values,
    ),
    "UNKNOWN_RULE_RELATION_TARGET": Settlement(
        _or_rejected(_known_targets), _rule_steps,
        _correction_or_rejection("Bitte korrigieren Sie die Regel auf vorhandene Ziele oder lehnen Sie sie ab.", _REJECT_RULE),
    ),
    "EFFECTIVE_RULE_CONFLICT_UNRESOLVED": Settlement(_or_rejected(_rule_conflict), _rule_steps, _conflict_say),
    "ASSIGNMENT_UNIT_REFERENCE_INVALID": Settlement(
        _or_rejected(_assignment), _assignment_steps,
        _assignment_say,
    ),
    "AMBIGUOUS_UNIT_MATCH": Settlement(
        _or_rejected(_changed_number), _ambiguous_steps,
        _correction_or_rejection(
            "Bitte korrigieren Sie die Nummer auf eine freie Nummer oder lehnen Sie den Vorschlag ab.", _REJECT_PROPOSAL,
        ),
    ),
    "MEA_CANONICAL_SCALE_UNCONFIRMED": Settlement(_scale, _denominator_steps, _denominator_say, _denominator_otherwise),
    "VISION_RENDER_UNAVAILABLE": Settlement(
        lambda graph, issue: graph.all_decided(), _decide_all, lambda graph, issue, steps: _ALL_DECIDED,
    ),
    "CONFLICTING_ALTERNATIVES": Settlement(_or_rejected(_alternatives), _alternatives_steps, _alternatives_say),
    "CONFLICTING_FACT_ALTERNATIVES": Settlement(_fact_alternatives, _alternatives_steps, _alternatives_say),
    "MEA_VALUE_TYPE_INVALID": Settlement(_mea_type, _mea_type_steps, _mea_type_say),
    "ALLOCATION_TOTAL_INVALID": Settlement(
        _or_rejected(_allocation), _allocation_steps,
        _correction_or_rejection(
            "Bitte korrigieren Sie die Anteile, sodass sie zusammen 100 Prozent ergeben, oder lehnen Sie die Regel ab.",
            _REJECT_RULE,
        ),
    ),
    "ALLOCATION_SHARE_TYPE_INVALID": Settlement(
        _or_rejected(_allocation), _allocation_steps,
        _correction_or_rejection(
            "Bitte korrigieren Sie den Anteil auf einen Bruch oder einen Prozentwert oder lehnen Sie die Regel ab.",
            _REJECT_RULE,
        ),
    ),
    "DUPLICATE_UNIT_NUMBER": Settlement(
        _unique_numbers, _duplicate_number_steps, _duplicate_number_say,
        values=_duplicate_values,
    ),
    "MIXED_MEA_DENOMINATOR": Settlement(
        EffectiveGraph._share_total_is_settled, _mixed_steps, _mixed_say, values=_share_values,
        prerequisite=lambda graph, issue: graph._declared_denominator() is not None,
    ),
    "MEA_TOTAL_INVALID": Settlement(
        EffectiveGraph._share_total_is_settled, _total_steps, _total_say, _total_otherwise, _share_values,
        prerequisite=lambda graph, issue: graph._declared_denominator() is not None or graph.no_units_read(),
    ),
    "MEA_DECLARED_DENOMINATOR_INVALID": Settlement(
        EffectiveGraph._has_denominator, _denominator_steps, _denominator_say, otherwise=_denominator_otherwise,
    ),
    "DUPLICATE_RULE_SUBJECT": Settlement(
        EffectiveGraph._duplicate_rule_subject_is_resolved, _duplicate_rule_steps, _duplicate_rule_say,
    ),
}


# The database review commands manage exactly SETTLEMENTS. A share missing at the property is never stored as an issue.
LIVE_SETTLEMENTS: dict[str, Settlement] = {
    **SETTLEMENTS,
    "INVALID_MEA": Settlement(EffectiveGraph._share_total_is_settled, _missing_share_steps, _missing_share_say),
}

SHARE_TOTAL_CODES = frozenset({
    "MEA_DECLARED_DENOMINATOR_INVALID", "MIXED_MEA_DENOMINATOR", "INVALID_MEA", "MEA_TOTAL_INVALID",
    "MEA_TOTAL_STATUS_UNKNOWN",
})


def complete_mea_set(issue: DeclarationCandidateIssue) -> bool:
    """Only an old import of an existing property still records a complete reading."""
    status = issue.details_json.get("mea_set_status") if isinstance(issue.details_json, dict) else None
    return status == "COMPLETE"


_UNIT_PARTS = {"number": "die Nummer", "usage_type": "die Nutzungsart", "mea": "der Miteigentumsanteil"}


def _incomplete_units(
    graph: EffectiveGraph, unread_shares: frozenset[uuid.UUID | None],
) -> Iterator[DeclarationCandidateIssue]:
    """One line per proposed unit that approval cannot create yet, naming what it lacks. Derived, never stored."""
    for entry in graph.entries.values():
        candidate = entry.candidate
        if (candidate.candidate_type, candidate.operation) != ("UNIT_CREATE", "CREATE") or candidate.review_status == "REJECTED":
            continue
        values = {fact.field: fact.value for fact in entry.facts}
        missing = [
            name for field, name in _UNIT_PARTS.items()
            if _is_blank(values.get(field)) and not (field == "mea" and candidate.id in unread_shares)  # Its own notice names the share.
        ]
        if missing:
            one = len(missing) == 1
            yield DeclarationCandidateIssue(
                id=f"preview-approval:INCOMPLETE_UNIT:{candidate.id}", code="INCOMPLETE_UNIT", severity="BLOCKER",
                message=f"Es {'fehlt' if one else 'fehlen'} {' und '.join(filter(None, (', '.join(missing[:-1]), missing[-1])))}. "
                        f"Bitte ergänzen Sie die {'Angabe' if one else 'Angaben'} als Korrektur oder lehnen Sie den Vorschlag ab.",
                candidate_id=candidate.id, resolution_status="OPEN",
            )


def unit_heading(candidate: Candidate) -> str:
    """The heading of the proposal for a new unit, as the review page shows it."""
    value = effective_value(candidate)
    values = value if isinstance(value, dict) else {}
    location = _text_value(values.get("location"))
    return f"Einheit {_text_value(values.get('number')) or 'ohne lesbare Nummer'}" + (f" · {location}" if location else "")


def open_issues(
    issues: Iterable[DeclarationCandidateIssue], graph: EffectiveGraph,
) -> list[DeclarationCandidateIssue]:
    """Evaluate the current graph without changing the audit record. Preview and approval read this list."""
    result = []
    recorded = []
    for issue in issues:
        if issue.code in SHARE_TOTAL_CODES:
            recorded.append(issue)  # The stored sentence is a record of the import, never an input.
            continue
        settlement = SETTLEMENTS.get(issue.code) if issue.severity == "BLOCKER" else None
        if settlement is not None:
            if not settlement.settled(graph, issue):
                result.append(issue)
        elif issue.resolution_status == "OPEN":
            result.append(issue)
    unread_shares = frozenset(issue.candidate_id for issue in result if issue.code == "MEA_VALUE_TYPE_INVALID")
    complete = any(map(complete_mea_set, recorded))
    finding = graph.share_total(complete=complete)
    if finding is not None:
        result.append(DeclarationCandidateIssue(
            id=recorded[0].id if recorded else f"preview-approval:{finding.code}",
            code=finding.code, severity=finding.severity, message=finding.message, candidate_id=finding.candidate_id,
            resolution_status="OPEN", details_json={"mea_set_status": "COMPLETE" if complete else "UNKNOWN"},
        ))
    return [*result, *_incomplete_units(graph, unread_shares)]


def blocker_message(issue: DeclarationCandidateIssue, graph: EffectiveGraph) -> str:
    """The sentence, its figures and the step that leads on."""
    settlement = LIVE_SETTLEMENTS.get(issue.code)
    if settlement is None or issue.candidate_id is not None and issue.code not in {
        *SHARE_TOTAL_CODES, "MEA_CANONICAL_SCALE_UNCONFIRMED",
    }:
        return issue.message
    values = settlement.values(graph, issue) if settlement.values else None
    return " ".join(filter(None, (issue.message, values, settlement_hint(graph, issue))))
