import type { LoginResponse } from "../api/types";

/** Browser history carries the reading context, not a financial snapshot used for writes. */
export interface OpenItemsQuery {
  sessionKey: string;
  periodStart: string;
  periodEnd: string;
  scopeId: string | null;
}

export interface OpenItemsContext extends OpenItemsQuery {
  leaseId: string;
  tenantId: string;
  periodBalance: string;
  focus: "draft" | "account";
}

export function openItemsSessionKey(session: LoginResponse | null | undefined): string {
  return `${session?.organization_id}:${session?.user_id}:${session?.role}`;
}

export function getOpenItemsQuery(state: unknown, session: LoginResponse | null | undefined): OpenItemsQuery | OpenItemsContext | undefined {
  const context = (state as { openItems?: OpenItemsQuery | OpenItemsContext } | null)?.openItems;
  return session && context?.sessionKey === openItemsSessionKey(session) ? context : undefined;
}

export function getOpenItemsContext(state: unknown, session: LoginResponse | null | undefined): OpenItemsContext | undefined {
  const context = getOpenItemsQuery(state, session);
  return context && "focus" in context ? context : undefined;
}

export function openItemsActionId(context: Pick<OpenItemsContext, "leaseId" | "focus">): string {
  return `open-items-${context.focus}-${context.leaseId}`;
}

/** The selected inputs sent for this created draft. The API remains authoritative for amounts and status. */
export interface DraftSelection {
  noticeId: string;
  sessionKey: string;
  leaseId: string;
  tenantId: string;
  scopeId: string | null;
  periodStart: string;
  periodEnd: string;
  referenceDate: string | null;
}
