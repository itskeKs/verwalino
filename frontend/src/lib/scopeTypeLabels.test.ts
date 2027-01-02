import ts from "typescript";
import { expect, it } from "vitest";

// `scope_type`, `mandate_type` and `management_type` hold wire codes („WEG“, „MIET“, „SEV“). What a user reads of them comes from
// `managementLabel()` (`lib/domainLabels.ts`) or from a label record they are looked up in, never from the member itself.
const sources = import.meta.glob<string>(["/src/**/*.tsx", "!/src/**/*.test.tsx"], { eager: true, import: "default", query: "?raw" });
const members = new Set(["scope_type", "mandate_type", "management_type"]);
const textAttributes = new Set(["title", "aria-label", "label", "alt", "placeholder"]);

/** Whether the value of this member ends up on screen: walks outwards through what keeps the value the text it is. */
function shown(member: ts.Node): boolean {
  let template = false;
  for (let child = member, parent = member.parent; parent; child = parent, parent = parent.parent) {
    if (ts.isParenthesizedExpression(parent) || ts.isAsExpression(parent) || ts.isNonNullExpression(parent) || ts.isTemplateSpan(parent)) continue;
    // A template that starts like a path is an address, not a sentence.
    if (ts.isTemplateExpression(parent)) { if (parent.head.text.startsWith("/")) return false; template = true; continue; }
    if (ts.isConditionalExpression(parent)) { if (child === parent.condition) return false; continue; }
    if (ts.isBinaryExpression(parent)) {
      const operator = parent.operatorToken.kind;
      if (operator === ts.SyntaxKind.QuestionQuestionToken || operator === ts.SyntaxKind.BarBarToken || operator === ts.SyntaxKind.PlusToken) continue;
      if (operator === ts.SyntaxKind.AmpersandAmpersandToken && child === parent.right) continue;
      return false;
    }
    // `member.toLowerCase()` is still the code.
    if (ts.isPropertyAccessExpression(parent) && ts.isCallExpression(parent.parent) && parent.parent.expression === parent) continue;
    if (ts.isCallExpression(parent) && child === parent.expression) continue;
    if (ts.isJsxExpression(parent)) {
      const holder = parent.parent;
      if (ts.isJsxElement(holder) || ts.isJsxFragment(holder)) return true;
      return ts.isJsxAttribute(holder) && textAttributes.has(holder.name.getText());
    }
    // `display={item => …}`: what a choice shows.
    if (ts.isArrowFunction(parent) && child === parent.body && ts.isJsxExpression(parent.parent) && ts.isJsxAttribute(parent.parent.parent)) {
      return /^(display|render)/.test(parent.parent.parent.name.getText());
    }
    return template;
  }
  return false;
}

function rawTypes(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if (ts.isPropertyAccessExpression(node) && members.has(node.name.text) && shown(node)) {
      found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("shows no wire code of a management type", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
  expect(Object.entries(sources).flatMap(([path, source]) => rawTypes(path.slice("/src/".length), source))).toEqual([]);
});

it.each([
  "const a = <td>{item.management_type}</td>;",
  "const a = <td>{item.scope_type ?? \"—\"}</td>;",
  "const a = <p title={mandate.mandate_type}>x</p>;",
  "const a = <p>{`Art: ${mandate.mandate_type}`}</p>;",
  "const a = <p>{property.management_type.toLowerCase()}</p>;",
  "const a = <Choice display={item => `${item.label} · ${item.scope_type}`} />;",
  "const a = <Choice display={item => item.scope_type} />;",
  "const text = `Objekt (${property.management_type})`;",
])("finds a raw code: %s", source => {
  expect(rawTypes("x.tsx", source)).toEqual(["x.tsx:1"]);
});

it.each([
  "const a = <td>{managementLabel(item.management_type)}</td>;",
  "const a = <td>{MANDATE_TYPE_LABELS[mandate.mandate_type]}</td>;",
  "const a = <>{item.scope_type === \"WEG\" && <p>WEG</p>}</>;",
  "const a = <p>{item.scope_type === \"WEG\" ? \"Gemeinschaft\" : \"Objekt\"}</p>;",
  "const a = <span className={`badge badge--${item.management_type.toLowerCase()}`}>x</span>;",
  "const a = <Select value={form.mandate_type} />;",
  "const a = <Choice display={item => `${item.label} · ${managementLabel(item.scope_type)}`} />;",
  "const url = `/api/scopes?type=${item.scope_type}`;",
  "const body = { scope_type: item.scope_type };",
])("accepts a labelled or unseen code: %s", source => {
  expect(rawTypes("x.tsx", source)).toEqual([]);
});
