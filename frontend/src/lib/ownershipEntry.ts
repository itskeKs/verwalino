/**
 * The one entry to assigning a unit to its owner. The unit page ("Eigentuemer-Historie", "+ Eigentum")
 * is where the ownership table is written; its address opens that form directly, so the unit list, the
 * person page and any message about a missing owner all lead to the same form.
 */
import type { ManagementType } from "../api/types";

const ENTRY = "eigentum";
const OWNER = "eigentuemer";

/** Like the MEA share, the assignment is offered for WEG, MISCH and SEV objects, not for rental (MIET) objects. */
export function assignsOwners(managementType: ManagementType): boolean {
  return managementType !== "MIET";
}

/** Address of the unit page that opens the new-ownership form, with the owner profile selected if given. */
export function ownershipEntryPath(propertyId: string, unitId: string, ownerProfileId?: string): string {
  const query = new URLSearchParams({ [ENTRY]: "neu" });
  if (ownerProfileId) query.set(OWNER, ownerProfileId);
  return `/objekte/${encodeURIComponent(propertyId)}/einheiten/${encodeURIComponent(unitId)}?${query}`;
}

/** Undefined when the address asks for nothing; otherwise the owner profile to select ("" for none). */
export function ownershipEntryOwner(query: URLSearchParams): string | undefined {
  return query.get(ENTRY) === "neu" ? query.get(OWNER) ?? "" : undefined;
}
