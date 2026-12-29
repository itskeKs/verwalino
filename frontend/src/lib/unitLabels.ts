import type { DeclarationCandidate } from "../api/types";
import { usageLabel } from "./domainLabels";

// Unicode case expansion matters for German spellings such as Straße and STRASSE.
export const normalizeLabel = (value: string) => value.normalize("NFKC").trim().replace(/\s+/gu, " ")
  .toLowerCase().replaceAll("ß", "ss").replaceAll("ς", "σ");
const fallback = (key: string) => key.replace(/^[^:]*:/, "").replace(/#\d+$/, "");
const fields = ["number", "usage_type", "location", "building_part"] as const;
const parts = [
  ["usage_type", "ohne Nutzungsart"], ["location", "ohne Lage"], ["building_part", "ohne Gebäudeteil"],
] as const;

interface Unit {
  key: string;
  number: string;
  usage_type?: string;
  location?: string;
  building_part?: string;
  original?: string;
  rejected: boolean;
  details: string[];
}

function read(value: unknown) {
  if (value && typeof value === "object" && "value" in value) value = value.value;
  return typeof value === "string" ? value.trim() : "";
}

function groupBy(units: Unit[], name: (unit: Unit) => string) {
  const groups = new Map<string, Unit[]>();
  for (const unit of units) {
    const key = normalizeLabel(name(unit));
    const group = groups.get(key) ?? [];
    group.push(unit);
    groups.set(key, group);
  }
  return groups;
}

function name(unit: Unit) {
  return unit.number + (unit.details.length ? ` (${unit.details.join(", ")})` : "");
}

export function unitLabels(candidates: DeclarationCandidate[]) {
  const units = new Map<string, Unit>();
  for (const candidate of candidates) {
    const { candidate_type, subject_key: key, review_status, field_key, proposed_value_json: proposal } = candidate;
    if (candidate_type !== "UNIT_CREATE" && candidate_type !== "UNIT_FIELD") continue;
    const create = candidate_type === "UNIT_CREATE";
    const unit: Unit = units.get(key) ?? { key, number: fallback(key), rejected: false, details: [] };
    units.set(key, unit);
    if (create) unit.rejected = review_status === "REJECTED";
    const effective = review_status === "CORRECTED" ? candidate.corrected_value_json
      : !create && candidate.operation !== "CREATE" && review_status === "REJECTED" ? candidate.previous_value_json : proposal;
    for (const field of fields) {
      if (!create && field !== field_key) continue;
      const value = read(create ? effective?.[field] : effective);
      if (field === "number") {
        unit.original = read(create ? proposal?.number : proposal);
        unit.number = value || fallback(key);
      } else unit[field] = field === "usage_type" && value ? usageLabel(value) : value;
    }
  }

  const ordered = [...units.values()];
  for (const group of groupBy(ordered, unit => unit.number).values()) {
    if (group.length === 1) continue;
    for (const [field, missing] of parts) {
      if (!group.some(unit => unit[field])) continue;
      for (const unit of group) unit.details.push(unit[field] || missing);
      if (groupBy(group, name).size === group.length) break;
    }
  }
  // Even a printed number can coincide with a generated label.
  for (let groups = groupBy(ordered, name); groups.size < ordered.length; groups = groupBy(ordered, name)) {
    for (const group of groups.values()) {
      if (group.length > 1) group.forEach((unit, i) => unit.details.push(`Eintrag ${i + 1}`));
    }
  }

  const byLabel = new Map(ordered.map(unit => [normalizeLabel(name(unit)), unit.key]));
  const byNumber = new Map<string, Unit[]>();
  for (const unit of ordered) {
    for (const number of new Set([unit.number, unit.original || unit.number].map(normalizeLabel))) {
      const group = byNumber.get(number) ?? [];
      group.push(unit);
      byNumber.set(number, group);
    }
  }
  const choices = (number: string) => (byNumber.get(normalizeLabel(number)) ?? []).filter(unit => !unit.rejected).map(name);
  const unresolved = new Map<string, string>();
  const taken = new Set(byLabel.keys());
  function label(key: string) {
    const unit = units.get(key);
    if (unit) return name(unit);
    const existing = unresolved.get(key);
    if (existing) return existing;
    const number = fallback(key);
    const reason = byNumber.has(normalizeLabel(number)) ? "nicht eindeutig" : "nicht im Import";
    let result = `${number} (${reason})`;
    for (let i = 2; taken.has(normalizeLabel(result)); i++) result = `${number} (${reason}, Eintrag ${i})`;
    taken.add(normalizeLabel(result));
    unresolved.set(key, result);
    return result;
  }

  const example = ordered.find(unit => !unit.rejected);
  return {
    label, byLabel, choices, has: (key: string) => units.has(key),
    suggestions: (key: string) => units.has(key) ? [] : choices(fallback(key)),
    example: example && name(example),
    signature: JSON.stringify(ordered.map(unit => [unit.key, name(unit), unit.original, unit.rejected])),
  };
}

export type UnitLabels = ReturnType<typeof unitLabels>;
