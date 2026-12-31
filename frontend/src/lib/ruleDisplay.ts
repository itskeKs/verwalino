import { formatDate, formatDecimal } from "./format";
import { formatMeaFraction } from "./mea";
import { knowledgeStatusLabels, masterImportLabel } from "./domainLabels";
import type { KnowledgeStatus } from "../api/types";

export interface DisplayRow {
  label: string;
  value: string;
}

type Json = Record<string, unknown>;

const isObject = (value: unknown): value is Json => typeof value === "object" && value !== null && !Array.isArray(value);
const texts = (value: unknown): string[] => (Array.isArray(value) ? value : [value]).filter((item): item is string => typeof item === "string" && item !== "");
/** The model's subject keys read `unit:1` or `rule:heating`: the part after the colon names the thing. */
const keyName = (key: string) => key.includes(":") ? key.slice(key.indexOf(":") + 1) : key;

export function unitDisplayName(key: string, number?: string, usage?: string): string {
  const label = number ?? key.replace(/^unit:/, "").replace(/#\d+$/, "");
  return usage ? `${label} (${usage})` : label;
}

export function unitText(text: string, unitName: (key: string) => string = unitDisplayName): string {
  return text.startsWith("unit:") ? `Einheit ${unitName(text)}` : text;
}

/** Any stored value as German words, for what the schema does not name: nothing is dropped and a key keeps a label. */
export function plainText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "Ja" : "Nein";
  if (Array.isArray(value)) return value.map(plainText).filter(Boolean).join(", ");
  if (isObject(value)) {
    return Object.entries(value).map(([key, item]) => [key, plainText(item)]).filter(([, text]) => text)
      .map(([key, text]) => `${masterImportLabel(key)}: ${text}`).join(" · ");
  }
  return String(value);
}

/** The entries of a stored object that the schema has no place for, as labelled rows. */
export function extraRows(value: Json, known: readonly string[]): DisplayRow[] {
  return Object.entries(value).filter(([key]) => !known.includes(key))
    .map(([key, item]) => ({ label: masterImportLabel(key), value: plainText(item) })).filter(row => row.value);
}

function share(value: unknown): string {
  if (!isObject(value)) return "";
  if (value.kind === "PERCENTAGE") return `${formatDecimal(String(value.value))} %`;
  if (value.kind === "FRACTION") return formatMeaFraction(String(value.numerator), String(value.denominator));
  return value.value === undefined || value.value === null ? "" : formatDecimal(String(value.value));
}

const SCOPE_KEYS = ["all_units", "unit_subject_keys", "building_parts", "participant_groups", "additional_scope"] as const;

/** Who a rule applies to, as one sentence fragment list instead of the stored flags. */
export function ruleScopeText(scope: Json | null | undefined, unitName: (key: string) => string = unitDisplayName): string {
  if (!scope) return "Nicht angegeben";
  const parts = [
    scope.all_units === true ? "Alle Einheiten" : "",
    texts(scope.unit_subject_keys).length ? `Einheiten ${texts(scope.unit_subject_keys).map(key => unitName(key)).join(", ")}` : "",
    texts(scope.building_parts).length ? `Gebäudeteile ${texts(scope.building_parts).map(text => unitText(text, unitName)).join(", ")}` : "",
    texts(scope.participant_groups).length ? `Betrifft ${texts(scope.participant_groups).map(text => unitText(text, unitName)).join(", ")}` : "",
    texts(scope.additional_scope).length ? `Außerdem ${texts(scope.additional_scope).map(text => unitText(text, unitName)).join(", ")}` : "",
    // A stored scope with more than the schema's parts keeps what it says, under its own label.
    ...extraRows(scope, SCOPE_KEYS).map(row => `${row.label}: ${row.value}`),
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Nicht angegeben";
}

function formulaText(value: unknown, unitName: (key: string) => string): string {
  if (!isObject(value) || !Array.isArray(value.parts)) return plainText(value);
  const parts = value.parts.map(part => {
    if (!isObject(part)) return plainText(part);
    const applies = texts(part.applies_to).map(text => unitText(text, unitName));
    return `${part.label ?? ""}${part.basis ? ` (${part.basis})` : ""}: ${share(part.share) || plainText(part.share)}${applies.length ? `, gilt für ${applies.join(", ")}` : ""}`;
  });
  return `${parts.join("; ")}${value.declared_complete === false ? " · nicht vollständig angegeben" : ""}`;
}

// The effect parts the schema names, in the order a reader takes them in; anything else the effect holds follows.
const EFFECT_KEYS = ["obligation", "entitlement", "consequence", "administrative_note", "allocation_formula", "responsibility", "exceptions"] as const;

/** The effect of a rule as labelled rows; a part the rule does not state has no row, a part the schema does not know keeps its own. */
export function ruleEffectRows(effect: Json | null | undefined, unitName: (key: string) => string = unitDisplayName): DisplayRow[] {
  if (!effect) return [];
  const text = (key: string): string => {
    const value = effect[key];
    if (key === "allocation_formula") return formulaText(value, unitName);
    if (Array.isArray(value)) {
      return value.map(item => unitText(plainText(item), unitName)).filter(Boolean).join("; ");
    }
    return typeof value === "string" ? value : plainText(value);
  };
  return [...EFFECT_KEYS.map(key => ({ label: masterImportLabel(key), value: text(key) })), ...extraRows(effect, EFFECT_KEYS)].filter(row => row.value);
}

/** Status and validity period of a rule in one line. */
export function ruleValidityText(status: unknown, from: unknown, to: unknown): string {
  const label = typeof status === "string" && Object.hasOwn(knowledgeStatusLabels, status) ? knowledgeStatusLabels[status as KnowledgeStatus] : "";
  const period = [typeof from === "string" && from ? `ab ${formatDate(from)}` : "", typeof to === "string" && to ? `bis ${formatDate(to)}` : ""].filter(Boolean).join(" ");
  return [label, period].filter(Boolean).join(" · ");
}

export { keyName };
