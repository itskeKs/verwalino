import type { DeclarationCandidate, PropertyRule } from "../api/types";

const text = (value: string) => ({ kind: "TEXT", value });
export const keys = ["unit:1#1", "unit:1#2", "unit:2"];
export function proposal(id: string, candidate_type: DeclarationCandidate["candidate_type"], proposed_value_json: Record<string, unknown>): DeclarationCandidate {
  return {
    id, candidate_type, stable_key: id, subject_key: id, operation: "CREATE", field_key: null,
    proposed_value_json, previous_value_json: null, corrected_value_json: null,
    confidence: "0.98", risk_class: "CRITICAL", requires_individual_review: true, review_status: "PENDING",
    review_comment: null, issues: [], evidence: [{ id, document_id: "doc", pdf_page: 1, printed_page: null,
      field_path: "unit_subject_key", section_ref: null, quote: "Zufahrt zum Hof" }],
  };
}

function references(key: string) {
  return {
    scope: { unit_subject_keys: [key], additional_scope: [key] },
    effect: { responsibility: [key], allocation_formula: { parts: [{ label: "Kosten", applies_to: [key] }] } },
  };
}

export const approvedRule: PropertyRule = {
  id: "rule", kind: "RULE", topic: "REPAIRS", title: "Zufahrt", summary: "Zufahrt freihalten.",
  status: "EFFECTIVE", ...references("unit:G1"), sources: [], score: 1, relations: [],
};

export function proposals(matched: boolean) {
  const units = keys.flatMap((subject_key, i) => {
    const fields = { number: text(i === 2 ? "2" : "1"), usage_type: text(i === 1 ? "STELLPLATZ" : "WOHNUNG") };
    if (!matched) return [{ ...proposal("new" + i, "UNIT_CREATE", fields), subject_key }];
    return Object.entries(fields).map(([field_key, fact]) => ({
      ...proposal(field_key + i, "UNIT_FIELD", fact), field_key, subject_key, previous_value_json: fact, operation: "KEEP" as const,
    }));
  });
  const rule = { title: "Zufahrt", subject_key: keys[1], ...references(keys[1]) };
  return [
    ...units,
    proposal("ambiguous", "ASSIGNMENT", { unit_subject_key: text("unit:1") }),
    proposal("single", "ASSIGNMENT", { designation: text("Keller"), unit_subject_key: text(keys[2]) }),
    proposal("options", "ASSIGNMENT", { designation: text("Hof"), unit_subject_key: { alternatives: keys.map(text) } }),
    proposal("scope", "RULE", rule),
    proposal("versions", "RULE", { alternatives: [rule, { ...rule, ...references(keys[0]) }] }),
  ];
}
