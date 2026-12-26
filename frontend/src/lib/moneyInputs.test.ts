import { expect, it } from "vitest";

// Issue #635, DESIGN.md "Money input": every money input reads what the user typed with the one parser
// (`parseGermanAmount`, reached through `amountReader`, `rentAmount`, `commercialPreallocation` or `exactCents`), so a
// typed `6.000,00` is sent as `6000.00` and never as text the API refuses. This source test lists every decimal input,
// every hand-written comma replacement and every money field without `inputMode` of the application. A new one fails
// here until it is entered below, and only a money input that goes through the parser has a place:
//   parsed: a money input that goes through the parser;
//   other:  a decimal input or comma replacement that is no amount (the reason is in `why`).
type Inputs = { parsed?: number; other?: number; why?: string };

const decimalInputs: Record<string, Inputs> = {
  "components/CommercialPreallocationInputs.tsx": { parsed: 1, why: "checked and read by lib/commercialPreallocation.ts" },
  "components/DunningBatch.tsx": { parsed: 1 },
  "components/DunningSettingsForm.tsx": { parsed: 1 },
  "components/HausgeldBooking.tsx": { parsed: 1, why: "typed amounts are read by normalizePlanAmount, which delegates to parseGermanAmount" },
  "components/HeatingInputs.tsx": { other: 3, why: "consumption fraction, base quantity and consumption: read by lib/heatingInputs.ts with parseGermanQuantity" },
  "components/LeaseDocuments.tsx": { other: 1, why: "meter reading" },
  "components/MeterPanel.tsx": { other: 1, why: "meter reading" },
  "components/PreviousPlan.tsx": { parsed: 2 },
  "components/ReserveLedgerPanel.tsx": { parsed: 2 },
  "components/SettlementCorrectionGroup.tsx": { parsed: 1 },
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
  "pages/SettlementDetailPage.tsx": { parsed: 4, other: 1, why: "the other one is a consumption, read with parseGermanQuantity through amountReader" },
  "pages/SettlementsPage.tsx": { parsed: 2 },
  "pages/SpecialLeviesPage.tsx": { parsed: 1 },
  "pages/UnitDetailPage.tsx": { parsed: 8, other: 5, why: "Miteigentumsanteil of an owner (2), index values (2) and a percentage" },
  "pages/WegSettlementDetailPage.tsx": { parsed: 2 },
};

// Hand-written `replace(",", ".")` outside the parser: the other way a typed amount can be read. Each one is no amount.
const commaReplacements: Record<string, Inputs & { count: number }> = {
  "components/intake/InvoiceReviewPanel.tsx": { count: 1, other: 1, why: "the VAT rate in percent" },
  "lib/format.ts": { count: 1, other: 1, why: "areaDecimal: property and unit areas in square metres" },
  "lib/utils.ts": { count: 1, other: 1, why: "canonicalValue: quantities with four decimals" },
};

// An input shows what the user typed: its `value` is never a rewritten copy (`replace(".", ",")`), which turned a pasted
// `1.234,5` into `1,234,5` while the value sent was `1.234.5`. A stored value is shown by `amountInputValue` or
// `quantityInputValue` where the form is filled, never where the field is drawn. The prefill of a meter reading that has no
// typed value yet is the one place that formats at draw time.
const valueRewrites: Record<string, number> = { "components/LeaseDocuments.tsx": 1 };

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
  const listed = Object.fromEntries(Object.entries(decimalInputs).map(([path, row]) => [path, (row.parsed ?? 0) + (row.other ?? 0)]));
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

// Money fields without `inputMode="decimal"`: a credit note's minus sign is not on the decimal keypad, so the amount fields of the
// intake panels stay plain text inputs and are listed by file. Each file reads typed amounts through the parser only (the cents of
// `exactCents` are `parseGermanAmount`'s), opens a stored amount with `amountInputValue` where it fills a field from one, and
// calls neither `Number(` nor `parseFloat(`.
const textAmountFiles: Record<string, { why: string; prefill?: true }> = {
  "api/allocationProposals.ts": { why: "exactCents, the cents of every typed and stored amount of the intake panels" },
  "components/intake/AllocationProposalPanel.tsx": { why: "„Brutto · Zeile n“ and „Umsatzsteuer · Zeile n“", prefill: true },
  "components/intake/AllocationTreatmentPanel.tsx": { why: "„Exakter Mieterbetrag · Zeile n“, which starts empty" },
  "components/intake/InvoiceReviewPanel.tsx": { why: "„Bruttobetrag geprüft“ and „Umsatzsteuerbetrag (optional)“", prefill: true },
};
it.each(Object.entries(textAmountFiles))("reads the amounts of %s with the parser only", (path, row) => {
  expect(files[path]).toMatch(parserImport);
  expect(files[path]).not.toMatch(/parseFloat\(|[^\w.]Number\(/);
  if (row.prefill) expect(files[path]).toMatch(/amountInputValue\(/);
});

it("keeps no money placeholder in the notation the German user does not type", () => {
  const offenders = Object.entries(files).filter(([, text]) => /placeholder=["'{]+0\.00["'}]/.test(text)).map(([path]) => path);
  expect(offenders).toEqual([]);
});

it("shows no input value as a rewritten copy of what was typed", () => {
  const found = Object.fromEntries(Object.entries(files).map(([path, text]) => [path, count(text, /value=\{[^}\n]*\.replace\(/g)]).filter(([, n]) => n));
  expect(found).toEqual(valueRewrites);
});
