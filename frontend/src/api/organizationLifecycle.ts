export interface OrganizationLifecycle {
  id: string;
  name: string;
  import_available: boolean;
  deletion: { status: string; execute_after: string | null } | null;
}

export function lifecycleChanged() { window.dispatchEvent(new Event("organization-lifecycle-changed")); }

/** The reason a change is refused during the seven-day cooling-off period; the API refuses a write with the same words. */
export const COOLING_OFF_READ_ONLY_REASON = "Ihre Organisation ist während der siebentägigen Widerrufsfrist schreibgeschützt.";
