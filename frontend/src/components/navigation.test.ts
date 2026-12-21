import { expect, it } from "vitest";
import { GROUPS, PRIMARY_PATHS, SHORTCUTS } from "./navigation";

const items = GROUPS.flatMap(group => group.items);

it("lists every primary link once, in a group that every role sees", () => {
  for (const path of PRIMARY_PATHS) {
    const matches = GROUPS.flatMap(group => group.items.map(item => ({ item, group }))).filter(({ item }) => item.to === path);
    expect(matches, path).toHaveLength(1);
    expect(matches[0].group.adminOnly, path).toBeUndefined();
  }
  expect(new Set(PRIMARY_PATHS).size).toBe(PRIMARY_PATHS.length);
});

it("labels the primary links as the design does, once for the whole table", () => {
  expect(PRIMARY_PATHS.map(path => items.find(item => item.to === path)?.label)).toEqual(
    ["Heute", "Posteingang", "Bestand", "Zahlungen", "Abrechnungen", "Versammlungen", "Briefe"],
  );
  expect(items.some(item => item.label === "Objekte" || item.label === "Betriebskosten")).toBe(false);
});

it("takes the phone shortcuts from the primary links", () => {
  expect(SHORTCUTS.map(item => item.to)).toEqual(["/", "/objekte", "/posteingang"]);
  for (const shortcut of SHORTCUTS) expect(PRIMARY_PATHS).toContain(shortcut.to);
});
