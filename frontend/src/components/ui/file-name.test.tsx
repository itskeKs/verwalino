import { afterEach, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { splitFileName } from "../../lib/fileName";
import { FileName } from "./file-name";
import styles from "./file-name.css?raw";

afterEach(cleanup);

it.each([
  ["VERSICHERUNGSBEITRAGSRECHNUNGGEBAEUDEHAFTPFLICHT20262027X.PDF", "27X.PDF"],
  ["rechnung-v1.pdf", "-v1.pdf"],
  ["Rechnung März 2026.pdf", "026.pdf"],
  ["a.pdf", "a.pdf"],
  ["beleg.xml", "leg.xml"],
])("keeps the extension of %s together with three characters of its stem", (name, tail) => {
  expect(splitFileName(name)).toEqual({ head: name.slice(0, name.length - tail.length), tail });
});

it.each(["ohne-endung", ".gitignore", "Notiz.mit langer Endung", "x.zusammengesetzterendung"])("leaves %s whole: there is no extension to keep", name => {
  expect(splitFileName(name)).toEqual({ head: name, tail: "" });
});

it("renders the whole name, with the end that may not break in its own box", () => {
  const { container } = render(<p><FileName name="Beleg-20262027X.PDF" /></p>);
  expect(container).toHaveTextContent("Beleg-20262027X.PDF");
  expect(container.querySelector(".file-name-tail")).toHaveTextContent("27X.PDF");
});

it("is never hyphenated by the browser, also inside a heading, which hyphenates its words", () => {
  const { container } = render(<h1><FileName name="Hausverwaltung_2026.pdf" /></h1>);
  expect(container.querySelector("h1 > .file-name")).toHaveTextContent("Hausverwaltung_2026.pdf");
  expect(styles).toMatch(/\.file-name\s*\{[^}]*hyphens:\s*manual/);
});
