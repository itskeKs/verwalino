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
// fieldset it keeps the width of its label and stands apart from the buttons of the other cards, also when a `<p>`, a list or a
// plain `<div>` stands between, and also when another component, a helper function or a variable renders it. One that fills the
// row itself passes, and so do the button of a header row and the one of a search row (`.list-search`), which stands beside its
// field.
const groups = "actions|form-actions|property-actions|list-search|header-row|headerRow";
const cardTags = ["form", "fieldset", "Card", "CardContent"];
// Elements that only group content: a button inside them still stands straight in the card around them.
const wrappers = ["p", "section", "div", "span", "article", "header", "footer", "aside", "nav", "main", "ul", "ol", "li", "dl", "dt", "dd",
  "label", "details", "h1", "h2", "h3", "h4", "h5", "h6", "Fragment", "React.Fragment"];
// A message is a box of its own: its button belongs to the text, not to the card around the message.
const boxes = "ui-notice";

const markup = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], { eager: true, import: "default", query: "?raw" });

const classes = (element: ts.JsxOpeningLikeElement) => element.attributes.properties.filter(ts.isJsxAttribute)
  .find(attribute => attribute.name.getText() === "className")?.initializer?.getText() ?? "";
const names = (text: string, pattern: string) => new RegExp(`(?<![\\w-])(?:${pattern})(?![\\w-])`).test(text);

const rendersMarkup = (node: ts.Node): boolean => ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node)
  || !!ts.forEachChild(node, child => rendersMarkup(child) || undefined);
/** The name under which the markup of `node` is rendered elsewhere: a function, or a variable that holds a function or markup. */
const unitName = (node: ts.Node) => ts.isFunctionDeclaration(node) ? node.name?.text
  : ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer && rendersMarkup(node.initializer) ? node.name.text
    : undefined;

/** Whether the expression `name` is rendered where it stands: a child of an element, the `action` of a `ListState`, or returned. */
function rendered(name: ts.Identifier) {
  let at: ts.Node = name;
  while (ts.isParenthesizedExpression(at.parent) || ts.isConditionalExpression(at.parent) && at.parent.condition !== at
    || ts.isBinaryExpression(at.parent) && at.parent.right === at) at = at.parent;
  if (ts.isReturnStatement(at.parent) || ts.isArrowFunction(at.parent) && at.parent.body === at) return true;
  if (!ts.isJsxExpression(at.parent)) return false;
  const holder = at.parent.parent;
  return ts.isJsxElement(holder) || ts.isJsxFragment(holder) || ts.isJsxAttribute(holder) && holder.parent.parent.tagName.getText() === "ListState";
}

interface Source { tree: ts.SourceFile; units: Set<string>; imports: Map<string, [path: string, name: string]>; byDefault?: string }

function parse(path: string, text: string): Source {
  const tree = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const source: Source = { tree, units: new Set(), imports: new Map() };
  (function visit(node: ts.Node) {
    const name = unitName(node);
    if (name) source.units.add(name);
    if (ts.isFunctionDeclaration(node) && node.modifiers?.some(modifier => modifier.kind === ts.SyntaxKind.DefaultKeyword)) source.byDefault = name;
    if (ts.isExportAssignment(node) && ts.isIdentifier(node.expression)) source.byDefault = node.expression.text;
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier) && node.moduleSpecifier.text.startsWith(".")) {
      const target = new URL(node.moduleSpecifier.text, `file:///${path}`).pathname.slice(1);
      const clause = node.importClause;
      if (clause?.name) source.imports.set(clause.name.text, [target, "default"]);
      if (clause?.namedBindings && ts.isNamedImports(clause.namedBindings)) {
        for (const item of clause.namedBindings.elements) source.imports.set(item.name.text, [target, (item.propertyName ?? item.name).text]);
      }
    }
    ts.forEachChild(node, visit);
  })(tree);
  return source;
}

/** The buttons of `files` that stand loose in a card, and the units (`path#name`) that hand a button of theirs to whatever
 *  renders them. A button handed over as a prop stands where that component puts it; only `ListState` is known to set its
 *  `action` straight into the element around it. */
function looseButtons(files: Record<string, string>) {
  const sources = new Map(Object.entries(files).map(([path, text]) => [path, parse(path, text)]));
  function resolve(path: string, name: string): string | undefined {
    const source = sources.get(path)!;
    if (source.units.has(name)) return `${path}#${name}`;
    const [from, imported] = source.imports.get(name) ?? [];
    const target = [`${from}.tsx`, `${from}/index.tsx`].find(candidate => sources.has(candidate));
    const exported = target && (imported === "default" ? sources.get(target)!.byDefault : imported);
    return exported && sources.get(target!)!.units.has(exported) ? `${target}#${exported}` : undefined;
  }

  /** Where `node` stands: loose in a card, held by something else, or left to whatever renders the unit around it. */
  function place(path: string, node: ts.Node): "card" | "held" | { unit?: string } {
    for (let at = node.parent; at; at = at.parent) {
      const unit = unitName(at);
      if (unit) return { unit: `${path}#${unit}` };
      if (ts.isJsxAttribute(at) && at.parent.parent.tagName.getText() !== "ListState") return "held";
      if (!ts.isJsxElement(at)) continue;
      const tag = at.openingElement.tagName.getText();
      const around = classes(at.openingElement);
      if (names(around, groups) || names(around, boxes)) return "held";
      if (cardTags.includes(tag) || names(around, "card")) return "card";
      if (wrappers.includes(tag)) continue;
      const slot = childrenSlot(resolve(path, tag));
      if (slot !== "open") return slot;
    }
    return {};
  }

  // Where a component of ours puts its children: into a card, straight where it stands itself, or into something that holds them.
  const slots = new Map<string, "card" | "held" | "open">();
  function childrenSlot(key: string | undefined): "card" | "held" | "open" {
    if (!key) return "held";
    const known = slots.get(key);
    if (known) return known;
    slots.set(key, "held");
    const [path, name] = key.split("#");
    let slot = "held" as "card" | "held" | "open";
    (function visit(node: ts.Node, inside: boolean) {
      if (inside && ts.isJsxExpression(node) && !ts.isJsxAttribute(node.parent) && /\bchildren\b/.test(node.getText())) {
        const at = place(path, node);
        if (at === "card") slot = "card";
        else if (at !== "held" && slot !== "card") slot = "open";
      }
      ts.forEachChild(node, child => visit(child, inside || unitName(node) === name));
    })(sources.get(path)!.tree, false);
    slots.set(key, slot);
    return slot;
  }

  // Every kit or classed button, and every place where a unit of ours is rendered.
  const found: { path: string; node: ts.Node; unit?: string }[] = [];
  for (const [path, { tree }] of sources) {
    (function visit(node: ts.Node) {
      if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
        const element = ts.isJsxElement(node) ? node.openingElement : node;
        const tag = element.tagName.getText();
        const own = classes(element);
        const button = tag === "Button" || ["button", "a", "Link", "NavLink"].includes(tag) && names(own, "btn");
        const unit = button || !/^[A-Z]/.test(tag) ? undefined : resolve(path, tag);
        if ((button || unit) && !names(own, "w-full")) found.push({ path, node, unit });
      }
      const call = ts.isCallExpression(node) && ts.isIdentifier(node.expression) ? node.expression : undefined;
      const held = ts.isIdentifier(node) && rendered(node) ? node : undefined;
      const unit = (call || held) && resolve(path, (call ?? held)!.text);
      if (unit) found.push({ path, node, unit });
      ts.forEachChild(node, visit);
    })(tree);
  }

  // Until nothing is added: a unit may only hand on the button of another one.
  const exposed = new Set<string>();
  const counts = (item: (typeof found)[number]) => !item.unit || exposed.has(item.unit);
  for (let size = -1; size !== exposed.size;) {
    size = exposed.size;
    for (const item of found.filter(counts)) {
      const at = place(item.path, item.node);
      if (typeof at === "object" && at.unit) exposed.add(at.unit);
    }
  }
  const loose = found.filter(item => counts(item) && place(item.path, item.node) === "card")
    .map(({ path, node }) => `${path}:${sources.get(path)!.tree.getLineAndCharacterOfPosition(node.getStart()).line + 1}`);
  return { loose, exposed };
}

it("keeps every button of a card, a form or a fieldset in an action group", () => {
  expect(Object.keys(markup).length).toBeGreaterThan(100);
  const { loose, exposed } = looseButtons(Object.fromEntries(Object.entries(markup).map(([path, text]) => [path.slice(3), text])));
  expect([...exposed]).toContain("components/MasterDataEditor.tsx#MasterDataEditor");
  expect(loose).toEqual([]);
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
  "const a = <section className=\"card\"><ol className=\"record-list\"><li><h3>x</h3><button className=\"btn\">Anzeigen</button></li></ol></section>;",
  // A helper function of the page, a variable, and an arrow function component.
  "function Page() { function link() { return <><p>x</p><div><button className=\"btn\">Zuordnen</button></div></>; } return <section className=\"card\">{link()}</section>; }",
  "const action = <button className=\"btn\">x</button>; const a = <Card>{open && action}</Card>;",
  "const Load = () => <div><button className=\"btn\">Laden</button></div>; const a = <form><Load /></form>;",
  // A component that puts its children into a card, also through a second one.
  "function Frame({ children }) { return <Card><CardContent>{children}</CardContent></Card>; } const a = <Frame><button className=\"btn\">x</button></Frame>;",
  "function Box({ children }) { return <form>{children}</form>; } function Frame({ children }) { return <Box>{children}</Box>; } const a = <Frame><p><button className=\"btn\">x</button></p></Frame>;",
  // The other elements that only group content, the named fragments included.
  ...["Fragment", "React.Fragment", "dl", "dt", "dd", "label", "nav", "main", "h1", "h2", "h3", "h4", "h5", "h6"]
    .map(tag => `const a = <form><${tag}><button className="btn">x</button></${tag}></form>;`),
])("finds a loose button: %s", source => {
  expect(looseButtons({ "x.tsx": source }).loose).toEqual(["x.tsx:1"]);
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
  "function Page() { function cell() { return <button className=\"btn\">x</button>; } return <section className=\"card\"><table><tbody><tr><td>{cell()}</td></tr></tbody></table></section>; }",
  "function Message({ children }) { return <div className=\"ui-notice\"><div>{children}</div></div>; } const a = <form><Message><button className=\"btn\">Erneut laden</button></Message></form>;",
  "const open = () => load(); const a = <form><p>{open()}</p></form>;",
])("accepts it: %s", source => {
  expect(looseButtons({ "x.tsx": source }).loose).toEqual([]);
});

it("follows a button into the files that render it", () => {
  const files = {
    "components/Editor.tsx": "export function Editor() { return <><button className=\"btn btn--small\">Bearbeiten</button><Dialog /></>; }",
    "components/Export.tsx": "export default function Export() { return <section><Workspace /></section>; }\nfunction Workspace() { return <div className=\"grid\"><button className=\"btn\">Laden</button></div>; }",
    "components/Grouped.tsx": "export function Grouped() { return <div className=\"actions\"><button className=\"btn\">x</button></div>; }",
    "pages/Page.tsx": "import { Editor as Edit } from \"../components/Editor\";\nimport Export from \"../components/Export\";\nimport { Grouped } from \"../components/Grouped\";\nfunction Delete() { return allowed ? <Edit /> : null; }\nconst a = <Card>\n<Delete />\n<Export />\n<Grouped />\n<div className=\"actions\"><Edit /></div>\n</Card>;",
  };
  const { loose, exposed } = looseButtons(files);
  expect(loose).toEqual(["pages/Page.tsx:6", "pages/Page.tsx:7"]);
  expect([...exposed].sort()).toEqual(["components/Editor.tsx#Editor", "components/Export.tsx#Export", "components/Export.tsx#Workspace", "pages/Page.tsx#Delete"]);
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
