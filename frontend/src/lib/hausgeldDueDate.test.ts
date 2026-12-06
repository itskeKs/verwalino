import { expect, it } from "vitest";
import { hausgeldDueDayLabel, regularHausgeldDueDate } from "./hausgeldDueDate";

it("words the due day, reading a historical NULL as 1", () => {
  expect(hausgeldDueDayLabel(3)).toBe("Fälligkeit: jeweils zum 3. des Monats");
  expect(hausgeldDueDayLabel(null)).toBe("Fälligkeit: jeweils zum 1. des Monats");
});

it.each([
  { year: 2026, month: 1, day: 1, regular: "2026-01-01" },
  { year: 2026, month: 3, day: null, regular: "2026-03-01" },
  { year: 2026, month: 7, day: 28, regular: "2026-07-28" },
  // A historical day absent from a month clamps to the month's last day, as the backend's `owner_due_date` does.
  { year: 2026, month: 2, day: 31, regular: "2026-02-28" },
  { year: 2028, month: 2, day: 30, regular: "2028-02-29" },
  { year: 2026, month: 4, day: 31, regular: "2026-04-30" },
])("takes the plan's regular due date of $year-$month for due day $day", ({ year, month, day, regular }) => {
  expect(regularHausgeldDueDate(year, month, day)).toBe(regular);
});
