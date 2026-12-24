import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";
import indexCss from "../index.css?raw";

const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});

// Size, margin and shrink utilities on a choice: the shared rule owns its 20px box.
const choiceSizing = /(?:^|[\s"'\x60:])!?(?:(?:min-|max-)?[wh]-|size-|(?:flex-)?shrink-|m[trblxy]?-)/;

it("recognises every sizing utility a choice must not carry", () => {
  for (const sized of ["h-4 w-4", "size-5", "shrink-0", "flex-shrink-0", "md:flex-shrink-0", "!min-w-0", "mt-1", "x mx-2"]) {
    expect(choiceSizing.test(sized), sized).toBe(true);
  }
  for (const plain of ["", "choice-cell", "sr-only", "accent-primary", "overflow-hidden"]) {
    expect(choiceSizing.test(plain), plain).toBe(false);
  }
});

it("keeps file selection, suggestions and choice sizing in shared controls", () => {
  const violations: string[] = [];
  for (const [path, text] of Object.entries(sources)) {
    if (!/datalist|checkbox|radio|file/i.test(text)) continue;
    const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true);
    const attrs = (element: ts.JsxElement | ts.JsxSelfClosingElement | ts.JsxOpeningElement) => new Map(
      (ts.isJsxElement(element) ? element.openingElement : element).attributes.properties.filter(ts.isJsxAttribute)
        .map(attr => [attr.name.getText(source), attr.initializer?.getText(source) ?? ""]));
    function visit(node: ts.Node) {
      if (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) {
        const props = attrs(node);
        const type = props.get("type")?.replace(/[{}"'\x60\s]/g, "");
        const choice = type === "checkbox" || type === "radio";
        const tag = (element: ts.Node) => ts.isJsxElement(element) ? element.openingElement.tagName.getText(source) : "";
        let ancestor: ts.Node | undefined = node.parent;
        while (ancestor && tag(ancestor) !== "label") ancestor = ancestor.parent;
        // A choice in a table cell fills the whole cell through `.choice-cell`, so hover,
        // pressed and focus cover the cell padding too: the label is the cell's only content.
        let cell: ts.Node | undefined = ancestor;
        while (cell && !/^t[dh]$/.test(tag(cell))) cell = cell.parent;
        const unfilled = choice && cell && !(ancestor && ancestor.parent === cell
          && /(?:^|[\s"'\x60])choice-cell(?:$|[\s"'\x60])/.test(attrs(ancestor as ts.JsxElement).get("className") ?? "")
          && (cell as ts.JsxElement).children.filter(child => !ts.isJsxText(child) || child.text.trim()).length === 1);
        const sized = choiceSizing.test(props.get("className") ?? "")
          || /width|height|size|margin|flexShrink/i.test(props.get("style") ?? "")
          || props.has("width") || props.has("height");
        // The shared choice label owns display, gap and spacing: a `style` on it is a local copy.
        const styled = choice && ancestor && attrs(ancestor as ts.JsxElement).has("style");
        if (node.tagName.getText(source) === "datalist" || (choice && (sized || !ancestor)) || unfilled || styled
          || (type === "file" && path !== "../components/ui/file-field.tsx")) {
          violations.push(path + ":" + (source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1));
        }
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
  }
  expect(violations).toEqual([]);
});

// Tailwind's preflight sets `margin: 0` on p, headings, fieldset, button and lists with specificity
// (0,0,1). A rhythm rule whose target sits inside `:where()` has (0,0,0) and never reaches them, so the
// gap after a choice, a file field or a caption stayed 0 px. This resolves the cascade of the authored
// `margin-block-start` rules against that preflight reset.
function specificity(selector: string): [number, number, number] {
  const total: [number, number, number] = [0, 0, 0];
  let rest = selector;
  // The first functional group in the text is the outermost one; its arguments are measured on their own.
  for (let group = /:(where|is|not|has)\(/.exec(rest); group; group = /:(where|is|not|has)\(/.exec(rest)) {
    const open = group.index + group[0].length - 1;
    let depth = 0, end = open;
    for (; end < rest.length; end++) {
      if (rest[end] === "(") depth++;
      if (rest[end] === ")" && --depth === 0) break;
    }
    if (group[1] !== "where") {
      // :is, :not and :has count as their most specific argument.
      const weights = topLevelSelectors(rest.slice(open + 1, end)).map(specificity);
      const heaviest = weights.reduce((a, b) => (a[0] - b[0] || a[1] - b[1] || a[2] - b[2]) >= 0 ? a : b, [0, 0, 0]);
      total.forEach((_, i) => { total[i] += heaviest[i]; });
    }
    rest = rest.slice(0, group.index) + rest.slice(end + 1);
  }
  total[0] += (rest.match(/#[\w-]+/g) ?? []).length;
  total[1] += (rest.match(/\.[\w-]+|\[[^\]]*\]|(?<!:):[\w-]+/g) ?? []).length;
  total[2] += (rest.replace(/\[[^\]]*\]/g, "").match(/(?:^|[\s>+~])[a-z][\w-]*/g) ?? []).length;
  return total;
}

function topLevelSelectors(list: string): string[] {
  const parts: string[] = [];
  let depth = 0, start = 0;
  for (let i = 0; i <= list.length; i++) {
    if (list[i] === "(" || list[i] === "[") depth++;
    if (list[i] === ")" || list[i] === "]") depth--;
    if (i === list.length || (list[i] === "," && depth === 0)) { parts.push(list.slice(start, i).trim()); start = i + 1; }
  }
  return parts;
}

it("measures selector specificity the way the cascade does", () => {
  expect(specificity("p")).toEqual([0, 0, 1]);
  expect(specificity(":where(.a > label) + :is(p, button)")).toEqual([0, 0, 1]);
  expect(specificity(":where(.a) + fieldset:where(.form-grid)")).toEqual([0, 0, 1]);
  expect(specificity(".form-grid :where(label)")).toEqual([0, 1, 0]);
  expect(specificity("li:not(:is(.a), .b)")).toEqual([0, 1, 1]);
  expect(specificity("label:has(> :is([type=\"checkbox\"], [type=\"radio\"]))")).toEqual([0, 1, 1]);
});

const choice = "<label><input type=\"checkbox\"> Wahl</label>";
const caption = "<label>Text<input></label>";
const fileField = "<span class=\"ui-file-field\"><label>Datei</label><span class=\"ui-file\"></span></span>";
const fields = "<fieldset class=\"form-grid\"><label>A<input></label></fieldset>";

const rhythmCases: [string, string][] = [
  ...["p", "button", "fieldset", "h3", "ul"].map((next): [string, string] => [`a choice, then <${next}>`, choice + `<${next}></${next}>`]),
  ...["p", "button", "fieldset"].map((next): [string, string] => [`a caption, then <${next}>`, caption + `<${next}></${next}>`]),
  ...["p", "button", "fieldset"].map((next): [string, string] => [`a file field, then <${next}>`, fileField + `<${next}></${next}>`]),
  ["a paragraph, then a field grid in a fieldset", "<p></p>" + fields],
  ["a heading, then a field grid in a fieldset", "<h2></h2>" + fields],
  ["a field grid in a fieldset, then a paragraph", fields + "<p></p>"],
  // These already worked: they keep the cascade model honest.
  ["a paragraph, then a choice", "<p></p>" + choice],
  ["a choice, then a button row", choice + "<div class=\"actions\"></div>"],
  ["a paragraph, then a caption", "<p></p>" + caption],
];

it.each(rhythmCases)("spaces %s by at least 8px", (_name, markup) => {
  const rules: { selector: string; margin: number; order: number }[] = [];
  let order = 0;
  postcss.parse(indexCss).walkRules(rule => {
    order++;
    rule.walkDecls("margin-block-start", declaration => {
      // Every case below sits in a plain block parent, where `--block-flow` is 1.
      const scaled = /^calc\(var\(--block-flow, 1\) \* (.+)\)$/.exec(declaration.value)?.[1] ?? declaration.value;
      const margin = scaled === "var(--form-row-gap)" ? 16 : parseFloat(scaled);
      for (const selector of topLevelSelectors(rule.selector)) rules.push({ selector, margin, order });
    });
  });
  document.body.innerHTML = `<div>${markup}</div>`;
  const target = document.body.firstElementChild!.lastElementChild!;
  // Preflight: `p, h2, h3, fieldset, button, ul { margin: 0 }` at (0,0,1), before every authored rule.
  const reset = ["p", "h1", "h2", "h3", "h4", "fieldset", "button", "ul", "ol"].includes(target.localName);
  let winner = { specificity: reset ? [0, 0, 1] : [-1, 0, 0], order: 0, margin: 0 };
  for (const candidate of rules) {
    let matches = false;
    try { matches = target.matches(candidate.selector); } catch { /* a selector jsdom cannot evaluate */ }
    if (!matches) continue;
    const weight = specificity(candidate.selector);
    const difference = weight[0] - winner.specificity[0] || weight[1] - winner.specificity[1] || weight[2] - winner.specificity[2];
    if (difference > 0 || (difference === 0 && candidate.order > winner.order)) winner = { specificity: weight, order: candidate.order, margin: candidate.margin };
  }
  expect(winner.margin).toBeGreaterThanOrEqual(8);
});
