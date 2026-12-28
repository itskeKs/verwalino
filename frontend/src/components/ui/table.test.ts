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

// From 900 px a stacked row is a grid of label-over-value cells and a button keeps its natural width. These are all the
// declarations in which the two wider blocks differ from the phone block; each takes the place of the listed phone rule or adds to it.
const GRID_ONLY = [
  "display: grid;grid-template-columns: repeat(auto-fill, minmax(min(17.5rem, 100%), 1fr));column-gap: 16px;align-items: start;padding-block: 6px",
  "grid-column: 1 / -1",
  "display: flex;flex-wrap: wrap;gap: 8px",
  "flex: 0 0 100%;margin-bottom: -2px",
];
const PHONE_ONLY = ["display: flex;width: 100%"];
const without = (blocks: string[], extra: string[]) => blocks.filter(block => !extra.includes(block));
const WIDE = /^\(min-width: 900px\) and \(max-width: 1023\.98px\)$/;
const XL = /^\(min-width: 1024px\) and \(max-width: 1279\.98px\)$/;
const NARROW = /^\(max-width: 899\.98px\)$/;

it("keeps the stacked rules of a wide table equal to those of every table, beyond its grid of cells", () => {
  const narrow = stackedDeclarations(NARROW, ".table-wrap");
  const wide = stackedDeclarations(WIDE, ".table-wrap--wide");
  expect(narrow.length).toBeGreaterThan(8);
  expect(without(wide, GRID_ONLY)).toEqual(without(narrow, PHONE_ONLY));
});

// `wide="xl"` stacks up to 1280 px with the same rules, the grid included.
it("keeps the stacked rules of an xl table equal to those of a wide table", () => {
  const wide = stackedDeclarations(WIDE, ".table-wrap--wide");
  const xl = stackedDeclarations(XL, ".table-wrap--xl", xlCss);
  expect(xl).toEqual(wide);
});

function blockRules(query: RegExp, source: string) {
  const found: Record<string, string> = {};
  postcss.parse(source).walkAtRules("media", media => {
    if (query.test(media.params)) media.walkRules(rule => { found[rule.selector] = rule.nodes.map(node => node.toString()).join(";"); });
  });
  return found;
}

it.each([
  ["wide", WIDE, css], ["xl", XL, xlCss],
])("lays a stacked %s row out as a grid of cells, with the actions across the row at their natural width", (name, query, source) => {
  const rules = blockRules(query, source);
  const root = `.table-wrap--${name}`;
  // An ordinary word of 30 characters is up to 236 px wide in a stacked cell („Wohnungseigentümergemeinschaft“, semibold) and the
  // cell insets take 24 px: a narrower track breaks it in the middle. shared-details.feature measures it in the browser.
  expect(rules[`${root} > table > tbody > tr`]).toContain("display: grid;grid-template-columns: repeat(auto-fill, minmax(min(17.5rem, 100%), 1fr))");
  // Above and below as at the sides: 12 px from the edge of the row tint to the text, 6 px of the row and 6 px of the cell.
  expect(rules[`${root} > table > tbody > tr`]).toContain("padding-block: 6px");
  expect(rules[`${root} > table > tbody > tr > :is(td, th)`]).toContain("padding-block: 6px");
  expect(rules[`${root} > table > tbody > tr > :is(td:has(> :is(.actions, .btn, button:not([class]))), td[colspan], td:has(> .choice-cell), td:only-child)`])
    .toBe("grid-column: 1 / -1");
  expect(Object.values(rules).some(declarations => declarations.includes("display: flex;width: 100%"))).toBe(false);
});

// A stacked heading is the cell's `::before`: it inherits `white-space: nowrap` of a numeric cell unless it says otherwise.
it.each([["phone", NARROW, ".table-wrap td", css], ["wide", WIDE, ".table-wrap--wide > table > tbody > tr > td", css],
  ["xl", XL, ".table-wrap--xl > table > tbody > tr > td", xlCss]])(
  "lets the heading of a stacked numeric cell wrap (%s)", (_, query, cell, source) => {
    const heading = blockRules(query, source)[`${cell}:is([data-header], [data-label]:not([data-label=""]))::before`];
    expect(heading).toContain("white-space: normal");
  });

// A wider block stacks a table while a table nested in one of its cells still stands in columns: that table keeps its header row,
// so it must get neither the headings in its cells nor lose an empty cell of a column.
it.each([["wide", WIDE, css], ["xl", XL, xlCss]])(
  "gives only the cells of its own table a heading and hides only their empty cells (%s)", (name, query, source) => {
    const own = `.table-wrap--${name} > table > tbody > tr > td`;
    const rules = Object.keys(blockRules(query, source)).filter(selector => /::before|:empty/.test(selector));
    expect(rules.length).toBeGreaterThan(3);
    expect(rules.filter(selector => !selector.startsWith(own))).toEqual([]);
  });

// The outermost table of a card hangs into the card padding: the 12 px cell inset would otherwise add to it.
it.each([["phone", NARROW, ".table-wrap", css], ["wide", WIDE, ".table-wrap--wide", css], ["xl", XL, ".table-wrap--xl", xlCss]])(
  "starts the text of a stacked row at the text edge of its card (%s)", (_, query, root, source) => {
    expect(blockRules(query, source)[`.card ${root}:not(td .table-wrap)`]).toBe("margin-inline: -12px;max-width: none");
  });

it("reserves the card insets, borders and one pair of cell insets for the actions of a stacked row", () => {
  const rules = blockRules(NARROW, css);
  expect(rules[":where(td .actions, td .form-actions)"]).toBe("max-inline-size: min(100%, calc(100vw - 2 * var(--gutter) - 34px))");
});

// A key/value table gives its label column room for the longest label beside a wide value, only where the table is not stacked.
// A table cell ignores `min()` with a percentage, so the share is one of the wrapper, which is the size container for it. A size
// container takes no width from its content, so it says its own: as a flex item it would otherwise be 0 px wide.
it("sizes the label column of a key/value table from 900 px", () => {
  const rules = blockRules(/^\(min-width: 900px\)$/, css);
  expect(rules[':where(.data-table:not(:has(> thead)) > tbody > tr > th[scope="row"]:first-child:has(+ td:last-child))']).toBe("width: min(28rem, 45cqi)");
  expect(rules['.table-wrap:has(> .data-table > tbody > tr > th[scope="row"]:first-child + td:last-child)']).toBe("container-type: inline-size;width: 100%");
});

// A filled badge has the lightness of the hover tint: a line in its own ink keeps its edge visible on a hovered row.
it("gives a filled badge in a table row an edge that shows at rest too", () => {
  const found = postcss.parse(css).nodes.filter((node): node is postcss.Rule => node.type === "rule" && node.selector.includes(".badge"))
    .map(rule => `${rule.selector}|${rule.nodes.map(node => node.toString()).join(";")}`);
  expect(found).toContain(".table-wrap tbody tr .badge:not(.badge--outline)|box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 30%, transparent)");
});

// The heading of a nested table hyphenates like every heading, also a code in it (a document number, a hash), which no cell breaks.
it("does not hyphenate a heading inside a table cell", () => {
  const rules: Record<string, string> = {};
  postcss.parse(css).walkRules(rule => { rules[rule.selector] = rule.nodes.map(node => node.toString()).join(";"); });
  expect(rules[".table-wrap td :is(h2, h3, h4)"]).toBe("hyphens: manual");
});

it("keeps no rule for the removed paged table", () => {
  expect(css).not.toContain("paged-table");
});

it("colours a link of a list cell in the link colour and underlines it only on hover", () => {
  const rules: Record<string, string> = {};
  postcss.parse(css).walkRules(rule => { rules[rule.selector] = rule.nodes.map(node => node.toString()).join(";"); });
  expect(rules["td a:where(.data-table a)"]).toBe("color: hsl(var(--primary));font-weight: 600;text-decoration: none");
  expect(rules["td a:where(.data-table a:not(.btn)):hover"]).toBe("text-decoration: underline");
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
