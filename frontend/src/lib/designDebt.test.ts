import postcss from "postcss";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"],
  { eager: true, import: "default", query: "?raw" });
type Counts = Record<string, number>;
const groups = import.meta.glob<{ sites: Record<string, Counts>; tableRules?: Record<string, string[]> }>("./design-debt/p[1-6].json",
  { eager: true, import: "default" });

const lines = {
  fonts: /fontFamily|var\(--mono\)|font-mono/,
  colours: /(?:^|["'` (,:])#[\da-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(|\b(?:color|background|border\w*|outline|fill|stroke)\s*:\s*["'`](?=[^"'`])/,
  palette: /\b[\w-]+-(?:(?:black|white)\b|(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d+)/,
  aliases: /var\(--(?:color-primary|bg-content|text(?:-muted)?|border|mono)\)/,
};

function counts(file: string, source: string) {
  const values: Counts = {
    tables: (source.match(/<table\b/g) ?? []).length,
    confirms: (source.match(/window\.confirm\s*\(/g) ?? []).length,
    dialogs: (source.match(/<dialog\b|\brole\s*[:=]\s*(?:\{\s*)?["'`](?:alert)?dialog["'`]/g) ?? []).length,
    months: (source.match(/<(?:input|Select|select)\b[^>]*?\bvalue=\{(?:[\w.]*[Mm]onth\b|[\w.]*_month\b)[^}]*\}/g) ?? []).length,
  };
  if (file === "components/ui/date-field.tsx") {
    values.tables--;
    values.dialogs--;
  }
  if (file === "components/ui/table.tsx") values.tables--;
  if (file === "components/SepaExport.tsx") values.months--; // Already shows names.
  for (const [name, pattern] of Object.entries(lines)) {
    values[name] = source.split("\n").filter(line => !/^\s*(?:\/\/|\/\*|\*)/.test(line) && pattern.test(line)).length;
  }
  if (file === "components/ui/popup.ts") values.fonts--; // Reads the computed style.
  return Object.fromEntries(Object.entries(values).filter(([, count]) => count !== 0));
}

it("matches every outstanding occurrence to exactly one screen group", () => {
  const expected: Record<string, Counts> = {};
  expect(Object.keys(groups)).toHaveLength(6);
  for (const group of Object.values(groups)) {
    for (const [file, debt] of Object.entries(group.sites ?? {})) {
      expect(expected[file], file).toBeUndefined();
      expected[file] = debt;
    }
  }
  const actual: Record<string, Counts> = {};
  for (const [path, source] of Object.entries(sources)) {
    const file = path.slice(3);
    const debt = counts(file, source);
    if (Object.keys(debt).length) actual[file] = debt;
  }
  expect(actual).toEqual(expected);
});

it.each(["bg-black/40", "hover:text-white/80", "border-red-500"])("rejects %s", value => {
  expect(counts("page.tsx", value)).toEqual({ palette: 1 });
});

// Foundation already checks local stacking. Track the remaining global and
// scrolling exceptions here until the settlement and dashboard conversions.
it("retires the legacy table layouts with their groups", () => {
  const styles = import.meta.glob<string>(["../index.css", "../pages/DashboardPage.css"],
    { eager: true, import: "default", query: "?raw" });
  const expected = Object.values(groups).flatMap(group =>
    Object.entries(group.tableRules ?? {}).flatMap(([file, selectors]) =>
      selectors.map(selector => file + " " + selector)));
  const found: string[] = [];
  for (const [path, css] of Object.entries(styles)) {
    postcss.parse(css).walkRules(rule => {
      if (/reserve-ledger-table|settlement-detail .*table|\.paged-list \.paged-table|^\.today-amounts$/.test(rule.selector)) {
        found.push(path.slice(3) + " " + rule.selector);
      }
    });
  }
  expect(found.sort()).toEqual(expected.sort());
});

it.each(['<dialog>', '<div role="dialog">', '<div role={"alertdialog"}>', "{ role: 'dialog' }"])("counts %s", source => {
  expect(counts("page.tsx", source)).toEqual({ dialogs: 1 });
});
