import { expect, it } from "vitest";
import { amountInputValue, amountMessage, amountReader, parseGermanAmount } from "./germanAmount";

it.each([
  ["1234,56", "1234.56"], ["1.234,56", "1234.56"], ["1234.56", "1234.56"], ["6.000,00", "6000.00"], ["12000,00", "12000.00"],
  ["1.234.567,89", "1234567.89"], ["999.999.999.999,99", "999999999999.99"], ["999999999999.99", "999999999999.99"],
  ["238,00", "238.00"], ["0,5", "0.50"], ["60,5", "60.50"], ["600", "600.00"], [" 000750,29 ", "750.29"], ["0,00", "0.00"],
  ["-1.234,56", "-1234.56"], ["-5", "-5.00"], ["-0,5", "-0.50"], ["-0,00", "0.00"], ["-0", "0.00"],
])("reads %s as the amount %s", (typed, sent) => {
  expect(parseGermanAmount(typed)).toBe(sent);
});

it.each([
  "", "  ", "-", "abc", "23x", "6.000,0x", "NaN", "Infinity", "1e3", "+5", "--5", "1 000,00", "600,00 €", "1,2,3",
  "1.234", "1.234.567", "0.500", "01.234,56", "1,234.56", "12.34,56", "2.25,00", "1.2345,00",
  "1234,567", "0.001", ",5", "5,", "1000000000000", "1.000.000.000.000,00",
])("refuses %j instead of guessing an amount", typed => {
  expect(parseGermanAmount(typed)).toBeNull();
});

it("never reads a stored amount back differently from what the input showed", () => {
  for (const stored of ["0.00", "0.05", "0.50", "600.00", "999.99", "1000.00", "1250.50", "6000.00", "123456.07", "999999999999.99", "-0.01", "-1250.50", "-1000000.00"]) {
    expect(parseGermanAmount(amountInputValue(stored))).toBe(stored);
  }
});

it.each([
  ["600.00", "600,00"], ["120.5", "120,50"], ["0.00", "0,00"], ["1250.50", "1.250,50"], ["1000000.00", "1.000.000,00"],
  ["-1250.50", "-1.250,50"], ["600", "600,00"],
])("shows the stored amount %s as %s", (stored, shown) => {
  expect(amountInputValue(stored)).toBe(shown);
});

it("shows nothing for a missing amount and keeps text that is no two-decimal amount", () => {
  expect(amountInputValue(null)).toBe("");
  expect(amountInputValue(undefined)).toBe("");
  expect(amountInputValue("")).toBe("");
  expect(amountInputValue("600.005")).toBe("600.005");
  expect(amountInputValue("abc")).toBe("abc");
});

it("names the field in the German refusal", () => {
  expect(amountMessage("Rücklagenzuführung (Jahr)")).toBe("Rücklagenzuführung (Jahr): Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
});

it("reads a request's amounts: a typed zero is an amount, nothing typed is blank", () => {
  const amounts = amountReader();
  expect(amounts.required("Betrag", "1.234,56")).toBe("1234.56");
  expect(amounts.optional("Anfangsbestand", "0,00", null)).toBe("0.00");
  expect(amounts.optional("Anfangsbestand", "", null)).toBeNull();
  expect(amounts.optional("Kontostand", "  ", "")).toBe("");
  expect(amounts.refusal).toBeNull();
});

it("refuses a negative amount only where the field says so", () => {
  const amounts = amountReader();
  expect(amounts.required("Kontostand", "-1.250,50")).toBe("-1250.50");
  expect(amounts.refusal).toBeNull();
  expect(amounts.required("Rücklagenzuführung (Jahr)", "-1", { nonNegative: true })).toBe("-1");
  expect(amounts.optional("Anfangsbestand", "-0,00", null, { nonNegative: true })).toBe("0.00");
  expect(amounts.refusal?.message).toBe("Rücklagenzuführung (Jahr): Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
});

it("refuses zero and negative amounts where the field says positive", () => {
  const amounts = amountReader();
  expect(amounts.required("Betrag", "0,01", { positive: true })).toBe("0.01");
  expect(amounts.refusal).toBeNull();
  for (const typed of ["0", "0,00", "-0,00", "-5"]) {
    expect(amountReader().required("Betrag", typed, { positive: true })).toBe(typed);
  }
  const zero = amountReader();
  zero.required("Betrag", "0,00", { positive: true });
  expect(zero.refusal?.message).toBe("Betrag: Bitte einen positiven Betrag wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(amountMessage("Betrag", false, true)).toBe(zero.refusal?.message);
});

it("keeps invalid text unchanged and reports the first invalid field by its label", () => {
  const amounts = amountReader();
  expect(amounts.optional("Anfangsbestand", "7x", null)).toBe("7x");
  expect(amounts.required("Betrag", "")).toBe("");
  expect(amounts.refusal).toEqual({ field: "Anfangsbestand", message: amountMessage("Anfangsbestand") });
});
