import ts from "typescript";
import { expect, it } from "vitest";

// A caught error reaches the screen only through `errorMessage(error)` or `refusalMessage(error, …)` (`api/client.ts`: a lost
// connection becomes the German unreachable hint) or, where the code first narrowed it to an `ApiError`, as the server's own German
// refusal. `error.message`, `String(error)`, `${error}`, `error.toString()` and the status line „HTTP 500: …“ show the browser's text
// ("Failed to fetch", "Load failed") or a code a user cannot act on. A local helper a caught value is handed to is read too.
const sources = import.meta.glob<string>(["/src/**/*.{ts,tsx}", "!/src/**/*.test.{ts,tsx}", "!/src/api/client.ts"], { eager: true, import: "default", query: "?raw" });

type Body = ts.FunctionLikeDeclaration;

const unwrap = (node: ts.Expression): ts.Expression =>
  ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node)
    ? unwrap(node.expression) : node;

function rawErrorText(file: string, source: string) {
  const found = new Set<number>();
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith(".ts") ? ts.ScriptKind.TS : ts.ScriptKind.TSX);
  const report = (node: ts.Node) => found.add(tree.getLineAndCharacterOfPosition(node.getStart()).line + 1);
  // The helpers of this file by name, and the names under which `api/client.ts` hands in its two safe ones.
  const helpers = new Map<string, Body>();
  const safe = new Set<string>();
  (function collect(node: ts.Node) {
    if (ts.isImportDeclaration(node) && /(^|\/)api\/client$|^\.\/client$/.test((node.moduleSpecifier as ts.StringLiteral).text)
      && node.importClause?.namedBindings && ts.isNamedImports(node.importClause.namedBindings)) {
      for (const item of node.importClause.namedBindings.elements) {
        if (["errorMessage", "refusalMessage"].includes((item.propertyName ?? item.name).text)) safe.add(item.name.text);
      }
    }
    if (ts.isFunctionDeclaration(node) && node.name) helpers.set(node.name.text, node);
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      // Also `const text = useCallback((error) => …, [])`.
      const value = ts.isCallExpression(node.initializer) ? node.initializer.arguments[0] : node.initializer;
      if (value && (ts.isArrowFunction(value) || ts.isFunctionExpression(value))) helpers.set(node.name.text, value);
    }
    ts.forEachChild(node, collect);
  })(tree);

  const read = new Set<string>();
  function follow(helper: Body | undefined, position: number) {
    const parameter = helper?.parameters[position]?.name;
    if (!helper?.body || !parameter || !ts.isIdentifier(parameter) || read.has(`${helper.pos}:${position}`)) return;
    read.add(`${helper.pos}:${position}`);
    scan(parameter.text, helper.body);
  }

  function scan(name: string, scope: ts.Node) {
    const isName = (node: ts.Expression) => { const inner = unwrap(node); return ts.isIdentifier(inner) && inner.text === name; };
    const narrows = (condition: ts.Node) => new RegExp(`\\b${name} instanceof ApiError\\b`).test(condition.getText());
    // `name instanceof ApiError ? name.message : …`, `if (name instanceof ApiError && …) name.message`, `name instanceof ApiError && …`,
    // and the lines after `if (!(name instanceof ApiError)) return …`.
    function narrowed(node: ts.Node) {
      for (let child = node, parent = node.parent; parent && child !== scope; child = parent, parent = parent.parent) {
        if (ts.isConditionalExpression(parent) && child === parent.whenTrue && narrows(parent.condition)) return true;
        if (ts.isIfStatement(parent) && child === parent.thenStatement && narrows(parent.expression)) return true;
        if (ts.isBinaryExpression(parent) && parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
          && child === parent.right && narrows(parent.left)) return true;
        if (ts.isBlock(parent) && parent.statements.slice(0, parent.statements.indexOf(child as ts.Statement)).some(statement =>
          ts.isIfStatement(statement) && statement.expression.getText() === `!(${name} instanceof ApiError)`
          && /\b(return|throw)\b/.test(statement.thenStatement.getText()))) return true;
      }
      return false;
    }
    (function visit(node: ts.Node) {
      // A nested function that takes the name again is another value.
      if (node !== scope && ts.isFunctionLike(node) && node.parameters.some(parameter => parameter.name.getText() === name)) return;
      if (ts.isPropertyAccessExpression(node) && isName(node.expression) && ["message", "stack"].includes(node.name.text) && !narrowed(node)) report(node);
      if (ts.isTemplateSpan(node) && isName(node.expression) && !narrowed(node)) report(node);
      if (ts.isJsxExpression(node) && node.expression && isName(node.expression) && !ts.isJsxAttribute(node.parent) && !narrowed(node)) report(node);
      if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken
        && [[node.left, node.right], [node.right, node.left]].some(([text, value]) => ts.isStringLiteralLike(text) && isName(value))) report(node);
      if (ts.isCallExpression(node)) {
        const callee = node.expression;
        if (ts.isPropertyAccessExpression(callee) && callee.name.text === "toString" && isName(callee.expression) && !narrowed(node)) report(node);
        if (ts.isIdentifier(callee)) {
          node.arguments.forEach((argument, position) => {
            if (!isName(argument) || safe.has(callee.text)) return;
            if (callee.text === "String" || (/^set[A-Z]\w*$/.test(callee.text) && !helpers.has(callee.text))) {
              if (!narrowed(node)) report(node);
            } else follow(helpers.get(callee.text), position);
          });
        }
      }
      ts.forEachChild(node, visit);
    })(scope);
  }

  function handler(node: ts.Expression | undefined) {
    if (!node) return;
    if (ts.isIdentifier(node)) return follow(helpers.get(node.text), 0);
    if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) follow(node, 0);
  }

  (function visit(node: ts.Node) {
    // `catch (name) { … }`, `.catch(handler)` and the second handler of `.then(done, handler)`.
    if (ts.isCatchClause(node) && node.variableDeclaration && ts.isIdentifier(node.variableDeclaration.name)) scan(node.variableDeclaration.name.text, node.block);
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      if (node.expression.name.text === "catch") handler(node.arguments[0]);
      if (node.expression.name.text === "then") handler(node.arguments[1]);
    }
    if (ts.isTemplateExpression(node) && /\bHTTP $/.test(node.head.text)) report(node);
    ts.forEachChild(node, visit);
  })(tree);
  return [...found].sort((a, b) => a - b).map(line => `${file}:${line}`);
}

it("shows no caught error text raw", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
  expect(Object.entries(sources).flatMap(([path, source]) => rawErrorText(path.slice("/src/".length), source))).toEqual([]);
});

const imports = 'import { ApiError, errorMessage, refusalMessage } from "../api/client";\n';
const catches = (body: string) => rawErrorText("x.tsx", `${imports}async function f() { try { await g(); } catch (e) { ${body} } }`);

it.each([
  "setError(e instanceof Error ? e.message : 'x');",
  "setError(String(e));",
  "setError((e as Error).message);",
  "setError(`Fehler: ${e}`);",
  "setError('Fehler: ' + e);",
  "setError(e.toString());",
  "setError(e);",
  "setFailure(e as Error);",
  "setError(e instanceof ApiError ? `HTTP ${e.status}: ${e.message}` : refusalMessage(e, 'x'));",
  "setError(e instanceof ApiError ? 'x' : e.message);",
  "const text = (value: unknown) => value instanceof Error ? value.message : 'x'; setError(text(e));",
])("finds raw error text: %s", body => {
  expect(catches(body)).toEqual(["x.tsx:2"]);
});

it("finds it in a catch callback, a rejection handler, a named helper, a helper with the safe name and the markup", () => {
  expect(rawErrorText("x.tsx", "g().catch(caught => setError(caught.message));")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "g().catch(function (caught) { setError(caught.message); });")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "g().then(done, caught => setError(String(caught)));")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "const text = (error: unknown) => String(error);\ng().catch(text);")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "function errorMessage(error: unknown) { return (error as Error).message; }\ng().catch(e => setError(errorMessage(e)));")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "async function f() { try { await g(); } catch (e) { setView(<p>{e}</p>); } }")).toEqual(["x.tsx:1"]);
});

it.each([
  "setError(errorMessage(e));",
  "setError(refusalMessage(e, 'x'));",
  "setError(e instanceof ApiError ? e.message : 'x');",
  "if (e instanceof ApiError && e.code === 'X') setError(e.message);",
  "if (!(e instanceof ApiError)) return; setError(e.message);",
  "setError(e instanceof ApiError && e.message);",
  "const text = (value: unknown) => errorMessage(value); setError(text(e));",
  "if (e instanceof DOMException && e.name === 'AbortError') return; setError(errorMessage(e));",
  "setError(errorMessage(e)); setItems(items.map(e => e.message));",
])("accepts the safe way: %s", body => {
  expect(catches(body)).toEqual([]);
});

it("leaves a message that is no caught value alone", () => {
  expect(rawErrorText("x.tsx", `${imports}const a = answer.message; try { g(); } catch (e) { setError(errorMessage(e)); }`)).toEqual([]);
});
