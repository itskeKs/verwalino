import { expect, it } from "vitest";
import { proposal } from "../test/unitReferences";
import { unitLabels } from "./unitLabels";

const text = (value: string) => ({ kind: "TEXT", value });
function unit(index: number, usage = "WOHNUNG", location = "", building = "", number = "1") {
  const key = "unit:1#" + index;
  return proposal(key, "UNIT_CREATE", {
    number: text(number), usage_type: text(usage), location: text(location), building_part: text(building),
  });
}

it.each([
  [unit(1), unit(2, "STELLPLATZ"), "1 (Wohnung)", "1 (Stellplatz)"],
  [unit(1), unit(2, ""), "1 (Wohnung)", "1 (ohne Nutzungsart)"],
  [unit(1, "WOHNUNG", "EG links"), unit(2, "WOHNUNG", "EG rechts"), "1 (Wohnung, EG links)", "1 (Wohnung, EG rechts)"],
  [unit(1, "WOHNUNG", "EG", "Haus A"), unit(2, "WOHNUNG", "EG", "Haus B"), "1 (Wohnung, EG, Haus A)", "1 (Wohnung, EG, Haus B)"],
  [unit(1, "WOHNUNG", "EG"), unit(2, "WOHNUNG", "EG"), "1 (Wohnung, EG, Eintrag 1)", "1 (Wohnung, EG, Eintrag 2)"],
] as const)("distinguishes %s and %s", (a, b, first, second) => {
  const { label } = unitLabels([a, b]);
  expect([label(a.subject_key), label(b.subject_key)]).toEqual([first, second]);
  expect(label("unit:1")).toBe("1 (nicht eindeutig)");
  expect(label("unit:99")).toBe("99 (nicht im Import)");
});

it("retains the original ambiguity after correction and preserves printed hashes", () => {
  const garage = unit(2, "STELLPLATZ");
  garage.review_status = "CORRECTED";
  garage.corrected_value_json = { number: text("G1") };
  const { label } = unitLabels([unit(1), garage, unit(3, "WOHNUNG", "", "", "G#3")]);
  expect(["unit:1#1", "unit:1#2", "unit:1", "unit:1#3"].map(label))
    .toEqual(["1", "G1", "1 (nicht eindeutig)", "G#3"]);
});

it("compares normalized labels and numbers and resolves collisions across groups", () => {
  const first = unit(1, "WOHNUNG", "", "", "Ｂ  Straße");
  const second = unit(2, "STELLPLATZ", "", "", "b STRASSE");
  const printed = unit(3, "WOHNUNG", "", "", "B Straße (Wohnung)");
  const { label } = unitLabels([first, second, printed]);
  expect(label(first.subject_key)).toBe("Ｂ  Straße (Wohnung, Eintrag 1)");
  expect(label(second.subject_key)).toBe("b STRASSE (Stellplatz)");
  expect(label(printed.subject_key)).toBe("B Straße (Wohnung) (Eintrag 2)");
});

it("uses the stored value for rejected matched fields and omits rejected creations from suggestions", () => {
  const matched = proposal("unit:1#1", "UNIT_FIELD", text("G1"));
  matched.field_key = "number";
  matched.operation = "UPDATE";
  matched.previous_value_json = text("1");
  matched.review_status = "REJECTED";
  const garage = unit(2, "STELLPLATZ");
  garage.review_status = "REJECTED";
  const labels = unitLabels([garage, matched]);
  expect(labels.example).toBe("1 (ohne Nutzungsart)");
  expect(labels.suggestions("unit:1")).toEqual([labels.example]);
});
