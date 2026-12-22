import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw", import: "default", eager: true,
});

// Issue #1475, first part: only the shared carrier and the remaining migration sites.
const allowed: Record<string, number> = {
  "../components/AccessCoveragePanel.tsx": 1,
  "../components/AccessGrantProposalPanel.tsx": 3,
  "../components/AttachmentsPanel.tsx": 1,
  "../components/CommercialPreallocationInputs.tsx": 1,
  "../components/DatevExport.tsx": 2,
  "../components/DunningBatch.tsx": 1,
  "../components/HausgeldBooking.tsx": 3,
  "../components/HeatingInputs.tsx": 1,
  "../components/LeaseDocuments.tsx": 1,
  "../components/MailDispatch.tsx": 1,
  "../components/MasterDataEditor.tsx": 1,
  "../components/OwnerUnitsCard.tsx": 1,
  "../components/PaymentUnitSelect.tsx": 1,
  "../components/PreviousPlan.tsx": 1,
  "../components/PropertySelector.tsx": 1,
  "../components/ReserveEvidenceFields.tsx": 2,
  "../components/ReserveLedgerPanel.tsx": 6,
  "../components/SearchChoice.tsx": 1,
  "../components/SepaExport.tsx": 5,
  "../components/SettlementPeriodSelect.tsx": 1,
  "../components/WegCostPayments.tsx": 2,
  "../components/intake/AllocationCorrectionPanel.tsx": 1,
  "../components/intake/AllocationProposalPanel.tsx": 1,
  "../components/intake/AllocationReplacementPanel.tsx": 1,
  "../components/intake/AllocationTreatmentPanel.tsx": 1,
  "../components/intake/DuplicateComparisonPanel.tsx": 1,
  "../components/intake/InvoiceReviewPanel.tsx": 2,
  "../components/intake/VisualAllocationAdoptionPanel.tsx": 2,
  "../components/intake/VisualExtractPanel.tsx": 1,
  "../components/today/WorkOverview.tsx": 1,
  "../components/ui/select.tsx": 1,
  "../pages/AccountingScopesPage.tsx": 1,
  "../pages/AssetReportsPage.tsx": 1,
  "../pages/BankAccountsPage.tsx": 1,
  "../pages/BankTransactionsPage.tsx": 7,
  "../pages/CostEntriesPage.tsx": 8,
  "../pages/CostEntryDetailPage.tsx": 8,
  "../pages/DeclarationImportPage.tsx": 1,
  "../pages/DunningNoticeDetailPage.tsx": 1,
  "../pages/DunningNoticesPage.tsx": 8,
  "../pages/DunningQuarantinePage.tsx": 1,
  "../pages/EconomicPlansPage.tsx": 1,
  "../pages/ExceptionDetailPage.tsx": 1,
  "../pages/ExceptionsPage.tsx": 1,
  "../pages/IntakeSourcePage.tsx": 1,
  "../pages/InvoiceDocumentDetailPage.tsx": 3,
  "../pages/LettersPage.tsx": 2,
  "../pages/MandateDetailPage.tsx": 1,
  "../pages/MandatePage.tsx": 1,
  "../pages/MandateQuarantinePage.tsx": 1,
  "../pages/MeetingDetailPage.tsx": 2,
  "../pages/MeetingsPage.tsx": 4,
  "../pages/MietkontoPage.tsx": 4,
  "../pages/OrganizationAiSettingsSection.tsx": 2,
  "../pages/PaymentsPage.tsx": 9,
  "../pages/PersonDataDomainsPage.tsx": 1,
  "../pages/PropertiesPage.tsx": 3,
  "../pages/PropertyDetailPage.tsx": 1,
  "../pages/ReportsPage.tsx": 1,
  "../pages/ResolutionRegisterPage.tsx": 1,
  "../pages/SettlementsPage.tsx": 5,
  "../pages/SourceClassificationsPage.tsx": 1,
  "../pages/SpecialLeviesPage.tsx": 3,
  "../pages/TasksPage.tsx": 6,
  "../pages/UnitDetailPage.tsx": 4,
  "../pages/UsersPage.tsx": 3,
  "../pages/WegSettlementDetailPage.tsx": 1,
  "../pages/WegSettlementsPage.tsx": 2,
};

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

it("allows only the documented native select elements", () => {
  const occurrences = Object.fromEntries(Object.entries(sources)
    .map(([path, source]) => [path, countNativeSelects(source)])
    .filter(([, count]) => count));
  expect(occurrences).toEqual(allowed);
});
