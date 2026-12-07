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
