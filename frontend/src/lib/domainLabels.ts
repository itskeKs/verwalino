import type { ManagementType, UsageType } from "../api/types";
import { APPORTIONABILITY_LABELS, DISTRIBUTION_KEY_LABELS, fromDbDistributionKey, fromDbApportionability } from "./costVocabulary";

export function apportionabilityLabel(value: string) {
  return APPORTIONABILITY_LABELS[fromDbApportionability(value)] ?? "Umlagefähigkeit unbekannt";
}

export const managementLabels: Record<ManagementType, string> = {
  MIET: "Mietobjekt", WEG: "WEG", SEV: "SEV", MISCH: "Mischobjekt",
};
export const usageLabels: Record<UsageType, string> = {
  WOHNUNG: "Wohnung", GEWERBE: "Gewerbe", STELLPLATZ: "Stellplatz", SONSTIGE: "Sonstige",
};
export const documentLabels: Record<string, string> = { active: "Aktiv", superseded: "Ersetzt" };
export const originLabels: Record<string, string> = { MANUAL: "Manuell", DERIVED: "Aus Zahlungen ermittelt" };
export const runLabels: Record<string, string> = {
  BK_MIETER: "Betriebskostenabrechnung",
  WEG_JAHRESABRECHNUNG: "WEG-Jahresabrechnung",
  VERMOEGENSBERICHT: "Vermögensbericht",
};

// Where a key is read, "MEA" is written out; the selects of the cost forms keep the abbreviation of DISTRIBUTION_KEY_LABELS.
const DISTRIBUTION_NAMES: Record<string, string> = { ...DISTRIBUTION_KEY_LABELS, MEA: "Miteigentumsanteile" };

export function distributionLabel(value: string | null) {
  return value ? DISTRIBUTION_NAMES[fromDbDistributionKey(value)] ?? "Unbekannter Schlüssel" : "—";
}

// Categories are supplied by the organization, including custom labels.
export function categoryLabel(category: { label: string } | undefined) {
  return category?.label ?? "Unbekannte Kostenart";
}

export function managementLabel(value: string) {
  return Object.hasOwn(managementLabels, value) ? managementLabels[value as ManagementType] : "Unbekannte Verwaltungsart";
}

export function usageLabel(value: string) {
  return Object.hasOwn(usageLabels, value) ? usageLabels[value as UsageType] : "Unbekannte Nutzungsart";
}

export function originLabel(value: string) {
  return Object.hasOwn(originLabels, value) ? originLabels[value] : "Unbekannte Quelle";
}

export function runLabel(value: string) {
  return Object.hasOwn(runLabels, value) ? runLabels[value] : "Unbekannter Abrechnungstyp";
}
