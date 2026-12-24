import postcss from "postcss";
import parseSelector, { type Selector } from "postcss-selector-parser";
import ts from "typescript";
import { expect, it } from "vitest";
import config from "../../tailwind.config.cjs?raw";
import manifest from "../../package.json?raw";
import main from "../main.tsx?raw";
import env from "../vite-env.d.ts?raw";

const styles = import.meta.glob<string>("../**/*.css", { query: "?raw", import: "default", eager: true });
const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"],
  { query: "?raw", import: "default", eager: true });
type Exception = { file: string; selector: string; check: string; reason: string };
const debt = Object.values(import.meta.glob<{ css: Exception[] }>("./design-debt/*.json",
  { eager: true, import: "default" })).flatMap(group => group.css);
const aliases = "../styles/legacy-aliases.css";
const legacy = /var\(\s*--(?:color-primary|bg-content|text(?:-muted)?|border|mono)\s*[,)]/;
const literal = /#[a-f\d]{3,8}\b|\brgba?\(|\bhsla?\(\s*[+\d.-](?!-)/i;

function colour(value: string) {
  if (literal.test(value)) return true;
  const probe = document.createElement("span");
  return (value.match(/[\w-]+/g) ?? []).some(word => {
    if (/^(white|transparent|currentcolor|inherit|initial|unset|revert|revert-layer)$/i.test(word)) return false;
    probe.style.color = word;
    return !!probe.style.color;
  });
}

// Only the final compound selector styles the subject. :has and :not constrain it.
function subjects(selector: Selector): string[] {
  const result: string[] = [];
  for (const node of [...selector.nodes].reverse()) {
    if (node.type === "combinator") break;
    if (node.type === "tag" || node.type === "class") result.push(node.type === "class" ? "." + node.value : node.value);
    if (node.type === "attribute" && node.attribute === "role" && node.value === "dialog") result.push("dialog");
    if (node.type === "pseudo" && [":is", ":where"].includes(node.value)) result.push(...node.nodes.flatMap(subjects));
  }
  return result;
}

const shared = /^(button|input|select|textarea|label|legend|table|th|td|dialog|summary|\.(?:btn|card|badge|data-table|info-table|ui-select-.+))$/;
const generic = /^(?:[a-z][\w-]*|\.(?:btn|card|badge|data-table|info-table|form-grid|link))$/i;

function violations() {
  const found = new Set<string>();
  for (const [path, css] of Object.entries(styles)) {
    const file = path.slice(3);
    const root = postcss.parse(css);
    const fail = (selector: string, check: string) => found.add([file, selector, check].join(" | "));
    root.walkAtRules("media", rule => {
      // The block-flow gate follows Tailwind's screens for the responsive display utilities (`md:grid`); no layout rule
      // switches there.
      const inner = rule.nodes ?? [];
      const gate = inner.length > 0 && inner.every(node => node.type === "rule" && node.nodes.length === 1 && node.nodes[0].toString() === "--block-flow: 0");
      if (gate) return;
      for (const part of rule.params.matchAll(/\(([^()]*\bwidth\b[^()]*)\)/gi)) {
        if (!/^(?:min-width:\s*(900|1024)|max-width:\s*(899\.98|1023(?:\.98)?))px$/.test(part[1]))
          fail("@media " + rule.params, "width");
      }
    });
    root.walkRules(rule => {
      for (const selector of rule.selectors) {
        const subject = subjects(parseSelector().astSync(selector).first);
        if (/\[data-(page|design-theme)|\.app-layout--|\.mobile-shortcuts|\.topbar-context/.test(selector)) fail(selector, "frame");
        if (/\.today(?![\w-])/.test(selector) && subject.some(name => generic.test(name))) fail(selector, "today");
        const local = /^(pages|components)\//.test(file) && !/^components\/(ui\/|PublicAuthLayout\.css$)/.test(file);
        rule.walkDecls(({ prop, value }) => {
          if (/--(?:today|nav|sidebar)-/.test(prop + value) || (path !== aliases && legacy.test(value))) fail(selector, "token");
          if ((file !== "index.css" || rule.selector !== ":root") && colour(value)) fail(selector, "colour");
          if (file !== "index.css" && prop === "font-family") fail(selector, "family");
          if (prop === "border-radius" && value !== "0") fail(selector, "radius");
          const small = prop === "font-size" && parseFloat(value) < (value.endsWith("px") ? 15 : 1);
          if (local && /^(?:-webkit-|-moz-)?(?:appearance|accent-color|resize)$/.test(prop))
            fail(selector, "control:" + prop);
          if (local && subject.some(name => shared.test(name)) &&
            (small || /^(border-radius|outline.*|font-family|(?:min-)?height|box-shadow)$/.test(prop)))
            fail(selector, "control:" + prop);
          if (local && /td\[data-label\]/.test(selector) && prop === "white-space" && value === "normal") fail(selector, "stack");
          if (local && subject.some(name => ["table", "thead", "tbody", "tr", "td", "th", ".info-table", ".data-table"].includes(name))
            && prop === "display" && /^(block|grid|flex)$/.test(value)) fail(selector, "stack");
        });
      }
    });
  }
  return found;
}

it("keeps all shared design rules global and every exception current", () => {
  const found = violations();
  for (const { file, selector, check, reason } of debt) {
    expect(reason.trim()).toBeTruthy();
    const key = [file, selector, check].join(" | ");
    expect.soft(found.delete(key), "Stale exception: " + key).toBe(true);
  }
  expect([...found].sort()).toEqual([]);
});

it("uses the shared typeface and square radii in Tailwind", async () => {
  expect(config).not.toContain("Inter");
  // @ts-expect-error The CommonJS build configuration has no type declarations.
  const { default: { theme } } = await import("../../tailwind.config.cjs");
  expect(theme.spacing).toMatchObject({ 2: "8px", 11: "44px" });
  expect(theme.extend.fontSize.xs).toBe("14px");
  expect(theme.extend.fontFamily.sans[0]).toMatch(/^"?Source Sans 3/);
  expect(Object.keys(theme.borderRadius)).toEqual(expect.arrayContaining(["none", "sm", "DEFAULT", "md", "lg", "xl", "2xl", "3xl", "full"]));
  expect(Object.values(theme.borderRadius).every(value => value === "0")).toBe(true);
  expect(theme.extend.borderRadius).toBeUndefined();
});

it("retires Inter", () => {
  for (const source of [manifest, main, env]) expect(source).not.toMatch(/\binter\b/i);
});

it("keeps the alias stylesheet only while application code needs it", () => {
  expect(aliases in styles).toBe(Object.values(sources).some(source => legacy.test(source)));
});

function declarationsFor(selector: string) {
  const values = new Map<string, string>();
  postcss.parse(styles["../index.css"]).walkRules(rule => {
    if (rule.selectors.includes(selector)) rule.walkDecls(d => { values.set(d.prop, d.value + (d.important ? " !important" : "")); });
  });
  return values;
}

it("keeps fields and actions at one height in taller tracks", () => {
  for (const selector of [".ui-date-entry", ':is(input, :where(.ui-select-trigger, .ui-select-carrier)):not([type="checkbox"]):not([type="radio"]):not([type="hidden"])']) {
    expect.soft(declarationsFor(selector).get("height"), selector).toBe("44px");
  }
  const button = declarationsFor(":where(.btn, button:not([class]))");
  expect([button.get("height"), button.get("width"), button.get("white-space")]).toEqual(["fit-content", "fit-content", "normal"]);
  expect(declarationsFor(".form-grid :where(label, .search-choice, .property-selector):where(:not(.select-caption-row, .select-caption-stack))").get("align-content")).toBe("start");
});

it("puts the message of a refused choice on its own line below the checkbox row", () => {
  const row = ':where(label[data-field-error]):has(> :is([type="checkbox"], [type="radio"]))';
  const box = declarationsFor(row);
  // A no-wrap flex row would squeeze the message beside the text.
  expect([box.get("display"), box.get("grid-template-columns"), box.get("row-gap")]).toEqual(["grid", "auto minmax(0, 1fr)", "0"]);
  expect(box.get("grid-template-rows")).toBe("minmax(32px, auto) auto");
  expect(declarationsFor(row + "::after").get("grid-column")).toBe("1 / -1");
  expect(declarationsFor("[data-field-error]::after").get("flex-basis")).toBe("100%");
});

it("reserves icon space and leaves structural links to their components", () => {
  expect.soft(declarationsFor("a:not([class])").has("text-decoration")).toBe(false);
  expect(styles["../index.css"]).toContain("padding-inline-start: var(--field-text-start, 12px)");
  expect(styles["../pages/DashboardPage.css"]).toContain("--field-text-start: 40px");
});

it("distinguishes pressed summaries and protects legacy badges and action gaps", () => {
  expect.soft(declarationsFor(":where(.app-navigation summary):active").get("background")).toBeTruthy();
  expect.soft(declarationsFor(".badge").get("font-size")).toBe("14px");
  for (const selector of [".actions", ".knowledge-viewer-actions", ".declaration-decision-actions"]) {
    expect.soft(declarationsFor(selector).get("gap"), selector).toBe("8px");
  }
});


const group = /(?<![\w-])(?:actions|form-actions|property-actions|property-card-actions|dialog-footer|bank-review-actions|select-caption-row|select-caption-column)(?![\w-])/;
function attribute(node: ts.JsxOpeningLikeElement, name: string) {
  return node.attributes.properties.find(p => ts.isJsxAttribute(p) && p.name.getText() === name)?.getText() ?? "";
}

const integrity = ':where(button, .btn, .badge, th, [role="tab"], nav a, summary, .app-nav-link)';

it("protects control labels from inherited emergency wrapping", () => {
  const rule = declarationsFor(integrity);
  expect(rule.get("hyphens")).toBe("manual !important");
  expect([rule.get("overflow-wrap"), rule.get("word-break")]).toEqual(["normal !important", "normal !important"]);
});

function returnedButtons(body: ts.ConciseBody, components: Set<string>) {
  if (!ts.isBlock(body)) return buttons(body, components);
  return Math.max(0, ...body.statements.map(s =>
    ts.isReturnStatement(s) && s.expression ? buttons(s.expression, components) : 0));
}

function buttons(node: ts.Node, components: Set<string>): number {
  if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) &&
      node.expression.name.text === "map" && node.arguments.length) {
    const callback = node.arguments[0];
    if (ts.isArrowFunction(callback) || ts.isFunctionExpression(callback))
      return 2 * returnedButtons(callback.body, components);
  }
  if (ts.isJsxExpression(node)) return node.expression ? buttons(node.expression, components) : 0;
  if (ts.isParenthesizedExpression(node)) return buttons(node.expression, components);
  if (ts.isJsxFragment(node)) return node.children.reduce((n, c) => n + buttons(c, components), 0);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)
    return buttons(node.right, components);
  if (ts.isConditionalExpression(node)) return Math.max(buttons(node.whenTrue, components), buttons(node.whenFalse, components));
  const tag = ts.isJsxElement(node) ? node.openingElement : ts.isJsxSelfClosingElement(node) ? node : null;
  return Number(!!tag && (components.has(tag.tagName.getText()) || /^(button|Button)$/.test(tag.tagName.getText()) || /\bbtn\b/.test(attribute(tag, "className"))));
}

it("groups adjacent actions and lets badges inherit their size", () => {
  const issues: string[] = [];
  for (const [file, source] of Object.entries(sources)) {
    if (!file.endsWith(".tsx")) continue;
    const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
    // Only resolve local components with a visible root action. The rendered
    // audit covers imports, nested return paths and runtime list cardinality.
    const components = new Set<string>();
    for (const statement of tree.statements) {
      if (ts.isFunctionDeclaration(statement) && statement.name && statement.body &&
          returnedButtons(statement.body, components)) components.add(statement.name.text);
    }
    function visit(node: ts.Node) {
      if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
        const tag = ts.isJsxElement(node) ? node.openingElement : node;
        const classes = attribute(tag, "className");
        const location = file + ":" + (tree.getLineAndCharacterOfPosition(tag.getStart()).line + 1);
        if (/badge/.test(classes) && /fontSize/.test(attribute(tag, "style"))) issues.push(location + " badge");
        if (ts.isJsxElement(node) && node.children.reduce((n,c) => n + buttons(c, components), 0) >= 2 &&
            tag.tagName.getText() !== "DialogFooter" && !group.test(classes)) issues.push(location + " " + tag.getText().slice(0,120));
      }
      ts.forEachChild(node, visit);
    }
    visit(tree);
  }
  expect(issues).toEqual([]);
});

// Tailwind's preflight resets the margin of p, headings, fieldset, button and lists at (0,0,1): a rhythm rule that
// must reach one of them names it outside `:where()` and ties with the reset. These are the only selectors that may,
// each with one `margin-block-start` that `--block-flow` scales; any other selector keeps its element types weak.
const rhythmSelectors = new Set([
  ":where(label, .ui-file-field) + :is(p, button, fieldset)",
  ":where(h1,h2,h3,h4,p,label,.ui-file-field) + fieldset:where(.form-grid)",
  ":where(fieldset) + p",
  ":where(label:has(> :is([type=\"checkbox\"], [type=\"radio\"]))) + :is(p, button, fieldset, h1, h2, h3, h4, ul, ol)",
]);
const scaledMargin = /^calc\(var\(--block-flow, 1\) \* (?:var\(--form-row-gap\)|8px)\)$/;

/** Whether the selector is one `:where(...)` group, optionally followed by pseudo-classes or -elements only. */
function onlyWhere(selector: string) {
  const closing = (from: number) => {
    let depth = 0;
    for (let i = from; i < selector.length; i++) {
      if (selector[i] === "(") depth++;
      if (selector[i] === ")" && --depth === 0) return i;
    }
    return -1;
  };
  if (!selector.startsWith(":where(")) return false;
  let at = closing(6) + 1;
  if (at === 0) return false;
  while (at < selector.length) {
    const suffix = /^::?[\w-]+/.exec(selector.slice(at));
    if (!suffix) return false;
    at += suffix[0].length;
    if (selector[at] === "(") { at = closing(at) + 1; if (at === 0) return false; }
  }
  return true;
}

/** A selector that gives a type, or `:has`, more weight than the structure it sits in should. */
function looseSelector(rule: postcss.Rule, selector: string) {
  if (onlyWhere(selector) || /^\.select-caption-|^\.search-choice\.select-caption-|^\.theme-option:has/.test(selector)) return false;
  const nodes = parseSelector().astSync(selector).first.nodes;
  const normalised = selector.replace(/\s+/g, " ");
  const rhythm = rhythmSelectors.has(normalised) && rule.nodes.every(d => d.type === "decl" && d.prop === "margin-block-start" && scaledMargin.test(d.value));
  return selector.includes(":has(") && !rhythm
    || (!rhythm && nodes.some((n,i) => n.type === "tag" && nodes[i-1]?.type === "combinator" && !nodes.slice(i).some(x => x.type === "combinator")));
}

it("keeps structural defaults weak and limits important declarations", () => {
  // Protect fixed labels from emergency wraps. Invisible carriers reserve intrinsic width.
  const invariants = new Map([
    ["../index.css " + integrity, ["overflow-wrap", "word-break", "hyphens"]],
    ["../components/ui/select.css .ui-select > select", ["height","min-height"]],
    ["../components/ui/select.css .ui-select > .ui-select-carrier", ["font-weight"]],
    ["../components/ui/date-field.css .ui-date > .ui-date-carrier", ["width","height","min-width","min-height","padding"]],
  ]);
  const issues: string[] = [];
  for (const [file, css] of Object.entries(styles)) postcss.parse(css).walkRules(rule => {
    const key = file + " " + rule.selector;
    // The block-flow gate names inline `display` styles so that a container written inline is not treated as block flow.
    const gate = rule.nodes.length === 1 && rule.nodes[0].toString() === "--block-flow: 1";
    if (/\[\s*style/i.test(rule.selector) && !gate) issues.push(key);
    rule.walkDecls(d => {
      if (d.important && !invariants.get(key)?.includes(d.prop)) issues.push(key);
    });
    if (file === "../index.css") for (const selector of rule.selectors) if (looseSelector(rule, selector)) issues.push(selector);
  });
  expect(issues).toEqual([]);
});

it("allows a type outside :where() only in the listed rhythm rules", () => {
  const rule = (css: string) => postcss.parse(css).first as postcss.Rule;
  const check = (css: string) => rule(css).selectors.some(selector => looseSelector(rule(css), selector));
  // The listed rules pass, with their one scaled margin.
  for (const selector of rhythmSelectors) expect(check(`${selector} { margin-block-start: calc(var(--block-flow, 1) * 8px); }`), selector).toBe(false);
  // The same selector with another declaration or an unscaled margin does not.
  expect(check(":where(fieldset) + p { margin-block-start: 3px; }")).toBe(true);
  expect(check(":where(fieldset) + p { margin-block-start: calc(var(--block-flow, 1) * 8px); color: red; }")).toBe(true);
  // Another selector that ends in a reset element is no rhythm rule, whatever its margin.
  for (const selector of ["#app .card > p + p", ".card > p", "#app .card > :where(label) + p", ":where(#app .card) > p + p", ":where(.a) + :is(p) + p"]) {
    expect(check(`${selector} { margin-block-start: 3px; }`), selector).toBe(true);
    expect(check(`${selector} { margin-block-start: calc(var(--block-flow, 1) * 8px); }`), selector).toBe(true);
  }
});

it("keeps literal text sizes at 14px even in unseeded states", () => {
  const issues: string[] = [];
  function check(file: string, value: string) {
    // The app root is 15px. A relative size must also work inside a 14px hint.
    const sizes = value.matchAll(/(?:^|[\s,(])([\d.]+)(px|rem|em|%)(?=$|[\s,/)]|!)/gi);
    const scale = { px: 1, rem: 15, em: 14, "%": .14 };
    for (const size of sizes) {
      if (Number(size[1]) * scale[size[2].toLowerCase() as keyof typeof scale] < 14)
        issues.push(file + " " + value);
    }
  }
  for (const [file, css] of Object.entries(styles)) postcss.parse(css).walkDecls(/^font(-size)?$/, d => {
    if (file === "../index.css" && d.parent?.type === "rule" &&
        [":where(.theme-mini-nav span)", ":where(.theme-option--warm .theme-mini-nav span)"].includes(d.parent.selector)) return;
    check(file, d.value);
  });
  for (const [file, source] of Object.entries(sources)) {
    if (/\b(?:fontSize|font-size|font)\b/.test(source)) {
      const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
      function literal(node: ts.Expression) {
        if (ts.isStringLiteralLike(node)) check(file, node.text);
        else if (ts.isNumericLiteral(node)) check(file, node.text + "px");
        else if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) literal(node.expression);
        else if (ts.isConditionalExpression(node)) {
          literal(node.whenTrue);
          literal(node.whenFalse);
        }
      }
      function visit(node: ts.Node) {
        if (ts.isPropertyAssignment(node) && /^(fontSize|font-size|font)$/.test(node.name.getText().replace(/["']/g, "")))
          literal(node.initializer);
        if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken &&
            ts.isPropertyAccessExpression(node.left) && /^(fontSize|font)$/.test(node.left.name.text))
          literal(node.right);
        ts.forEachChild(node, visit);
      }
      visit(tree);
    }
    for (const match of source.matchAll(/\btext-\[(?:length:)?([^\]]+)\]/g)) check(file, match[1]);
  }
  expect(issues).toEqual([]);
});
