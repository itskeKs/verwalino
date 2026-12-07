import type { OwnershipRecord, Unit } from "../api/types";

// The unit an owner payment pays (#1124). The payer decides it with the purpose of the transfer, so the
// payment form and every owner line of the bank assignment offer the units the chosen owner held in the
// payment's property, and "Nicht angegeben" for a payment that names none.

/** The units of the property that the owner holds or held at any time (an uncorrected ownership entry of any date), by number. */
export function unitsHeldBy(
  owner: string | null | undefined, property: string | undefined, units: Unit[], ownership: OwnershipRecord[],
): Unit[] {
  if (!owner || !property) return [];
  const held = new Set(ownership.filter(entry => entry.owner_profile_id === owner && !entry.corrected_at).map(entry => entry.unit_id));
  return units
    .filter(unit => unit.property_id === property && held.has(unit.id))
    .sort((a, b) => a.number.localeCompare(b.number, "de", { numeric: true }) || a.id.localeCompare(b.id));
}

/**
 * The unit a payment line carries: the choice made by hand (null or "" is „Nicht angegeben“), and while nothing was chosen
 * (undefined) the only unit the owner ever held, or none.
 */
export function chosenUnit(choice: string | null | undefined, held: Unit[]): string {
  if (choice !== undefined) return choice ?? "";
  return held.length === 1 ? held[0].id : "";
}
