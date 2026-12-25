import postcss from "postcss";
import { expect, it } from "vitest";
import index from "../index.css?raw";
import table from "../components/ui/table.css?raw";
import dashboard from "../pages/DashboardPage.css?raw";
import journey from "../pages/SettlementJourney.css?raw";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

// The hover, focus and pressed states of the work overview and the notice list (#1517, #1401 detail checklist): one fill for
// hover (`--accent`) and a darker one for pressed (`--row-pressed`, the tint of a pressed table row), on the whole tile or row.
const sheets = [index, table, dashboard].map(css => postcss.parse(css));
const surfaces: Record<string, RegExp> = {
  "figure tile": /\.today-totals a(?![\w-])/,
  "quick action": /\.today-quick-action(?![\w-])/,
  "work row": /\.today-record-fields(?![\w-])/,
  "filter": /\.today-filter(?![\w-])(?!\[)/,
  "notice row": /\.meldung-row(?![\w-])/,
};

function fills(surface: RegExp) {
  const found: Record<"hover" | "active", Set<string>> = { hover: new Set(), active: new Set() };
  for (const root of sheets) {
    root.walkRules(rule => {
      const fill = rule.nodes.find((node): node is postcss.Declaration => node.type === "decl" && /^background(?:-color)?$/.test(node.prop))?.value;
      for (const selector of rule.selectors) {
        if (!surface.test(selector) || fill === undefined) continue;
        for (const state of ["hover", "active"] as const) if (new RegExp(`:${state}(?![\\w-])`).test(selector)) found[state].add(fill);
      }
    });
  }
  return found;
}

it.each(Object.entries(surfaces))("fills the whole %s with one tint when hovered and a darker one when pressed", (_, surface) => {
  const { hover, active } = fills(surface);
  expect([...hover]).toEqual(["hsl(var(--accent))"]);
  expect([...active]).toEqual(["var(--row-pressed)"]);
});

it("takes the pressed tint of a list row from one token", () => {
  expect(index).toMatch(/--row-pressed:\s*color-mix\(in srgb, hsl\(var\(--accent\)\) 90%, hsl\(var\(--foreground\)\)\)/);
  expect(table).toMatch(/tbody tr:active \{ background: var\(--row-pressed\)/);
});

it("gives the link of a key/value row its 44 px target inside the gap of its rows, so it never reaches a neighbour", () => {
  const root = postcss.parse(journey);
  const own: Record<string, string> = {}, target: Record<string, string> = {};
  const gaps: string[] = [];
  root.walkRules(rule => {
    if (rule.selector === ".settlement-context dd a") rule.walkDecls(declaration => { own[declaration.prop] = declaration.value; });
    if (rule.selector === ".settlement-context dd a::after") rule.walkDecls(declaration => { target[declaration.prop] = declaration.value; });
    if (rule.selector === ".settlement-context dl") rule.walkDecls("gap", declaration => { gaps.push(declaration.value); });
  });
  expect(own["min-height"]).toBe("0");
  expect(own.position).toBe("relative");
  expect(target.position).toBe("absolute");
  expect(target["inset-block"]).toBe("min(0px, calc((100% - 44px) / 2))");
  // A one-line value is about 22 px high: its target reaches 11 px above and below, which the gap between the rows must hold
  // (16 px, the rhythm scale's next step above 8 px); the narrow layout keeps the gap of the wide one.
  expect(gaps).toEqual(["16px"]);
});

it("never hyphenates the title of a dialog", () => {
  const manual: string[] = [];
  postcss.parse(index).walkRules(rule => {
    if (/\.dialog-heading :is\(h1, h2, h3\)/.test(rule.selector)) rule.walkDecls("hyphens", declaration => { manual.push(declaration.value); });
  });
  expect(manual).toEqual(["manual"]);
});

// Free text of the work pages (a tenant, a property, a unit, a task, a message, a template, a label, a note, a file name) may be 70 or
// more characters without a space (#1517). In a table it goes through `.cell-text`, which breaks it anywhere inside its cell and keeps
// the table inside its card; amounts and dates are no free text and keep their one line. In a wide table side by side it is held
// to 32 characters, so a word of up to 32 characters (a cost label) stays whole however long the text of the other columns is.
// `.cell-name`, the 10 rem name of the shared table, stays what it is on main: it would cut „Schornsteinfegergebühren“ in two.
it("breaks a token without a space anywhere in every free-text cell and holds it to 32 characters in a wide table", () => {
  const wrap: string[] = [];
  const held: Record<string, string>[] = [];
  const names: string[] = [];
  postcss.parse(table).walkRules(rule => {
    if (rule.selector === ".table-wrap .cell-text") rule.walkDecls("overflow-wrap", declaration => { wrap.push(declaration.value); });
    if (rule.selector === ".table-wrap--wide .cell-text") {
      const declarations: Record<string, string> = {};
      rule.walkDecls(declaration => { declarations[declaration.prop] = declaration.value; });
      declarations.query = (rule.parent as postcss.AtRule).params;
      held.push(declarations);
    }
    if (/\.cell-name\b/.test(rule.selector)) names.push(`${(rule.parent as postcss.AtRule).params ?? ""}|${rule.selector}|${rule.nodes.map(node => node.toString()).join(";")}`);
  });
  expect(wrap).toEqual(["anywhere"]);
  expect(held).toEqual([{ display: "inline-block", "max-width": "32ch", query: "(min-width: 1024px)" }]);
  expect(names).toEqual([
    "|.table-wrap--wide .cell-name|overflow-wrap: anywhere",
    "(min-width: 1024px)|.table-wrap--wide .cell-name|display: inline-block;max-width: 10rem;overflow-wrap: break-word",
  ]);
});

// A caption of a stacked table is no table box any more and would shrink to its widest word (one letter per line at 360 px).
it("gives the caption of a stacked table the full width, in both stacked blocks", () => {
  const found: Record<string, string>[] = [];
  postcss.parse(table).walkRules(rule => {
    if (!/^\.table-wrap(--wide)? > table > caption$/.test(rule.selector)) return;
    const declarations: Record<string, string> = { selector: rule.selector, query: (rule.parent as postcss.AtRule).params };
    rule.walkDecls(declaration => { declarations[declaration.prop] = declaration.value; });
    found.push(declarations);
  });
  expect(found).toEqual([
    { selector: ".table-wrap > table > caption", query: "(max-width: 899.98px)", display: "block", width: "100%", "text-align": "start" },
    { selector: ".table-wrap--wide > table > caption", query: "(min-width: 900px) and (max-width: 1023.98px)", display: "block", width: "100%", "text-align": "start" },
  ]);
});

// The „Nächster Schritt“ bar of the overview sticks to the bottom: the room it takes is the scroll margin of every control, so the
// keyboard never scrolls a focused row under it.
it("keeps every control clear of the sticky bar when the keyboard scrolls it into view", () => {
  const margins: string[] = [];
  postcss.parse(index).walkRules(rule => {
    if (rule.selector === ":where(.app-main) :is(a, button, summary, [tabindex], textarea, :is(input, :where(.ui-select-trigger, .ui-select-carrier)))")
      rule.walkDecls("scroll-margin-block-end", declaration => { margins.push(declaration.value); });
  });
  expect(margins).toEqual(["var(--sticky-clearance, 0px)"]);
});

const cells: [string, RegExp[]][] = [
  ["pages/FristenmonitorPage.tsx", [/cell-text">\{it\.reference\}/, /cell-text">\{prettyDetail\(it\.detail\)\}/]],
  ["pages/LettersPage.tsx", [/cell-text">\{item\.recipient_name\}/, /cell-text">\{item\.subject\}/]],
  ["pages/ReportsPage.tsx", [/cell-text[^"]*">\{row\.label\}/, /cell-text[^"]*">\{row\.note\}/, /cell-text">\{row\.category_name\}/]],
  ["pages/SettlementsPage.tsx", [/cell-text">\{settlementContext\(run, records\)\.property\}/]],
  ["pages/SettlementDetailPage.tsx", [/cell-text">\{ln\.label\}<\/strong>/, /cell-text">\{getCategoryLabel\(ln\.cost_category_code\)\}/, /cell-text">\{ln\.note\}/, /cell-text">\{result \? result\.word : ln\.label\}<\/span><\/th>/, /cell-text">\{advanceSummaryLabel\}/]],
  ["components/HeatingInputs.tsx", [/cell-text">\{label\}/, /cell-text">\{row\.reason \|\| "—"\}/]],
  ["components/SettlementCorrectionGroup.tsx", [/cell-text">\{label\(draft\)\}/]],
];
it.each(cells)("puts the free text of a cell of %s into .cell-text", (file, expected) => {
  const source = readFileSync(resolve(__dirname, "..", file), "utf8");
  for (const cell of expected) expect(source).toMatch(cell);
});

it("breaks free text of the work overview and a card of the work pages anywhere, and keeps a date on one line", () => {
  const wrapped: string[] = [];
  const nowrap: string[] = [];
  postcss.parse(dashboard).walkRules(rule => {
    rule.walkDecls("overflow-wrap", declaration => { if (declaration.value === "anywhere") wrapped.push(rule.selector); });
    rule.walkDecls("white-space", declaration => { if (declaration.value === "nowrap") nowrap.push(rule.selector); });
  });
  expect(wrapped.join(" ")).toContain(".today-record-fields > :not(:first-child, :last-child)");
  expect(wrapped.join(" ")).toContain(".today-dossier-fields :is(dt, dd)");
  expect(wrapped.join(" ")).toContain(".today-dossier-heading");
  expect(nowrap).toContain(".today-record-fields time, .today-dossier-fields time");
  for (const file of ["pages/TasksPage.tsx", "pages/MeldungenPage.tsx"]) {
    expect(readFileSync(resolve(__dirname, "..", file), "utf8")).toMatch(/className="card [^"]*\[overflow-wrap:anywhere\]"/);
  }
});
