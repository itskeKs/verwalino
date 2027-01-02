import { centsFromDecimal } from "./format";

/** The plan engine splits at most this many installments (backend `PLAN_MAX_INSTALMENTS`). */
const MAX_INSTALLMENTS = 12;
const MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

export interface InstallmentRun {
  cents: bigint;
  /** The calendar months of the run, "Januar–April" or "Juni"; null when one amount covers every installment. */
  months: string | null;
}

function yearAndMonth(iso: string): [number, number] {
  const match = /^(\d{4})-(\d{2})-\d{2}/.exec(iso);
  if (!match) throw new RangeError(`Not an API date: ${iso}`);
  return [Number(match[1]), Number(match[2])];
}

/** One installment per calendar month the plan period touches, at most twelve (backend `plan_instalment_count`, #602). */
function installmentCount(periodStart: string, periodEnd: string): number {
  const [startYear, startMonth] = yearAndMonth(periodStart);
  const [endYear, endMonth] = yearAndMonth(periodEnd);
  const months = (endYear - startYear) * 12 + endMonth - startMonth + 1;
  if (months < 1) throw new RangeError("A plan period must not end before it starts");
  return Math.min(months, MAX_INSTALLMENTS);
}

/** Equal-weight largest-remainder split, the spare cents going to the first installments: the backend's
 *  `distribute_amount(total, [1] * count)`, whose floor rounding also covers a negative total. */
export function splitInstallments(totalCents: bigint, count: number): bigint[] {
  const n = BigInt(count);
  let floor = totalCents / n;
  if (totalCents % n < 0n) floor -= 1n;
  const spare = Number(totalCents - floor * n);
  return Array.from({ length: count }, (_, i) => (i < spare ? floor + 1n : floor));
}

/** The Hausgeld installments of an annual advance as runs of equal amounts, months counted from the plan's
 *  first calendar month. The owner account charges exactly these amounts. */
export function hausgeldInstallmentRuns(annualAmount: string, periodStart: string, periodEnd: string): InstallmentRun[] {
  const installments = splitInstallments(centsFromDecimal(annualAmount), installmentCount(periodStart, periodEnd));
  const firstMonth = yearAndMonth(periodStart)[1] - 1;
  const monthName = (index: number) => MONTH_NAMES[(firstMonth + index) % 12];
  const runs: InstallmentRun[] = [];
  for (let first = 0; first < installments.length;) {
    let last = first;
    while (last + 1 < installments.length && installments[last + 1] === installments[first]) last += 1;
    runs.push({ cents: installments[first], months: first === last ? monthName(first) : `${monthName(first)}–${monthName(last)}` });
    first = last + 1;
  }
  return runs.length === 1 ? [{ cents: runs[0].cents, months: null }] : runs;
}
