"""The sentence about the share total for every final state of a declaration review (#1594).

`expected` is the decision table in words of its own. It reads the scenario, never the code under test.
"""

import uuid
from decimal import Decimal
from itertools import combinations_with_replacement, product
from types import SimpleNamespace

import pytest

from app.declarations.approval import ApprovalConflict, build_approval_plan, build_existing_approval_plan
from app.declarations.settlement import EffectiveGraph, PropertyScale, blocker_message, open_issues
from app.models.declaration_candidate import (
    DeclarationCandidate, DeclarationCandidateEvidence, DeclarationCandidateIssue,
)
from app.models.declaration_import import DeclarationImport
from app.models.property_document import PropertyDocument

pytestmark = pytest.mark.no_db

NUMBERS = ("1", "2", "G1")
SUMS = {"below": (450, 350, 100), "equal": (450, 450, 100), "above": (450, 450, 200)}
SHORT = "Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 900 von 1.000 Miteigentumsanteilen, 100 fehlen."
UNCLEAR = (
    "Die Summe der Miteigentumsanteile lässt sich noch nicht prüfen, "
    "weil nicht für jede Einheit genau ein Anteil feststeht. "
)
OTHER_SCALE = "Mindestens ein Miteigentumsanteil bezieht sich nicht auf den MEA-Nenner des Objekts. "
NO_SHARE = "Beim Objekt ist nicht für jede Einheit ein gültiger Miteigentumsanteil gespeichert. "


def text(value):
    return {"kind": "TEXT", "value": value}


def integer(value):
    return {"kind": "INTEGER", "value": value}


def mea(numerator, denominator=1000):
    return {"kind": "MEA", "numerator": numerator, "denominator": denominator}


class Review:
    """One import with its proposals, and what will exist once the decisions are applied."""

    def __init__(self, new, management, coverage="COMPLETE"):
        self.new, self.management, self.coverage = new, management, coverage
        self.item = DeclarationImport(
            id=uuid.uuid4(), organization_id=uuid.uuid4(), mode="NEW_PROPERTY" if new else "EXISTING_PROPERTY",
            target_property_id=None if new else uuid.uuid4(), initiated_by=uuid.uuid4(),
        )
        self.document = PropertyDocument(id=uuid.uuid4(), organization_id=self.item.organization_id, page_count=1)
        self.rows, self.evidence, self.stored, self.property = [], {}, [], None
        self.final = []  # number, (numerator, denominator) or None, kept by the property, rejected share proposal
        self.denominator = 1000
        self.changed = new
        self.units_read = False
        if new:
            fields = {"name": "Haus", "street": "Weg 1", "zip_code": "01234", "city": "Ort", "management_type": management}
            for field, value in fields.items():
                self.add("PROPERTY_FIELD", "property:main", field, text(value))

    def on_property(self, confirmed=True):
        self.property = SimpleNamespace(
            id=self.item.target_property_id, organization_id=self.item.organization_id, name="Haus", street="Weg 1",
            zip_code="01234", city="Ort", management_type=self.management, mea_denominator=1000 if confirmed else None,
            mea_scale_status="CONFIRMED" if confirmed else "LEGACY_UNCONFIRMED",
        )
        return self

    def add(self, kind, subject, field, value, *, operation="CREATE", status="ACCEPTED", previous=None, corrected=None):
        row = DeclarationCandidate(
            id=uuid.uuid4(), organization_id=self.item.organization_id, import_id=self.item.id,
            stable_key=f"{kind}:{subject}:{field}", candidate_type=kind, subject_key=subject, field_key=field,
            operation=operation, proposed_value_json=value, previous_value_json=previous, corrected_value_json=corrected,
            confidence=1, review_status=status, requires_individual_review=True,
        )
        self.rows.append(row)
        paths = [f"facts[{index}].normalized_value" for index in range(len(value))] if kind == "UNIT_CREATE" else [None]
        self.evidence[row.id] = [DeclarationCandidateEvidence(
            id=uuid.uuid4(), organization_id=self.item.organization_id, candidate_id=row.id,
            document_id=self.document.id, pdf_page=1, quote=f"Zeile {subject}", field_path=path,
        ) for path in paths]
        return row

    def scale(self, denominator=1000, **options):
        return self.add("PROPERTY_FIELD", "property:main", "mea_denominator", integer(denominator), **options)

    def rescale(self, status="ACCEPTED"):
        if status != "REJECTED":
            self.denominator, self.changed = 10000, True
        return self.add(
            "MEA_RESCALE", "property:main", "mea_denominator", integer(10000), operation="UPDATE",
            previous=integer(1000), status=status,
        )

    def new_unit(self, number, state, numerator, denominator=1000):
        value = {"usage_type": text("WOHNUNG"), "mea": mea(numerator, denominator)}
        if number:
            value["number"] = text(number)
        options = {}
        if state == "unreadable":
            del value["mea"]
        elif state == "two":
            value["mea"] = {"alternatives": [mea(numerator, denominator), mea(numerator + 1, denominator)]}
        elif state == "rejected":
            options["status"] = "REJECTED"
        elif state == "corrected":
            options = {"status": "CORRECTED", "corrected": value}
            value = {**value, "mea": mea(1, denominator)}
        self.units_read = True
        if state != "rejected":
            known = state not in {"unreadable", "two"}
            self.final.append((number, (numerator, denominator) if known else None, False, False))
            self.changed = self.changed or state != "unreadable"
        return self.add("UNIT_CREATE", f"unit:{number or len(self.rows)}", None, value, **options)

    def stored_unit(self, number, share, proposal=None, *, state="known", status="ACCEPTED"):
        """A unit of the property, with an optional proposal for its share."""
        self.stored.append(SimpleNamespace(
            id=uuid.uuid4(), number=number, mea=None if share is None else Decimal(share), location="",
            building_part="", area=None, heated_area=None, usage_type="WOHNUNG",
        ))
        subject = f"unit:{number}"
        self.add("UNIT_FIELD", subject, "number", text(number), operation="KEEP", previous=text(number))
        scale = self.property.mea_denominator
        previous = None if share is None or scale is None else mea(share, scale)
        kept = share is not None and share == int(share)
        final = (number, (share, scale or self.denominator) if kept else None, True, False)
        if proposal is not None:
            self.units_read = True
            options = {"operation": "UPDATE", "status": status, "previous": previous}
            value = proposal
            if state == "two":
                value = {"alternatives": [proposal, mea(3, proposal["denominator"])]}
            elif status == "CORRECTED":
                options["corrected"], value = proposal, mea(1, proposal["denominator"])
            self.add("UNIT_FIELD", subject, "mea", value, **options)
            if status == "REJECTED":
                final = (*final[:3], True)
            else:
                known = None if state == "two" else (proposal["numerator"], proposal["denominator"])
                self.changed = self.changed or known is None or known != (share, scale)
                final = (number, known, False, False)
        self.final.append(final)

    def graph(self):
        scale = None if self.new else PropertyScale.from_property(self.property, self.stored)
        return EffectiveGraph.from_candidates(self.rows, mode=self.item.mode, scale=scale)

    def notices(self):
        """The notice of the import. Its sentence is wrong on purpose: nothing may repeat it."""
        return [] if self.coverage is None else [DeclarationCandidateIssue(
            id=uuid.uuid4(), code="MEA_TOTAL_INVALID", severity="BLOCKER", resolution_status="OPEN",
            message="Es fehlen Einheiten: 1 fehlt.", details_json={"mea_set_status": self.coverage},
        )]

    def line(self):
        """The share total's line of the preview: severity and full text. A unit that lacks a part has a line of its own."""
        graph = self.graph()
        lines = [line for line in open_issues(self.notices(), graph) if line.code != "INCOMPLETE_UNIT"]
        assert len(lines) <= 1
        return next(((line.severity, blocker_message(line, graph)) for line in lines), None)

    def refusal(self):
        try:
            if self.new:
                build_approval_plan(self.item, self.rows, self.evidence, self.notices(), [self.document])
            else:
                build_existing_approval_plan(
                    self.item, self.rows, self.evidence, self.notices(), [self.document], self.property, self.stored, [],
                )
        except ApprovalConflict as conflict:
            return conflict.code, conflict.values
        return None


def number(value):
    return format(value, ",d").replace(",", ".")


def affected(units):
    names = [f"Einheit {unit[0]}" for unit in sorted(units, key=lambda unit: (len(unit[0]), unit[0]))]
    return "Betroffen: " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " und " + names[-1]) + "."


def expected(review):
    """The decision table: severity and sentence, without the step a blocker adds."""
    units, denominator = review.final, review.denominator
    unclear = [unit for unit in units if unit[1] is None]
    foreign = [unit for unit in units if unit[1] and denominator and unit[1][1] != denominator]
    kept_without_share = [unit for unit in unclear if unit[2]]
    total = sum(unit[1][0] for unit in units if unit[1])
    figures = f" Die Anteile ergeben {number(total)} von {number(denominator)}." if denominator and not unclear else ""
    nobody = "Es wurden keine Einheiten erkannt." + (
        f" Von {number(denominator)} Miteigentumsanteilen ist keiner zugeordnet." if denominator else ""
    )
    if review.new and not review.units_read:
        return "BLOCKER", nobody
    if review.changed:
        if denominator is None:
            return "BLOCKER", "Der erklärte Nenner der Miteigentumsanteile fehlt oder ist ungültig."
        if foreign:
            scales = " und ".join(number(scale) for scale in sorted({denominator, *(unit[1][1] for unit in foreign)}))
            return "BLOCKER", OTHER_SCALE + affected(foreign) + f" Nenner: {scales}."
        if kept_without_share:
            rejected = [unit for unit in kept_without_share if unit[3]]
            if rejected:
                return "BLOCKER", (
                    f"Einheit {rejected[0][0]}: Bitte akzeptieren oder korrigieren Sie den Vorschlag „Miteigentumsanteil“."
                )
            return "BLOCKER", NO_SHARE + affected(kept_without_share)
        if total > denominator:
            return "BLOCKER", "Die Summe der Miteigentumsanteile ist größer als der erklärte Nenner." + figures
    elif denominator is None or total > denominator:
        return None
    if units and not unclear and total == denominator:
        return None
    if not units:
        sentence, figures = "Es ist keine Einheit zur Übernahme vorgesehen." if review.units_read else nobody, ""
    elif unclear:
        sentence = UNCLEAR + affected(unclear)
    else:
        count, missing = len(units), denominator - total
        sentence = (
            f"Es fehlen Einheiten: Erfasst {'ist 1 Einheit' if count == 1 else f'sind {count} Einheiten'} mit "
            f"{number(total)} von {number(denominator)} Miteigentumsanteilen, "
            f"{number(missing)} {'fehlt' if missing == 1 else 'fehlen'}."
        )
    full = review.management != "SEV" and (review.new or review.coverage == "COMPLETE")
    if review.changed and full or review.new and not units:
        return "BLOCKER", sentence + figures
    return "WARNING", sentence


def check(review, state):
    line, wanted, refusal = review.line(), expected(review), review.refusal()
    if wanted is None:
        assert line is None, (state, line)
    else:
        severity, sentence = wanted
        assert line and line[0] == severity and line[1].startswith(sentence), (state, line, wanted)
        step = line[1][len(sentence):]
        assert bool(step) == (severity == "BLOCKER" and "Bitte" not in sentence), (state, line)
        assert not step or step.startswith(" ") and "Bitte " in step and "bleibt offen" not in step, (state, line)
    if wanted and wanted[0] == "BLOCKER":
        assert refusal == ("OPEN_BLOCKER", line[1]), (state, refusal, line)
    else:
        assert refusal is None or refusal[0] != "OPEN_BLOCKER", (state, refusal)
    return refusal


@pytest.mark.parametrize("management", ["WEG", "SEV", "MIET", "MISCH"])
@pytest.mark.parametrize("scale", ["same", "one_other", "all_other", "missing"])
def test_new_property_in_every_state(management, scale):
    states = ("known", "unreadable", "two", "rejected", "corrected")
    for total, units in product(SUMS, [(), *combinations_with_replacement(states, 3)]):
        for recorded in ("COMPLETE", None):
            review = Review(True, management, recorded)
            review.denominator = {"all_other": 10000, "missing": None}.get(scale, 1000)
            review.scale(10000 if scale == "all_other" else 1000, status="REJECTED" if scale == "missing" else "ACCEPTED")
            for index, state in enumerate(units):
                denominator = 10000 if scale == "one_other" and index == 0 else 1000
                review.new_unit(NUMBERS[index], state, SUMS[total][index], denominator)
            refusal = check(review, (total, units, recorded))
            blocked = (expected(review) or ("", ""))[0] == "BLOCKER"
            if not blocked and not {"unreadable", "two"} & set(units):
                assert refusal is None, (total, units, refusal)


@pytest.mark.parametrize("management", ["WEG", "SEV"])
@pytest.mark.parametrize("coverage", ["UNKNOWN", "COMPLETE", None])
@pytest.mark.parametrize("scale", ["same", "changed", "one_old", "confirming", "unconfirmed", "rescale_rejected"])
def test_existing_property_in_every_state(management, coverage, scale):
    states = ("kept", "none", "none_rejected", "none_update", "update", "rejected", "corrected", "two")
    choices = [(), *combinations_with_replacement(states, 2)]
    for total, units, added in product(SUMS, choices, (None, "known", "unreadable", "rejected")):
        review = Review(False, management, coverage).on_property(confirmed=scale not in {"confirming", "unconfirmed"})
        factor = 10 if scale in {"changed", "one_old"} else 1
        if factor == 10 or scale == "rescale_rejected":
            review.rescale("ACCEPTED" if factor == 10 else "REJECTED")
        elif scale == "confirming":
            review.scale(operation="UPDATE")
            review.changed = True
        elif scale == "same":
            review.scale(operation="KEEP", previous=integer(1000))
        else:
            review.denominator = None
        for index, state in enumerate(units):
            share = SUMS[total][index] + (100 if index else 0)
            own = 1 if scale == "one_old" and index == 0 else factor
            proposal = mea(share * own, 1000 * own)
            stored = None if state.startswith("none") else share if factor == 10 or state in {"kept", "rejected"} else share - 40
            review.stored_unit(
                NUMBERS[index], stored, None if state in {"kept", "none"} else proposal,
                state="two" if state == "two" else "known",
                status="REJECTED" if state.endswith("rejected") else "CORRECTED" if state == "corrected" else "ACCEPTED",
            )
        if added:
            review.new_unit("9", added, 50 * factor, 1000 * factor)
        check(review, (total, units, added))


def new_review(management="WEG", denominator=1000):
    review = Review(True, management)
    review.scale(denominator)
    return review


def existing_review(shares, coverage="UNKNOWN", management="WEG"):
    review = Review(False, management, coverage).on_property()
    for unit, share in shares.items():
        review.stored_unit(unit, share)
    return review


def test_a_unit_without_a_readable_share_is_named_not_dropped():
    review = new_review()
    for unit, state, share in (("1", "known", 450), ("2", "known", 450), ("G1", "unreadable", 100)):
        review.new_unit(unit, state, share)
    sentence = UNCLEAR + "Betroffen: Einheit G1. Bitte korrigieren Sie falsch gelesene oder fehlende Anteile."
    assert review.line() == ("BLOCKER", sentence)
    assert review.refusal() == ("OPEN_BLOCKER", sentence)


def test_stored_shares_on_the_old_scale_are_never_added_to_new_ones():
    review = Review(False, "WEG", "UNKNOWN").on_property()
    review.rescale()
    review.stored_unit("1", 495, mea(4950, 10000))
    for unit, share in (("2", 25), ("3", 30), ("4", 450)):
        review.stored_unit(unit, share)
    sentence = (
        OTHER_SCALE + "Betroffen: Einheit 2, Einheit 3 und Einheit 4. Nenner: 1.000 und 10.000. "
        "Bitte lehnen Sie alle Änderungen an Anteilen und Skala ab."
    )
    assert review.line() == ("BLOCKER", sentence)
    assert review.refusal() == ("OPEN_BLOCKER", sentence)


@pytest.mark.parametrize("recorded", ["COMPLETE", None])
def test_a_rejected_unit_opens_a_gap_whether_or_not_the_import_noticed_one(recorded):
    for management in ("SEV", "WEG"):
        review = new_review(management)
        review.coverage = recorded
        for unit, state, share in (("1", "known", 450), ("2", "known", 450), ("G1", "rejected", 100)):
            review.new_unit(unit, state, share)
        if management == "SEV":
            assert review.line() == ("WARNING", SHORT) and review.refusal() is None
        else:
            sentence = (
                SHORT + " Die Anteile ergeben 900 von 1.000. Bitte korrigieren Sie falsch gelesene oder fehlende Anteile "
                "oder nehmen Sie eine abgelehnte Einheit wieder auf."
            )
            assert review.line() == ("BLOCKER", sentence) and review.refusal() == ("OPEN_BLOCKER", sentence)


@pytest.mark.parametrize(("management", "shares", "step"), [
    ("WEG", (450, 450, 100), "Bitte nehmen Sie die abgelehnten Einheiten wieder auf."),
    ("WEG", (450, 450), "Bitte nehmen Sie abgelehnte Einheiten mit korrigierten Anteilen wieder auf."),
    ("WEG", (1000,), "Bitte nehmen Sie eine abgelehnte Einheit wieder auf."),
    ("SEV", (450, 450), "Bitte nehmen Sie eine abgelehnte Einheit wieder auf."),
])
def test_a_new_property_without_any_unit_left_says_so(management, shares, step):
    review = new_review(management)
    for unit, share in zip(NUMBERS, shares):
        review.new_unit(unit, "rejected", share)
    sentence = "Es ist keine Einheit zur Übernahme vorgesehen. " + step
    assert review.line() == ("BLOCKER", sentence) and review.refusal() == ("OPEN_BLOCKER", sentence)


@pytest.mark.parametrize("management", ["WEG", "SEV"])
@pytest.mark.parametrize("scale", ["ACCEPTED", "REJECTED"])
def test_an_import_without_units_leads_to_the_manual_way(management, scale):
    review = Review(True, management)
    review.scale(status=scale)
    counted = "Von 1.000 Miteigentumsanteilen ist keiner zugeordnet. " if scale == "ACCEPTED" else ""
    sentence = (
        f"Es wurden keine Einheiten erkannt. {counted}"
        "Bitte legen Sie unter „Objekte“ das Objekt und anschließend die Einheiten manuell an."
    )
    assert review.line() == ("BLOCKER", sentence) and review.refusal() == ("OPEN_BLOCKER", sentence)


@pytest.mark.parametrize(("numbers", "names"), [
    (("1", None), "eine Einheit ohne lesbare Nummer"),
    (("1", None, None), "mehrere Einheiten ohne lesbare Nummer"),
    (("1", "10", "2", "3"), "Einheit 2, Einheit 3 und Einheit 10"),
    (("1", "2", "3", "4", "5", "6"), "Einheit 2, Einheit 3, Einheit 4, Einheit 5 und Einheit 6"),
    (("1", "2", "3", "4", "5", "6", "7"), "Einheit 2, Einheit 3, Einheit 4, Einheit 5, Einheit 6 und weitere Einheiten"),
])
def test_the_sentence_names_at_most_five_units_in_a_fixed_order(numbers, names):
    review = new_review()
    for index, unit in enumerate(numbers):
        review.new_unit(unit, "unreadable" if index else "known", 450)
    assert f"Betroffen: {names}. Bitte " in review.line()[1]
    review.rows.reverse()
    assert f"Betroffen: {names}. Bitte " in review.line()[1]


@pytest.mark.parametrize(("stored", "unit", "code"), [
    ({"1": 450, "2": 550}, "7", "UNIT_MATCH_NOT_FOUND"),
    ({"1": 450, "2": 450, " 1 ": 100}, "1", "AMBIGUOUS_UNIT_MATCH"),
])
def test_a_share_that_fits_no_single_unit_never_changes_the_sum(stored, unit, code):
    """Approval refuses it by its own rule. The total speaks about units the property will have."""
    review = existing_review(stored)
    review.add("UNIT_FIELD", f"unit:{unit}", "number", text(unit), operation="KEEP", previous=text(unit))
    review.add("UNIT_FIELD", f"unit:{unit}", "mea", mea(400), operation="UPDATE", previous=mea(450))
    line = review.line()
    assert line is None if unit == "7" else line[0] == "WARNING" and line[1].startswith(UNCLEAR)
    assert review.refusal()[0] == code


def test_an_import_that_reads_no_share_says_nothing_about_the_property():
    review = existing_review({"1": 450, "2": None})
    review.coverage = None
    review.add("PROPERTY_FIELD", "property:main", "city", text("Dorf"), operation="UPDATE", previous=text("Ort"))
    assert review.line() is None and review.refusal() is None
    review.scale(operation="KEEP", previous=integer(1000))
    assert review.line() == ("WARNING", UNCLEAR + "Betroffen: Einheit 2.")


def test_a_stored_unit_without_a_share_leads_to_the_property():
    review = existing_review({"1": 450, "2": None})
    review.stored_unit("3", 400, mea(450))
    sentence = NO_SHARE + (
        "Betroffen: Einheit 2. Bitte ergänzen Sie die Anteile beim Objekt "
        "oder lehnen Sie alle Änderungen an Anteilen und Skala ab."
    )
    assert review.line() == ("BLOCKER", sentence) and review.refusal() == ("OPEN_BLOCKER", sentence)
    # On a changed scale a share entered at the property would still be on the old one.
    review.rescale()
    review.rows[:] = [row for row in review.rows if row.subject_key != "unit:3"]
    review.stored[:] = review.stored[1:2]
    assert review.line()[1].endswith("Betroffen: Einheit 2. Bitte lehnen Sie alle Änderungen an Anteilen und Skala ab.")


def test_the_line_opens_the_card_when_one_proposal_alone_is_behind_it():
    review = new_review()
    review.new_unit("1", "known", 450)
    row = review.new_unit("2", "unreadable", 550)
    line, *incomplete = open_issues([], review.graph())
    assert line.candidate_id == row.id and [(own.code, own.candidate_id) for own in incomplete] == [("INCOMPLETE_UNIT", row.id)]
    review.new_unit("3", "unreadable", 100)
    line, *incomplete = open_issues([], review.graph())
    assert line.candidate_id is None and len(incomplete) == 2


@pytest.mark.parametrize("details", [None, {}, {"mea_set_status": "unrecognized"}, {"mea_set_status": []}])
def test_only_explicit_complete_coverage_requires_a_full_existing_total(details):
    review = Review(False, "WEG").on_property()
    review.stored_unit("1", 450)
    review.new_unit("2", "known", 450)
    record, = review.notices()
    record.details_json = details
    graph = review.graph()
    line, = open_issues([record], graph)
    assert (line.id, line.severity, blocker_message(line, graph)) == (record.id, "WARNING", SHORT)


def test_decisions_without_live_property_use_the_previous_scale_and_kept_share():
    review = Review(False, "WEG")
    review.rescale("REJECTED")
    review.add("UNIT_FIELD", "unit:1", "number", text("1"), operation="KEEP")
    review.add("UNIT_FIELD", "unit:1", "mea", mea(450), operation="KEEP")
    review.add("UNIT_FIELD", "unit:2", "number", text("2"), operation="KEEP")
    review.add("UNIT_FIELD", "unit:2", "mea", mea(4500, 10000), operation="UPDATE",
               previous=mea(450), status="REJECTED")
    graph = EffectiveGraph.from_candidates(review.rows, mode=review.item.mode, scale=None)
    line, = open_issues([], graph)
    assert (line.severity, blocker_message(line, graph)) == ("WARNING", SHORT)


def test_an_out_of_range_stored_share_is_unknown_even_when_integral():
    review = existing_review({"1": 1001})
    review.stored_unit("2", 400, mea(450))
    severity, message = review.line()
    assert severity == "BLOCKER" and message.startswith(NO_SHARE + "Betroffen: Einheit 1.")
    assert review.refusal() == ("OPEN_BLOCKER", message)


def test_matching_one_of_two_stored_shares_does_not_resolve_an_ambiguous_number():
    review = existing_review({"1": 450, " 1 ": 100, "2": 450})
    review.add("UNIT_FIELD", "unit:1", "number", text("1"), operation="KEEP")
    review.add("UNIT_FIELD", "unit:1", "mea", mea(100), operation="UPDATE", previous=mea(450))
    for _ in range(2):
        severity, message = review.line()
        assert severity == "WARNING" and message.startswith(UNCLEAR)
        assert review.refusal()[0] == "AMBIGUOUS_UNIT_MATCH"
        review.stored.reverse()
