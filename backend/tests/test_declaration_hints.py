"""Exercise the German instructions independently of the hint generators."""

import re
from decimal import Decimal
from itertools import product
from types import SimpleNamespace

import pytest

from app.declarations.settlement import (
    LIVE_SETTLEMENTS, EffectiveGraph, PropertyScale, accept_refusal, has_conflict, open_issues, settlement_hint,
)
from app.services.declaration_review_service import _evaluated_issue
from tests.test_declaration_settlement import competing_denominator, issue, proposal, rule, scale, text, unit

pytestmark = pytest.mark.no_db

# Each token is one complete route. A token can require several decisions.
ACTIONS = {
    "Bitte vergleichen Sie den Wert mit der Seite und akzeptieren, korrigieren oder lehnen Sie ihn ab.":
        "accept correct reject",
    "Bitte vergleichen Sie die Werte mit der Seite. Bitte speichern Sie die richtige Fassung als Korrektur oder lehnen Sie den Vorschlag ab.": "correct reject",
    "Der Hinweis entfällt, sobald alle Vorschläge entschieden sind.": "decide",
    "Bitte lehnen Sie den Vorschlag ab. Ohne gültige Fundstelle kann er nicht übernommen werden.": "reject",
    "Bitte korrigieren Sie die Regel auf vorhandene Ziele oder lehnen Sie sie ab.": "correct reject",
    "Bitte lehnen Sie die Regel ab.": "reject",
    "Bitte lehnen Sie diese oder die widersprechende Regel ab, oder korrigieren Sie diese Regel so, dass der Widerspruch entfällt.": "reject opposite correct",
    "Bitte korrigieren Sie diese Regel so, dass der Widerspruch entfällt, oder lehnen Sie sie ab.": "correct reject",
    "Bitte korrigieren Sie die Zuordnung auf eine Einheit dieses Imports oder lehnen Sie sie ab.": "assign reject",
    "Bitte lehnen Sie die Zuordnung ab.": "reject",
    "Bitte korrigieren Sie die Nummer auf eine freie Nummer oder lehnen Sie den Vorschlag ab.": "renumber reject",
    "Bitte lehnen Sie den Vorschlag ab.": "reject",
    "Bitte speichern Sie die richtige Fassung als Korrektur oder lehnen Sie den Vorschlag ab.": "correct reject",
    "Bitte korrigieren Sie die Vorschläge mit abweichenden Fassungen auf einen Wert oder lehnen Sie sie ab.": "other_correct other_reject",
    "Bitte korrigieren Sie den Miteigentumsanteil auf Zähler und Nenner oder lehnen Sie den Vorschlag ab.": "correct reject",
    "Bitte korrigieren Sie den Vorschlag „Miteigentumsanteil“ dieser Einheit auf Zähler und Nenner.": "other_correct",
    "Bitte korrigieren Sie den Vorschlag „Miteigentumsanteil“ dieser Einheit auf Zähler und Nenner oder lehnen Sie ihn ab.": "other_correct other_reject",
    "Bitte korrigieren Sie die Anteile, sodass sie zusammen # Prozent ergeben, oder lehnen Sie die Regel ab.": "allocate reject",
    "Bitte korrigieren Sie den Anteil auf einen Bruch oder einen Prozentwert oder lehnen Sie die Regel ab.": "allocate reject",
    "Bitte lehnen Sie alle Vorschläge der überzähligen Einheit ab.": "drop_unit",
    "Bitte korrigieren Sie die doppelten Nummern oder lehnen Sie die überzähligen Vorschläge ab.": "numbers surplus",
    "Bitte korrigieren Sie die abweichenden Anteile auf den Nenner # oder lehnen Sie diese Vorschläge ab.": "mixed drop_mixed",
    "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf # oder die Anteile auf den Nenner #.": "align mixed",
    "Bitte korrigieren Sie den Vorschlag „Neue MEA-Skala“ auf # oder die Anteile auf den Nenner #.": "align mixed",
    "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile.": "total",
    "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile oder lehnen Sie einen überzähligen Vorschlag ab.": "total extra",
    "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile oder nehmen Sie eine abgelehnte Einheit wieder auf.": "total restore",
    "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile oder nehmen Sie die abgelehnten Einheiten wieder auf.": "total restore_all",
    "Bitte nehmen Sie eine abgelehnte Einheit wieder auf.": "restore",
    "Bitte nehmen Sie die abgelehnten Einheiten wieder auf.": "restore_all",
    "Bitte nehmen Sie abgelehnte Einheiten mit korrigierten Anteilen wieder auf.": "restore_correct",
    "Bitte legen Sie unter „Objekte“ das Objekt und anschließend die Einheiten manuell an.": "",
    "Bitte lehnen Sie alle Änderungen an Anteilen und Skala ab.": "drop_all",
    "Bitte nehmen Sie die abgelehnten Anteile wieder auf oder lehnen Sie alle Änderungen an Anteilen und Skala ab.": "restore_all drop_all",
    "Bitte ergänzen Sie die Anteile beim Objekt oder lehnen Sie alle Änderungen an Anteilen und Skala ab.": "drop_all",
    "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile oder lehnen Sie alle Änderungen an Anteilen und Skala ab.": "total drop_all",
    "Der Hinweis bleibt offen. Sie können Vorschläge erneut entscheiden oder korrigieren.": "",
    "Bitte akzeptieren oder korrigieren Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab.": "keep_accept keep_correct drop_rules",
    "Bitte korrigieren Sie höchstens eine dieser Regeln auf eine gültige Fassung und lehnen Sie die anderen ab.": "keep_correct drop_rules",
    "Bitte lehnen Sie die übrigen dieser Regeln ab.": "remaining",
    "Bitte behalten Sie höchstens eine dieser Regeln und lehnen Sie die anderen ab.": "remaining drop_rules",
    "Bitte akzeptieren oder korrigieren Sie den Vorschlag „MEA-Nenner“, oder lehnen Sie ihn ab und bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“.": "accept_den correct_den joint",
    "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf einen gültigen Nenner, oder lehnen Sie ihn ab und bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“.": "correct_den joint",
    "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf einen gültigen Nenner oder lehnen Sie ihn ab.": "correct_den reject_den",
    "Bitte korrigieren Sie den Vorschlag „Neue MEA-Skala“ auf einen gültigen Nenner oder lehnen Sie ihn ab.": "correct_den reject_den",
    "Bitte korrigieren Sie den Vorschlag „MEA-Nenner“ auf einen gültigen Nenner.": "correct_den",
    "Bitte akzeptieren oder korrigieren Sie den Vorschlag „MEA-Nenner“.": "accept_den correct_den",
    "Bitte akzeptieren oder korrigieren Sie den Vorschlag „MEA-Nenner“ oder lehnen Sie ihn ab.": "accept_den correct_den reject_den",
    "Bitte behalten Sie einen Vorschlag für den MEA-Nenner, korrigieren Sie ihn bei Bedarf und lehnen Sie die übrigen Vorschläge ab.": "keep_den",
    "Bitte bestätigen Sie die Skala beim Objekt unter „MEA-Skala bestätigen“.": "confirm",
    "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden. Bitte akzeptieren oder korrigieren Sie den abgelehnten Vorschlag „MEA-Nenner“.": "accept_den correct_den",
    "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden. Bitte korrigieren Sie den abgelehnten Vorschlag „MEA-Nenner“ auf einen gültigen Nenner.": "correct_den",
    "Bitte akzeptieren oder korrigieren Sie den abgelehnten Vorschlag „MEA-Nenner“.": "accept_den correct_den",
    "Bitte korrigieren Sie den abgelehnten Vorschlag „MEA-Nenner“ auf einen gültigen Nenner.": "correct_den",
    "Ohne MEA-Nenner kann das neue Objekt nicht angelegt werden. Der Hinweis bleibt offen. Sie können Vorschläge erneut entscheiden oder korrigieren.": "",
    "Das Objekt hat keinen bestätigten MEA-Nenner. Bitte lehnen Sie alle Vorschläge mit einem Miteigentumsanteil ab.": "drop_shares",
    "Bitte korrigieren Sie die Vorschläge „MEA-Nenner“ und „Neue MEA-Skala“ auf # oder die Anteile auf den Nenner #.": "align mixed",
}

STATUSES = ("PENDING", "NEEDS_CLARIFICATION", "ACCEPTED", "CORRECTED", "REJECTED")
SCALES = (None, PropertyScale(True, 1000), PropertyScale(False, None), PropertyScale(False, None, False))


def duplicate_fields(status):
    first = proposal("UNIT_FIELD", "unit:1", text("1"), field="number")
    second = proposal("UNIT_FIELD", "unit:2", text("1"), field="number", status=status)
    first.operation = second.operation = "KEEP"
    if status == "CORRECTED":
        second.corrected_value_json = text("2")
    return [first, second, proposal("UNIT_FIELD", "unit:2", text("DG"), field="location"),
            proposal("UNIT_FIELD", "unit:2", unit(numerator=400).proposed_value_json["mea"], field="mea")]


def states():
    for status, value in product(STATUSES, ["single", "two", "invalid"]):
        own = unit()
        own.review_status = status
        if value == "two":
            own.proposed_value_json["number"] = {"alternatives": [text("1"), text("3")]}
        if value == "invalid":
            own.proposed_value_json["mea"] = text("half")
        if status == "CORRECTED":
            own.corrected_value_json = unit("7").proposed_value_json
        for code in ("EVIDENCE_QUOTE_NOT_FOUND", "EVIDENCE_PAGE_OUT_OF_RANGE", "AMBIGUOUS_UNIT_MATCH",
                     "CONFLICTING_ALTERNATIVES", "CONFLICTING_FACT_ALTERNATIVES", "MEA_VALUE_TYPE_INVALID"):
            yield issue(code, own), [own], None
        for code in ("VISION_RENDER_UNAVAILABLE", "EVIDENCE_QUOTE_NOT_FOUND"):
            yield issue(code), [own, proposal("UNIT_FIELD", "unit:2", text("4"), field="number", status="PENDING")], None
        for neighbour in ("PENDING", "REJECTED", "ACCEPTED", None):
            target = unit("2")
            target.review_status = neighbour
            assignment = proposal("ASSIGNMENT", "assignment:a", {"unit_subject_key": text("unit:missing")}, status=status)
            if status == "CORRECTED":
                assignment.corrected_value_json = {"unit_subject_key": text("unit:still-missing")}
            yield issue("ASSIGNMENT_UNIT_REFERENCE_INVALID", assignment), [assignment] + ([target] if neighbour else []), None
            for code in ("UNKNOWN_RULE_RELATION_TARGET", "EFFECTIVE_RULE_CONFLICT_UNRESOLVED", "DUPLICATE_RULE_SUBJECT"):
                first = rule(conflicts_with_subject_keys=["rule:other"])
                first.review_status = status
                if value == "two":
                    first.proposed_value_json = {"alternatives": [first.proposed_value_json, rule().proposed_value_json]}
                elif value == "invalid":
                    first.proposed_value_json = {}
                if status == "CORRECTED":
                    first.corrected_value_json = rule().proposed_value_json
                second = rule(first.subject_key if code == "DUPLICATE_RULE_SUBJECT" else "rule:other")
                second.review_status = neighbour
                if neighbour or code != "DUPLICATE_RULE_SUBJECT":
                    yield issue(code, first), [first] + ([second] if neighbour else []), None

    for code, share in (("ALLOCATION_TOTAL_INVALID", {"kind": "PERCENTAGE", "value": "37"}),
                        ("ALLOCATION_SHARE_TYPE_INVALID", text("half"))):
        row = rule(effect={"allocation_formula": {"declared_complete": True, "parts": [
            {"label": "Haus", "basis": "MEA", "share": share},
        ]}})
        yield issue(code, row), [row], None
        yield issue(code, rule()), [], None
    for status in ("ACCEPTED", "REJECTED"):
        owner = proposal("UNIT_FIELD", "unit:a", text("1"), field="number", status=status)
        other = proposal("UNIT_FIELD", "unit:a", text("half"), field="mea")
        yield issue("MEA_VALUE_TYPE_INVALID", owner), [owner, other], None
        other.proposed_value_json = {"alternatives": [unit(numerator=n).proposed_value_json["mea"] for n in (250, 350)]}
        yield issue("CONFLICTING_FACT_ALTERNATIVES", owner), [owner, other], None
    for status in STATUSES:
        yield issue("DUPLICATE_UNIT_NUMBER"), duplicate_fields(status), SCALES[1]
    yield issue("DUPLICATE_UNIT_NUMBER"), [unit(), unit(), unit()], None
    for shares in ([unit("1", 500, 2000)], [unit(), unit("2", 100, 2000), unit("3", 200, 2000)]):
        yield issue("MIXED_MEA_DENOMINATOR"), [scale(), *shares], None
    for active, rejected in (([], []), ([400], []), ([1000, 100], []), ([400], [600]), ([400], [200, 400]),
                             ([], [1000]), ([], [300, 700])):
        rows = [unit(str(i), n) for i, n in enumerate(active + rejected)]
        for row in rows[len(active):]:
            row.review_status = "REJECTED"
        yield issue("MEA_TOTAL_INVALID"), [scale(), *rows], None
    rejected = unit("2", 600)
    rejected.review_status = "REJECTED"
    rejected.proposed_value_json["mea"] = {
        "alternatives": [unit(numerator=n).proposed_value_json["mea"] for n in (600, 700)]
    }
    yield issue("MEA_TOTAL_INVALID"), [scale(), unit("1", 400), rejected], None
    conflict = rule(conflicts_with_subject_keys=["rule:other"])
    yield issue("EFFECTIVE_RULE_CONFLICT_UNRESOLVED", conflict), [
        conflict, rule("rule:other"), rule("rule:other"),
    ], None
    yield from scale_states()
    yield from live_states()
    rejected = [unit("1", 300), unit("2", 300)]
    for row in rejected:
        row.review_status = "REJECTED"
    yield issue("MEA_TOTAL_INVALID"), [scale(), *rejected], None


def live_states():
    """Units the property already has: they keep their share and their scale until a proposal replaces it."""
    def matched(number, numerator, denominator=1000, status="ACCEPTED"):
        subject = f"unit:{number}"
        kept = proposal("UNIT_FIELD", subject, text(number), field="number")
        kept.operation = "KEEP"
        share = proposal("UNIT_FIELD", subject, unit(numerator=numerator, denominator=denominator).proposed_value_json["mea"], field="mea", status=status)
        share.operation = "UPDATE"
        return [kept, share]

    def rescale():
        row = scale()
        row.candidate_type, row.operation = "MEA_RESCALE", "UPDATE"
        row.proposed_value_json = {"kind": "INTEGER", "value": 10000}
        return row

    full = PropertyScale(True, 1000, units=(("1", Decimal(500)), ("2", Decimal(500))))
    gap = PropertyScale(True, 1000, units=(("1", Decimal(500)), ("2", None)))
    yield issue("MIXED_MEA_DENOMINATOR"), [rescale(), *matched("1", 5000, 10000)], full
    yield issue("MIXED_MEA_DENOMINATOR"), [rescale(), *matched("1", 5000, 10000), *matched("2", 5000, 10000, "REJECTED")], full
    yield issue("INVALID_MEA"), matched("1", 400), gap
    yield issue("INVALID_MEA"), [rescale(), *matched("1", 5000, 10000)], gap
    yield issue("MEA_TOTAL_INVALID"), matched("1", 400), full
    yield issue("MEA_TOTAL_INVALID"), [rescale()], PropertyScale(True, 1000, units=())


def scale_states():
    for prop, kind, carrier, status in product(
        SCALES, ("pending", "two", "invalid", "accepted", "corrected", "rejected", "rejected_two", "pair", "absent"),
        ("denominator", "matched", "new"), STATUSES,
    ):
        d = competing_denominator("PENDING") if kind in {"two", "rejected_two"} else scale()
        d.review_status = {"accepted": "ACCEPTED", "corrected": "CORRECTED", "rejected": "REJECTED",
                           "rejected_two": "REJECTED"}.get(kind, "PENDING")
        if kind == "corrected":
            d.corrected_value_json = scale().proposed_value_json
        if kind == "invalid":
            d.proposed_value_json = text("invalid")
        rows = [] if kind == "absent" else [d]
        if kind == "pair":
            rows.append(competing_denominator("PENDING"))
        share = unit()
        if carrier == "matched":
            share = proposal("UNIT_FIELD", "unit:x", share.proposed_value_json["mea"], field="mea")
        share.review_status = status
        if status == "CORRECTED":
            share.corrected_value_json = share.proposed_value_json
        rows.append(share)
        if prop and (kind != "absent" or carrier != "denominator"):
            yield issue("MEA_CANONICAL_SCALE_UNCONFIRMED", d if carrier == "denominator" else share), rows, prop
        yield issue("MEA_DECLARED_DENOMINATOR_INVALID"), rows, prop
        if status != "REJECTED":
            for code in ("MIXED_MEA_DENOMINATOR", "MEA_TOTAL_INVALID"):
                yield issue(code), rows, prop
    rescale = competing_denominator("PENDING")
    rescale.candidate_type = "MEA_RESCALE"
    yield issue("MEA_DECLARED_DENOMINATOR_INVALID"), [unit(), rescale], SCALES[1]
    rescale.proposed_value_json = scale().proposed_value_json
    yield issue("MIXED_MEA_DENOMINATOR"), [unit("1", 500, 2000), rescale], SCALES[1]
    yield issue("MIXED_MEA_DENOMINATOR"), [unit("1", 500, 2000), scale(), rescale], SCALES[1]
    pending = unit(numerator=400)
    pending.review_status = "PENDING"
    yield issue("MEA_TOTAL_INVALID"), [pending], SCALES[1]
    yield issue("MEA_TOTAL_INVALID"), [unit("2"), pending], SCALES[1]
    for code in ("MEA_VALUE_TYPE_INVALID", "AMBIGUOUS_UNIT_MATCH"):
        row = unit()
        del row.proposed_value_json["mea"]
        yield issue(code, row), [row], None


def accept(row):
    return row.id, "ACCEPTED", None


def reject(row):
    return row.id, "REJECTED", None


def correct(row, value):
    return row.id, "CORRECTED", value


CONFIRM = (None, "CONFIRM", None)


def actions(name, graph, blocker):
    rows = list(graph.candidates_by_id.values())
    own = graph.candidates_by_id.get(blocker.candidate_id)
    active = [r for r in rows if r.review_status != "REJECTED"]
    units = [r for r in active if r.candidate_type.startswith("UNIT")]
    shares = [r for r in units if r.candidate_type == "UNIT_CREATE" or r.field_key == "mea" and r.operation != "KEEP"]
    den = [r for r in rows if r.field_key == "mea_denominator"]
    denominator = next((r for r in den if r in active), den[0] if den else None)
    if name == "accept":
        return [accept(own)]
    if name == "reject":
        return [reject(own)]
    if name == "correct":
        return [correct(own, rule().proposed_value_json if own.candidate_type == "RULE" else unit("8").proposed_value_json)]
    if name == "allocate":
        part = {"basis": "MEA", "label": "Haus", "share": {"kind": "PERCENTAGE", "value": "100"}}
        return [correct(own, rule(effect={"allocation_formula": {
            "declared_complete": True, "parts": [part],
        }}).proposed_value_json)]
    if name == "assign":
        return [correct(own, {"unit_subject_key": text(units[0].subject_key)})]
    if name == "opposite":
        return [reject(r) for r in active if r.subject_key == "rule:other" and r.review_status != "CORRECTED"]
    if name == "other_correct":
        return [correct(rows[1], unit().proposed_value_json["mea"])]
    if name == "other_reject":
        return [reject(rows[1])]
    if name == "renumber":
        return [correct(own, unit("99").proposed_value_json)]
    if name == "drop_unit":
        return [reject(r) for r in active if r.subject_key == "unit:2"]
    if name in {"numbers", "surplus"}:
        duplicates = [r for r in units if current(r)["number"] == text("1")][1:]
        if name == "surplus":
            return [reject(r) for r in duplicates]
        return [correct(r, unit(str(rows.index(r) + 30)).proposed_value_json) for r in duplicates]
    if name == "decide":
        return [accept(r) if accept_refusal(r) is None else reject(r) for r in rows if r.review_status in STATUSES[:2]]
    if name == "accept_den":
        assert denominator.proposed_value_json["kind"] == "INTEGER"
        assert denominator.proposed_value_json["value"] > 0
        return [accept(denominator)]
    if name == "correct_den":
        return [correct(denominator, {"kind": "INTEGER", "value": 1000})]
    if name == "reject_den":
        return [reject(denominator)]
    if name == "keep_den":
        value = 1000
        if blocker.code == "MIXED_MEA_DENOMINATOR" and units:
            share = current(units[0]) if units[0].candidate_type == "UNIT_FIELD" else current(units[0])["mea"]
            value = share["denominator"]
        decisions = [reject(r) for r in den[1:] if r in active]
        if den[0].review_status != "CORRECTED" or current(den[0]) != {"kind": "INTEGER", "value": value}:
            decisions.append(correct(den[0], {"kind": "INTEGER", "value": value}))
        return decisions
    if name == "confirm":
        assert not any(r in active for r in den)
        return [CONFIRM]
    if name == "joint":
        return [reject(denominator), CONFIRM]
    if name == "restore_correct":
        return [correct(r, unit(str(i), 1000 if i == 0 else 0).proposed_value_json)
                for i, r in enumerate(r for r in rows if r.review_status == "REJECTED")]
    if name == "drop_all":
        return [reject(r) for r in active if r.operation != "KEEP" and (r.candidate_type == "UNIT_CREATE" or r.field_key in {"mea", "mea_denominator"})]
    if name == "drop_shares":
        return [reject(r) for r in units]
    if name == "align":
        return [correct(r, {"kind": "INTEGER", "value": 2000}) for r in den if r in active]
    if name in {"mixed", "drop_mixed"}:
        return [reject(r) if name == "drop_mixed" else correct(r, with_share(r, 100))
                for r in shares if share_of(r)["denominator"] != 1000]
    if name == "total":
        stored = {n for n, _ in (graph.scale.units if graph.scale and graph.scale.units else ())}
        kept = sum(int(share) for n, share in (graph.scale.units if stored else ()) if share and f"unit:{n}" not in {r.subject_key for r in shares})
        wanted = [1000 - kept if i == 0 else 0 for i in range(len(shares))]
        return [correct(r, with_share(r, n)) for r, n in zip(shares, wanted, strict=True) if share_of(r)["numerator"] != n]
    if name == "extra":
        return [reject(units[-1])]
    if name in {"restore", "restore_all"}:
        removed = [r for r in rows if r.review_status == "REJECTED"]
        return [
            accept(r) if accept_refusal(r) is None else correct(r, unit("2", 600).proposed_value_json)
            for r in (removed if name == "restore_all" else removed[:1])
        ]
    if name == "drop_rules":
        return [reject(r) for r in active]
    if name == "remaining":
        kept = next(r for r in active if r.review_status in {"ACCEPTED", "CORRECTED"})
        return [reject(r) for r in active if r != kept]
    if name in {"keep_accept", "keep_correct"}:
        keep = accept(active[0]) if name == "keep_accept" else correct(active[0], rule().proposed_value_json)
        return [keep, *(reject(r) for r in active[1:])]
    raise AssertionError(name)


def share_of(row):
    value = current(row)
    return value.get("mea") if row.candidate_type == "UNIT_CREATE" else value


def with_share(row, numerator):
    share = unit(numerator=numerator).proposed_value_json["mea"]
    return {**current(row), "mea": share} if row.candidate_type == "UNIT_CREATE" else share


def current(row):
    return row.corrected_value_json if row.review_status == "CORRECTED" else row.proposed_value_json


def apply(graph, decision):
    key, status, value = decision
    rows = dict(graph.candidates_by_id)
    prop = graph.scale
    if decision == CONFIRM:
        assert graph.mode == "EXISTING_PROPERTY" and prop.confirmable and not prop.confirmed
        prop = PropertyScale(True, 1000)
    else:
        row = rows[key]
        assert row.review_status != status or (status == "CORRECTED" and current(row) != value)
        if status == "ACCEPTED":
            assert accept_refusal(row) is None
        if status == "CORRECTED":
            assert value is not None and not has_conflict(value)
        rows[key] = SimpleNamespace(
            id=key, subject_key=row.subject_key, field_key=row.field_key, candidate_type=row.candidate_type,
            operation=row.operation, previous_value_json=row.previous_value_json,
            proposed_value_json=row.proposed_value_json, review_status=status, corrected_value_json=value,
        )
    return EffectiveGraph.from_candidates(list(rows.values()), mode=graph.mode, scale=prop)


def check(graph, blocker, seen, *, prefixes):
    settled = LIVE_SETTLEMENTS[blocker.code].settled
    message = re.sub(r"\d+(?:\.\d+)*", "#", settlement_hint(graph, blocker))
    seen.add(message)
    names = ACTIONS[message].split()
    if "align" in names or any(name.endswith("_den") and name != "keep_den" for name in names):
        rows = [r for r in graph.candidates_by_id.values() if r.field_key == "mea_denominator"]
        assert ("Neue MEA-Skala" in message) == any(r.candidate_type == "MEA_RESCALE" for r in rows)
        assert ("MEA-Nenner" in message) == any(r.candidate_type == "PROPERTY_FIELD" for r in rows)
    if not names:
        singles = []
        for row in graph.candidates_by_id.values():
            if row.review_status != "ACCEPTED" and accept_refusal(row) is None:
                singles.append(accept(row))
            if row.review_status != "REJECTED":
                singles.append(reject(row))
        if graph.scale and graph.scale.confirmable and not graph.scale.confirmed:
            singles.append(CONFIRM)
        for decision in singles:
            assert not settled(apply(graph, decision), blocker), (message, decision)
    for name in names:
        decisions = actions(name, graph, blocker)
        assert decisions, (message, name)
        changed = graph
        for decision in decisions:
            changed = apply(changed, decision)
            if prefixes and not settled(changed, blocker):
                check(changed, blocker, seen, prefixes=False)
        assert settled(changed, blocker), (blocker.code, message, name)


def test_every_sentence_names_available_decisions_that_settle_the_blocker():
    seen, exercised = set(), set()
    for blocker, rows, prop in states():
        graph = EffectiveGraph.from_candidates(rows, mode="EXISTING_PROPERTY" if prop else "NEW_PROPERTY", scale=prop)
        for coverage in ("COMPLETE", "PARTIAL", "UNKNOWN"):
            blocker.details_json = {"mea_set_status": coverage}
            if not LIVE_SETTLEMENTS[blocker.code].settled(graph, blocker):
                exercised.add(blocker.code)
                check(graph, blocker, seen, prefixes=True)
    assert exercised == LIVE_SETTLEMENTS.keys()
    assert seen == ACTIONS.keys(), ACTIONS.keys() - seen


@pytest.mark.parametrize(("confirmed", "denominator", "numerators", "expected"), [
    (True, 10000, (4500, 4500, 1000), None),
    (False, 1000, (450, 400, 100), "Die Anteile ergeben 950 von 1.000."),
    (False, 1000, (450, 450, 100), None),
])
def test_preview_projects_pending_denominator_with_pending_shares(confirmed, denominator, numerators, expected):
    stored = (("1", Decimal(450)), ("2", Decimal(450)), ("3", Decimal(100)))
    prop = PropertyScale(confirmed, 1000 if confirmed else None, units=stored)
    declared = scale()
    declared.proposed_value_json["value"] = denominator
    if confirmed:
        declared.candidate_type = "MEA_RESCALE"
    rows = [declared]
    for (number, _), numerator in zip(stored, numerators, strict=True):
        subject = f"unit:{number}"
        rows.append(proposal("UNIT_FIELD", subject, text(number), field="number"))
        share = unit(number, numerator, denominator).proposed_value_json["mea"]
        rows.append(proposal("UNIT_FIELD", subject, share, field="mea"))
    for row in rows:
        row.operation = "KEEP" if row.field_key == "number" else "UPDATE"
        row.review_status = "PENDING"
    graph = EffectiveGraph.from_candidates(rows, mode="EXISTING_PROPERTY", scale=prop)
    blocker = issue("MEA_TOTAL_INVALID")
    blocker.message = "Die vollständige Summe der Miteigentumsanteile stimmt nicht mit dem Nenner überein."
    current = open_issues([blocker], graph)
    if expected is None:
        assert [line.code for line in current] == []
    else:
        assert [line.code for line in current] == ["MEA_TOTAL_INVALID"]
        assert expected in _evaluated_issue(current[0], graph, preview=True).message
    assert not graph.has_confirmation()


def test_short_amendment_total_never_counts_untouched_shares_as_a_unit():
    prop = PropertyScale(True, 1000, units=(("1", Decimal(300)), ("2", Decimal(300))))
    graph = EffectiveGraph.from_candidates([unit("3", 100)], mode="EXISTING_PROPERTY", scale=prop)
    line, = open_issues([issue("MIXED_MEA_DENOMINATOR")], graph)
    assert line.code == "MEA_TOTAL_INVALID"
    assert line.message == "Es fehlen Einheiten: Erfasst sind 3 Einheiten mit 700 von 1.000 Miteigentumsanteilen, 300 fehlen."


def test_new_property_preview_offers_missing_shares_on_unit_cards():
    cards = [unit("1"), unit("2")]
    for card in cards:
        card.operation = "CREATE"
        card.review_status = "PENDING"
        del card.proposed_value_json["mea"]
    declared = scale()
    declared.review_status = "PENDING"
    graph = EffectiveGraph.from_candidates([declared, *cards], mode="NEW_PROPERTY", scale=None)
    blocker = issue("MEA_TOTAL_INVALID")
    assert settlement_hint(graph, blocker) == "Bitte korrigieren Sie falsch gelesene oder fehlende Anteile."
    step, = LIVE_SETTLEMENTS[blocker.code].steps(graph, blocker)["correct"]
    assert set(step.decisions) == {card.id for card in cards}
    assert not open_issues([blocker], graph.after(step))


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("code", ["MIXED_MEA_DENOMINATOR", "MEA_TOTAL_INVALID"])
def test_keep_cannot_settle_a_share_blocker(status, code):
    if code == "MIXED_MEA_DENOMINATOR":
        kept = scale()
        correction = {"kind": "INTEGER", "value": 10000}
        units = [unit("2", 300, 10000), unit("3", 200, 10000)]
        expected = "Bitte korrigieren Sie die abweichenden Anteile auf den Nenner 1.000 oder lehnen Sie diese Vorschläge ab."
    else:
        kept = proposal("UNIT_FIELD", "unit:1", unit("1", 300).proposed_value_json["mea"], field="mea")
        correction = unit("1", 200).proposed_value_json["mea"]
        units = [unit("5", 800)]
        expected = "Bitte korrigieren Sie den Anteil für Einheit 5 oder lehnen Sie diesen Vorschlag ab."
    kept.operation = "KEEP"
    kept.review_status = status
    if status == "CORRECTED":
        kept.corrected_value_json = correction
    graph = EffectiveGraph.from_candidates([kept, *units], mode="EXISTING_PROPERTY", scale=SCALES[1])
    blocker = issue(code)
    blocker.details_json = {"mea_set_status": "PARTIAL"}
    settlement = LIVE_SETTLEMENTS[code]
    assert not settlement.settled(graph, blocker)
    assert settlement_hint(graph, blocker) == expected
    for steps in settlement.steps(graph, blocker).values():
        for step in steps:
            assert kept.id not in step.decisions or step.decisions[kept.id][0] == "ACCEPTED"
    for decisions in (
        [reject(row) for row in units],
        [correct(row, {**row.proposed_value_json, "mea": unit(numerator=300).proposed_value_json["mea"]})
         for row in units],
    ):
        changed = graph
        for decision in decisions:
            changed = apply(changed, decision)
        assert settlement.settled(changed, blocker)


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("operation", ["KEEP", "UPDATE"])
def test_matched_card_cannot_settle_a_duplicate_number_blocker(status, operation):
    rows = duplicate_fields(status)
    rows[1].operation = operation
    rows[1].previous_value_json = text("1")
    graph = EffectiveGraph.from_candidates(rows, mode="EXISTING_PROPERTY", scale=SCALES[1])
    blocker = issue("DUPLICATE_UNIT_NUMBER")
    settlement = LIVE_SETTLEMENTS[blocker.code]
    assert not settlement.settled(graph, blocker)
    assert settlement_hint(graph, blocker) == "Bitte lehnen Sie alle Vorschläge der überzähligen Einheit ab."
    steps = settlement.steps(graph, blocker)
    assert not steps.get("correct")
    step, = steps["reject"]
    assert set(step.decisions) == {r.id for r in rows[1:] if r.review_status != "REJECTED"}
    assert settlement.settled(graph.after(step), blocker)


@pytest.mark.parametrize("operation", ["KEEP", "UPDATE"])
def test_duplicate_number_correction_targets_the_writable_card_even_when_first(operation):
    writable = unit()
    matched = proposal("UNIT_FIELD", "unit:1", text("1"), field="number")
    matched.operation = operation
    graph = EffectiveGraph.from_candidates([writable, matched], mode="EXISTING_PROPERTY", scale=SCALES[1])
    blocker = issue("DUPLICATE_UNIT_NUMBER")
    settlement = LIVE_SETTLEMENTS[blocker.code]
    step, = settlement.steps(graph, blocker)["correct"]
    assert set(step.decisions) == {writable.id}
    assert settlement.settled(graph.after(step), blocker)
