import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
});

// Issue #1108: each direct library import has a known reason.
// Compare occurrences as well as paths to prevent more dialogs in an exempt file.
const libraryImports = {
  "../components/ui/dialog.tsx": "Shared dialog with restoration for controlled openers.",
  "../components/AppShell.tsx": "Navigation drawer has its own focus restoration.",
};
it.each([
  { name: "direct dialog library imports", pattern: /["'`]@radix-ui\/react-dialog["'`]/g, allowed: libraryImports },
])("permits only the documented $name", ({ pattern, allowed }) => {
  const occurrences = Object.entries(sources).flatMap(([path, source]) =>
    Array.from(source.matchAll(pattern), () => path));
  expect(occurrences.sort()).toEqual(Object.keys(allowed).sort());
});

it("scans the application sources", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
});

// The kit's dialog limits its own height and scrolls its body between the heading and the footer (`.dialog-content`, `.dialog-body`).
// A height limit or a scroll on `DialogContent` puts a second scroll container around that.
function scrollingDialogs(path: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === "DialogContent") {
      const classes = node.attributes.properties.filter(ts.isJsxAttribute).find(attribute => attribute.name.getText() === "className")?.initializer?.getText() ?? "";
      const own = /(?<![\w-])(?:[\w-]+:)?!?(?:overflow(?:-y)?-(?:auto|scroll)|max-h-[^\s"'`}]+)/.exec(classes);
      if (own) found.push(`${path.slice(3)}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1} ${own[0]}`);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("leaves the height and the scrolling of every dialog to the kit", () => {
  const pages = Object.entries(sources).filter(([path]) => path.endsWith(".tsx"));
  expect(pages.flatMap(([path, source]) => scrollingDialogs(path, source))).toEqual([]);
});

it.each([
  'const a = <DialogContent className="max-h-[90vh] overflow-y-auto">x</DialogContent>;',
  'const a = <DialogContent className="sm:overflow-auto">x</DialogContent>;',
  "const a = <DialogContent className={`today max-h-96 ${wide}`}>x</DialogContent>;",
])("finds a dialog that scrolls itself: %s", source => {
  expect(scrollingDialogs("../pages/x.tsx", source)).toHaveLength(1);
});

it("accepts a dialog of the kit and a scroller inside it", () => {
  expect(scrollingDialogs("../pages/x.tsx", 'const a = <DialogContent className="max-w-3xl transition-none"><div className="max-h-64 overflow-auto">x</div></DialogContent>;')).toEqual([]);
});
