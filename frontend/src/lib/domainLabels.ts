import type { ManagementType, UsageType, KnowledgeStatus, DeclarationCandidate } from "../api/types";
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

export function distributionLabel(value: string | null) {
  return value ? DISTRIBUTION_KEY_LABELS[fromDbDistributionKey(value)] ?? "Unbekannter Schlüssel" : "—";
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

const importLabels: Record<string, string> = {
  mea: "Miteigentumsanteil", mea_denominator: "MEA-Nenner", location: "Lage", building_part: "Gebäudeteil",
  property: "Objekt", person: "Person", unit: "Einheit", kind: "Art", key: "Schlüssel",
  property_key: "Objektschlüssel", name: "Name", street: "Straße", zip_code: "PLZ", city: "Ort",
  management_type: "Verwaltungsart", number: "Nummer", area: "Fläche", heated_area: "Beheizte Fläche",
  usage_type: "Nutzungsart", first_name: "Vorname", last_name: "Nachname", email: "E-Mail",
  phone: "Telefon", company_name: "Firma",
};

export function masterImportLabel(key: string) {
  return importLabels[key] ?? "Angabe";
}

export const knowledgeStatusLabels: Record<KnowledgeStatus, string> = {
  EFFECTIVE: "Geltend", SUPERSEDED: "Historisch · abgelöst", RETRACTED: "Zurückgezogen", NEEDS_CLARIFICATION: "Klärungsbedarf",
};

export const reviewStatusLabels: Record<DeclarationCandidate["review_status"], string> = {
  PENDING: "Offen", ACCEPTED: "Akzeptiert", CORRECTED: "Korrigiert", REJECTED: "Abgelehnt", NEEDS_CLARIFICATION: "Klärungsbedarf",
};

export const operationLabels: Record<DeclarationCandidate["operation"], string> = {
  CREATE: "Anlegen", UPDATE: "Ändern", KEEP: "Beibehalten",
};
