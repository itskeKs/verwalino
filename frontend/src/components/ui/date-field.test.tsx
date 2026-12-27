import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";
import { DateField, DateTimeField } from "./date-field";
import dateStyles from "./date-field.css?raw";
import { pickDate, typeDate } from "../../test/date";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "./dialog";

afterEach(cleanup);
const date = () => screen.getByRole("textbox", { name: "Datum" });
const carrier = () => document.querySelector<HTMLInputElement>(".ui-date-carrier")!;
const open = () => fireEvent.keyDown(date(), { key: "ArrowDown", altKey: true });
const calendar = () => screen.getByRole("dialog", { name: "Datum wählen" });

it("names the textbox, forwards focus and commits shortened text once on blur", () => {
  const change = vi.fn((event: React.ChangeEvent<HTMLInputElement>) => {
    expect(event.target).toBe(carrier());
    expect(event.target.value).toBe("2027-03-05");
  });
  const formChange = vi.fn();
  const ref = createRef<HTMLInputElement>();
  render(<form onChange={formChange}><label>Datum<DateField name="date" onChange={change} ref={ref} /></label></form>);
  ref.current!.focus();
  expect(date()).toHaveFocus();
  fireEvent.change(date(), { target: { value: "050327" } });
  expect(change).not.toHaveBeenCalled();
  fireEvent.blur(date());
  expect(date()).toHaveValue("05.03.2027");
  expect(change).toHaveBeenCalledOnce();
  expect(formChange).toHaveBeenCalledOnce();
  expect(new FormData(carrier().form!).get("date")).toBe("2027-03-05");
});

it("updates the accessible name when the wrapping label changes", () => {
  const view = render(<label>Datum<DateField defaultValue="2027-03-05" /></label>);
  const field = date();
  view.rerender(<label>Fällig am<DateField defaultValue="2027-03-05" /></label>);
  expect(screen.getByRole("textbox", { name: "Fällig am" })).toBe(field);
});

it("updates the accessible name when the same field is associated with a different label", () => {
  function Form({ corrected }: { corrected: boolean }) {
    return <>
      <label htmlFor={corrected ? undefined : "due"}>Datum</label>
      <label htmlFor={corrected ? "due" : undefined}>Fällig am</label>
      <DateField id="due" defaultValue="2027-03-05" />
    </>;
  }
  const view = render(<Form corrected={false} />);
  const field = date();
  view.rerender(<Form corrected />);
  expect(screen.getByRole("textbox", { name: "Fällig am" })).toBe(field);
});

it("emits full dates and empty values immediately while preserving the editing text", () => {
  const change = vi.fn();
  function Field() {
    const [value, setValue] = useState("2026-02-01");
    return <DateField aria-label="Datum" value={value} onChange={e => { change(e.target.value); setValue(e.target.value); }} />;
  }
  render(<Field />);
  date().focus();
  fireEvent.change(date(), { target: { value: "2027-03-05" } });
  expect(change).toHaveBeenCalledWith("2027-03-05");
  expect((date() as HTMLInputElement).value).toBe("2027-03-05");
  fireEvent.change(date(), { target: { value: "" } });
  expect(change).toHaveBeenLastCalledWith("");
});

it("reports invalid text and prevents native submission until corrected", async () => {
  const user = userEvent.setup();
  const submit = vi.fn(e => e.preventDefault());
  render(<form onSubmit={submit}><DateField aria-label="Datum" required /><button>Save</button></form>);
  await user.click(screen.getByText("Save"));
  expect(screen.getByRole("alert")).toHaveTextContent("Bitte geben Sie ein Datum ein.");
  expect(date()).toHaveFocus();
  fireEvent.change(date(), { target: { value: "31.02.2027" } });
  fireEvent.blur(date());
  expect(screen.getByRole("alert")).toHaveTextContent("Bitte geben Sie ein gültiges Datum im Format TT.MM.JJJJ ein.");
  expect(carrier().validity.customError).toBe(true);
  await user.click(screen.getByText("Save"));
  expect(submit).not.toHaveBeenCalled();
  fireEvent.change(date(), { target: { value: "5.3.2027" } });
  fireEvent.blur(date());
  expect(screen.queryByRole("alert")).toBeNull();
  await user.click(screen.getByText("Save"));
  expect(submit).toHaveBeenCalledOnce();
});

it("opens a bounded Monday-first grid, returns focus and chooses through keyboard", () => {
  render(<DateField aria-label="Datum" defaultValue="2027-03-05" min="2027-03-03" max="2027-03-20" />);
  open();
  expect(within(calendar()).getAllByRole("columnheader").map(e => e.textContent)).toEqual(["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]);
  const selected = within(calendar()).getByRole("gridcell", { name: /Freitag, 5\. März 2027/ });
  expect(selected).toHaveFocus();
  expect(selected).toHaveAttribute("aria-selected", "true");
  expect(within(calendar()).getByRole("button", { name: "Vorheriger Monat" })).toBeDisabled();
  fireEvent.keyDown(selected, { key: "ArrowDown" });
  fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
  fireEvent.keyDown(document.activeElement!, { key: "Enter" });
  expect(carrier().value).toBe("2027-03-13");
  expect(date()).toHaveFocus();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("closes only the calendar inside a dialog with Escape", () => {
  const close = vi.fn();
  render(<Dialog open onOpenChange={close}><DialogContent><DialogTitle>Dialog</DialogTitle><DialogDescription>Datum</DialogDescription>
    <DateField aria-label="Datum" defaultValue="2027-03-05" />
  </DialogContent></Dialog>);
  open();
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Datum wählen" })).toBeNull();
  expect(close).not.toHaveBeenCalled();
  expect(date()).toHaveFocus();
});

it("requires both parts of an optional datetime once entry starts", () => {
  render(<DateTimeField aria-label="Datum" />);
  fireEvent.change(date(), { target: { value: "2027-03-05" } });
  fireEvent.blur(date());
  expect(carrier().value).toBe("");
  expect(carrier().validity.valid).toBe(false);
  fireEvent.change(screen.getByRole("textbox", { name: "Uhrzeit" }), { target: { value: "1405" } });
  fireEvent.blur(screen.getByRole("textbox", { name: "Uhrzeit" }));
  expect(carrier().value).toBe("2027-03-05T14:05");
  expect(carrier().validity.valid).toBe(true);
});

it("reports range errors while preserving emitted values", () => {
  render(<DateField aria-label="Datum" min="2027-03-15" max="2027-03-20" />);
  typeDate(date(), "14.03.2027");
  expect(carrier().value).toBe("2027-03-14");
  expect(screen.getByRole("alert")).toHaveTextContent("Bitte geben Sie ein Datum ab dem 15.03.2027 ein.");
  typeDate(date(), "21.03.2027");
  expect(screen.getByRole("alert")).toHaveTextContent("Bitte geben Sie ein Datum bis zum 20.03.2027 ein.");
});

it("chooses a clicked day in a wrapping label and leaves the next click usable", async () => {
  const user = userEvent.setup();
  const next = vi.fn();
  render(<><label>Datum<DateField defaultValue="2027-03-05" /></label><button onClick={next}>Weiter</button></>);
  await user.click(screen.getByRole("button", { name: "Kalender öffnen" }));
  await user.click(within(calendar()).getByRole("gridcell", { name: /Mittwoch, 17\. März 2027/ }));
  expect(carrier().value).toBe("2027-03-17");
  expect(date()).toHaveFocus();
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Weiter" }));
  expect(next).toHaveBeenCalledOnce();
});

it("does not display a controlled change the caller rejects", () => {
  render(<DateField aria-label="Datum" value="2027-03-05" onChange={() => {}} />);
  fireEvent.change(date(), { target: { value: "2027-03-17" } });
  fireEvent.blur(date());
  expect(carrier().value).toBe("2027-03-05");
  expect(date()).toHaveValue("05.03.2027");
});

it("preserves a focused shorthand draft when the parent confirms the same date", () => {
  const view = render(<DateField aria-label="Datum" value="" onChange={() => {}} />);
  date().focus();
  fireEvent.change(date(), { target: { value: "5.3.27" } });
  view.rerender(<DateField aria-label="Datum" value="2027-03-05" onChange={() => {}} />);
  expect(date()).toHaveValue("5.3.27");
  view.rerender(<DateField aria-label="Datum" value="2027-04-06" onChange={() => {}} />);
  expect(date()).toHaveValue("06.04.2027");
});

it("clamps months, moves by week and year, and cycles the calendar controls", async () => {
  const user = userEvent.setup();
  render(<DateField aria-label="Datum" defaultValue="2028-01-31" />);
  date().focus();
  await user.keyboard("{Alt>}{ArrowDown}{/Alt}{PageDown}");
  expect(document.activeElement).toHaveAccessibleName(/29. Februar 2028/);
  await user.keyboard("{Shift>}{PageDown}{/Shift}");
  expect(document.activeElement).toHaveAccessibleName(/28. Februar 2029/);
  await user.keyboard("{Home}");
  expect(document.activeElement).toHaveAccessibleName(/Montag, 26. Februar/);
  await user.keyboard("{End}");
  expect(document.activeElement).toHaveAccessibleName(/Sonntag, 4. März/);
  await user.tab();
  expect(document.activeElement).toHaveAccessibleName("Vorheriger Monat");
  await user.tab({ shift: true });
  await user.keyboard(" ");
  expect(carrier().value).toBe("2029-03-04");
});

it("keeps inline labels inline and honours explicit block fields", () => {
  // The actual browser blockifies a grid item's display, unlike jsdom.
  // The entry must leave the input in normal flow for display measurement.
  expect(dateStyles).toMatch(/\.ui-date-entry\s*\{[^}]*display:\s*block\s*;/);
  const view = render(<label>Stichtag <DateField aria-label="Datum" /> Rest</label>);
  expect(date().closest(".ui-date")).toHaveStyle({ display: "inline-grid" });
  view.rerender(<label>Stichtag <DateField aria-label="Datum" style={{ display: "block" }} /> Rest</label>);
  expect(date().closest(".ui-date")).toHaveStyle({ display: "grid" });
});

it("scrolls only the calendar to reveal keyboard-focused days and controls", () => {
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.matches(".ui-date-calendar") ? 224 : 0;
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const popup = this.closest<HTMLElement>(".ui-date-calendar");
    if (this === popup) return new DOMRect(8, 8, 298, 224);
    if (popup) {
      const day = this.matches(".ui-date-day") ? Number(this.textContent) : 0;
      return new DOMRect(16, 16 + (day ? 64 + Math.floor(day / 7) * 40 : 0) - popup.scrollTop, 40, 40);
    }
    return new DOMRect(8, 8, 150, 42);
  });
  render(<DateField aria-label="Datum" defaultValue="2027-03-29" />);
  open();
  expect(calendar().scrollTop).toBeGreaterThan(0);
  const scroll = calendar().scrollTop;
  fireEvent.keyDown(document.activeElement!, { key: "ArrowUp" });
  expect(calendar().scrollTop).toBe(scroll);
  fireEvent.keyDown(document.activeElement!, { key: "Tab" });
  expect(document.activeElement).toHaveAccessibleName("Vorheriger Monat");
  expect(calendar().scrollTop).toBeLessThan(scroll);
  fireEvent.keyDown(document.activeElement!, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toHaveAccessibleName(/22. März 2027/);
  const bounds = document.activeElement!.getBoundingClientRect();
  expect(bounds.bottom).toBeLessThanOrEqual(calendar().getBoundingClientRect().bottom);
  expect(document.documentElement.scrollTop).toBe(0);
});

it("keeps the calendar unavailable to read-only and disabled fields", () => {
  const view = render(<DateField aria-label="Datum" readOnly />);
  open();
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
  view.rerender(<fieldset disabled><DateField aria-label="Datum" /></fieldset>);
  expect(date()).toBeDisabled();
  expect(screen.getByRole("button")).toBeDisabled();
  open();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("commits just the selected day to the outer form, including distant years", () => {
  const change = vi.fn();
  render(<form onChange={change}><DateField aria-label="Datum" defaultValue="2026-03-05" /></form>);
  pickDate(date(), "1985-09-10");
  expect(date()).toHaveValue("10.09.1985");
  expect(change).toHaveBeenCalledOnce();
});

it("keeps the year menu bounded even when the displayed year is outside its window", () => {
  render(<DateField aria-label="Datum" defaultValue="2200-01-01" />);
  open();
  const years = within(calendar()).getByRole("combobox", { name: "Jahr" });
  expect(years).toHaveTextContent("2200");
  expect(years.parentElement!.querySelectorAll("option").length).toBeLessThanOrEqual(132);
});

/** A window of 768 px with the content area below a 64 px header and a tall calendar over a low field. */
function lowField(labelTop?: number, inDialog = false) {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.matches(".app-main")) return new DOMRect(0, 64, 1024, 704);
    if (this.matches(".ui-date-calendar")) return new DOMRect(0, 0, 298, 560);
    if (this.matches("input")) return new DOMRect(100, 500, 150, 44);
    if (this.matches("label") && labelTop !== undefined) return new DOMRect(100, labelTop, 150, 74);
    return new DOMRect(0, 0, 0, 0);
  });
  const field = <label>Datum<DateField defaultValue="2027-03-05" /></label>;
  // A dialog lies above the shell, so the header of the content area behind it is no edge for its calendar.
  render(<><div className="app-main">{!inDialog && field}</div>{inDialog && <div role="dialog" aria-label="Zahlung">{field}</div>}</>);
  open();
  const style = calendar().style;
  return { top: parseFloat(style.top), height: parseFloat(style.maxHeight) };
}

it("keeps a calendar that opens upwards below the app header, scrolling inside the room that is left", () => {
  expect(lowField()).toEqual({ top: 72, height: 420 });
});

it("gives a calendar inside a dialog the whole window above its field", () => {
  expect(lowField(undefined, true)).toEqual({ top: 8, height: 484 });
});

// „September“ and a four-digit year stand whole in the header selects only from this width on (test_date_field.py measures it).
it.each([[false, "320px"], [true, "344px"]])("is wide enough for its header selects (touch: %s)", (coarse, width) => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: coarse && query === "(pointer: coarse)" }));
  render(<DateField aria-label="Datum" defaultValue="2027-09-05" />);
  open();
  expect(calendar().style.width).toBe(width);
  vi.unstubAllGlobals();
});

it("keeps the caption of the field free above which the calendar opens", () => {
  const { top, height } = lowField(470);
  expect(top).toBe(72);
  expect(top + height).toBe(470 - 8);
});
