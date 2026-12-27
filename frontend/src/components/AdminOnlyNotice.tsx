import { Notice } from "./ui/notice";

/** The refusal of every page that only the owner and administrators may use: one notice, one wording. */
export function AdminOnlyNotice() {
  return <Notice tone="warning">Zugriff nur für Inhaber/Admin.</Notice>;
}
