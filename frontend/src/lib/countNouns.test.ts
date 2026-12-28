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

/** The texts a count is written as: `x.length`, `pending_count`, `itemCount`, `count`, also with a `?? 0` behind it, turned into a
 *  string (`String(…)`, `.toLocaleString()`), or held in a constant; then a comparison with 1 may name the constant or what it holds. */
function countedNames(node: ts.Expression, held?: (name: ts.Identifier) => ts.Expression | undefined): string[] {
  if (ts.isParenthesizedExpression(node) || ts.isNonNullExpression(node) || ts.isAsExpression(node)) return countedNames(node.expression, held);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken) return countedNames(node.left, held);
  if (ts.isCallExpression(node)) {
    const callee = node.expression;
    if (ts.isIdentifier(callee) && callee.text === "String" && node.arguments.length === 1) return countedNames(node.arguments[0], held);
    if (ts.isPropertyAccessExpression(callee) && /^to(Locale)?String$/.test(callee.name.text)) return countedNames(callee.expression, held);
    return [];
  }
  const value = ts.isIdentifier(node) ? held?.(node) : undefined;
  const behind = value ? countedNames(value) : [];
  if (behind.length) return [node.getText(), ...behind];
  const name = ts.isPropertyAccessExpression(node) ? node.name.text : ts.isIdentifier(node) ? node.text : "";
  return (ts.isPropertyAccessExpression(node) && name === "length") || /(^|_)count$|Count$/.test(name) ? [node.getText()] : [];
}

/** What the nearest declaration of a name sets it to; undefined for a parameter, an import or a destructured name. */
function declaredValue(name: ts.Identifier): ts.Expression | undefined {
  for (let scope: ts.Node = name.parent; scope; scope = scope.parent) {
    if (ts.isFunctionLike(scope) && scope.parameters.some(parameter => parameter.name.getText() === name.text)) return undefined;
    if (!ts.isBlock(scope) && !ts.isSourceFile(scope)) continue;
    for (const statement of scope.statements) {
      if (!ts.isVariableStatement(statement)) continue;
      const found = statement.declarationList.declarations.find(declaration => declaration.name.getText() === name.text);
      if (found) return found.initializer;
    }
  }
}

/** A JSX text as it is rendered: a line break goes with the spaces around it, the lines are joined by one space. */
const rendered = (text: string) => text.replace(/[ \t]*[\r\n][ \t\r\n]*/g, "\n").replace(/^\n|\n$/g, "").replace(/\n/g, " ").replaceAll("&nbsp;", "\u00a0");

/** The term of `a + b + c` that stands right before what follows: `c`. */
const lastTerm = (node: ts.Expression): ts.Expression =>
  ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken ? lastTerm(node.right) : node;

function unnumberedCounts(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith(".ts") ? ts.ScriptKind.TS : ts.ScriptKind.TSX);
  // Behind `count === 1 ? … : …`, `count > 1 && …` or `if (count !== 1)` the sentence is written for that number.
  function compared(node: ts.Node, names: string[]) {
    const counted = names.map(name => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
    const againstOne = new RegExp(`(?<![\\w$])(?:${counted})\\s*(===|!==|==|!=|>=?|<=?)\\s*[12]\\b`);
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
    const names = countedNames(expression, declaredValue);
    const word = names.length ? noun.exec(following)?.[1] : undefined;
    if (word && !noSingular.has(word) && !atLeastTwo.has(`${file} ${word}`) && !compared(expression, names)) {
      found.push(`${file}:${tree.getLineAndCharacterOfPosition(expression.getStart()).line + 1} ${word}`);
    }
  }
  (function visit(node: ts.Node) {
    if (ts.isTemplateExpression(node)) node.templateSpans.forEach(span => check(span.expression, span.literal.text));
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken && ts.isStringLiteralLike(node.right)) {
      check(lastTerm(node.left), node.right.text);
    }
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
      node.children.forEach((child, position) => {
        // The count may stand in an element of its own (`<strong>`), and the noun behind a `{" "}`.
        const own = ts.isJsxElement(child) && child.children.length === 1 ? child.children[0] : child;
        if (!ts.isJsxExpression(own) || !own.expression) return;
        let following = "";
        for (const next of node.children.slice(position + 1)) {
          if (ts.isJsxText(next)) following += rendered(next.text);
          else if (ts.isJsxExpression(next) && next.expression && ts.isStringLiteralLike(next.expression)) following += next.expression.text;
          else break;
        }
        check(own.expression, following);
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
  "const a = <p>{rows.length}{\" \"}Zahlungen</p>;",
  "const a = <p>{rows.length}{\" \"}\n    Zahlungen</p>;",
  "const a = <p>{rows.length}&nbsp;Zahlungen</p>;",
  "const a = <p><strong>{rows.length}</strong> Zahlungen</p>;",
  "function f() { const n = rows.length; return <p>{n} Zahlungen</p>; }",
  "const a = <p>{String(rows.length)} Zahlungen</p>;",
  "const a = <p>{rows.length.toLocaleString(\"de-DE\")} Zahlungen</p>;",
  "const a = \"Import: \" + rows.length + \" Zahlungen\";",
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
  "function f() { const n = rows.length; return rows.length === 1 ? <p>1 Zahlung</p> : <p>{n} Zahlungen</p>; }",
  "const n = rows.length; function f(n: string) { return <p>{n} Seiten</p>; }",
  "const a = documents.length === 1 ? \"Ein Brief\" : documents.length + \" Briefe\";",
  "const a = <p>{rows.length}\n    <span>Zahlungen</span></p>;",
])("accepts a counted or compared sentence: %s", source => {
  expect(unnumberedCounts("x.tsx", source)).toEqual([]);
});
