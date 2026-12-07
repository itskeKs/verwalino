import { ApiError } from "../api/client";

/**
 * The refusals of the payment placement (#1118): a statement cannot be built on an older one before that one is corrected. The
 * roster of the owners and the calculation both read it, and both answer with one of these structured codes (never told by the text).
 */
const PLACEMENT_REFUSALS = [
  "weg_older_statement_correction_required",
  "weg_previous_year_payments_mismatch",
  "weg_previous_year_payments_unknown",
];

export function isPlacementRefusal(err: unknown): err is ApiError {
  return err instanceof ApiError && err.code !== undefined && PLACEMENT_REFUSALS.includes(err.code);
}

/**
 * The correction draft that a refusal names (`weg_previous_year_correction_draft`, #1117, a refused finalization; and
 * `weg_older_statement_correction_required`, #1118, a refused placement), when it is one.
 */
export function namedCorrectionDraft(err: unknown): { message: string; id: string } | null {
  if (!(err instanceof ApiError) || (err.code !== "weg_previous_year_correction_draft" && err.code !== "weg_older_statement_correction_required")) return null;
  const id = (err.payload as { correction_draft_id?: unknown } | undefined)?.correction_draft_id;
  return typeof id === "string" ? { message: err.message, id } : null;
}
