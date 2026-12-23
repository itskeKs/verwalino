import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
});

// Issue #1108: each direct library import and each hand-made dialog has a known reason.
// Compare occurrences as well as paths to prevent more dialogs in an exempt file.
const libraryImports = {
  "../components/ui/dialog.tsx": "Shared dialog with restoration for controlled openers.",
  "../components/AppShell.tsx": "Navigation drawer has its own focus restoration.",
};
const nativeDialogs = {
  "../pages/PropertyKnowledgePage.tsx": "The source viewer restores its own focus and has tests.",
  "../components/declarations/ApprovalSummary.tsx": "Declaration review restores its own focus and has tests.",
};
const inlineDialogs = {
  "../components/ui/date-field.tsx": "Anchored calendar dialog manages its own grid focus, Tab cycle and restoration.",
  "../components/PreviousPlan.tsx": "The inline confirmation needs a page-specific target (#1472).",
  "../components/DunningBatch.tsx": "The inline confirmation needs a page-specific target (#1472).",
};
const dialogRolePattern = /\brole\s*[:=]\s*(?:\{\s*)?["'`](?:alert)?dialog["'`]/g;

it.each([
  { name: "direct dialog library imports", pattern: /["'`]@radix-ui\/react-dialog["'`]/g, allowed: libraryImports },
  { name: "native dialog elements", pattern: /<dialog\b/g, allowed: nativeDialogs },
  { name: "hand-made dialog roles", pattern: dialogRolePattern, allowed: inlineDialogs },
])("permits only the documented $name", ({ pattern, allowed }) => {
  const occurrences = Object.entries(sources).flatMap(([path, source]) =>
    Array.from(source.matchAll(pattern), () => path));
  expect(occurrences.sort()).toEqual(Object.keys(allowed).sort());
});

it.each([
  '<div role="dialog" />',
  '<div role="alertdialog" />',
  "<div role={'alertdialog'} />",
  "{ role: 'dialog' }",
  '{ role: "alertdialog" }',
])("detects a hand-made dialog in %s", source => {
  expect([...source.matchAll(dialogRolePattern)]).toHaveLength(1);
});

it("scans the application sources", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
});
