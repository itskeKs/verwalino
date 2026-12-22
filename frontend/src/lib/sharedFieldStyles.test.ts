import postcss from "postcss";
import { expect, it } from "vitest";

const styles = import.meta.glob<string>("../**/*.css", {
  query: "?raw", import: "default", eager: true,
});

// A single selector gives the input, trigger and sizing carrier the same
// declarations and specificity, even in a contextual selector or media query.
const sharedField = /:is\(input(?:\[type="search"\])?,\s*:where\(\.ui-select-trigger,\s*\.ui-select-carrier\)\)/g;
const field = /(?:^|[\s,(>+~])(?:input|\.ui-select-trigger|\.ui-select-carrier)(?=$|[\s,.:#[)>+~])/i;

const textControl = 'input:not([type="checkbox"], [type="radio"], [type="hidden"], [type="file"]), .ui-select, textarea';
const stackedParents = '.search-choice, .property-selector, .public-auth-field, .declaration-publication-field, .review-decision, .review-reason';
const layoutParents = '.grid, .flex, .inline-grid, .inline-flex';
const wrappingLayout = `label:has(> :where(${textControl})):not(.flex, .inline-flex, .today-property, .today-search)`;
const wrappingGap = `label:has(> :is(${textControl})):not(.today-search)`;
const siblingGap = `:is(${layoutParents}):has(> label ~ :where(${textControl}))`;
const siblingMargin = `label:has(+ :where(${textControl})):not(:where(:is(${stackedParents}, ${layoutParents}) > label))`;
const legendMargin = `fieldset:has(:where(${textControl})) > legend`;
const captionSelectors = new Set([wrappingLayout, wrappingGap, siblingGap, siblingMargin, legendMargin]);

// Native-only control types, ancestor queries and the
// implementation of the custom select itself are deliberate exceptions.
const exceptions: Record<string, string> = {
  '../index.css | input[type="checkbox"]': 'Native checkbox accent.',
  '../index.css | input[type="radio"]': 'Native radio accent.',
  '../index.css | .theme-option:has(input:checked)': 'The card containing the chosen radio.',
  '../index.css | .theme-option-caption input': 'Theme radio dimensions.',
  '../index.css | .declaration-import-section input[type="file"]': 'Native file picker layout.',
  '../index.css | .declaration-publication-choice input': 'Native publication choice radio.',
  '../index.css | .scope-setup .form-grid input[type="checkbox"]': 'Native capability checkbox.',
  '../index.css | .source-admission-review .review-confirmation input': 'Native confirmation checkbox.',
  '../pages/IntakeJourney.css | .intake-journey input:is([type="checkbox"], [type="radio"])': 'Native choice layout.',
  '../pages/SettlementJourney.css | .settlement-journey input:is([type="checkbox"], [type="radio"])': 'Native choice dimensions.',
  '../pages/SettlementJourney.css | .settlement-journey label:has(> input:is([type="checkbox"], [type="radio"]))': 'Native choice label layout.',
  '../pages/WegSettlementJourney.css | .weg-settlement-journey [aria-label="Datengrundlage bestätigen"] > label:has(> input)': 'Confirmation label layout.',
  '../components/ui/select.css | .ui-select > .ui-select-carrier': 'Hidden carrier measures the widest option at selected-row weight.',
  '../components/ui/select.css | .ui-select-trigger': 'Trigger grid and flex mechanics.',
  '../components/ui/select.css | .ui-select-trigger[aria-expanded="true"] .ui-select-arrow': 'Open chevron rotates.',
  '../components/ui/select.css | .ui-select > button.ui-select-trigger:not(:disabled):hover': 'Interactive hover surface.',
  '../components/ui/select.css | .ui-select > button.ui-select-trigger[aria-expanded="true"]:not(:disabled)': 'Open surface and border.',
  '../components/ui/select.css | .ui-select > button.ui-select-trigger[aria-invalid="true"]:not(:disabled)': 'Custom validity border.',
  '../components/ui/select.css | .ui-select > button.ui-select-trigger[aria-invalid="true"]:focus': 'Programmatic invalid focus ring.',
  '../components/ui/select.css | .today .ui-select > button.ui-select-trigger:not(:disabled):hover': 'Today hover surface.',
  '../components/ui/select.css | .today .ui-select > button.ui-select-trigger[aria-expanded="true"]:not(:disabled)': 'Today open surface.',
};

function unsharedField(path: string, selector: string) {
  // Caption layout styles match the wrapper, not the two elements inside it.
  if (path === '../index.css' && captionSelectors.has(selector)) return false;
  const remaining = selector.replace(sharedField, "").replace(/:not\(:where\(\.ui-select-trigger\)\)/g, "");
  return field.test(remaining) && !exceptions[`${path} | ${selector}`];
}

it.each([
  [".form-grid input", true],
  [".filters INPUT[type=text]:focus", true],
  [".form-grid :is(input, :where(.ui-select-carrier))", true],
  [".form-grid :is(input, .ui-select-trigger, .ui-select-carrier)", true],
  [".form-grid :is(input, :where(.ui-select-trigger))", true],
  [".form-grid :is(input, :where(.ui-select-trigger, .ui-select-carrier))", false],
  [".form-grid :is(input, :where(.ui-select-trigger, .ui-select-carrier)):disabled", false],
  [".form-grid :is(input, :where(.ui-select-trigger, .ui-select-carrier)) input", true],
  [".today button:not(:where(.ui-select-trigger)):focus-visible", false],
] as const)("recognizes an unshared field selector in %s", (selector, unshared) => {
  expect(unsharedField("unknown.css", selector)).toBe(unshared);
});

it("shares all authored input field rules with the custom select at equal specificity", () => {
  const violations: string[] = [];
  for (const [path, css] of Object.entries(styles)) {
    postcss.parse(css).walkRules(rule => {
      for (const selector of rule.selectors) {
        if (unsharedField(path, selector)) violations.push(`${path}:${rule.source?.start?.line} | ${selector}`);
      }
    });
  }
  expect(violations).toEqual([]);
});


it("gives grouped property searches the same inherited typography as form labels", () => {
  const declarations: Record<string, string> = {};
  postcss.parse(styles["../index.css"]).walkRules('.form-grid :is(label, .search-choice, .property-selector)', rule => {
    rule.walkDecls(declaration => { declarations[declaration.prop] = declaration.value; });
  });
  expect(declarations).toMatchObject({ "font-size": "0.82rem", "font-weight": "500" });
});

it("keeps a shared eight-pixel caption clearance and rejects narrower local field gaps", () => {
  const violations: string[] = [];
  const captions = /(?:^|[\s,.>+~(])(?:label|legend|search-choice|property-selector|public-auth-field|declaration-publication-field|knowledge-search-label|today-property|review-decision|review-reason|weg-paid-owner)(?=$|[\s,.:#[)>+~])/;
  function tooSmall(value: string) {
    const match = /^(-?\d*\.?\d+)(px|rem)?$/.exec(value);
    return match && Number(match[1]) * (match[2] === 'rem' ? 15 : 1) < 8;
  }
  for (const [path, css] of Object.entries(styles)) {
    postcss.parse(css).walkRules(rule => {
      if (!captions.test(rule.selector) || /checkbox|radio/.test(rule.selector) && !rule.selector.includes('.ui-select')) return;
      rule.walkDecls(/^(?:gap|row-gap|column-gap)$/, declaration => {
        if (declaration.value === 'var(--field-caption-gap)') return;
        if (declaration.value.split(/\s+/).some(tooSmall)) violations.push(`${path}:${rule.source?.start?.line} | ${rule.selector} ${declaration.prop}: ${declaration.value}`);
      });
      // These captions either sit outside the field's layout box or precede a
      // separate control. Reject local right/bottom resets of their clearance.
      if (!/\b(?:label|legend)\b/.test(rule.selector)) return;
      rule.walkDecls(/^margin(?:-(?:inline|block)(?:-end)?|-right|-bottom)?$/, declaration => {
        const values = declaration.value.split(/\s+/);
        const ends = declaration.prop === 'margin' ? [values[1] ?? values[0], values[2] ?? values[0]]
          : [values.at(-1)!];
        if (ends.some(tooSmall)) violations.push(`${path}:${rule.source?.start?.line} | ${rule.selector} ${declaration.prop}: ${declaration.value}`);
      });
    });
  }
  expect(violations).toEqual([]);
  const index = postcss.parse(styles['../index.css']);
  let token = '';
  index.walkDecls('--field-caption-gap', declaration => { token = declaration.value; });
  expect(token).toBe('8px');
  const declarations = (selector: string) => {
    const result: Record<string, string> = {};
    index.walkRules(rule => {
      if (rule.selectors.includes(selector)) rule.walkDecls(declaration => { result[declaration.prop] = declaration.value; });
    });
    return result;
  };
  const gap = 'var(--field-caption-gap)';
  expect(declarations(wrappingLayout)).toMatchObject({ display: 'grid' });
  for (const selector of [wrappingGap, siblingGap, '.form-grid label', ...stackedParents.split(', ')]) {
    expect(declarations(selector), selector).toMatchObject({ gap });
  }
  expect(declarations(siblingMargin)).toMatchObject({ display: 'inline-block', 'margin-block-end': gap, 'margin-inline-end': gap });
  expect(declarations(legendMargin)).toMatchObject({ 'margin-block-end': gap });
});
