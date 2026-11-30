/** The plan's Hausgeld due day as the plan page and the owner account both word it; a historical NULL reads as 1. */
export function hausgeldDueDayLabel(dueDay: number | null): string {
  return `Fälligkeit: jeweils zum ${dueDay ?? 1}. des Monats`;
}

/** Where a Hausgeld due date moves off that day, the rule of the backend's `owner_installment_due_date` (#898). */
export const HAUSGELD_DUE_DATE_RULE = "Fällt der Termin auf einen Samstag, Sonntag oder Feiertag, gilt der nächste Werktag. "
  + "Liegt er vor dem Beginn des Plans, gilt der erste Werktag des Plans; liegt er nach dem Ende des Plans, gilt der letzte Tag des Plans.";

/** The plan's regular due date of a calendar month before any move (ISO date): its due day, clamped to the month's last day. */
export function regularHausgeldDueDate(year: number, month: number, dueDay: number | null): string {
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const day = Math.min(dueDay ?? 1, lastDay);
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}
