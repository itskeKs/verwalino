import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { OrganizationLifecycle } from "../api/organizationLifecycle";

/**
 * The organization's lifecycle status (`/api/organizations/me`), reloaded whenever a deletion is confirmed,
 * revoked or an import ends (`lifecycleChanged`). `coolingOff` is the one answer to "is the organization
 * read-only because its deletion is pending"; it stays false while the status is unknown or cannot be loaded,
 * the API refuses the write then.
 */
export function useOrganizationLifecycle() {
  const [organization, setOrganization] = useState<OrganizationLifecycle | null>(null);
  const refresh = useCallback(() => { void api.get<OrganizationLifecycle>("/api/organizations/me").then(setOrganization).catch(() => {}); }, []);
  useEffect(() => {
    refresh();
    window.addEventListener("organization-lifecycle-changed", refresh);
    return () => window.removeEventListener("organization-lifecycle-changed", refresh);
  }, [refresh]);
  return { organization, refresh, coolingOff: organization?.deletion?.status === "cooling_off" };
}
