import postcss from "postcss";
import { expect, it } from "vitest";
import css from "./table.css?raw";

// The `wide` table repeats the stacked rules for 900-1023 px; plain CSS has no way to share them.
function stackedDeclarations(query: RegExp, root: string) {
  const found: string[] = [];
  postcss.parse(css).walkAtRules("media", media => {
    if (!query.test(media.params)) return;
    media.walkRules(rule => {
      if (rule.selector.includes(root)) found.push(rule.nodes.map(node => node.toString()).join(";"));
    });
  });
  return found;
}

it("keeps the stacked rules of a wide table equal to those of every table", () => {
  const narrow = stackedDeclarations(/^\(max-width: 899\.98px\)$/, ".table-wrap");
  const wide = stackedDeclarations(/^\(min-width: 900px\) and \(max-width: 1023\.98px\)$/, ".table-wrap--wide");
  expect(narrow.length).toBeGreaterThan(8);
  expect(wide).toEqual(narrow);
});
