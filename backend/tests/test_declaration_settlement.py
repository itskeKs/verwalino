"""Decisions that settle each blocker in a declaration review."""

import ast
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.declaration_candidate import DeclarationCandidate, DeclarationCandidateIssue
from app.declarations.settlement import EffectiveGraph, PropertyScale, LIVE_SETTLEMENTS, SETTLEMENTS, Step, open_issues, settlement_hint

pytestmark = pytest.mark.no_db


def proposal(kind, subject, value, *, field=None, status="ACCEPTED"):
    return DeclarationCandidate(
        id=uuid.uuid4(), candidate_type=kind, subject_key=subject, field_key=field,
        proposed_value_json=value, review_status=status,
    )


def issue(code, candidate=None):
    return DeclarationCandidateIssue(
        code=code, candidate_id=candidate.id if candidate else None,
        severity="BLOCKER", resolution_status="OPEN", details_json={"mea_set_status": "COMPLETE"},
    )


def text(value):
    return {"kind": "TEXT", "value": value}


def unit(number="1", numerator=1000, denominator=1000):
    return proposal("UNIT_CREATE", f"unit:{uuid.uuid4()}", {
        "number": text(number), "usage_type": text("WOHNUNG"),
        "mea": {"kind": "MEA", "numerator": numerator, "denominator": denominator},
    })


def scale():
    return proposal("PROPERTY_FIELD", "property", {"kind": "INTEGER", "value": 1000}, field="mea_denominator")


def rule(subject="rule:one", **values):
    return proposal("RULE", subject, {
        "title": "Kosten", "topic": "Kosten", "summary": "Kosten", "scope": {}, "effect": {}, **values,
    })


def settled(blocker, *candidates, mode="NEW_PROPERTY", scale=None):
    graph = EffectiveGraph.from_candidates(candidates, mode=mode, scale=scale)
    return SETTLEMENTS[blocker.code].settled(graph, blocker)


@pytest.mark.parametrize(("code", "status", "expected"), [
    ("EVIDENCE_QUOTE_NOT_FOUND", "ACCEPTED", True),
    ("EVIDENCE_QUOTE_NOT_FOUND", "CORRECTED", True),
    ("EVIDENCE_QUOTE_NOT_FOUND", "REJECTED", True),
    ("EVIDENCE_QUOTE_NOT_FOUND", "PENDING", False),
    ("EVIDENCE_PAGE_OUT_OF_RANGE", "REJECTED", True),
    ("EVIDENCE_PAGE_OUT_OF_RANGE", "ACCEPTED", False),
    ("EVIDENCE_PAGE_OUT_OF_RANGE", "CORRECTED", False),
])
def test_evidence_depends_on_the_decision_for_the_cited_proposal(code, status, expected):
    candidate = unit()
    candidate.review_status = status
    assert settled(issue(code, candidate), candidate) is expected


@pytest.mark.parametrize("code", ["VISION_RENDER_UNAVAILABLE", "EVIDENCE_QUOTE_NOT_FOUND"])
def test_unattached_notice_waits_for_all_decisions(code):
    candidate = unit()
    blocker = issue(code)
    assert settled(blocker, candidate)
    candidate.review_status = "NEEDS_CLARIFICATION"
    assert not settled(blocker, candidate)


@pytest.mark.parametrize("code", [
    "CONFLICTING_ALTERNATIVES", "CONFLICTING_FACT_ALTERNATIVES", "MEA_VALUE_TYPE_INVALID",
    "ALLOCATION_TOTAL_INVALID", "ALLOCATION_SHARE_TYPE_INVALID", "ASSIGNMENT_UNIT_REFERENCE_INVALID",
    "UNKNOWN_RULE_RELATION_TARGET", "EFFECTIVE_RULE_CONFLICT_UNRESOLVED", "AMBIGUOUS_UNIT_MATCH",
])
def test_rejection_settles_the_attached_blocker_and_reversing_it_reopens_it(code):
    candidate = unit()
    if code.startswith("CONFLICTING"):
        candidate.proposed_value_json["number"] = {"alternatives": [text("1"), text("2")]}
    elif code == "MEA_VALUE_TYPE_INVALID":
        candidate.proposed_value_json["mea"] = text("half")
    elif code.startswith("ALLOCATION"):
        candidate = rule(effect={"allocation_formula": {
            "declared_complete": True,
            "parts": [{"basis": "MEA", "label": "Haus", "share": (
                text("half") if code.endswith("TYPE_INVALID") else {"kind": "PERCENTAGE", "value": "50"}
            )}],
        }})
    elif code == "ASSIGNMENT_UNIT_REFERENCE_INVALID":
        candidate = proposal("ASSIGNMENT", "assignment:one", {"unit_subject_key": text("unit:missing")})
    elif code == "UNKNOWN_RULE_RELATION_TARGET":
        candidate = rule(supersedes_subject_keys=["rule:missing"])
    elif code == "EFFECTIVE_RULE_CONFLICT_UNRESOLVED":
        candidate = rule(conflicts_with_subject_keys=["rule:other"])
    blocker = issue(code, candidate)
    assert not settled(blocker, candidate)
    candidate.review_status = "REJECTED"
    assert settled(blocker, candidate)
    candidate.review_status = "ACCEPTED"
    assert not settled(blocker, candidate)


@pytest.mark.parametrize("code", ["DUPLICATE_UNIT_NUMBER", "MIXED_MEA_DENOMINATOR", "MEA_TOTAL_INVALID"])
def test_rejection_removes_a_unit_from_global_checks(code):
    first = unit()
    second = unit("1" if code == "DUPLICATE_UNIT_NUMBER" else "2", 500,
                  2000 if code == "MIXED_MEA_DENOMINATOR" else 1000)
    blocker = issue(code)
    assert not settled(blocker, scale(), first, second)
    second.review_status = "REJECTED"
    assert settled(blocker, scale(), first, second)
    second.review_status = "PENDING"
    assert not settled(blocker, scale(), first, second)


def test_duplicate_rules_require_all_decisions_and_at_most_one_accepted():
    first, second = rule(), rule()
    blocker = issue("DUPLICATE_RULE_SUBJECT", first)
    assert not settled(blocker, first, second)
    first.review_status = "REJECTED"
    assert settled(blocker, first, second)
    second.review_status = "PENDING"
    assert not settled(blocker, first, second)


def test_declared_denominator_requires_a_valid_proposal_for_a_new_property():
    blocker = issue("MEA_DECLARED_DENOMINATOR_INVALID")
    blocker.details_json = None
    assert not settled(blocker, unit())
    assert settled(blocker, unit(), scale())


@pytest.mark.parametrize("mode", ["NEW_PROPERTY", "EXISTING_PROPERTY"])
@pytest.mark.parametrize("alternatives", [True, False])
def test_conflicting_denominators_require_correction_or_rejection(mode, alternatives):
    first, second = scale(), scale()
    second.proposed_value_json = {"kind": "INTEGER", "value": 10000}
    if alternatives:
        first.proposed_value_json = {"alternatives": [first.proposed_value_json, second.proposed_value_json]}
        second.review_status = "REJECTED"
    blocker = issue("MEA_DECLARED_DENOMINATOR_INVALID")
    graph = EffectiveGraph.from_candidates([unit(), first, second], mode=mode, scale=None)
    settlement = SETTLEMENTS[blocker.code]
    assert not settlement.settled(graph, blocker)
    hint = settlement_hint(graph, blocker)
    assert "korrigieren" in hint and "akzeptieren" not in hint
    if alternatives:
        first.review_status = "CORRECTED"
        first.corrected_value_json = {"kind": "INTEGER", "value": 1000}
    else:
        assert "lehnen Sie die übrigen Vorschläge ab" in hint
        second.review_status = "REJECTED"
    assert settled(blocker, unit(), first, second, mode=mode)


@pytest.mark.parametrize("code", ["MEA_TOTAL_INVALID", "MIXED_MEA_DENOMINATOR"])
def test_unreadable_coverage_relaxes_only_an_existing_shortfall(code):
    blocker = issue(code)
    short = unit("1", 900) if code == "MEA_TOTAL_INVALID" else unit("1", 900, 10000)
    for details in (None, {"mea_set_status": "INVALID"}):
        blocker.details_json = details
        existing = settled(blocker, short, mode="EXISTING_PROPERTY", scale=PropertyScale(True, 1000, units=()))
        assert existing is (code == "MEA_TOTAL_INVALID")
        assert not settled(blocker, short, scale())
        assert settled(blocker, unit(), scale())


def test_unconfirmed_scale_requires_an_accepted_denominator_for_active_shares():
    denominator, candidate = scale(), unit()
    blocker = issue("MEA_CANONICAL_SCALE_UNCONFIRMED", candidate)
    assert settled(blocker, denominator, candidate)
    denominator.review_status = "REJECTED"
    assert not settled(blocker, denominator, candidate)
    candidate.review_status = "REJECTED"
    assert settled(blocker, denominator, candidate)


def test_correcting_an_ambiguous_match_requires_a_different_normalized_number():
    candidate = unit()
    candidate.review_status = "CORRECTED"
    blocker = issue("AMBIGUOUS_UNIT_MATCH", candidate)
    candidate.corrected_value_json = {"number": text(" １ ")}
    assert not settled(blocker, candidate)
    candidate.corrected_value_json = {"number": text("2")}
    assert settled(blocker, candidate)


@pytest.mark.parametrize("target", ["scope", "supersedes_subject_keys", "conflicts_with_subject_keys"])
def test_corrected_rule_must_reference_active_targets(target):
    known = unit()
    candidate = rule()
    candidate.review_status = "CORRECTED"
    blocker = issue("UNKNOWN_RULE_RELATION_TARGET", candidate)
    candidate.corrected_value_json = {**candidate.proposed_value_json, target: (
        {"unit_subject_keys": [known.subject_key]} if target == "scope" else [known.subject_key]
    )}
    assert settled(blocker, candidate, known)
    known.review_status = "REJECTED"
    assert not settled(blocker, candidate, known)


def test_assignment_can_be_corrected_to_an_active_unit_or_remove_the_reference():
    candidate = proposal("ASSIGNMENT", "assignment:one", {"unit_subject_key": text("unit:missing")})
    candidate.review_status = "CORRECTED"
    known = unit()
    blocker = issue("ASSIGNMENT_UNIT_REFERENCE_INVALID", candidate)
    candidate.corrected_value_json = {"unit_subject_key": text(known.subject_key)}
    assert settled(blocker, candidate, known)
    known.review_status = "REJECTED"
    assert not settled(blocker, candidate, known)
    candidate.corrected_value_json = {"designation": text("Garage")}
    assert settled(blocker, candidate, known)


def test_a_conflict_requires_decisions_on_all_variants_of_the_opposite_rule():
    first = rule(conflicts_with_subject_keys=["rule:other"])
    second, third = rule("rule:other"), rule("rule:other")
    blocker = issue("EFFECTIVE_RULE_CONFLICT_UNRESOLVED", first)
    second.review_status = "REJECTED"
    assert not settled(blocker, first, second, third)
    third.review_status = "CORRECTED"
    third.corrected_value_json = third.proposed_value_json
    assert settled(blocker, first, second, third)
    third.review_status = "ACCEPTED"
    first.review_status = "CORRECTED"
    first.corrected_value_json = rule().proposed_value_json
    assert settled(blocker, first, second, third)


@pytest.mark.parametrize("code", [
    "CONFLICTING_ALTERNATIVES", "CONFLICTING_FACT_ALTERNATIVES", "MEA_VALUE_TYPE_INVALID",
    "ALLOCATION_TOTAL_INVALID", "ALLOCATION_SHARE_TYPE_INVALID",
])
def test_correction_replaces_the_invalid_value_only_while_corrected(code):
    if code.startswith("ALLOCATION"):
        invalid = text("invalid") if code.endswith("TYPE_INVALID") else {"kind": "PERCENTAGE", "value": "50"}
        part = {"basis": "MEA", "label": "Haus", "share": invalid}
        candidate = rule(effect={"allocation_formula": {"declared_complete": True, "parts": [part]}})
        corrected_part = {**part, "share": {"kind": "PERCENTAGE", "value": "100"}}
        correction = rule(effect={"allocation_formula": {"declared_complete": True, "parts": [corrected_part]}}).proposed_value_json
    else:
        candidate = unit()
        correction = candidate.proposed_value_json.copy()
        candidate.proposed_value_json["mea"] = text("invalid") if code == "MEA_VALUE_TYPE_INVALID" else {
            "alternatives": [text("half"), text("whole")],
        }
    blocker = issue(code, candidate)
    candidate.review_status = "CORRECTED"
    candidate.corrected_value_json = correction
    assert settled(blocker, candidate)
    candidate.review_status = "PENDING"
    assert not settled(blocker, candidate)


def test_a_corrected_field_does_not_need_an_unrelated_field_to_be_corrected():
    name = proposal("PROPERTY_FIELD", "property", {"alternatives": [text("A"), text("B")]}, field="name")
    city = proposal("PROPERTY_FIELD", "property", {"alternatives": [text("C"), text("D")]}, field="city")
    name.review_status = "CORRECTED"
    name.corrected_value_json = text("A")
    assert settled(issue("CONFLICTING_FACT_ALTERNATIVES", name), name, city)
    assert not settled(issue("CONFLICTING_FACT_ALTERNATIVES", city), name, city)


def test_malformed_rule_cannot_settle_an_allocation_blocker():
    candidate = rule()
    candidate.proposed_value_json = {}
    assert not settled(issue("ALLOCATION_TOTAL_INVALID", candidate), candidate)


def test_rejecting_a_mixed_share_can_leave_a_separate_total_error():
    first = unit("1", 900)
    mixed = unit("2", 1000, 10000)
    mixed.review_status = "REJECTED"
    assert settled(issue("MIXED_MEA_DENOMINATOR"), first, mixed, scale())
    assert not settled(issue("MEA_TOTAL_INVALID"), first, mixed, scale())
    assert not settled(issue("MEA_TOTAL_INVALID"), first, mixed)


@pytest.mark.parametrize("numerator,expected", [(900, False), (1000, True), (1100, False)])
def test_existing_property_checks_complete_shares_after_all_decisions(numerator, expected):
    candidate = unit(numerator=numerator)
    blocker = issue("MEA_TOTAL_INVALID")
    options = {"mode": "EXISTING_PROPERTY", "scale": PropertyScale(True, 1000)}
    assert settled(blocker, candidate, **options) is expected
    candidate.review_status = "PENDING"
    assert settled(blocker, candidate, **options) is (numerator == 1000)
    blocker.details_json = {"mea_set_status": "PARTIAL"}
    candidate.review_status = "ACCEPTED"
    assert settled(blocker, candidate, **options) is (numerator <= 1000)


@pytest.mark.parametrize("code", [
    "MEA_CANONICAL_SCALE_UNCONFIRMED", "MEA_DECLARED_DENOMINATOR_INVALID",
    "MEA_TOTAL_INVALID", "MIXED_MEA_DENOMINATOR",
])
def test_existing_property_uses_current_confirmation_and_ignores_rejected_shares(code):
    candidate = unit()
    blocker = issue(code, candidate if code == "MEA_CANONICAL_SCALE_UNCONFIRMED" else None)
    assert not settled(blocker, candidate, mode="EXISTING_PROPERTY", scale=PropertyScale(False, 1000))
    assert settled(blocker, candidate, mode="EXISTING_PROPERTY", scale=PropertyScale(True, 1000))
    candidate.review_status = "REJECTED"
    assert settled(blocker, candidate, mode="EXISTING_PROPERTY")


def management(*values, status="ACCEPTED", operation="UPDATE"):
    value = text(values[0]) if len(values) == 1 else {"alternatives": [text(value) for value in values]}
    row = proposal("PROPERTY_FIELD", "property", value, field="management_type", status=status)
    row.operation = operation
    return row


@pytest.mark.parametrize(("stored", "proposals", "blocked"), [
    ("SEV", [], False),
    ("WEG", [], True),
    ("MIET", [], True),
    ("MISCH", [], True),
    ("WEG", [management("SEV")], False),
    ("WEG", [management("SEV", status="PENDING")], False),
    ("WEG", [management("SEV", status="REJECTED")], True),
    ("SEV", [management("WEG")], True),
    ("SEV", [management("WEG", status="REJECTED")], False),
    ("SEV", [management("WEG", operation="KEEP")], False),
    ("SEV", [management("SEV", "WEG")], True),
    (None, [management("SEV", operation="KEEP")], False),
    (None, [], True),
])
def test_only_the_final_sev_management_type_allows_a_short_total(stored, proposals, blocked):
    blocker = issue("MEA_TOTAL_INVALID")
    current = PropertyScale(True, 1000, units=(("1", Decimal(450)),), management_type=stored) if stored else None
    rows = [unit("2", 450), *proposals]
    if stored is None:
        kept = scale()
        kept.operation = "KEEP"
        rows.append(kept)
    graph = EffectiveGraph.from_candidates(rows, mode="EXISTING_PROPERTY", scale=current)
    line, = open_issues([blocker], graph)
    assert (line.code, line.severity) == (
        ("MEA_TOTAL_INVALID", "BLOCKER") if blocked else ("MEA_TOTAL_STATUS_UNKNOWN", "WARNING")
    )


def test_sev_excess_names_the_excess_instead_of_a_missing_unit():
    blocker = issue("MEA_TOTAL_INVALID")
    blocker.message = "Es fehlen Einheiten: Erfasst ist 1 Einheit mit 450 von 1.000 Miteigentumsanteilen, 550 fehlen."
    current = PropertyScale(True, 1000, units=(("1", Decimal(450)),), management_type="SEV")
    graph = EffectiveGraph.from_candidates([unit("2", 600)], mode="EXISTING_PROPERTY", scale=current)
    line, = open_issues([blocker], graph)
    assert line.message == "Die Summe der Miteigentumsanteile ist größer als der erklärte Nenner."
    assert SETTLEMENTS[line.code].values(graph, line) == "Die Anteile ergeben 1.050 von 1.000."
    assert settlement_hint(graph, line).startswith("Bitte korrigieren Sie ")
    assert "wieder auf" not in settlement_hint(graph, line)


def test_reading_current_issues_does_not_change_the_recorded_resolution():
    candidate = unit()
    confirmed = issue("MEA_CANONICAL_SCALE_UNCONFIRMED", candidate)
    reopened = issue("EVIDENCE_PAGE_OUT_OF_RANGE", candidate)
    reopened.resolution_status = "RESOLVED"
    warning = issue("RULE_NEEDS_CLARIFICATION", candidate)
    warning.severity = "WARNING"
    unknown = issue("NOT_MANAGED")
    graph = EffectiveGraph.from_candidates(
        [candidate], mode="EXISTING_PROPERTY", scale=PropertyScale(True, 1000)
    )
    assert open_issues([confirmed, reopened, warning, unknown], graph) == [reopened, warning, unknown]
    assert confirmed.resolution_status == "OPEN"
    assert reopened.resolution_status == "RESOLVED"


@pytest.mark.parametrize("number", ["G1", "ß"])
def test_duplicate_numbers_use_the_stored_spelling(number):
    graph = EffectiveGraph.from_candidates([unit(number), unit(number)], mode="NEW_PROPERTY", scale=None)
    settlement = SETTLEMENTS["DUPLICATE_UNIT_NUMBER"]
    assert not settlement.settled(graph, None)
    assert settlement.values(graph, None) == f"Mehrfach vorhanden: {number}."


def test_duplicate_rule_hint_accounts_for_alternatives_on_the_other_rule():
    first, second = rule(), rule()
    second.proposed_value_json = {
        "alternatives": [rule().proposed_value_json, rule(title="Hausgeld").proposed_value_json]
    }
    graph = EffectiveGraph.from_candidates([first, second], mode="NEW_PROPERTY", scale=None)
    blocker = issue("DUPLICATE_RULE_SUBJECT", first)
    assert "akzeptieren" not in settlement_hint(graph, blocker)


def test_comparison_collision_shows_both_spellings_once():
    graph = EffectiveGraph.from_candidates([unit("G1"), unit("g1"), unit("G1")], mode="NEW_PROPERTY", scale=None)
    assert SETTLEMENTS["DUPLICATE_UNIT_NUMBER"].values(graph, None) == "Mehrfach vorhanden: G1, g1."


CONFIRM = "Bitte bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“."
JOINT = ", oder lehnen Sie ihn ab und bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“."
VALID = "Bitte akzeptieren oder korrigieren Sie den Vorschlag „MEA-Nenner“"
INVALID = "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf einen gültigen Nenner"


def competing_denominator(status):
    row = scale()
    row.review_status = status
    row.proposed_value_json = {"alternatives": [row.proposed_value_json, {"kind": "INTEGER", "value": 10000}]}
    return row


def test_rejected_competing_denominator_points_to_the_property():
    row = competing_denominator("REJECTED")
    graph = EffectiveGraph.from_candidates([row, unit()], mode="EXISTING_PROPERTY", scale=PropertyScale(False, None))
    assert settlement_hint(graph, issue("MEA_CANONICAL_SCALE_UNCONFIRMED", row)) == CONFIRM


@pytest.mark.parametrize("status", ["PENDING", "CORRECTED"])
@pytest.mark.parametrize("state,expected", [
    ("single", VALID + JOINT), ("two", INVALID + JOINT), ("rejected", CONFIRM), ("absent", CONFIRM),
])
def test_matched_share_never_supplies_the_scale_decision(status, state, expected):
    first = unit(numerator=450).proposed_value_json["mea"]
    share = proposal("UNIT_FIELD", "unit:1", {"alternatives": [first, {**first, "numerator": 500}]},
                     field="mea", status=status)
    if status == "CORRECTED":
        share.corrected_value_json = first
    denominator = scale() if state == "single" else competing_denominator("PENDING")
    denominator.review_status = "REJECTED" if state == "rejected" else "PENDING"
    rows = [share] if state == "absent" else [share, denominator]
    graph = EffectiveGraph.from_candidates(rows, mode="EXISTING_PROPERTY", scale=PropertyScale(False, 1000))
    hint = settlement_hint(graph, issue("MEA_CANONICAL_SCALE_UNCONFIRMED", share))
    assert hint == expected and "Fassung" not in hint


@pytest.mark.parametrize("status", ["PENDING", "REJECTED"])
def test_new_property_cannot_drop_its_only_denominator(status):
    row = competing_denominator(status)
    graph = EffectiveGraph.from_candidates([row, unit()], mode="NEW_PROPERTY", scale=None)
    hint = settlement_hint(graph, issue("MEA_DECLARED_DENOMINATOR_INVALID", row))
    assert hint == (INVALID + "." if status == "PENDING" else (
        "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden. "
        "Bitte korrigieren Sie den abgelehnten Vorschlag „MEA-Nenner“ auf einen gültigen Nenner."
    ))


@pytest.mark.parametrize("state", ["PENDING", "REJECTED", "absent"])
def test_rental_property_without_existing_shares_has_no_confirmation(state):
    rows = [unit()]
    if state != "absent":
        rows.append(competing_denominator(state))
    graph = EffectiveGraph.from_candidates(rows, mode="EXISTING_PROPERTY", scale=PropertyScale(False, None, False))
    for code in ("MEA_CANONICAL_SCALE_UNCONFIRMED", "MEA_DECLARED_DENOMINATOR_INVALID",
                 "MIXED_MEA_DENOMINATOR", "MEA_TOTAL_INVALID"):
        assert "MEA-Skala bestätigen" not in settlement_hint(graph, issue(code, rows[0]))


def test_absent_targets_are_never_offered():
    assignment = proposal("ASSIGNMENT", "assignment:1", {"unit_subject_key": text("unit:missing")})
    conflict = rule(conflicts_with_subject_keys=["rule:missing"])
    graph = EffectiveGraph.from_candidates([assignment, conflict], mode="NEW_PROPERTY", scale=None)
    assert settlement_hint(graph, issue("ASSIGNMENT_UNIT_REFERENCE_INVALID", assignment)) == (
        "Bitte lehnen Sie die Zuordnung ab."
    )
    assert settlement_hint(graph, issue("EFFECTIVE_RULE_CONFLICT_UNRESOLVED", conflict)) == (
        "Bitte korrigieren Sie diese Regel so, dass der Widerspruch entfällt, oder lehnen Sie sie ab."
    )


@pytest.mark.parametrize("kept,expected", [
    (0, "Bitte akzeptieren oder korrigieren Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab."),
    (1, "Bitte lehnen Sie die übrigen dieser Regeln ab."),
    (2, "Bitte behalten Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab."),
])
def test_duplicate_rule_hint_counts_kept_variants(kept, expected):
    rows = [rule(), rule()]
    for row in rows[kept:]:
        row.review_status = "PENDING"
    graph = EffectiveGraph.from_candidates(rows, mode="NEW_PROPERTY", scale=None)
    assert settlement_hint(graph, issue("DUPLICATE_RULE_SUBJECT", rows[0])) == expected


def test_incomplete_total_distinguishes_rejected_and_absent_units():
    rejected = unit("2", 450)
    rejected.review_status = "REJECTED"
    active = [unit("1", 450), unit("3", 100)]

    def hint(rows):
        graph = EffectiveGraph.from_candidates([scale(), *rows], mode="NEW_PROPERTY", scale=None)
        return settlement_hint(graph, issue("MEA_TOTAL_INVALID"))

    correct = "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile"
    assert hint([*active, rejected]) == correct + " oder nehmen Sie eine abgelehnte Einheit wieder auf."
    assert hint(active) == correct + "."
    assert hint([]) == "Bitte legen Sie unter „Objekte“ das Objekt und anschließend die Einheiten manuell an."


def test_trying_a_decision_preserves_the_original_candidates():
    row = unit()
    graph = EffectiveGraph.from_candidates([row], mode="EXISTING_PROPERTY", scale=PropertyScale(False, None))
    before = graph.facts
    changed = graph.after(Step({row.id: ("REJECTED", None)}, confirm=True))
    assert not changed.facts and changed.scale.confirmed
    assert row.review_status == "ACCEPTED" and row.corrected_value_json is None
    assert graph.facts == before and not graph.scale.confirmed


def test_lines_show_the_current_numbers_and_page():
    first, second = unit("2", 550), unit("2", 1000, 10000)
    graph = EffectiveGraph.from_candidates([first, second, scale()], mode="NEW_PROPERTY", scale=None)
    page = issue("EVIDENCE_QUOTE_NOT_FOUND", first)
    page.details_json = {"pdf_page": 3}
    assert SETTLEMENTS[page.code].values(graph, page) == "Betroffen ist Seite 3."
    assert SETTLEMENTS["DUPLICATE_UNIT_NUMBER"].values(graph, None) == "Mehrfach vorhanden: 2."
    assert SETTLEMENTS["MIXED_MEA_DENOMINATOR"].values(graph, None) == "Nenner: 1.000 und 10.000."
    second.review_status = "REJECTED"
    graph = EffectiveGraph.from_candidates([first, second, scale()], mode="NEW_PROPERTY", scale=None)
    assert SETTLEMENTS["MEA_TOTAL_INVALID"].values(graph, None) == "Die Anteile ergeben 550 von 1.000."


def test_every_approval_refusal_points_to_a_card_or_names_the_global_problem():
    """Follow both planners from load_plan, including helpers called outside a card context."""
    app = Path(__file__).resolve().parents[1] / "app"
    functions = {}
    for path in (app / "declarations/approval.py", app / "services/declaration_approval_service.py"):
        tree = ast.parse(path.read_text())
        functions.update({
            node.name: node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        })

    global_reasons = {
        ("build_approval_plan", "TARGET_PROPERTY_NOT_ALLOWED"): "The import has a target in creation mode.",
        ("build_approval_plan", "EXISTING_PROPERTY_APPROVAL_UNSUPPORTED"): "The wrong planner was called.",
        ("_validate_documents", "IMPORT_DOCUMENT_REFERENCE_INVALID"): "The document set is missing or inconsistent.",
        ("_validate_documents", "DOCUMENT_ARCHIVED"): "The import document is archived.",
        ("_validate_documents", "DOCUMENT_ALREADY_BOUND"): "The import document belongs to another property.",
        ("_validate_review", "OPEN_BLOCKER"): "An import-wide issue may have no proposal.",
        ("_validate_property", "INCOMPLETE_PROPERTY"): "A required field can have no proposal.",
        ("_validate_property", "INVALID_MEA_DENOMINATOR"): "A stored denominator may be invalid.",
        ("_validate_property", "APPROVAL_SCHEMA_UNSUPPORTED"): "The stored management type may be invalid.",
        ("_validate_string_lengths", "APPROVAL_VALUE_TOO_LONG"): "An untouched stored field may exceed its limit.",
        ("_validate_units", "INCOMPLETE_UNIT"): "There may be no unit proposal.",
        ("build_existing_approval_plan", "INCOMPLETE_UNIT"): "A stored number may be missing.",
        ("_checked_numerator", "INVALID_MEA"): "An untouched stored share may be invalid.",
        ("_validate_units", "MEA_TOTAL_INVALID"): "The sum spans all units.",
        ("build_existing_approval_plan", "MEA_TOTAL_INVALID"): "The sum includes untouched units.",
        ("build_existing_approval_plan", "OPEN_BLOCKER"): "The projected scale applies to the whole property.",
        ("build_existing_approval_plan", "INVALID_MEA_DENOMINATOR"): "The property may lack a denominator.",
    }
    for planner in ("load_plan", "build_existing_approval_plan"):
        global_reasons[planner, "EXISTING_PROPERTY_TARGET_REQUIRED"] = "The import lacks a target."
        global_reasons[planner, "TARGET_PROPERTY_NOT_FOUND"] = "The target is unavailable."
    missing = []
    seen = set()

    def visit(node, function, linked):
        if isinstance(node, ast.With) and any(
            isinstance(item.context_expr, ast.Call) and ast.unparse(item.context_expr.func) == "_at_candidate"
            for item in node.items
        ):
            linked = True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            if name == "ApprovalConflict" and not linked:
                code = ast.literal_eval(node.args[0])
                fields = {keyword.arg: keyword.value for keyword in node.keywords}
                candidate = fields.get("candidate_id")
                # Only a direct ID, a required lookup or the planner's unpacked IDs
                # establish a link. Optional lookups and unknown helpers need values.
                required = (
                    isinstance(candidate, ast.Attribute) and candidate.attr in {"id", "candidate_id"}
                    or isinstance(candidate, ast.Subscript)
                    or isinstance(candidate, ast.Name) and function == "build_existing_approval_plan"
                    and candidate.id in {"candidate_id", "scale_id"}
                    or isinstance(candidate, ast.Call) and ast.unparse(candidate.func) == "next"
                    and len(candidate.args) == 1
                )
                if not required and (
                    (function, code) not in global_reasons or "values" not in fields
                    or isinstance(fields["values"], ast.Constant) and not fields["values"].value
                ):
                    missing.append(f"{function}:{node.lineno} {code}")
            elif name in functions and (name, linked) not in seen:
                seen.add((name, linked))
                visit(functions[name], name, linked)
        for child in ast.iter_child_nodes(node):
            visit(child, function, linked)

    visit(functions["load_plan"], "load_plan", False)
    assert {name for name, _ in seen} >= {"build_approval_plan", "build_existing_approval_plan"}
    assert not missing, missing


def _blocker_codes(source):
    """Follow literal codes through the issue constructors and the evidence helper."""
    tree = ast.parse(source)
    codes = set()
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)
    for function in ast.walk(tree):
        if not isinstance(function, scopes):
            continue
        variables = {}
        pending = list(reversed(function.body))
        while pending:
            node = pending.pop()
            if isinstance(node, scopes):
                continue
            pending.extend(reversed(list(ast.iter_child_nodes(node))))
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        variables.setdefault(target.id, []).append(node.value)
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            name = node.func.id
            if name not in {"ValidationIssue", "DraftIssue", "ShareFinding", "_issue"}:
                continue
            keywords = {arg.arg: arg.value for arg in node.keywords}
            code = keywords.get("code", node.args[0] if node.args else None)
            if name != "_issue":
                severity = keywords.get("severity", node.args[1] if len(node.args) > 1 else None)
                if isinstance(severity, ast.Attribute) and ast.unparse(severity) in {"issue.severity", "finding.severity"}:
                    assert ast.unparse(code) == ast.unparse(severity).replace("severity", "code")
                    continue
                assert isinstance(severity, ast.Constant), f"Unknown severity on line {node.lineno}"
                if severity.value != "BLOCKER":
                    continue
            if isinstance(code, ast.Name):
                if isinstance(function, ast.FunctionDef) and function.name == "_issue" and code.id == "code":
                    continue
                values = variables.get(code.id, [])
            else:
                values = [code]
            assert values, f"Unknown blocker code on line {node.lineno}"
            for value in values:
                assert isinstance(value, ast.Constant) and isinstance(value.value, str), (
                    f"Unknown blocker code on line {node.lineno}"
                )
                codes.add(value.value)
    return codes


def test_every_import_blocker_has_a_settlement():
    declarations = Path(__file__).parents[1] / "app" / "declarations"
    codes = set()
    for module in ("validation", "evidence", "pipeline", "share_total"):
        codes.update(_blocker_codes((declarations / f"{module}.py").read_text()))
    # An unknown document stops the import before review. Older imports may have a render blocker.
    assert not (codes - {"UNKNOWN_EVIDENCE_DOCUMENT"} - LIVE_SETTLEMENTS.keys())
    assert not (LIVE_SETTLEMENTS.keys() - codes - {"VISION_RENDER_UNAVAILABLE"})


def test_blocker_guard_picks_up_new_codes_and_refuses_unresolved_calls():
    assert _blocker_codes("""
def example(condition):
    code = "FIRST"
    if condition:
        code = "SECOND"
    DraftIssue(code, "BLOCKER", "message")
""") == {"FIRST", "SECOND"}
    assert _blocker_codes("""
ValidationIssue("NEW_GLOBAL", "BLOCKER", "message")
async def example():
    code = "NEW_BLOCKER"
    DraftIssue(code, "BLOCKER", "message")
    ValidationIssue(code="NEW_OTHER", severity="BLOCKER", message="message")
    return _issue("NEW_EVIDENCE", "document", 3)
""") == {"NEW_GLOBAL", "NEW_BLOCKER", "NEW_OTHER", "NEW_EVIDENCE"}
    with pytest.raises(AssertionError, match="Unknown blocker code"):
        _blocker_codes('def example(): return ValidationIssue(get_code(), "BLOCKER", "message")')


@pytest.mark.parametrize("code", ["CONFLICTING_FACT_ALTERNATIVES", "MEA_VALUE_TYPE_INVALID"])
def test_rejecting_an_unrelated_legacy_attachment_cannot_hide_an_active_error(code):
    first = proposal("UNIT_FIELD", "unit:1", text("1"), field="number", status="REJECTED")
    invalid = text("invalid") if code == "MEA_VALUE_TYPE_INVALID" else {
        "alternatives": [text("half"), text("whole")],
    }
    second = proposal("UNIT_FIELD", "unit:1", invalid, field="mea")
    blocker = issue(code, first)
    assert not settled(blocker, first, second)
    second.review_status = "REJECTED"
    assert settled(blocker, first, second)


def test_a_rescale_is_not_the_original_confirmation_of_a_legacy_property():
    row = scale()
    row.candidate_type = "MEA_RESCALE"
    assert not settled(issue("MEA_CANONICAL_SCALE_UNCONFIRMED", row), row, unit(),
                       mode="EXISTING_PROPERTY", scale=PropertyScale(False, None))


def test_correcting_the_denominator_also_confirms_the_scale():
    denominator, candidate = scale(), unit()
    denominator.review_status = "CORRECTED"
    denominator.corrected_value_json = {"kind": "INTEGER", "value": 1000}
    assert settled(issue("MEA_CANONICAL_SCALE_UNCONFIRMED", candidate), candidate, denominator)
    denominator.review_status = "PENDING"
    assert not settled(issue("MEA_CANONICAL_SCALE_UNCONFIRMED", candidate), candidate, denominator)


def test_denominator_guidance_depends_on_the_property_and_the_available_proposal():
    blocker = issue("MEA_DECLARED_DENOMINATOR_INVALID")
    denominator = scale()
    denominator.proposed_value_json = {"kind": "INTEGER", "value": 0}
    candidates = [unit(), denominator]
    hint = settlement_hint
    existing = EffectiveGraph.from_candidates(candidates, mode="EXISTING_PROPERTY", scale=None)
    assert hint(existing, blocker) == (
        "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf einen gültigen Nenner."
    )
    denominator.review_status = "CORRECTED"
    denominator.corrected_value_json = {"kind": "INTEGER", "value": 1000}
    assert settled(blocker, *candidates)
    denominator.review_status = "REJECTED"
    new = EffectiveGraph.from_candidates(candidates, mode="NEW_PROPERTY", scale=None)
    assert not settled(blocker, *candidates)
    assert hint(new, blocker) == (
        "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden. "
        "Bitte korrigieren Sie den abgelehnten Vorschlag „MEA-Nenner“ auf einen gültigen Nenner."
    )
    assert settled(blocker, *candidates, mode="EXISTING_PROPERTY", scale=PropertyScale(True, 1000))


@pytest.mark.parametrize("code,number,numerator,denominator", [
    ("DUPLICATE_UNIT_NUMBER", "2", 100, 1000),
    ("MIXED_MEA_DENOMINATOR", "G1", 1000, 10000),
    ("MEA_TOTAL_INVALID", "G1", 200, 1000),
])
def test_correcting_the_third_unit_restores_the_complete_set(code, number, numerator, denominator):
    third = unit(number, numerator, denominator)
    candidates = [scale(), unit("1", 450), unit("2", 450), third]
    assert not settled(issue(code), *candidates)
    third.review_status = "CORRECTED"
    third.corrected_value_json = unit("3", 100).proposed_value_json
    assert settled(issue(code), *candidates)


def test_rejecting_an_extra_share_restores_the_total():
    extra = unit("G2", 100)
    candidates = [scale(), unit("1", 450), unit("2", 450), unit("G1", 100), extra]
    assert not settled(issue("MEA_TOTAL_INVALID"), *candidates)
    extra.review_status = "REJECTED"
    assert settled(issue("MEA_TOTAL_INVALID"), *candidates)


def test_editing_a_rule_without_removing_its_conflict_does_not_settle_it():
    first = rule(conflicts_with_subject_keys=["rule:other"])
    second = rule("rule:other")
    first.review_status = "CORRECTED"
    first.corrected_value_json = {**first.proposed_value_json, "title": "Kostenverteilung"}
    assert not settled(issue("EFFECTIVE_RULE_CONFLICT_UNRESOLVED", first), first, second)


def test_ambiguous_assignment_hint_names_the_repeated_number():
    assignment = proposal("ASSIGNMENT", "assignment:1", {"unit_subject_key": text("unit:1")})
    first, second = unit(), unit()
    first.subject_key, second.subject_key = "unit:1#1", "unit:1#2"
    graph = EffectiveGraph.from_candidates([assignment, first, second], mode="NEW_PROPERTY", scale=None)
    assert settlement_hint(graph, issue("ASSIGNMENT_UNIT_REFERENCE_INVALID", assignment)) == (
        "Die Zuordnung nennt die Einheit „1“, die es in diesem Import mehrfach gibt. "
        "Bitte geben Sie den Einheiten unterschiedliche Nummern oder lehnen Sie die Zuordnung ab."
    )


@pytest.mark.parametrize("management_type", ["WEG", "SEV"])
@pytest.mark.parametrize("share,expected", [(450, "100 fehlen."), (500, "50 fehlen."), (550, ""), (600, "1.050 von 1.000.")])
def test_existing_warning_tracks_live_total_and_corrections(management_type, share, expected):
    from app.services.declaration_review_service import _evaluated_issue

    warning = issue("MEA_TOTAL_STATUS_UNKNOWN")
    warning.severity = "WARNING"
    warning.details_json = {"mea_set_status": "UNKNOWN"}
    warning.message = "Es fehlen Einheiten: 100 fehlen."
    current = PropertyScale(True, 1000, units=(("1", Decimal(450)),), management_type=management_type)
    row = unit("2", 450)
    row.review_status = "CORRECTED"
    row.corrected_value_json = unit("2", share).proposed_value_json
    graph = EffectiveGraph.from_candidates([row], mode="EXISTING_PROPERTY", scale=current)
    lines = open_issues([warning], graph)
    if not expected:
        assert not lines
        return
    line, = lines
    message = _evaluated_issue(line, graph, preview=True).message
    assert expected in message
    assert line.severity == ("BLOCKER" if share == 600 else "WARNING")
    assert ("Es fehlen Einheiten" in message) == (share < 550)
