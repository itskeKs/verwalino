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
const computed = ["../components/ui/input.tsx", "../components/MasterDataEditor.tsx", "../components/intake/InvoiceReviewPanel.tsx"];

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

// Temporary per-file budget for the second half of #1476.
// 31 application files, 72 date places; 9 test files, 43 native selectors or ISO assertions.
// The two dates configured in MandateDetailPage render through MasterDataEditor.
// The three invoice fields are configured and rendered in InvoiceReviewPanel.
const remaining: Record<string, number> = {
  "../components/AccessGrantProposalPanel.tsx": 1,
  "../components/DatevExport.tsx": 3,
  "../components/DunningBatch.tsx": 1,
  "../components/HouseholdPanel.tsx": 1,
  "../components/LeaseDocuments.tsx": 3,
  "../components/MeterPanel.tsx": 1,
  "../components/SepaExport.tsx": 5,
  "../components/WegCostPayments.tsx": 1,
  "../components/WegDunningFees.test.tsx": 2,
  "../components/WegDunningFees.tsx": 1,
  "../pages/AssetReportsPage.tsx": 2,
  "../pages/CostEntriesPage.tsx": 3,
  "../pages/CostEntryDetailPage.tsx": 6,
  "../pages/DunningNoticesPage.tsx": 6,
  "../pages/EconomicPlansPage.test.tsx": 9,
  "../pages/EconomicPlansPage.tsx": 2,
  "../pages/ExceptionDetailPage.tsx": 1,
  "../pages/FristenmonitorPage.tsx": 1,
  "../pages/InvoiceDocumentDetailPage.tsx": 3,
  "../pages/LettersPage.tsx": 1,
  "../pages/MandateDetailPage.tsx": 2,
  "../pages/MandatePage.tsx": 2,
  "../pages/OpenItemsPage.tsx": 2,
  "../pages/PaymentsPage.test.tsx": 2,
  "../pages/PaymentsPage.tsx": 1,
  "../pages/PersonDataDomainsPage.tsx": 1,
  "../pages/PropertyDataDomainsPage.tsx": 1,
  "../pages/ScopedDunning.test.tsx": 5,
  "../pages/SettlementDetailPage.test.tsx": 3,
  "../pages/SettlementDetailPage.tsx": 1,
  "../pages/SettlementsPage.test.tsx": 11,
  "../pages/SettlementsPage.tsx": 4,
  "../pages/SpecialLeviesPage.test.tsx": 2,
  "../pages/SpecialLeviesPage.tsx": 1,
  "../pages/UnitDetailPage.test.tsx": 7,
  "../pages/UnitDetailPage.tsx": 8,
  "../pages/WegSettlementsPage.test.tsx": 2,
  "../pages/WegSettlementsPage.tsx": 2,
  "../components/intake/ContextMappingPanel.tsx": 2,
  "../components/intake/InvoiceReviewPanel.tsx": 3
};

it("limits computed input types to the three existing renderers", () => {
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
  expect(found).toEqual(remaining);
});

it("keeps native picker rules out of stylesheets", () => {
  for (const css of Object.values(styles)) {
    postcss.parse(css).walkRules(rule => { expect(rule.selector).not.toMatch(selector); });
  }
});
