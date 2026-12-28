import ts from "typescript";
import { expect, it } from "vitest";

// The files of the settings, access and sign-in group (#1519): in these a further page that does not arrive is refused at its button
// and every refused action comes into view.
const files = [
  "pages/SettingsPage", "pages/OrganizationAiSettingsSection", "pages/LegalAssentsSection", "components/OrganizationDataCard",
  "components/OrganizationDeletion", "components/OrganizationDeletionBanner", "components/ImportCapacityNotice", "components/RuntimeBudgetPanel",
  "components/PasswordRecoveryCard", "pages/UsersPage", "pages/PermissionsPage", "pages/AccountingScopesPage", "pages/AccessPreparationPage",
  "pages/SourceAdmissionReviewsPage", "pages/MandateQuarantinePage", "pages/DunningQuarantinePage", "components/ScopeControl",
  "components/AccessDispositionPanel", "components/AccessCoveragePanel", "components/AccessGrantProposalPanel", "components/ScopePaymentReconciliation",
  "pages/PersonDataDomainsPage", "pages/PropertyDataDomainsPage", "pages/SourceClassificationsPage", "pages/VisualDisclosuresPage",
  "components/SourceSecurityPanel", "components/SourceSecurityNotice", "components/VisualDisclosureList", "pages/LoginPage", "pages/SignupPage",
  "pages/SetupPage", "pages/PasswordResetRequestPage", "pages/PasswordResetPage", "pages/InvitationAcceptPage", "pages/SecondFactorEnrolmentPage",
  "components/SecondFactorEnrolment", "components/PublicAuthLayout", "components/Topbar",
];
// Every page and component, so that a new one is covered without an edit of this file.
const sources = import.meta.glob<string>(["../{pages,components}/**/*.tsx", "!../**/*.test.tsx"], { eager: true, import: "default", query: "?raw" });

// A classless `<button>` takes the outline look only by an element rule; a button is a kit `Button` or carries its class
// (`btn`, `link-button`), so the look is named where it is used.
function classlessButtons(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === "button") {
      const named = node.attributes.properties.some(attribute => ts.isJsxSpreadAttribute(attribute)
        || ["className", "class"].includes(attribute.name.getText()));
      if (!named) found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("keeps every button a kit button or one that names its class", () => {
  expect(Object.keys(sources).length).toBeGreaterThan(100);
  expect(Object.entries(sources).flatMap(([path, source]) => classlessButtons(path.slice(3), source))).toEqual([]);
});

it("finds a classless button, also in a multi-line tag", () => {
  expect(classlessButtons("x.tsx", "const a = <div>\n  <button\n    type=\"button\"\n    onClick={() => 1}>x</button></div>;")).toEqual(["x.tsx:2"]);
  expect(classlessButtons("x.tsx", "const a = <button className=\"btn\" onClick={() => 1}>x</button>;")).toEqual([]);
});

// Below 900 px a `.btn` fills its row in `.actions` (also `.form-actions`, `.property-actions`). Straight in a card, a form or a
// fieldset it keeps the width of its label and stands apart from the buttons of the other cards, also when a `<p>`, a `<section>`
// or a plain `<div>` stands between. One that fills the row itself passes, and so do the button of a header row and the one of a
// search row (`.list-search`), which stands beside its field.
const groups = "actions|form-actions|property-actions|list-search|header-row|headerRow";
const cardTags = ["form", "fieldset", "Card", "CardContent"];
// Elements that only group content: a button inside them still stands straight in the card around them.
const wrappers = ["p", "section", "div"];

const classes = (element: ts.JsxOpeningLikeElement) => element.attributes.properties.filter(ts.isJsxAttribute)
  .find(attribute => attribute.name.getText() === "className")?.initializer?.getText() ?? "";
const names = (text: string, pattern: string) => new RegExp(`(?<![\\w-])(?:${pattern})(?![\\w-])`).test(text);

/** The kit and classed buttons of a file, and the uses of `components` that render a button without a group of their own. */
function buttons(tree: ts.SourceFile, components: ReadonlySet<string>) {
  const found: ts.Node[] = [];
  (function visit(node: ts.Node) {
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      const element = ts.isJsxElement(node) ? node.openingElement : node;
      const tag = element.tagName.getText();
      const own = classes(element);
      const button = tag === "Button" || (["button", "a", "Link"].includes(tag) && names(own, "btn")) || components.has(tag);
      if (button && !names(own, "w-full")) found.push(node);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

/** The elements around a button, the nearest first, through conditions, fragments and lists. A button handed over as a prop
 *  stands where that component puts it; only `ListState` is known to set its `action` straight into the element around it. */
function holders(button: ts.Node) {
  const found: ts.JsxElement[] = [];
  const handedOver = (at: ts.Node) => ts.isJsxAttribute(at) && at.parent.parent.tagName.getText() !== "ListState";
  for (let at = button.parent; at && !handedOver(at); at = at.parent) if (ts.isJsxElement(at)) found.push(at);
  return found;
}

const parse = (file: string, source: string) => ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);

function looseButtons(file: string, source: string, components: ReadonlySet<string> = new Set()) {
  const tree = parse(file, source);
  return buttons(tree, components).filter(button => {
    for (const holder of holders(button)) {
      const tag = holder.openingElement.tagName.getText();
      const around = classes(holder.openingElement);
      if (names(around, groups)) return false;
      if (cardTags.includes(tag) || names(around, "card")) return true;
      if (!wrappers.includes(tag)) return false;
    }
    return false;
  }).map(button => `${file}:${tree.getLineAndCharacterOfPosition(button.getStart()).line + 1}`);
}

/** The components whose button stands in no element of their own: each use of one is a button (`MasterDataEditor`). */
function buttonComponents(files: string[]) {
  const found = new Set<string>();
  const trees = files.map((source, index) => parse(`${index}.tsx`, source));
  const componentName = (node: ts.Node): string | undefined => {
    for (let at = node.parent; at; at = at.parent) {
      if (ts.isJsxElement(at) || ts.isJsxAttribute(at)) return undefined;
      if (ts.isFunctionDeclaration(at)) return at.name?.text;
    }
    return undefined;
  };
  // Until nothing is added: a component may only hand on the button of another one.
  for (let size = -1; size !== found.size;) {
    size = found.size;
    for (const tree of trees) {
      for (const button of buttons(tree, found)) {
        const name = componentName(button);
        if (name && /^[A-Z]/.test(name)) found.add(name);
      }
    }
  }
  return found;
}

it("keeps every button of a card, a form or a fieldset in an action group", () => {
  const components = buttonComponents(Object.values(sources));
  expect(components).toContain("MasterDataEditor");
  expect(Object.entries(sources).flatMap(([path, source]) => looseButtons(path.slice(3), source, components))).toEqual([]);
});

it.each([
  "const a = <form><button className=\"btn btn--primary\">Speichern</button></form>;",
  "const a = <fieldset className=\"grid gap-4\">{ready && <button className=\"btn\">Prüfen</button>}</fieldset>;",
  "const a = <section className=\"card grid gap-4\"><><Link className=\"btn\" to=\"/x\">Öffnen</Link></></section>;",
  "const a = <Card><Button>Anlegen</Button></Card>;",
  "const a = <section className=\"card\"><ListState empty=\"Leer\" action={<button className=\"btn\">Neu</button>} /></section>;",
  "const a = <div className={`card ${x}`}>{rows.map(row => <button key={row} className=\"btn\">x</button>)}</div>;",
  "const a = <section className=\"card\"><p><a className=\"btn\" href=\"/x\">Herunterladen</a></p></section>;",
  "const a = <section className=\"card\">{ready && <section className=\"grid gap-4\"><><button className=\"btn\">Importieren</button></></section>}</section>;",
  "const a = <section className=\"card\">{open && <div className=\"grid gap-4\"><button className=\"btn\">Prüfen</button></div>}</section>;",
  "const a = <Card><CardContent><div><p><Button>Anlegen</Button></p></div></CardContent></Card>;",
])("finds a loose button: %s", source => {
  expect(looseButtons("x.tsx", source)).toEqual(["x.tsx:1"]);
});

it.each([
  "const a = <form><div className=\"actions\"><button className=\"btn\">Speichern</button></div></form>;",
  "const a = <article className=\"card\"><ItemActions review={<Link className=\"btn\" to=\"/x\">Ansehen</Link>} /></article>;",
  "const a = <form><Button className=\"w-full\">Anmelden</Button></form>;",
  "const a = <fieldset className=\"actions\"><button className=\"btn\">Speichern</button></fieldset>;",
  "const a = <form><button className=\"link-button\">Entfernen</button></form>;",
  "const a = <div className=\"header-row\"><button className=\"btn\">Neu</button></div>;",
  "const a = <section className=\"card\"><div className={headerRow}><button className=\"btn\">Neu</button></div></section>;",
  "const a = <form className=\"list-search\"><button className=\"btn\" type=\"submit\">Suchen</button></form>;",
  "const a = <section className=\"card\"><table><tbody><tr><td><button className=\"btn\">Bearbeiten</button></td></tr></tbody></table></section>;",
  "const a = <section><div><button className=\"btn\">Neu</button></div></section>;",
])("accepts it: %s", source => {
  expect(looseButtons("x.tsx", source)).toEqual([]);
});

it("counts a use of a component that renders a bare button as a button", () => {
  const editor = "export function Editor() { return <><button className=\"btn btn--small\">Bearbeiten</button><Dialog /></>; }";
  const hand = "function Delete() { return allowed ? <Editor /> : null; }";
  const own = "function Grouped() { return <div className=\"actions\"><button className=\"btn\">x</button></div>; }";
  const components = buttonComponents([editor, hand, own]);
  expect([...components].sort()).toEqual(["Delete", "Editor"]);
  expect(looseButtons("x.tsx", "const a = <Card><Delete /></Card>;", components)).toEqual(["x.tsx:1"]);
  expect(looseButtons("x.tsx", "const a = <Card><div className=\"actions\"><Editor /></div></Card>;", components)).toEqual([]);
});

// „Weitere laden“ stands below its list: a further page that does not arrive is refused there, so each use hands in the failure.
function silentMoreResults(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if (ts.isJsxSelfClosingElement(node) && node.tagName.getText() === "MoreResults"
      && !node.attributes.properties.some(attribute => !ts.isJsxSpreadAttribute(attribute) && attribute.name.getText() === "error")) {
      found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("refuses a failed further page at its button in every list of the group", () => {
  expect(files.filter(file => sources[`../${file}.tsx`] === undefined)).toEqual([]);
  expect(files.flatMap(file => silentMoreResults(file, sources[`../${file}.tsx`]))).toEqual([]);
});

it("finds a further page whose failure is not handed in", () => {
  expect(silentMoreResults("x.tsx", "const a = <MoreResults available loading={false} onMore={f} />;")).toEqual(["x.tsx:1"]);
  expect(silentMoreResults("x.tsx", "const a = <MoreResults available loading={false} onMore={f} error={e} />;")).toEqual([]);
});

// An error notice appears where an action was refused, so it comes into view (`inView`, or `autoFocus` on the public pages).
// The others report a list or card that failed to load and stand in place of its content; their number per file is fixed here,
// so a new notice has to pick one of the two.
const failedLoads: Record<string, number> = {
  "pages/SettingsPage": 1, "components/OrganizationDataCard": 1, "pages/AccountingScopesPage": 1, "pages/SourceAdmissionReviewsPage": 1,
  "components/ScopePaymentReconciliation": 1, "pages/PersonDataDomainsPage": 1, "pages/PropertyDataDomainsPage": 1,
  "pages/SourceClassificationsPage": 1, "components/SourceSecurityNotice": 1, "pages/SetupPage": 1,
};

function unseenRefusals(file: string, source: string) {
  const found: string[] = [];
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  (function visit(node: ts.Node) {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === "Notice") {
      const attributes = node.attributes.properties.filter(ts.isJsxAttribute);
      const names = attributes.map(attribute => attribute.name.getText());
      const tone = attributes.find(attribute => attribute.name.getText() === "tone")?.initializer?.getText() ?? "";
      if (/["']error["']/.test(tone) && !names.includes("inView") && !names.includes("autoFocus")) {
        found.push(`${file}:${tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
      }
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

it("brings every refused action of the group into view", () => {
  const counted = Object.fromEntries(files.map(file => [file, unseenRefusals(file, sources[`../${file}.tsx`]).length]).filter(([, count]) => count));
  expect(counted).toEqual(failedLoads);
});

it("finds an error notice that stays where it is", () => {
  expect(unseenRefusals("x.tsx", 'const a = <Notice tone="error">{e}</Notice>;')).toEqual(["x.tsx:1"]);
  expect(unseenRefusals("x.tsx", 'const a = <><Notice tone="error" inView>{e}</Notice><Notice tone="info">{i}</Notice></>;')).toEqual([]);
});
