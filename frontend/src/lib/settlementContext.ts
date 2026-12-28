import type { LeaseRecord, Person, Property, TenantProfile, Unit } from "../api/types";
import { centsFromDecimal, directedMoney, formatDate, formatDirectedMoney } from "../lib/format";

interface ContextRecords {
  properties: Property[];
  leases: LeaseRecord[];
  units: Unit[];
  tenantProfiles: TenantProfile[];
  persons: Person[];
}

const RESULT_WORDS = { positive: "Nachzahlung", negative: "Guthaben", zero: "" };
/** The row label of a result without a direction: zero or not yet computed. */
const ZERO_LABEL = "Ergebnis";

/**
 * The result of a statement as its list and its detail show it: the direction as a word and the amount without a sign
 * (`Guthaben 144,60 €`); zero has no direction and reads „0,00 €“. `word` labels a row, `text` fills a cell that has its label
 * already. One reading for every place, so a credit never reads „-144,60 €“ in one and „Guthaben“ in another.
 */
export function settlementResult(balance: string | null): { word: string; amount: string; text: string } {
  if (balance == null) return { word: ZERO_LABEL, amount: "—", text: "—" };
  const cents = centsFromDecimal(balance);
  const directed = directedMoney(cents, RESULT_WORDS);
  return { word: directed.word || ZERO_LABEL, amount: directed.amount, text: formatDirectedMoney(cents, RESULT_WORDS) };
}

/**
 * A figure of a statement that has a direction but is no result of its own (a subtotal „abzüglich Vorauszahlungen“, the balance
 * in a preview of corrections): word and amount without a sign, „Nachzahlung 120,00 €“ or „Guthaben 30,00 €“. Zero has no
 * direction and reads „0,00 €“, a missing figure „—“.
 */
export function settlementDirected(amount: string | null): string {
  return amount == null ? "—" : formatDirectedMoney(centsFromDecimal(amount), RESULT_WORDS);
}

export function settlementUnitLabel(unit: Pick<Unit, "number" | "location">): string {
  return [unit.number, unit.location].filter(Boolean).join(" ");
}

export function settlementContext(selection: {
  property_id: string;
  lease_agreement_id?: string | null;
  tenant_profile_id?: string | null;
  unit_id?: string | null;
  period_start: string;
  period_end: string;
}, records: ContextRecords) {
  const lease = records.leases.find(item => item.id === selection.lease_agreement_id);
  const property = records.properties.find(item => item.id === selection.property_id);
  const unit = records.units.find(item => item.id === (selection.unit_id ?? lease?.unit_id));
  const tenant = records.tenantProfiles.find(item => item.id === (selection.tenant_profile_id ?? lease?.tenant_profile_id));
  const person = records.persons.find(item => item.id === tenant?.person_id);
  return {
    property: property?.name ?? "—",
    unit: unit ? settlementUnitLabel(unit) : "—",
    tenant: person ? [person.first_name, person.last_name].filter(Boolean).join(" ") || "—" : "—",
    occupancy: lease ? `ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : " (laufend)"}` : "—",
    period: selection.period_start && selection.period_end ? `${formatDate(selection.period_start)} bis ${formatDate(selection.period_end)}` : "—",
  };
}
