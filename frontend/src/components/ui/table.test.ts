import postcss from "postcss";
import { expect, it } from "vitest";
import css from "./table.css?raw";
import xlCss from "./table-xl.css?raw";

// The `wide` table repeats the stacked rules for 900-1023 px; plain CSS has no way to share them.
function stackedDeclarations(query: RegExp, root: string, source = css) {
  const found: string[] = [];
  postcss.parse(source).walkAtRules("media", media => {
    if (!query.test(media.params)) return;
    media.walkRules(rule => {
      if (rule.selector.includes(root)) found.push(rule.nodes.map(node => node.toString()).join(";"));
    });
  });
  return found;
}

it("keeps the stacked rules of a wide table equal to those of every table", () => {
  const narrow = stackedDeclarations(/^\(max-width: 899\.98px\)$/, ".table-wrap");
  const wide = stackedDeclarations(/^\(min-width: 900px\) and \(max-width: 1023\.98px\)$/, ".table-wrap--wide");
  expect(narrow.length).toBeGreaterThan(8);
  expect(wide).toEqual(narrow);
});

// `wide="xl"` stacks up to 1280 px with the same rules.
it("keeps the stacked rules of an xl table equal to those of every table", () => {
  const narrow = stackedDeclarations(/^\(max-width: 899\.98px\)$/, ".table-wrap");
  const xl = stackedDeclarations(/^\(min-width: 1024px\) and \(max-width: 1279\.98px\)$/, ".table-wrap--xl", xlCss);
  expect(xl).toEqual(narrow);
});

// The heading of a stacked cell is its ::before. A choice cell fills its cell by `position: absolute; inset: 0` (index.css), which
// would lie over that heading: every stacked block puts the cell back into the flow, under the heading.
it("lays the choice cell of a stacked row under the heading of its cell", () => {
  const stacked = [
    stackedDeclarations(/^\(max-width: 899\.98px\)$/, "td > .choice-cell"),
    stackedDeclarations(/^\(min-width: 900px\) and \(max-width: 1023\.98px\)$/, "td > .choice-cell"),
    stackedDeclarations(/^\(min-width: 1024px\) and \(max-width: 1279\.98px\)$/, "td > .choice-cell", xlCss),
  ];
  for (const found of stacked) expect(found).toEqual(["position: static;margin-inline: -12px"]);
});

// A row that only hosts a nested table is a frame: the rows of the nested table must show their own hover, focus and
// press against the frame's resting background, so the frame rule has to win over every tint a row can get.
const stylesheets = import.meta.glob<string>("../../**/*.css", { query: "?raw", import: "default", eager: true });

function topLevel(text: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < text.length; i++) {
    if ("([".includes(text[i])) depth++;
    else if (")]".includes(text[i])) depth--;
    else if (text[i] === "," && depth === 0) { parts.push(text.slice(start, i)); start = i + 1; }
  }
  return [...parts, text.slice(start)];
}

/** Specificity of one selector as a number; `:where()` counts nothing, `:is()`, `:not()` and `:has()` their strongest argument. */
function specificity(selector: string): number {
  let ids = 0, classes = 0, types = 0;
  const rest = selector.replace(/:(where|is|not|has)\(((?:[^()]|\([^()]*\))*)\)/g, (_, name: string, args: string) => {
    if (name !== "where") {
      const strongest = Math.max(...topLevel(args).map(specificity));
      ids += Math.floor(strongest / 1e6); classes += Math.floor(strongest / 1e3) % 1e3; types += strongest % 1e3;
    }
    return " ";
  });
  ids += rest.match(/#[\w-]+/g)?.length ?? 0;
  classes += (rest.match(/\.[\w-]+|\[[^\]]*\]|:(?!:)[\w-]+/g)?.length ?? 0);
  types += (rest.replace(/\[[^\]]*\]|[.#:][\w-]+/g, " ").match(/(?:^|[\s>+~])[a-z][\w-]*/gi)?.length ?? 0);
  return ids * 1e6 + classes * 1e3 + types;
}

it("keeps the frame of a nested table free of every row tint", () => {
  const frame = postcss.parse(css).nodes.find((node): node is postcss.Rule =>
    node.type === "rule" && node.selector.includes(":only-child .data-table)"));
  expect(frame?.selector).toBe(".data-table > tbody > tr:has(> :is(td, th):only-child .data-table)");
  expect(frame!.nodes.map(node => node.toString())).toEqual(["background: none"]);

  const tints: { selector: string; weight: number }[] = [];
  for (const sheet of Object.values(stylesheets)) {
    postcss.parse(sheet).walkRules(rule => {
      const tinted = rule.nodes.some(node => node.type === "decl" && /^background(-color)?$/.test(node.prop)
        && !/^(none|transparent)$/.test(node.value));
      if (!tinted) return;
      for (const selector of topLevel(rule.selector)) {
        const subject = selector.trim().replace(/^:where\((.*)\)$/, "$1").split(/[\s>+~]+(?![^(]*\))/).pop()!;
        if (/^tr\b/.test(subject) && /:(hover|focus-within|active)|\[(aria-selected|data-selected)/.test(subject)
          && /\.(data-table|table-wrap)\b/.test(selector)) tints.push({ selector: selector.trim(), weight: specificity(selector) });
      }
    });
  }
  // The hover, selected, focus-within and press rules exist; a scan that finds none would prove nothing.
  expect(tints.length).toBeGreaterThanOrEqual(3);
  for (const tint of tints) expect(specificity(frame!.selector), tint.selector).toBeGreaterThan(tint.weight);
});

// A key/value table shows no reaction on rows without a control: its rule has to win over every tint a row can get.
it("keeps the rows of a read-only key/value table free of every row tint", () => {
  const readOnly = postcss.parse(css).nodes.find((node): node is postcss.Rule =>
    node.type === "rule" && node.selector.includes(":not(:has(a, button"));
  expect(readOnly?.selector).toBe(".data-table:not(:has(> thead)) > tbody > tr:not(:has(a, button, [tabindex], .ui-select, .ui-date))");
  expect(readOnly!.nodes.map(node => node.toString())).toEqual(["background: none"]);
  for (const sheet of Object.values(stylesheets)) {
    postcss.parse(sheet).walkRules(rule => {
      if (!rule.nodes.some(node => node.type === "decl" && /^background(-color)?$/.test(node.prop) && !/^(none|transparent)$/.test(node.value))) return;
      for (const selector of topLevel(rule.selector)) {
        const subject = selector.trim().replace(/^:where\((.*)\)$/, "$1").split(/[\s>+~]+(?![^(]*\))/).pop()!;
        if (/^tr\b/.test(subject) && /:(hover|focus-within|active)/.test(subject) && /\.(data-table|table-wrap)\b/.test(selector)) {
          expect(specificity(readOnly!.selector), selector).toBeGreaterThan(specificity(selector));
        }
      }
    });
  }
});

// A table of records that are not targets takes no hover or press tint: its rule has to win over every tint a row can get,
// except the one a row gets while it holds the focus.
it("keeps the rows of a static table free of the hover and press tint", () => {
  const rule = postcss.parse(css).nodes.find((node): node is postcss.Rule =>
    node.type === "rule" && node.selector.startsWith(".table-wrap[data-static-rows]"));
  expect(rule?.selector).toBe(".table-wrap[data-static-rows] > .data-table > tbody > tr:not(:focus-within)");
  expect(rule!.nodes.map(node => node.toString())).toEqual(["background: none"]);
  let tints = 0;
  for (const sheet of Object.values(stylesheets)) {
    postcss.parse(sheet).walkRules(rule2 => {
      if (!rule2.nodes.some(node => node.type === "decl" && /^background(-color)?$/.test(node.prop) && !/^(none|transparent)$/.test(node.value))) return;
      for (const selector of topLevel(rule2.selector)) {
        const subject = selector.trim().replace(/^:where\((.*)\)$/, "$1").split(/[\s>+~]+(?![^(]*\))/).pop()!;
        if (/^tr\b/.test(subject) && /:(hover|active)/.test(subject) && !/:focus-within/.test(subject) && /\.(data-table|table-wrap)\b/.test(selector)) {
          tints++;
          expect(specificity(rule!.selector), selector).toBeGreaterThan(specificity(selector));
        }
      }
    });
  }
  expect(tints).toBeGreaterThanOrEqual(2);
});

// #1401: the focus area of a control fills its visual cell. A link that is the only link of its cell shows the ring on the
// cell; the ring of the link itself (3 px outside the words, from the global `.link` rule) has to give way to it.
it("draws the focus of a link that is alone in its cell on the whole cell", () => {
  const rules = new Map<string, string[]>();
  postcss.parse(css).walkRules(rule => { rules.set(rule.selector, rule.nodes.map(node => node.toString())); });
  const cell = ".table-wrap td:has(> a:not(.btn):only-of-type:focus-visible)";
  const link = ".table-wrap td > a:not(.btn):only-of-type:focus-visible";
  expect(rules.get(cell)).toEqual(["outline: 3px solid currentColor", "outline-offset: -3px"]);
  expect(rules.get(link)).toEqual(["outline: none"]);
  // The global rule that rings a `.link` from outside.
  expect(specificity(link)).toBeGreaterThan(specificity(":is(.btn--primary, .link):focus-visible"));
});

// A cell whose last line is a link keeps 12 px below it, so that the 44 px target stays inside the cell; a negative
// margin takes back what that padding adds to the base 6 px, so a stacked row leaves the same gap after its last line
// whether or not that line is a link.
it.each([
  [/^\(max-width: 899\.98px\)$/, ".table-wrap td:has(a:not(.btn):last-child)"],
  [/^\(min-width: 900px\) and \(max-width: 1023\.98px\)$/, ".table-wrap--wide td:has(a:not(.btn):last-child)"],
])("leaves the same room after a stacked cell that ends in a link as after any other (%s)", (query, linkCell) => {
  const px = (rule: postcss.Rule, prop: string) => {
    const decl = rule.nodes.find((node): node is postcss.Declaration => node.type === "decl" && node.prop === prop);
    return decl ? parseFloat(decl.value) : 0;
  };
  let base = 0, link = 0, margin = 0;
  postcss.parse(css).walkAtRules("media", media => {
    if (!query.test(media.params)) return;
    media.walkRules(rule => {
      if (rule.selector.endsWith("> tbody > tr > :is(td, th)") && rule.nodes.some(node => node.type === "decl" && node.prop === "padding-block")) base = px(rule, "padding-block");
      if (rule.selector === linkCell) { link = px(rule, "padding-block-end"); margin = px(rule, "margin-block-end"); }
    });
  });
  expect(base).toBe(6);
  expect(link).toBe(12);
  expect(link + margin).toBe(base);
});
