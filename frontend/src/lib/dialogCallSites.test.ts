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
  "../components/PreviousPlan.tsx": "The inline confirmation needs a page-specific target (#1472).",
  "../components/DunningBatch.tsx": "The inline confirmation needs a page-specific target (#1472).",
};

it.each([
  { name: "direct dialog library imports", pattern: /["'`]@radix-ui\/react-dialog["'`]/g, allowed: libraryImports },
  { name: "native dialog elements", pattern: /<dialog\b/g, allowed: nativeDialogs },
  { name: "hand-made dialog roles", pattern: /\brole\s*=\s*(?:\{\s*)?["'`]dialog["'`]/g, allowed: inlineDialogs },
])("permits only the documented $name", ({ pattern, allowed }) => {
  const occurrences = Object.entries(sources).flatMap(([path, source]) =>
    Array.from(source.matchAll(pattern), () => path));
  expect(occurrences.sort()).toEqual(Object.keys(allowed).sort());
});

it("scans the application sources", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
});
