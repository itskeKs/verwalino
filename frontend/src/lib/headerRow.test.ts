import postcss from "postcss";
import { expect, it } from "vitest";
import css from "../index.css?raw";
import { headerRow } from "./utils";

// One rule for every header row: the actions of the row, a group of them or its one button, fill it below 900 px (DESIGN.md
// "Form rhythm"). Without it they only grow to their content, so they are narrower than the cards below.
it("makes the actions of a header row fill the row below 900 px", () => {
  expect(headerRow.split(" ")).toContain("header-row");
  const found: string[] = [];
  postcss.parse(css).walkAtRules("media", media => {
    if (media.params !== "(max-width: 899.98px)") return;
    media.walkRules(rule => {
      if (rule.selector === ".header-row > :is(.actions, .btn, button:not([class]))") found.push(rule.nodes.map(node => node.toString()).join(";"));
    });
  });
  expect(found).toEqual(["width: 100%"]);
});
