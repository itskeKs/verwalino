function utcDate(year: number, month: number, day: number): Date {
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  return date;
}

/** Whether the inclusive period is a full year, the longest a plan may be: its last day is the day before the next
 *  anniversary, or the last day of February for a start on 29 February (backend `is_twelve_month_period`, #751). */
export function isTwelveMonthPeriod(periodStart: string, periodEnd: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(periodStart);
  if (!match) throw new RangeError(`Not an API date: ${periodStart}`);
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const daysInMonth = utcDate(year + 1, month + 1, 0).getUTCDate();
  const last = day <= daysInMonth ? utcDate(year + 1, month, day - 1) : utcDate(year + 1, month, daysInMonth);
  return periodEnd.slice(0, 10) === last.toISOString().slice(0, 10);
}

/** The name of the owner advance: „Jahr“ only for a twelve-month plan, otherwise its period (backend `_amount_labels`). */
export function planAdvanceLabel(periodStart: string, periodEnd: string): string {
  return isTwelveMonthPeriod(periodStart, periodEnd) ? "Jahresvorschuss" : "Vorschuss im Zeitraum";
}
