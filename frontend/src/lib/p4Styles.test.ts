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
  "work row arrow": /\.today-row-arrow(?![\w-])/,
  "filter": /\.today-filter(?![\w-])(?!\[)/,
  "notice row": /\.meldung-row(?![\w-])/,
};

function fills(surface: RegExp) {
  const found: Record<"hover" | "active", Set<string>> = { hover: new Set(), active: new Set() };
  for (const root of sheets) {
    root.walkRules(rule => {
      const fill = rule.nodes.find((node): node is postcss.Declaration => node.type === "decl" && /^background(?:-color)?$/.test(node.prop))?.value;
      for (const selector of rule.selectors) {
        // The square of the open record is filled already; its tints have their own guard below.
        if (!surface.test(selector) || fill === undefined || selector.includes('[aria-current="true"]')) continue;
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

// The open record's square is dark with a white arrow: the light tint of the other squares would swallow the arrow.
it("keeps the square of the open record filled, with the tints of a primary button", () => {
  const open: Record<string, string> = {};
  const others: string[] = [];
  postcss.parse(dashboard).walkRules(rule => {
    const fill = rule.nodes.find((node): node is postcss.Declaration => node.type === "decl" && node.prop === "background")?.value;
    for (const selector of rule.selectors.filter(item => item.includes(".today-row-arrow") && fill !== undefined)) {
      const state = selector.match(/:(hover|active)(?![\w-])/)?.[1];
      if (!state) continue;
      if (selector.includes('[aria-current="true"]')) open[state] = fill!;
      else others.push(selector);
    }
  });
  expect(open).toEqual({ hover: "hsl(var(--primary-hover))", active: "color-mix(in srgb, hsl(var(--primary-hover)) 65%, hsl(var(--foreground)))" });
  expect(others.filter(selector => !selector.includes(":not(:disabled, [aria-current])"))).toEqual([]);
});

// Only the link of a row opens its target, and in the work overview the link is the arrow square: nothing else of the row reacts.
it("tints no work row, only its arrow square", () => {
  const tinted: string[] = [];
  postcss.parse(dashboard).walkRules(rule => {
    if (!rule.nodes.some(node => node.type === "decl" && /^background(?:-color)?$/.test(node.prop))) return;
    tinted.push(...rule.selectors.filter(selector => /\.today-row:(?:is\()?(?:hover|active|focus)/.test(selector) && !/\.today-row-arrow(?![\w-])/.test(selector)));
  });
  expect(tinted).toEqual([]);
});

it("hides an empty field of a stacked work row instead of showing a lone dash", () => {
  const hidden: string[] = [];
  postcss.parse(dashboard).walkRules(rule => {
    if (rule.selector === '[data-layout="mobile"] .today-record-fields > .today-empty') rule.walkDecls("display", declaration => { hidden.push(declaration.value); });
  });
  expect(hidden).toEqual(["none"]);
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

// An ordinary word of the statement pages stays whole; a long string breaks where `BreakableText` puts it.
it("breaks no ordinary word on the statement pages", () => {
  const values: string[] = [];
  postcss.parse(journey).walkRules(rule => {
    if (rule.selector === ".settlement-journey") rule.walkDecls("overflow-wrap", declaration => { values.push(declaration.value); });
  });
  expect(values).toEqual(["break-word"]);
});

it("never hyphenates the title of a dialog", () => {
  const manual: string[] = [];
  postcss.parse(index).walkRules(rule => {
    if (/\.dialog-heading :is\(h1, h2, h3\)/.test(rule.selector)) rule.walkDecls("hyphens", declaration => { manual.push(declaration.value); });
  });
  expect(manual).toEqual(["manual"]);
});

// Free text of the work pages (a tenant, a property, a unit, a task, a message, a template, a label, a note, a file name) may be 70 or
// more characters without a space (#1517). It goes through `BreakableText`: a word of up to 30 characters never breaks inside the
// word, a longer string gets a break opportunity after every character. No class and no column carries a width cap for it, and
// `.cell-name`, the 10 rem name of the shared table, stays what it is on main.
it("keeps the shared table free of a width cap or a wrap rule for free text", () => {
  const rules: string[] = [];
  postcss.parse(table).walkRules(rule => {
    if (/\.cell-text\b/.test(rule.selector)) rules.push(rule.selector);
  });
  expect(rules).toEqual([]);
  const names: string[] = [];
  postcss.parse(table).walkRules(rule => {
    if (/\.cell-name\b/.test(rule.selector)) names.push(`${(rule.parent as postcss.AtRule).params ?? ""}|${rule.selector}|${rule.nodes.map(node => node.toString()).join(";")}`);
  });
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
  ["pages/FristenmonitorPage.tsx", [/<BreakableText>\{it\.reference\}/, /<BreakableText>\{prettyDetail\(it\.detail\)\}/]],
  ["pages/LettersPage.tsx", [/<BreakableText>\{item\.recipient_name\}/, /<BreakableText>\{item\.subject\}/, /<BreakableText>\{template\.body\}/]],
  ["pages/ReportsPage.tsx", [/<BreakableText>\{row\.label\}/, /<BreakableText>\{row\.note\}/, /<BreakableText>\{row\.category_name\}/]],
  ["pages/SettlementsPage.tsx", [/<BreakableText>\{settlementContext\(run, records\)\.property\}/, /<BreakableText>\{run\.lease_agreement_id/]],
  ["pages/SettlementDetailPage.tsx", [/<BreakableText>\{ln\.label\}/, /<BreakableText>\{getCategoryLabel\(ln\.cost_category_code\)\}/, /<BreakableText>\{ln\.note\}/, /<BreakableText>\{result \? result\.word : ln\.label\}/, /<BreakableText>\{advanceSummaryLabel\}/]],
  ["components/HeatingInputs.tsx", [/<BreakableText>\{label\}/, /<BreakableText>\{row\.reason \|\| "—"\}/]],
  ["components/SettlementCorrectionGroup.tsx", [/<BreakableText>\{label\(draft\)\}/]],
  ["pages/TasksPage.tsx", [/<h2><BreakableText>\{task\.title\}/, /<BreakableText>\{task\.note\}/]],
  ["pages/MeldungenPage.tsx", [/<BreakableText>\{item\.title\}/, /<BreakableText>\{item\.subject\}/]],
  ["components/today/WorkOverview.tsx", [/<BreakableText>\{row\.propertyName \?\? "—"\}/, /<BreakableText>\{row\.title\}/, /<BreakableText>\{selected\.task\.note\}/, /<BreakableText>\{selected\.deadline\.detail\}/, /<BreakableText>\{organizationName\}/]],
  ["components/SettlementContext.tsx", [/<BreakableText>\{context\.tenant\}/, /<BreakableText>\{context\.property\}/, /<BreakableText>\{context\.unit\}/]],
  ["components/SettlementCostEvidence.tsx", [/<BreakableText>\{`\$\{context\.tenant\} · \$\{context\.unit\}`\}/, /<BreakableText>\{context\.property\}/, /<BreakableText>\{line\.label\}/, /<BreakableText>\{evidence\.entry\.document_number\}/, /<FileName name=\{doc\.original_filename/]],
  ["components/DatevExport.tsx", [/<BreakableText>\{bank\.label\}/]],
];
it.each(cells)("puts the free text of %s through BreakableText", (file, expected) => {
  const source = readFileSync(resolve(__dirname, "..", file), "utf8");
  expect(source).toContain('/BreakableText"');
  for (const cell of expected) expect(source).toMatch(cell);
});

it("holds no wrap rule of its own for the free text of the overview, the tasks and the messages, and keeps a date on one line", () => {
  const wrapped: string[] = [];
  const nowrap: string[] = [];
  postcss.parse(dashboard).walkRules(rule => {
    rule.walkDecls("overflow-wrap", declaration => { if (declaration.value === "anywhere") wrapped.push(rule.selector); });
    rule.walkDecls("white-space", declaration => { if (declaration.value === "nowrap") nowrap.push(rule.selector); });
  });
  expect(wrapped).toEqual([".today-pagination p.empty-hint"]);
  expect(nowrap).toContain(".today-record-fields time, .today-dossier-fields time");
  for (const file of ["pages/TasksPage.tsx", "pages/MeldungenPage.tsx", "pages/LettersPage.tsx", "pages/ReportsPage.tsx"]) {
    expect(readFileSync(resolve(__dirname, "..", file), "utf8")).not.toMatch(/\[overflow-wrap:anywhere\]/);
  }
});
