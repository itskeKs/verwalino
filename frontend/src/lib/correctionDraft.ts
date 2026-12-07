import { ApiError } from "../api/client";

/**
 * The correction draft that a refused finalization names, when it is one: the year before (`weg_previous_year_correction_draft`,
 * #1117) or the Jahresabrechnung of the Vermögensbericht's own period (`weg_period_correction_draft`, #1139). Both carry the id of
 * the draft and the German sentence; the page shows the sentence and the link „Korrekturentwurf öffnen“.
 */
export function correctionDraftRefusal(err: unknown): { message: string; id: string } | null {
  if (!(err instanceof ApiError) || (err.code !== "weg_previous_year_correction_draft" && err.code !== "weg_period_correction_draft")) return null;
  const id = (err.payload as { correction_draft_id?: unknown } | undefined)?.correction_draft_id;
  return typeof id === "string" ? { message: err.message, id } : null;
}

/**
 * The refusals of the payment placement (#1118): a statement cannot be built on an older one before that one is corrected. The
 * roster of the owners and the calculation both read the placement and answer with one of these structured codes (never told by
 * the text); `draftId` is the correction draft of that older statement where it has one (only the first code names it).
 */
const PLACEMENT_REFUSALS = [
  "weg_older_statement_correction_required",
  "weg_previous_year_payments_mismatch",
  "weg_previous_year_payments_unknown",
];

export function placementRefusal(err: unknown): { message: string; draftId: string | null } | null {
  if (!(err instanceof ApiError) || err.code === undefined || !PLACEMENT_REFUSALS.includes(err.code)) return null;
  const id = (err.payload as { correction_draft_id?: unknown } | undefined)?.correction_draft_id;
  return { message: err.message, draftId: typeof id === "string" ? id : null };
}
