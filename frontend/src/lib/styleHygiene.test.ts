import postcss from "postcss";
import parser, { type Selector } from "postcss-selector-parser";
import tailwindcss from "tailwindcss";
import ts from "typescript";
import { beforeAll, describe, expect, it } from "vitest";

// Issue #49: every class a component uses is defined (authored stylesheet or Tailwind
// utility), every stylesheet is imported, and every design token has a reader. A class nobody
// defines silently does nothing; this is how `muted`, `form-hint` and `btn--secondary` went
// unnoticed (DESIGN.md "Global classes").
const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
});
const stylesheets = import.meta.glob<string>("../**/*.css", { query: "?raw", import: "default", eager: true });
const authoredStyles = Object.entries(stylesheets).map(([path, css]) => ({ path, css, root: postcss.parse(css) }));
const allSource = Object.values(sources).join("\n");

// Run from frontend/ like `npm test`: Tailwind reads tailwind.config.cjs and its content globs from there.
// Classes Tailwind or the browser never define on their own: variant anchors.
const markers = new Set(["group", "peer"]);

// An escape is a backslash with the character, or with its hex code (`.\32 xl\:grid-cols-2` is `2xl:grid-cols-2`).
const classPattern = /\.(-?(?:[_a-zA-Z]|\\[0-9a-fA-F]{1,6} ?|\\.)(?:[\w-]|\\[0-9a-fA-F]{1,6} ?|\\.)*)/g;

function selectorClasses(selector: string): string[] {
  return [...selector.matchAll(classPattern)].map((match) => match[1].replace(/\\(?:([0-9a-fA-F]{1,6}) ?|(.))/g,
    (_, hex: string | undefined, char: string) => hex ? String.fromCodePoint(parseInt(hex, 16)) : char));
}

// Strings compared with `===` are values, not classes.
const compared = /[!=]==?\s*(?:"[^"\n]*"|'[^'\n]*')|(?:"[^"\n]*"|'[^'\n]*')\s*[!=]==?/g;

function literals(expression: string): string[] {
  const found: string[] = [];
  for (const match of expression.replace(compared, " ").matchAll(/"([^"\n]*)"|'([^'\n]*)'|`([^`]*)`/g)) {
    const text = match[1] ?? match[2] ?? match[3] ?? "";
    found.push(text.replace(/\$\{[^}]*\}/g, " "));
    for (const inner of text.matchAll(/\$\{([^}]*)\}/g)) found.push(...literals(inner[1]));
  }
  return found;
}

// Static class tokens of every `className=` attribute: a plain string, or the string literals
// inside a `{...}` expression. Tokens built from an interpolation are not checkable.
function usedClasses(): Map<string, string[]> {
  const used = new Map<string, string[]>();
  for (const [path, text] of Object.entries(sources)) {
    for (const attribute of text.matchAll(/className\s*=\s*/g)) {
      const start = attribute.index + attribute[0].length;
      let expression: string[];
      if (text[start] === '"' || text[start] === "'") {
        expression = [text.slice(start + 1, text.indexOf(text[start], start + 1))];
      } else if (text[start] === "{") {
        let depth = 0;
        let end = start;
        for (; end < text.length; end++) {
          if (text[end] === "{") depth++;
          if (text[end] === "}" && --depth === 0) break;
        }
        expression = literals(text.slice(start + 1, end));
      } else continue;
      for (const token of expression.join(" ").split(/\s+/)) {
        if (!token || token.endsWith("-")) continue;
        used.set(token, [...(used.get(token) ?? []), path]);
      }
    }
  }
  return used;
}

const defined = new Set<string>();
const declared = new Set<string>();
const referenced = new Set<string>();

beforeAll(async () => {
  for (const { path, css, root: authored } of authoredStyles) {
    authored.walkDecls(/^--/, (declaration) => void declared.add(declaration.prop));
    const compiled = css.includes("@tailwind") ? (await postcss([tailwindcss("./tailwind.config.cjs")]).process(css, { from: path })).root : authored;
    compiled.walkRules((rule) => selectorClasses(rule.selector).forEach((name) => defined.add(name)));
    compiled.walkDecls((declaration) => {
      for (const match of declaration.value.matchAll(/var\(\s*(--[\w-]+)/g)) referenced.add(match[1]);
    });
  }
  for (const match of allSource.matchAll(/var\(\s*(--[\w-]+)/g)) referenced.add(match[1]);
}, 60_000);

describe("style hygiene", () => {
  it("scans the application sources and stylesheets", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(100);
    expect(Object.keys(stylesheets).some((path) => path.endsWith("/index.css"))).toBe(true);
    // `btn--primary` is authored CSS; the second class is a Tailwind utility spelled out here only in pieces.
    expect(defined.has("btn--primary") && defined.has(["whitespace", "nowrap"].join("-"))).toBe(true);
  });

  it("uses only classes that a stylesheet or Tailwind defines", () => {
    const undefinedClasses = [...usedClasses()]
      .filter(([token]) => !defined.has(token) && !markers.has(token))
      .map(([token, paths]) => `${token} (${[...new Set(paths)].map((path) => path.replace("../", "")).join(", ")})`);
    expect(undefinedClasses).toEqual([]);
  });

  // Issue #1514: rules whose last reader was removed stay deleted. A class on this list may not return in a stylesheet or
  // a component; a rule nobody reads is how the card list of the property page outlived its markup.
  it("keeps the retired classes out of the stylesheets and the components", () => {
    const retired = ["property-card", "property-cards", "property-card-heading", "property-card-address", "property-card-period",
      "property-card-actions", "knowledge-viewer", "knowledge-viewer-actions", "declaration-document-main",
      "declaration-document-actions", "declaration-approval-dialog", "knowledge-section-heading"];
    expect([...defined].filter((name) => retired.includes(name))).toEqual([]);
    expect([...usedClasses().keys()].filter((name) => retired.includes(name))).toEqual([]);
  });

  it("writes legacy component modifiers with two hyphens", () => {
    const typos = [...usedClasses().keys()].filter((token) => /^(btn|badge)-[a-z]/.test(token));
    expect(typos).toEqual([]);
  });

  it("imports every stylesheet", () => {
    const orphans = Object.keys(stylesheets).filter((path) => {
      const file = path.slice(path.lastIndexOf("/") + 1);
      return !new RegExp(`import\\s+["'][^"']*${file.replace(".", "\\.")}["']`).test(allSource);
    });
    expect(orphans).toEqual([]);
  });

  it("declares only design tokens that something reads", () => {
    expect([...declared].filter((token) => !referenced.has(token)).sort()).toEqual([]);
  });
});

// Issue #1109: control boundaries and focus indicators must stay distinguishable
// on the shared application palette.
function tokensFor(path: string, selectors: string[]) {
  const tokens: Record<string, string> = {};
  const root = authoredStyles.find(style => style.path === path)!.root;
  for (const selector of selectors) {
    root.walkRules(rule => {
      if (rule.selector !== selector) return;
      rule.walkDecls(/^--/, declaration => { tokens[declaration.prop] = declaration.value; });
    });
  }
  return tokens;
}

type RGB = [number, number, number];

function rgb(value: string): RGB {
  if (/^#[0-9a-f]{6}$/i.test(value)) {
    return [1, 3, 5].map(index => parseInt(value.slice(index, index + 2), 16) / 255) as RGB;
  }
  const match = /^(\d+(?:\.\d+)?) (\d+(?:\.\d+)?)% (\d+(?:\.\d+)?)%$/.exec(value);
  if (!match) throw new Error(`Unsupported colour token: ${value}`);
  const hue = Number(match[1]);
  const saturation = Number(match[2]) / 100;
  const lightness = Number(match[3]) / 100;
  const amplitude = saturation * Math.min(lightness, 1 - lightness);
  return [0, 8, 4].map(channel => {
    const k = (channel + hue / 30) % 12;
    return lightness - amplitude * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  }) as RGB;
}

function luminance(colour: RGB) {
  const [r, g, b] = colour.map(channel => channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: RGB, b: RGB) {
  const l1 = luminance(a);
  const l2 = luminance(b);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function tint(colour: RGB, background: RGB, alpha: number): RGB {
  return colour.map((channel, index) => channel * alpha + background[index] * (1 - alpha)) as RGB;
}

// Each focus override has an explicit purpose and an exact declaration contract.
// This also rejects new local rings, alpha colours, removed outlines and shadow-only rings.
const focusExceptions: Record<string, { reason: string; declarations: Record<string, string> }> = {
  '../components/ui/file-field.css | .ui-file-input:focus-visible + .btn': {
    reason: 'Draw the real file input focus on its visible button.',
    declarations: { outline: '3px solid currentColor', 'outline-offset': '-3px' },
  },
  '../components/ui/file-field.css | .ui-file-input[data-pointer]:focus-visible + .btn': {
    reason: 'A mouse press marks the input (ui/pointer-focus.ts); the ring returns with the next key press.',
    declarations: { outline: 'none' },
  },
  '../index.css | summary[data-pointer]:focus-visible': {
    reason: 'A mouse press marks the summary (ui/pointer-focus.ts); the ring returns with the next key press.',
    declarations: { outline: 'none' },
  },
  '../index.css | :where(label):has(:is([type="checkbox"], [type="radio"]):focus-visible),\n:where(main details > summary):focus-visible': {
    reason: 'Show focus inside the entire choice or disclosure row.',
    declarations: { outline: '3px solid currentColor', 'outline-offset': '-3px' },
  },
  '../index.css | label :is([type="checkbox"], [type="radio"]):focus-visible': {
    reason: 'The label already draws the focus ring for this input.',
    declarations: { outline: 'none' },
  },
  '../index.css | :is(.dialog-body, .today-dossier, [data-scroll-region]) :focus-visible': {
    reason: 'Scroll boundaries clip outside outlines.',
    declarations: { 'outline-offset': '-3px', 'outline-color': 'currentColor' },
  },
  '../index.css | .btn.btn--primary:focus-visible, .btn.btn--danger:focus-visible, .ui-date-day[aria-selected="true"]:focus-visible, .today-row[aria-current="true"]:focus-visible, .today-row-arrow[aria-current="true"]:focus-visible': {
    reason: 'Keep a rim of the fill around the inset ring of a filled button.',
    declarations: { 'outline-offset': '-5px' },
  },
  '../index.css | .app-navigation :is(a, summary):focus-visible': {
    reason: 'Draw inside scrollable navigation links to avoid clipping.',
    declarations: { 'outline-offset': '-3px' },
  },
  '../index.css | :where(.btn, button, .app-topbar a, input:not([type=checkbox],[type=radio],[type=hidden]), textarea):focus-visible': {
    reason: 'Keep the ring inside adjoining buttons and rows, using their contrasting text colour.',
    declarations: { 'outline-offset': '-3px', 'outline-color': 'currentColor' },
  },
  '../index.css | :is(.link, .link-button, .today-back):focus-visible': {
    reason: 'Text actions without a box keep the outer ring: inset it would cross their letters or icon.',
    declarations: { 'outline-offset': '3px', 'outline-color': 'hsl(var(--ring))' },
  },
  '../components/ui/table.css | .table-wrap td:has(> a:not(.btn):only-of-type:focus-visible)': {
    reason: 'A link that is the only link of its cell shows the focus on the whole cell (#1401), like the choice cell.',
    declarations: { outline: '3px solid currentColor', 'outline-offset': '-3px' },
  },
  '../components/ui/table.css | .table-wrap td > a:not(.btn):only-of-type:focus-visible': {
    reason: 'The cell already draws the focus ring for this link.',
    declarations: { outline: 'none' },
  },
  '../components/ui/select.css | .ui-select > button.ui-select-trigger:focus': {
    reason: 'Show the same inset ring for pointer, scripted and keyboard focus.',
    declarations: { outline: '3px solid currentColor', 'outline-offset': '-3px' },
  },
  '../components/ui/date-field.css | .ui-date-day:focus-visible': {
    reason: 'Draw inside calendar cells without clipping or crossing an adjacent day.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '-3px' },
  },
  '../components/ui/date-field.css | .ui-date-day[aria-selected="true"]:focus-visible': {
    reason: 'Use the contrasting selected-day ink on the primary fill.',
    declarations: { 'outline-color': 'hsl(var(--primary-foreground))' },
  },
  '../pages/WegSettlementJourney.css | .weg-settlement-journey :is(h1,h4)[tabindex="-1"]:focus': {
    reason: 'Show focus after the journey moves it to a heading, including pointer interaction.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '3px' },
  },
  '../pages/WegSettlementJourney.css | .weg-settlement-journey :is(.weg-resolution, .weg-action-error):focus': {
    reason: 'Show focus on the resolution or error that receives programmatic focus.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '3px' },
  },
  '../components/ui/notice.css | .ui-notice[tabindex]:focus': {
    reason: 'Show the focused feedback message of a public form even after a pointer submission.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '3px' },
  },
};

const fieldSelector = /(?:^|[\s,(>+~])(?:input|select|textarea|\.ui-select-trigger|\.ui-select-carrier|\.today-filter|\.today-search|\.app-menu-button)(?=$|[\s,.:#[)>+~])/;
const dividerToken = /var\(\s*--ui-border\b/;
const fieldTags = new Set(['input', 'Input', 'Select', 'select', 'textarea']);
const focusUtility = /(?:^|:)focus(?:-visible|-within)?:!?(?:ring|outline|border)(?:-|$)/;

function visit(node: ts.Node, callback: (node: ts.Node) => void) {
  callback(node);
  ts.forEachChild(node, child => visit(child, callback));
}

function literalTokens(node: ts.Node) {
  return ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)
    ? node.text.split(/\s+/) : [];
}

function classTokens(node: ts.Node, variables: Map<string, ts.Expression> = new Map()) {
  const tokens: string[] = [];
  visit(node, child => {
    tokens.push(...literalTokens(child));
    if (ts.isIdentifier(child)) {
      const initializer = variables.get(child.text);
      if (initializer) tokens.push(...classTokens(initializer));
    }
  });
  return tokens;
}

// A select with a visible caption opts into the shared layout at its field or form grid.
// Each remaining site has established spacing or no separate visible caption.
const selectCaptionExceptions: Record<string, string> = {
  'components/ui/date-field.tsx | Monat': 'The calendar header displays the month, with an accessible name.',
  'components/ui/date-field.tsx | Jahr': 'The calendar header displays the year, with an accessible name.',
  'components/PropertySelector.tsx | label': 'The select follows an entire search field with 8px spacing; its legend names the group.',
  'pages/CostEntriesPage.tsx | Statusfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/CostEntriesPage.tsx | Objektfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/DunningNoticesPage.tsx | Mahnstatus': 'The filter displays its own selected option and has an accessible name.',
  'pages/DunningNoticesPage.tsx | Mahnstufe': 'The filter displays its own selected option and has an accessible name.',
  'pages/EconomicPlanDetailPage.tsx | `Kategorie ${idx + 1}`': 'The category column is headed by a table header.',
  'pages/MeetingsPage.tsx | Objektfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/MeetingsPage.tsx | Versammlungsstatus': 'The filter displays its own selected option and has an accessible name.',
  'pages/PaymentsPage.tsx | Statusfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/PaymentsPage.tsx | Bankkontofilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/PaymentsPage.tsx | Zahlungstypfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/ResolutionRegisterPage.tsx | Objektfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/SettlementsPage.tsx | Statusfilter': 'The filter displays its own selected option and has an accessible name.',
  'pages/SettlementsPage.tsx | Objektfilter': 'The filter displays its own selected option and has an accessible name.',
};

it('classifies every shared select caption and uses the opted-in caption layouts', () => {
  const failures: string[] = [];
  const exempted = new Set<string>();
  for (const [path, text] of Object.entries(sources)) {
    const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const tags = new Set(['Select']);
    visit(source, node => {
      if (ts.isImportSpecifier(node) && (node.propertyName ?? node.name).text === 'Select') tags.add(node.name.text);
    });
    visit(source, node => {
      if (!(ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) || !tags.has(node.tagName.getText(source))) return;
      const ancestors: { tag: string; classes: string[] }[] = [];
      for (let ancestor = node.parent; ancestor; ancestor = ancestor.parent) {
        if (!ts.isJsxElement(ancestor) || ancestor.openingElement === node) continue;
        const klass = ancestor.openingElement.attributes.properties.find(attribute =>
          ts.isJsxAttribute(attribute) && attribute.name.getText(source) === 'className');
        ancestors.push({
          tag: ancestor.openingElement.tagName.getText(source),
          classes: klass && ts.isJsxAttribute(klass) && klass.initializer ? classTokens(klass.initializer) : [],
        });
      }
      const parent = ancestors[0];
      if (parent?.classes.some(token => ['select-caption-stack', 'select-caption-row'].includes(token))) return;
      if (parent?.tag === 'label' && ancestors.some(ancestor =>
        ancestor.classes.includes('select-caption-grid') && ancestor.classes.includes('form-grid'))) return;
      const grid = ancestors[1]?.classes;
      if (['label', 'div'].includes(parent?.tag) && grid?.includes('select-caption-grid') && !grid.includes('form-grid')) return;
      const identity = node.attributes.properties.find(attribute => ts.isJsxAttribute(attribute) && attribute.name.getText(source) === 'id')
        ?? node.attributes.properties.find(attribute => ts.isJsxAttribute(attribute) && attribute.name.getText(source) === 'aria-label');
      const initializer = identity && ts.isJsxAttribute(identity) ? identity.initializer : undefined;
      const name = initializer && ts.isStringLiteral(initializer) ? initializer.text
        : initializer && ts.isJsxExpression(initializer) ? initializer.expression?.getText(source) : undefined;
      const key = `${path.slice(3)} | ${name ?? ''}`;
      if (key in selectCaptionExceptions && !exempted.has(key)) exempted.add(key);
      else failures.push(`${path}:${source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1} ${name ?? 'wrapped caption'}`);
    });
  }
  expect(failures).toEqual([]);
  expect([...exempted].sort()).toEqual(Object.keys(selectCaptionExceptions).sort());
});

const captionLayouts = new Set(['select-caption-row', 'select-caption-stack', 'select-caption-grid', 'select-caption-column', 'form-grid']);
const wrapperLayoutUtility = /(?:^|:)!?(?:(?:block|hidden|contents|inline(?:-block|-flex|-grid)?|flex(?:-(?:row|col)(?:-reverse)?)?|grid)$|(?:w-(?!full$)|items-|self-|align-|gap-|space-[xy]-))/;
const wrapperLayoutProperty = /^(?:display|flex-direction|align-items|width|gap|row-gap|column-gap)$/;

function jsxTag(node: ts.JsxElement, source: ts.SourceFile) {
  return node.openingElement.tagName.getText(source);
}

function jsxClasses(node: ts.JsxElement, source: ts.SourceFile) {
  const attribute = node.openingElement.attributes.properties.find(prop => ts.isJsxAttribute(prop) && prop.name.getText(source) === 'className');
  return attribute && ts.isJsxAttribute(attribute) && attribute.initializer ? classTokens(attribute.initializer) : [];
}

function inlineLayoutOverride(node: ts.Node, source: ts.SourceFile) {
  if (!ts.isJsxOpeningElement(node) && !ts.isJsxSelfClosingElement(node)) return false;
  const attributes = node.attributes.properties;
  const style = attributes.find(prop =>
    ts.isJsxAttribute(prop) && prop.name.getText(source) === 'style');
  if (!style || !ts.isJsxAttribute(style) || !style.initializer) return false;
  const klass = attributes.find(prop => ts.isJsxAttribute(prop) && prop.name.getText(source) === 'className');
  if (!klass || !ts.isJsxAttribute(klass) || !klass.initializer
    || !classTokens(klass.initializer).some(token => captionLayouts.has(token))) return false;
  let override = false;
  visit(style.initializer, child => {
    if ((ts.isPropertyAssignment(child) || ts.isShorthandPropertyAssignment(child))
      && (ts.isIdentifier(child.name) || ts.isStringLiteral(child.name)) && child.name.text === 'display') override = true;
  });
  return override;
}

it.each(['display: "flex"', '"display": "grid"', 'display'])('detects an inline caption display override %s', property => {
  const source = ts.createSourceFile('example.tsx', `<section className="select-caption-row" style={{${property}}} />`,
    ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const statement = source.statements[0];
  expect(ts.isExpressionStatement(statement) && inlineLayoutOverride(statement.expression, source)).toBe(true);
});

// Model the real wrapper and its ancestors so selectors such as `.form-grid label`
// and `.dialog-body > div` are checked even if they do not mention a caption class.
function wrapperElement(node: ts.JsxElement, source: ts.SourceFile) {
  const chain: ts.JsxElement[] = [];
  for (let ancestor: ts.Node | undefined = node; ancestor; ancestor = ancestor.parent) {
    if (ts.isJsxElement(ancestor)) chain.unshift(ancestor);
  }
  let element: HTMLElement | undefined;
  for (const ancestor of chain) {
    const tag = jsxTag(ancestor, source);
    const child = document.createElement(tag === 'DialogContent' ? 'div' : /^[a-z]+$/.test(tag) ? tag : 'div');
    if (tag === 'DialogContent') child.setAttribute('role', 'dialog');
    child.className = jsxClasses(ancestor, source).join(' ');
    if (element) element.append(child);
    element = child;
  }
  return element!;
}

it('checks layout rules against the actual form and dialog ancestry', () => {
  const source = ts.createSourceFile('example.tsx', '<DialogContent className="dialog-body"><form className="form-grid"><fieldset><div><label className="select-caption-row">A<Select /></label></div></fieldset></form></DialogContent>', ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  visit(source, node => {
    if (!ts.isJsxElement(node) || jsxTag(node, source) !== 'label') return;
    const wrapper = wrapperElement(node, source);
    expect(wrapper.matches('.form-grid label')).toBe(true);
    expect(wrapper.matches('.dialog-body fieldset > div > label')).toBe(true);
    expect(wrapper.matches('[role="dialog"] label')).toBe(true);
    expect(wrapper.matches('.other-form label')).toBe(false);
    expect(wrapper.matches('.form-grid :where(label):where(:not(.select-caption-row, .select-caption-stack))')).toBe(false);
  });
});

// Preflight resets these properties on these elements with an element selector (0,0,1). A rule of zero specificity loses to it
// whatever its position, so such a declaration never reaches the page: it is dead, or the rule needs an element outside `:where()`.
const resetByPreflight: Record<string, RegExp> = {
  margin: /^(?:h[1-6]|p|dl|dd|figure|blockquote|pre|hr|fieldset|ol|ul|menu|button|input|select|textarea)$/,
  padding: /^(?:fieldset|legend|ol|ul|menu|button|input|select|textarea|dialog)$/,
  color: /^(?:a|button|input|select|textarea)$/,
  "text-decoration": /^a$/,
};
// The theme preview of the settings page draws its own miniature; its rules are kept as they are.
const preflightExceptions = [":where(.theme-option-caption input)", ":where(.theme-option-caption p)"];

function subjectTags(selector: Selector): string[] {
  const tags: string[] = [];
  for (const node of [...selector.nodes].reverse()) {
    if (node.type === "combinator") break;
    if (node.type === "tag") tags.push(node.value);
    if (node.type === "pseudo" && [":is", ":where"].includes(node.value)) tags.push(...node.nodes.flatMap(subjectTags));
  }
  return tags;
}

function lostToPreflight(css: string) {
  const found: string[] = [];
  postcss.parse(css).walkRules(rule => {
    for (const selector of rule.selectors) {
      const parsed = parser().astSync(selector).first;
      const zero = parsed.nodes.every(node => node.type === "pseudo" && node.value === ":where");
      if (!zero || preflightExceptions.includes(selector)) continue;
      const tags = subjectTags(parsed);
      rule.walkDecls(({ prop }) => {
        const property = Object.keys(resetByPreflight).find(name => prop === name || prop.startsWith(name + "-"));
        if (property && tags.some(tag => resetByPreflight[property].test(tag))) found.push(`${selector} | ${prop}`);
      });
    }
  });
  return found;
}

it.each([
  [":where(a) { color: red }", [":where(a) | color"]],
  [":where(.x p) { margin-top: 1px }", [":where(.x p) | margin-top"]],
  [":where(.x > :is(p, label)) { margin-block: 1px }", [":where(.x > :is(p, label)) | margin-block"]],
  ["a:where(.x) { color: red }", []],
  [":where(.x span) { margin: 0 }", []],
  [":where(.x summary)::after { margin: 0 }", []],
])("finds the declarations of %s that preflight overrides", (css, expected) => {
  expect(lostToPreflight(css)).toEqual(expected);
});

it("keeps no rule of zero specificity that loses to the preflight reset", () => {
  expect(authoredStyles.flatMap(({ path, css }) => lostToPreflight(css).map(found => `${path.slice(3)} | ${found}`))).toEqual([]);
});

it.each(['flex-row', '!block', 'md:flex-col', 'w-1/2', 'gap-1', 'items-baseline'])('rejects local caption wrapper utility %s', utility => {
  expect(wrapperLayoutUtility.test(utility)).toBe(true);
});

// Exact rules of the shared layouts. Keeping this list selector-specific also
// catches new local rules added under an otherwise familiar form container.
const sharedWrapperRules = new Set([
  // Zero-specificity defaults for whole rows, below the caption classes.
  ':where(form, fieldset)',
  ':where(form, fieldset, dialog, [role="dialog"], :has(> .ui-file-field), :has(> label > :is(:is(input, :where(.ui-select-trigger, .ui-select-carrier)), textarea, .ui-select, .ui-date)))',
  ':where(label:not(.select-caption-row):has(> :is(input:not([type="checkbox"], [type="radio"], [type="hidden"]), textarea, .ui-select, .ui-date)))',
  '.form-grid', '.form-grid.select-caption-grid :is(label, .search-choice)',
  '.form-grid :where(label, .search-choice, .property-selector):where(:not(.select-caption-row, .select-caption-stack))',
  '.select-caption-stack', '.select-caption-grid:not(.form-grid) > :where(label:not(:has(> :is([type="checkbox"], [type="radio"]))), div:has(> label))',
  '.form-grid .select-caption-stack', '.search-choice.select-caption-stack', '.form-grid.select-caption-grid .search-choice.select-caption-stack',
  '.select-caption-row', '.select-caption-row.actions', '.select-caption-column', '.search-choice', '.property-selector',
  '.form-grid .property-selector',
]);

it('prevents form-container wrapper rules and utilities from overriding the shared caption layouts', () => {
  const failures = new Set<string>();
  const rules = authoredStyles.flatMap(({ path, root }) => {
    const found: { path: string; selector: string; declarations: string[] }[] = [];
    root.walkRules(rule => {
      const declarations: string[] = [];
      rule.walkDecls(wrapperLayoutProperty, declaration => { declarations.push(`${declaration.prop}: ${declaration.value}`); });
      if (!declarations.length) return;
      for (const selector of rule.selectors) {
        if (!sharedWrapperRules.has(selector)) found.push({ path, selector, declarations });
      }
    });
    return found;
  });
  for (const [path, text] of Object.entries(sources)) {
    const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    visit(source, node => {
      if (inlineLayoutOverride(node, source)) failures.add(`${path}: inline display override`);
      if (!ts.isJsxElement(node)) return;
      const tag = jsxTag(node, source);
      if (!['label', 'div', 'fieldset', 'form'].includes(tag)) return;
      const tokens = jsxClasses(node, source);
      const hasLayout = tokens.some(token => captionLayouts.has(token));
      const directField = node.children.some(child => {
        if (ts.isJsxElement(child)) return fieldTags.has(jsxTag(child, source));
        return ts.isJsxSelfClosingElement(child) && fieldTags.has(child.tagName.getText(source));
      });
      let parent: ts.Node | undefined = node.parent;
      while (parent && !ts.isJsxElement(parent)) parent = parent.parent;
      const inGrid = !!parent && ts.isJsxElement(parent) && jsxClasses(parent, source).includes('select-caption-grid');
      if (!hasLayout && !(inGrid && directField)) return;
      const isChoice = tag === 'label' && /<input\s+type=["'](?:checkbox|radio)["']/.test(node.getText(source));
      if (isChoice) return;
      for (const token of tokens) {
        if (!directField && tokens.includes('select-caption-grid') && (token === 'grid' || /^gap-/.test(token))) continue;
        if (wrapperLayoutUtility.test(token) || directField && /(?:^|:)!?m[trblxy]?-/.test(token)) failures.add(`${path}: ${token}`);
      }
      if (!directField && !tokens.some(token => token.startsWith('select-caption-'))) return;
      const element = wrapperElement(node, source);
      for (const child of node.children) {
        const childTag = ts.isJsxElement(child) ? jsxTag(child, source) : ts.isJsxSelfClosingElement(child) ? child.tagName.getText(source) : '';
        if (childTag === 'Label' || childTag === 'label') element.append(document.createElement('label'));
        if (childTag === 'Input' || childTag === 'input') element.append(document.createElement('input'));
      }
      for (const rule of rules) {
        // Outer action rows space whole caption groups. A direct field still needs the caption layout.
        if (!directField && tokens.includes('select-caption-row') && rule.selector === '.actions') continue;
        if (element.matches(rule.selector)) failures.add(`${path}: ${rule.path} ${rule.selector} ${rule.declarations.join(', ')}`);
      }
    });
  }
  expect([...failures]).toEqual([]);
});

it('centers caption rows and keeps their spacing in the shared layout', () => {
  const index = authoredStyles.find(style => style.path === '../index.css')!;
  const row: Record<string, string> = {};
  index.root.walkRules('.select-caption-row', rule => { if (rule.parent?.type !== 'root') return; rule.walkDecls(declaration => {
    row[declaration.prop] = declaration.value;
  }); });
  expect(row).toMatchObject({ 'align-items': 'center', gap: '8px 12px' });
  const failures: string[] = [];
  for (const [path, text] of Object.entries(sources)) {
    for (const match of text.matchAll(/<label\b[^>]*className="([^"\n]*select-caption-(?:row|stack)[^"\n]*)"/g)) {
      if (/(?:^|\s)(?:m[trblxy]?-[^\s]+|align-[^\s]+|flex-row|!block)(?:\s|$)/.test(match[1])) failures.push(`${path}: ${match[1]}`);
    }
  }
  expect(failures).toEqual([]);
});

describe('accessible control styling', () => {
  const tokens = tokensFor('../index.css', [':root']);
  const colour = (name: string) => rgb(tokens['--' + name]);

  it('keeps fields, navigation, select options and inset rings distinguishable', () => {
    const surfaces = ['card', 'background', 'muted', 'accent'].map(colour);
    surfaces.push(tint(colour('secondary'), colour('card'), .4));
    for (const surface of surfaces) {
      for (const token of ['ui-input', 'ring']) {
        expect(contrast(colour(token), surface), token).toBeGreaterThanOrEqual(3);
      }
      for (const token of ['foreground', 'muted-foreground', 'primary']) {
        expect(contrast(colour(token), surface), token).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each([
    ['warning-foreground', 'warning'], ['success-foreground', 'success'],
    ['destructive', 'danger-tint'], ['primary-foreground', 'primary'],
    ['primary-foreground', 'primary-hover'], ['destructive-foreground', 'destructive'],
  ])('keeps %s readable on %s', (ink, fill) => {
    expect(contrast(colour(ink), colour(fill))).toBeGreaterThanOrEqual(4.5);
  });

  // The ring of a button takes its ink (`currentColor`), so on a filled button it is white on the fill, in every state.
  it('keeps the inset ring of a filled button distinguishable on every one of its fills', () => {
    for (const [fill, ink] of [['primary', 'primary-foreground'], ['destructive', 'destructive-foreground']]) {
      const rest = colour(fill);
      const hover = fill === 'primary' ? colour('primary-hover') : tint(rest, colour('foreground'), .85);
      const pressed = tint(fill === 'primary' ? colour('primary-hover') : rest, colour('foreground'), .65);
      for (const surface of [rest, hover, pressed]) expect(contrast(colour(ink), surface), fill).toBeGreaterThanOrEqual(3);
    }
    expect(contrast(colour('muted-foreground'), colour('muted')), 'disabled').toBeGreaterThanOrEqual(3);
  });

  // Flush with the edge of a filled button, the white ring stands beside the light page, where it cannot be seen: the button
  // only looks smaller. So the ring of every filled button leaves a rim of its fill around it. Every rule that fills something
  // with the button colour or the destructive colour is named here: the button it fills, or `null` for what is no button.
  it('leaves a rim of the fill around the ring of every filled button', () => {
    const filled: Record<string, string | null> = {
      '.btn--primary': '.btn.btn--primary',
      '.btn--danger': '.btn.btn--danger',
      '.ui-date-day[aria-selected="true"]': '.ui-date-day[aria-selected="true"]',
      '.ui-date-day[aria-selected="true"]:is(:hover, :active)': '.ui-date-day[aria-selected="true"]',
      '.today .ui-date-day[aria-selected="true"]:is(:hover, :active)': '.ui-date-day[aria-selected="true"]',
      // The work overview fills the square under the transparent button of the open row.
      '.today-row[aria-current="true"] + .today-record-fields .today-row-arrow': '.today-row[aria-current="true"]',
      '.topbar-count--open': null,
      '[type="checkbox"]:is(:checked, :indeterminate)': null,
    };
    const found: string[] = [];
    const offsets = new Map<string, number>();
    for (const { root } of authoredStyles) {
      root.walkRules(rule => {
        rule.walkDecls(/^background(-color)?$/, declaration => {
          if (/^hsl\(var\(--(primary|destructive)\)\)$/.test(declaration.value)) found.push(...rule.selectors);
        });
        rule.walkDecls('outline-offset', declaration => {
          for (const selector of rule.selectors) offsets.set(selector.replace(/:focus-visible$/, ''), parseFloat(declaration.value));
        });
      });
    }
    expect([...found].sort()).toEqual(Object.keys(filled).sort());
    // The buttons filled by utility classes (`aria-[current=true]:bg-primary`) are listed by hand.
    const buttons = [...new Set([...Object.values(filled), '.today-row-arrow[aria-current="true"]'])].filter(button => button !== null);
    // 3 px of ring and at least 2 px of fill outside it.
    for (const button of buttons) expect(offsets.get(button), button).toBeLessThanOrEqual(-5);
    // The rim itself stands out from the page and from a card.
    for (const fill of ['primary', 'destructive']) {
      for (const surface of ['background', 'card']) expect(contrast(colour(fill), colour(surface)), fill).toBeGreaterThanOrEqual(3);
    }
  });

  // A save confirmation scrolls with its form: no rule pins a notice over the content (DESIGN.md "Notices").
  it('pins no notice over the content', () => {
    const pinned: string[] = [];
    for (const { path, root } of authoredStyles) {
      root.walkRules(/\.ui-notice/, rule => {
        rule.walkDecls('position', declaration => {
          if (/^(?:sticky|fixed)$/.test(declaration.value)) pinned.push(`${path} | ${rule.selector}`);
        });
      });
    }
    expect(pinned).toEqual([]);
  });

  it('insets focus rings inside every scroll region', () => {
    const root = authoredStyles.find(style => style.path === '../index.css')!.root;
    const offsets: string[] = [];
    root.walkRules(':is(.dialog-body, .today-dossier, [data-scroll-region]) :focus-visible', rule => {
      rule.walkDecls('outline-offset', declaration => { offsets.push(declaration.value); });
    });
    expect(offsets).toEqual(['-3px']);
  });

  it('uses the single solid focus outline and only documented exceptions', () => {
    const seen = new Set<string>();
    const failures: string[] = [];
    let globalRing = false;
    for (const { path, root } of authoredStyles) {
      root.walkRules(rule => {
        const declarations: Record<string, string> = {};
        rule.walkDecls(/^(?:outline(?:-|$)|box-shadow$)/, declaration => {
          if (declaration.prop === 'box-shadow' && !/:focus(?:-visible|-within)?\b/.test(rule.selector)) return;
          declarations[declaration.prop] = declaration.value;
        });
        if (!Object.keys(declarations).length) return;
        const key = `${path} | ${rule.selector}`;
        if (key === '../index.css | :focus-visible') {
          expect(declarations).toEqual({ outline: '3px solid hsl(var(--ring))', 'outline-offset': '3px' });
          globalRing = true;
        } else if (key in focusExceptions) {
          seen.add(key);
          expect(declarations, `${key}: ${focusExceptions[key].reason}`).toEqual(focusExceptions[key].declarations);
        } else {
          failures.push(key);
        }
      });
    }
    expect(failures).toEqual([]);
    expect(globalRing).toBe(true);
    expect([...seen].sort()).toEqual(Object.keys(focusExceptions).sort());
  });

  it('keeps the work overview property caption clear of the six-pixel focus ring', () => {
    const dashboard = authoredStyles.find(style => style.path === '../pages/DashboardPage.css')!;
    const declarations: Record<string, string> = {};
    dashboard.root.walkRules('.today-property', rule => {
      rule.walkDecls(declaration => { declarations[declaration.prop] = declaration.value; });
    });
    expect(declarations).toMatchObject({ 'padding-block': '8px' });
    const index = authoredStyles.find(style => style.path === '../index.css')!;
    const row = index.root.nodes.find(node => node.type === 'rule' && node.selector === '.select-caption-row');
    expect(row?.toString()).toContain('gap: 8px 12px');
  });

  it('lets a figure tile link fill its cell and keeps a scrolled-to focus ring inside the main area', () => {
    const declarations = (path: string, selector: string) => {
      const found: Record<string, string> = {};
      for (const style of authoredStyles) {
        if (style.path !== path) continue;
        style.root.walkRules(rule => {
          if (rule.selector === selector) rule.walkDecls(decl => { found[decl.prop] = decl.value; });
        });
      }
      return found;
    };
    expect(declarations('../pages/DashboardPage.css', '.today-totals > div, .today-totals dd').display).toBe('grid');
    // The ring is 3 px wide at 3 px offset; the scroll container keeps more than that clear.
    expect(parseFloat(declarations('../index.css', '.app-main')['scroll-padding-block'])).toBeGreaterThanOrEqual(6);
  });

  it('uses field boundaries instead of divider tokens and distinguishes disabled fields', () => {
    const failures: string[] = [];
    const disabled: Record<string, string> = {};
    for (const { path, root } of authoredStyles) {
      root.walkRules(rule => {
        if (!fieldSelector.test(rule.selector)) return;
        if (path === '../index.css' && rule.selectors.includes('textarea:disabled')) {
          rule.walkDecls(declaration => { disabled[declaration.prop] = declaration.value; });
          return;
        }
        rule.walkDecls(/^border(?:-|$)/, declaration => {
          if (dividerToken.test(declaration.value)) failures.push(`${path} | ${rule.selector}`);
        });
      });
    }
    expect(failures).toEqual([]);
    expect(disabled).toEqual({ opacity: '1', cursor: 'not-allowed', background: 'hsl(var(--muted))', color: 'hsl(var(--muted-foreground))', 'border-color': 'hsl(var(--ui-border))' });
  });

  it('keeps component fields and focus on the shared styling', () => {
    // The drawer moves focus into a link; suppress its container outline only.
    const drawerException = '../components/AppShell.tsx | navigation-drawer outline-none';
    const seen = new Set<string>();
    const failures = new Set<string>();
    const fieldClasses = new Set<string>();
    for (const [path, text] of Object.entries(sources)) {
      const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true);
      visit(source, node => {
        const tokens = literalTokens(node);
        for (const token of tokens) {
          if (!focusUtility.test(token) && token !== 'outline-none') continue;
          const drawer = path === '../components/AppShell.tsx' && token === 'outline-none'
            && tokens.includes('navigation-drawer') && ts.isJsxAttribute(node.parent)
            && node.parent.name.getText(source) === 'className';
          if (drawer) seen.add(drawerException);
          else failures.add(`${path} | ${token}`);
        }
      });
      // Class strings are sometimes shared by several fields via a local constant.
      const variables = new Map<string, ts.Expression>();
      visit(source, node => {
        if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
          variables.set(node.name.text, node.initializer);
        }
      });
      visit(source, node => {
        if (!(ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) || !fieldTags.has(node.tagName.getText(source))) return;
        for (const attribute of node.attributes.properties) {
          if (!ts.isJsxAttribute(attribute) || attribute.name.getText(source) !== 'className' || !attribute.initializer) continue;
          const classes = classTokens(attribute.initializer, variables);
          classes.forEach(name => fieldClasses.add(name));
          if (classes.some(token => /(?:^|:)border-border(?:\/|$)/.test(token))) {
            failures.add(`${path} | ${node.tagName.getText(source)} uses border-border`);
          }
        }
      });
    }
    for (const { path, root } of authoredStyles) {
      root.walkRules(rule => {
        if (path === '../index.css' && rule.selectors.includes('textarea:disabled')) return;
        if (!selectorClasses(rule.selector).some(name => fieldClasses.has(name))) return;
        rule.walkDecls(/^border(?:-|$)/, declaration => {
          if (dividerToken.test(declaration.value)) failures.add(`${path} | ${rule.selector}`);
        });
      });
    }
    expect([...failures]).toEqual([]);
    expect([...seen]).toEqual([drawerException]);
  });
});
