import ts from "typescript";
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

// A part of an id: `id`, `person_id` or `profileId`, cut with one of the string methods.
const ID_PART = /(\b(\w+_)?id|[a-z\d]Id)\b[!?]?\.(slice|substring|substr)\(/;

function within(node: ts.Node, found: (node: ts.Node) => boolean): boolean {
  return found(node) || !!ts.forEachChild(node, child => within(child, found) || undefined);
}

/** The options of a file that show a part of an id: cut in the option, or by a function of the file that it calls. */
function idFragmentOptions(source: string) {
  const root = ts.createSourceFile("source.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const named: [string, ts.Node][] = [];
  const options: ts.Node[] = [];
  within(root, node => {
    if ((ts.isFunctionDeclaration(node) || ts.isVariableDeclaration(node)) && node.name && ts.isIdentifier(node.name))
      named.push([node.name.text, node]);
    if (ts.isJsxElement(node) && node.openingElement.tagName.getText(root) === "option"
      || ts.isJsxSelfClosingElement(node) && node.tagName.getText(root) === "option") options.push(node);
    return false;
  });
  const cutting = new Set<string>();
  const cuts = (node: ts.Node) => ID_PART.test(node.getText(root)) || within(node, child =>
    ts.isCallExpression(child) && ts.isIdentifier(child.expression) && cutting.has(child.expression.text));
  // A function that calls a cutting one cuts too, however long the chain is.
  for (let known = -1; known < cutting.size;) {
    known = cutting.size;
    for (const [name, node] of named) if (cuts(node)) cutting.add(name);
  }
  return options.filter(cuts).map(option => option.getText(root));
}

it.each([
  ["written out", "const choice = <option>{v.id.slice(0, 8)}</option>;"],
  ["cut with substring", "const choice = <option>{v.id.substring(0, 8)}</option>;"],
  ["of a foreign id", "const choice = <option>{v.person_id.slice(0, 8)}</option>;"],
  // The form UnitDetailPage.tsx had.
  ["from a helper", `const personName = useCallback((profilePersonId: string) => {
      const p = persons.find(pe => pe.id === profilePersonId);
      return p ? p.name : profilePersonId.slice(0, 8);
    }, [persons]);
    const choice = <option key={op.id} value={op.id}>{personName(op.person_id)}</option>;`],
  ["from a helper of a helper", `function short(id: string) { return id.substr(0, 8); }
    const label = (op: Profile) => names.get(op.id) ?? short(op.id);
    const choice = <option value={op.id} label={label(op)} />;`],
])("sees an id fragment in a choice: %s", (_, source) => {
  expect(idFragmentOptions(source)).toHaveLength(1);
});

it("leaves an id fragment outside the choices and a cut of another value", () => {
  expect(idFragmentOptions(`const short = (id: string) => id.slice(0, 8);
    const row = <tr><td>{short(v.id)}</td><td><option value={v.id}>{v.paid.slice(0, 2)} {v.valid_from.slice(0, 4)}</option></td></tr>;`)).toEqual([]);
});

it("offers no id fragment as a choice", () => {
  const options = pages().flatMap(([path, source]) => idFragmentOptions(source).map(option => `${path}: ${option}`));
  expect(options).toEqual([]);
});
