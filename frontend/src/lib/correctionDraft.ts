import { ApiError } from "../api/client";

/** The draft of the year before that a refused finalization names (`weg_previous_year_correction_draft`, #1117), when it is one. */
export function previousYearCorrectionDraft(err: unknown): { message: string; id: string } | null {
  if (!(err instanceof ApiError) || err.code !== "weg_previous_year_correction_draft") return null;
  const id = (err.payload as { correction_draft_id?: unknown } | undefined)?.correction_draft_id;
  return typeof id === "string" ? { message: err.message, id } : null;
}
