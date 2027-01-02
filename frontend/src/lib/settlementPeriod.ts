/** Recurring month/day pattern only; concrete year bounds are supplied by the API. */
export function settlementPeriodPattern(startMonth: number): string {
  const last = new Date(Date.UTC(2001, startMonth - 1, 0));
  const month = new Intl.DateTimeFormat("de-DE", { month: "long", timeZone: "UTC" });
  return `1. ${month.format(Date.UTC(2001, startMonth - 1, 1))} bis ${last.getUTCDate()}. ${month.format(last)}`;
}
