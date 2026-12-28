import ts from "typescript";
import { expect, it } from "vitest";
import main from "../main.tsx?raw";

// A press on a button of a long form can be refused far outside the view. `ui/refusal-view.ts` brings the refusal into view after every
// submit and every press, and it finds it by `role="alert"` (a `Notice tone="error"` carries it). A red text without the role would
// stay where it is, unread (DESIGN.md "Choices, disclosures and field feedback").
const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], { query: "?raw", import: "default", eager: true });

/** Red texts without the role, each with its reason: no refusal of a press, or one whose alert stands elsewhere on the page. */
const plain = {
  "../components/CommercialPreallocationInputs.tsx | error.message": "the text at the field: the page's error notice states it for the same press",
  "../pages/BankTransactionsPage.tsx | Bankkonto fehlt.": "the whole page: the address names no account",
  "../pages/InvoiceDocumentDetailPage.tsx | card.hint": "the hint of a card, whose role the same table sets",
};

function silentTexts(files: Record<string, string>): string[] {
  const found: string[] = [];
  for (const [path, text] of Object.entries(files)) {
    const file = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const visit = (node: ts.Node) => {
      if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
        const attributes = node.attributes.properties.filter(ts.isJsxAttribute);
        const value = (name: string) => attributes.find(item => item.name.getText(file) === name)?.initializer?.getText(file);
        if (/\berror-text\b/.test(value("className") ?? "") && value("role") !== '"alert"') {
          const content = ts.isJsxOpeningElement(node) ? node.parent.children.map(child => child.getText(file)).join("").trim() : "";
          found.push(`${path} | ${content.replace(/^\{?([\w.]+)[^]*$/, (all, name) => name.includes(".") ? name.split(".").slice(0, 2).join(".") : all)}`);
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(file);
  }
  return found;
}

it("announces every refusal, so the press that caused it brings it into view", () => {
  expect(silentTexts(sources).sort()).toEqual(Object.keys(plain).sort());
  expect(main).toMatch(/^installRefusalView\(\);$/m);
});

it("finds a red text without the role", () => {
  expect(silentTexts({ "a.tsx": 'const a = <p className="error-text">Betrag fehlt.</p>;' })).toEqual(["a.tsx | Betrag fehlt."]);
  expect(silentTexts({ "a.tsx": 'const a = <p role="alert" className="error-text block">Betrag fehlt.</p>;' })).toEqual([]);
});
