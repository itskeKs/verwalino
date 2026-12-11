import type { UserRole } from "../api/types";

/** The one German name of each role: the top bar, the users page and the read-only hint of the dashboard read it. */
export const ROLE_LABELS: Record<UserRole, string> = {
  OWNER_ADMIN: "Inhaber/Admin",
  CLERK: "Sachbearbeiter:in",
  READ_ONLY: "Lesender Benutzer",
};

/** A role's name; a role this client does not know shows as stored. */
export function roleLabel(role: string): string {
  return (ROLE_LABELS as Record<string, string>)[role] ?? role;
}
