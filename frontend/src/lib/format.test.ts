import { describe, expect, it } from "vitest";
import { centsFromDecimal, countOf, formatDate, formatDateTime, formatDecimalMoney, formatElapsed, formatFileSize, directedMoney, formatBalance, formatDirectedMoney, OPEN_BALANCE_WORDS, OWED_PLAIN_WORDS, formatIban, formatMoney, formatPercent, shown } from "./format";

describe("formatMoney", () => {
  it("groups thousands with a dot and suffixes the euro sign", () => {
    expect(formatMoney(123456n)).toBe("1.234,56 €");
    expect(formatMoney(225000n)).toBe("2.250,00 €");
  });

  it("always prints two decimals", () => {
    expect(formatMoney(70000n)).toBe("700,00 €");
    expect(formatMoney(5n)).toBe("0,05 €");
    expect(formatMoney(0n)).toBe("0,00 €");
  });

  it("puts the sign before the grouped amount", () => {
    expect(formatMoney(-10000n)).toBe("-100,00 €");
    expect(formatMoney(-123456n)).toBe("-1.234,56 €");
  });

  it("accepts plain number cents without float arithmetic", () => {
    expect(formatMoney(576000)).toBe("5.760,00 €");
  });
});

describe("centsFromDecimal", () => {
  it("converts API decimal strings exactly", () => {
    expect(centsFromDecimal("1234.56")).toBe(123456n);
    expect(centsFromDecimal("0.01")).toBe(1n);
    expect(centsFromDecimal("0.5")).toBe(50n);
  });

  it("keeps negative amounts exact", () => {
    expect(centsFromDecimal("-119.01")).toBe(-11901n);
  });

  it("rounds fractions beyond two decimals half away from zero, as the backend's round_money does", () => {
    expect(centsFromDecimal("8.6300")).toBe(863n);
    expect(centsFromDecimal("8.635")).toBe(864n);
    expect(centsFromDecimal("8.6349")).toBe(863n);
    expect(centsFromDecimal("-8.635")).toBe(-864n);
  });

  it("refuses values that are not API decimal amounts", () => {
    expect(() => centsFromDecimal("abc")).toThrow(RangeError);
    expect(() => centsFromDecimal("1.2.3")).toThrow(RangeError);
    expect(() => centsFromDecimal("")).toThrow(RangeError);
  });
});

describe("formatDate", () => {
  it("renders zero-padded TT.MM.JJJJ from the ISO date", () => {
    expect(formatDate("2026-03-05")).toBe("05.03.2026");
    expect(formatDate("2026-01-01")).toBe("01.01.2026");
    expect(formatDate("2026-11-30")).toBe("30.11.2026");
  });

  it("keeps plain ISO dates independent of the Europe/Berlin calendar", () => {
    expect(formatDate("2026-03-31")).toBe("31.03.2026");
  });

  it("renders a timestamp's Europe/Berlin calendar date", () => {
    expect(formatDate("2026-03-31T22:30:00Z")).toBe("01.04.2026");
    expect(formatDate("2026-03-05T14:05:00+01:00")).toBe("05.03.2026");
  });
});

describe("formatDateTime", () => {
  it("renders date and HH:MM Uhr without seconds on the Europe/Berlin calendar", () => {
    expect(formatDateTime("2026-10-31T14:05:00+01:00")).toBe("31.10.2026, 14:05 Uhr");
  });

  it("uses the Berlin date and time for a UTC instant near midnight", () => {
    expect(formatDateTime("2026-11-01T23:30:00Z")).toBe("02.11.2026, 00:30 Uhr");
  });

  it("reads a timestamp that the API wrote with a space and microseconds", () => {
    expect(formatDateTime("2026-12-24 18:15:40.073756+00:00")).toBe("24.12.2026, 19:15 Uhr");
  });

  it("zero-pads single-digit day, month, hour and minute", () => {
    expect(formatDateTime("2026-01-01T04:05:09Z")).toBe("01.01.2026, 05:05 Uhr");
  });

  it("returns input without a valid instant unchanged", () => {
    expect(formatDateTime("no-timestamp")).toBe("no-timestamp");
    expect(formatDateTime("2026-01-01Tnever")).toBe("2026-01-01Tnever");
    expect(formatDate("2026-01-01Tnever")).toBe("2026-01-01Tnever");
  });
});

describe("formatIban", () => {
  it("groups the stored IBAN in blocks of four", () => {
    expect(formatIban("DE75512108001245126199")).toBe("DE75 5121 0800 1245 1261 99");
  });

  it("accepts already grouped input", () => {
    expect(formatIban("DE75 5121 0800 1245 1261 99")).toBe("DE75 5121 0800 1245 1261 99");
  });
});

describe("formatPercent", () => {
  it("prints a stored rate with the decimal comma, without trailing zeros, and a space before the sign", () => {
    expect(formatPercent("19")).toBe("19 %");
    expect(formatPercent("19.00")).toBe("19 %");
    expect(formatPercent("7.0")).toBe("7 %");
    expect(formatPercent("5.50")).toBe("5,5 %");
    expect(formatPercent("2.75")).toBe("2,75 %");
    expect(formatPercent("0.00")).toBe("0 %");
  });

  it("returns a value that is not a plain decimal as stored", () => {
    expect(formatPercent("19 Prozent")).toBe("19 Prozent");
    expect(formatPercent("19,00")).toBe("19,00");
    expect(formatPercent("")).toBe("");
  });
});

describe("shown", () => {
  it("renders a stored value in the given display format and keeps null as null", () => {
    expect(shown("2026-01-15", formatDate)).toBe("15.01.2026");
    expect(shown("1234.5", formatDecimalMoney)).toBe("1.234,50 €");
    expect(shown("19.00", formatPercent)).toBe("19 %");
    expect(shown("DE75512108001245126199", formatIban)).toBe("DE75 5121 0800 1245 1261 99");
    expect(shown(null, formatDate)).toBeNull();
    expect(shown(undefined, formatDate)).toBeNull();
  });
  it("shows a value the format cannot read as stored", () => {
    expect(() => formatDecimalMoney("312,00 EUR")).toThrow(RangeError);
    expect(shown("312,00 EUR", formatDecimalMoney)).toBe("312,00 EUR");
    expect(shown("einhundert", formatDecimalMoney)).toBe("einhundert");
  });
});

describe("formatElapsed", () => {
  it("counts whole seconds under a minute, minutes with seconds under an hour, then hours with minutes", () => {
    expect(formatElapsed(0)).toBe("0 s");
    expect(formatElapsed(42)).toBe("42 s");
    expect(formatElapsed(60)).toBe("1 Min. 0 s");
    expect(formatElapsed(125)).toBe("2 Min. 5 s");
    expect(formatElapsed(3599)).toBe("59 Min. 59 s");
    expect(formatElapsed(3600)).toBe("1 Std. 0 Min.");
    expect(formatElapsed(7384)).toBe("2 Std. 3 Min.");
  });

  it("never shows a negative or fractional time", () => {
    expect(formatElapsed(-4)).toBe("0 s");
    expect(formatElapsed(59.9)).toBe("59 s");
  });
});

describe("countOf", () => {
  it.each([[0, "0 Kontakte"], [1, "1 Kontakt"], [2, "2 Kontakte"]])("writes %i with its noun in the right number", (count, shown) => {
    expect(countOf(count, "Kontakt", "Kontakte")).toBe(shown);
  });
});

describe("formatFileSize", () => {
  it.each([
    [0, "0 B"], [512, "512 B"], [1023, "1023 B"], [1024, "1 KB"], [12345, "12 KB"], [1047552, "1.023 KB"],
    [1048064, "1,0 MB"], [1572864, "1,5 MB"], [26214400, "25,0 MB"], [1572864000, "1.500,0 MB"],
  ])("writes %i bytes as %s, number and unit joined by a non-breaking space", (bytes, text) => {
    expect(formatFileSize(bytes)).toBe(text.replace(" ", "\u00a0"));
  });
});

describe("directedMoney", () => {
  const words = { positive: "Nachzahlung", negative: "Guthaben", zero: "Saldo" };
  it("names the direction of a balance by a word and shows the amount without a sign", () => {
    expect(directedMoney(-14460n, words)).toEqual({ word: "Guthaben", amount: "144,60 €" });
    expect(directedMoney(14460n, words)).toEqual({ word: "Nachzahlung", amount: "144,60 €" });
    expect(directedMoney(0n, words)).toEqual({ word: "Saldo", amount: "0,00 €" });
    expect(directedMoney(-1n, words)).toEqual({ word: "Guthaben", amount: "0,01 €" });
    expect(directedMoney(-123456789n, words).amount).toBe("1.234.567,89 €");
  });
});

describe("formatBalance", () => {
  it("reads what is owed as Rückstand and a credit as Guthaben, both without a sign, and zero as a plain amount", () => {
    expect(formatBalance(50000n)).toBe("Rückstand 500,00 €");
    expect(formatBalance(-50000n)).toBe("Guthaben 500,00 €");
    expect(formatBalance(0n)).toBe("0,00 €");
    expect(formatBalance(-123456789n)).toBe("Guthaben 1.234.567,89 €");
  });
});

describe("OWED_PLAIN_WORDS and OPEN_BALANCE_WORDS", () => {
  it("names a credit by the word and the unsigned amount, never by a minus", () => {
    expect(formatDirectedMoney(-14460n, OWED_PLAIN_WORDS)).toBe("Guthaben 144,60 €");
    expect(formatDirectedMoney(-273000n, OPEN_BALANCE_WORDS)).toBe("Guthaben 2.730,00 €");
  });

  it("keeps an owed amount plain where the label says it is owed, and names it where the word is true", () => {
    expect(formatDirectedMoney(273000n, OWED_PLAIN_WORDS)).toBe("2.730,00 €");
    expect(formatDirectedMoney(273000n, OPEN_BALANCE_WORDS)).toBe("Offen 2.730,00 €");
    expect(formatBalance(14460n)).toBe("Rückstand 144,60 €");
  });

  it("prints zero plain", () => {
    expect(formatDirectedMoney(0n, OWED_PLAIN_WORDS)).toBe("0,00 €");
    expect(formatDirectedMoney(0n, OPEN_BALANCE_WORDS)).toBe("0,00 €");
  });
});
