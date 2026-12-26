import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import postcss from "postcss";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import indexCss from "../../index.css?raw";
import fileCss from "./file-field.css?raw";
import { MeterType } from "../HeatingInputs";
import { DateField } from "./date-field";
import { installPointerFocus } from "./pointer-focus";
import { Select } from "./select";

afterEach(cleanup);

// The handler is installed once for the whole app, so every control below is rendered with it present.
async function withHandler(run: () => Promise<void> | void) {
  const remove = installPointerFocus();
  try { await run(); } finally { remove(); }
}

it("lets a select inside a label open and take an option with the mouse", () => withHandler(async () => {
  const change = vi.fn();
  render(<label>Haus
    <Select onChange={change}><option value="">Alle Objekte</option><option value="l">Lindenhof 3</option></Select>
  </label>);
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Haus" }));
  expect(screen.getByRole("listbox")).toBeVisible();
  await user.click(screen.getByRole("option", { name: "Lindenhof 3" }));
  expect(change).toHaveBeenCalledOnce();
  expect(document.querySelector("select")).toHaveValue("l");
  expect(screen.queryByRole("listbox")).toBeNull();
}));

it("lets a suggestion of the meter type be picked with the mouse", () => withHandler(async () => {
  function Example() {
    const [value, setValue] = useState("");
    return <MeterType value={value} onChange={setValue} />;
  }
  render(<Example />);
  const user = userEvent.setup();
  const field = screen.getByRole("combobox", { name: "Zählertyp" });
  await user.click(field);
  await user.type(field, "W");
  // The list names the type in German; the saved value stays the code the meters carry.
  await user.click(screen.getByRole("option", { name: "Warmwasser" }));
  expect(field).toHaveValue("WARMWASSER");
}));

it("keeps a date being typed in a label while the mouse clicks inside the field", () => withHandler(async () => {
  render(<label>Datum<DateField /></label>);
  const user = userEvent.setup();
  const date = screen.getByRole("textbox", { name: "Datum" });
  await user.type(date, "0503");
  await user.click(date);
  expect(date).toHaveFocus();
  // A blur would have committed the half-typed text as a date.
  expect(date).toHaveValue("0503");
  await user.type(date, "27");
  expect(date).toHaveValue("050327");
  await user.tab();
  expect(date).toHaveValue("05.03.2027");
}));

it("never blurs or refocuses anything on a press", () => withHandler(() => {
  render(<>
    <label><input type="checkbox" />Wahl</label>
    <span className="ui-file-button"><input type="file" aria-label="Datei" /><span className="btn">Datei auswählen</span></span>
    <details><summary>Mahneinstellungen</summary>Inhalt</details>
  </>);
  const pressed: [HTMLElement, string][] = [
    [screen.getByRole("checkbox"), "Wahl"], [screen.getByLabelText("Datei"), "Datei auswählen"],
    [screen.getByText("Mahneinstellungen"), "Mahneinstellungen"],
  ];
  for (const [control, text] of pressed) {
    control.focus();
    expect(control).toHaveFocus();
    const blur = vi.spyOn(control, "blur");
    fireEvent.pointerDown(screen.getByText(text));
    expect(blur).not.toHaveBeenCalled();
    expect(control).toHaveFocus();
  }
}));

it("marks only the pressed summary or file input and clears the mark with the next key", () => withHandler(async () => {
  render(<>
    <details><summary>Mahneinstellungen</summary>Inhalt</details>
    <details><summary>Weiteres</summary>Inhalt</details>
    <span className="ui-file-button"><input type="file" aria-label="Datei" className="ui-file-input" /><span className="btn">Datei auswählen</span></span>
    <label><input type="checkbox" />Wahl</label>
  </>);
  const [first, second] = screen.getAllByText(/Mahneinstellungen|Weiteres/);
  const file = screen.getByLabelText("Datei");
  fireEvent.pointerDown(first);
  expect(first).toHaveAttribute("data-pointer");
  fireEvent.pointerDown(second);
  expect(first).not.toHaveAttribute("data-pointer");
  expect(second).toHaveAttribute("data-pointer");
  fireEvent.pointerDown(screen.getByText("Datei auswählen"));
  expect(second).not.toHaveAttribute("data-pointer");
  expect(file).toHaveAttribute("data-pointer");
  fireEvent.pointerDown(screen.getByText("Wahl"));
  expect(screen.getByRole("checkbox")).not.toHaveAttribute("data-pointer");
  expect(screen.getByText("Wahl")).not.toHaveAttribute("data-pointer");
  expect(file).not.toHaveAttribute("data-pointer");
  fireEvent.pointerDown(file);
  expect(file).toHaveAttribute("data-pointer");
  await userEvent.keyboard("{Tab}");
  expect(file).not.toHaveAttribute("data-pointer");
}));

it("shows the ring of a summary again when the keyboard reaches it after a click", () => withHandler(async () => {
  render(<><button>Davor</button><details><summary>Mahneinstellungen</summary>Inhalt</details></>);
  const user = userEvent.setup();
  const summary = screen.getByText("Mahneinstellungen");
  await user.click(summary);
  expect(summary).toHaveAttribute("data-pointer");
  expect(summary).toHaveFocus();
  await user.tab({ shift: true });
  await user.tab();
  expect(summary).toHaveFocus();
  expect(summary).not.toHaveAttribute("data-pointer");
}));

it("stops once removed", () => {
  installPointerFocus()();
  render(<details><summary>Mahneinstellungen</summary>Inhalt</details>);
  fireEvent.pointerDown(screen.getByText("Mahneinstellungen"));
  expect(screen.getByText("Mahneinstellungen")).not.toHaveAttribute("data-pointer");
});

it("drops the ring only for a control that carries the mark", () => {
  const rings: string[] = [];
  const dropped: string[] = [];
  for (const css of [indexCss, fileCss]) postcss.parse(css).walkRules(rule => {
    if (!/summary|ui-file-input/.test(rule.selector) || !rule.selector.includes(":focus-visible")) return;
    rule.walkDecls("outline", declaration => {
      (declaration.value === "none" ? dropped : rings).push(rule.selector);
    });
  });
  expect(rings.length).toBeGreaterThan(1);
  expect(dropped).toEqual(["summary[data-pointer]:focus-visible", ".ui-file-input[data-pointer]:focus-visible + .btn"]);
  expect(rings.some(selector => selector.includes("data-pointer"))).toBe(false);
});
