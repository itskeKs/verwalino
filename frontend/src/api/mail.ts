import { api } from "./client";

export type MailKind = "dunning" | "settlement" | "invitation";
export interface MailRecipient {
  person_id: string;
  name: string;
  email: string | null;
}
export interface MailAttempt {
  id: string;
  person_id: string;
  email: string;
  status: "prepared" | "accepted" | "failed" | "unknown";
  created_at: string;
  completed_at: string | null;
}
/** Why a document cannot be sent yet; not a failure of the history. */
export type MailBlocker =
  | { code: "owner_address_missing"; owners: { person_id: string; name: string }[] }
  | { code: "no_owner_at_meeting_date"; property_id: string };
export interface MailDispatchHistory {
  recipients: MailRecipient[];
  attempts: MailAttempt[];
  blocker: MailBlocker | null;
}
const url = (kind: MailKind, documentId: string) => `/api/mail/${kind}/${encodeURIComponent(documentId)}`;
export function getMailDispatch(kind: MailKind, documentId: string, signal?: AbortSignal) {
  return api.get<MailDispatchHistory>(url(kind, documentId), { signal });
}
export function sendMailDispatch(kind: MailKind, documentId: string, personId: string, requestId: string) {
  return api.post<MailAttempt>(url(kind, documentId), { person_id: personId, request_id: requestId });
}
