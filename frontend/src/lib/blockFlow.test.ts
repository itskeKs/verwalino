import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";
import indexCss from "../index.css?raw";

const styles = import.meta.glob<string>("../**/*.css", { query: "?raw", import: "default", eager: true });
const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], { query: "?raw", import: "default", eager: true });

// A container spaces its children with `gap`; a sibling margin on top of it adds to the gap. Margin rhythm
// therefore exists only in block flow, through `--block-flow` (index.css): 1 on the child of every parent that
// the gate rule does not list, 0 elsewhere. These tests keep that list equal to the stylesheets and keep the
// sources from adding a second spacing mechanism to a form.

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

it("registers --block-flow without inheritance, so only the direct children of a block parent get 1", () => {
  const registered: Record<string, string> = {};
  postcss.parse(indexCss).walkAtRules("property", at => {
    if (at.params === "--block-flow") at.walkDecls(d => { registered[d.prop] = d.value; });
  });
  expect(registered).toEqual({ syntax: '"<number>"', inherits: "false", "initial-value": "0" });
});

it("lists every rule of the stylesheets that makes a flex or grid container", () => {
  const { listed } = gate();
  const missing: string[] = [];
  for (const [file, css] of Object.entries(styles)) {
    for (const { selector, nested } of containerSelectors(css)) {
      // A nested rule cannot be matched to the list by its text.
      if (nested || !listed.has(selector)) missing.push(file + " " + selector);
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
    'div class="flex"', 'div class="md:grid"', 'div class="inline-flex"', 'div style="display: grid"', 'div class="form-grid"',
    'div class="theme-save-row"', 'div class="property-actions"', 'div class="dialog-body"']) {
    expect(flowing(`<${parent}><p data-target>B</p></${parent.split(" ")[0]}>`), parent).toBe(false);
  }
});

it("covers utility and inline display by name, and lists no entry that does not exist", () => {
  const { listed } = gate();
  for (const entry of ['[class*="flex"]', '[class*="grid"]', '[style*="flex"]', '[style*="grid"]']) expect(listed.has(entry), entry).toBe(true);
  const known = new Set(Object.values(styles).flatMap(css => containerSelectors(css).map(c => c.selector)));
  const stale = [...listed].filter(entry => !known.has(entry) && !/^\[(?:class|style)\*=/.test(entry));
  expect(stale).toEqual([]);
});

it("multiplies the margins that would add to a container's gap by --block-flow", () => {
  const scaled = new Map<string, string>();
  postcss.parse(indexCss).walkDecls(/^margin-(?:block-start|top)$/, declaration => {
    if (declaration.value.includes("--block-flow")) scaled.set(normalise((declaration.parent as postcss.Rule).selector), declaration.value);
  });
  // Two rhythm rules, three choice rules, the action row of a form grid and the form grid of a scope setup.
  expect(scaled.size).toBe(7);
  expect([...scaled.keys()].filter(selector => selector === ".form-actions" || selector === ".scope-setup .form-grid")).toHaveLength(2);
  for (const [selector, value] of scaled) {
    expect(value, selector).toMatch(/^calc\(var\(--block-flow, 1\) \* (?:var\(--form-row-gap\)|8px|1rem)\)$/);
  }
});

// A form or fieldset is a grid with `--form-row-gap` between its rows (index.css). A utility that spaces its children
// by margin as well doubles the gap: 12 px of `space-y-3` and 16 px of gap were 28 px between two fields.
const spacing = /(?:^|[\s"'`:])-?m[tby]-\S*/;
const inlineMargin = /margin(?:Top|Bottom|Block(?:Start|End)?)\s*:\s*(?!["']?0(?:px)?["']?\s*[,}])/;

function formSpacingIssues(path: string, text: string): string[] {
  const issues: string[] = [];
  const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const opening = (element: ts.JsxElement | ts.JsxSelfClosingElement) => ts.isJsxElement(element) ? element.openingElement : element;
  const attribute = (element: ts.JsxElement | ts.JsxSelfClosingElement, name: string) => opening(element).attributes.properties
    .filter(ts.isJsxAttribute).find(attr => attr.name.getText(source) === name)?.initializer?.getText(source) ?? "";
  const isForm = (element: ts.Node | null): element is ts.JsxElement => !!element && ts.isJsxElement(element) && /^(?:form|fieldset)$/.test(element.openingElement.tagName.getText(source));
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
      if (isForm(node) && /space-[xy]-/.test(attribute(node, "className"))) issues.push(where + " space-* on a form or fieldset");
      if (isForm(parent) && (spacing.test(attribute(node, "className")) || inlineMargin.test(attribute(node, "style"))))
        issues.push(where + " margin on a child of a form or fieldset");
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  return issues;
}

it("keeps sibling margins off forms and fieldsets", () => {
  const issues = Object.entries(sources).flatMap(([path, text]) => formSpacingIssues(path, text));
  expect(issues).toEqual([]);
});

it("recognises a margin that doubles the gap of a form", () => {
  const issues = formSpacingIssues("x.tsx", `export const A = () => <form className="space-y-3 min-w-0"><fieldset className="a">
    <label>A<input /></label><p className="mt-2">Hinweis</p><div className="actions" style={{ marginTop: "1rem" }} />
    {ok && <button className="btn -mt-3">X</button>}</fieldset></form>;`);
  expect(issues).toHaveLength(4);
  expect(formSpacingIssues("y.tsx", `export const B = () => <div className="space-y-3"><form className="min-w-0"><p className="text-sm">x</p></form></div>;`)).toEqual([]);
});
