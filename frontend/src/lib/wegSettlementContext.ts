import type { LoginResponse, OwnerProfile, Person, Property, WegRun } from "../api/types";
import { ApiError } from "../api/client";
import { formatDate } from "./format";

export interface WegSelection {
  ownerId: string;
  unit: string | null;
}

export function wegStatus(run: Pick<WegRun, "status" | "resolution_date">): string {
  if (run.status === "draft") return "Entwurf";
  if (run.status === "finalized") return run.resolution_date ? `Beschlossen am ${formatDate(run.resolution_date)}` : "Finalisiert";
  return "—";
}

export function wegOwnerName(id: string | null, owners: OwnerProfile[], persons: Person[]): string {
  if (id === null) return "Rücklage des Objekts";
  const owner = owners.find(item => item.id === id);
  const person = persons.find(item => item.id === owner?.person_id);
  return person ? [person.first_name, person.last_name].filter(Boolean).join(" ") || "—" : "—";
}

export function wegSettlementContext(
  run: Pick<WegRun, "property_id" | "period_start" | "period_end"> | null,
  properties: Property[], selection: WegSelection | null = null, owners: OwnerProfile[] = [], persons: Person[] = [],
) {
  return {
    property: properties.find(item => item.id === run?.property_id)?.name ?? "—",
    period: run?.period_start && run.period_end ? `${formatDate(run.period_start)} bis ${formatDate(run.period_end)}` : "—",
    unit: selection?.unit ? `Einheit ${selection.unit}` : "—",
    owner: selection && selection.ownerId !== "—" ? wegOwnerName(selection.ownerId, owners, persons) : "—",
  };
}

/** Each unit known from the saved statement, including former owners and legacy results. */
export function wegSelections(run: WegRun): WegSelection[] {
  const ids = new Set([...run.lines.map(line => line.addressee_owner_profile_id ?? "—"), ...(run.owner_results ?? []).map(owner => owner.owner_profile_id)]);
  return [...ids].flatMap<WegSelection>(ownerId => {
    const result = run.owner_results?.find(owner => owner.owner_profile_id === ownerId);
    const units = [...new Set([...(result?.units ?? []).map(unit => unit.unit_number), ...(result?.ownership_periods ?? []).map(period => period.unit_number)])];
    return units.length ? units.map(unit => ({ ownerId, unit })) : [{ ownerId, unit: null }];
  });
}

export function wegSelectionKey(selection: WegSelection): string {
  return JSON.stringify([selection.ownerId, selection.unit]);
}

export function wegReviewStorageKey(runId: string | undefined, session: LoginResponse | null): string {
  return `weg-review:${JSON.stringify([runId, session?.user_id, session?.organization_id, session?.role])}`;
}

export function storeWegSelection(storageKey: string, value: string | null) {
  try {
    if (value === null) sessionStorage.removeItem(storageKey);
    else sessionStorage.setItem(storageKey, value);
  } catch { /* The review remains usable when storage is disabled. */ }
}

export function savedWegSelection(run: WegRun, storageKey: string): WegSelection | null {
  try {
    const saved = sessionStorage.getItem(storageKey);
    return wegSelections(run).find(item => wegSelectionKey(item) === saved) ?? null;
  } catch { return null; }
}

export function canWriteWegStatement(role?: string): boolean {
  return role === "OWNER_ADMIN" || role === "CLERK";
}

export function wegAccessDenied(error: unknown): boolean {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}

// Display translations for legacy plain-text details. Access decisions use HTTP status only.
const noAccess = "Kein Zugriff. Bitte wenden Sie sich an die Verwaltung.";
const missingRun = "WEG-Abrechnung nicht gefunden.";
const legacyDetails = new Map([
  ["Forbidden", noAccess], ["Insufficient permissions", noAccess], ["Writer required", noAccess],
  ["WEG-Jahresabrechnung not found", missingRun], ["WEG settlement not found", missingRun],
  ["WEG settlement run not found", missingRun], ["Settlement run not found", missingRun],
  ["Financial draft not found", "Entwurf nicht gefunden."], ["Economic plan not found", "Wirtschaftsplan nicht gefunden."],
  ["Property not found", "Objekt nicht gefunden."], ["Bank account not found", "Bankkonto nicht gefunden."],
]);

export function wegReviewError(error: unknown, fallback: string, missing?: string): string {
  if (!(error instanceof ApiError) || error.status >= 500) return fallback;
  if (error.status === 401) return "Nicht authentifiziert. Bitte melden Sie sich erneut an.";
  if (!error.code && error.status === 403 && (missing || !error.message)) return noAccess;
  if (!error.code && error.status === 404 && missing) return missing;
  if (!error.message || error.message === "Not Found") return fallback;
  return legacyDetails.get(error.message) ?? error.message;
}

export function clearWegSelections(session: LoginResponse | null) {
  const suffix = JSON.stringify([session?.user_id, session?.organization_id, session?.role]).slice(1);
  try {
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const key = sessionStorage.key(i);
      if (key?.startsWith("weg-review:") && key.endsWith(`,${suffix}`)) sessionStorage.removeItem(key);
    }
  } catch { /* Storage is optional. */ }
}
