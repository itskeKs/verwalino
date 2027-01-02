import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../lib/dateCallSites.test.ts"], {
  query: "?raw", import: "default", eager: true,
});
const styles = import.meta.glob<string>("../**/*.css", {
  query: "?raw", import: "default", eager: true,
});

const selector = /\[\s*type\s*=\s*['"]?date(?:time-local)?['"]?\s*\]|::-webkit-(?:calendar-picker-indicator|datetime-edit)/gi;
const computed = ["../components/ui/input.tsx"];

function count(path: string, source: string) {
  const root = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true, path.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  let places = 0;
  function check(value: ts.Expression | undefined, input: boolean) {
    if (value && ts.isStringLiteralLike(value)) {
      if (/^(date|datetime-local)$/.test(value.text)) places++;
    } else if (input && !computed.includes(path)) places++;
  }
  function visit(node: ts.Node) {
    if (ts.isStringLiteralLike(node) || ts.isTemplateLiteralToken(node)) places += node.text.match(selector)?.length ?? 0;
    if (ts.isJsxAttribute(node) && node.name.getText(root) === "type") {
      const tag = node.parent.parent;
      const input = (ts.isJsxOpeningElement(tag) || ts.isJsxSelfClosingElement(tag)) && /^(input|Input)$/.test(tag.tagName.getText(root));
      const value = node.initializer;
      check(value && ts.isJsxExpression(value) ? value.expression : value, input);
    }
    // Covers field configurations and createElement / JSX runtime props alike.
    if (ts.isPropertyAssignment(node) && node.name.getText(root).replace(/['"]/g, "") === "type") check(node.initializer, false);
    if (path.includes(".test.") && ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
        && node.expression.name.text === "toHaveValue" && node.arguments[0] && ts.isStringLiteralLike(node.arguments[0])
        && /^\d{4}-\d\d-\d\d(?:T|$)/.test(node.arguments[0].text)) places++;
    ts.forEachChild(node, visit);
  }
  visit(root);
  return places;
}

it("detects date fields, computed inputs, factories, configs and ISO assertions", () => {
  expect(count("new.test.tsx", `
    <Input type="date"/>; <Field type={'datetime-local'}/>; <input type={kind}/>;
    React.createElement("input", {type:"date"}); const config = {"type":"date"};
    expect(field).toHaveValue("2027-03-05");
  `)).toBe(6);
  expect("[&_input[type=date]] ::-webkit-datetime-edit-fields-wrapper".match(selector)).toHaveLength(2);
});

it("detects unquoted, quoted and escaped native date locators", () => {
  expect(count("new.test.tsx", String.raw`
    page.locator("input[type=date]");
    page.locator('input[type="datetime-local"]');
    document.querySelector("input[type=\"datetime-local\"]");
  `)).toBe(3);
});

it("limits computed input types to the shared input renderer", () => {
  const paths: string[] = [];
  for (const [path, source] of Object.entries(sources)) {
    if (!computed.includes(path)) continue;
    const computedCount = count("unknown.tsx", source) - count(path, source);
    for (let i = 0; i < computedCount; i++) paths.push(path);
  }
  expect(paths.sort()).toEqual([...computed].sort());
});

it("keeps new native dates and ISO display assertions out of callers", () => {
  const found: Record<string, number> = {};
  for (const [path, source] of Object.entries(sources)) {
    const places = path === "../components/ui/date-field.tsx" ? 0 : count(path, source);
    if (places) found[path] = places;
  }
  expect(found).toEqual({});
});

it("keeps native picker rules out of stylesheets", () => {
  for (const css of Object.values(styles)) {
    postcss.parse(css).walkRules(rule => { expect(rule.selector).not.toMatch(selector); });
  }
});
