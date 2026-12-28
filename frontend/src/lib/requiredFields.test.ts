import ts from "typescript";
import { expect, it } from "vitest";

// A missing required choice is refused at its field, in German (`installValidation`, `Select`, `DateField`). That needs two things: the
// control says `required`, and it stands in a `<form>`, because only a submit asks its controls. A page that returns without a word from
// its click handler instead has a dead button (DESIGN.md "Choices, disclosures and field feedback", „Abrufen“ on /mietkonto and „Hochladen“ on /belege).
const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], { query: "?raw", import: "default", eager: true });

/** A field outside a form whose button stays disabled until the field is filled: `file | caption`. */
const disabledUntilFilled = new Set([
  "components/MasterImport.tsx | Begründung der Freigabe *",
  "pages/LettersPage.tsx | Stichtag *",
]);

type Files = Record<string, string>;
const parse = (file: string, text: string) => ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
type Tag = ts.JsxOpeningElement | ts.JsxSelfClosingElement;
const isTag = (node: ts.Node): node is Tag => ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node);
const attribute = (tag: Tag, name: string) => tag.attributes.properties.filter(ts.isJsxAttribute).find(item => item.name.getText() === name);
const walk = (node: ts.Node, visit: (node: ts.Node) => void) => { visit(node); ts.forEachChild(node, child => walk(child, visit)); };
const line = (node: ts.Node) => node.getSourceFile().getLineAndCharacterOfPosition(node.getStart()).line + 1;

function insideForm(node: ts.Node) {
  for (let up = node.parent; up; up = up.parent) if (ts.isJsxElement(up) && up.openingElement.tagName.getText() === "form") return true;
  return false;
}

/** The function component around a node: the outermost function whose name starts with a capital letter. */
function component(node: ts.Node) {
  let name = "";
  for (let up = node.parent; up; up = up.parent) {
    if (ts.isFunctionDeclaration(up) && up.name && /^[A-Z]/.test(up.name.text)) name = up.name.text;
    if (ts.isVariableDeclaration(up) && ts.isIdentifier(up.name) && /^[A-Z]/.test(up.name.text)) name = up.name.text;
  }
  return name;
}

function caption(tag: Tag) {
  const own = attribute(tag, "aria-label") ?? attribute(tag, "caption") ?? attribute(tag, "label");
  if (own?.initializer && ts.isStringLiteral(own.initializer)) return own.initializer.text;
  for (let up: ts.Node = tag.parent; up; up = up.parent) {
    if (ts.isJsxElement(up) && up.openingElement.tagName.getText() === "label") {
      let text = "";
      walk(up, node => { if (!text && ts.isJsxText(node) && node.text.trim()) text = node.text.trim(); });
      return text;
    }
  }
  return tag.tagName.getText();
}

/** Required controls that no form asks: neither their own file nor every place that renders their component puts them into one. */
function requiredOutsideForm(files: Files) {
  const trees = Object.entries(files).map(([file, text]) => parse(file.replace("../", ""), text));
  const uses = new Map<string, ts.Node[]>();
  for (const tree of trees) walk(tree, node => {
    if (isTag(node)) uses.set(node.tagName.getText(), [...uses.get(node.tagName.getText()) ?? [], node]);
  });
  function asked(node: ts.Node, seen: string[] = []): boolean {
    if (insideForm(node)) return true;
    const name = component(node);
    const places = uses.get(name) ?? [];
    return places.length > 0 && !seen.includes(name) && places.every(place => asked(place, [...seen, name]));
  }
  const found: string[] = [];
  for (const tree of trees) walk(tree, node => {
    if (!isTag(node)) return;
    const required = attribute(node, "required");
    // `required={required}` hands the caller's word on: the caller is the place that counts.
    if (!required || (required.initializer && /^\{(props\.)?required\}$/.test(required.initializer.getText()))) return;
    if (!asked(node)) found.push(`${tree.fileName} | ${caption(node)}`);
  });
  return found;
}

/** Buttons and forms whose handler returns without a word when a field is empty. */
function silentReturns(files: Files) {
  const found: string[] = [];
  for (const [file, text] of Object.entries(files)) {
    const tree = parse(file.replace("../", ""), text);
    const functions = new Map<string, ts.Node>();
    const constants = new Map<string, string>();
    const fields = new Set<string>();
    const required = new Set<string>();
    const handlers: { tag: Tag; handler: ts.Node; disabled: string }[] = [];
    walk(tree, node => {
      if (ts.isFunctionDeclaration(node) && node.name) functions.set(node.name.text, node);
      if (ts.isVariableDeclaration(node) && node.initializer && ts.isIdentifier(node.name)) {
        let value: ts.Expression = node.initializer;
        if (ts.isCallExpression(value) && value.arguments[0] && /useCallback$|useEffectEvent$/.test(value.expression.getText())) value = value.arguments[0];
        if (ts.isArrowFunction(value) || ts.isFunctionExpression(value)) functions.set(node.name.text, value);
        // Two components of a file may each have a `valid`.
        else constants.set(node.name.text, `${constants.get(node.name.text) ?? ""} ${value.getText()}`);
      }
      if (!isTag(node)) return;
      const name = node.tagName.getText();
      const value = attribute(node, "value")?.initializer;
      if (value && ts.isJsxExpression(value) && value.expression && name !== "option") {
        fields.add(value.expression.getText());
        if (attribute(node, "required")) required.add(value.expression.getText());
      }
      const picked = attribute(node, "ref")?.initializer;
      if (picked && ts.isJsxExpression(picked) && picked.expression && attribute(node, "required")) required.add(`${picked.expression.getText()}.files`);
      const handler = attribute(node, name === "form" ? "onSubmit" : "onClick")?.initializer;
      if (!handler || !["button", "Button", "form"].includes(name)) return;
      let disabled = attribute(node, "disabled")?.getText() ?? "";
      // The submit button of a form states what the form waits for, and `{x && <button …>}` shows it only with an `x`.
      if (name === "form") walk(node.parent, child => {
        if (isTag(child) && /^button$/i.test(child.tagName.getText()) && !/["']button["']/.test(attribute(child, "type")?.getText() ?? "")) disabled += ` ${attribute(child, "disabled")?.getText() ?? ""}`;
      });
      for (let up: ts.Node = node; up.parent; up = up.parent) {
        if (ts.isBinaryExpression(up.parent) && up.parent.right === up && up.parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) disabled += ` ${up.parent.left.getText()}`;
      }
      handlers.push({ tag: node, handler, disabled });
    });
    const mentions = (source: string, name: string) => new RegExp(`(?<![\\w.])${name.replace(/[.$?[\]()]/g, "\\$&")}(?![\\w])`).test(source);
    // What a condition reads, with the constants it names spelled out.
    function spelled(source: string, seen: string[] = []): string {
      return source + [...constants].filter(([name]) => !seen.includes(name) && mentions(source, name))
        .map(([name, value]) => " " + spelled(value, [...seen, name])).join("");
    }
    for (const { tag, handler, disabled } of handlers) {
      const waits = spelled(disabled);
      const bodies: ts.Node[] = [];
      walk(handler, node => {
        if (ts.isArrowFunction(node)) bodies.push(node.body);
        const named = ts.isIdentifier(node) ? functions.get(node.text) as ts.FunctionLikeDeclaration | undefined : undefined;
        if (named?.body) bodies.push(named.body);
      });
      // The first steps of the handler. A check inside a branch belongs to a command that is sent again unchanged.
      for (const node of bodies.flatMap(body => ts.isBlock(body) ? [...body.statements] : [])) {
        if (!ts.isIfStatement(node)) continue;
        const then = ts.isBlock(node.thenStatement) && node.thenStatement.statements.length === 1 ? node.thenStatement.statements[0] : node.thenStatement;
        if (!ts.isReturnStatement(then) || then.expression) continue;
        // `!x` for a field `x`, or a file that was not picked. A comparison asks what the choice is, not whether there is one.
        walk(node.expression, part => {
          if (!ts.isPrefixUnaryExpression(part) || part.operator !== ts.SyntaxKind.ExclamationToken) return;
          const read = part.operand.getText().replace(/\.trim\(\)$/, "");
          const file = ts.isIdentifier(part.operand) ? /([\w$]+)\.current\??\.files/.exec(constants.get(read) ?? "")?.[1] : undefined;
          if (!file && !fields.has(read)) return;
          if (file ? required.has(`${file}.files`) : required.has(read) || mentions(waits, read)) return;
          found.push(`${tree.fileName}:${line(tag)} ${read}`);
        });
      }
    }
  }
  return [...new Set(found)];
}

it("puts every required field into the form that asks it", () => {
  const found = requiredOutsideForm(sources);
  expect(found.filter(item => !disabledUntilFilled.has(item))).toEqual([]);
  expect([...disabledUntilFilled].filter(item => !found.includes(item)), "stale exceptions").toEqual([]);
});

it("refuses a missing field in words instead of returning silently", () => {
  expect(silentReturns(sources)).toEqual([]);
});

it("finds a required field that no form asks", () => {
  expect(requiredOutsideForm({ "a.tsx": '<div><label>Mietvertrag *<Select required value={a} /></label><button onClick={go}>Abrufen</button></div>' })).toEqual(["a.tsx | Mietvertrag *"]);
  expect(requiredOutsideForm({ "a.tsx": '<form onSubmit={go}><label>Mietvertrag *<Select required value={a} /></label></form>' })).toEqual([]);
  // A component whose every use stands in a form, and one with a use outside.
  const field = 'export function Period() { return <label>Von *<DateField required /></label>; }';
  expect(requiredOutsideForm({ "p.tsx": field, "a.tsx": "function A() { return <form><Period /></form>; }" })).toEqual([]);
  expect(requiredOutsideForm({ "p.tsx": field, "a.tsx": "function A() { return <form><Period /></form>; }", "b.tsx": "function B() { return <div><Period /></div>; }" })).toEqual(["p.tsx | Von *"]);
  expect(requiredOutsideForm({ "p.tsx": "function Pick({ required }) { return <Select required={required} />; }" })).toEqual([]);
});

it("finds a button that does nothing while a field is empty", () => {
  const page = (field: string, button: string, condition = "!lease") =>
    ({ "a.tsx": `function A() { async function go() { if (${condition}) return; load(); } return <div>${field}<button onClick={go}${button}>Abrufen</button></div>; }` });
  expect(silentReturns(page("<Select value={lease} />", ""))).toEqual(["a.tsx:1 lease"]);
  expect(silentReturns(page("<Select value={lease} />", "", 'view === "lease" && !lease'))).toEqual(["a.tsx:1 lease"]);
  expect(silentReturns(page("<Select value={form.lease} />", "", "busy || !form.lease.trim()"))).toEqual(["a.tsx:1 form.lease"]);
  expect(silentReturns(page("<Select value={lease} />", " disabled={!lease}"))).toEqual([]);
  expect(silentReturns(page("<Select required value={lease} />", ""))).toEqual([]);
  expect(silentReturns(page("<Select value={other} />", ""))).toEqual([]);
  expect(silentReturns({ "a.tsx": "function A() { function go() { if (!plan) return; print(plan); } return <div><Select value={plan} />{plan && <button onClick={go}>Drucken</button>}</div>; }" })).toEqual([]);
  expect(silentReturns({ "a.tsx": "function A() { function go(event) { event.preventDefault(); if (!plan) return; } return <form onSubmit={go}><Select value={plan} /><button disabled={!plan}>Los</button></form>; }" })).toEqual([]);
  expect(silentReturns({ "a.tsx": "function A() { function go(event) { event.preventDefault(); if (!plan) return; } return <form onSubmit={go}><Select value={plan} /><button>Los</button></form>; }" })).toEqual(["a.tsx:1 plan"]);
  const upload = (attributes: string) => ({ "a.tsx": `function A() { const picker = useRef(null); function go() { const file = picker.current?.files?.[0]; if (!file) return; send(file); } return <form onSubmit={go}><FileField ref={picker}${attributes} /></form>; }` });
  expect(silentReturns(upload(""))).toEqual(["a.tsx:1 file"]);
  expect(silentReturns(upload(" required"))).toEqual([]);
});
