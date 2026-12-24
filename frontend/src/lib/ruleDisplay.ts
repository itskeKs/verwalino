import { formatDate, formatDecimal } from "./format";
import { knowledgeStatusLabels } from "./domainLabels";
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

function share(value: unknown): string {
  if (!isObject(value)) return "";
  if (value.kind === "PERCENTAGE") return `${formatDecimal(String(value.value))} %`;
  if (value.kind === "FRACTION") return `${value.numerator} / ${value.denominator}`;
  return value.value === undefined || value.value === null ? "" : formatDecimal(String(value.value));
}

/** Who a rule applies to, as one sentence fragment list instead of the stored flags. */
export function ruleScopeText(scope: Json | null | undefined): string {
  if (!scope) return "Nicht angegeben";
  const known = ["all_units", "unit_subject_keys", "building_parts", "participant_groups", "additional_scope"];
  const parts = [
    scope.all_units === true ? "Alle Einheiten" : "",
    texts(scope.unit_subject_keys).length ? `Einheiten ${texts(scope.unit_subject_keys).map(keyName).join(", ")}` : "",
    texts(scope.building_parts).length ? `Gebäudeteile ${texts(scope.building_parts).join(", ")}` : "",
    texts(scope.participant_groups).length ? `Betrifft ${texts(scope.participant_groups).join(", ")}` : "",
    texts(scope.additional_scope).length ? `Außerdem ${texts(scope.additional_scope).join(", ")}` : "",
    // A stored scope with more than the schema's parts keeps what it says.
    ...Object.entries(scope).filter(([key]) => !known.includes(key)).map(([, value]) => texts(value).join(", ")),
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Nicht angegeben";
}

function formulaText(value: unknown): string {
  if (!isObject(value) || !Array.isArray(value.parts)) return "";
  const parts = value.parts.filter(isObject).map(part => {
    const applies = texts(part.applies_to);
    return `${part.label ?? ""}${part.basis ? ` (${part.basis})` : ""}: ${share(part.share)}${applies.length ? `, gilt für ${applies.join(", ")}` : ""}`;
  });
  return `${parts.join("; ")}${value.declared_complete === false ? " · nicht vollständig angegeben" : ""}`;
}

/** The effect of a rule as labelled rows; a part the rule does not state has no row. */
export function ruleEffectRows(effect: Json | null | undefined): DisplayRow[] {
  if (!effect) return [];
  const rows: [string, string][] = [
    ["Pflicht", typeof effect.obligation === "string" ? effect.obligation : ""],
    ["Berechtigung", typeof effect.entitlement === "string" ? effect.entitlement : ""],
    ["Folge", typeof effect.consequence === "string" ? effect.consequence : ""],
    ["Hinweis für die Verwaltung", typeof effect.administrative_note === "string" ? effect.administrative_note : ""],
    ["Verteilungsformel", formulaText(effect.allocation_formula)],
    ["Verantwortung", texts(effect.responsibility).join("; ")],
    ["Ausnahmen", texts(effect.exceptions).join("; ")],
  ];
  return rows.filter(([, value]) => value).map(([label, value]) => ({ label, value }));
}

/** Status and validity period of a rule in one line. */
export function ruleValidityText(status: unknown, from: unknown, to: unknown): string {
  const label = typeof status === "string" && Object.hasOwn(knowledgeStatusLabels, status) ? knowledgeStatusLabels[status as KnowledgeStatus] : "";
  const period = [typeof from === "string" && from ? `ab ${formatDate(from)}` : "", typeof to === "string" && to ? `bis ${formatDate(to)}` : ""].filter(Boolean).join(" ");
  return [label, period].filter(Boolean).join(" · ");
}

export { keyName };
