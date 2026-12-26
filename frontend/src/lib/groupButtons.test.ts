import ts from "typescript";
import { expect, it } from "vitest";

// The files of the settings, access and sign-in group (#1519). A classless `<button>` takes the outline look only by an element
// rule; in these files a button is a kit `Button` or carries its class (`btn`, `link-button`), so the look is named where it is used.
// The same list guards the error text: what a caught error says on screen comes from `errorMessage`, never from the browser's own text.
const files = [
  "pages/SettingsPage", "pages/OrganizationAiSettingsSection", "pages/LegalAssentsSection", "components/OrganizationDataCard",
  "components/OrganizationDeletion", "components/OrganizationDeletionBanner", "components/ImportCapacityNotice", "components/RuntimeBudgetPanel",
  "components/PasswordRecoveryCard", "pages/UsersPage", "pages/PermissionsPage", "pages/AccountingScopesPage", "pages/AccessPreparationPage",
  "pages/SourceAdmissionReviewsPage", "pages/MandateQuarantinePage", "pages/DunningQuarantinePage", "components/ScopeControl",
  "components/AccessDispositionPanel", "components/AccessCoveragePanel", "components/AccessGrantProposalPanel", "components/ScopePaymentReconciliation",
  "pages/PersonDataDomainsPage", "pages/PropertyDataDomainsPage", "pages/SourceClassificationsPage", "pages/VisualDisclosuresPage",
  "components/SourceSecurityPanel", "components/SourceSecurityNotice", "components/VisualDisclosureList", "pages/LoginPage", "pages/SignupPage",
  "pages/SetupPage", "pages/PasswordResetRequestPage", "pages/PasswordResetPage", "pages/InvitationAcceptPage", "pages/SecondFactorEnrolmentPage",
  "components/SecondFactorEnrolment", "components/PublicAuthLayout", "components/Topbar",
];
const sources = import.meta.glob<string>("../{pages,components}/*.tsx", { eager: true, import: "default", query: "?raw" });

function classlessButtons(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === "button") {
      const named = node.attributes.properties.some(attribute => ts.isJsxSpreadAttribute(attribute)
        || ["className", "class"].includes(attribute.name.getText()));
      if (!named) found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("keeps every file of the group on kit buttons or buttons that name their class", () => {
  expect(files.filter(file => sources[`../${file}.tsx`] === undefined)).toEqual([]);
  expect(files.flatMap(file => classlessButtons(file, sources[`../${file}.tsx`]))).toEqual([]);
});

it("finds a classless button, also in a multi-line tag", () => {
  expect(classlessButtons("x.tsx", "const a = <div>\n  <button\n    type=\"button\"\n    onClick={() => 1}>x</button></div>;")).toEqual(["x.tsx:2"]);
  expect(classlessButtons("x.tsx", "const a = <button className=\"btn\" onClick={() => 1}>x</button>;")).toEqual([]);
});

// A caught error reaches the screen only as `errorMessage(error)` (a lost connection becomes the German unreachable hint) or, where
// the code first narrowed it to an `ApiError`, as the server's own German refusal. `error.message`, `String(error)`, `${error}` and
// `error.toString()` of anything else show the browser's text ("Failed to fetch", "Load failed").
function rawErrorText(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const narrowsToApiError = (condition: ts.Node, name: string) => new RegExp(`\\b${name} instanceof ApiError\\b`).test(condition.getText());
  // `name instanceof ApiError ? name.message : …`, `if (name instanceof ApiError && …) name.message` and `name instanceof ApiError && name.message`.
  function narrowed(node: ts.Node, name: string) {
    for (let child = node, parent = node.parent; parent; child = parent, parent = parent.parent) {
      if (ts.isConditionalExpression(parent) && child === parent.whenTrue && narrowsToApiError(parent.condition, name)) return true;
      if (ts.isIfStatement(parent) && child === parent.thenStatement && narrowsToApiError(parent.expression, name)) return true;
      if (ts.isBinaryExpression(parent) && parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
        && child === parent.right && narrowsToApiError(parent.left, name)) return true;
    }
    return false;
  }
  function scan(name: string, scope: ts.Node) {
    (function visit(node: ts.Node) {
      const isName = (candidate: ts.Node) => ts.isIdentifier(candidate) && candidate.text === name;
      const raw = (ts.isPropertyAccessExpression(node) && isName(node.expression) && ["message", "stack"].includes(node.name.text) && !narrowed(node, name))
        || (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "String" && node.arguments.length === 1 && isName(node.arguments[0]))
        || (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && node.expression.name.text === "toString" && isName(node.expression.expression))
        || (ts.isTemplateSpan(node) && isName(node.expression));
      if (raw) found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
      ts.forEachChild(node, visit);
    })(scope);
  }
  (function visit(node: ts.Node) {
    // `catch (name) { … }`
    if (ts.isCatchClause(node) && node.variableDeclaration && ts.isIdentifier(node.variableDeclaration.name)) scan(node.variableDeclaration.name.text, node.block);
    // `.catch(name => …)` and `.catch(function (name) { … })`
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && node.expression.name.text === "catch") {
      const [handler] = node.arguments;
      const parameter = handler && (ts.isArrowFunction(handler) || ts.isFunctionExpression(handler)) ? handler.parameters[0]?.name : undefined;
      if (parameter && ts.isIdentifier(parameter)) scan(parameter.text, (handler as ts.ArrowFunction | ts.FunctionExpression).body);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return [...new Set(found)];
}

it("shows no caught error text raw in any file of the group", () => {
  expect(files.flatMap(file => rawErrorText(file, sources[`../${file}.tsx`]))).toEqual([]);
});

it("finds raw error text in a catch clause and a catch callback, and leaves a narrowed ApiError alone", () => {
  const catches = (body: string) => rawErrorText("x.tsx", `async function f() { try { await g(); } catch (e) { ${body} } }`);
  expect(catches("setError(e instanceof Error ? e.message : 'x');")).toEqual(["x.tsx:1"]);
  expect(catches("setError(String(e));")).toEqual(["x.tsx:1"]);
  expect(catches("setError(`Fehler: ${e}`);")).toEqual(["x.tsx:1"]);
  expect(catches("setError(e.toString());")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "g().catch(caught => setError(caught.message));")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "g().catch(function (caught) { setError(caught.message); });")).toEqual(["x.tsx:1"]);
  expect(catches("setError(errorMessage(e));")).toEqual([]);
  expect(catches("setError(e instanceof ApiError ? e.message : 'x');")).toEqual([]);
  expect(catches("if (e instanceof ApiError && e.code === 'X') setError(e.message);")).toEqual([]);
  expect(catches("setError(e instanceof ApiError && e.message);")).toEqual([]);
  expect(catches("setError(e instanceof ApiError ? 'x' : e.message);")).toEqual(["x.tsx:1"]);
  expect(rawErrorText("x.tsx", "const a = answer.message; try { g(); } catch (e) { setError(errorMessage(e)); }")).toEqual([]);
});
