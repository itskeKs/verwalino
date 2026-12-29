"""Review decisions and the conditions that settle declaration blockers."""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property

from pydantic import ValidationError

from app.core.unit_numbers import normalize_unit_number
from app.declarations.schemas import EvidencePayload, FactPayload, RulePayload, core_subject_prefix
from app.declarations.validation import ValidationIssue, validate_allocation_formulas, validate_mea_totals
from app.models.declaration_candidate import DeclarationCandidate, DeclarationCandidateIssue

TERMINAL = frozenset({"ACCEPTED", "CORRECTED", "REJECTED"})


@dataclass(frozen=True, slots=True)
class PropertyScale:
    confirmed: bool
    denominator: int | None


@dataclass(frozen=True, slots=True)
class _EffectiveFact:
    candidate_id: uuid.UUID
    subject_key: str
    field: str
    value: object


@dataclass(frozen=True)
class EffectiveGraph:
    """The deterministic review graph, except for explicit review-choice blockers."""

    mode: str
    scale: PropertyScale | None
    candidates_by_id: dict[uuid.UUID, DeclarationCandidate]
    facts: tuple[_EffectiveFact, ...]
    rules: tuple[tuple[DeclarationCandidate, object], ...]

    @classmethod
    def from_candidates(
        cls, candidates: Sequence[DeclarationCandidate], *, mode: str, scale: PropertyScale | None
    ) -> "EffectiveGraph":
        facts: list[_EffectiveFact] = []
        rules: list[tuple[DeclarationCandidate, object]] = []
        by_id = {candidate.id: candidate for candidate in candidates}
        for candidate in candidates:
            if candidate.review_status == "REJECTED":
                continue
            value = effective_value(candidate)
            if candidate.candidate_type in {"PROPERTY_FIELD", "UNIT_FIELD", "MEA_RESCALE"}:
                if candidate.field_key is not None:
                    facts.append(_EffectiveFact(candidate.id, candidate.subject_key, candidate.field_key, value))
            elif candidate.candidate_type in {"UNIT_CREATE", "LEGAL_REFERENCE", "ASSIGNMENT"}:
                if isinstance(value, dict):
                    facts.extend(
                        _EffectiveFact(candidate.id, candidate.subject_key, field, field_value)
                        for field, field_value in value.items()
                        if isinstance(field, str)
                    )
            elif candidate.candidate_type == "RULE":
                rules.append((candidate, value))
        return cls(mode, scale, by_id, tuple(facts), tuple(rules))

    @cached_property
    def allocation_issues(self) -> dict[uuid.UUID, dict[str, ValidationIssue] | None]:
        """Return every current deterministic allocation blocker per rule.

        ``None`` means the historical payload is malformed and therefore cannot
        justify resolving an existing blocker.
        """
        values: dict[uuid.UUID, dict[str, ValidationIssue] | None] = {}
        for candidate, value in self.rules:
            rule = _rule_from_effective_value(candidate, value)
            if rule is None:
                values[candidate.id] = None
                continue
            values[candidate.id] = {
                result.code: result
                for result in validate_allocation_formulas([rule])
                if result.severity == "BLOCKER"
            }
        return values

    def all_decided(self) -> bool:
        return all(candidate.review_status in TERMINAL for candidate in self.candidates_by_id.values())

    def mea_proposals(self) -> Iterator[DeclarationCandidate]:
        return (
            candidate for candidate in self.candidates_by_id.values()
            if candidate.review_status != "REJECTED"
            and (candidate.candidate_type in {"MEA_RESCALE", "UNIT_CREATE"}
                 or (candidate.candidate_type == "UNIT_FIELD" and candidate.field_key == "mea"))
        )

    def touches_mea(self) -> bool:
        return any(self.mea_proposals())

    def denominator_proposals(self) -> Iterable[DeclarationCandidate]:
        return (
            candidate for candidate in self.candidates_by_id.values()
            if candidate.candidate_type == "PROPERTY_FIELD"
            and candidate.field_key == "mea_denominator"
            and candidate.review_status != "REJECTED"
        )

    def has_confirmation(self) -> bool:
        return any(candidate.review_status in {"ACCEPTED", "CORRECTED"} for candidate in self.denominator_proposals())

    def _issue_candidate(
        self, issue: DeclarationCandidateIssue
    ) -> DeclarationCandidate | None:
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
            _integer_value(fact.value)
            for fact in self.facts
            if core_subject_prefix(fact.subject_key) == "property" and fact.field == "mea_denominator"
        ]
        if not values and self.mode == "EXISTING_PROPERTY" and self.scale and self.scale.confirmed:
            return self.scale.denominator if self.scale.denominator and self.scale.denominator > 0 else None
        if not values or any(value is None or value <= 0 for value in values):
            return None
        unique = set(values)
        return next(iter(unique)) if len(unique) == 1 else None

    def _mea_values(self) -> list[tuple[int, int]]:
        values: list[tuple[int, int]] = []
        seen: set[tuple[str, str, str]] = set()
        for fact in self.facts:
            if fact.field != "mea":
                continue
            parsed = _mea_value(fact.value)
            if parsed is None:
                continue
            key = (fact.subject_key, fact.field, _stable_value_json(fact.value))
            if key in seen:
                continue
            seen.add(key)
            values.append(parsed)
        return values

    def _has_denominator(self, issue: DeclarationCandidateIssue) -> bool:
        return (self.mode == "EXISTING_PROPERTY" and not self.touches_mea()) or self._declared_denominator() is not None

    def _mea_validator_has_no_blocker(self, issue: DeclarationCandidateIssue) -> bool:
        if self.mode == "EXISTING_PROPERTY" and not self.touches_mea():
            return True
        details = issue.details_json
        if not isinstance(details, dict):
            return False
        mea_set_status = details.get("mea_set_status")
        if mea_set_status not in {"COMPLETE", "PARTIAL", "UNKNOWN"}:
            return False
        if self.mode == "EXISTING_PROPERTY" and self.all_decided():
            # The approval plan includes untouched units in the final total.
            mea_set_status = "PARTIAL"
        denominator = self._declared_denominator()
        if denominator is None:
            return False
        results = validate_mea_totals(
            [
                (f"effective:{index}", numerator, denominator)
                for index, (numerator, denominator) in enumerate(self._mea_values())
            ],
            denominator,
            mea_set_status,
        )
        return not any(result.code == issue.code for result in results)

    def _unit_numbers(self) -> list[str]:
        values: list[str] = []
        seen: set[tuple[str, str, str]] = set()
        for fact in self.facts:
            if core_subject_prefix(fact.subject_key) != "unit" or fact.field != "number":
                continue
            parsed = _text_value(fact.value)
            if parsed is None:
                continue
            key = (fact.subject_key, fact.field, _stable_value_json(fact.value))
            if key in seen:
                continue
            seen.add(key)
            values.append(parsed)
        return values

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


def effective_value(candidate: DeclarationCandidate) -> object:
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


def _text_value(value: object) -> str | None:
    if not isinstance(value, dict) or value.get("kind") != "TEXT":
        return None
    raw = value.get("value")
    return raw if isinstance(raw, str) and raw.strip() else None


def _rule_from_effective_value(
    candidate: DeclarationCandidate, value: object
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



def open_conflict_targets(targets: Iterable[str], candidates: Iterable[DeclarationCandidate]) -> list[str]:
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
    rule = _rule_from_effective_value(candidate, effective_value(candidate))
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
    rule = _rule_from_effective_value(candidate, effective_value(candidate))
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
    current = graph.allocation_issues.get(issue.candidate_id)
    return current is not None and issue.code not in current


def _unique_numbers(graph, issue):
    values = [normalize_unit_number(number) for number in graph._unit_numbers()]
    return len(values) == len(set(values))


def _has_alternatives(graph, issue):
    candidate = graph._issue_candidate(issue)
    return candidate is not None and has_conflict(candidate.proposed_value_json)


def _quote_hint(graph, issue):
    if _has_alternatives(graph, issue):
        return "Bitte vergleichen Sie die Werte mit der Seite. " + _ALTERNATIVES_HINT
    return "Bitte vergleichen Sie den Wert mit der Seite und akzeptieren, korrigieren oder lehnen Sie ihn ab."


def _duplicate_rule_hint(graph, issue):
    target = graph._issue_candidate(issue)
    if _has_alternatives(graph, issue) or (target and any(
        candidate.subject_key == target.subject_key and candidate.review_status != "REJECTED"
        and has_conflict(candidate.proposed_value_json) for candidate, _ in graph.rules
    )):
        return "Bitte korrigieren Sie höchstens eine dieser Regeln auf eine gültige Fassung und lehnen Sie die anderen ab."
    return "Bitte akzeptieren oder korrigieren Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab."


def _scale_hint(graph, issue):
    proposals = list(graph.denominator_proposals())
    if any(has_conflict(candidate.proposed_value_json) for candidate in proposals):
        return _denominator_hint(graph, issue)
    if _has_alternatives(graph, issue):
        return _ALTERNATIVES_HINT
    if proposals:
        return "Bitte akzeptieren Sie den Vorschlag „MEA-Nenner“ oder bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“."
    return "Bitte bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“."


def _denominator_hint(graph, issue):
    proposals = list(graph.denominator_proposals())
    if len(proposals) > 1:
        return "Bitte behalten Sie einen Vorschlag für den MEA-Nenner, korrigieren Sie ihn bei Bedarf und lehnen Sie die übrigen Vorschläge ab."
    if proposals and has_conflict(proposals[0].proposed_value_json):
        return "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf einen gültigen Nenner oder lehnen Sie ihn ab."
    if proposals:
        return "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“."
    if graph.mode == "EXISTING_PROPERTY":
        return _scale_hint(graph, issue)
    return "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden."


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _total_values(graph, issue):
    denominator = graph._declared_denominator()
    if not denominator:
        return ""
    total = sum(numerator for numerator, _ in graph._mea_values())
    return total_values(total, denominator)


def total_values(total: int, denominator: int) -> str:
    return f"Die Anteile ergeben {_number(total)} von {_number(denominator)}."


def _denominator_values(graph, issue):
    denominators = {denominator for _, denominator in graph._mea_values()}
    if declared := graph._declared_denominator():
        denominators.add(declared)
    return denominator_values(denominators)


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


@dataclass(frozen=True, slots=True)
class Settlement:
    settled: Condition
    hint: str | Message
    values: Message | None = None


def _or_rejected(check: Condition) -> Condition:
    return lambda graph, issue: _rejected(graph, issue) or check(graph, issue)


_ALTERNATIVES_HINT = "Bitte speichern Sie die richtige Fassung als Korrektur oder lehnen Sie den Vorschlag ab."

SETTLEMENTS: dict[str, Settlement] = {
    "EVIDENCE_QUOTE_NOT_FOUND": Settlement(
        _quote, _quote_hint,
        _page_values,
    ),
    "EVIDENCE_PAGE_OUT_OF_RANGE": Settlement(
        _rejected, "Bitte lehnen Sie den Vorschlag ab. Ohne gültige Fundstelle kann er nicht übernommen werden.",
        _page_values,
    ),
    "UNKNOWN_RULE_RELATION_TARGET": Settlement(
        _or_rejected(_known_targets), "Bitte korrigieren Sie die Regel auf vorhandene Ziele oder lehnen Sie sie ab.",
    ),
    "EFFECTIVE_RULE_CONFLICT_UNRESOLVED": Settlement(
        _or_rejected(_rule_conflict),
        "Bitte lehnen Sie eine der beiden Regeln ab oder korrigieren Sie sie so, dass der Widerspruch entfällt.",
    ),
    "ASSIGNMENT_UNIT_REFERENCE_INVALID": Settlement(
        _or_rejected(_assignment),
        "Bitte korrigieren Sie die Zuordnung auf eine Einheit dieses Imports oder lehnen Sie sie ab.",
    ),
    "AMBIGUOUS_UNIT_MATCH": Settlement(
        _or_rejected(_changed_number),
        "Bitte korrigieren Sie die Nummer auf eine freie Nummer oder lehnen Sie den Vorschlag ab.",
    ),
    "MEA_CANONICAL_SCALE_UNCONFIRMED": Settlement(_scale, _scale_hint),
    "VISION_RENDER_UNAVAILABLE": Settlement(
        lambda graph, issue: graph.all_decided(), "Der Hinweis entfällt, sobald alle Vorschläge entschieden sind.",
    ),
    "CONFLICTING_ALTERNATIVES": Settlement(_or_rejected(_alternatives), _ALTERNATIVES_HINT),
    "CONFLICTING_FACT_ALTERNATIVES": Settlement(_fact_alternatives, _ALTERNATIVES_HINT),
    "MEA_VALUE_TYPE_INVALID": Settlement(
        _mea_type,
        "Bitte korrigieren Sie den Miteigentumsanteil auf Zähler und Nenner oder lehnen Sie den Vorschlag ab.",
    ),
    "ALLOCATION_TOTAL_INVALID": Settlement(
        _or_rejected(_allocation),
        "Bitte korrigieren Sie die Anteile, sodass sie zusammen 100 Prozent ergeben, oder lehnen Sie die Regel ab.",
    ),
    "ALLOCATION_SHARE_TYPE_INVALID": Settlement(
        _or_rejected(_allocation),
        "Bitte korrigieren Sie den Anteil auf einen Bruch oder einen Prozentwert oder lehnen Sie die Regel ab.",
    ),
    "DUPLICATE_UNIT_NUMBER": Settlement(
        _unique_numbers, "Bitte korrigieren Sie eine der Nummern oder lehnen Sie einen der Vorschläge ab.",
        _duplicate_values,
    ),
    "MIXED_MEA_DENOMINATOR": Settlement(
        EffectiveGraph._mea_validator_has_no_blocker,
        "Bitte korrigieren Sie die Anteile auf denselben Nenner oder lehnen Sie die abweichenden Vorschläge ab.",
        _denominator_values,
    ),
    "MEA_TOTAL_INVALID": Settlement(
        EffectiveGraph._mea_validator_has_no_blocker,
        "Bitte prüfen Sie die Anteile und die abgelehnten Einheiten.", _total_values,
    ),
    "MEA_DECLARED_DENOMINATOR_INVALID": Settlement(
        EffectiveGraph._has_denominator, _denominator_hint,
    ),
    "DUPLICATE_RULE_SUBJECT": Settlement(
        EffectiveGraph._duplicate_rule_subject_is_resolved, _duplicate_rule_hint,
    ),
}


def open_issues(issues: Iterable[DeclarationCandidateIssue], graph: EffectiveGraph) -> list[DeclarationCandidateIssue]:
    """Evaluate the current graph without changing the audit record."""
    result = []
    for issue in issues:
        settlement = SETTLEMENTS.get(issue.code) if issue.severity == "BLOCKER" else None
        if settlement is not None:
            if not settlement.settled(graph, issue):
                result.append(issue)
        elif issue.resolution_status == "OPEN":
            result.append(issue)
    return result
