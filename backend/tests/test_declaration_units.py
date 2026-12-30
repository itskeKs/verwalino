from itertools import permutations

import pytest

from app.declarations.shares import allocation_share, unit_share
from app.declarations.units import merge_units, resolve_unit_references
from app.declarations.schemas import (
    DecimalValue,
    EvidencePayload,
    FactPayload,
    FractionValue,
    MeaFraction,
    PercentageValue,
    ReconciliationOutput,
    RuleEffect,
    RulePayload,
    RuleScope,
    TextValue,
    UnitRecord,
)

pytestmark = pytest.mark.no_db


def _unit(number="1", share="450/1.000", page=1, **fields):
    return UnitRecord.model_validate({
        "number": number,
        "usage_type": "WOHNUNG",
        "share": share,
        "location": None,
        "building_part": None,
        "area": None,
        "heated_area": None,
        "confidence": 0.9,
        "evidence": [EvidencePayload(document_key="deed", pdf_page=page, quote=f"Einheit {number}")],
        **fields,
    })


@pytest.mark.parametrize("printed", ["450/1.000", "450,00/1.000stel", "45/100", "45 %", "450"])
def test_equivalent_printed_shares_use_the_declared_denominator(printed):
    facts, denominator, notices = merge_units([_unit(share=printed)], 1000)
    assert denominator == 1000
    assert not notices
    assert [f.normalized_value for f in facts if f.field == "mea"] == [
        MeaFraction(numerator=450, denominator=1000)
    ]


@pytest.mark.parametrize("printed", [
    "450 ⁄ 1 000-stel MEA", "450/1.000tel Miteigentumsanteile", "450.0/1000",
    "450/1.000 Miteigentumsanteilen", "450/1.000 MEA.",
    "450/1.000 Miteigentumsanteilen.", "450/1.000.", "450/1.000stel.",
])
def test_undeclared_shares_keep_the_printed_denominator(printed):
    assert unit_share(printed, None) == MeaFraction(numerator=450, denominator=1000)
    assert unit_share("450", None) is None


def test_zero_before_dot_marks_a_decimal_share():
    assert unit_share("0.450/1.000", 1000) == MeaFraction(numerator=45, denominator=100000)


def test_one_decimal_scales_the_whole_set_exactly():
    records = [_unit(share="12,5/1.000"), _unit("2", "987,50/1.000"), _unit("2", "987,5", page=2)]
    facts, denominator, notices = merge_units(records, 1000)
    assert merge_units(records[::-1], 1000) == (facts, denominator, notices)
    assert denominator == 10000
    assert not notices
    assert {f.normalized_value.numerator for f in facts if isinstance(f.normalized_value, MeaFraction)} == {
        125, 9875,
    }
    assert all(f.normalized_value.denominator == denominator for f in facts if isinstance(f.normalized_value, MeaFraction))


@pytest.mark.parametrize("printed", ["ein Drittel", "1/3", "1001/1000", "1/0", "0,0000000001/1.000"])
def test_invalid_or_inexact_shares_keep_the_unit_and_printed_text(printed):
    facts, denominator, notices = merge_units([_unit(share=printed)], 1000)
    assert denominator == 1000
    assert {f.field for f in facts} == {"number", "usage_type"}
    assert printed in notices[facts[0].subject_key]


@pytest.mark.parametrize(("printed", "expected"), [
    ("50 %", PercentageValue(kind="PERCENTAGE", value="50")),
    ("1/6", FractionValue(kind="FRACTION", numerator=1, denominator=6)),
])
def test_cost_formula_shares_use_the_same_reader(printed, expected):
    assert allocation_share(TextValue(kind="TEXT", value=printed)) == expected


def test_only_decimals_with_a_percent_unit_become_percentages():
    decimal = DecimalValue(kind="DECIMAL", value="12.50")
    assert allocation_share(decimal) == decimal
    assert allocation_share(decimal.model_copy(update={"unit": "%"})) == PercentageValue(
        kind="PERCENTAGE", value="12.5"
    )


def test_overlapping_batches_and_doubled_pages_preserve_the_same_units_and_sources():
    first = [_unit(location="Erdgeschoss links"), _unit("2", "45/100")]
    second = [_unit("１", "45/100", 2, location="Erdgeschoß, links"), _unit("2", page=2)]
    third = [_unit("G1", "100/1000", 3, usage_type="STELLPLATZ")]
    expected = merge_units(first + second + third, 1000)
    facts, denominator, notices = expected
    assert denominator == 1000
    assert not notices
    assert {f.subject_key for f in facts} == {"unit:1", "unit:2", "unit:G1"}
    assert len(facts) == 10
    for fact in facts:
        assert {e.pdf_page for e in fact.evidence} == ({3} if fact.subject_key == "unit:G1" else {1, 2})
    for batches in permutations([first, second, third]):
        assert merge_units([record for batch in batches for record in batch + batch], 1000) == expected


@pytest.mark.parametrize("other", ["Obergeschoss links", "Erdgeschoss rechts", "Erdgeschoss links mit Galerie"])
def test_different_locations_remain_alternatives(other):
    facts, _, _ = merge_units([_unit(location="Erdgeschoss links"), _unit(location=other)], 1000)
    assert {f.raw_value for f in facts if f.field == "location"} == {"Erdgeschoss links", other}


def test_same_number_different_kinds_or_building_parts_keep_separate_subjects():
    records = [
        _unit(building_part="Haus A"),
        _unit(building_part="Haus B"),
        _unit(usage_type="STELLPLATZ"),
        _unit(),
    ]
    facts, _, _ = merge_units(records, 1000)
    assert {f.subject_key for f in facts} == {f"unit:1#{index}" for index in range(1, 5)}
    assert merge_units(records[::-1], 1000)[0] == facts


def test_a_readable_share_wins_and_equal_areas_and_building_parts_collect_sources():
    records = [
        _unit(share="[unreadable]", building_part="Haus, A", area=DecimalValue(kind="DECIMAL", value="50.0")),
        _unit(page=2, building_part="Haus A", area=DecimalValue(kind="DECIMAL", value="50")),
        _unit(page=3, share="100/1000"),
    ]
    facts, _, notices = merge_units(records, 1000)
    assert not notices
    assert {f.subject_key for f in facts} == {"unit:1"}
    assert {f.normalized_value.numerator for f in facts if isinstance(f.normalized_value, MeaFraction)} == {100, 450}
    for field in ("area", "building_part"):
        assert [[source.pdf_page for source in f.evidence] for f in facts if f.field == field] == [[1, 2]]


def test_unreadable_numbers_keep_every_row_in_one_answer():
    records = [
        _unit("[unreadable]"),
        _unit("[unreadable]", "45/100"),
        _unit("[unreadable]", "100/1000"),
        _unit("[unreadable]", page=2),
    ]
    facts, _, _ = merge_units(records, 1000)
    assert len({f.subject_key for f in facts}) == 4
    assert all(f.field != "number" for f in facts)


def test_assignments_and_rules_follow_the_unique_printed_unit_number():
    facts, _, _ = merge_units([_unit("G1")], 1000)
    assignment = FactPayload(
        subject_key="assignment:1", field="unit_subject_key", raw_value="unit:g1",
        normalized_value=TextValue(kind="TEXT", value="unit:g1"), confidence=1, evidence=facts[0].evidence,
    )
    rule = RulePayload(
        subject_key="rule:1", title="Kosten", topic="Kosten", summary="Kosten",
        scope=RuleScope(unit_subject_keys=["unit:g1", "unit:X"]), effect=RuleEffect(),
        evidence=facts[0].evidence, confidence=1, clarification_needed=False,
    )
    output = resolve_unit_references(ReconciliationOutput(facts=[*facts, assignment], rules=[rule]))
    assert output.facts[-1].normalized_value == TextValue(kind="TEXT", value="unit:G1")
    assert output.rules[0].scope.unit_subject_keys == ["unit:G1", "unit:X"]


@pytest.mark.parametrize("mode,code,severity", [("NEW_PROPERTY", "MEA_TOTAL_INVALID", "BLOCKER"),
                                                ("EXISTING_PROPERTY", "MEA_TOTAL_STATUS_UNKNOWN", "WARNING")])
def test_mode_controls_totals_and_recheck_rebuilds_original_readings(mode, code, severity):
    from app.declarations.pipeline import _assemble_reconciliation
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput
    from app.declarations.validation import validate_reconciliation

    first = _unit()
    core = CoreExtractionOutput(units=[first, _unit("G1", "100", usage_type="STELLPLATZ")], facts=[dict(
        subject_key="property", field="mea_denominator", raw_value="1.000",
        normalized_value={"kind": "INTEGER", "value": 1000}, confidence=1, evidence=first.evidence)])
    answer = ReconciliationAnswer(facts=[], rules=[])
    output, invalid = _assemble_reconciliation(core, answer, mode)
    assert not invalid
    issue, = validate_reconciliation(output, {"deed": 2}, 1000)
    assert (issue.code, issue.severity, issue.subject_key) == (code, severity, None)
    assert issue.message == "Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 550 von 1.000 Miteigentumsanteilen, 450 fehlen."
    recheck = TargetedRecheckOutput(units=[first, _unit("2"), _unit(page=2)])
    output, invalid = _assemble_reconciliation(core, answer, mode, recheck)
    assert not invalid and not validate_reconciliation(output, {"deed": 2}, 1000)
    assert sorted(f.normalized_value.numerator for f in output.facts if f.field == "mea") == [100, 450, 450]
    recheck.units.append(_unit("2", "451"))
    output, _ = _assemble_reconciliation(core, answer, mode, recheck)
    conflicts = validate_reconciliation(output, {"deed": 2}, 1000)
    assert "CONFLICTING_FACT_ALTERNATIVES" in {i.code for i in conflicts}
    assert all("größer" not in issue.message and "Es fehlen" not in issue.message for issue in conflicts)
    core.units = []
    output, _ = _assemble_reconciliation(core, answer, mode)
    issue, = validate_reconciliation(output, {"deed": 2}, 1000)
    assert issue.message == "Es wurden keine Einheiten erkannt. Von 1.000 Miteigentumsanteilen ist keiner zugeordnet."


@pytest.mark.parametrize("shares,invalid", [(["50 %"]*2, False), (["1/6"]*6, False),
                                             (["nach Verbrauch"], True), (["50 %", "1/2"], True)])
def test_printed_cost_shares_are_checked_together(shares, invalid):
    from app.declarations.validation import validate_allocation_formulas

    rule = RulePayload(subject_key="rule:1", title="Kosten", topic="Kosten", summary="Kosten", scope={},
                       effect={"allocation_formula": {"declared_complete": True, "parts": [
                           {"basis": "A", "label": "A", "share": {"kind": "TEXT", "value": share}} for share in shares]}},
                       evidence=_unit().evidence, confidence=1, clarification_needed=False)
    assert [issue.code for issue in validate_allocation_formulas([rule])] == (["ALLOCATION_SHARE_TYPE_INVALID"] if invalid else [])


def test_unreadable_share_is_only_a_warning_for_a_matched_unit():
    from types import SimpleNamespace
    from uuid import uuid4
    from app.declarations.pipeline import _assemble_reconciliation, _candidate_drafts
    from app.declarations.schemas import CoreExtractionOutput, DocumentInventoryOutput, ReconciliationAnswer, TargetedRecheckOutput

    core = CoreExtractionOutput(units=[_unit(share="[unreadable]", building_part="A")], facts=[])
    answer = ReconciliationAnswer(facts=[], rules=[])
    output, issues = _assemble_reconciliation(core, answer, "EXISTING_PROPERTY")
    inventory = DocumentInventoryOutput(documents=[dict(document_key="deed", document_type="DECLARATION", title="Teilung")])
    for matches, severity in [([], "BLOCKER"), ([SimpleNamespace(number="1", building_part="A", usage_type="WOHNUNG")], "WARNING")]:
        drafts, notices = _candidate_drafts(SimpleNamespace(mode="EXISTING_PROPERTY"), inventory, output, issues,
                                            {"deed": uuid4()}, None, matches)
        notice, = notices
        assert (notice.code, notice.severity) == ("MEA_VALUE_TYPE_INVALID", severity)
        assert notice.candidate_stable_key in {draft.stable_key for draft in drafts}
        assert all(draft.field_key != "mea" for draft in drafts)
    output, issues = _assemble_reconciliation(core, answer, "EXISTING_PROPERTY", TargetedRecheckOutput(units=[_unit()]))
    assert not issues and sum(f.field == "mea" for f in output.facts) == 1


def test_fixture_unit_set_survives_batch_boundaries_and_reconciliation():
    import json
    from pathlib import Path
    from app.declarations.pipeline import _assemble_reconciliation, _merge_core, _serialize_provider_request
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer

    fixture = json.loads((Path(__file__).parent / "fixtures/declaration_eval_cases.json").read_text())
    records = [_unit(page=i, **row) for i, row in enumerate(fixture["fixed_core_contract"]["unit_readings"], 1)]
    denominator = dict(subject_key="property", field="mea_denominator", raw_value="1.000", confidence=1,
                       normalized_value={"kind": "INTEGER", "value": 1000}, evidence=records[0].evidence)
    answer = ReconciliationAnswer(facts=[denominator | {"normalized_value": {"kind": "INTEGER", "value": 2000}}], rules=[])
    for split in range(1, len(records)):
        for batches in permutations([records[:split + 1], records[split:]]):
            core = _merge_core([CoreExtractionOutput(units=batch, facts=[denominator]) for batch in batches])
            assert "units" not in json.loads(_serialize_provider_request("reconcile", core=core))["core"]
            output, issues = _assemble_reconciliation(core, answer, "NEW_PROPERTY")
            assert not issues
            assert [fact.normalized_value.value for fact in output.facts if fact.field == "mea_denominator"] == [1000]
            assert [(fact.subject_key, fact.normalized_value.numerator) for fact in output.facts if fact.field == "mea"] == [
                ("unit:1", 450), ("unit:2", 450), ("unit:G1", 100),
            ]
            location, = [fact for fact in output.facts if fact.subject_key == "unit:2" and fact.field == "location"]
            assert location.raw_value == "Obergeschoss"
            assert {source.pdf_page for source in location.evidence} == {2, 3}


def test_only_passage_that_supplies_location_is_preferred_at_approval():
    from types import SimpleNamespace
    from uuid import uuid4
    from app.declarations.approval import _validated_evidence, projected_fact_evidence
    from app.declarations.pipeline import _unit_evidence

    document = uuid4()
    location = _unit(location="Obergeschoss")
    location.evidence[0].quote = "Wohnung im Obergeschoss"
    facts, _, _ = merge_units([_unit(), location], 1000)
    citations = _unit_evidence(facts, {"deed": document})
    validated = _validated_evidence(None, citations, {document: SimpleNamespace(page_count=1)})
    assert len(validated) == 2
    (_, source), = projected_fact_evidence("location", {"kind": "TEXT", "value": "Obergeschoss"}, validated)
    assert source.quote == "Wohnung im Obergeschoss"


def test_recheck_rescales_the_declared_denominator_and_keeps_conflicting_declarations():
    from app.declarations.pipeline import _assemble_reconciliation, _declared_denominator
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput
    from app.declarations.validation import validate_reconciliation

    first = _unit(share="500/1.000")
    declared = dict(subject_key="property", field="mea_denominator", raw_value="1.000",
                    normalized_value={"kind": "INTEGER", "value": 1000}, confidence=1, evidence=first.evidence)
    core = CoreExtractionOutput(units=[first], facts=[declared])
    answer = ReconciliationAnswer(facts=[], rules=[])
    recheck = TargetedRecheckOutput(units=[_unit("2", "12,5/1.000"), _unit("3", "487,5/1.000")])
    output, issues = _assemble_reconciliation(core, answer, "NEW_PROPERTY", recheck)
    assert not issues and _declared_denominator(output) == 10_000
    assert sorted(f.normalized_value.numerator for f in output.facts if f.field == "mea") == [125, 4875, 5000]
    assert not validate_reconciliation(output, {"deed": 1}, _declared_denominator(output))
    recheck.facts = [core.facts[0].model_copy(deep=True)]
    recheck.facts[0].normalized_value.value = 2000
    output, _ = _assemble_reconciliation(core, answer, "NEW_PROPERTY", recheck)
    assert _declared_denominator(output) is None
    assert "MEA_DECLARED_DENOMINATOR_INVALID" in {i.code for i in validate_reconciliation(output, {"deed": 1}, None)}


@pytest.mark.parametrize("mode", ["NEW_PROPERTY", "EXISTING_PROPERTY"])
def test_unreadable_share_cannot_hide_an_excess_or_make_alternatives_additive(mode):
    from app.declarations.pipeline import _assemble_reconciliation
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer
    from app.declarations.validation import validate_reconciliation

    first = _unit(share="600/1.000")
    core = CoreExtractionOutput(units=[first, _unit("2", "600/1.000"), _unit("3", "[unreadable]")], facts=[])
    answer = ReconciliationAnswer(facts=[], rules=[])
    output, invalid = _assemble_reconciliation(core, answer, mode)
    assert [(issue.code, issue.subject_key) for issue in invalid] == [("MEA_VALUE_TYPE_INVALID", "unit:3")]
    issue, = validate_reconciliation(output, {"deed": 1}, 1000)
    assert (issue.code, issue.severity) == ("MEA_TOTAL_INVALID", "BLOCKER")
    assert issue.message == "Die Summe der Miteigentumsanteile ist größer als der erklärte Nenner."

    core.units[1] = _unit("1", "500/1.000")
    output, _ = _assemble_reconciliation(core, answer, mode)
    conflicts = validate_reconciliation(output, {"deed": 1}, 1000)
    assert "CONFLICTING_FACT_ALTERNATIVES" in {issue.code for issue in conflicts}
    assert all("größer" not in issue.message for issue in conflicts)


@pytest.mark.parametrize("status", ["COMPLETE", "UNKNOWN"])
def test_one_missing_share_and_excess_totals(status):
    from app.declarations.share_total import ShareState, UnitShare, share_total

    def total(*shares):
        return share_total(ShareState(
            new=status == "COMPLETE", units=tuple(UnitShare(str(i), (n, 1000)) for i, n in enumerate(shares)),
            denominator=1000, sev=False, complete=False, changed=True, units_read=True, read=True,
        ))

    short = total(999)
    assert short.message == "Es fehlen Einheiten: Erfasst ist 1 Einheit mit 999 von 1.000 Miteigentumsanteilen, 1 fehlt."
    excess = total(999, 2)
    assert (excess.code, excess.severity) == ("MEA_TOTAL_INVALID", "BLOCKER")
    assert excess.message == "Die Summe der Miteigentumsanteile ist größer als der erklärte Nenner."


@pytest.mark.parametrize("counts", [(3,), (3, 3), (2, 3)])
def test_unreadable_numbers_keep_maximum_equal_rows_across_answers(counts):
    from app.declarations.pipeline import _assemble_reconciliation, _merge_core
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput

    def rows(page, count):
        return [_unit("[unreadable]", "50/1.000", page, usage_type="STELLPLATZ") for _ in range(count)]

    core = _merge_core([CoreExtractionOutput(units=rows(i, n), facts=[]) for i, n in enumerate(counts, 1)])
    answer = ReconciliationAnswer(facts=[], rules=[])
    for check in (None, TargetedRecheckOutput(units=rows(3, 3))):
        output, _ = _assemble_reconciliation(core, answer, "NEW_PROPERTY", check)
        assert len([f for f in output.facts if f.field == "mea"]) == 3


def test_unreadable_number_missing_location_normalizes_to_empty_not_eg():
    from app.declarations.pipeline import _assemble_reconciliation
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput

    core = CoreExtractionOutput(units=[_unit("[unreadable]", location="EG")], facts=[])
    check = TargetedRecheckOutput(units=[_unit("[unreadable]")])
    output, _ = _assemble_reconciliation(core, ReconciliationAnswer(facts=[], rules=[]), "NEW_PROPERTY", check)
    assert len({f.subject_key for f in output.facts}) == 2
