import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});

// Size, margin and shrink utilities on a choice: the shared rule owns its 20px box.
const choiceSizing = /(?:^|[\s"'\x60:])!?(?:(?:min-|max-)?[wh]-|size-|(?:flex-)?shrink-|m[trblxy]?-)/;

it("recognises every sizing utility a choice must not carry", () => {
  for (const sized of ["h-4 w-4", "size-5", "shrink-0", "flex-shrink-0", "md:flex-shrink-0", "!min-w-0", "mt-1", "x mx-2"]) {
    expect(choiceSizing.test(sized), sized).toBe(true);
  }
  for (const plain of ["", "choice-cell", "sr-only", "accent-primary", "overflow-hidden"]) {
    expect(choiceSizing.test(plain), plain).toBe(false);
  }
});

it("keeps file selection, suggestions and choice sizing in shared controls", () => {
  const violations: string[] = [];
  for (const [path, text] of Object.entries(sources)) {
    if (!/datalist|checkbox|radio|file/i.test(text)) continue;
    const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true);
    const attrs = (element: ts.JsxElement | ts.JsxSelfClosingElement | ts.JsxOpeningElement) => new Map(
      (ts.isJsxElement(element) ? element.openingElement : element).attributes.properties.filter(ts.isJsxAttribute)
        .map(attr => [attr.name.getText(source), attr.initializer?.getText(source) ?? ""]));
    function visit(node: ts.Node) {
      if (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) {
        const props = attrs(node);
        const type = props.get("type")?.replace(/[{}"'\x60\s]/g, "");
        const choice = type === "checkbox" || type === "radio";
        const tag = (element: ts.Node) => ts.isJsxElement(element) ? element.openingElement.tagName.getText(source) : "";
        let ancestor: ts.Node | undefined = node.parent;
        while (ancestor && tag(ancestor) !== "label") ancestor = ancestor.parent;
        // A choice in a table cell fills the whole cell through `.choice-cell`, so hover,
        // pressed and focus cover the cell padding too: the label is the cell's only content.
        let cell: ts.Node | undefined = ancestor;
        while (cell && !/^t[dh]$/.test(tag(cell))) cell = cell.parent;
        const unfilled = choice && cell && !(ancestor && ancestor.parent === cell
          && /(?:^|[\s"'\x60])choice-cell(?:$|[\s"'\x60])/.test(attrs(ancestor as ts.JsxElement).get("className") ?? "")
          && (cell as ts.JsxElement).children.filter(child => !ts.isJsxText(child) || child.text.trim()).length === 1);
        const sized = choiceSizing.test(props.get("className") ?? "")
          || /width|height|size|margin|flexShrink/i.test(props.get("style") ?? "")
          || props.has("width") || props.has("height");
        // The shared choice label owns display, gap and spacing: a `style` on it is a local copy.
        const styled = choice && ancestor && attrs(ancestor as ts.JsxElement).has("style");
        if (node.tagName.getText(source) === "datalist" || (choice && (sized || !ancestor)) || unfilled || styled
          || (type === "file" && path !== "../components/ui/file-field.tsx")) {
          violations.push(path + ":" + (source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1));
        }
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
  }
  expect(violations).toEqual([]);
});
