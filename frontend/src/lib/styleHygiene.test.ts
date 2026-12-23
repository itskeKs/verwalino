import postcss from "postcss";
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

const classPattern = /\.(-?(?:[_a-zA-Z]|\\.)(?:[\w-]|\\.)*)/g;

function selectorClasses(selector: string): string[] {
  return [...selector.matchAll(classPattern)].map((match) => match[1].replace(/\\(.)/g, "$1"));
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
// across the two personal designs and the work overview's independent palette.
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
  '../index.css | .app-navigation :is(a, summary):focus-visible': {
    reason: 'Draw inside scrollable navigation links to avoid clipping.',
    declarations: { 'outline-offset': '-3px' },
  },
  '../index.css | .app-layout--warm:not([data-page="today"]) .app-sidebar :is(.primary-navigation a, .navigation-more > summary):focus-visible': {
    reason: 'Use the light navigation ink on the dark Warm navigation surface.',
    declarations: { 'outline-color': 'var(--nav-ink)' },
  },
  '../pages/DashboardPage.css | .today button:not(:where(.ui-select-trigger)):focus-visible': {
    reason: 'Keep the ring inside adjoining buttons and rows, using their contrasting text colour.',
    declarations: { 'outline-offset': '-3px', 'outline-color': 'currentColor' },
  },
  '../pages/DashboardPage.css | .today :is(.btn--primary, .link-button, .today-back, .dialog-close):focus-visible': {
    reason: 'Filled buttons and buttons without a box keep the outer ring: inset it reads as a smaller button or crosses the text or icon.',
    declarations: { 'outline-offset': '3px', 'outline-color': 'hsl(var(--ring))' },
  },
  '../components/ui/select.css | .ui-select > button.ui-select-trigger[aria-invalid="true"]:focus': {
    reason: 'A refused submit focuses the field by script; the shared ring must show without keyboard modality.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '2px' },
  },
  '../components/ui/date-field.css | .ui-date-day:focus-visible': {
    reason: 'Draw inside calendar cells without clipping or crossing an adjacent day.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '-3px' },
  },
  '../components/ui/date-field.css | .ui-date-day[aria-selected="true"]:focus-visible': {
    reason: 'Use the contrasting selected-day ink on the primary fill.',
    declarations: { 'outline-color': 'hsl(var(--primary-foreground))' },
  },
  '../pages/DashboardPage.css | .today-search:focus-within': {
    reason: 'Draw the visible ring on the compound search control instead of its input.',
    declarations: { outline: '2px solid var(--today-forest)', 'outline-offset': '-2px' },
  },
  '../pages/DashboardPage.css | .today .today-controls .today-search :is(input[type="search"], :where(.ui-select-trigger, .ui-select-carrier))': {
    reason: 'The enclosing search control has the focus-within ring.',
    declarations: { outline: '0' },
  },
  '../pages/SettlementJourney.css | .today.settlement-journey :is(.btn, a, :is(input, :where(.ui-select-trigger, .ui-select-carrier)), textarea):focus-visible, .today.settlement-journey .btn[aria-expanded]:focus, .today.settlement-journey :is(h2, h3)[tabindex="-1"]:focus': {
    reason: 'Show focus on expanded actions and programmatically focused headings, with spacing for the settlement layout.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '2px', 'box-shadow': 'none' },
  },
  '../pages/WegSettlementJourney.css | .today.weg-settlement-journey :is(h1,h4)[tabindex="-1"]:focus': {
    reason: 'Show focus after the journey moves it to a heading, including pointer interaction.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '2px' },
  },
  '../pages/WegSettlementJourney.css | .today.weg-settlement-journey :is(.weg-resolution, .weg-action-error):focus': {
    reason: 'Show focus on the resolution or error that receives programmatic focus.',
    declarations: { outline: '3px solid hsl(var(--ring))', 'outline-offset': '2px' },
  },
  '../components/PublicAuthLayout.css | .public-auth-message:focus': {
    reason: 'Show the focused feedback message even after a pointer submission.',
    declarations: { outline: '2px solid hsl(var(--ring))', 'outline-offset': '3px' },
  },
};

const fieldSelector = /(?:^|[\s,(>+~])(?:input|select|textarea|\.ui-select-trigger|\.ui-select-carrier|\.today-filter|\.today-search|\.app-menu-button)(?=$|[\s,.:#[)>+~])/;
const dividerToken = /var\(\s*--(?:ui-border|today-line)\b/;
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

it.each(['flex-row', '!block', 'md:flex-col', 'w-1/2', 'gap-1', 'items-baseline'])('rejects local caption wrapper utility %s', utility => {
  expect(wrapperLayoutUtility.test(utility)).toBe(true);
});

// Exact rules of the shared layouts. Keeping this list selector-specific also
// catches new local rules added under an otherwise familiar form container.
const sharedWrapperRules = new Set([
  // This grid spaces the two fields. Each child label owns its caption spacing.
  '.declaration-document-main',
  '.form-grid', '.form-grid.select-caption-grid :is(label, .search-choice)',
  '.form-grid :where(label, .search-choice, .property-selector):where(:not(.select-caption-row, .select-caption-stack))',
  '.select-caption-stack', '.select-caption-grid:not(.form-grid) > :where(label:not(:has(> :is([type="checkbox"], [type="radio"]))), div:has(> label))',
  '.form-grid .select-caption-stack', '.search-choice.select-caption-stack',
  '.select-caption-row', '.select-caption-column', '.search-choice', '.property-selector',
  '.form-grid .property-selector', '.property-selector > label', '.form-grid .property-selector > label',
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
  const klar = tokensFor('../index.css', [':root', ':root, :root[data-design-theme="klar"]']);
  const warm = { ...klar, ...tokensFor('../index.css', [':root[data-design-theme="warm"]']) };
  const today = tokensFor('../pages/DashboardPage.css', ['.today, .app-layout[data-page="today"]']);

  it('keeps field boundaries and focus rings at 3:1 against their surfaces', () => {
    const failures: string[] = [];
    function check(design: string, tokens: Record<string, string>, surfaces: Record<string, RGB>) {
      for (const token of ['--ui-input', '--ring']) {
        for (const [surface, colour] of Object.entries(surfaces)) {
          const ratio = contrast(rgb(tokens[token]), colour);
          if (ratio < 3) failures.push(`${design} ${token} on ${surface}: ${ratio.toFixed(2)}:1`);
        }
      }
    }
    for (const [design, tokens] of Object.entries({ Klar: klar, Warm: warm })) {
      const card = rgb(tokens['--card']);
      const page = rgb(tokens['--background']);
      const secondary = rgb(tokens['--secondary']);
      // The shared tinted panels use bg-secondary/40 over cards or the page.
      check(design, tokens, { card, page, 'tinted card': tint(secondary, card, .4), 'tinted page': tint(secondary, page, .4) });
    }
    check('Work overview', today, { base: rgb(today['--today-base']), panel: rgb(today['--today-panel']), selection: rgb(today['--today-selection']) });
    expect(failures).toEqual([]);
  });

  it('keeps select option text and the active bar distinguishable in all designs', () => {
    const failures: string[] = [];
    for (const [design, tokens, active] of [
      ['Klar', klar, klar['--accent']], ['Warm', warm, warm['--accent']],
      ['Work overview (Klar)', { ...klar, ...today }, today['--today-selection']],
      ['Work overview (Warm)', { ...warm, ...today }, today['--today-selection']],
    ] as const) {
      for (const surface of [tokens['--card'], active]) {
        for (const ink of ['--foreground', '--muted-foreground']) {
          const ratio = contrast(rgb(tokens[ink]), rgb(surface));
          if (ratio < 4.5) failures.push(`${design} ${ink}: ${ratio.toFixed(2)}:1`);
        }
        if (contrast(rgb(tokens['--ring']), rgb(surface)) < 3) failures.push(`${design} active bar`);
      }
    }
    expect(failures).toEqual([]);
  });

  it('contrasts every inset outline with the component fill', () => {
    const failures: string[] = [];
    function check(name: string, tokens: Record<string, string>, ring: string, ...fills: string[]) {
      function resolve(value: string) {
        if (value === 'white' || value === '#fff') return rgb('#ffffff');
        const token = /var\((--[\w-]+)\)/.exec(value)?.[1];
        return rgb(token ? tokens[token] : value);
      }
      for (const fill of fills) {
        const ratio = contrast(resolve(ring), resolve(fill));
        if (ratio < 3) failures.push(`${name} on ${fill}: ${ratio.toFixed(2)}:1`);
      }
    }
    function property(selector: string, prop: string) {
      let value = '';
      for (const { root } of authoredStyles) {
        root.walkRules(selector, rule => {
          rule.walkDecls(prop, declaration => { value = declaration.value; });
        });
      }
      expect(value, selector + ' ' + prop).toBeTruthy();
      return value;
    }
    const global = property(':focus-visible', 'outline');
    for (const { root } of authoredStyles) {
      root.walkDecls('outline-offset', offset => {
        if (!offset.value.startsWith('-') || offset.parent?.type !== 'rule') return;
        const selector = offset.parent.selector;
        switch (selector) {
          case '.app-navigation :is(a, summary):focus-visible': {
            check('Klar navigation', klar, global, klar['--nav-surface'], klar['--nav-active'], klar['--nav-hover']);
            const ink = property('.app-layout--warm:not([data-page="today"]) .app-sidebar :is(.primary-navigation a, .navigation-more > summary):focus-visible', 'outline-color');
            check('Warm navigation', warm, ink, warm['--nav-surface'], warm['--nav-active'], warm['--nav-hover']);
            for (const theme of [klar, warm]) check('Drawer', theme, global, theme['--card'], theme['--accent']);
            check('Heute navigation', today, global, today['--today-panel'], today['--today-selection']);
            break;
          }
          case '.ui-date-day:focus-visible':
            for (const theme of [klar, warm, { ...klar, ...today }, { ...warm, ...today }]) {
              check(selector, theme, property(selector, 'outline'), theme['--card'], theme['--accent'],
                theme['--today-selection'] ?? theme['--accent']);
              check('Selected calendar day', theme, property('.ui-date-day[aria-selected="true"]:focus-visible', 'outline-color'), theme['--primary']);
            }
            break;
          case '.today-search:focus-within':
            check(selector, today, property(selector, 'outline'), today['--today-base'], today['--today-panel']);
            break;
          case '.today button:not(:where(.ui-select-trigger)):focus-visible': {
            let ring = global;
            offset.parent.walkDecls('outline-color', declaration => { ring = declaration.value; });
            for (const component of ['.today .btn--primary', '.bank-review .bank-review-table button[aria-current="true"]',
              '.today-filter[aria-pressed="true"], .today-filter:hover']) {
              const colour = ring === 'currentColor' ? property(component, 'color') : ring;
              check(component, today, colour, property(component, 'background'));
              if (component === '.today .btn--primary') check(component, today, colour, property(component + ':hover', 'background'));
            }
            for (const theme of [klar, warm]) {
              const colour = ring === 'currentColor' ? property('.btn', 'color') : ring;
              check('Heute .btn', { ...theme, ...today }, colour, property('.btn', 'background'), property('.btn:hover', 'background'));
            }
            check('Heute plain button', today, ring === 'currentColor' ? today['--today-ink'] : ring, today['--today-base'], today['--today-panel']);
            break;
          }
          default: failures.push('Missing inset contrast check: ' + selector);
        }
      });
    }
    expect(failures).toEqual([]);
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
        if (path === '../index.css' && rule.selector === ':is(input, :where(.ui-select-trigger, .ui-select-carrier)):not([type="checkbox"]):not([type="radio"]):not([type="hidden"]):disabled, textarea:disabled') {
          rule.walkDecls(/^(?:opacity|cursor)$/, declaration => { disabled[declaration.prop] = declaration.value; });
        }
        rule.walkDecls(/^border(?:-|$)/, declaration => {
          if (dividerToken.test(declaration.value)) failures.push(`${path} | ${rule.selector}`);
        });
      });
    }
    expect(failures).toEqual([]);
    expect(disabled).toEqual({ opacity: '.5', cursor: 'not-allowed' });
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
