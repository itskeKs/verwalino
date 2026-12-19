import { expect, it } from "vitest";

// Issue #635, DESIGN.md "Money input": every money input reads what the user typed with the one parser
// (`parseGermanAmount`, reached through `amountReader`, `rentAmount` or `commercialPreallocation`), so a typed
// `6.000,00` is sent as `6000.00` and never as text the API refuses. This source test lists every decimal input
// and every hand-written comma replacement of the application. A new one fails here until it is entered below:
//   parsed: a money input that goes through the parser;
//   other:  a decimal input that is no amount (the reason is in `why`);
//   open:   a money input that still sends text the parser never saw. It is an open place of #635: convert it
//           and move its count to `parsed`. Nothing may be added to `open`.
type Inputs = { parsed?: number; other?: number; open?: number; why?: string };

const decimalInputs: Record<string, Inputs> = {
  "components/CommercialPreallocationInputs.tsx": { parsed: 1, why: "checked and read by lib/commercialPreallocation.ts" },
  "components/DunningBatch.tsx": { parsed: 1 },
  "components/DunningSettingsForm.tsx": { parsed: 1 },
  "components/HausgeldBooking.tsx": { parsed: 1, why: "typed amounts are read by normalizePlanAmount, which delegates to parseGermanAmount" },
  "components/HeatingInputs.tsx": { other: 3, why: "consumption fraction, base quantity and consumption" },
  "components/LeaseDocuments.tsx": { other: 1, why: "meter reading" },
  "components/MeterPanel.tsx": { other: 1, why: "meter reading" },
  "components/PreviousPlan.tsx": { parsed: 2 },
  "components/ReserveLedgerPanel.tsx": { parsed: 2 },
  "components/WegDunningFees.tsx": { parsed: 1 },
  "pages/AssetReportDetailPage.tsx": { parsed: 3 },
  "pages/BankTransactionsPage.tsx": { parsed: 1 },
  "pages/CostEntriesPage.tsx": { parsed: 4 },
  "pages/CostEntryDetailPage.tsx": { parsed: 8 },
  "pages/DunningNoticesPage.tsx": { parsed: 2 },
  "pages/EconomicPlanDetailPage.tsx": { parsed: 2 },
  "pages/EconomicPlansPage.tsx": { parsed: 1 },
  "pages/InvoiceDocumentDetailPage.tsx": { parsed: 3 },
  "pages/MeetingDetailPage.tsx": { other: 3, why: "votes by Miteigentumsanteil" },
  "pages/OrganizationAiSettingsSection.tsx": { other: 1, why: "type=number: the browser hands over a dot decimal" },
  "pages/PaymentsPage.tsx": { parsed: 1 },
  "pages/PropertiesPage.tsx": { other: 1, why: "area" },
  "pages/PropertyDetailPage.tsx": { other: 2, why: "areas and Miteigentumsanteil of a unit" },
  "pages/SettlementDetailPage.tsx": { parsed: 4, other: 1, why: "the other one is a consumption" },
  "pages/SettlementsPage.tsx": { parsed: 2 },
  "pages/SpecialLeviesPage.tsx": { parsed: 1 },
  "pages/UnitDetailPage.tsx": { parsed: 8, other: 5, why: "Miteigentumsanteil of an owner (2), index values (2) and a percentage" },
  "pages/WegSettlementDetailPage.tsx": { parsed: 2 },
};

// Hand-written `replace(",", ".")` outside the parser: the only other way a typed amount can be read. Each one is
// either no amount (`other`) or an open place of #635 (`open`); the intake panels have no `inputMode` to count.
const commaReplacements: Record<string, Inputs & { count: number }> = {
  "api/allocationProposals.ts": { count: 1, open: 1 },
  "components/intake/AllocationProposalPanel.tsx": { count: 2, open: 2 },
  "components/intake/AllocationTreatmentPanel.tsx": { count: 1, open: 1 },
  "components/intake/InvoiceReviewPanel.tsx": { count: 3, open: 3 },
  "lib/heatingInputs.ts": { count: 1, other: 1, why: "consumption fractions and quantities" },
  "lib/utils.ts": { count: 1, other: 1, why: "canonicalValue: quantities with four decimals" },
  "pages/SettlementDetailPage.tsx": { count: 1, other: 1, why: "a consumption" },
};

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], { query: "?raw", import: "default", eager: true });
// The glob names the files of this directory "./x.ts" and all others "../dir/x.ts".
const files = Object.fromEntries(Object.entries(sources).map(([path, text]) => [path.startsWith("./") ? `lib/${path.slice(2)}` : path.replace("../", ""), text]));
const count = (text: string, pattern: RegExp) => text.match(pattern)?.length ?? 0;
const decimalInput = /inputMode=\{?["']decimal["']/g;
const commaReplacement = /\.replace(?:All)?\(\s*["'],["']\s*,\s*["']\.["']\s*\)/g;
const parserImport = /from ["'](?:\.\.?\/)+(?:lib\/)?(?:germanAmount|rentAmount|commercialPreallocation)["']/;

it("scans the application sources", () => {
  expect(Object.keys(files).length).toBeGreaterThan(100);
});

it("lists every decimal input of the application with the way it reads its text", () => {
  const found = Object.fromEntries(Object.entries(files).map(([path, text]) => [path, count(text, decimalInput)]).filter(([, n]) => n));
  const listed = Object.fromEntries(Object.entries(decimalInputs).map(([path, row]) => [path, (row.parsed ?? 0) + (row.other ?? 0) + (row.open ?? 0)]));
  expect(listed).toEqual(found);
});

it.each(Object.entries(decimalInputs).filter(([, row]) => row.parsed))("reads the money inputs of %s with the parser", (path) => {
  expect(files[path]).toMatch(parserImport);
});

it("lists every hand-written comma replacement outside the parser", () => {
  const found = Object.fromEntries(Object.entries(files).filter(([path]) => path !== "lib/germanAmount.ts")
    .map(([path, text]) => [path, count(text, commaReplacement)]).filter(([, n]) => n));
  expect(Object.fromEntries(Object.entries(commaReplacements).map(([path, row]) => [path, row.count]))).toEqual(found);
});

// The places of #635 that are still open: the amount fields of the intake panels. Nothing is added to this list.
const stillOpen = ["api/allocationProposals.ts", "components/intake/AllocationProposalPanel.tsx", "components/intake/AllocationTreatmentPanel.tsx", "components/intake/InvoiceReviewPanel.tsx"];
it("leaves open only the intake panels and adds no place to them", () => {
  const open = [...Object.entries(decimalInputs), ...Object.entries(commaReplacements)].filter(([, row]) => row.open).map(([path]) => path);
  expect([...new Set(open)].sort()).toEqual(stillOpen);
});

it("keeps no money placeholder in the notation the German user does not type", () => {
  const offenders = Object.entries(files).filter(([, text]) => /placeholder=["'{]+0\.00["'}]/.test(text)).map(([path]) => path);
  expect(offenders).toEqual([]);
});
