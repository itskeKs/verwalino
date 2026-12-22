import type { LeaseRecord, Person, Property, TenantProfile, Unit } from "../api/types";
import { formatDate } from "../lib/format";

interface ContextRecords {
  properties: Property[];
  leases: LeaseRecord[];
  units: Unit[];
  tenantProfiles: TenantProfile[];
  persons: Person[];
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
