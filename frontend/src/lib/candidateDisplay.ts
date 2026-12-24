import type { DeclarationCandidate } from "../api/types";
import { formatDate, formatDecimal } from "./format";
import { managementLabel, masterImportLabel, ruleTopicLabel, usageLabel } from "./domainLabels";
import { keyName, ruleEffectRows, ruleScopeText, ruleValidityText, type DisplayRow } from "./ruleDisplay";

type Json = Record<string, unknown>;
const isObject = (value: unknown): value is Json => typeof value === "object" && value !== null && !Array.isArray(value);

const RELATION_LABELS: Record<string, string> = { AMENDS: "Ändert", SUPPLEMENTS: "Ergänzt", REFERENCES: "Verweist auf" };

// Values of the assignment and legal reference types that the reading model writes as codes.
const KIND_LABELS: Record<string, string> = {
  STELLPLATZ: "Stellplatz", KELLER: "Keller", GARTEN: "Garten", SONDERNUTZUNGSRECHT: "Sondernutzungsrecht", TERRASSE: "Terrasse",
  BALKON: "Balkon", GRUNDBUCH: "Grundbuch", FLURSTUECK: "Flurstück", FLURSTÜCK: "Flurstück",
};

/** A code written in capitals shows as a word; a text the model wrote in words stays. */
function codeText(value: string): string {
  const known = KIND_LABELS[value.toUpperCase()];
  if (known) return known;
  return /^[A-ZÄÖÜ0-9_ ]+$/.test(value) ? value.charAt(0) + value.slice(1).toLowerCase().replaceAll("_", " ") : value;
}

/** One normalized value of the reading model (`{ kind, value, … }`) as German text; `field` decides which words a code becomes. */
export function factText(field: string | null, fact: unknown): string {
  if (fact === null || fact === undefined) return "—";
  if (Array.isArray(fact)) return fact.map(item => factText(field, item)).join(", ");
  if (!isObject(fact)) return String(fact);
  if (Array.isArray(fact.alternatives)) return fact.alternatives.map(item => factText(field, item)).join(" oder ");
  // A value with more than the model's schema holds keeps every detail, each with its German label.
  const extra = Object.keys(fact).filter(key => !["kind", "value", "unit", "numerator", "denominator"].includes(key));
  if (extra.length) {
    return Object.entries(fact).filter(([key]) => key !== "kind")
      .map(([key, item]) => `${key === "value" ? "Wert" : masterImportLabel(key)}: ${factText(key === "value" ? field : key, item)}`).join(" · ");
  }
  const { kind, value } = fact;
  if (kind === "MEA" || kind === "FRACTION") return `${fact.numerator} / ${fact.denominator}`;
  if (kind === "BOOLEAN") return value ? "Ja" : "Nein";
  if (kind === "DATE") return formatDate(String(value));
  if (kind === "PERCENTAGE") return `${formatDecimal(String(value))} %`;
  if (kind === "DECIMAL") return `${formatDecimal(String(value))}${typeof fact.unit === "string" && fact.unit ? ` ${fact.unit}` : field === "area" || field === "heated_area" ? " m²" : ""}`;
  if (kind === "INTEGER") return String(value);
  if (value === undefined || value === null) return "—";
  const text = String(value);
  if (field === "management_type") return managementLabel(text);
  if (field === "usage_type") return usageLabel(text);
  if (field === "reference_type" || field === "assignment_type") return codeText(text);
  return text;
}

export interface CandidateView {
  heading: string;
  /** A single value: shown as old and proposed text. */
  single: boolean;
  previous: string;
  proposed: string;
  /** A composite proposal: labelled rows. */
  rows: DisplayRow[];
}

function factRows(value: Json, order: string[], unitName: (key: string) => string): DisplayRow[] {
  return order.filter(field => value[field] !== undefined && value[field] !== null).map(field => ({
    label: masterImportLabel(field),
    value: field === "unit_subject_key" ? unitName(factText(field, value[field])) : factText(field, value[field]),
  }));
}

/** Everything the review shows of one proposal, in German words and with no stored code or JSON. */
export function candidateView(candidate: DeclarationCandidate, documentTitles: ReadonlyMap<string, string>, unitName: (key: string) => string = keyName): CandidateView {
  const proposed = candidate.proposed_value_json ?? {};
  const base = { single: false, previous: "—", proposed: "—", rows: [] as DisplayRow[] };
  switch (candidate.candidate_type) {
    case "UNIT_CREATE": {
      const number = factText("number", proposed.number);
      const location = proposed.location ? factText("location", proposed.location) : "";
      return { ...base, heading: `Einheit ${number}${location ? ` · ${location}` : ""}`.replace("Einheit —", "Einheit"),
        rows: factRows(proposed, ["number", "location", "building_part", "usage_type", "area", "heated_area", "mea"], unitName) };
    }
    case "LEGAL_REFERENCE":
      return { ...base, heading: proposed.reference_type ? `Rechtlicher Bezug: ${factText("reference_type", proposed.reference_type)}` : "Rechtlicher Bezug",
        rows: factRows(proposed, ["reference_type", "district", "cadastral_district", "field_number", "parcel", "sheet", "details"], unitName) };
    case "ASSIGNMENT":
      return { ...base, heading: proposed.designation ? `Zuordnung: ${factText("designation", proposed.designation)}` : "Zuordnung",
        rows: factRows(proposed, ["assignment_type", "designation", "unit_subject_key", "location", "description", "details"], unitName) };
    case "DOCUMENT_RELATION": {
      const source = documentTitles.get(candidate.subject_key);
      const target = documentTitles.get(String(proposed.target_document_key ?? ""));
      return { ...base, heading: source ? `Dokumentbeziehung: ${source}` : "Dokumentbeziehung", rows: [
        { label: "Art", value: RELATION_LABELS[String(proposed.relation_type)] ?? "Beziehung" },
        ...(target ? [{ label: "Bezogenes Dokument", value: target }] : []),
      ] };
    }
    case "RULE": {
      const alternatives = Array.isArray(proposed.alternatives) ? proposed.alternatives.filter(isObject) : [proposed];
      const rule = alternatives[0] ?? {};
      const rows: DisplayRow[] = alternatives.length > 1 ? [{ label: "Abweichende Fassungen", value: `${alternatives.length}` }] : [];
      if (typeof rule.topic === "string") rows.push({ label: "Thema", value: ruleTopicLabel(rule.topic) });
      if (typeof rule.summary === "string") rows.push({ label: "Zusammenfassung", value: rule.summary });
      if (isObject(rule.scope)) rows.push({ label: "Geltungsbereich", value: ruleScopeText(rule.scope) });
      if (isObject(rule.effect)) rows.push(...ruleEffectRows(rule.effect));
      const validity = ruleValidityText(rule.proposed_status, rule.valid_from, rule.valid_to);
      if (validity) rows.push({ label: "Gültigkeit", value: validity });
      const names = (value: unknown) => (Array.isArray(value) ? value : []).filter((item): item is string => typeof item === "string").map(keyName).join(", ");
      if (names(rule.supersedes_subject_keys)) rows.push({ label: "Ablösungen", value: names(rule.supersedes_subject_keys) });
      if (names(rule.conflicts_with_subject_keys)) rows.push({ label: "Konflikte", value: names(rule.conflicts_with_subject_keys) });
      return { ...base, heading: typeof rule.title === "string" ? `Regel: ${rule.title}` : "Regel", rows };
    }
    case "UNIT_FIELD":
      return { ...base, single: true, heading: `Einheit ${keyName(candidate.subject_key)}: ${masterImportLabel(candidate.field_key ?? "")}`,
        previous: factText(candidate.field_key, candidate.previous_value_json), proposed: factText(candidate.field_key, candidate.proposed_value_json) };
    case "MEA_RESCALE":
      return { ...base, single: true, heading: "Neue MEA-Skala",
        previous: factText(candidate.field_key, candidate.previous_value_json), proposed: factText(candidate.field_key, candidate.proposed_value_json) };
    default:
      return { ...base, single: true, heading: masterImportLabel(candidate.field_key ?? ""),
        previous: factText(candidate.field_key, candidate.previous_value_json), proposed: factText(candidate.field_key, candidate.proposed_value_json) };
  }
}
