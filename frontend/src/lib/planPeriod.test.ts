import { expect, it } from "vitest";
import { isTwelveMonthPeriod, planAdvanceLabel } from "./planPeriod";

// The same cases as backend/tests/engine/test_periods.py, TestIsTwelveMonthPeriod: page and PDF decide alike.
it.each([
  ["2026-01-01", "2026-12-31"],
  ["2026-07-01", "2027-06-30"],
  ["2026-07-15", "2027-07-14"],
  ["2025-02-01", "2026-01-31"],
  // A start on 29 February has no anniversary: the year ends on the last day of February.
  ["2024-02-29", "2025-02-28"],
  ["2023-02-28", "2024-02-27"],
])("treats %s to %s as a year", (start, end) => {
  expect(isTwelveMonthPeriod(start, end)).toBe(true);
  expect(planAdvanceLabel(start, end)).toBe("Jahresvorschuss");
});

it.each([
  ["2025-07-01", "2025-09-30"],
  ["2026-01-01", "2026-12-30"],
  ["2026-01-01", "2026-01-01"],
  // Twelve calendar months touched, but only eleven and a half months long.
  ["2026-03-15", "2027-02-28"],
  ["2024-02-29", "2025-02-27"],
  // Longer than a year is no plan period.
  ["2026-01-01", "2027-01-01"],
])("treats %s to %s as a period, not a year", (start, end) => {
  expect(isTwelveMonthPeriod(start, end)).toBe(false);
  expect(planAdvanceLabel(start, end)).toBe("Vorschuss im Zeitraum");
});

it("refuses a start that is not an API date", () => {
  expect(() => isTwelveMonthPeriod("1.1.2026", "2026-12-31")).toThrow(RangeError);
});
