import type { ManagementType } from "../api/types";

/**
 * Anlage V is the tax form of an owner who lets a unit, not of the community, so the year overview of a WEG
 * property offers none. The API refuses it for the same type (`offers_anlage_v` in `backend/app/engine/anlage_v.py`).
 */
export function offersAnlageV(managementType: ManagementType): boolean {
  return managementType !== "WEG";
}
