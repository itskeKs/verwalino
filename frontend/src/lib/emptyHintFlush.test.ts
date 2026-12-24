import { expect, it } from "vitest";

// #1514: the master data pages put their empty hints into containers that own the gap to their neighbours (`grid gap-4`).
// There a hint with its own 8 px padding sits 24 px, not 16 px, from its neighbour. This keeps every hint of those pages flush;
// the other screen groups switch with their pages.
const sources = import.meta.glob<string>([
  "../pages/{PropertiesPage,PropertyDetailPage,UnitDetailPage,PersonsPage,PersonDetailPage,MandatePage,MandateDetailPage,DepositsPage,DeclarationImportPage,DeclarationReviewPage,PropertyKnowledgePage}.tsx",
  "../components/{MeterPanel,HouseholdPanel,AttachmentsPanel,LeaseDocuments,OwnerUnitsCard,DsgvoPanel,MasterImport}.tsx",
  "../components/declarations/*.tsx",
  "../components/knowledge/*.tsx",
  "!../**/*.test.tsx",
], { query: "?raw", import: "default", eager: true });

// The hints that keep their padding because it is their only spacing: under a heading or a file field in a block that has no gap,
// and an inline span in a row of badges.
const ownSpacing: Record<string, number> = {
  "../pages/DeclarationImportPage.tsx": 2,
  "../pages/DeclarationReviewPage.tsx": 1,
  "../pages/PersonDetailPage.tsx": 1,
};

it("sets every empty hint of the master data pages flush", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(20);
  const failures: string[] = [];
  for (const [path, text] of Object.entries(sources)) {
    const own = [...text.matchAll(/className="empty-hint"/g)];
    if (own.length !== (ownSpacing[path] ?? 0)) failures.push(`${path}: ${own.length} hints with their own padding, expected ${ownSpacing[path] ?? 0}`);
    for (const element of text.matchAll(/<ListState\b[^>]*?\/>/gs)) {
      if (/\bempty=\{null\}/.test(element[0]) || /\bflush\b/.test(element[0])) continue;
      failures.push(`${path}:${text.slice(0, element.index).split("\n").length} <ListState> without flush`);
    }
  }
  expect(failures).toEqual([]);
});
