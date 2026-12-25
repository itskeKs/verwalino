import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"],
  { eager: true, import: "default", query: "?raw" });

// Below 900 px `ui/table.css` stacks a row and prints the heading as the label of each cell. A style or
// a text utility class on the cell itself changes the value but not the generated label, so the two
// differ in size or alignment. Formatting belongs on an element inside the cell. `account-cell` is the one exception
// besides `numeric`: from 1024 px it trims the side padding of the account list (`pages/BankAccountsPage.css`), where
// the rows are not stacked and print no label.
const cellClasses = new Set(["numeric", "account-cell"]);

function offences(file: string, source: string) {
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  let tables = 0;
  function visit(node: ts.Node, inside: boolean) {
    const tag = ts.isJsxElement(node) ? node.openingElement : ts.isJsxSelfClosingElement(node) ? node : null;
    const name = tag?.tagName.getText();
    if (name === "DataTable") tables++;
    if (tag && inside && (name === "td" || name === "th")) {
      for (const attribute of tag.attributes.properties) {
        const where = `${file}:${tree.getLineAndCharacterOfPosition(attribute.getStart()).line + 1}`;
        const label = ts.isJsxAttribute(attribute) ? attribute.name.getText() : "spread";
        if (label === "style" || label === "spread") found.push(`${where} ${name} ${label}`);
        if (label !== "className") continue;
        const value = ts.isJsxAttribute(attribute) ? attribute.initializer : undefined;
        const literal = value && ts.isStringLiteral(value) ? value : undefined;
        if (!literal || literal.text.split(/\s+/).some(token => token && !cellClasses.has(token)))
          found.push(`${where} ${name} className ${value?.getText() ?? ""}`);
      }
    }
    ts.forEachChild(node, child => visit(child, inside || name === "DataTable"));
  }
  visit(tree, false);
  return { found, tables };
}

it("keeps style attributes and text utility classes off the cells of a DataTable", () => {
  const found: string[] = [];
  let tables = 0;
  for (const [path, source] of Object.entries(sources)) {
    const result = offences(path.slice(3), source);
    found.push(...result.found);
    tables += result.tables;
  }
  expect(tables).toBeGreaterThanOrEqual(7);
  expect(found).toEqual([]);
});

it.each([
  ['<DataTable><tbody><tr><td style={{ fontSize: "14px" }}>x</td></tr></tbody></DataTable>', 1],
  ['<DataTable><tbody>{rows.map(r => <tr><th style={{ width: 4 }}>x</th></tr>)}</tbody></DataTable>', 1],
  ['<DataTable><tbody><tr><td className="numeric text-xs">x</td></tr></tbody></DataTable>', 1],
  ['<DataTable><tbody><tr><td className="account-cell numeric">x</td></tr></tbody></DataTable>', 0],
  ['<DataTable><tbody><tr><td className="account-cell text-xs">x</td></tr></tbody></DataTable>', 1],
  ['<DataTable><tbody><tr><td className={cls}>x</td></tr></tbody></DataTable>', 1],
  ['<DataTable><tbody><tr><td {...rest}>x</td></tr></tbody></DataTable>', 1],
  ['<DataTable><tbody><tr><td className="numeric"><span style={{ fontSize: 14 }}>x</span></td></tr></tbody></DataTable>', 0],
  ['<table><tbody><tr><td style={{ fontSize: 14 }}>x</td></tr></tbody></table>', 0],
])("flags a cell with %s", (source, count) => {
  expect(offences("probe.tsx", source).found).toHaveLength(count);
});
