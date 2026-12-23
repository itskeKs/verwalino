import postcss from "postcss";
import { expect, it } from "vitest";

const styles = import.meta.glob<string>("../**/*.css", {
  query: "?raw", import: "default", eager: true,
});

// A single selector gives the input, trigger and sizing carrier the same
// declarations and specificity, even in a contextual selector or media query.
const sharedField = /:is\(input(?:\[type="search"\])?,\s*:where\(\.ui-select-trigger,\s*\.ui-select-carrier\)\)/g;
const field = /(?:^|[\s,(>+~])(?:input|\.ui-select-trigger|\.ui-select-carrier)(?=$|[\s,.:#[)>+~])/i;

// Native-only control types, ancestor queries and the
// implementation of the custom select itself are deliberate exceptions.
const exceptions: Record<string, string> = {
  '../components/ui/date-field.css | .ui-date-entry > :is(input, .ui-date-icon)': 'Overlay the opener on the date textbox.',
  '../components/ui/date-field.css | .ui-date-entry > input': 'Fill the date entry track.',
  '../components/ui/date-field.css | .ui-date[data-open="true"] .ui-date-entry > input': 'Open date border.',
  '../components/ui/date-field.css | .ui-date[data-open] input[aria-invalid="true"]': 'Date and time validation border.',
  '../components/ui/date-field.css | .ui-date-calendar .ui-date-header > .ui-select > button.ui-select-trigger': 'Compact month and year controls.',
  '../index.css | :where(label:not(.select-caption-row):has(> :is(input:not([type="checkbox"], [type="radio"], [type="hidden"]), textarea, .ui-select, .ui-date)))': 'Stack the caption above its control.',
  '../index.css | :where(.btn, button, .app-topbar a, input:not([type=checkbox],[type=radio],[type=hidden]), textarea):focus-visible': 'Button includes the select trigger. Its hidden carrier never receives keyboard focus.',
  '../index.css | input[type="checkbox"]': 'Native checkbox accent.',
  '../index.css | input[type="radio"]': 'Native radio accent.',
  '../index.css | .theme-option:has(input:checked)': 'The card containing the chosen radio.',
  '../index.css | :where(.theme-option-caption input)': 'Theme radio dimensions.',
  '../index.css | :where(.declaration-import-section input[type="file"])': 'Native file picker layout.',
  '../index.css | :where(.declaration-publication-choice input)': 'Native publication choice radio.',
  '../index.css | :where(.scope-setup .form-grid input[type="checkbox"])': 'Native capability checkbox.',
  '../index.css | :where(.source-admission-review .review-confirmation input)': 'Native confirmation checkbox.',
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
};

function unsharedField(path: string, selector: string) {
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
  expect(declarations).toMatchObject({ "font-size": "1rem", "font-weight": "600" });
});

it("keeps search label spacing at 6px inside forms as well as standalone", () => {
  const declarations: Record<string, string> = {};
  postcss.parse(styles["../index.css"]).walkRules(rule => {
    if (!rule.selectors.includes(':where(.form-grid .property-selector > label)')) return;
    rule.walkDecls(declaration => { declarations[declaration.prop] = declaration.value; });
  });
  expect(declarations.gap).toBe("6px");
});
