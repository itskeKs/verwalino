import { expect, it } from "vitest";
import { listRoutePaths } from "./listNavigation.test-support";

const pages = import.meta.glob<string>(["../pages/**/*.tsx", "!../pages/**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});

// Issue #1103: these searches have no list-row/detail return journey.
const transientSearches: Record<string, string> = {
  "UsersPage.tsx": "Users have no detail route.",
  "SourceClassificationsPage.tsx": "Altquellen details are opened from a receipt, not a row.",
  "SourceAdmissionReviewsPage.tsx": "Quellenfreigaben details are opened from a receipt, not a row.",
};

it("uses history-backed search on each page with a list search", () => {
  const offenders: string[] = [];
  const unused = new Set(Object.keys(transientSearches));
  for (const [path, text] of Object.entries(pages)) {
    if (!/<ListSearch\b/.test(text)) continue;
    const file = path.split("/pages/")[1];
    if (unused.delete(file)) continue;
    if (!(file.replace(/\.tsx$/, "") in listRoutePaths) || !/useHistoryPagedList\s*</.test(text) || !/initialValue=\{page.query\}/.test(text) ||
        !/onSearch=\{page.setQuery\}/.test(text) || !/useListReturnState\(\)/.test(text)) offenders.push(file);
  }
  expect(offenders).toEqual([]);
  expect([...unused]).toEqual([]);
});

const listPaths = new Set([
  ...Object.values(listRoutePaths),
  "/altquellen", "/berechtigungen/pruefungen/quellen",
  "/klaerungsfaelle", "/aufgaben", "/users", "/beschluss-sammlung", "/mandate",
  "/belege", "/weg-abrechnungen", "/wirtschaftsplaene", "/vermoegensberichte",
]);

// Inspect individual Link elements, including multiline attributes and card actions.
const links = Object.entries(pages).flatMap(([path, text]) =>
  [...text.matchAll(/<Link\b([^>]*?)>([\s\S]*?)<\/Link>/g)].flatMap(match => {
    const target = match[1].match(/\bto\s*=\s*(?:"([^"]+)"|'([^']+)'|\{\s*(?:"([^"]+)"|'([^']+)'|`([^`]+)`)\s*\})/);
    const to = target?.slice(1).find(Boolean);
    return to ? [{ file: path.split("/pages/")[1], to, attributes: match[1], label: match[2].replace(/\s+/g, " ").trim() }] : [];
  }),
);

// Creation links open newly created records outside the result row.
const createdLinks: Record<string, string> = {
  "AccountingScopesPage.tsx /berechtigungen/teamrechte/${created.id}": "Newly created scope.",
  "PropertyDataDomainsPage.tsx /gebaeudedaten-rechte/${created.id}": "Newly prepared property data domain.",
  "PersonDataDomainsPage.tsx /kontaktdaten-rechte/${created.id}": "Newly prepared person data domain.",
  "PaymentsPage.tsx /zahlungen/${savedDraft.id}": "Newly saved draft.",
};

it("carries list return state on every row link and property/unit hop", () => {
  const offenders: string[] = [];
  const unused = new Set(Object.keys(createdLinks));
  const checked = new Set<string>();
  for (const { file, to, attributes, label } of links) {
    const listPath = listRoutePaths[file.replace(/\.tsx$/, "") as keyof typeof listRoutePaths];
    const row = listPath && to.startsWith(listPath + "/");
    const hop = (file === "PropertyDetailPage.tsx" && to.startsWith("/objekte/${propertyId}/einheiten/")) ||
      (file === "UnitDetailPage.tsx" && to === "/objekte/${propertyId}");
    if (!row && !hop) continue;
    if (unused.delete(file + " " + to)) continue;
    checked.add(file);
    const hook = hop ? 'useForwardListReturnState("/objekte")' : "useListReturnState()";
    const source = pages["../pages/" + file];
    if (!/\bstate=\{listReturnState\}/.test(attributes) || !source.includes("const listReturnState = " + hook)) {
      offenders.push(file + " " + to + " " + label);
    }
  }
  expect(offenders).toEqual([]);
  expect([...unused]).toEqual([]);
  expect([...checked].sort()).toEqual([
    ...Object.keys(listRoutePaths).map(page => page + ".tsx"), "PropertyDetailPage.tsx", "UnitDetailPage.tsx",
  ].sort());
});

// Bare links are allowed for navigation into another area and the issue's
// explicitly excluded list/receipt journeys. The exact link text is part of
// the key so another back link in the same page still fails the guard.
const bareLinks: Record<string, string> = {
  "UnitDetailPage.tsx /personen Personen": "Help links to another area.",
  "MietkontoPage.tsx /mahnungen Mahnungen": "Help link to older notices.",
  "PropertyDataDomainsPage.tsx /kontaktdaten-rechte Kontaktdaten-Rechte vorbereiten": "Cross-area navigation.",
  "PropertyDataDomainsPage.tsx /altquellen Bereits zugeordnete Altquellen prüfen": "Cross-area navigation.",
  "PropertyDataDomainsPage.tsx /berechtigungen/pruefungen/quellen Eigene Originale prüfen und für den Datenbereich freigeben": "Cross-area navigation.",
  "PropertyDataDomainsPage.tsx /berechtigungen/teamrechte Abrechnungsbereichen": "Cross-area navigation.",
  "PersonDataDomainsPage.tsx /berechtigungen/teamrechte Abrechnungsbereichen": "Cross-area navigation.",
  "DunningQuarantinePage.tsx /mahnungen Mahnungen": "Help link to another area.",
  "PermissionsPage.tsx /kontaktdaten-rechte Kontaktdaten-Rechte": "Navigation to a data area.",
  "PermissionsPage.tsx /gebaeudedaten-rechte Gebäudedaten-Rechte": "Navigation to a data area.",
  "SettlementDetailPage.tsx /bankkonten Zu den Bankkonten": "Corrective action in another area.",
  "WegSettlementDetailPage.tsx /versammlungen Zu den Versammlungen": "Corrective action in another area.",
  "WegSettlementDetailPage.tsx /wirtschaftsplaene Zu den Wirtschaftsplänen": "Corrective action in another area.",
  "WegSettlementsPage.tsx /wirtschaftsplaene Zu den Wirtschaftsplänen": "Corrective action in another area.",
  "DepositsPage.tsx /zahlungen Zahlung erfassen": "Create payment navigation.",
  "SpecialLeviesPage.tsx /mahnungen Mahnungen": "Cross-area navigation.",
  "VisualDisclosuresPage.tsx /belege Zu den Belegen": "Cross-area navigation.",
  "MandateQuarantinePage.tsx /mandate Mandat": "Cross-area navigation.",
  "InboxPage.tsx /klaerungsfaelle Klärungsfälle öffnen": "Cross-area navigation.",
  "SourceAdmissionReviewsPage.tsx /berechtigungen/pruefungen/quellen Zur Liste der Quellenfreigaben": "Receipt link; no list-row return state.",
  "SourceClassificationsPage.tsx /altquellen Zur Liste der Altquellen": "Receipt link; no list-row return state.",
  "ExceptionDetailPage.tsx /klaerungsfaelle Alle Klärungsfälle": "Component-state filters require their own conversion.",
  "AssetReportDetailPage.tsx /vermoegensberichte &larr; Alle Vermögensberichte": "List has no search or filter.",
  "EconomicPlanDetailPage.tsx /wirtschaftsplaene &larr; Alle Wirtschaftspläne": "List has no search or filter.",
  "WegSettlementDetailPage.tsx /weg-abrechnungen &larr; Alle WEG-Abrechnungen": "List has no search or filter.",
  "MandateDetailPage.tsx /mandate <ArrowLeft className=\"h-4 w-4\" /> Alle Mandate": "List has no search or filter.",
  "InvoiceDocumentDetailPage.tsx /belege &larr; Alle Belege": "List has no search or filter.",
};

it("uses the shared return link for each back link to a list route", () => {
  const offenders: string[] = [];
  // These two entries each occur twice (separate help or state branches).
  const unused = [
    ...Object.keys(bareLinks), "UnitDetailPage.tsx /personen Personen",
    "WegSettlementDetailPage.tsx /weg-abrechnungen &larr; Alle WEG-Abrechnungen",
  ];
  for (const { file, to, label } of links) {
    if (!listPaths.has(to)) continue;
    const key = [file, to, label].join(" ");
    const index = unused.indexOf(key);
    if (index >= 0) unused.splice(index, 1);
    else offenders.push(key);
  }
  expect(offenders).toEqual([]);
  expect([...unused]).toEqual([]);
});
