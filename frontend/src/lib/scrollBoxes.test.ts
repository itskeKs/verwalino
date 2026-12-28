import postcss from "postcss";
import ts from "typescript";
import { expect, it } from "vitest";

// A visually hidden text (`sr-only`), a hidden heading row or a hidden carrier input is absolutely positioned. It scrolls with its
// content only when the box that scrolls is its containing block. Otherwise it stays where the content would have ended, far below the
// window, and the document grows to reach it: the window scrolls past the page into an empty screen. So every box that scrolls is
// positioned (DESIGN.md "App shell"), whatever it holds today.
const styles = import.meta.glob<string>("../**/*.css", { query: "?raw", import: "default", eager: true });
const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], { query: "?raw", import: "default", eager: true });

/** Selectors that scroll without being positioned. A text area holds no elements. */
function unpositionedRules(sheets: Record<string, string>): string[] {
  const scrolling: string[] = [];
  const positioned = new Set<string>();
  for (const [path, css] of Object.entries(sheets)) {
    postcss.parse(css).walkRules(rule => {
      for (const selector of rule.selectors) {
        const key = `${path} ${selector.replace(/\s+/g, " ")}`;
        rule.walkDecls(/^overflow(-[xy]|-block|-inline)?$/, ({ value }) => {
          if (/\b(auto|scroll)\b/.test(value) && selector !== "textarea") scrolling.push(key);
        });
        rule.walkDecls("position", ({ value }) => { if (value !== "static") positioned.add(key); });
      }
    });
  }
  return [...new Set(scrolling)].filter(key => !positioned.has(key));
}

/** Class lists with a scrolling utility and no positioning one. */
function unpositionedClasses(files: Record<string, string>): string[] {
  const found: string[] = [];
  for (const [path, text] of Object.entries(files)) {
    const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const visit = (node: ts.Node) => {
      if (ts.isStringLiteralLike(node) || ts.isTemplateHead(node)) {
        const words = node.text.split(/\s+/).map(word => word.replace(/^(?:[\w-]+:)*!?/, ""));
        if (words.some(word => /^overflow(-[xy])?-(auto|scroll)$/.test(word))
          && !words.some(word => /^(relative|absolute|fixed|sticky)$/.test(word))) found.push(`${path} ${node.text}`);
      }
      ts.forEachChild(node, visit);
    };
    visit(file);
  }
  return found;
}

it("positions every box that scrolls, so hidden texts scroll with its content", () => {
  expect(unpositionedRules(styles)).toEqual([]);
  expect(unpositionedClasses(sources)).toEqual([]);
});

it("finds a scrolling box that is not positioned", () => {
  expect(unpositionedRules({ "a.css": ".page { overflow-y: auto; }" })).toEqual(["a.css .page"]);
  expect(unpositionedRules({ "a.css": "@media (max-width: 899.98px) { .a, .b { overflow: hidden scroll; } }\n.a { position: relative; }" })).toEqual(["a.css .b"]);
  expect(unpositionedRules({ "a.css": ".page { overflow: auto; position: sticky; } textarea { overflow: auto; } .cut { overflow: hidden; }" })).toEqual([]);
  expect(unpositionedClasses({ "a.tsx": 'const a = <div className="max-h-64 sm:overflow-y-auto">x</div>;' })).toHaveLength(1);
  expect(unpositionedClasses({ "a.tsx": 'const a = <div className={`relative overflow-auto ${b}`}>x</div>;' })).toEqual([]);
});
