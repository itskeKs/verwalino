import { centsFromDecimal, formatMoney } from "./format";

/** An amount that has a direction (an owner owes it, or is owed it) reads as the word and the unsigned amount,
 * „Guthaben 144,60 €“ or „Nachzahlung 2.730,00 €“, never with a minus sign (#1401). Zero has no direction. A neutral
 * balance (a running balance, a column that sums both directions) keeps `formatMoney` and its sign. */
export function directedAmount(value: string, owed = "Nachzahlung", credit = "Guthaben"): string {
  const cents = centsFromDecimal(value);
  if (cents === 0n) return formatMoney(cents);
  return `${cents < 0n ? credit : owed} ${formatMoney(cents < 0n ? -cents : cents)}`;
}
