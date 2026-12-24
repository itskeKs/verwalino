import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";
import indexCss from "../index.css?raw";
import exceptionList from "./gapMarginExceptions.json";

const styles = import.meta.glob<string>("../**/*.css", { query: "?raw", import: "default", eager: true });
const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], { query: "?raw", import: "default", eager: true });

// A container spaces its children with `gap`; a sibling margin on top of it adds to the gap. Margin rhythm
// therefore exists only in block flow, through `--block-flow` (index.css): 1 on the child of every parent that
// the gate rule does not list, 0 elsewhere. These tests keep that list equal to the stylesheets, keep every
// stylesheet margin behind the factor (or on the reasoned list of exceptions) and keep the sources from adding
// a second spacing mechanism to a container. The rendered measurement of the same rule is the `spacing` and
// `flowgate` checks of backend/tests/bdd/steps/browser_design_audit.py.

function topLevel(list: string): string[] {
  const parts: string[] = [];
  let depth = 0, start = 0;
  for (let i = 0; i <= list.length; i++) {
    const char = list[i];
    if (char === "(" || char === "[") depth++;
    if (char === ")" || char === "]") depth--;
    if (i === list.length || (char === "," && depth === 0)) { parts.push(list.slice(start, i).trim()); start = i + 1; }
  }
  return parts.filter(Boolean);
}

/** `:where(a, b)` or `:is(a, b)` standing alone is the list `a, b`. */
function unwrap(selector: string): string[] {
  const match = /^:(?:where|is)\((.*)\)$/s.exec(selector);
  if (!match) return [selector];
  let depth = 0;
  for (let i = 0; i < selector.length; i++) {
    if (selector[i] === "(") depth++;
    if (selector[i] === ")" && --depth === 0 && i < selector.length - 1) return [selector];
  }
  return topLevel(match[1]).flatMap(unwrap);
}

const normalise = (selector: string) => selector.replace(/\s+/g, " ").trim();
const containerDisplay = /^(?:inline-)?(?:flex|grid)$/;

function containerSelectors(css: string): { selector: string; nested: boolean }[] {
  const found: { selector: string; nested: boolean }[] = [];
  postcss.parse(css).walkRules(rule => {
    if (rule.parent?.type === "atrule" && /keyframes/.test((rule.parent as postcss.AtRule).name)) return;
    const display = rule.nodes.find((node): node is postcss.Declaration => node.type === "decl" && node.prop === "display");
    if (!display || !containerDisplay.test(display.value.trim())) return;
    for (const raw of rule.selectors) {
      const selector = normalise(raw);
      if (selector.includes("::")) continue;
      for (const each of unwrap(selector)) found.push({ selector: each, nested: rule.parent?.type === "rule" || each.includes("&") });
    }
  });
  return found;
}

function gate(): { rule: postcss.Rule; listed: Set<string> } {
  const rules: postcss.Rule[] = [];
  postcss.parse(indexCss).walkRules(rule => { if (rule.selector.startsWith(":where(:not(:is(")) rules.push(rule); });
  expect(rules).toHaveLength(1);
  const rule = rules[0];
  expect(rule.nodes.map(node => node.toString())).toEqual(["--block-flow: 1"]);
  const inner = /^:where\(:not\(:is\((.*)\)\) > \*\)$/s.exec(rule.selector)?.[1];
  expect(inner, "the gate has the shape :where(:not(:is(LIST)) > *)").toBeDefined();
  return { rule, listed: new Set(topLevel(inner!).map(normalise)) };
}

/** The value of `--block-flow` on an element at a viewport width: the gate gives 1, a media rule of a responsive
 *  display utility gives 0 from its breakpoint on, and the last matching rule wins (all have specificity 0). */
function flowAt(element: Element, width: number): number {
  let value = 0; // the registered initial value
  postcss.parse(indexCss).each(node => {
    const rules: postcss.Rule[] = [];
    if (node.type === "rule") rules.push(node);
    if (node.type === "atrule" && node.name === "media") {
      const min = /^\(min-width:\s*(\d+)px\)$/.exec(node.params);
      if (!min) return;
      if (width >= Number(min[1])) node.each(inner => { if (inner.type === "rule") rules.push(inner); });
    }
    for (const rule of rules) {
      const declared = rule.nodes.find((decl): decl is postcss.Declaration => decl.type === "decl" && decl.prop === "--block-flow");
      if (declared && element.matches(rule.selector)) value = Number(declared.value);
    }
  });
  return value;
}

it("registers --block-flow without inheritance, so only the direct children of a block parent get 1", () => {
  const registered: Record<string, string> = {};
  postcss.parse(indexCss).walkAtRules("property", at => {
    if (at.params === "--block-flow") at.walkDecls(d => { registered[d.prop] = d.value; });
  });
  expect(registered).toEqual({ syntax: '"<number>"', inherits: "false", "initial-value": "0" });
});

// A selector that tests the class attribute is listed by its tag: the gate may not contain an attribute test on `class`
// (see below), and no child of a button takes part in block flow anyway.
const listedAs = new Map([["button:not([class])", "button"]]);

it("lists every rule of the stylesheets that makes a flex or grid container", () => {
  const { listed } = gate();
  const missing: string[] = [];
  for (const [file, css] of Object.entries(styles)) {
    for (const { selector, nested } of containerSelectors(css)) {
      // A nested rule cannot be matched to the list by its text.
      if (nested || !listed.has(listedAs.get(selector) ?? selector)) missing.push(file + " " + selector);
    }
  }
  expect(missing).toEqual([]);
});

it("recognises a container that is not listed", () => {
  const { listed } = gate();
  const css = ".fresh-row { display: flex; gap: 8px; } .fresh-stack { display: inline-grid; } .block { display: block; } .parent { & .child { display: grid; } }";
  const found = containerSelectors(css);
  expect(found.map(c => c.selector)).toEqual([".fresh-row", ".fresh-stack", "& .child"]);
  expect(found.filter(c => c.nested || !listed.has(c.selector)).map(c => c.selector)).toEqual([".fresh-row", ".fresh-stack", "& .child"]);
});

// The names Tailwind and inline styles give a container. They stay class and style tests: an attribute test on
// `class` (`[class*="flex"]`, `:not([class])`) makes the browser restyle the whole subtree of an element on every class
// change, which cost 17 ms instead of 1 ms to toggle a class on 600 table rows.
const displayNames = ['.flex', '.inline-flex', '.grid', '.inline-grid',
  '[style*="display: flex"]', '[style*="display: inline-flex"]', '[style*="display: grid"]', '[style*="display: inline-grid"]'];

it("lists the display classes and inline display styles by name, and no entry that does not exist", () => {
  const { listed } = gate();
  for (const entry of displayNames) expect(listed.has(entry), entry).toBe(true);
  const known = new Set(Object.values(styles).flatMap(css => containerSelectors(css).map(c => listedAs.get(c.selector) ?? c.selector)));
  const stale = [...listed].filter(entry => !known.has(entry) && !displayNames.includes(entry));
  expect(stale).toEqual([]);
});

it("keeps every attribute test on class out of the gate", () => {
  const { rule } = gate();
  expect(rule.selector).not.toMatch(/\[\s*class|:not\(\s*\[\s*class/);
  // The test itself: the substring the gate used to carry is found, the class selector that replaced it is not.
  const pattern = /\[\s*class|:not\(\s*\[\s*class/;
  expect(pattern.test(':where(:not(:is([class*="flex"])) > *)')).toBe(true);
  expect(pattern.test(':where(:not(:is(button:not([class]))) > *)')).toBe(true);
  expect(pattern.test(':where(:not(:is(.flex)) > *)')).toBe(false);
});

it("gives --block-flow to the children of a plain block parent and to nobody else", () => {
  const { rule } = gate();
  const flowing = (markup: string) => {
    document.body.innerHTML = markup;
    const target = document.body.querySelector("[data-target]")!;
    return target.matches(rule.selector);
  };
  expect(flowing('<div><label>A</label><p data-target>B</p></div>')).toBe(true);
  expect(flowing('<section class="card"><p data-target>B</p></section>')).toBe(true);
  for (const parent of ['form', 'fieldset', 'div class="actions"', 'div class="form-actions"', 'section class="knowledge-section"',
    'div class="flex"', 'div class="inline-flex"', 'div class="grid"', 'div class="inline-grid"', 'div class="flex flex-col gap-2"',
    'div style="display: grid"', 'div style="display: flex; gap: 8px"', 'div class="form-grid"', 'button', 'button class="px-2"',
    'div class="theme-save-row"', 'div class="property-actions"', 'div class="dialog-body"']) {
    expect(flowing(`<${parent}><p data-target>B</p></${parent.split(" ")[0]}>`), parent).toBe(false);
  }
});

it("keeps the children of a block that only looks like a container in block flow, at both widths", () => {
  for (const width of [360, 1280]) {
    for (const parent of ['div class="flex-1"', 'div class="flex-wrap"', 'div class="grid-cols-2"', 'div class="col-span-2 gap-4"',
      'div class="items-center justify-between"', 'div style="grid-template-columns: 1fr; flex: 1"', 'div class="hidden-flex"', 'div class="gridded"']) {
      document.body.innerHTML = `<${parent}><label>A</label><label data-target>B</label></${parent.split(" ")[0]}>`;
      expect(flowAt(document.body.querySelector("[data-target]")!, width), width + " " + parent).toBe(1);
    }
  }
});

it("zeroes the children of a container made by a display class, and of a responsive one only from its breakpoint", () => {
  const flow = (classes: string, width: number) => {
    document.body.innerHTML = `<div class="${classes}"><label>A</label><label data-target>B</label></div>`;
    return flowAt(document.body.querySelector("[data-target]")!, width);
  };
  for (const width of [360, 1280]) for (const classes of ["flex", "inline-flex", "grid", "inline-grid", "flex flex-col gap-3", "grid gap-4 md:grid-cols-2"])
    expect(flow(classes, width), width + " " + classes).toBe(0);
  // A block below its breakpoint (rhythm margins apply), a container from there on.
  const cases: [string, number, number][] = [
    ["sm:flex", 360, 1], ["sm:flex", 639, 1], ["sm:flex", 640, 0], ["xl:grid", 1279, 1], ["xl:grid", 1280, 0], ["2xl:flex", 1280, 1], ["2xl:flex", 1536, 0],
    ["md:grid", 360, 1], ["md:grid", 767, 1], ["md:grid", 768, 0], ["md:grid", 1280, 0], ["lg:grid", 1023, 1], ["lg:grid", 1024, 0],
    ["lg:inline-flex", 360, 1], ["lg:inline-flex", 1280, 0], ["md:inline-grid", 360, 1], ["md:inline-grid", 1280, 0],
    // A responsive container that is a container at every width stays one.
    ["grid md:grid", 360, 0], ["flex sm:flex", 360, 0],
  ];
  for (const [classes, width, expected] of cases) expect(flow(classes, width), classes + " at " + width).toBe(expected);
});

// A responsive display utility is a container only from its breakpoint on. It needs its own media rule after the
// gate, or its children lose their rhythm margins on a phone, where it is plain block flow.
const breakpoints: Record<string, number> = { sm: 640, md: 768, lg: 1024, xl: 1280, "2xl": 1536 };
const responsiveDisplay = /(?<![\w:[-])((?:sm|md|lg|xl|2xl|min-\[\d+px\]):(?:inline-)?(?:flex|grid))(?![\w-])/g;
const responsiveBlock = /(?<![\w:[-])((?:sm|md|lg|xl|2xl|min-\[\d+px\]|max-[\w[\]-]+):(?:block|inline-block|inline|contents|flow-root|table[\w-]*))(?![\w-])/g;
const escapeClass = (token: string) => token.replace(/^2xl/, "\\32xl").replace(/[:[\]]/g, "\\$&");
const widthOf = (variant: string) => breakpoints[variant] ?? Number(/^min-\[(\d+)px\]$/.exec(variant)?.[1]);

function responsiveGateRules(): Map<number, Set<string>> {
  const found = new Map<number, Set<string>>();
  postcss.parse(indexCss).walkAtRules("media", at => {
    at.walkRules(rule => {
      if (!rule.nodes.some(node => node.toString() === "--block-flow: 0")) return;
      const min = /^\(min-width:\s*(\d+)px\)$/.exec(at.params);
      expect(min, "a --block-flow: 0 rule stands in a (min-width: Npx) media query: " + at.params).not.toBeNull();
      const inner = /^:where\(:is\((.*)\) > \*\)$/s.exec(rule.selector)?.[1];
      expect(inner, "the responsive gate has the shape :where(:is(LIST) > *)").toBeDefined();
      const set = found.get(Number(min![1])) ?? new Set<string>();
      for (const entry of topLevel(inner!)) set.add(normalise(entry));
      found.set(Number(min![1]), set);
    });
  });
  return found;
}

it("gives every responsive display utility of the sources its own media rule, and keeps no other", () => {
  const rules = responsiveGateRules();
  const required = new Set(Object.values(breakpoints));
  const unsupported: string[] = [];
  for (const [file, text] of Object.entries(sources)) {
    for (const [, token] of text.matchAll(responsiveDisplay)) {
      const width = widthOf(token.split(":")[0]);
      required.add(width);
      if (!rules.get(width)?.has("." + escapeClass(token))) unsupported.push(file + " " + token);
    }
    for (const line of text.split("\n")) {
      if (!/(?<![\w-])(?:inline-)?(?:flex|grid)(?![\w-])/.test(line)) continue;
      for (const [, token] of line.matchAll(responsiveBlock)) unsupported.push(file + " " + token + " next to a flex or grid class");
    }
  }
  expect(unsupported).toEqual([]);
  // Tailwind's five screens always have a rule, an arbitrary `min-[Npx]:` one only while a source uses it, and each
  // lists the four display classes of its variant.
  expect([...rules.keys()].sort((a, b) => a - b)).toEqual([...required].sort((a, b) => a - b));
  for (const [width, entries] of rules) {
    const variant = Object.entries(breakpoints).find(([, px]) => px === width)?.[0] ?? `min-[${width}px]`;
    expect([...entries].sort(), "the media rule at " + width + " px")
      .toEqual(["flex", "inline-flex", "grid", "inline-grid"].map(display => "." + escapeClass(variant + ":" + display)).sort());
  }
});

it("recognises a responsive display utility that has no media rule", () => {
  const text = '<div className="grid xl:grid-cols-3 2xl:flex md:max-w-xl max-md:block lg:flex min-[900px]:grid sm:inline-grid">';
  const tokens = [...text.matchAll(responsiveDisplay)].map(match => match[1]);
  expect(tokens).toEqual(["2xl:flex", "lg:flex", "min-[900px]:grid", "sm:inline-grid"]);
  const rules = responsiveGateRules();
  expect(tokens.filter(token => !rules.get(widthOf(token.split(":")[0]))?.has("." + escapeClass(token)))).toEqual(["min-[900px]:grid"]);
  // Tailwind's own screens are covered, an arbitrary breakpoint is not until it has a rule.
  expect([...rules.keys()].sort((a, b) => a - b)).toEqual([640, 768, 1024, 1280, 1536]);
  expect([...'<div className="flex md:block">'.matchAll(responsiveBlock)].map(match => match[1])).toEqual(["md:block"]);
});

// --- Margins of the stylesheets ---------------------------------------------------------------------------------
// Every block-axis margin of a stylesheet is `calc(var(--block-flow, 1) * length)`, so that it is the whole distance
// in block flow and nothing inside a container. The exceptions are the rules of gapMarginExceptions.json, each with
// the reason why a gap cannot give that distance; `spacing` of the browser audit waives the same selectors.

const marginProps = /^(?:margin|margin-top|margin-bottom|margin-block|margin-block-start|margin-block-end)$/;
const noDistance = /^(?:0|0px|0rem|auto|initial|inherit|unset)$/;
const scaledLength = /^calc\(var\(--block-flow, 1\) \* (?:-?[\d.]+(?:px|rem|em)|var\(--[\w-]+\))\)$/;

function words(value: string): string[] {
  const parts: string[] = [];
  let depth = 0, start = 0;
  for (let i = 0; i <= value.length; i++) {
    if (value[i] === "(") depth++;
    if (value[i] === ")") depth--;
    if (i === value.length || (/\s/.test(value[i]) && depth === 0)) { if (i > start) parts.push(value.slice(start, i)); start = i + 1; }
  }
  return parts;
}

/** The top and bottom component of a margin declaration. */
function blockComponents(declaration: postcss.Declaration): string[] {
  const parts = words(declaration.value.trim());
  if (declaration.prop === "margin") return parts.length < 3 ? [parts[0]] : [parts[0], parts[2]];
  return parts;
}

/** `file selector { property: value }` of every block margin that is not behind the factor. */
function unscaledMargins(file: string, css: string): { key: string; text: string }[] {
  const found: { key: string; text: string }[] = [];
  postcss.parse(css).walkDecls(marginProps, declaration => {
    const rule = declaration.parent;
    if (rule?.type !== "rule" || (rule.parent?.type === "atrule" && /keyframes/.test((rule.parent as postcss.AtRule).name))) return;
    if (blockComponents(declaration).every(part => noDistance.test(part) || scaledLength.test(part))) return;
    const selector = normalise((rule as postcss.Rule).selector);
    found.push({ key: file + " " + selector, text: `${file} ${selector} { ${declaration.prop}: ${declaration.value} }` });
  });
  return found;
}

const exceptionKeys = new Map(exceptionList.map(entry => [entry.file + " " + normalise(entry.selector), entry.reason]));

it("scales every block margin of the stylesheets by --block-flow, except the listed rules", () => {
  const issues: string[] = [];
  const used = new Set<string>();
  for (const [path, css] of Object.entries(styles)) {
    for (const { key, text } of unscaledMargins(path.slice(3), css)) {
      if (exceptionKeys.has(key)) used.add(key); else issues.push(text);
    }
  }
  expect(issues).toEqual([]);
  expect([...exceptionKeys.keys()].filter(key => !used.has(key)), "stale exceptions").toEqual([]);
  for (const [key, reason] of exceptionKeys) expect(reason.trim().length, key).toBeGreaterThan(40);
});

it("recognises a block margin that adds to a container's gap", () => {
  const css = `
    .bad { margin-top: 8px; } .bad-two { margin: 4px 0 0 auto; } .bad-block { margin-block: 0 1rem; } .bad-end { margin-block-end: -6px; }
    .bad-var { margin-bottom: var(--x); } .bad-calc { margin-top: calc(1rem + 2px); } .bad-fake { margin-top: calc(var(--block-flow) * 8px); }
    .good { margin-top: calc(var(--block-flow, 1) * 8px); } .good-pair { margin: calc(var(--block-flow, 1) * 1rem) 0; }
    .good-block { margin-block: calc(var(--block-flow, 1) * 4px) 0; } .good-zero { margin: 0; margin-bottom: 0px; } .good-auto { margin: 0 auto; }
    .good-inline { margin-inline: 8px; margin-left: 4px; margin-right: auto; } .good-var { margin-top: calc(var(--block-flow, 1) * var(--form-row-gap)); }
    @keyframes k { from { margin-top: 4px; } }`;
  expect(unscaledMargins("x.css", css).map(item => item.key.split(" ")[1])).toEqual([
    ".bad", ".bad-two", ".bad-block", ".bad-end", ".bad-var", ".bad-calc", ".bad-fake"]);
  expect(unscaledMargins("x.css", ".a { margin: 1px 2px 3px 4px; }")).toHaveLength(1);
  expect(unscaledMargins("x.css", ".a { margin: 0 2px 0 4px; }")).toHaveLength(0);
});

// --- Margins of the sources -------------------------------------------------------------------------------------
// A form or fieldset is a grid with `--form-row-gap` between its rows (index.css), and every other container that
// the stylesheets or the sources give a gap spaces its children with it. A utility that spaces the children by margin
// as well doubles the gap: 12 px of `space-y-3` and 16 px of gap were 28 px between two fields.

/** The class names whose rule makes a flex or grid container with a gap. */
function gapClasses(): Set<string> {
  const byName = new Map<string, { display: boolean; gap: boolean }>();
  for (const css of Object.values(styles)) postcss.parse(css).walkRules(rule => {
    for (const raw of rule.selectors) {
      const selector = normalise(raw);
      if (!/^\.[\w-]+$/.test(selector)) continue;
      const entry = byName.get(selector) ?? { display: false, gap: false };
      rule.walkDecls(declaration => {
        if (declaration.prop === "display" && containerDisplay.test(declaration.value.trim())) entry.display = true;
        if (/^(?:row-gap|column-gap|gap)$/.test(declaration.prop) && !/^0(?:px)?(?:\s+0(?:px)?)?$/.test(declaration.value.trim())) entry.gap = true;
      });
      byName.set(selector, entry);
    }
  });
  return new Set([...byName].filter(([, entry]) => entry.display && entry.gap).map(([selector]) => selector.slice(1)));
}

const margin = /(?:^|[\s"'`:])-?m[tblrxy]?-(?!(?:0|auto)(?:[\s"'`]|$))\S+/;
const inlineMargin = /margin(?:Top|Bottom|Left|Right|Block(?:Start|End)?|Inline(?:Start|End)?)?\s*:(?!\s*["']?(?:0|0px|auto)["']?\s*[,}])/;
const gapUtility = /(?:^|[\s"'`:])gap-(?:[xy]-)?(?!0(?:[\s"'`]|$))\S+/;
const displayUtility = /(?:^|[\s"'`:])(?:inline-)?(?:flex|grid)(?:[\s"'`]|$)/;

function containerSpacingIssues(path: string, text: string, classes: Set<string>): string[] {
  const issues: string[] = [];
  const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const opening = (element: ts.JsxElement | ts.JsxSelfClosingElement) => ts.isJsxElement(element) ? element.openingElement : element;
  const attribute = (element: ts.JsxElement | ts.JsxSelfClosingElement, name: string) => opening(element).attributes.properties
    .filter(ts.isJsxAttribute).find(attr => attr.name.getText(source) === name)?.initializer?.getText(source) ?? "";
  const isGap = (element: ts.Node | null): element is ts.JsxElement => {
    if (!element || !ts.isJsxElement(element)) return false;
    if (/^(?:form|fieldset)$/.test(element.openingElement.tagName.getText(source))) return true;
    const names = attribute(element, "className");
    return (gapUtility.test(names) && displayUtility.test(names)) || names.split(/[\s"'`{}]+/).some(name => classes.has(name));
  };
  function enclosing(node: ts.Node): ts.JsxElement | null {
    for (let parent = node.parent; parent; parent = parent.parent) {
      if (ts.isJsxElement(parent)) return parent;
      if (ts.isJsxFragment(parent)) return null;
    }
    return null;
  }
  function visit(node: ts.Node) {
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      const where = path + ":" + (source.getLineAndCharacterOfPosition(opening(node).getStart(source)).line + 1);
      const parent = enclosing(node);
      if (isGap(node) && /space-[xy]-/.test(attribute(node, "className"))) issues.push(where + " space-* on a container with a gap");
      if (isGap(parent) && (margin.test(attribute(node, "className")) || inlineMargin.test(attribute(node, "style"))))
        issues.push(where + " margin on a child of a container with a gap");
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  return issues;
}

it("keeps sibling margins off every container that has a gap", () => {
  const classes = gapClasses();
  // The classes the sources rely on: a form's own grid, the action rows and the caption stacks.
  for (const name of ["actions", "form-actions", "form-grid", "select-caption-stack", "select-caption-row", "dialog-body", "page-heading"])
    expect(classes.has(name), name).toBe(true);
  expect(classes.has("card")).toBe(false);
  const issues = Object.entries(sources).flatMap(([path, text]) => containerSpacingIssues(path, text, classes));
  expect(issues).toEqual([]);
});

it("recognises a margin that doubles the gap of a container", () => {
  const classes = new Set(["actions", "select-caption-stack"]);
  const issues = containerSpacingIssues("x.tsx", `export const A = () => <form className="space-y-3 min-w-0"><fieldset className="a">
    <label>A<input /></label><p className="mt-2">Hinweis</p><div className="actions" style={{ marginTop: "1rem" }} />
    {ok && <button className="btn -mt-3">X</button>}</fieldset></form>;`, classes);
  expect(issues).toHaveLength(4);
  const gap = containerSpacingIssues("y.tsx", `export const B = () => <div className="grid gap-4"><label>A</label><div className="mt-2 space-y-2" />
    <p className="md:mb-3">B</p></div>;`, classes);
  expect(gap).toHaveLength(2);
  const css = containerSpacingIssues("z.tsx", `export const C = () => <div className="select-caption-stack"><input /><p className="text-sm mt-2">Hinweis</p></div>;
    export const D = () => <div className="actions"><span style={{ marginLeft: ".75rem" }}>n</span><span className="ml-auto" /></div>;
    export const E = () => <div className="flex items-start gap-3"><span className="mt-0.5 h-5" /></div>;`, classes);
  expect(css).toHaveLength(3);
  // Block flow, no gap, auto and zero margins and a gap utility without a display are not containers with a gap.
  expect(containerSpacingIssues("y.tsx", `export const B = () => <div className="space-y-3"><form className="min-w-0"><p className="text-sm">x</p></form></div>;`, classes)).toEqual([]);
  expect(containerSpacingIssues("y.tsx", `export const B = () => <div className="card"><p className="mt-3">x</p></div>;
    export const C = () => <div className="flex gap-0"><p className="mt-3">x</p></div>;
    export const D = () => <div className="gap-4"><p className="mt-3">x</p></div>;
    export const E = () => <div className="grid gap-4"><p className="mt-0 ml-auto" style={{ margin: 0 }}>x</p></div>;`, classes)).toEqual([]);
});
