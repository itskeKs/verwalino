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

const styles = import.meta.glob<string>(["../**/*.css", "!../components/ui/select.css"], {
  query: "?raw", import: "default", eager: true,
});

it("keeps bare select selectors inside the shared stylesheet", () => {
  const violations: string[] = [];
  for (const [path, css] of Object.entries(styles)) {
    postcss.parse(css).walkRules(rule => {
      if (/(?:^|[\s,(>+~|])select(?![\w-])/i.test(rule.selector)) violations.push(path + " | " + rule.selector);
    });
  }
  // Tailwind descendant variants in JSX also generate CSS selectors.
  for (const [path, source] of Object.entries(sources)) {
    if (/\[&[^\]]*[_>+~]select(?![\w-])/.test(source)) violations.push(path);
  }
  expect(violations).toEqual([]);
});
