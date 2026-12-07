import { describe, expect, it } from "vitest";
import type { OwnershipRecord, Unit } from "../api/types";
import { chosenUnit, unitsHeldBy } from "./paymentUnit";

const unit = (id: string, property_id: string, number: string) => ({ id, property_id, number }) as Unit;
const entry = (id: string, unit_id: string, owner_profile_id: string, extra: Partial<OwnershipRecord> = {}) =>
  ({ id, unit_id, owner_profile_id, valid_from: "2020-01-01", valid_to: null, mea_share: null, ...extra }) as OwnershipRecord;
const units = [unit("u10", "p", "10"), unit("u2", "p", "2"), unit("u1", "p", "1"), unit("x", "q", "7")];

describe("unitsHeldBy", () => {
  it("lists the units of the property the owner held at any time, by number", () => {
    const ownership = [
      entry("a", "u10", "bernd"), entry("b", "u2", "bernd", { valid_from: "2000-01-01", valid_to: "2024-12-31" }),
      entry("c", "x", "bernd"), entry("d", "u1", "carla"),
    ];
    expect(unitsHeldBy("bernd", "p", units, ownership).map(item => item.number)).toEqual(["2", "10"]);
  });

  it("ignores a corrected entry, which never counts", () => {
    expect(unitsHeldBy("bernd", "p", units, [entry("a", "u1", "bernd", { corrected_at: "2026-02-01T10:00:00Z" })])).toEqual([]);
  });

  it("offers nothing before an owner and a property are chosen", () => {
    const ownership = [entry("a", "u1", "bernd")];
    expect(unitsHeldBy("", "p", units, ownership)).toEqual([]);
    expect(unitsHeldBy(null, "p", units, ownership)).toEqual([]);
    expect(unitsHeldBy("bernd", undefined, units, ownership)).toEqual([]);
  });
});

describe("chosenUnit", () => {
  const one = [unit("u1", "p", "1")];
  const two = [...one, unit("u2", "p", "2")];

  it("preselects the only unit the owner held, and none for several or none", () => {
    expect(chosenUnit(undefined, one)).toBe("u1");
    expect(chosenUnit(undefined, two)).toBe("");
    expect(chosenUnit(undefined, [])).toBe("");
  });

  it("keeps a choice made by hand, „Nicht angegeben“ included", () => {
    expect(chosenUnit("u2", one)).toBe("u2");
    expect(chosenUnit("", one)).toBe("");
    expect(chosenUnit(null, one)).toBe("");
  });
});
