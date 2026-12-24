import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
});

// Issue #1108: each direct library import has a known reason.
// Compare occurrences as well as paths to prevent more dialogs in an exempt file.
const libraryImports = {
  "../components/ui/dialog.tsx": "Shared dialog with restoration for controlled openers.",
  "../components/AppShell.tsx": "Navigation drawer has its own focus restoration.",
};
it.each([
  { name: "direct dialog library imports", pattern: /["'`]@radix-ui\/react-dialog["'`]/g, allowed: libraryImports },
])("permits only the documented $name", ({ pattern, allowed }) => {
  const occurrences = Object.entries(sources).flatMap(([path, source]) =>
    Array.from(source.matchAll(pattern), () => path));
  expect(occurrences.sort()).toEqual(Object.keys(allowed).sort());
});

it("scans the application sources", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
});
