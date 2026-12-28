import postcss from "postcss";
import parseSelector, { type Selector } from "postcss-selector-parser";
import ts from "typescript";
import { expect, it } from "vitest";
import config from "../../tailwind.config.cjs?raw";
import manifest from "../../package.json?raw";
import main from "../main.tsx?raw";
import env from "../vite-env.d.ts?raw";
import exceptions from "./designExceptions.json";

const styles = import.meta.glob<string>("../**/*.css", { query: "?raw", import: "default", eager: true });
const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"],
  { query: "?raw", import: "default", eager: true });
type Exception = { file: string; selector: string; check: string; reason: string };
const debt: Exception[] = exceptions.css;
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
      for (const part of rule.params.matchAll(/\(([^()]*\bwidth\b[^()]*)\)/gi)) {
        // 900 and 1024 px are the breakpoints; 1280 px ends the stacked layout of a `wide="xl"` table (`components/ui/table-xl.css`).
        if (!/^(?:min-width:\s*(900|1024)|max-width:\s*(899\.98|1023(?:\.98)?|1279\.98))px$/.test(part[1]))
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

// A plain text link is coloured and underlined at rest. Its rule has the specificity of the preflight reset `a` it has to beat;
// the cells of a list carry their own, stronger rule (table.test.ts). A link around a `BreakableText` holds `.breakable-token`.
const bareLink = 'a:where(:not([class], [role], nav a, [role="navigation"] a, :has(> :not(br, .breakable-token))))';
it("colours and underlines a plain text link above the preflight reset", () => {
  const link = declarationsFor(bareLink);
  expect([link.get("color"), link.get("text-decoration")]).toEqual(["hsl(var(--primary))", "underline"]);
});

it("reserves icon space and leaves structural links to their components", () => {
  expect.soft(declarationsFor("a:not([class])").has("text-decoration")).toBe(false);
  expect(styles["../index.css"]).toContain("padding-inline-start: var(--field-text-start, 12px)");
  expect(styles["../pages/DashboardPage.css"]).toContain("--field-text-start: 40px");
});

it("distinguishes pressed summaries and protects legacy badges and action gaps", () => {
  expect.soft(declarationsFor(":where(.app-navigation summary):active").get("background")).toBeTruthy();
  expect.soft(declarationsFor(".badge").get("font-size")).toBe("14px");
  for (const selector of [".actions", ".declaration-decision-actions"]) {
    expect.soft(declarationsFor(selector).get("gap"), selector).toBe("8px");
  }
});


const group = /(?<![\w-])(?:actions|form-actions|property-actions|dialog-footer|bank-review-actions|select-caption-row|select-caption-column)(?![\w-])/;
function attribute(node: ts.JsxOpeningLikeElement, name: string) {
  return node.attributes.properties.find(p => ts.isJsxAttribute(p) && p.name.getText() === name)?.getText() ?? "";
}

const integrity = ':where(button, .btn, .badge, [role="tab"], nav a, summary, .app-nav-link)';

const tableHeading = ":where(th)";
it("protects control labels from inherited emergency wrapping", () => {
  const rule = declarationsFor(integrity);
  expect(rule.get("hyphens")).toBe("manual !important");
  expect([rule.get("overflow-wrap"), rule.get("word-break")]).toEqual(["normal !important", "normal !important"]);
  // A table heading is a label too: its rule lives in the table kit.
  const heading = new Map<string, string>();
  postcss.parse(styles["../components/ui/table.css"]).walkRules(found => {
    if (found.selector === tableHeading) found.walkDecls(d => { heading.set(d.prop, d.value + (d.important ? " !important" : "")); });
  });
  expect([heading.get("hyphens"), heading.get("overflow-wrap"), heading.get("word-break")]).toEqual(["manual !important", "normal !important", "normal !important"]);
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

it("keeps structural defaults weak and limits important declarations", () => {
  // Protect fixed labels from emergency wraps. Invisible carriers reserve intrinsic width.
  const invariants = new Map([
    ["../index.css " + integrity, ["overflow-wrap", "word-break", "hyphens"]],
    ["../components/ui/table.css " + tableHeading, ["overflow-wrap", "word-break", "hyphens"]],
    // The one button class that may break a token wider than its line (a record's own text), by specificity over the rule above.
    ["../index.css .btn.btn--data", ["overflow-wrap"]],
    ["../components/ui/select.css .ui-select > select", ["height","min-height"]],
    ["../components/ui/select.css .ui-select > .ui-select-carrier", ["font-weight"]],
    ["../components/ui/date-field.css .ui-date > .ui-date-carrier", ["width","height","min-width","min-height","padding"]],
  ]);
  const issues: string[] = [];
  for (const [file, css] of Object.entries(styles)) postcss.parse(css).walkRules(rule => {
    const key = file + " " + rule.selector;
    if (/\[\s*style/i.test(rule.selector)) issues.push(key);
    rule.walkDecls(d => {
      if (d.important && !invariants.get(key)?.includes(d.prop)) issues.push(key);
    });
    if (file === "../index.css") for (const selector of rule.selectors) {
      // `a:where(...)` has the specificity of the preflight reset it has to beat, and no more.
      if (/^(?:[a-z]+)?:where\(.*\)(?:::?[\w-]+)?$|^\.select-caption-|^\.search-choice\.select-caption-|^\.theme-option:has/.test(selector)) continue;
      const nodes = parseSelector().astSync(selector).first.nodes;
      if (selector.includes(":has(") || nodes.some((n,i) => n.type === "tag" && nodes[i-1]?.type === "combinator" && !nodes.slice(i).some(x => x.type === "combinator")))
        issues.push(selector);
    }
  });
  expect(issues).toEqual([]);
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

function declarationsIn(path: string, selector: string, media?: RegExp) {
  const values = new Map<string, string>();
  postcss.parse(styles[path]).walkRules(rule => {
    const at = rule.parent?.type === "atrule" ? (rule.parent as postcss.AtRule).params : "";
    if (rule.selectors.includes(selector) && (media ? media.test(at) : !at)) rule.walkDecls(d => { values.set(d.prop, d.value); });
  });
  return values;
}

it("marks every invalid text field in the error colour, not only a refused one", () => {
  // As specific as the base field rule or more, else the grey border of that rule wins.
  for (const field of [':is(input, :where(.ui-select-trigger, .ui-select-carrier)):not([type="checkbox"]):not([type="radio"]):not([type="hidden"])[aria-invalid="true"]', 'textarea[aria-invalid="true"]']) {
    expect(declarationsFor(field).get("border-color"), field).toBe("hsl(var(--destructive))");
  }
});

// `anywhere` lets the layout squeeze a word of an ordinary sentence; a long token still breaks with `break-word`.
it("breaks only an over-long word on the settlement and WEG pages", () => {
  for (const selector of [".settlement-detail", ".weg-page"]) expect(declarationsFor(selector).get("overflow-wrap"), selector).toBe("break-word");
});

it("gives the settings cards one width", () => {
  for (const selector of [".personal-design", ".second-factor-settings"]) expect(declarationsFor(selector).has("max-width"), selector).toBe(false);
});

it("breaks the manual key of the second factor only where its line is full, and lets its column shrink", () => {
  const key = declarationsFor(".second-factor-secret");
  expect([key.get("overflow-wrap"), key.get("word-break")]).toEqual(["anywhere", "normal"]);
  const column = declarationsFor(".second-factor-enrolment > :is(div)");
  expect([column.get("flex"), column.get("min-width")]).toEqual(["1 1 14rem", "0"]);
});

it("ends the further-areas menu inside the window", () => {
  // 3 px top rule, 59 px top bar and 44 px navigation row above the panel, 8 px below it.
  expect(declarationsFor(".app-desktop-nav .navigation-groups").get("max-height")).toBe("calc(100dvh - 114px)");
});

it("spaces the search bar of a list on the rhythm scale", () => {
  const bar = declarationsFor(".list-search");
  expect([bar.get("gap"), bar.get("margin-bottom")]).toEqual(["8px", "16px"]);
});

it("keeps the title of a dialog 8 px above its body and the footer 16 px below it", () => {
  expect(declarationsFor(".dialog-content").get("gap")).toBe("0");
  expect(declarationsFor(".dialog-heading + .dialog-body").get("margin-top")).toBe("8px");
  expect(declarationsFor(".dialog-content > * + .dialog-footer").get("margin-top")).toBe("16px");
});

it("draws the scrollbar of a long dialog in the dialog padding, clear of the fields", () => {
  const body = declarationsFor(".dialog-body");
  expect([body.get("padding-inline-end"), body.get("margin-inline-end")]).toEqual(["16px", "-16px"]);
});

it.each([
  ["../index.css", ".dialog-close:hover", ".dialog-close:active"],
  ["../components/ui/select.css", '.ui-select-option[data-active="true"]', '.ui-select-option:not([aria-disabled="true"]):active'],
  ["../components/ui/notice.css", ".notice-close:hover", ".notice-close:active"],
])("presses %s %s in a tone of its own", (path, hover, active) => {
  const resting = declarationsIn(path, hover).get("background");
  const pressed = declarationsIn(path, active).get("background");
  expect(resting).toBeTruthy();
  expect(pressed).toBeTruthy();
  expect(pressed).not.toBe(resting);
});

it("lets the filters of a desktop row share it", () => {
  expect(declarationsIn("../components/ui/select.css", ".compact-filter", /^\(min-width: 900px\)$/).get("max-width")).toBe("min(100%, 22rem)");
});

// Two tenants of one house or two versions of a template differ at the end of their names. A cut end is a choice nobody can check.
function cutTexts(sheets: Record<string, string>, code: Record<string, string>) {
  const found: string[] = [];
  for (const [path, css] of Object.entries(sheets)) postcss.parse(css).walkDecls(decl => {
    if (/^(-webkit-)?line-clamp$/.test(decl.prop) ? decl.value !== "none" : decl.prop === "text-overflow" && decl.value !== "clip")
      found.push(`${path} ${decl.parent?.type === "rule" ? (decl.parent as postcss.Rule).selector : ""} ${decl.prop}`);
  });
  for (const [path, text] of Object.entries(code)) for (const [word] of text.matchAll(/(?<=["'`\s:!])(?:truncate|text-ellipsis|line-clamp-[\w[\]-]+)(?=["'`\s])/g))
    if (word !== "line-clamp-none") found.push(`${path} ${word}`);
  return found;
}

it("shows every text in full and never cuts one with an ellipsis", () => {
  expect(cutTexts(styles, sources)).toEqual([]);
  expect(cutTexts({ "a.css": ".a { text-overflow: ellipsis; } .b { -webkit-line-clamp: 2; } .c { text-overflow: clip; }" },
    { "a.tsx": 'const a = <p className="min-w-0 truncate">x</p>;' })).toEqual(["a.css .a text-overflow", "a.css .b -webkit-line-clamp", "a.tsx truncate"]);
});

it("wraps a long value of a closed field at every width, and the field grows with it", () => {
  const value = declarationsIn("../components/ui/select.css", ".ui-select-value");
  expect([value.get("white-space"), value.get("overflow-wrap"), value.get("overflow")]).toEqual(["normal", "anywhere", undefined]);
  const field = declarationsIn("../components/ui/select.css", '.ui-select > :is(input, :where(.ui-select-trigger, .ui-select-carrier)):not([type="checkbox"]):not([type="radio"]):not([type="hidden"])');
  expect([field.get("height"), field.get("min-height")]).toEqual(["auto", "44px"]);
  // The room around the lines is the value's, so the field keeps the padding of every other field.
  expect(value.get("margin-block")).toBe("6px");
});

// The hovered calendar button has a background of its own and must not cover the 3 px focus ring of the field.
it("keeps the painted box of the calendar button inside the focus ring of its field", () => {
  const button = declarationsIn("../components/ui/date-field.css", ".ui-date button.ui-date-icon");
  expect(button.get("border")).toBe("3px solid transparent");
  expect(button.get("border-inline-start-width")).toBe("1px");
  expect(button.get("padding-inline-end")).toBe("calc(var(--date-icon-padding) - 2px)");
});

it("insets the month and year selects of the calendar like a field", () => {
  const trigger = declarationsIn("../components/ui/date-field.css", ".ui-date-calendar .ui-date-header > .ui-select > button.ui-select-trigger");
  expect(trigger.get("padding-inline")).toBe("12px");
});

it("gives the caption of a grouped search the field gap of 6 px", () => {
  expect(declarationsFor(".property-selector > :is(legend)").get("margin-bottom")).toBe("6px");
  expect(declarationsFor(".search-choice.select-caption-stack").get("row-gap")).toBe("8px");
  expect(declarationsFor(".form-grid.select-caption-grid .search-choice.select-caption-stack").get("row-gap")).toBe("8px");
});

// The search and its choice are one group with its own gap: a margin of the further-results button would add to it.
it("gives the further-results button of a grouped search no margin of its own", () => {
  expect(declarationsFor(".load-more").get("margin-top")).toBe("1rem");
  expect(declarationsFor(":is(.search-choice, .property-selector) > .load-more").get("margin-top")).toBe("0");
});
