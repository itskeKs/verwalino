import { expect, it } from "vitest";
import { directedAmount } from "./directedAmount";

it.each([
  ["2730.00", "Nachzahlung 2.730,00 €"],
  ["-144.60", "Guthaben 144,60 €"],
  ["0.01", "Nachzahlung 0,01 €"],
  ["-999999999999.99", "Guthaben 999.999.999.999,99 €"],
])("shows the amount %s as its word and an unsigned amount", (value, shown) => {
  expect(directedAmount(value)).toBe(shown);
  expect(directedAmount(value)).not.toMatch(/[-\u2212]/);
});

it("has no direction at zero", () => {
  expect(directedAmount("0.00")).toBe("0,00 €");
  expect(directedAmount("-0.00")).toBe("0,00 €");
});

it("takes the words of the amount it shows", () => {
  expect(directedAmount("600.00", "Rückstand")).toBe("Rückstand 600,00 €");
  expect(directedAmount("-200.00", "Zahlung")).toBe("Guthaben 200,00 €");
});
