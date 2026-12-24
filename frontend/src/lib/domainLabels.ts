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
  construction_year: "Baujahr",
  reference_type: "Art", district: "Grundbuchbezirk", cadastral_district: "Gemarkung", field_number: "Flur", parcel: "Flurstück",
  sheet: "Grundbuchblatt", details: "Einzelheiten", assignment_type: "Art der Zuordnung", designation: "Bezeichnung",
  description: "Beschreibung", unit_subject_key: "Einheit",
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

// The topic of a rule is a free text of the reading model (up to 100 characters); these are the ones it uses. Several
// spellings share one heading, so that the rules of one subject are listed once.
const ruleTopicLabels: Record<string, string> = {
  heating: "Heizung", heating_costs: "Heizung", hot_water_costs: "Warmwasser", allocation_keys: "Verteilerschlüssel",
  elevator: "Aufzug", elevator_costs: "Aufzug", aufzug_sonderverteilung: "Aufzug", repairs: "Instandhaltung", repair: "Instandhaltung",
  maintenance_access: "Zugang und Wartung", parking_costs: "Stellplätze", unit_allocation: "Zuordnung der Einheiten",
  kosten: "Kosten", other: "Sonstige Angaben", sonstige_relevante_information: "Sonstige Angaben",
};
export const OTHER_RULE_TOPIC = "Weitere Regelungen";

/** A readable German heading for a rule topic: a topic the model already wrote in words stays, a code is looked up. */
export function ruleTopicLabel(topic: string) {
  const known = ruleTopicLabels[topic.toLowerCase()];
  if (known) return known;
  return /^\p{Lu}\p{Ll}/u.test(topic) && !topic.includes("_") ? topic : OTHER_RULE_TOPIC;
}
