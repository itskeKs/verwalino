import { expect, it } from "vitest";
import { settlementDirected, settlementResult } from "./settlementContext";

// A part of the result names its direction by a word and has no sign; zero has no direction, a missing figure reads „—“.
it("reads a part of a statement result as a word and an unsigned amount", () => {
  expect(settlementDirected("-144.60")).toBe("Guthaben 144,60 €");
  expect(settlementDirected("120.00")).toBe("Nachzahlung 120,00 €");
  expect(settlementDirected("0.00")).toBe("0,00 €");
  expect(settlementDirected("-0.01")).toBe("Guthaben 0,01 €");
  expect(settlementDirected(null)).toBe("—");
});

// A zero result has no direction: the amount stands alone, and the row label of a list or table is „Ergebnis“.
it("reads a zero result without a word and labels its row „Ergebnis“", () => {
  expect(settlementResult("0.00")).toEqual({ word: "Ergebnis", amount: "0,00 €", text: "0,00 €" });
  expect(settlementResult(null)).toEqual({ word: "Ergebnis", amount: "—", text: "—" });
  expect(settlementResult("-144.60")).toEqual({ word: "Guthaben", amount: "144,60 €", text: "Guthaben 144,60 €" });
});
