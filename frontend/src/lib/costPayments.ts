import type { CostPaymentBlocker } from "../api/types";

/** What the manager chose for one cost: nothing yet, paid on a date from a community account, or not paid in the year. */
export interface CostPaymentChoice { state: "" | "paid" | "unpaid"; date: string; account: string }

/** The costs a refusal names (#903): the structured blockers of `financial_inputs_incomplete` with the code `cost_payment_missing`. */
export function costPaymentBlockers(payload: unknown): CostPaymentBlocker[] {
  const blockers = (payload as { blockers?: unknown } | null | undefined)?.blockers;
  if (!Array.isArray(blockers)) return [];
  return blockers.filter((blocker): blocker is CostPaymentBlocker & { code: string } =>
    typeof blocker === "object" && blocker !== null && (blocker as { code?: unknown }).code === "cost_payment_missing"
    && typeof (blocker as { cost_entry_id?: unknown }).cost_entry_id === "string");
}
