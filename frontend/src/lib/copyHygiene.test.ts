import ts from "typescript";
import { describe, expect, it } from "vitest";
import spellings from "./transliteratedSpellings.json";

// Issues #50 and #637: visible German copy is written with umlauts and ß, one ellipsis, "z. B.", one
// marker for an empty value, one name for a role and one word for the payment type (DESIGN.md "Copy and
// formats"). This scans the source of every page and component for what occurred; enum values such as
// `UMLAGEFAEHIG`, URL paths and template placeholders keep their ASCII form and are not matched. The word
// list of transliterated spellings is `transliteratedSpellings.json`; the backend source test
// `backend/tests/test_copy_hygiene.py` reads the same file for the texts the backend writes.
const sources = import.meta.glob<string>(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}"], {
  query: "?raw",
  import: "default",
  eager: true,
});

const transliterated = new RegExp(spellings.join("|"), "g");

// Sources that show wording the database keeps as it was stored; the spelling there is not ours to change.
const storedWording: Record<string, string> = {
  "/AssetReportDetailPage.tsx": "shows „Zufuehrungen“ of a reserve note stored before the spelling was fixed as „Zuführungen“",
};

// Files of other open work (WEG settlement page, dunning notices page): their punctuation and empty
// markers change in that work; the rules about punctuation skip them, the spelling rule does not.
const reservedForPunctuation = ["/WegSettlementDetailPage.tsx", "/DunningNoticesPage.tsx"];

// Every role has one name, in `lib/roles.ts`; the pages read it.
const roleWordings = /Sachbearbeiter(?!:in)|Nur-Lesen|Lesender Benutzer/;

// Comments are not visible; blank them but keep the line numbers.
function withoutComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, " "))
    .replace(/(^|[^:])\/\/.*$/gm, "$1");
}

// `...` after a letter, digit, closing bracket or quote is a truncation or a loading text; a spread
// (`{...props}`, `[...rows]`, `, ...rest`) follows an opening bracket, a comma or a space.
const threeDots = /(?<=[\p{L}\p{N})}"'`])\.\.\./u;
const abbreviation = /\bz\.B\./;
// An empty value shown as a hyphen or en dash: `x ?? "-"`, `x || "–"`, `cond ? y : "-"`, `cond ? "-" : y`,
// `return "-"`, `() => "-"`. A sign (`value < 0 ? "-" : ""`) is not one.
const emptyMarkers = [
  /(\?\?|\|\|)\s*(["'`])[-–]\2/,
  /:\s*(["'`])[-–]\1(?=\s*[)}\];,]|\s*$)/,
  /\?\s*(["'`])[-–]\1\s*:(?!\s*["'`]{2})/,
  /(\breturn|=>)\s*(["'`])[-–]\2/,
];
const oldPaymentTypeWord = /Zahlungsart/;
// A label that reads like a field name of the code (“Mahngebühr (Override)”) is English text in a German product.
const englishLabelWord = /\bOverride\b/;
const englishStockWord = /\bLegacy\b/;
// The calculation engine version is technical and stays off the page (DESIGN.md); the PDFs carry it.
const engineVersionLabel = /Engine-Version/;
// Rules about what a string or a text in the markup says. They are read from the syntax tree, so that code such as `f(e)` is no copy.
const copyRules: [string, RegExp][] = [
  ["a law cited without „§ “ before the number", /§(?=\d)|\bsection \d/],
  ["a plural written with brackets", /\p{L}\((?:r|e|n|en)\)/u],
];

const punctuationRules: [string, RegExp][] = [
  ["“...” instead of “…”", threeDots],
  ["“z.B.” instead of “z. B.”", abbreviation],
  ...emptyMarkers.map((marker): [string, RegExp] => ["empty value is not “—”", marker]),
];

function rules(path: string): [string, RegExp][] {
  const found: [string, RegExp][] = [["transliterated spelling", transliterated], ["payment type is „Zahlungstyp“", oldPaymentTypeWord], ["English word “Override”", englishLabelWord], ["English word “Legacy”", englishStockWord], ["the engine version stays off the page", engineVersionLabel]];
  if (!reservedForPunctuation.some((file) => path.endsWith(file))) found.push(...punctuationRules);
  if (!path.endsWith("/roles.ts")) found.push(["role named outside lib/roles.ts", roleWordings]);
  return found;
}

function copyViolations(path: string, text: string): string[] {
  const found: string[] = [];
  const tree = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, path.endsWith(".ts") ? ts.ScriptKind.TS : ts.ScriptKind.TSX);
  const report = (position: number, rule: string) => found.push(`${path.replace("../", "src/")}:${tree.getLineAndCharacterOfPosition(position).line + 1} ${rule}`);
  (function visit(node: ts.Node) {
    if (ts.isJsxText(node) || ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) {
      const start = ts.isJsxText(node) ? node.pos + node.text.length - node.text.trimStart().length : node.getStart();
      for (const [rule, pattern] of copyRules) if (pattern.test(node.text)) report(start, rule);
    }
    // The empty choice of a select is a plain sentence („Bitte wählen“), not „-- Bitte wählen --“.
    if (ts.isJsxElement(node) && node.openingElement.tagName.getText() === "option"
      && node.openingElement.attributes.properties.some(attribute => ts.isJsxAttribute(attribute) && attribute.name.getText() === "value"
        && /^\{?(""|'')\}?$/.test(attribute.initializer?.getText() ?? ""))
      && /^\s*[{"'`]*\s*--/.test(node.children.map(child => child.getText()).join(""))) {
      report(node.getStart(), "an empty choice written with „--“");
    }
    ts.forEachChild(node, visit);
  })(tree);
  return found;
}

function violations(path: string, text: string): string[] {
  const found: string[] = [];
  withoutComments(text).split("\n").forEach((line, index) => {
    for (const [rule, pattern] of rules(path)) {
      if (rule === "transliterated spelling" && Object.keys(storedWording).some((file) => path.endsWith(file))) continue;
      if (new RegExp(pattern.source, pattern.flags.replace("g", "")).test(line)) found.push(`${path.replace("../", "src/")}:${index + 1} ${rule}`);
    }
  });
  return [...found, ...copyViolations(path, text)];
}

// An exemption lasts as long as its file still holds what it is exempt for: once the file is clean, the entry
// goes with the fix. Returns the exempt files that no longer need their entry, or no longer exist.
function staleExemptions(files: Record<string, string>, stored: string[] = Object.keys(storedWording), reserved: string[] = reservedForPunctuation): string[] {
  const holds = (file: string, patterns: RegExp[]): boolean => {
    const text = Object.entries(files).find(([path]) => path.endsWith(file))?.[1];
    return text !== undefined && withoutComments(text).split("\n").some((line) => patterns.some((pattern) => new RegExp(pattern.source, pattern.flags.replace("g", "")).test(line)));
  };
  return [
    ...stored.filter((file) => !holds(file, [transliterated])).map((file) => `${file} (stored wording)`),
    ...reserved.filter((file) => !holds(file, punctuationRules.map(([, pattern]) => pattern))).map((file) => `${file} (punctuation)`),
  ];
}

describe("visible German copy", () => {
  it("is written with umlauts and ß, one ellipsis, z. B., one empty marker, one role name and one payment type word", () => {
    const found = Object.entries(sources).flatMap(([path, text]) => violations(path, text));
    expect(found).toEqual([]);
  });

  it("exempts only files that still hold what they are exempt for", () => {
    expect(staleExemptions(sources)).toEqual([]);
  });

  it("names an exempt file that is clean or gone", () => {
    const stored = ["/Stored.tsx"];
    const reserved = ["/Dirty.tsx", "/Clean.tsx", "/Gone.tsx"];
    const files = {
      "../pages/Stored.tsx": "const note = text.replace(/Zufuehrungen/g, 'Zuführungen');",
      "../pages/Dirty.tsx": '// Lade...\nreturn "-";',
      "../pages/Clean.tsx": "<p>Lade…</p>",
    };
    expect(staleExemptions(files, stored, reserved)).toEqual(["/Clean.tsx (punctuation)", "/Gone.tsx (punctuation)"]);
    expect(staleExemptions({ ...files, "../pages/Stored.tsx": "<p>Zuführungen</p>" }, stored, [])).toEqual(["/Stored.tsx (stored wording)"]);
  });

  it.each([
    ["a transliterated spelling", '<h2>Eigentuemer-Historie</h2>', "transliterated spelling"],
    ["a transliterated compound", 'label="Zufuehrung Erhaltungsruecklage"', "transliterated spelling"],
    ["three dots", '<p>Lade...</p>', "“...” instead of “…”"],
    ["three dots after a bracket", '{doc.content_sha256.slice(0, 12)}...', "“...” instead of “…”"],
    ["z.B.", 'placeholder="z.B. 2025"', "“z.B.” instead of “z. B.”"],
    ["a hyphen as the empty value", '<td>{person.email ?? "-"}</td>', "empty value is not “—”"],
    ["an en dash as the empty value", '<td>{user.display_name || "–"}</td>', "empty value is not “—”"],
    ["a hyphen as a ternary branch", '{date ? formatDate(date) : "-"}', "empty value is not “—”"],
    ["a hyphen before the other branch", '{item.year === null ? "-" : item.year}', "empty value is not “—”"],
    ["a returned hyphen", '    if (!person) return "-";', "empty value is not “—”"],
    ["a returned en dash", "  return '–';", "empty value is not “—”"],
    ["an arrow function that is a hyphen", "const label = () => '-';", "empty value is not “—”"],
    ["the old name of the payment type", '<label>Zahlungsart</label>', "payment type is „Zahlungstyp“"],
    ["a role named by hand", '<span>Sachbearbeiter</span>', "role named outside lib/roles.ts"],
    ["an English word in a label", '<label>Mahngebühr (Override)</label>', "English word “Override”"],
    ["the English word for old stock", '<p>Legacy-Betrag</p>', "English word “Legacy”"],
    ["the engine version on a page", '<th scope="row">Engine-Version</th>', "the engine version stays off the page"],
    ["a law without the space", '<p>Die BK-Frist (§556 III BGB)</p>', "a law cited without „§ “ before the number"],
    ["an English citation", 'const basis = "Vermögensbericht (section 28 IV WEG)";', "a law cited without „§ “ before the number"],
    ["a plural with brackets in the markup", '<span>{count} Datei(en)</span>', "a plural written with brackets"],
    ["a plural with brackets in a template", 'const text = `${count} überfällige(r) Posten`;', "a plural written with brackets"],
    ["an empty choice with hyphens", '<select><option value="">-- Bitte wählen --</option></select>', "an empty choice written with „--“"],
    ["an empty choice with hyphens in braces", "<option value={''}>{\"-- Objekt wählen --\"}</option>", "an empty choice written with „--“"],
  ])("fails for %s", (_name, line, rule) => {
    expect(violations("../pages/Sample.tsx", line)).toEqual([`src/pages/Sample.tsx:1 ${rule}`]);
  });

  it.each([
    ["a spread", "const next = { ...props, ...rest, items: [...rows] };"],
    ["a call with a spread", "run(...args);"],
    ["the sign of an amount", 'return `${value < 0n ? "-" : ""}${whole}`;'],
    ["an em dash", '<td>{person.email ?? "—"}</td>'],
    ["an ellipsis", "<p>Lade…</p>"],
    ["a hyphen between words", "<p>Tage-Zähler</p>"],
    ["an identifier that contains the word", "export function addReserveOverride(body: ReserveOverride) {}"],
    ["a law with the space", '<p>§ 556 Abs. 3 BGB</p>'],
    ["a call with a one-letter argument", "const next = rows.map((e) => format(e));"],
    ["the English word as part of a name", "const isLegacyRow = row.legacy;"],
    ["a plain empty choice", '<select><option value="">Bitte wählen</option><option value="a">--</option></select>'],
  ])("accepts %s", (_name, line) => {
    expect(violations("../pages/Sample.tsx", line)).toEqual([]);
  });
});
