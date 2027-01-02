import { describe, expect, it } from "vitest";
import { formatLegalMea, formatMeaFraction, formatMeaNumber, formatMeaShare } from "./mea";

const confirmed = { mea_scale_status: "CONFIRMED", mea_denominator: 1000 } as const;

describe("formatMeaNumber", () => {
  it.each([
    ["600.000000", "600"], ["1000.000000", "1.000"], ["95.464000", "95,464"], ["0.000000", "0"], ["333.333333", "333,333333"], ["250", "250"],
  ])("writes %s as %s", (value, shown) => expect(formatMeaNumber(value)).toBe(shown));

  it("shows a value that is not a plain decimal as stored", () => {
    expect(formatMeaNumber("1/3")).toBe("1/3");
  });
});

describe("formatMeaShare", () => {
  it("writes an ownership share in the short form", () => {
    expect(formatMeaShare("250.000000")).toBe("250");
    expect(formatMeaShare("12.125000")).toBe("12,125");
  });

  it("shows the empty marker for a share that is not recorded", () => {
    expect(formatMeaShare(null)).toBe("—");
    expect(formatMeaShare(undefined)).toBe("—");
    expect(formatMeaShare("")).toBe("—");
  });
});

describe("formatMeaFraction", () => {
  it("writes a share of its total", () => {
    expect(formatMeaFraction("600.000000", "1000.000000")).toBe("600 / 1.000");
  });
});

describe("formatLegalMea", () => {
  it("writes the unit's MEA beside the confirmed scale", () => {
    expect(formatLegalMea("600.000000", confirmed)).toBe("600 / 1.000");
  });

  it("names an unconfirmed scale", () => {
    expect(formatLegalMea("600.000000", { mea_scale_status: "LEGACY_UNCONFIRMED", mea_denominator: null })).toBe("600 (Zähler/Skala unbestätigt)");
  });

  it("shows the empty marker for a unit without MEA", () => {
    expect(formatLegalMea(null, confirmed)).toBe("—");
  });
});
