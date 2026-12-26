import { expect, it } from "vitest";
import { centsFromDecimal, formatMoney } from "./format";
import { hausgeldInstallmentRuns, splitInstallments } from "./hausgeldInstallments";

function shown(annual: string, start: string, end: string) {
  return hausgeldInstallmentRuns(annual, start, end).map(run => [formatMoney(run.cents), run.months]);
}

it("splits an uneven annual advance into 83,34 for January to April and 83,33 for May to December", () => {
  expect(shown("1000.00", "2026-01-01", "2026-12-31")).toEqual([["83,34 €", "Januar–April"], ["83,33 €", "Mai–Dezember"]]);
});

it("shows one amount without months when all twelve installments are equal", () => {
  expect(shown("1200.00", "2026-01-01", "2026-12-31")).toEqual([["100,00 €", null]]);
});

it("counts the months from the plan's first month", () => {
  expect(shown("1000.00", "2026-07-01", "2027-06-30")).toEqual([["83,34 €", "Juli–Oktober"], ["83,33 €", "November–Juni"]]);
});

it("counts a mid-month year from its first month and keeps twelve installments", () => {
  // 15.07.2026 to 14.07.2027 touches thirteen calendar months and has twelve installments.
  expect(shown("1000.00", "2026-07-15", "2027-07-14")).toEqual([["83,34 €", "Juli–Oktober"], ["83,33 €", "November–Juni"]]);
});

it.each([
  // M4 section 5.3a: one installment per calendar month of the plan, the spare cents to the first ones.
  ["1000.00", "2025-07-01", "2025-09-30", [["333,34 €", "Juli"], ["333,33 €", "August–September"]]],
  ["3000.00", "2025-07-01", "2025-09-30", [["1.000,00 €", null]]],
  ["3000.00", "2025-07-01", "2025-07-31", [["3.000,00 €", null]]],
  ["1000.01", "2025-01-01", "2025-05-31", [["200,01 €", "Januar"], ["200,00 €", "Februar–Mai"]]],
  ["2500.00", "2025-11-01", "2026-01-31", [["833,34 €", "November"], ["833,33 €", "Dezember–Januar"]]],
  ["3000.00", "2026-07-15", "2026-09-10", [["1.000,00 €", null]]],
])("names the installments of the short plan %s from %s to %s", (annual, start, end, expected) => {
  expect(shown(annual, start, end)).toEqual(expected);
});

it("names the twelve months in German", () => {
  // One spare cent goes to the plan's first month alone, so its run names that month.
  const first = Array.from({ length: 12 }, (_, i) => {
    const month = String(i + 1).padStart(2, "0");
    return hausgeldInstallmentRuns("0.01", `2026-${month}-01`, `2027-${month}-28`)[0].months;
  });
  expect(first).toEqual(["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]);
});

it.each(["0.00", "0.01", "0.11", "0.12", "1000.00", "1000.01", "1000.11", "12345.67", "24691.34", "999999999999.99", "-1000.00", "-0.05"])(
  "twelve installments of %s add up to the annual advance to the cent",
  annual => {
    const installments = splitInstallments(centsFromDecimal(annual), 12);
    expect(installments).toHaveLength(12);
    expect(installments.reduce((sum, cents) => sum + cents, 0n)).toBe(centsFromDecimal(annual));
    expect(new Set(installments.map(String)).size).toBeLessThanOrEqual(2);
  },
);

it.each([1, 2, 3, 5, 7, 12])("%s installments of 1000.01 add up to the annual advance to the cent", count => {
  const installments = splitInstallments(100001n, count);
  expect(installments.reduce((sum, cents) => sum + cents, 0n)).toBe(100001n);
  expect(installments).toEqual([...installments].sort((a, b) => (a < b ? 1 : a > b ? -1 : 0)));
});

it("refuses a plan that ends before it starts", () => {
  expect(() => hausgeldInstallmentRuns("1000.00", "2026-12-31", "2026-01-01")).toThrow(RangeError);
});
