import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"],
  { eager: true, import: "default", query: "?raw" });
type Counts = Record<string, number>;

// The two shared controls that draw a table of their own are the only table-styling rules outside `components/ui/table.css`:
// the calendar's day grid is a `table`, and the select inside a table cell keeps the width of its cell. Neither is a screen's table.
const sharedControlTableRules: Record<string, string[]> = {
  "components/ui/date-field.css": [
    ".ui-date-calendar table",
    ".ui-date-calendar table th",
    ".ui-date-calendar table tbody tr:hover",
    ".ui-date-calendar table td",
    ".ui-date-calendar table td",
  ],
  "components/ui/select.css": ["td > .ui-select"],
};

const lines = {
  fonts: /fontFamily|var\(--mono\)|font-mono/,
  colours: /(?:^|["'` (,:])#[\da-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(|\b(?:color|background|border\w*|outline|fill|stroke)\s*:\s*["'`](?=[^"'`])/,
  palette: /\b[\w-]+-(?:(?:black|white)\b|(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d+)/,
  aliases: /var\(--(?:color-primary|bg-content|text(?:-muted)?|border|mono)\)/,
};

function counts(file: string, source: string) {
  const values: Counts = {
    tables: (source.match(/<table\b/g) ?? []).length,
    // The browser draws these in its own look and language: `confirms` counts a call of confirm, alert or prompt on the window.
    confirms: (source.match(/\b(?:window|globalThis)\.(?:confirm|alert|prompt)\s*\(|(?<![\w.$])(?:alert|prompt)\s*\(/g) ?? []).length,
    dialogs: (source.match(/<dialog\b|\brole\s*[:=]\s*(?:\{\s*)?["'`](?:alert)?dialog["'`]/g) ?? []).length,
    months: (source.match(/<(?:input|Select|select)\b[^>]*?\bvalue=\{(?:[\w.]*[Mm]onth\b|[\w.]*_month\b)[^}]*\}/g) ?? []).length,
  };
  if (file === "components/ui/date-field.tsx") {
    values.tables--;
    values.dialogs--;
  }
  if (file === "components/ui/table.tsx") values.tables--;
  for (const [name, pattern] of Object.entries(lines)) {
    values[name] = source.split("\n").filter(line => !/^\s*(?:\/\/|\/\*|\*)/.test(line) && pattern.test(line)).length;
  }
  if (file === "components/ui/popup.ts") values.fonts--; // Reads the computed style.
  return Object.fromEntries(Object.entries(values).filter(([, count]) => count !== 0));
}

// No screen group has anything left to convert: every file holds zero sites. A new raw table, native confirmation, hand-made dialog,
// month field, inline font or colour, legacy alias or palette colour fails here, with the file that holds it.
it("finds no outstanding occurrence in any file", () => {
  const actual: Record<string, Counts> = {};
  for (const [path, source] of Object.entries(sources)) {
    const file = path.slice(3);
    const debt = counts(file, source);
    if (Object.keys(debt).length) actual[file] = debt;
  }
  expect(actual).toEqual({});
});

it.each(["bg-black/40", "hover:text-white/80", "border-red-500"])("rejects %s", value => {
  expect(counts("page.tsx", value)).toEqual({ palette: 1 });
});

it.each(["window.confirm('Löschen?')", "window.alert('Fertig')", "globalThis.prompt('Name')", "alert('Fertig')", "if (!window.confirm(`Löschen?`)) return;"])("counts the native dialog %s", source => {
  expect(counts("page.tsx", source)).toEqual({ confirms: 1 });
});

it.each(["await confirm({ title: 'Löschen?' })", "function confirm() {}", "<p role=\"alert\">Fehler</p>", "toast.alert('x')", "dialog.prompt('x')"])("does not count %s", source => {
  expect(counts("page.tsx", source)).toEqual({});
});

it("tracks month pickers even when they already show names", () => {
  expect(counts("components/SepaExport.tsx", "<Select value={month} />")).toEqual({ months: 1 });
});

it("keeps every table-styling rule in the table kit", () => {
  const styles = import.meta.glob<string>(["../**/*.css", "!../components/ui/table.css", "!../components/ui/table-xl.css"],
    { eager: true, import: "default", query: "?raw" });
  const expected: Counts = {};
  for (const [file, selectors] of Object.entries(sharedControlTableRules)) {
    for (const selector of selectors) expected[file + " " + selector] = (expected[file + " " + selector] ?? 0) + 1;
  }
  const found: Counts = {};
  for (const [path, css] of Object.entries(styles)) {
    postcss.parse(css).walkRules(rule => {
      if (/\b(?:table|thead|tbody|tfoot|tr|th|td|(?<!-)(?:caption|colgroup|col)(?!-)|data-label|data-header|today-amounts)\b/i.test(rule.selector) ||
          rule.nodes.some(node => node.type === "decl" && (
            /^(table-layout|border-collapse|border-spacing|caption-side)$/.test(node.prop) ||
            (node.prop === "display" && /^(inline-)?table\b/.test(node.value))
          ))) {
        const key = path.slice(3) + " " + rule.selector;
        found[key] = (found[key] ?? 0) + 1;
      }
    });
  }
  expect(found).toEqual(expected);
});

it.each(['<dialog>', '<div role="dialog">', '<div role={"alertdialog"}>', "{ role: 'dialog' }"])("counts %s", source => {
  expect(counts("page.tsx", source)).toEqual({ dialogs: 1 });
});

// Text sizes the 14 px check of `designFoundation.test.ts` cannot weigh: the keywords below the floor (`smaller` and `larger`
// depend on their surroundings) and a size put together at run time, in a style value or in a `text-[…]` utility.
const sizeKeyword = /(?<![\w-])(?:xx-small|x-small|small|smaller|larger)(?![\w-])/;
const sizeName = /^(fontSize|font-size|font)$/;

function unweighedSizes(file: string, source: string) {
  const found: string[] = [];
  if (file.endsWith(".css")) {
    postcss.parse(source).walkDecls(/^font(-size)?$/, declaration => {
      if (sizeKeyword.test(declaration.value)) found.push(`${file} ${declaration.prop}: ${declaration.value}`);
    });
    return found;
  }
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
  const report = (node: ts.Node) => found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
  (function value(node: ts.Node) {
    const weigh = (given: ts.Expression) => {
      if (ts.isStringLiteralLike(given)) { if (sizeKeyword.test(given.text)) report(given); }
      else if (ts.isTemplateExpression(given)) report(given);
      else if (ts.isParenthesizedExpression(given) || ts.isAsExpression(given)) weigh(given.expression);
      else if (ts.isConditionalExpression(given)) { weigh(given.whenTrue); weigh(given.whenFalse); }
    };
    if (ts.isPropertyAssignment(node) && sizeName.test(node.name.getText().replace(/["']/g, ""))) weigh(node.initializer);
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
      && ts.isPropertyAccessExpression(node.left) && sizeName.test(node.left.name.text)) weigh(node.right);
    ts.forEachChild(node, value);
  })(tree);
  for (const match of source.matchAll(/\btext-\[(?:length:)?(\$\{|[^\]]+\])/g)) {
    if (match[1] === "${" || sizeKeyword.test(match[1])) found.push(`${file} ${match[0]}`);
  }
  return found;
}

it("writes no text size as a keyword or a computed value", () => {
  const styles = import.meta.glob<string>("../**/*.css", { eager: true, import: "default", query: "?raw" });
  expect(Object.keys(styles).length).toBeGreaterThan(3);
  expect(Object.entries({ ...styles, ...sources }).flatMap(([path, source]) => unweighedSizes(path.slice(3), source))).toEqual([]);
});

it.each([
  ["a.css", ".a { font-size: small }"],
  ["a.css", ".a { font: larger/1.5 serif }"],
  ["a.tsx", "const s = { fontSize: \"x-small\" };"],
  ["a.tsx", "const s = { \"font-size\": wide ? \"1rem\" : \"smaller\" };"],
  ["a.tsx", "const s = { fontSize: `${size}px` };"],
  ["a.ts", "element.style.font = `${size}px serif`;"],
  ["a.tsx", "const a = <p className=\"text-[small]\">x</p>;"],
  ["a.tsx", "const a = <p className={`text-[${size}px]`}>x</p>;"],
])("finds a size it cannot weigh: %s %s", (file, source) => {
  expect(unweighedSizes(file, source)).toHaveLength(1);
});

it.each([
  ["a.css", ".a { font: small-caps 1rem/1.5 serif; font-variant: small-caps }"],
  ["a.tsx", "const s = { fontSize: \"0.9375rem\", size: \"small\" };"],
  ["a.tsx", "const a = <Button size=\"small\" className=\"text-sm\">x</Button>;"],
])("accepts it: %s %s", (file, source) => {
  expect(unweighedSizes(file, source)).toEqual([]);
});
