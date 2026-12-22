import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";
import { Select } from "./select";
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "./dialog";

const options = <>
  <option value="">Alle Objekte</option>
  <option value="disabled" disabled>Historisch</option>
  <option value="l">Lindenhof 3</option>
  <option value="a">Ährenweg</option>
  <option value="b">Amselweg</option>
</>;
const field = () => screen.getByRole("combobox");
const key = (name: string, extra = {}) => fireEvent.keyDown(field(), { key: name, ...extra });
const carrier = () => document.querySelector("select")!;
const active = () => document.getElementById(field().getAttribute("aria-activedescendant") ?? "");
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("shared select", () => {
  it.each([
    <label>Haus<Select>{options}</Select></label>,
    <><label htmlFor="haus">Haus</label><Select id="haus">{options}</Select></>,
    <Select aria-label="Haus">{options}</Select>,
    <><span id="haus">Haus</span><Select aria-labelledby="haus">{options}</Select></>,
  ])("exposes one named combobox", element => {
    render(element);
    expect(screen.getAllByRole("combobox")).toHaveLength(1);
    expect(screen.getByRole("combobox", { name: "Haus" })).toBeVisible();
    expect(carrier()).toHaveAttribute("aria-hidden", "true");
    expect(carrier()).toHaveAttribute("tabindex", "-1");
    key("ArrowDown");
    expect(screen.getByRole("combobox", { name: "Haus" })).toBeVisible();
  });

  it.each([["l", "Lindenhof 3"], ["", "Alle Objekte"], ["disabled", "Historisch"], ["missing", "Alle Objekte"]])("shows the carrier's selected label for %s", (value, label) => {
    render(<Select aria-label="Haus" value={value} onChange={() => {}}>{options}</Select>);
    expect(field()).toHaveTextContent(label);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it.each(["ArrowDown", "ArrowUp", "Home", "End", "PageUp", "PageDown", "Enter", " "])("opens with %j", name => {
    render(<Select aria-label="Haus">{options}</Select>);
    key(name);
    expect(field()).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("listbox")).toBeVisible();
    expect(active()).toBeInTheDocument();
  });

  it("uses mouse press, touch tap and label focus", async () => {
    const user = userEvent.setup();
    render(<label>Haus<Select>{options}</Select></label>);
    await user.click(screen.getByText("Haus"));
    expect(field()).toHaveFocus();
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.pointerDown(field(), { pointerType: "mouse", button: 0 });
    expect(screen.getByRole("listbox")).toBeVisible();
    key("Escape");
    fireEvent.pointerDown(field(), { pointerType: "touch", button: 0 });
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.click(field());
    expect(screen.getByRole("listbox")).toBeVisible();
  });

  it("opens on a direct assistive technology click but only focuses on a label click", async () => {
    const user = userEvent.setup();
    render(<><label htmlFor="house">Haus</label><Select id="house">{options}</Select></>);
    await user.click(screen.getByText("Haus"));
    expect(field()).toHaveFocus();
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.click(field(), { detail: 0 });
    expect(screen.getByRole("listbox")).toBeVisible();
  });

  it.each([<Select disabled aria-label="Haus">{options}</Select>,
    <fieldset disabled><Select aria-label="Haus">{options}</Select></fieldset>])("never opens a disabled field", element => {
    render(element);
    key("ArrowDown");
    fireEvent.pointerDown(field(), { pointerType: "mouse", button: 0 });
    expect(field()).toBeDisabled();
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("moves active rows without choosing and skips disabled options", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter"); key("ArrowDown");
    expect(active()).toHaveTextContent("Lindenhof 3");
    expect(carrier()).toHaveValue("");
    key("End"); expect(active()).toHaveTextContent("Amselweg");
    key("Home"); expect(active()).toHaveTextContent("Alle Objekte");
    key("PageDown"); expect(active()).toHaveTextContent("Amselweg");
    key("PageUp"); expect(active()).toHaveTextContent("Alle Objekte");
  });

  it.each(["Enter", " ", "Tab", "click", "Alt+ArrowUp"])("commits once with %s", method => {
    const changed = vi.fn((e: React.ChangeEvent<HTMLSelectElement>) => {
      expect(e.target).toBeInstanceOf(HTMLSelectElement);
      expect(e.target.value).toBe("l");
    });
    const formChanged = vi.fn();
    render(<form onChange={formChanged}><Select name="house" aria-label="Haus" onChange={changed}>{options}</Select></form>);
    key("Enter"); key("ArrowDown");
    if (method === "click") fireEvent.click(screen.getByRole("option", { name: "Lindenhof 3" }));
    else if (method === "Alt+ArrowUp") key("ArrowUp", { altKey: true });
    else key(method);
    expect(changed).toHaveBeenCalledOnce();
    expect(formChanged).toHaveBeenCalledOnce();
    expect(carrier()).toHaveValue("l");
    expect(field()).toHaveTextContent("Lindenhof 3");
    expect(new FormData(carrier().form!).get("house")).toBe("l");
    expect(screen.queryByRole("listbox")).toBeNull();
    key("Enter"); key("Enter");
    expect(changed).toHaveBeenCalledOnce();
  });

  it("retains the old selected text when a controlled value is rejected", () => {
    const changed = vi.fn();
    render(<Select aria-label="Haus" value="" onChange={changed}>{options}</Select>);
    key("Enter"); key("ArrowDown"); key("Enter");
    expect(carrier()).toHaveValue("");
    expect(field()).toHaveTextContent("Alle Objekte");
    expect(changed).toHaveBeenCalledOnce();
  });

  it("dismisses on Escape or outside press without changing, keeping focus", async () => {
    const user = userEvent.setup();
    render(<><Select aria-label="Haus">{options}</Select><span>Außen</span></>);
    await user.tab();
    key("Enter"); key("ArrowDown"); key("Escape");
    expect(field()).toHaveFocus();
    expect(field()).toHaveTextContent("Alle Objekte");
    key("Enter"); key("ArrowDown");
    await user.click(screen.getByText("Außen"));
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(field()).toHaveFocus();
    expect(carrier()).toHaveValue("");
  });

  it("closes only the list on Escape inside a dialog", async () => {
    const close = vi.fn();
    render(<Dialog open onOpenChange={close}><DialogContent><DialogTitle>Dialog</DialogTitle><DialogDescription>Auswahl</DialogDescription>
      <Select aria-label="Haus">{options}</Select>
    </DialogContent></Dialog>);
    key("Enter"); key("Escape");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(screen.getByRole("dialog")).toBeVisible();
    expect(close).not.toHaveBeenCalled();
    key("Escape");
    expect(close).toHaveBeenCalledWith(false);
  });

  it("finds prefixes, folds case and umlauts, cycles letters and resets the buffer", () => {
    let now = 100;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    render(<Select aria-label="Haus">{options}</Select>);
    key("L"); key("i");
    expect(active()).toHaveTextContent("Lindenhof 3");
    now += 501; key("a");
    expect(active()).toHaveTextContent("Ährenweg");
    key("A"); expect(active()).toHaveTextContent("Amselweg");
    key("ä"); expect(active()).toHaveTextContent("Alle Objekte");
    key("a"); expect(active()).toHaveTextContent("Ährenweg");
  });

  it("refuses an empty required field, reports and clears its message, and submits valid values", () => {
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
    function Form() {
      const [value, setValue] = useState("");
      return <form onSubmit={submit}><Select required name="house" aria-label="Haus" value={value} onChange={e => setValue(e.target.value)}>{options}</Select><button>Speichern</button></form>;
    }
    render(<Form />);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(submit).not.toHaveBeenCalled();
    expect(field()).toHaveFocus();
    expect(field()).toHaveAttribute("aria-invalid", "true");
    expect(field()).toHaveAccessibleDescription("Bitte wählen Sie einen Eintrag aus.");
    key("Enter"); key("ArrowDown"); key("Enter");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(field()).not.toHaveAttribute("aria-invalid", "true");
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(submit).toHaveBeenCalledOnce();
    expect(new FormData(carrier().form!).get("house")).toBe("l");
  });

  it("honours an onInvalid which prevents the default", () => {
    render(<form><Select required aria-label="Haus" onInvalid={e => e.preventDefault()}>{options}</Select><button>Speichern</button></form>);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(field()).not.toHaveAttribute("aria-invalid", "true");
  });

  it("presents a labelled option group and skips disabled groups", () => {
    render(<Select aria-label="Haus"><option value="">Alle</option><optgroup label="Nord" disabled><option>A</option></optgroup><optgroup label="Süd"><option>B</option></optgroup></Select>);
    key("Enter"); key("ArrowDown");
    expect(within(screen.getByRole("group", { name: "Nord" })).getByRole("option")).toHaveAttribute("aria-disabled", "true");
    expect(within(screen.getByRole("group", { name: "Süd" })).getByRole("option")).toBe(active());
  });

  it("opens 500 options and renders no list while closed", () => {
    render(<Select aria-label="Haus">{Array.from({ length: 500 }, (_, i) => <option key={i}>{i}</option>)}</Select>);
    expect(screen.queryByRole("listbox")).toBeNull();
    key("End");
    expect(screen.getAllByRole("option")).toHaveLength(500);
    expect(active()).toHaveTextContent("499");
    key("Escape");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("reads the carrier after a native form reset", async () => {
    render(<form><Select name="house" aria-label="Haus" defaultValue="">{options}</Select></form>);
    key("Enter"); key("ArrowDown"); key("Enter");
    expect(field()).toHaveTextContent("Lindenhof 3");
    await act(async () => carrier().form!.reset());
    expect(carrier()).toHaveValue("");
    expect(field()).toHaveTextContent("Alle Objekte");
  });

  it("forwards focus to the visible button", () => {
    const ref = createRef<HTMLButtonElement>();
    render(<Select ref={ref} aria-label="Haus">{options}</Select>);
    ref.current!.focus();
    expect(field()).toHaveFocus();
  });
});
