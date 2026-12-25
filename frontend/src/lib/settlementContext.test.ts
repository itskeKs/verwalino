import { expect, it } from "vitest";
import { settlementDirected } from "./settlementContext";

// A part of the result names its direction by a word and has no sign; zero has no direction, a missing figure reads „—“.
it("reads a part of a statement result as a word and an unsigned amount", () => {
  expect(settlementDirected("-144.60")).toBe("Guthaben 144,60 €");
  expect(settlementDirected("120.00")).toBe("Nachzahlung 120,00 €");
  expect(settlementDirected("0.00")).toBe("0,00 €");
  expect(settlementDirected("-0.01")).toBe("Guthaben 0,01 €");
  expect(settlementDirected(null)).toBe("—");
});
