import ts from "typescript";
import { expect, it } from "vitest";

// A label around a checkbox or radio gets its layout from the one rule of `index.css` (8 px between box and text, both centred, a
// 44 px target). A `flex`, `gap-*` or `items-*` utility on it beats that rule and draws this one choice differently from the rest.
const sources = import.meta.glob<string>(["/src/**/*.tsx", "!/src/**/*.test.tsx"], { eager: true, import: "default", query: "?raw" });
const overrides = /(?<![\w-])!?(?:[\w[\]&>:.-]+:)?!?(?:inline-flex|flex(?!-none\b)(?:-[\w-]+)?|gap-[\w.[\]-]+|items-[\w-]+)(?![\w-])/;

/** Whether this child is a checkbox or a radio, also behind a condition. */
function isChoice(node: ts.Node): boolean {
  if (ts.isJsxExpression(node) || ts.isParenthesizedExpression(node)) return !!node.expression && isChoice(node.expression);
  if (ts.isBinaryExpression(node)) return isChoice(node.right);
  if (ts.isConditionalExpression(node)) return isChoice(node.whenTrue) || isChoice(node.whenFalse);
  if (!ts.isJsxSelfClosingElement(node) || node.tagName.getText() !== "input") return false;
  return node.attributes.properties.some(attribute => ts.isJsxAttribute(attribute) && attribute.name.getText() === "type"
    && /["'](checkbox|radio)["']/.test(attribute.initializer?.getText() ?? ""));
}

function laidOutChoices(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if (ts.isJsxElement(node) && /^(label|Label)$/.test(node.openingElement.tagName.getText()) && node.children.some(isChoice)) {
      const classes = node.openingElement.attributes.properties.filter(ts.isJsxAttribute)
        .find(attribute => attribute.name.getText() === "className")?.initializer?.getText() ?? "";
      const override = overrides.exec(classes);
      if (override) found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1} ${override[0]}`);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("leaves the layout of every choice label to the shared rule", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
  expect(Object.entries(sources).flatMap(([path, source]) => laidOutChoices(path.slice("/src/".length), source))).toEqual([]);
});

it.each([
  "const a = <label className=\"flex gap-2\"><input type=\"checkbox\" /> x</label>;",
  "const a = <label className=\"items-start\"><input type=\"radio\" /> x</label>;",
  "const a = <label className=\"min-h-11 sm:gap-3\">{many && <input type=\"checkbox\" />}x</label>;",
  "const a = <label className={`inline-flex ${x}`}><input type={many ? \"checkbox\" : \"radio\"} /> x</label>;",
])("finds a laid out choice label: %s", source => {
  expect(laidOutChoices("x.tsx", source)).toHaveLength(1);
});

it.each([
  "const a = <label className=\"w-full [overflow-wrap:anywhere]\"><input type=\"checkbox\" /> x</label>;",
  "const a = <label className=\"flex gap-2\"><input type=\"text\" /> x</label>;",
  "const a = <div className=\"flex gap-2\"><label><input type=\"checkbox\" /> x</label></div>;",
  "const a = <label className=\"choice-hang\"><input type=\"checkbox\" /> x</label>;",
])("accepts it: %s", source => {
  expect(laidOutChoices("x.tsx", source)).toEqual([]);
});
