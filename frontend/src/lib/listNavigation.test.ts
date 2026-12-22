import { expect, it } from "vitest";

const pages = import.meta.glob<string>(["../pages/**/*.tsx", "!../pages/**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});

// Issue #1103: these searches have no list-row/detail return journey.
const transientSearches: Record<string, string> = {
  "UsersPage.tsx": "Users have no detail route.",
  "SourceClassificationsPage.tsx": "Altquellen details are opened from a receipt, not a row.",
  "SourceAdmissionReviewsPage.tsx": "Quellenfreigaben details are opened from a receipt, not a row.",
};

it("uses the URL-backed search on each page with a list search", () => {
  const offenders = Object.entries(pages).filter(([path, text]) =>
    /<ListSearch\b/.test(text) && !transientSearches[path.split("/pages/")[1]] &&
    (!/useUrlPagedList\s*</.test(text) || !/initialValue=\{page.query\}/.test(text) ||
      !/useListReturnState\(\)/.test(text) || !/state=\{listReturnState\}/.test(text)));
  expect(offenders.map(([path]) => path)).toEqual([]);
});

const listPaths = new Set([
  "/objekte", "/personen", "/berechtigungen/teamrechte", "/gebaeudedaten-rechte",
  "/kontaktdaten-rechte", "/zahlungen", "/kosten", "/versammlungen", "/mahnungen",
  "/abrechnungen", "/bankkonten", "/altquellen", "/berechtigungen/pruefungen/quellen",
  "/klaerungsfaelle", "/aufgaben", "/users", "/beschluss-sammlung", "/mandate",
  "/belege", "/weg-abrechnungen", "/wirtschaftsplaene", "/vermoegensberichte",
]);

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
  for (const [path, text] of Object.entries(pages)) {
    for (const match of text.matchAll(/<Link\b[^>]*\bto\s*=\s*(?:"([^"]+)"|'([^']+)'|\{\s*(?:"([^"]+)"|'([^']+)'|`([^`]+)`)\s*\})[^>]*>([\s\S]*?)<\/Link>/g)) {
      const target = match.slice(1, 6).find(Boolean) ?? "";
      if (!listPaths.has(target)) continue;
      const key = [path.split("/pages/")[1], target, match[6].replace(/\s+/g, " ").trim()].join(" ");
      if (!bareLinks[key]) offenders.push(key);
    }
  }
  expect(offenders).toEqual([]);
});
