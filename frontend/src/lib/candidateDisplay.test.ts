import { describe, expect, it } from "vitest";
import type { DeclarationCandidate } from "../api/types";
import { candidateView, factText } from "./candidateDisplay";
import { unitLabels } from "./unitLabels";
import { masterImportLabel } from "./domainLabels";
import { ruleEffectRows, ruleScopeText } from "./ruleDisplay";

const text = (value: string) => ({ kind: "TEXT", value });
const titles = new Map([["document-1", "Teilungserklärung"]]);

function candidate(overrides: Partial<DeclarationCandidate>): DeclarationCandidate {
  return {
    id: "c", stable_key: "k", candidate_type: "RULE", subject_key: "rule:heating", field_key: null, operation: "CREATE",
    previous_value_json: null, proposed_value_json: {}, corrected_value_json: null, confidence: "0.9", risk_class: "CRITICAL",
    requires_individual_review: true, review_status: "PENDING", review_comment: null, evidence: [], issues: [], ...overrides,
  };
}

const rule = (title: string, summary: string, extra: Record<string, unknown> = {}) => ({
  subject_key: "rule:heating", title, topic: "heating", summary,
  scope: { all_units: true, unit_subject_keys: [], building_parts: [], participant_groups: [], additional_scope: [] },
  effect: { obligation: summary, responsibility: [], exceptions: [] },
  proposed_status: "EFFECTIVE", supersedes_subject_keys: [], conflicts_with_subject_keys: [], clarification_needed: false, ...extra,
});

/** What a person reads: no stored code, key or JSON. */
const readable = (rows: { label: string; value: string }[]) => rows.map(row => `${row.label}: ${row.value}`).join("\n");
const STORED = /[{}"]|\[object|undefined|\bnull\b/;

describe("a rule with conflicting alternatives", () => {
  const view = candidateView(candidate({ proposed_value_json: { alternatives: [
    rule("Heizkosten", "Verteilung nach Verbrauch"),
    rule("Heizkosten", "Verteilung nach Fläche", { valid_from: "2026-01-01", clarification_needed: true }),
    rule("Heizkosten neu", "Verteilung nach Köpfen", { subject_key: "rule:warmwasser" }),
  ] } }), titles);

  it("shows every alternative as labelled German rows, not only the first and a count", () => {
    const rows = readable(view.rows);
    expect(view.heading).toBe("Regel: Heizkosten · 3 abweichende Fassungen");
    for (const summary of ["nach Verbrauch", "nach Fläche", "nach Köpfen"]) expect(rows).toContain(summary);
    expect(rows).toContain("Fassung 1 · Zusammenfassung: Verteilung nach Verbrauch");
    expect(rows).toContain("Fassung 2 · Zusammenfassung: Verteilung nach Fläche");
    expect(rows).toContain("Fassung 3 · Titel: Heizkosten neu");
    expect(rows).toContain("Fassung 2 · Gültigkeit: Geltend · ab 01.01.2026");
    expect(rows).toContain("Fassung 2 · Klärungsbedarf: Ja");
    // A reading about another subject names it; the shared subject is the card's own.
    expect(rows).toContain("Fassung 3 · Gegenstand: rule:warmwasser");
    expect(rows).not.toContain("Fassung 1 · Gegenstand");
    expect(rows).not.toMatch(STORED);
  });

  it("gives every row a label of its own", () => {
    const labels = view.rows.map(row => row.label);
    expect(new Set(labels).size).toBe(labels.length);
  });
});

describe("a key without a label stays visible", () => {
  it("shows an unknown field of a new unit under a distinguishable label, next to the known ones", () => {
    const { rows } = candidateView(candidate({ candidate_type: "UNIT_CREATE", subject_key: "unit:1", proposed_value_json: {
      number: text("1"), type: text("Maisonette"), floor_level: { kind: "INTEGER", value: 2 }, note: { alternatives: [text("A"), text("B")] },
    } }), titles);
    expect(readable(rows)).toBe([
      "Nummer: 1", "Typ: Maisonette", "Weitere Angabe „floor level“: 2", "Weitere Angabe „note“: A oder B",
    ].join("\n"));
  });

  it("labels the unknown field of a legal reference and an assignment too", () => {
    expect(readable(candidateView(candidate({ candidate_type: "LEGAL_REFERENCE", proposed_value_json: { sheet: text("12"), land_register: text("Bd. 4") } }), titles).rows))
      .toBe("Grundbuchblatt: 12\nWeitere Angabe „land register“: Bd. 4");
    expect(readable(candidateView(candidate({ candidate_type: "ASSIGNMENT", proposed_value_json: { designation: text("Keller 2"), floor: text("UG") } }), titles).rows))
      .toBe("Bezeichnung: Keller 2\nWeitere Angabe „floor“: UG");
  });

  it("shows an unknown rule key, scope key and effect key with the value they hold", () => {
    const proposed = rule("Heizkosten", "Nach Verbrauch", { new_flag: true, remark: { text: "prüfen", level: 2 } });
    proposed.scope = { ...proposed.scope, floors: ["EG", "1. OG"] } as typeof proposed.scope;
    proposed.effect = { ...proposed.effect, penalty: "Mahnung" } as typeof proposed.effect;
    const rows = readable(candidateView(candidate({ proposed_value_json: proposed }), titles).rows);
    expect(rows).toContain("Weitere Angabe „new flag“: Ja");
    expect(rows).toContain("Weitere Angabe „remark“: Weitere Angabe „text“: prüfen · Weitere Angabe „level“: 2");
    expect(rows).toContain("Alle Einheiten · Weitere Angabe „floors“: EG, 1. OG");
    expect(rows).toContain("Weitere Angabe „penalty“: Mahnung");
    expect(ruleScopeText({ floors: ["EG"] })).toBe("Weitere Angabe „floors“: EG");
    expect(ruleEffectRows({ penalty: "Mahnung" })).toEqual([{ label: "Weitere Angabe „penalty“", value: "Mahnung" }]);
  });

  it("keeps a relation whose target is not an uploaded document, and an unknown relation type", () => {
    expect(candidateView(candidate({ candidate_type: "DOCUMENT_RELATION", subject_key: "document-1", proposed_value_json: {
      relation_type: "REPLACES", target_document_key: "Nachtrag 2019",
    } }), titles).rows).toEqual([
      { label: "Art", value: "Beziehung „Replaces“" }, { label: "Bezogenes Dokument", value: "Nachtrag 2019" },
    ]);
  });

  it("names a field of a single value by its label or by its own name", () => {
    expect(masterImportLabel("type")).toBe("Typ");
    expect(masterImportLabel("some_new_key")).toBe("Weitere Angabe „some new key“");
    expect(candidateView(candidate({ candidate_type: "UNIT_FIELD", subject_key: "unit:3", field_key: "type", previous_value_json: text("Wohnung"), proposed_value_json: text("Atelier") }), titles).heading)
      .toBe("Einheit 3: Typ");
    expect(candidateView(candidate({ candidate_type: "UNIT_FIELD", subject_key: "unit:1#2", field_key: "area" }), titles).heading)
      .toBe("Einheit 1: Fläche");
  });

  it("reads a value object with an unknown shape instead of printing [object Object]", () => {
    expect(factText("remark", { kind: "TEXT", value: { a: 1 } })).toBe("Weitere Angabe „a“: 1");
    expect(factText("remark", { kind: "AMOUNT", amount: "5.5" })).toBe("Weitere Angabe „amount“: 5.5");
  });
});

// Every key the backend schema can send for a candidate (backend/app/declarations/schemas.py, policy.py); the backend test
// test_declaration_candidate_labels.py keeps this list and the labels in step.
const SCHEMA_KEYS = [
  "name", "street", "zip_code", "city", "management_type", "mea_denominator",
  "number", "location", "usage_type", "type", "area", "heated_area", "building_part", "mea",
  "reference_type", "district", "cadastral_district", "field_number", "parcel", "sheet", "details",
  "assignment_type", "designation", "description", "unit_subject_key",
  "relation_type", "target_document_key",
  "subject_key", "title", "topic", "summary", "scope", "effect", "proposed_status", "supersedes_subject_keys", "conflicts_with_subject_keys", "clarification_needed",
  "all_units", "unit_subject_keys", "building_parts", "participant_groups", "additional_scope",
  "obligation", "entitlement", "responsibility", "allocation_formula", "exceptions", "consequence", "administrative_note",
  "declared_complete", "parts", "label", "basis", "share", "applies_to",
];

it("labels every key of the backend schema in German words", () => {
  for (const key of SCHEMA_KEYS) expect(masterImportLabel(key), key).not.toMatch(/Weitere Angabe|_/);
});

describe("a MEA figure", () => {
  it("is written in the German number format of the unit page, as a fraction and as a scale", () => {
    expect(factText("mea", { kind: "MEA", numerator: 1250, denominator: 10000 })).toBe("1.250 / 10.000");
    expect(factText("mea", { kind: "MEA", numerator: 250, denominator: 1000 })).toBe("250 / 1.000");
    expect(factText("share", { kind: "FRACTION", numerator: 1, denominator: 3 })).toBe("1 / 3");
    const view = candidateView(candidate({ candidate_type: "MEA_RESCALE", field_key: "mea_denominator",
      previous_value_json: { kind: "INTEGER", value: 1000 }, proposed_value_json: { kind: "INTEGER", value: 10000 } }), titles);
    expect([view.heading, view.previous, view.proposed]).toEqual(["Neue MEA-Skala", "1.000", "10.000"]);
    expect(factText("construction_year", { kind: "INTEGER", value: 1998 })).toBe("1998");
  });
});


it("adds a location only once and keeps printed hashes in approved numbers", () => {
  const flats = ["EG links", "EG rechts"].map((location, i) => candidate({
    candidate_type: "UNIT_CREATE", subject_key: "unit:1#" + (i + 1),
    proposed_value_json: { number: text("1"), usage_type: text("WOHNUNG"), location: text(location) },
  }));
  expect(candidateView(flats[0], titles, unitLabels(flats).label).heading).toBe("Einheit 1 (Wohnung, EG links)");
  expect(ruleScopeText({ unit_subject_keys: ["unit:G#3"], additional_scope: ["unit:G1"] }))
    .toBe("Einheiten G#3 · Außerdem Einheit G1");
});
