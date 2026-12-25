import postcss from "postcss";
import { expect, it } from "vitest";
import index from "../index.css?raw";
import table from "../components/ui/table.css?raw";
import dashboard from "../pages/DashboardPage.css?raw";
import journey from "../pages/SettlementJourney.css?raw";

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
