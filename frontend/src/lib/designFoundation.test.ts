import postcss from "postcss";
import parseSelector, { type Selector } from "postcss-selector-parser";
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
          if (local && subject.some(name => shared.test(name)) &&
            (small || /^(border-radius|outline.*|font-family|(?:min-)?height|appearance|resize|box-shadow)$/.test(prop)))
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
  for (const selector of [".btn", "button", ".ui-date-entry", ':is(input, :where(.ui-select-trigger, .ui-select-carrier)):not([type="checkbox"]):not([type="radio"]):not([type="hidden"])']) {
    expect.soft(declarationsFor(selector).get("height"), selector).toBe("44px");
  }
  expect(declarationsFor(".form-grid :where(label, .search-choice, .property-selector):where(:not(.select-caption-row, .select-caption-stack))").get("align-content")).toBe("start");
});

it("reserves icon space and leaves structural links to their components", () => {
  expect.soft(declarationsFor("a:not([class])").has("text-decoration")).toBe(false);
  expect(styles["../index.css"]).toContain("padding-inline-start: var(--field-text-start, 12px)");
  expect(styles["../pages/DashboardPage.css"]).toContain("--field-text-start: 40px");
});

it("distinguishes pressed summaries and protects legacy badges and action gaps", () => {
  expect.soft(declarationsFor(".app-navigation summary:active").get("background")).toBeTruthy();
  expect.soft(declarationsFor(".badge").get("font-size")).toBe("14px !important");
  expect.soft(declarationsFor('[style*="gap: 0.5rem"]:has(> :is(button, .btn))').get("gap")).toBe("8px !important");
  for (const selector of [".actions", ".knowledge-viewer-actions", ".declaration-decision-actions", ".gap-2:has(> :is(button, .btn))"]) {
    expect.soft(declarationsFor(selector).get("gap"), selector).toBe("8px");
  }
});
