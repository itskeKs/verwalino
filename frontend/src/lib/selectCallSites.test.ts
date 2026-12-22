import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}", "!../components/ui/select.tsx"], {
  query: "?raw", import: "default", eager: true,
});

function countNativeSelects(source: string) {
  const root = ts.createSourceFile("source.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  let count = 0;
  function visit(node: ts.Node) {
    if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && node.tagName.getText(root) === "select") count++;
    if (ts.isCallExpression(node)) {
      const callee = node.expression;
      const name = ts.isPropertyAccessExpression(callee) ? callee.name.text : ts.isIdentifier(callee) ? callee.text : "";
      const tag = node.arguments[0];
      if (/^(?:createElement|_?jsx(?:s|DEV)?)$/.test(name) && tag && ts.isStringLiteralLike(tag) && tag.text === "select") count++;
    }
    ts.forEachChild(node, visit);
  }
  visit(root);
  return count;
}

it("counts native selects created by JSX and element factory calls", () => {
  expect(countNativeSelects(`
    <select />; React.createElement("select"); createElement('select');
    jsx("select", {}); _jsxs('select', {}); runtime.jsxDEV("select", {});
  `)).toBe(6);
});

it("keeps native selects inside the shared component", () => {
  const occurrences = Object.fromEntries(Object.entries(sources)
    .map(([path, source]) => [path, countNativeSelects(source)])
    .filter(([, count]) => count));
  expect(occurrences).toEqual({});
});

const styles = import.meta.glob<string>("../**/*.css", {
  query: "?raw", import: "default", eager: true,
});

function bareSelect(selector: string) {
  return /(?:^|[\s,(>+~|])select(?![\w-])/i.test(selector);
}

function tailwindSelect(source: string) {
  return /has-\[select(?![\w-])|\[&[^\]]*[_>+~, (|]select(?![\w-])/.test(source);
}

function forbiddenSelect(path: string, selector: string) {
  return bareSelect(selector) && !(path === "../components/ui/select.css" && selector === ".ui-select > select");
}

it.each([
  ["select", true],
  [".field > select[disabled]", true],
  [":is(input,select)", true],
  [":where(select, textarea)", true],
  [".select-small", false],
  ["[role=select]", false],
  [".ui-select-carrier", false],
] as const)("recognizes a native select selector in %s", (selector, forbidden) => {
  expect(bareSelect(selector)).toBe(forbidden);
});

it.each([
  ["has-[select]:w-full", true],
  ["group-has-[select:disabled]:hidden", true],
  ["[&_select]:w-full", true],
  ["[&>select]:w-full", true],
  ["[&_:is(input,select)]:w-full", true],
  ["[&:where(select,input)]:w-full", true],
  ["[&_select[disabled]]:opacity-50", true],
  ["[&_.ui-select-carrier]:w-full", false],
  ["[&_[role=select]]:w-full", false],
  ["[&_.select-small]:w-full", false],
] as const)("recognizes a native select Tailwind selector in %s", (selector, forbidden) => {
  expect(tailwindSelect(selector)).toBe(forbidden);
});

it("limits the shared stylesheet exemption to the sizing carrier", () => {
  expect(forbiddenSelect("../components/ui/select.css", ".ui-select > select")).toBe(false);
  expect(forbiddenSelect("../components/ui/select.css", "select")).toBe(true);
  expect(forbiddenSelect("../components/ui/select.css", ".another-component select")).toBe(true);
});

it("keeps bare select selectors inside the shared carrier rule", () => {
  const violations: string[] = [];
  for (const [path, css] of Object.entries(styles)) {
    postcss.parse(css).walkRules(rule => {
      if (forbiddenSelect(path, rule.selector)) violations.push(path + " | " + rule.selector);
    });
  }
  // Tailwind descendant variants in JSX also generate CSS selectors.
  for (const [path, source] of Object.entries(sources)) {
    if (tailwindSelect(source)) violations.push(path);
  }
  expect(violations).toEqual([]);
});
