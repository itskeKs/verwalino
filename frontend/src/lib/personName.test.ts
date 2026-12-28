import { expect, it } from "vitest";
import cases from "../../../backend/tests/person_names.json";
import { personName } from "./personName";

const sources = import.meta.glob("../**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

it.each(cases)("calls the person of a list $label", person => {
  expect(personName(person)).toBe(person.label);
});

it("says what is missing when there is no person or no name", () => {
  expect(personName(undefined)).toBe("—");
  expect(personName({ first_name: "", last_name: " ", company_name: null }, "Name nicht verfügbar")).toBe("Name nicht verfügbar");
});

// Files that read the parts as fields of their own: the types, the person's form and page, the data export, import columns.
const PARTS = ["../api/types.ts", "../components/DsgvoPanel.tsx", "../components/MasterImport.tsx", "../components/PersonForm.tsx",
  "./domainLabels.ts", "./personName.ts", "../pages/PersonDetailPage.tsx"];

function pages() {
  return Object.entries(sources).filter(([path]) => !/\.test(-support)?\.tsx?$/.test(path));
}

it("builds a person's name nowhere but in personName", () => {
  expect(pages().filter(([, source]) => /\b(first_name|last_name|company_name)\b/.test(source)).map(([path]) => path).sort())
    .toEqual([...PARTS].sort());
  // Two parts in one expression are a name, also in the files that show the parts as fields.
  const joined = /\b(first_name|last_name|company_name)\b[^:;\n]{0,60}\b(first_name|last_name)\b/;
  for (const name of ["`${p.first_name} ${p.last_name}`", "[p.last_name, p.first_name].join()", "p.company_name || p.last_name"]) expect(name).toMatch(joined);
  expect(pages().filter(([path, source]) => path !== "./personName.ts" && joined.test(source)).map(([path]) => path)).toEqual([]);
});

it("offers no id fragment as a choice", () => {
  const options = pages().flatMap(([path, source]) => (source.match(/<option\b[\s\S]*?<\/option>/g) ?? [])
    .filter(option => /\bid\.slice\(/.test(option)).map(option => `${path}: ${option}`));
  expect(options).toEqual([]);
});
