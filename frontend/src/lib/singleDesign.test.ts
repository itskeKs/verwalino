import { expect, it } from "vitest";
import indexHtml from "../../index.html?raw";

// One design for everyone (#1577): no appearance choice, no stored theme and no branch on a retired design.
const sources = import.meta.glob<string>(["../**/*.{ts,tsx,css,json}", "!../**/*.test.{ts,tsx}"],
  { query: "?raw", import: "default", eager: true });
const patterns = [/design[_-]?theme/i, /data-theme|dataset\.theme/i, /theme-(option|mini|save)/i, /\b(klar|warm)\b/i];

function offences(files: Record<string, string>) {
  return Object.entries(files).flatMap(([file, source]) => source.split("\n").flatMap((line, index) =>
    patterns.some(pattern => pattern.test(line)) ? [`${file}:${index + 1} ${line.trim()}`] : []));
}

it.each([
  "<div data-design-theme={theme}>", "const { theme } = useDesignTheme();", "{ design_theme: string }",
  '<html data-theme="light">', "document.documentElement.dataset.theme", ".theme-option:has(input:checked)",
  '<div className="theme-mini">', '<div className="actions theme-save-row">', 'const options = ["Klar"];', ".frame--warm {",
])("finds the planted appearance choice in %s", sample => {
  expect(offences({ "sample.tsx": `first line\n${sample}` })).toEqual([`sample.tsx:2 ${sample}`]);
});

it("leaves ordinary German words alone", () => {
  expect(offences({ "sample.tsx": "Warmwasser, Warmmiete, unklar, Klarheit" })).toEqual([]);
});

it("keeps one design across the frontend sources", () => {
  const files = { ...sources, "../../index.html": indexHtml };
  expect(Object.keys(files).length).toBeGreaterThan(100);
  expect(offences(files)).toEqual([]);
});
