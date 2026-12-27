// @vitest-environment node
import { readdirSync } from "node:fs";
import { relative, resolve } from "node:path";
import ts from "typescript";
import { expect, it } from "vitest";

// Free text on the inbox pages (#1543): a scope, a property, a document number, a reason or a quotation may be 95 or more characters
// without a space. It is shown through `BreakableText`, or in a button that carries `btn--data` (DESIGN.md „Spacing, radius, elevation“). The type checker
// finds every text a page shows that is a plain `string`; what is fixed vocabulary is named below, everything else fails.
const src = resolve(__dirname, "..");
const files = [
  ...readdirSync(resolve(src, "components/intake")).filter(name => name.endsWith("Panel.tsx") || /^[A-Z]\w+\.tsx$/.test(name) && !name.includes(".test."))
    .map(name => resolve(src, "components/intake", name)),
  ...["InboxPage", "IntakeBatchPage", "IntakeSourcePage"].map(name => resolve(src, `pages/${name}.tsx`)),
];

// Functions whose answer is a format or a word of the product. A lookup in a table of labels (`labels[key]`) needs no entry.
const vocabulary = new Set(["formatDate", "formatDateTime", "formatMoney", "formatDecimal", "formatFileSize", "formatUploadLimit", "managementLabel", "distributionLabel", "apportionabilityLabel",
  "verdictLabel", "processingLabel", "fileTypeLabel", "range", "explain", "mappingNote", "confirmation"]);
const fixed = new Set([
  "error", "message", "title", "field.label", "draft.origin",
  "label", "label(pair.left_logical_id)", "label(pair.right_logical_id)", // the caption of a field, „Beleg 1“
  "value.property.zip_code", // five digits
  "value", // an amount on one line (`money ? value`), every other value goes through `BreakableText`
  "review", // the element with the review of a file
  "field.xml_path", // in a `code` with `break-all`
  "draft.candidate.evidence.field_disagreements.map(key => labels[key] ?? key).join(', ')", // the names of the fields
  "state.current.logical_document_ids.map(id => documents.find(item => item.id === id)).filter((item): item is LogicalDocument => !!item).map(range).join(' · ')", // page ranges
]);

const isString = (type: ts.Type): boolean => type.isUnion() ? type.types.some(isString) : !!(type.flags & ts.TypeFlags.String);

/** The parts of an expression that end up as its text. */
function parts(node: ts.Expression): ts.Expression[] {
  if (ts.isParenthesizedExpression(node)) return parts(node.expression);
  if (ts.isConditionalExpression(node)) return [...parts(node.whenTrue), ...parts(node.whenFalse)];
  if (ts.isTemplateExpression(node)) return node.templateSpans.flatMap(span => parts(span.expression));
  if (ts.isBinaryExpression(node)) {
    const operator = node.operatorToken.kind;
    if (operator === ts.SyntaxKind.AmpersandAmpersandToken) return parts(node.right);
    if ([ts.SyntaxKind.PlusToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken].includes(operator)) return [...parts(node.left), ...parts(node.right)];
  }
  return ts.isStringLiteralLike(node) ? [] : [node];
}

/** The raw strings among the children of the elements of a file, and how many texts go through `BreakableText`. */
function rawTexts(source: ts.SourceFile, checker: ts.TypeChecker, name: string) {
  const raw: string[] = [];
  let wrapped = 0;
  function visit(node: ts.Node) {
    if (ts.isJsxExpression(node) && node.expression && (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent))) {
      const opening = ts.isJsxElement(node.parent) ? node.parent.openingElement : null;
      const tag = opening?.tagName.getText();
      const data = opening?.attributes.properties.some(item => ts.isJsxAttribute(item) && item.name.getText() === "className" && /\bbtn--data\b/.test(item.initializer?.getText() ?? ""));
      if (tag === "BreakableText") wrapped++;
      else if (tag !== "option" && !data) for (const part of parts(node.expression)) {
        const text = part.getText().replace(/\s+/g, " ");
        if (!isString(checker.getTypeAtLocation(part)) || fixed.has(text)) continue;
        if (ts.isElementAccessExpression(part) && ts.isIdentifier(part.expression)) continue;
        if (ts.isCallExpression(part) && vocabulary.has(part.expression.getText())) continue;
        raw.push(`${name}:${source.getLineAndCharacterOfPosition(part.getStart()).line + 1} ${text}`);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  return { raw, wrapped };
}

it("shows no user-given text of the inbox pages as a plain string", { timeout: 60_000 }, () => {
  const config = ts.readConfigFile(resolve(src, "../tsconfig.app.json"), ts.sys.readFile);
  const { options } = ts.parseJsonConfigFileContent({ ...config.config, include: [], files: [] }, ts.sys, resolve(src, ".."));
  const program = ts.createProgram([...files, resolve(src, "vite-env.d.ts")].filter(ts.sys.fileExists), options);
  const checker = program.getTypeChecker();
  const raw: string[] = [];
  let wrapped = 0;
  for (const file of files) {
    const found = rawTexts(program.getSourceFile(file)!, checker, relative(src, file));
    raw.push(...found.raw);
    wrapped += found.wrapped;
  }
  expect(raw).toEqual([]);
  // A type checker that resolves no import would type every text as `any` and find nothing.
  expect(files.length).toBeGreaterThan(18);
  expect(wrapped).toBeGreaterThan(40);
  expect(program.getSourceFiles().length).toBeGreaterThan(files.length + 50);
});
