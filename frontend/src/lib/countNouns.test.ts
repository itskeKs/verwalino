import ts from "typescript";
import { expect, it } from "vitest";

// A count before a noun reads wrong at one („1 Umsätze“, „1 gesperrte Altbestände“): the sentence goes through `countOf()`
// (`lib/format.ts`), or is written for one and for many apart behind a comparison with 1.
const sources = import.meta.glob<string>(["/src/**/*.{ts,tsx}", "!/src/**/*.test.{ts,tsx}"], { eager: true, import: "default", query: "?raw" });

// A noun, with the adjectives before it. „Teilkosten“ has no singular.
const noun = /^[ \u00a0]+(?:\p{Ll}+en? )*(\p{Lu}[\p{L}-]+)/u;
const noSingular = new Set(["Teilkosten"]);
// Counts that are two or more by construction: conflicting readings of one rule (backend `declarations/pipeline.py`).
const atLeastTwo = new Set(["lib/candidateDisplay.ts Fassungen"]);

/** The text of a count: `x.length`, `pending_count`, `itemCount`, `count`, also with a `?? 0` behind it. */
function countedName(node: ts.Expression): string | undefined {
  if (ts.isParenthesizedExpression(node) || ts.isNonNullExpression(node) || ts.isAsExpression(node)) return countedName(node.expression);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken) return countedName(node.left);
  const name = ts.isPropertyAccessExpression(node) ? node.name.text : ts.isIdentifier(node) ? node.text : "";
  return (ts.isPropertyAccessExpression(node) && name === "length") || /(^|_)count$|Count$/.test(name) ? node.getText() : undefined;
}

function unnumberedCounts(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith(".ts") ? ts.ScriptKind.TS : ts.ScriptKind.TSX);
  // Behind `count === 1 ? … : …`, `count > 1 && …` or `if (count !== 1)` the sentence is written for that number.
  function compared(node: ts.Node, name: string) {
    const againstOne = new RegExp(`${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*(===|!==|==|!=|>=?|<=?)\\s*[12]\\b`);
    for (let child = node, parent = node.parent; parent; child = parent, parent = parent.parent) {
      const condition = ts.isConditionalExpression(parent) && child !== parent.condition ? parent.condition
        : ts.isIfStatement(parent) && child !== parent.expression ? parent.expression
          : ts.isBinaryExpression(parent) && parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && child === parent.right ? parent.left
            : undefined;
      if (condition && againstOne.test(condition.getText())) return true;
    }
    return false;
  }
  function check(expression: ts.Expression, following: string) {
    const name = countedName(expression);
    const word = name && noun.exec(following)?.[1];
    if (name && word && !noSingular.has(word) && !atLeastTwo.has(`${file} ${word}`) && !compared(expression, name)) {
      found.push(`${file}:${tree.getLineAndCharacterOfPosition(expression.getStart()).line + 1} ${word}`);
    }
  }
  (function visit(node: ts.Node) {
    if (ts.isTemplateExpression(node)) node.templateSpans.forEach(span => check(span.expression, span.literal.text));
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
      node.children.forEach((child, position) => {
        const next = node.children[position + 1];
        if (ts.isJsxExpression(child) && child.expression && next && ts.isJsxText(next)) check(child.expression, next.text);
      });
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("counts every noun in the right number", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
  expect(Object.entries(sources).flatMap(([path, source]) => unnumberedCounts(path.slice("/src/".length), source))).toEqual([]);
});

it.each([
  "const a = <p>{rows.length} Einträge</p>;",
  "const a = <p>{snapshot.item_count} Einträge · geprüft</p>;",
  "const a = <p>{state.retained_count} gesperrte Altbestände</p>;",
  "const a = <p>{teamCount ?? 0} Teams</p>;",
  "const a = `Import: ${count} Datensätze verarbeitet.`;",
  "const a = <p>{rows.length > 0 && `${rows.length} Zahlungen`}</p>;",
])("finds a count before its noun: %s", source => {
  expect(unnumberedCounts("x.tsx", source)).toHaveLength(1);
});

it.each([
  "const a = <p>{countOf(rows.length, \"Eintrag\", \"Einträge\")}</p>;",
  "const a = rows.length === 1 ? \"1 Zahlung\" : `${rows.length} Zahlungen`;",
  "const a = <p>{rows.length > 1 && `${rows.length} Dateien ausgewählt`}</p>;",
  "function f(count: number) { if (count !== 1) return `${count} Fristen`; return \"Eine Frist\"; }",
  "const a = <p>{rows.length} von {total} geprüft</p>;",
  "const a = <p>{preview.cost_count} Teilkosten</p>;",
  "const a = <p>{item.page} Seiten</p>;",
])("accepts a counted or compared sentence: %s", source => {
  expect(unnumberedCounts("x.tsx", source)).toEqual([]);
});
