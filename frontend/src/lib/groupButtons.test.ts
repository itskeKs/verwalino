import ts from "typescript";
import { expect, it } from "vitest";

// The files of the settings, access and sign-in group (#1519). A classless `<button>` takes the outline look only by an element
// rule; in these files a button is a kit `Button` or carries its class (`btn`, `link-button`), so the look is named where it is used.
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
