import ts from "typescript";
import { expect, it } from "vitest";

const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});

it("keeps file selection, suggestions and choice sizing in shared controls", () => {
  const violations: string[] = [];
  for (const [path, text] of Object.entries(sources)) {
    if (!/datalist|checkbox|radio|file/i.test(text)) continue;
    const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true);
    function visit(node: ts.Node) {
      if (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) {
        const props = new Map(node.attributes.properties.filter(ts.isJsxAttribute)
          .map(attr => [attr.name.getText(source), attr.initializer?.getText(source) ?? ""]));
        const type = props.get("type")?.replace(/[{}"'\x60\s]/g, "");
        const choice = type === "checkbox" || type === "radio";
        let ancestor: ts.Node | undefined = node.parent;
        while (ancestor && !(ts.isJsxElement(ancestor) && ancestor.openingElement.tagName.getText(source) === "label")) {
          ancestor = ancestor.parent;
        }
        const sized = /(?:^|[\s"'\x60:])!?(?:(?:min-|max-)?[wh]-|size-|shrink-|m[trblxy]?-)/.test(props.get("className") ?? "")
          || /width|height|size|margin|flexShrink/i.test(props.get("style") ?? "")
          || props.has("width") || props.has("height");
        if (node.tagName.getText(source) === "datalist" || (choice && (sized || !ancestor))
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
