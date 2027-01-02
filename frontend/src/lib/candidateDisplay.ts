import type { DeclarationCandidate } from "../api/types";
import { formatDate, formatDecimal } from "./format";
import { formatMeaFraction, formatMeaNumber } from "./mea";
import { knowledgeStatusLabels, managementLabel, masterImportLabel, ruleTopicLabel, usageLabel } from "./domainLabels";
import { extraRows, keyName, plainText, ruleEffectRows, ruleScopeText, ruleValidityText, unitDisplayName, unitText, type DisplayRow } from "./ruleDisplay";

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
  if (kind === "MEA" || kind === "FRACTION") return formatMeaFraction(String(fact.numerator), String(fact.denominator));
  if (kind === "BOOLEAN") return value ? "Ja" : "Nein";
  if (kind === "DATE") return formatDate(String(value));
  if (kind === "PERCENTAGE") return `${formatDecimal(String(value))} %`;
  if (kind === "DECIMAL") return `${formatDecimal(String(value))}${typeof fact.unit === "string" && fact.unit ? ` ${fact.unit}` : field === "area" || field === "heated_area" ? " m²" : ""}`;
  if (kind === "INTEGER") return field === "mea_denominator" ? formatMeaNumber(String(value)) : String(value);
  if (value === undefined || value === null) return "—";
  if (isObject(value) || Array.isArray(value)) return plainText(value);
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

/** An assignment can hold a single reference or several conflicting readings. */
function mapUnitReference(value: unknown, convert: (key: string) => string): unknown {
  if (typeof value === "string") return convert(value);
  if (!isObject(value)) return value;
  if (Array.isArray(value.alternatives)) {
    return { ...value, alternatives: value.alternatives.map(item => mapUnitReference(item, convert)) };
  }
  return typeof value.value === "string" ? { ...value, value: convert(value.value) } : value;
}

/** The listed fields in their order, then every other field of the proposal under its own label: nothing is dropped. */
function factRows(value: Json, order: string[], unitName: (key: string) => string): DisplayRow[] {
  const fields = [...order, ...Object.keys(value).filter(field => !order.includes(field))];
  return fields.filter(field => value[field] !== undefined && value[field] !== null).map(field => ({
    label: masterImportLabel(field),
    value: factText(field, field === "unit_subject_key" ? mapUnitReference(value[field], unitName) : value[field]),
  }));
}

const RULE_KEYS = [
  "subject_key", "title", "topic", "summary", "scope", "effect", "proposed_status", "valid_from", "valid_to",
  "supersedes_subject_keys", "conflicts_with_subject_keys", "clarification_needed",
] as const;

/** The rows of one rule (or of one alternative of it). A key the schema does not know follows, under its own label. */
function ruleRows(rule: Json, subjectKey: string, withTitle: boolean, unitName: (key: string) => string): DisplayRow[] {
  const rows: DisplayRow[] = [];
  const handled = new Set<string>();
  const take = (key: string, ok: boolean) => { if (ok) handled.add(key); return ok; };
  const text = (key: string) => typeof rule[key] === "string";
  // The title is the heading of a single rule and a row of each alternative of a conflict.
  if (take("title", text("title")) && withTitle) rows.push({ label: masterImportLabel("title"), value: String(rule.title) });
  // The subject of a rule is its candidate's subject: shown only where it differs.
  if (take("subject_key", text("subject_key")) && keyName(String(rule.subject_key)) !== keyName(subjectKey)) {
    const key = String(rule.subject_key);
    rows.push({ label: masterImportLabel("subject_key"), value: key.startsWith("unit:") ? unitText(key, unitName) : keyName(key) });
  }
  if (take("topic", text("topic"))) rows.push({ label: masterImportLabel("topic"), value: ruleTopicLabel(String(rule.topic)) });
  if (take("summary", text("summary"))) rows.push({ label: masterImportLabel("summary"), value: String(rule.summary) });
  if (take("scope", isObject(rule.scope))) rows.push({ label: masterImportLabel("scope"), value: ruleScopeText(rule.scope as Json, unitName) });
  if (take("effect", isObject(rule.effect))) rows.push(...ruleEffectRows(rule.effect as Json, unitName));
  const validity = ruleValidityText(rule.proposed_status, rule.valid_from, rule.valid_to);
  if (validity) rows.push({ label: masterImportLabel("proposed_status"), value: validity });
  // A status or date that the validity line cannot read stays visible as an entry of its own.
  take("proposed_status", rule.proposed_status == null || (typeof rule.proposed_status === "string" && Object.hasOwn(knowledgeStatusLabels, rule.proposed_status)));
  for (const key of ["valid_from", "valid_to"]) take(key, rule[key] == null || typeof rule[key] === "string");
  const names = (value: unknown) => (Array.isArray(value) ? value : []).filter((item): item is string => typeof item === "string").map(keyName).join(", ");
  for (const key of ["supersedes_subject_keys", "conflicts_with_subject_keys"] as const) {
    if (take(key, Array.isArray(rule[key]) && (rule[key] as unknown[]).every(item => typeof item === "string")) && names(rule[key])) rows.push({ label: masterImportLabel(key), value: names(rule[key]) });
  }
  if (take("clarification_needed", typeof rule.clarification_needed === "boolean") && rule.clarification_needed) rows.push({ label: masterImportLabel("clarification_needed"), value: "Ja" });
  // What no row above showed: an entry of the wrong type, and every key the schema does not name.
  return [...rows, ...extraRows(rule, RULE_KEYS.filter(key => handled.has(key)))];
}

export function proposalValue(candidate: DeclarationCandidate) {
  return candidate.review_status === "CORRECTED" && candidate.corrected_value_json
    ? candidate.corrected_value_json : candidate.proposed_value_json;
}

// Matched units carry number and usage in separate proposals under the same subject.
export function unitNameLookup(candidates: DeclarationCandidate[]) {
  const numbers = new Map<string, string>();
  const usages = new Map<string, string>();
  for (const candidate of candidates) {
    const { candidate_type, subject_key, field_key } = candidate;
    const proposed = proposalValue(candidate);
    if (candidate_type === "UNIT_CREATE") {
      if (proposed?.number) numbers.set(subject_key, factText("number", proposed.number));
      if (proposed?.usage_type) usages.set(subject_key, factText("usage_type", proposed.usage_type));
    } else if (candidate_type === "UNIT_FIELD") {
      if (field_key === "number") numbers.set(subject_key, factText(field_key, proposed));
      if (field_key === "usage_type") usages.set(subject_key, factText(field_key, proposed));
    }
  }
  const counts = new Map<string, number>();
  for (const number of numbers.values()) counts.set(number, (counts.get(number) ?? 0) + 1);
  return (key: string) => {
    const number = numbers.get(key);
    if (!number && unitDisplayName(key) === "[unreadable]") return "ohne lesbare Nummer";
    const repeated = number && (counts.get(number) ?? 0) > 1;
    return unitDisplayName(key, number, repeated ? usages.get(key) : undefined);
  };
}

/** Everything the review shows of one proposal, in German words and with no stored code or JSON. */
export function candidateView(candidate: DeclarationCandidate, documentTitles: ReadonlyMap<string, string>, unitName: (key: string) => string = unitNameLookup([candidate])): CandidateView {
  const proposed = proposalValue(candidate) ?? {};
  const base = { single: false, previous: "—", proposed: "—", rows: [] as DisplayRow[] };
  switch (candidate.candidate_type) {
    case "UNIT_CREATE": {
      const number = unitName(candidate.subject_key);
      const location = proposed.location ? factText("location", proposed.location) : "";
      return { ...base, heading: `Einheit ${number}${location ? ` · ${location}` : ""}`.replace("Einheit —", "Einheit"),
        rows: factRows(proposed, ["number", "location", "building_part", "usage_type", "type", "area", "heated_area", "mea"], unitName) };
    }
    case "LEGAL_REFERENCE":
      return { ...base, heading: proposed.reference_type ? `Rechtlicher Bezug: ${factText("reference_type", proposed.reference_type)}` : "Rechtlicher Bezug",
        rows: factRows(proposed, ["reference_type", "district", "cadastral_district", "field_number", "parcel", "sheet", "details"], unitName) };
    case "ASSIGNMENT":
      return { ...base, heading: proposed.designation ? `Zuordnung: ${factText("designation", proposed.designation)}` : "Zuordnung",
        rows: factRows(proposed, ["assignment_type", "designation", "unit_subject_key", "location", "description", "details"], unitName) };
    case "DOCUMENT_RELATION": {
      const source = documentTitles.get(candidate.subject_key);
      const key = String(proposed.target_document_key ?? "");
      const target = documentTitles.get(key) ?? key;
      const type = String(proposed.relation_type ?? "");
      return { ...base, heading: source ? `Dokumentbeziehung: ${source}` : "Dokumentbeziehung", rows: [
        { label: "Art", value: RELATION_LABELS[type] ?? (type ? `Beziehung „${codeText(type)}“` : "Beziehung") },
        ...(target ? [{ label: masterImportLabel("target_document_key"), value: target }] : []),
        ...extraRows(proposed, ["relation_type", "target_document_key"]),
      ] };
    }
    case "RULE": {
      const { alternatives, ...rest } = proposed;
      if (!Array.isArray(alternatives)) {
        return { ...base, heading: typeof proposed.title === "string" ? `Regel: ${proposed.title}` : "Regel", rows: ruleRows(proposed, candidate.subject_key, false, unitName) };
      }
      // Conflicting readings of one rule: every reading is a block of rows of its own, so that none is hidden behind the first.
      const rows = alternatives.flatMap((item, index): DisplayRow[] => {
        const prefix = (row: DisplayRow) => ({ label: `Fassung ${index + 1} · ${row.label}`, value: row.value });
        return isObject(item) ? ruleRows(item, candidate.subject_key, true, unitName).map(prefix) : [prefix({ label: "Angabe", value: plainText(item) })];
      });
      const first = alternatives.find(isObject);
      return { ...base, heading: `${typeof first?.title === "string" ? `Regel: ${first.title}` : "Regel"} · ${alternatives.length} abweichende Fassungen`,
        rows: [...rows, ...extraRows(rest, [])] };
    }
    case "UNIT_FIELD":
      return { ...base, single: true, heading: `Einheit ${unitName(candidate.subject_key)}: ${masterImportLabel(candidate.field_key ?? "")}`,
        previous: factText(candidate.field_key, candidate.previous_value_json), proposed: factText(candidate.field_key, proposed) };
    case "MEA_RESCALE":
      return { ...base, single: true, heading: "Neue MEA-Skala",
        previous: factText(candidate.field_key, candidate.previous_value_json), proposed: factText(candidate.field_key, proposed) };
    default:
      return { ...base, single: true, heading: masterImportLabel(candidate.field_key ?? ""),
        previous: factText(candidate.field_key, candidate.previous_value_json), proposed: factText(candidate.field_key, proposed) };
  }
}
