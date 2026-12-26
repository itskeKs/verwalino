import { expect, it } from "vitest";
import { ANY_DECIMALS, amountInputValue, amountMessage, amountReader, parseGermanAmount, parseGermanQuantity, quantityInputValue, quantityMessage } from "./germanAmount";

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

// Quantities (a consumption, a base area, a share) are read by the same parser as money, with their own allowed decimals:
// up to six, no sign, no padding. A typed `1.234` is ambiguous (one thousand two hundred thirty-four, or one and 234
// thousandths) and is refused rather than guessed, as it is for money.
it.each([
  ["1.234,5", "1234.5"], ["1234,5", "1234.5"], ["1,5", "1.5"], ["1.5", "1.5"], ["1234.5000", "1234.5000"], ["1.234,5000", "1234.5000"],
  ["0", "0"], ["0,70", "0.70"], ["0.500", "0.500"], ["007,5", "7.5"], [" 12 ", "12"], ["1234.567", "1234.567"], ["1.234.567,891", "1234567.891"],
  ["100000,123456", "100000.123456"], ["9007199254740993,01", "9007199254740993.01"], ["999999999999999999", "999999999999999999"],
])("reads the quantity %s as %s", (typed, sent) => {
  expect(parseGermanQuantity(typed)).toBe(sent);
});

it.each([
  "", "  ", "1.234", "12.345", "123.456", "1.000", "10.000", "1,234.50", "1.234.567", "1.234,", ",5", "5,", "-5", "-0", "-1,5", "+5",
  "1,2345678", "1,5,5", "1 234,5", "abc", "1e3", "NaN", "0,5 m³", "1000000000000000000",
])("refuses the quantity %j instead of guessing", typed => {
  expect(parseGermanQuantity(typed)).toBeNull();
});

it("shows a stored quantity in the German format and reads it back unchanged", () => {
  expect(quantityInputValue("1234.5000")).toBe("1.234,5000");
  expect(quantityInputValue("75.50")).toBe("75,50");
  expect(quantityInputValue("0.65")).toBe("0,65");
  expect(quantityInputValue("0")).toBe("0");
  expect(quantityInputValue(null)).toBe("");
  expect(quantityInputValue(undefined)).toBe("");
  expect(quantityInputValue("")).toBe("");
  expect(quantityInputValue("1,5 irgendwie")).toBe("1,5 irgendwie");
  for (const stored of ["0", "0.5", "0.65", "0.70", "75.50", "123.456", "999.999", "1000", "1234.5000", "1234567.891", "9007199254740993.01"]) {
    expect(parseGermanQuantity(quantityInputValue(stored))).toBe(stored);
  }
});

// The server limits the decimals of a heating slice to six (`HeatingSliceIn`), but not those of a share (only 0.50 to 0.70) or of a
// unit's consumption (`Decimal(...)`). A value loaded from there is never refused by a limit the server does not have.
it.each([["0,5555555555", "0.5555555555"], ["0.123456789", "0.123456789"], ["1.234,56789012", "1234.56789012"], ["12,1234567", "12.1234567"]])(
  "reads %s without a decimals limit where the server has none", (typed, sent) => {
    expect(parseGermanQuantity(typed, ANY_DECIMALS)).toBe(sent);
    expect(parseGermanQuantity(typed)).toBeNull();
  });
it.each(["1.234", "1,234.50", "-1", "1,5,5", "", "1e3"])("still refuses %j without a decimals limit", typed => {
  expect(parseGermanQuantity(typed, ANY_DECIMALS)).toBeNull();
});
it("shows a stored quantity of any length and reads it back unchanged", () => {
  for (const stored of ["0.6666666666", "0.123456789", "12.1234567"]) expect(parseGermanQuantity(quantityInputValue(stored), ANY_DECIMALS)).toBe(stored);
});
it("names the limit of the field in the refusal of a quantity", () => {
  expect(quantityMessage("Verbrauchsanteil", ANY_DECIMALS)).toBe("Verbrauchsanteil: Bitte eine nichtnegative Zahl wie 1.234,5 mit Dezimalkomma eingeben.");
});

it("names the field in the German refusal of a quantity", () => {
  expect(quantityMessage("Verbrauch (1)")).toBe("Verbrauch (1): Bitte eine nichtnegative Zahl wie 1.234,5 mit Dezimalkomma und höchstens sechs Nachkommastellen eingeben.");
});

it("reads a request's quantities beside its amounts and reports the first refusal by label", () => {
  const amounts = amountReader();
  expect(amounts.quantity("Verbrauch (1)", "1.234,5")).toBe("1234.5");
  expect(amounts.refusal).toBeNull();
  expect(amounts.quantity("Verbrauch (2)", "1.234")).toBe("1.234");
  expect(amounts.required("Betrag", "x")).toBe("x");
  expect(amounts.refusal).toEqual({ field: "Verbrauch (2)", message: quantityMessage("Verbrauch (2)") });
});

it("reads a quantity of any length through the reader when asked to", () => {
  const amounts = amountReader();
  expect(amounts.quantity("Verbrauch (1)", "12,1234567", ANY_DECIMALS)).toBe("12.1234567");
  expect(amounts.refusal).toBeNull();
  expect(amounts.quantity("Verbrauch (2)", "12,1234567")).toBe("12,1234567");
  expect(amounts.refusal?.message).toBe(quantityMessage("Verbrauch (2)"));
});
