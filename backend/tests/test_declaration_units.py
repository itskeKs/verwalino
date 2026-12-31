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
    notice, = notices
    assert notice.subject_key == facts[0].subject_key and printed in notice.message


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


@pytest.mark.parametrize("other", ["Obergeschoss links", "Erdgeschoss rechts", "Erdgeschoss links mit Galerie", "Erdgeschoss [unreadable]"])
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


UNREADABLE = "[unreadable]"


def _garage(page, share="50/1.000", number=UNREADABLE, **fields):
    return _unit(number, share, page, usage_type="STELLPLATZ", **fields)


def _pages(count, document="deed", text="Text"):
    from app.declarations.provider import PageInput

    return [PageInput(document_key=document, pdf_page=page, text=text, quality=1.0) for page in range(1, count + 1)]


def _answers(rows, pages, *, max_pages=20, max_chars=80_000, overlap=True):
    """Every request gets the rows of its pages, each with the sources that lie on these pages."""
    from app.declarations.batching import PageBatcher
    from app.declarations.pipeline import _with_unit_reading
    from app.declarations.schemas import CoreExtractionOutput

    answers = []
    for batch in PageBatcher(max_pages, max_chars, overlap=overlap).batch(pages):
        given = {(page.document_key, page.pdf_page) for page in batch.pages}
        units = []
        for row in rows:
            sources = [source for source in row.evidence if (source.document_key, source.pdf_page) in given]
            if sources and sources[-1] == row.evidence[-1]:
                units.append(row.model_copy(update={"evidence": sources}))
        answers.append(_with_unit_reading(CoreExtractionOutput(units=units, facts=[]), batch))
    return answers


def _merged(answers, reread=()):
    """The fields of every unit by its subject, the notices and the unit facts."""
    from app.declarations.pipeline import _assemble_reconciliation, _merge_core, _merge_rechecks
    from app.declarations.schemas import CoreExtractionOutput, ReconciliationAnswer, TargetedRecheckOutput

    declared = dict(subject_key="property", field="mea_denominator", raw_value="1.000", confidence=1,
                    normalized_value={"kind": "INTEGER", "value": 1000},
                    evidence=[EvidencePayload(document_key="deed", pdf_page=1, quote="1.000")])
    core = _merge_core([*answers, CoreExtractionOutput(units=[], facts=[declared])])
    check = _merge_rechecks([
        TargetedRecheckOutput(units=answer.units) for answer in reread
    ]) if reread else None
    output, notices = _assemble_reconciliation(core, ReconciliationAnswer(facts=[], rules=[]), "NEW_PROPERTY", check)
    facts = [fact for fact in output.facts if fact.subject_key.startswith("unit:")]
    units = {}
    for fact in facts:
        value = fact.normalized_value
        units.setdefault(fact.subject_key, {})[fact.field] = getattr(value, "value", getattr(value, "numerator", None))
    return units, notices, sorted(fact.model_dump_json() for fact in facts)


def _read(answers, reread=()):
    """The units, each as (number, share, location), the notices and the unit facts."""
    units, notices, facts = _merged(answers, reread)
    shown = sorted(
        (unit.get("number", ""), unit.get("mea", 0), unit.get("location", "")) for unit in units.values()
    )
    return shown, notices, facts


LAYOUTS = {
    "pages far apart": [_unit("1", "850/1.000", 2), *(_garage(page) for page in (3, 24, 25))],
    "twenty on one page and thirty on the last": [
        _unit("1", "850/1.000", 2), *[_garage(5, "1/1.000")] * 20, *[_garage(30, "1/1.000")] * 30,
    ],
    "equal rows on the overlap page": [*[_garage(20)] * 3, _garage(19), _garage(21)],
    "mixed rows on the overlap page": [
        _garage(20), _garage(20, location="EG"), _garage(20, "100/1.000"), _garage(20, number="G1"),
        _garage(20, number="Garage"), _garage(20, number="Garage"), _garage(20, number="G [unreadable]"), _garage(20, number="-"),
    ],
    "a heading on an earlier page": [
        _garage(page, evidence=[EvidencePayload(document_key="deed", pdf_page=source, quote="Stellplatz")
                                for source in (page - 1, page)]) for page in (3, 10, 10, 20, 21, 30)
    ],
}


@pytest.mark.parametrize("max_pages", [3, 10, 20])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_units_without_a_number_do_not_depend_on_the_batch_size(layout, max_pages):
    rows, pages = LAYOUTS[layout], _pages(30)
    expected, _, whole = _read(_answers(rows, pages, max_pages=30))
    units, notices, facts = _read(_answers(rows, pages, max_pages=max_pages))
    assert len(units) == len(rows)
    assert units == expected and not notices
    if layout != "a heading on an earlier page":  # The answer that starts on the row's page cannot cite the heading.
        assert facts == whole


def test_every_small_layout_survives_every_batch_size():
    from itertools import combinations_with_replacement

    pages = _pages(30)
    kinds = [{}, {"location": "EG"}, {"share": "100/1.000"}, {"number": "Garage"}]
    cells = [_garage(page, **kind) for page in (1, 3, 5, 10, 19, 20, 21, 30) for kind in kinds]
    for rows in combinations_with_replacement(cells, 2):
        expected = _read(_answers(rows, pages, max_pages=30))
        assert len(expected[0]) == 2
        for max_pages in (3, 10, 20):
            assert _read(_answers(rows, pages, max_pages=max_pages)) == expected


@pytest.mark.parametrize("number", [UNREADABLE, "G [unreadable]", "G?", "G…", "CIVIC", "-", "–", " ", "Garage", "TG", "o. Nr.", "k. A."])
def test_rows_of_one_answer_are_never_merged_without_a_complete_number(number):
    for shares in (["10/1.000"] * 3, ["10/1.000", "12/1.000"]):
        units, notices, _ = _read(_answers([_garage(2, share, number) for share in shares], _pages(3)))
        assert [share for _, share, _ in units] == [int(share.split("/")[0]) for share in shares]
        assert not notices
        named = any(character.isalpha() for character in number) and number not in {UNREADABLE, "G [unreadable]", "G?", "G…"}
        assert {printed for printed, _, _ in units} == {number if named else ""}


@pytest.mark.parametrize("number", ["1", "1a", "G1", "1/2", "A", "(B)", "IV", "WE A", "Haus II", "TG-A", "Haus MD", "CM"])
def test_a_complete_number_is_matched_on_every_page(number):
    units, notices, _ = _read(_answers([_garage(2, number=number), _garage(28, number=number)], _pages(30)))
    assert units == [(number, 50, "")] and not notices


def _doubted(notices):
    """The units with the notice that names the page and asks for the duplicate."""
    found = [notice for notice in notices if notice.code == "UNIT_READINGS_DIFFER"]
    for notice in found:
        assert notice.severity == "WARNING" and f"Seite {notice.pdf_page} " in notice.message
        assert "Lehnen Sie einen doppelten Vorschlag ab oder korrigieren Sie die Angaben." in notice.message
    return sorted(notice.subject_key for notice in found)


@pytest.mark.parametrize("core,check,units", [
    ({}, {"number": "G1"}, [("", 50, ""), ("G1", 50, "")]),
    ({"share": UNREADABLE}, {}, [("", 0, ""), ("", 50, "")]),
    ({}, {"location": "Hof"}, [("", 50, ""), ("", 50, "Hof")]),
    ({"location": "Hof"}, {"number": "G1"}, [("", 50, "Hof"), ("G1", 50, "")]),
    ({"location": "Hof [unreadable]"}, {"number": "G1", "location": "Hof, links"}, [("", 50, "Hof [unreadable]"), ("G1", 50, "Hof, links")]),
    ({"location": "Hof, [unreadable]"}, {"number": "G1", "location": "Hof, links"}, [("", 50, "Hof, [unreadable]"), ("G1", 50, "Hof, links")]),
    ({"number": "G [unreadable]"}, {"number": "G1"}, [("", 50, ""), ("G1", 50, "")]),
    ({"number": "[unreadable]1"}, {"number": "G1"}, [("", 50, ""), ("G1", 50, "")]),
    ({"number": "[unreadable]1"}, {"number": "G [unreadable]"}, [("", 50, ""), ("", 50, "")]),
    ({"number": "Garage"}, {"number": "G1"}, [("G1", 50, ""), ("Garage", 50, "")]),
    ({"number": "G1"}, {}, [("", 50, ""), ("G1", 50, "")]),
    ({"number": "G1", "share": "fünfzig"}, {}, [("", 50, ""), ("G1", 0, "")]),
])
def test_a_recheck_that_reads_more_or_less_shows_both_rows_with_a_notice(core, check, units):
    """Nothing says which unit an incomplete reading belongs to, so no card gets a field from another one."""
    pages = _pages(3)
    found, notices, facts = _read(_answers([_garage(2, **core)], pages), _answers([_garage(2, **check)], pages[1:2], overlap=False))
    assert found == units
    assert len(_doubted(notices)) == 2


def test_rows_stated_alike_by_two_answers_are_one_unit_with_both_sources():
    """Two spellings of one value are the same statement, and equal rows of one answer stay two units."""
    pages = _pages(3)
    first = _garage(2, "50/1.000", "G [unreadable]", location="Hof, links")
    again = _garage(2, "5/100", "g [unreadable]", location="Hof links")
    units, notices, facts = _read(_answers([first] * 2, pages), _answers([again] * 2, pages[1:2], overlap=False))
    assert units == [("", 50, "Hof links")] * 2 and not notices
    assert all("Einheit G [unreadable]" in fact and "Einheit g [unreadable]" in fact for fact in facts)


def test_a_row_that_differs_from_three_readings_of_it_stays_apart_from_each():
    pages = _pages(2)
    first = _answers([_garage(2, location="Hof [unreadable]")], pages)
    second = _answers([_garage(2, location="Hof links")], pages)
    third = _answers([_garage(2, number="G1", location="Hof rechts")], pages)
    units, notices, _ = _read(first + second, third)
    assert len(units) == 3
    # The incomplete location fits both others, so G1 is in doubt as well.
    assert len(_doubted(notices)) == 3


def test_a_recheck_of_several_rows_joins_none_of_them_by_guessing():
    pages, again = _pages(3), _pages(3)[1:2]
    core = _answers([_garage(2)] * 3 + [_garage(3)], pages)
    # Which number belongs to which of the three equal rows is not known. The row on page 3 is read once.
    units, notices, _ = _read(core, _answers([_garage(2, number=f"G{i}") for i in (1, 2, 3)], again))
    assert [number for number, _, _ in units] == ["", "", "", "", "G1", "G2", "G3"]
    assert _doubted(notices) == ["unit:G1", "unit:G2", "unit:G3", *(f"unit:[unreadable]#{i}" for i in (1, 2, 3))]
    # Equal rows count as often as the answer that lists most of them.
    for count in (1, 2, 3, 4):
        units, notices, _ = _read(core, _answers([_garage(2)] * count, again))
        assert len(units) == max(count, 3) + 1
        assert len(_doubted(notices)) == (max(count, 3) if count != 3 else 0)


@pytest.mark.parametrize("core,check,doubted", [
    # What the answers state tells the units apart, so only the row without a number can be the duplicate.
    ([{}], [{"number": "G1", "share": "60/1.000"}], ["[unreadable]"]),
    ([{"number": "G [unreadable]"}], [{"number": "S1"}], ["[unreadable]"]),
    ([{"number": "1 [unreadable]"}], [{"number": "21"}], ["[unreadable]"]),
    ([{"location": "EG"}], [{"location": "OG"}], ["[unreadable]#1", "[unreadable]#2"]),
    # Nothing says which floor belongs to which number.
    ([{"location": "EG"}, {"location": "OG"}], [{"number": "G1"}, {"number": "G2"}],
     ["G1", "G2", "[unreadable]#1", "[unreadable]#2"]),
    # The answer with the row without a number lists G1 as well, so this row is not G1.
    ([{"number": "G1"}, {}], [{"number": "G1"}, {"number": "G2"}], ["G2", "[unreadable]"]),
])
def test_readings_that_differ_are_both_shown_with_a_notice(core, check, doubted):
    pages = _pages(3)
    units, notices, _ = _merged(_answers([_garage(2, **row) for row in core], pages),
                                _answers([_garage(2, **row) for row in check], pages[1:2], overlap=False))
    assert len(units) == len(core) + len(check) - ({"number": "G1"} in core)
    assert _doubted(notices) == [f"unit:{unit}" for unit in doubted] and set(_doubted(notices)) <= set(units)
    assert {(notice.document_key, notice.pdf_page) for notice in notices} == {("deed", 2)}


def test_the_heading_page_of_a_numbered_row_counts_for_the_notice():
    pages = _pages(3)
    parts = _answers([_garage(2, number="G1")], _pages(2, text="x" * 900)[1:], max_chars=500)
    heading = _garage(3, number="G1", evidence=[
        EvidencePayload(document_key="deed", pdf_page=page, quote="Stellplatz") for page in (2, 3)
    ])
    units, notices, _ = _read(parts + _answers([heading], pages), _answers([_garage(2)], pages))
    assert len(units) == 2
    assert _doubted(notices) == ["unit:G1", "unit:[unreadable]"]


def test_a_heading_shared_by_two_requests_puts_nothing_in_doubt():
    """Page 3 ends one request and starts the next one, whose rows on page 4 cite the heading on page 3."""
    rows = [_garage(3), _garage(3, number="G1"), *(
        _garage(4, number=number, evidence=[
            EvidencePayload(document_key="deed", pdf_page=page, quote="Stellplatz") for page in (3, 4)
        ]) for number in (UNREADABLE, "G2")
    )]
    units, notices, _ = _read(_answers(rows, _pages(5), max_pages=3))
    assert len(units) == 4 and not notices


def test_a_row_without_a_place_or_on_a_page_read_in_parts_is_never_joined():
    pages, again = _pages(3), _pages(3)[1:2]
    elsewhere = _answers([_garage(2)], again)
    elsewhere[0].units[0].evidence[0].pdf_page = 9
    units, notices, _ = _read(_answers([_garage(2)], pages), elsewhere)
    assert len(units) == 2 and len(_doubted(notices)) == 2
    first = _answers([_garage(2)], pages)
    first[0].units[0].evidence[0].pdf_page = 8
    units, notices, _ = _read(first, elsewhere)
    assert len(units) == 2 and len(_doubted(notices)) == 2

    parts = _answers([_garage(2)], [pages[0], *_pages(2, text="x" * 900)[1:], pages[2]], max_pages=2, max_chars=500)
    assert len([answer for answer in parts if answer.units]) > 1
    units, notices, _ = _read(parts)
    assert len(units) > 1 and len(_doubted(notices)) == len(units)


def _read_three_times(first, second, again):
    """Page 3 lies in two core requests and in the recheck. Each argument is what one of the three answers lists."""
    pages = _pages(5)
    rows = [[_garage(3, **row) for row in answer] for answer in (first, second, again)]
    return [
        _answers(rows[0], pages, max_pages=3)[0], _answers(rows[1], pages, max_pages=3)[1],
        *_answers(rows[2], pages[2:3], overlap=False),
    ]


@pytest.mark.parametrize("answers,noticed", [
    # One answer lists any two of the units, but none lists all three.
    ([["EG", "OG"], ["OG", "DG"], ["EG", "DG"]], 3),
    # Every answer lists the first floor.
    ([["EG", "OG"], ["OG", "DG"], ["EG", "OG", "DG"]], 2),
    ([["EG", "OG"], ["OG", "EG"], ["EG", "OG"]], 0),
])
def test_a_row_that_an_answer_for_its_page_does_not_list_has_a_notice(answers, noticed):
    *core, again = _read_three_times(*[[{"location": floor} for floor in answer] for answer in answers])
    units, notices, _ = _read(core, [again])
    assert [location for _, _, location in units] == sorted({floor for answer in answers for floor in answer})
    assert len(_doubted(notices)) == noticed


def test_a_row_that_every_answer_states_alike_can_still_be_the_numbered_unit_of_another_answer():
    pages, again = _pages(3), _pages(3)[1:2]
    # The first answer reads G1 and not G2, the second one G2 and not G1. Each has one row without number and share.
    lost = {"share": UNREADABLE}
    units, notices, _ = _merged(
        _answers([_garage(2, "100/1.000", "G1"), _garage(2, **lost)], pages), _answers([_garage(2, **lost), _garage(2, number="G2")], again),
    )
    assert {key: unit.get("mea") for key, unit in units.items()} == {"unit:G1": 100, "unit:G2": 50, "unit:[unreadable]": None}
    assert _doubted(notices) == sorted(units)


@pytest.mark.parametrize("share,noticed", [(None, 0), ("60/1.000", 0), ("50/1.000", 4)])
def test_complete_numbers_are_units_of_their_own_unless_a_row_without_a_number_can_be_one_of_them(share, noticed):
    """Every answer leaves out one of three numbers. A fourth row is on every list."""
    numbered = [[{"number": number} for number in answer] for answer in (("G1", "G2"), ("G2", "G3"), ("G1", "G3"))]
    *core, again = _read_three_times(*[[*answer, *([{"share": share}] if share else [])] for answer in numbered])
    units, notices, _ = _read(core, [again])
    assert [number for number, _, _ in units] == [*([""] if share else []), "G1", "G2", "G3"]
    assert len(_doubted(notices)) == noticed


def test_a_numbered_unit_gets_no_field_from_a_row_without_a_number():
    """The second answer reads one garage in the yard. It is G0 or the G1 that this answer does not list."""
    *core, again = _read_three_times(
        [{"number": "G1", "share": UNREADABLE}, {"number": "G0"}],
        [{"number": "Garage", "location": "Hof"}, {"number": "G2", "share": UNREADABLE}],
        [{"number": "G0", "share": UNREADABLE}, {"number": "G [unreadable]", "share": "100/1.000", "location": "Hof"}],
    )
    units, notices, _ = _merged(core, [again])
    assert {key for key, unit in units.items() if "location" in unit} == {"unit:Garage", "unit:[unreadable]"}
    assert _doubted(notices) == ["unit:G0", "unit:G1", "unit:G2", "unit:Garage", "unit:[unreadable]"]


def _noisy(random, unit):
    """One reading of a unit. Each field is complete, read in part or not at all, and nothing it states is false."""
    number, share, location = unit["number"], unit["mea"], unit["location"]
    clear = random.choice((0.4, 0.8))
    if random.random() > clear:
        number = random.choice((
            UNREADABLE, "-", f"{number[0]} {UNREADABLE}", f"{number[0]}?", f"{UNREADABLE}{number[-1]}",
            *(() if number.isdigit() else ("Garage",)),
        ))
    printed = f"{share}/1.000"
    if random.random() > clear:
        printed = random.choice((UNREADABLE, f"{str(share)[0]}{UNREADABLE}/1.000", f"{share // 10}/100"))
    if random.random() > clear:
        location = random.choice((None, UNREADABLE, f"{location[0]}{UNREADABLE}", f"{UNREADABLE} {location.split()[-1]}"))
    return dict(number=number, share=printed, location=location)


def test_noisy_readings_of_a_page_lose_no_unit_and_state_nothing_wrong_without_a_notice():
    import re
    from random import Random

    def fits(card, unit):
        """Whether every value of the card is true of the unit."""
        for field, value in card.items():
            true = unit[field]
            if field == "location":
                true, value = (text.replace(",", "").casefold() for text in (true, value))
                part = ".*".join(re.escape(piece.strip()) for piece in value.split(UNREADABLE))
                if not re.fullmatch(part, true):
                    return False
            elif value != true and not (field == "number" and value == "Garage" and not true.isdigit()):
                return False
        return True

    def each_has_its_own(rows, units, matches):
        return not rows or any(
            matches(rows[0], unit) and each_has_its_own(rows[1:], units[:i] + units[i + 1:], matches)
            for i, unit in enumerate(units)
        )

    random = Random(1594)
    differing = 0
    for index in range(3000):
        prefix = random.choice(("1", "S", "G"))
        true = [{"number": f"{prefix}{i}", "usage_type": "STELLPLATZ", "mea": random.choice((50, 50, 100)),
                 "location": random.choice(("EG", "OG", "Hof links", "Hof, rechts"))} for i in range(1, random.randint(2, 5))]
        # Two core requests share the page, a recheck reads it again, or both.
        read = _read_three_times(*[[_noisy(random, unit) for unit in random.sample(true, len(true))] for _ in range(3)])
        answers = [read[i] for i in ((0, 1), (0, 2), (0, 1, 2))[index % 3]]
        units, notices, facts = _merged(answers[:-1], answers[-1:])
        marked = set(_doubted(notices))
        assert all(any(fits(card, unit) for unit in true) for card in units.values()), (true, units)
        assert each_has_its_own(true, list(units.values()), lambda unit, card: fits(card, unit)), (true, units)
        clear = [unit for subject, unit in units.items() if subject not in marked]
        assert each_has_its_own(clear, true, fits), (true, units, marked)
        assert (len(units) > len(true)) == bool(marked)
        differing += bool(marked)
        if index % 10 == 0:
            for order in permutations(answers):
                assert _merged(order) == (units, notices, facts)
    assert 0 < differing < 3000  # Both kinds are in the set.


def test_every_core_request_keeps_which_pages_it_was_given():
    import ast
    from pathlib import Path

    def calls(tree, name):
        return [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                and name in {getattr(node.func, "id", None), getattr(node.func, "attr", None)}]

    def core_requests(tree):
        return [node.lineno for node in calls(tree, "_call")
                if isinstance(node.args[0], ast.Constant) and node.args[0].value == "extract_core"]

    found = 0
    for path in (Path(__file__).resolve().parents[1] / "app").rglob("*.py"):
        tree = ast.parse(path.read_text())
        kept = [line for call in calls(tree, "_with_unit_reading") for line in core_requests(call)]
        assert sorted(core_requests(tree)) == sorted(kept), path
        found += len(kept)
    assert found == 2  # The import and the live evaluation.
