import type { BankAccountType, ManagementType, UsageType, KnowledgeStatus, DeclarationCandidate } from "../api/types";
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
export const bankAccountTypeLabels: Record<BankAccountType, string> = {
  LAUFEND: "Laufendes Konto", RUECKLAGE: "Rücklage", KAUTION: "Kaution",
};
export const economicPlanStatusLabels: Record<string, string> = { draft: "Entwurf", finalized: "Finalisiert" };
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

// The type of a meter is a free text of up to 50 characters (backend/app/api/meters.py). The heating inputs and the settlement
// match it case-insensitively against these codes, so a stored code shows in German; any other text shows as it was typed.
export const meterTypeLabels: Record<string, string> = {
  KALTWASSER: "Kaltwasser", WARMWASSER: "Warmwasser", HEIZUNG: "Heizung", STROM: "Strom", GAS: "Gas",
};

export function meterTypeLabel(value: string) {
  const code = value.trim().toUpperCase();
  return Object.hasOwn(meterTypeLabels, code) ? meterTypeLabels[code] : value;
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
  description: "Beschreibung", unit_subject_key: "Einheit", type: "Typ",
  // Document relations and the rules of the reading model (backend/app/declarations/schemas.py): the rule itself,
  // its scope and its effect. Any key the backend adds needs its label here; the test of the same name in the
  // backend (test_declaration_candidate_labels.py) fails until it has one.
  relation_type: "Art der Beziehung", target_document_key: "Bezogenes Dokument",
  subject_key: "Gegenstand", title: "Titel", topic: "Thema", summary: "Zusammenfassung", scope: "Geltungsbereich", effect: "Wirkung",
  proposed_status: "Gültigkeit", valid_from: "Gültig ab", valid_to: "Gültig bis", supersedes_subject_keys: "Ablösungen",
  conflicts_with_subject_keys: "Konflikte", clarification_needed: "Klärungsbedarf", alternatives: "Abweichende Fassungen",
  all_units: "Alle Einheiten", unit_subject_keys: "Einheiten", building_parts: "Gebäudeteile", participant_groups: "Betrifft",
  additional_scope: "Außerdem", obligation: "Pflicht", entitlement: "Berechtigung", responsibility: "Verantwortung",
  allocation_formula: "Verteilungsformel", exceptions: "Ausnahmen", consequence: "Folge", administrative_note: "Hinweis für die Verwaltung",
  declared_complete: "Vollständig angegeben", parts: "Teile", basis: "Grundlage", share: "Anteil", applies_to: "Gilt für",
  label: "Bezeichnung", value: "Wert",
  // The places a CSV master data import can refuse that are no column (backend/app/services/master_import_service.py).
  csv_text: "CSV-Datei", header: "Kopfzeile", row: "Aufbau der Zeile", data_audience: "Datenfreigabe",
};

/** The German label of a stored key; a key without one stays visible under its own name instead of a bare "Angabe". */
export function masterImportLabel(key: string) {
  return Object.hasOwn(importLabels, key) ? importLabels[key] : `Weitere Angabe „${key.replaceAll("_", " ")}“`;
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

export const paymentStatusLabels: Record<string, string> = {
  draft: "Entwurf", booked: "Gebucht", cancelled: "Verworfen",
};
export const paymentDirectionLabels: Record<string, string> = { IN: "Eingang", OUT: "Ausgang" };
export const dunningStatusLabels: Record<string, string> = {
  draft: "Entwurf", issued: "Ausgestellt", cancelled: "Verworfen",
};
export const dunningLevelLabels: Record<number, string> = {
  1: "Zahlungserinnerung", 2: "Mahnung", 3: "Letzte Mahnung",
};
