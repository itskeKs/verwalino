import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef, useState } from "react";
import { Select } from "./select";
import css from "./select.css?raw";
import postcss from "postcss";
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
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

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
    await waitFor(() => expect(field()).toHaveTextContent("Alle Objekte"));
    expect(carrier()).toHaveValue("");
    expect(field()).toHaveTextContent("Alle Objekte");
  });

  it("keeps a native sizing carrier in the same grid cell as the trigger", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    expect(carrier()).not.toHaveAttribute("hidden");
    expect(carrier()).toHaveClass("ui-select-carrier");
    expect(css).toMatch(/\.ui-select > select\s*\{[^}]*visibility:\s*hidden/);
    expect(css).toMatch(/\.ui-select > select\s*\{[^}]*pointer-events:\s*none/);
    expect(css).toMatch(/grid-area:\s*1 \/ 1/);
  });

  it("distinguishes selected, active and hovered options in the stylesheet", () => {
    expect(css).toMatch(/\.ui-select-option\[aria-selected="true"\]\s*\{[^}]*font-weight:\s*600/);
    expect(css).toMatch(/\.ui-select-option\[data-active="true"\]\s*\{[^}]*box-shadow:\s*inset 3px 0/);
    expect(css).toMatch(/overflow-wrap:\s*anywhere/);
  });

  it("reports every invalid select and focuses the first in form order", () => {
    render(<form><Select required aria-label="First">{options}</Select><Select required aria-label="Second">{options}</Select><button>Speichern</button></form>);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(screen.getAllByRole("alert")).toHaveLength(2);
    expect(screen.getByRole("combobox", { name: "First" })).toHaveFocus();
  });

  it("does not steal focus from an earlier invalid native input", () => {
    render(<form><input required aria-label="First"/><Select required aria-label="Second">{options}</Select><button>Speichern</button></form>);
    screen.getByRole("textbox").focus();
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(screen.getByRole("alert")).toBeVisible();
    expect(screen.getByRole("textbox")).toHaveFocus();
  });

  it("updates after clicking the real reset button", async () => {
    render(<form><Select defaultValue="" aria-label="Haus">{options}</Select><button type="reset">Reset</button></form>);
    key("Enter"); key("ArrowDown"); key("Enter");
    await userEvent.click(screen.getByRole("button", { name: "Reset" }));
    await waitFor(() => expect(field()).toHaveTextContent("Alle Objekte"));
    expect(carrier()).toHaveValue("");
  });

  it("reads the reset value after the reset event's default action", async () => {
    render(<form><Select defaultValue="" aria-label="Haus">{options}</Select></form>);
    key("Enter"); key("ArrowDown"); key("Enter");
    await act(async () => {
      fireEvent(carrier().form!, new Event("reset", { bubbles: true }));
      // Browsers may drain microtasks before the reset event's default action.
      await Promise.resolve();
      carrier().selectedIndex = 0;
    });
    await waitFor(() => expect(field()).toHaveTextContent("Alle Objekte"));
  });

  it("clamps the active row when options shrink and never commits a missing index", () => {
    const changed = vi.fn();
    const { rerender } = render(<Select aria-label="Haus" onChange={changed}>{options}</Select>);
    key("End");
    rerender(<Select aria-label="Haus" onChange={changed}><option value="">Alle Objekte</option><option value="l">Lindenhof 3</option></Select>);
    expect(active()).toHaveTextContent("Lindenhof 3");
    key("Enter");
    expect(carrier()).toHaveValue("l");
    expect(changed).toHaveBeenCalledOnce();
  });

  it("follows live option mutations and refuses a stale commit before observation", async () => {
    const changed = vi.fn();
    render(<Select aria-label="Haus" onChange={changed}>{options}</Select>);
    key("End");
    carrier().length = 3;
    await waitFor(() => expect(active()).toHaveTextContent("Lindenhof 3"));
    expect(screen.getAllByRole("option")).toHaveLength(3);
    carrier().length = 1;
    key("Enter");
    expect(carrier()).toHaveValue("");
    expect(changed).not.toHaveBeenCalled();
  });

  it("restores first invalid custom focus after a later native invalid control takes it", async () => {
    render(<form><Select required aria-label="First">{options}</Select><input required aria-label="Second"/><button>Speichern</button></form>);
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    screen.getByRole("textbox").focus();
    await waitFor(() => expect(field()).toHaveFocus());
  });

  it("ignores group heading and list background clicks inside a wrapping label", async () => {
    render(<label>Haus<Select><optgroup label="Nord"><option>A</option></optgroup></Select></label>);
    key("Enter");
    await userEvent.click(screen.getByText("Nord"));
    expect(screen.getByRole("listbox")).toBeVisible();
    await userEvent.click(screen.getByRole("listbox"));
    expect(screen.getByRole("listbox")).toBeVisible();
  });

  it("forwards button props and lets the caller cancel keyboard handling", () => {
    const onFocus = vi.fn(); const onBlur = vi.fn(); const onClick = vi.fn();
    const onKeyDown = vi.fn((event: React.KeyboardEvent) => event.preventDefault());
    render(<Select aria-label="Haus" autoFocus title="Hinweis" aria-details="extra" data-testid="field" onFocus={onFocus} onBlur={onBlur} onClick={onClick} onKeyDown={onKeyDown}>{options}</Select>);
    expect(field()).toHaveFocus();
    expect(field()).toHaveAttribute("title", "Hinweis");
    expect(field()).toHaveAttribute("aria-details", "extra");
    expect(field()).toBe(screen.getByTestId("field"));
    expect(onFocus).toHaveBeenCalledOnce();
    key("Enter");
    expect(onKeyDown).toHaveBeenCalledOnce();
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.click(field());
    expect(onClick).toHaveBeenCalledOnce();
    field().blur();
    expect(onBlur).toHaveBeenCalledOnce();
  });

  it("lets a caller keep the list open on Escape inside a dialog", () => {
    render(<Dialog open><DialogContent><DialogTitle>Dialog</DialogTitle><DialogDescription>Auswahl</DialogDescription>
      <Select aria-label="Haus" onKeyDown={event => {
        if (event.key === "Escape") event.preventDefault();
      }}>{options}</Select>
    </DialogContent></Dialog>);
    key("Enter"); key("Escape");
    expect(screen.getByRole("listbox")).toBeVisible();
  });

  it("forwards pointer handlers on the trigger", () => {
    const down = vi.fn();
    const cancel = vi.fn();
    render(<Select aria-label="Haus" onPointerDown={down} onPointerCancel={cancel}>{options}</Select>);
    fireEvent.pointerDown(field(), { pointerType: "touch", button: 0 });
    fireEvent.pointerCancel(field());
    expect(down).toHaveBeenCalledOnce();
    expect(cancel).toHaveBeenCalledOnce();
  });

  it("tracks the trigger on scroll, keeping an eight pixel gap and closing if it leaves the scrollport", () => {
    const changed = vi.fn();
    render(<div style={{ overflow: "auto" }} data-testid="scrollport"><Select aria-label="Haus" onChange={changed}>{options}</Select></div>);
    const scrollport = screen.getByTestId("scrollport");
    const rect = (x: number, y: number, width: number, height: number) => new DOMRect(x, y, width, height);
    vi.spyOn(scrollport, "getBoundingClientRect").mockReturnValue(rect(0, 0, 400, 400));
    const position = vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(rect(20, 40, 100, 40));
    key("Enter"); key("ArrowDown");
    expect(screen.getByRole("listbox").style.top).toBe("88px");
    position.mockReturnValue(rect(30, 60, 100, 40));
    fireEvent.scroll(scrollport);
    expect(screen.getByRole("listbox").style.top).toBe("108px");
    position.mockReturnValue(rect(-200, 60, 100, 40));
    fireEvent.scroll(scrollport);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(changed).not.toHaveBeenCalled();
  });

  it.each([["further down", 74], ["out of the viewport", 5000]])("stays open and in place under the pointer when late content moved the trigger %s", (_where, top) => {
    render(<Select aria-label="Haus">{options}</Select>);
    const position = vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(new DOMRect(20, 40, 200, 40));
    key("Enter");
    const popup = screen.getByRole("listbox");
    const option = screen.getByRole("option", { name: "Lindenhof 3" });
    expect(popup.style.top).toBe("88px");
    // Rows that load above the field push it down without a scroll or a resize.
    position.mockReturnValue(new DOMRect(20, top, 200, 40));
    fireEvent.pointerMove(option, { pointerType: "mouse", clientX: 75, clientY: 100 });
    expect(active()).toBe(option);
    expect(popup).toBeInTheDocument();
    expect(popup.style.top).toBe("88px");
    fireEvent.pointerDown(option, { pointerType: "mouse", button: 0 });
    fireEvent.pointerUp(option, { pointerType: "mouse", button: 0 });
    expect(carrier()).toHaveValue("l");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("keeps list placement still during an option press and commits the pressed option", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    const position = vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(new DOMRect(20, 40, 200, 40));
    key("Enter");
    const popup = screen.getByRole("listbox");
    const first = screen.getByRole("option", { name: "Lindenhof 3" });
    const next = screen.getByRole("option", { name: "Ährenweg" });
    expect(popup.style.top).toBe("88px");
    fireEvent.pointerDown(first, { pointerType: "mouse", button: 0 });
    position.mockReturnValue(new DOMRect(20, 74, 200, 40));
    fireEvent.scroll(window);
    expect(popup.style.top).toBe("88px");
    fireEvent.pointerMove(next, { pointerType: "mouse", clientX: 75, clientY: 100 });
    expect(active()).toBe(first);
    fireEvent.pointerUp(next, { pointerType: "mouse", button: 0 });
    expect(carrier()).toHaveValue("l");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("chooses the filled release row when the list stays still", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const first = screen.getByRole("option", { name: "Lindenhof 3" });
    const next = screen.getByRole("option", { name: "Ährenweg" });
    fireEvent.pointerDown(first, { pointerType: "mouse", button: 0 });
    // A scroll or resize notification alone does not mean the list moved.
    fireEvent.scroll(window);
    fireEvent.resize(window);
    fireEvent.pointerMove(next, { pointerType: "mouse", clientX: 75, clientY: 100 });
    expect(active()).toBe(next);
    fireEvent.pointerUp(next, { pointerType: "mouse", button: 0 });
    expect(carrier()).toHaveValue("a");
  });

  it.each([false, true])("tracks a captured touch release and fill after movement (repositioned: %s)", moved => {
    render(<Select aria-label="Haus">{options}</Select>);
    const position = vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(new DOMRect(20, 40, 200, 40));
    key("Enter");
    const popup = screen.getByRole("listbox");
    vi.spyOn(popup, "getBoundingClientRect").mockReturnValue(new DOMRect(20, 88, 200, 200));
    const first = screen.getByRole("option", { name: "Lindenhof 3" });
    const next = screen.getByRole("option", { name: "Ährenweg" });
    Object.defineProperty(document, "elementFromPoint", { configurable: true, value: () => next });
    const touch = { pointerType: "touch", pointerId: 7, button: 0, clientX: 40, clientY: 100 };
    try {
      fireEvent.pointerDown(first, touch);
      if (moved) {
        position.mockReturnValue(new DOMRect(20, 74, 200, 40));
        fireEvent.resize(window);
      }
      fireEvent.pointerMove(first, { ...touch, clientY: 140 });
      expect(active()).toBe(moved ? first : next);
      fireEvent.pointerUp(first, { ...touch, clientY: 140 });
      expect(carrier()).toHaveValue(moved ? "l" : "a");
      fireEvent.click(document.body, { detail: 1 });
    } finally {
      Reflect.deleteProperty(document, "elementFromPoint");
    }
  });

  it.each(["background", "disabled"])("does not commit on release over %s in a stable list", target => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const popup = screen.getByRole("listbox");
    fireEvent.pointerDown(screen.getByRole("option", { name: "Lindenhof 3" }), { pointerType: "mouse", button: 0 });
    fireEvent.pointerUp(target === "background" ? popup : screen.getByRole("option", { name: "Historisch" }),
      { pointerType: "mouse", button: 0 });
    expect(carrier()).toHaveValue("");
    expect(popup).toBeVisible();
  });

  it("pins the pressed fill if the list scrolls during a mouse press", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const popup = screen.getByRole("listbox");
    const first = screen.getByRole("option", { name: "Lindenhof 3" });
    const next = screen.getByRole("option", { name: "Ährenweg" });
    Object.defineProperty(document, "elementFromPoint", { configurable: true, value: () => next });
    try {
      fireEvent.pointerDown(first, { pointerType: "mouse", button: 0 });
      popup.scrollTop = 42;
      fireEvent.scroll(popup);
      expect(active()).toBe(first);
      fireEvent.pointerMove(next, { pointerType: "mouse", clientX: 75, clientY: 100 });
      expect(active()).toBe(first);
      fireEvent.pointerUp(next, { pointerType: "mouse", button: 0 });
      expect(carrier()).toHaveValue("l");
    } finally {
      Reflect.deleteProperty(document, "elementFromPoint");
    }
  });

  it.each(["touch", "pen"])("consumes the compatibility mouse events after a %s selection, then allows a real click", async pointerType => {
    const clicked = vi.fn();
    const user = userEvent.setup();
    render(<><Select aria-label="Haus">{options}</Select><button onClick={clicked}>Darunter</button></>);
    field().focus();
    key("Enter");
    const popup = screen.getByRole("listbox");
    vi.spyOn(popup, "getBoundingClientRect").mockReturnValue(new DOMRect(20, 88, 200, 200));
    const row = screen.getByRole("option", { name: "Lindenhof 3" });
    Object.defineProperty(document, "elementFromPoint", { configurable: true, value: () => row });
    try {
      fireEvent.pointerDown(row, { pointerType, pointerId: 7, button: 0, clientX: 40, clientY: 100 });
      fireEvent.pointerUp(row, { pointerType, pointerId: 7, button: 0, clientX: 40, clientY: 100 });
      expect(carrier()).toHaveValue("l");
      expect(popup).not.toBeInTheDocument();
      const underneath = screen.getByRole("button", { name: "Darunter" });
      fireEvent.click(underneath, { detail: 0 });
      expect(clicked).toHaveBeenCalledOnce();
      if (fireEvent.mouseDown(underneath, { detail: 1 })) underneath.focus();
      fireEvent.mouseUp(underneath, { detail: 1 });
      fireEvent.click(underneath, { detail: 1 });
      expect(field()).toHaveFocus();
      expect(clicked).toHaveBeenCalledOnce();
      await user.click(underneath);
      expect(clicked).toHaveBeenCalledTimes(2);
      expect(underneath).toHaveFocus();
    } finally {
      Reflect.deleteProperty(document, "elementFromPoint");
    }
  });

  it.each(["scroll", "pointercancel"])("cancels the touch selection on %s", cancel => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const popup = screen.getByRole("listbox");
    vi.spyOn(popup, "getBoundingClientRect").mockReturnValue(new DOMRect(20, 88, 200, 200));
    const row = screen.getByRole("option", { name: "Lindenhof 3" });
    const touch = { pointerType: "touch", pointerId: 7, button: 0, clientX: 40, clientY: 100 };
    fireEvent.pointerDown(row, touch);
    if (cancel === "scroll") {
      popup.scrollTop = 42;
      fireEvent.scroll(popup);
    } else fireEvent.pointerCancel(row, touch);
    fireEvent.pointerUp(row, touch);
    fireEvent.click(row, { detail: 1 });
    expect(carrier()).toHaveValue("");
    expect(popup).toBeVisible();
  });

  it("cancels a press that leaves the list before release", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const popup = screen.getByRole("listbox");
    const option = screen.getByRole("option", { name: "Lindenhof 3" });
    fireEvent.pointerDown(option, { pointerType: "mouse", button: 0 });
    fireEvent.pointerLeave(popup, { pointerType: "mouse" });
    fireEvent.pointerUp(option, { pointerType: "mouse", button: 0 });
    fireEvent.click(option, { detail: 1 });
    expect(carrier()).toHaveValue("");
    expect(popup).toBeVisible();
  });

  it.each(["touch", "pen"])("cancels a captured %s pointer released outside the popup", pointerType => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const popup = screen.getByRole("listbox");
    vi.spyOn(popup, "getBoundingClientRect").mockReturnValue(new DOMRect(20, 88, 200, 200));
    const option = screen.getByRole("option", { name: "Lindenhof 3" });
    fireEvent.pointerDown(option, { pointerType, pointerId: 7, button: 0, clientX: 40, clientY: 100 });
    // Implicit capture delivers the release to the row despite the outside coordinates.
    fireEvent.pointerUp(option, { pointerType, pointerId: 7, button: 0, clientX: 250, clientY: 100 });
    expect(carrier()).toHaveValue("");
    expect(popup).toBeVisible();
  });

  it("commits only the pointer that began the press", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const popup = screen.getByRole("listbox");
    const option = screen.getByRole("option", { name: "Lindenhof 3" });
    fireEvent.pointerDown(option, { pointerType: "mouse", pointerId: 7, button: 0 });
    fireEvent.pointerUp(option, { pointerType: "mouse", pointerId: 8, button: 0 });
    expect(carrier()).toHaveValue("");
    expect(popup).toBeVisible();
    fireEvent.pointerUp(option, { pointerType: "mouse", pointerId: 7, button: 0 });
    expect(carrier()).toHaveValue("l");
  });

  it("opens under an ancestor that clips but has no box of its own", () => {
    // The work overview's workspace is `display: contents` with `overflow: hidden`: its rect is empty.
    render(<div data-testid="boxless"><Select aria-label="Haus">{options}</Select></div>);
    const boxless = screen.getByTestId("boxless");
    const computed = window.getComputedStyle.bind(window);
    // jsdom resolves neither property, so the ancestor's computed style is given here.
    vi.spyOn(window, "getComputedStyle").mockImplementation((element, pseudo) => element === boxless
      ? { display: "contents", overflow: "hidden", overflowX: "hidden", overflowY: "hidden" } as CSSStyleDeclaration
      : computed(element, pseudo));
    vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(new DOMRect(20, 40, 100, 40));
    key("Enter");
    fireEvent.scroll(window);
    fireEvent(window, new Event("resize"));
    expect(screen.getByRole("listbox")).toBeInTheDocument();
  });

  it.each([
    [360, 36, 288, 36, 288],
    [1280, 100, 433, 100, 433],
    [1280, 100, 150, 100, 200],
    [360, 210, 130, 140, 200],
    [360, 4, 350, 8, 344],
  ])("fits the list to its field in a %i px viewport at x=%i, width=%i", (viewport, left, fieldWidth, listLeft, listWidth) => {
    render(<Select aria-label="Haus">{options}</Select>);
    vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(new DOMRect(left, 40, fieldWidth, 44));
    const width = window.innerWidth;
    try {
      window.innerWidth = viewport;
      key("Enter");
      const list = screen.getByRole("listbox");
      expect(list.style.width).toBe(`${listWidth}px`);
      expect(list.style.left).toBe(`${listLeft}px`);
    } finally {
      window.innerWidth = width;
    }
  });

  it("keeps a phone filter list inside its column", () => {
    vi.stubGlobal("innerWidth", 360);
    render(<Select className="compact-filter" aria-label="Haus">{options}</Select>);
    vi.spyOn(field(), "getBoundingClientRect").mockReturnValue(new DOMRect(18, 40, 156, 44));
    key("Enter");
    expect(screen.getByRole("listbox").style.width).toBe("156px");
  });

  it("copies the open field's border, shape and inline padding to the list", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    field().style.border = "1px solid rgb(30, 70, 90)";
    field().style.borderRadius = "0px";
    field().style.paddingInlineStart = "8px";
    field().style.paddingInlineEnd = "8px";
    key("Enter");
    const list = screen.getByRole("listbox");
    expect(list.style.borderColor).toBe("rgb(30, 70, 90)");
    expect(list.style.borderRadius).toBe("0px");
    expect(list.style.getPropertyValue("--select-padding-start")).toBe("8px");
    expect(list.style.getPropertyValue("--select-padding-end")).toBe("8px");
  });

  it.each([
    // room below, rows, label top, expected list top (viewport height 800)
    [340, 8, 370, 452], // full list
    [295, 8, 420, 497], // shrink instead of flipping
    [130, 3, 590, 662], // all three fit
    [110, 3, 600, 472], // fewer than five must all fit
    [190, 8, 520, 212], // flip above the caption
    [190, 8, 140, 602], // even less space above the caption
  ])("places %i px of available space below %i choices with label at %i", (room, count, labelTop, top) => {
    const select = <Select id="haus">{Array.from({ length: count }, (_, i) => <option key={i}>{i}</option>)}</Select>;
    render(count === 3 ? <><label htmlFor="haus">Haus</label>{select}</> : <label>Haus{select}</label>);
    const trigger = field();
    vi.stubGlobal("innerHeight", 800);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(10, 744 - room, 200, 40);
      if (this.tagName === "LABEL") return new DOMRect(10, labelTop, 200, 60);
      if (this.getAttribute("role") === "listbox") return new DOMRect(10, 0, 200, Math.min(300, count * 40));
      if (this.getAttribute("role") === "option") return new DOMRect(10, Array.from(this.parentElement!.children).indexOf(this) * 40, 200, 40);
      return new DOMRect();
    });
    key("Enter");
    const list = screen.getByRole("listbox");
    expect(list.style.top).toBe(`${top}px`);
    if (top > labelTop) expect(list.style.maxHeight).toBe(`min(20rem, ${room}px)`);
  });

  it.each(["for", "wrapping", "labelledby", "legend", "beside"])("keeps the %s caption clear of a flipped list", kind => {
    const select = <Select id="house" aria-labelledby={kind === "labelledby" ? "caption" : undefined}>
      {Array.from({ length: 8 }, (_, i) => <option key={i}>{i}</option>)}
    </Select>;
    render(kind === "legend" ? <fieldset><legend data-testid="caption">Haus</legend><label>Suche<input type="search" /></label>{select}</fieldset>
      : kind === "wrapping" ? <label data-testid="caption">Haus{select}</label>
      : kind === "labelledby" ? <><span id="caption" data-testid="caption">Haus</span>{select}</>
      : <><label htmlFor="house" data-testid="caption">Haus</label>{select}</>);
    const trigger = field();
    const caption = screen.getByTestId("caption");
    vi.stubGlobal("innerHeight", 800);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(100, 554, 200, 40);
      if (this === caption) return kind === "beside" ? new DOMRect(10, 530, 80, 60) : new DOMRect(100, 480, 200, 20);
      if (this.getAttribute("role") === "listbox") return new DOMRect(100, 0, 200, 300);
      if (this.getAttribute("role") === "option") return new DOMRect(100, Array.from(this.parentElement!.children).indexOf(this) * 40, 200, 40);
      return new DOMRect();
    });
    key("Enter");
    expect(screen.getByRole("listbox").style.top).toBe(kind === "beside" ? "246px" : "172px");
  });

  it.each([360, 1280])("bounds a dialog list by the visible viewport at %i px", width => {
    vi.stubGlobal("innerWidth", width);
    vi.stubGlobal("innerHeight", 900);
    vi.stubGlobal("visualViewport", Object.assign(new EventTarget(), { width, height: 600, offsetLeft: 0, offsetTop: 0 }));
    render(<Dialog open><DialogContent><DialogTitle>Dialog</DialogTitle><DialogDescription>Auswahl</DialogDescription>
      <Select aria-label="Haus">{Array.from({ length: 8 }, (_, i) => <option key={i}>{i}</option>)}</Select>
    </DialogContent></Dialog>);
    const trigger = field();
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(30, 400, 280, 40);
      if (this.getAttribute("role") === "listbox") return new DOMRect(30, 0, 280, 300);
      if (this.getAttribute("role") === "option") return new DOMRect(30, Array.from(this.parentElement!.children).indexOf(this) * 40, 280, 40);
      return new DOMRect();
    });
    key("Enter");
    const list = screen.getByRole("listbox");
    expect(list.style.top).toBe("92px");
    expect(list.style.maxHeight).toBe("min(20rem, 384px)");
  });

  it("does not put an empty list outside the visible viewport when neither side has room", () => {
    vi.stubGlobal("innerHeight", 900);
    vi.stubGlobal("visualViewport", Object.assign(new EventTarget(), { width: 360, height: 160, offsetLeft: 0, offsetTop: 450 }));
    render(<fieldset><legend data-testid="legend">Haus</legend><Select aria-label="Haus">{options}</Select></fieldset>);
    const trigger = field();
    const legend = screen.getByTestId("legend");
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(30, 560, 280, 50);
      if (this === legend) return new DOMRect(30, 400, 280, 20);
      if (this.getAttribute("role") === "listbox") return new DOMRect(30, 0, 280, 200);
      return new DOMRect();
    });
    key("Enter");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });

  function limitedSpace(room: number, heights: number[]) {
    vi.stubGlobal("innerHeight", 800);
    vi.stubGlobal("visualViewport", Object.assign(new EventTarget(), { width: 360, height: 40 + 32 + room * 2, offsetLeft: 0, offsetTop: 450 }));
    const trigger = field();
    vi.spyOn(HTMLElement.prototype, "clientTop", "get").mockReturnValue(1);
    return vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(30, 466 + room, 280, 40);
      if (this.getAttribute("role") === "listbox") return new DOMRect(30, 0, 280, 2 + heights.reduce((total, height) => total + height, 0));
      if (this.getAttribute("role") === "option") {
        const index = Number(this.dataset.index);
        const list = this.closest<HTMLElement>('[role="listbox"]')!;
        return new DOMRect(30, 1 + heights.slice(0, index).reduce((total, height) => total + height, 0) - list.scrollTop, 280, heights[index]);
      }
      return new DOMRect();
    });
  }

  it.each([[43, false], [44, false], [62, true]])("requires space for the tall initial row and both borders (%i px)", (room, opens) => {
    render(<Select aria-label="Haus">{options}</Select>);
    limitedSpace(room, [60, 42, 42, 42, 42]);
    key("Enter");
    expect(field()).toHaveAttribute("aria-expanded", String(opens));
  });

  it("measures the tallest initially visible choice even when the first row fits", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    limitedSpace(64, [42, 80, 42, 42, 42]);
    key("Enter");
    expect(field()).toHaveAttribute("aria-expanded", "false");
  });

  it("measures the selected row when it is scrolled into the initial view", () => {
    render(<Select aria-label="Haus" defaultValue="b">{options}</Select>);
    limitedSpace(64, [42, 42, 42, 42, 90]);
    key("Enter");
    expect(field()).toHaveAttribute("aria-expanded", "false");
  });

  it("opens for a short selected row when a taller early row is outside the initial view", () => {
    render(<Select aria-label="Haus" defaultValue="b">{options}</Select>);
    limitedSpace(44, [90, 42, 42, 42, 42]);
    key("Enter");
    expect(field()).toHaveAttribute("aria-expanded", "true");
    expect(active()).toHaveTextContent("Amselweg");
  });

  // A long label (on a phone: a lease of a long property, unit and name) makes a row taller than the list ever gets
  // (20rem: here 300 px between both borders), so no placement of the list can show that row whole.
  function cappedList(room: number, heights: number[]) {
    const rects = limitedSpace(room, heights);
    const original = rects.getMockImplementation()!;
    rects.mockImplementation(function (this: HTMLElement) {
      const rect = original.call(this);
      return this.getAttribute("role") === "listbox" ? new DOMRect(rect.x, rect.y, rect.width, Math.min(rect.height, 302)) : rect;
    });
  }

  it.each([
    ["between short rows", 320, [42, 400, 42, 42, 42]],
    ["in every row", 320, [400, 400, 400, 400, 400]],
    ["in a shallow viewport", 64, [42, 400, 42, 42, 42]],
  ])("opens with a row taller than the list %s", (_case, room, heights) => {
    render(<Select aria-label="Haus">{options}</Select>);
    cappedList(room, heights);
    fireEvent.pointerDown(field(), { pointerType: "mouse", button: 0 });
    expect(field()).toHaveAttribute("aria-expanded", "true");
  });

  it("shows the start of a chosen row that is taller than the list", () => {
    render(<Select aria-label="Haus" defaultValue="b">{options}</Select>);
    cappedList(320, [42, 42, 42, 42, 400]);
    key("Enter");
    expect(screen.getByRole("listbox").scrollTop).toBe(168);
  });

  it.each([["ArrowDown", "l", "Lindenhof 3"], ["ArrowUp", "", "Alle Objekte"], ["Home", "", "Alle Objekte"], ["End", "b", "Amselweg"], ["PageUp", "", "Alle Objekte"], ["PageDown", "b", "Amselweg"]])("commits and announces %s when there is no space to open", (name, value, label) => {
    const changed = vi.fn();
    render(<Select aria-label="Haus" defaultValue={name === "ArrowDown" ? "" : "l"} onChange={changed}>{options}</Select>);
    limitedSpace(30, [42, 42, 42, 42, 42]);
    field().focus();
    key(name);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(carrier()).toHaveValue(value);
    expect(field()).toHaveTextContent(label);
    expect(document.querySelector('[aria-live="polite"]')).toHaveTextContent(label);
    expect(changed).toHaveBeenCalledOnce();
    expect(field()).toHaveFocus();
  });

  it("commits the matching typeahead choice when the list cannot open", () => {
    const changed = vi.fn();
    render(<Select aria-label="Haus" onChange={changed}>{options}</Select>);
    limitedSpace(30, [42, 42, 42, 42, 42]);
    key("a");
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(carrier()).toHaveValue("a");
    expect(document.querySelector('[aria-live="polite"]')).toHaveTextContent("Ährenweg");
    key("m");
    expect(carrier()).toHaveValue("b");
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it.each(["mouse", "Enter", " "])("retries %j within the nearest scrollable ancestor only", method => {
    render(<div data-testid="outer" style={{ overflowY: "auto" }}>
      <div data-testid="inner" style={{ overflowY: "auto" }}><Select aria-label="Haus">{options}</Select></div>
    </div>);
    const trigger = field();
    const outer = screen.getByTestId("outer");
    const inner = screen.getByTestId("inner");
    for (const element of [outer, inner]) {
      Object.defineProperties(element, { clientTop: { value: 0 }, clientHeight: { value: 100 }, scrollHeight: { value: 500 } });
      element.scrollTop = 100;
    }
    const rects = limitedSpace(30, [42, 42, 42, 42, 42]);
    const original = rects.getMockImplementation()!;
    rects.mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(30, 596 - inner.scrollTop, 280, 40);
      if (this === inner || this === outer) return new DOMRect(20, 466, 300, 100);
      return original.call(this);
    });
    const scrollIntoView = vi.fn();
    Object.defineProperty(trigger, "scrollIntoView", { value: scrollIntoView });
    if (method === "mouse") fireEvent.pointerDown(trigger, { pointerType: "mouse", button: 0 });
    else { trigger.focus(); key(method); }
    expect(scrollIntoView).not.toHaveBeenCalled();
    expect(inner.scrollTop).toBe(130);
    expect(outer.scrollTop).toBe(100);
    expect(screen.getByRole("listbox")).toBeVisible();
    expect(trigger).toHaveFocus();
    expect(carrier()).toHaveValue("");
  });

  it("tries the end of the nearest scrollport when its start cannot be reached", () => {
    render(<div data-testid="scroller" style={{ overflowY: "auto" }}><Select aria-label="Haus">{options}</Select></div>);
    const trigger = field();
    const scroller = screen.getByTestId("scroller");
    let scrollTop = 100;
    Object.defineProperties(scroller, {
      clientTop: { value: 0 }, clientHeight: { value: 100 }, scrollHeight: { value: 200 },
      scrollTop: { get: () => scrollTop, set: (value: number) => { scrollTop = Math.max(0, Math.min(value, 100)); } },
    });
    const rects = limitedSpace(30, [42, 42, 42, 42, 42]);
    const original = rects.getMockImplementation()!;
    rects.mockImplementation(function (this: HTMLElement) {
      if (this === trigger) return new DOMRect(30, 596 - scrollTop, 280, 40);
      if (this === scroller) return new DOMRect(20, 466, 300, 100);
      return original.call(this);
    });
    fireEvent.pointerDown(trigger, { pointerType: "mouse", button: 0 });
    expect(scrollTop).toBe(70);
    expect(screen.getByRole("listbox")).toBeVisible();
    expect(carrier()).toHaveValue("");
  });

  it.each(["mouse", "Enter", " "])("keeps the document and app shell still when %j cannot open the list", method => {
    render(<div className="app-layout" data-testid="shell" style={{ overflowY: "auto" }}><Select aria-label="Haus">{options}</Select></div>);
    const shell = screen.getByTestId("shell");
    Object.defineProperties(shell, { clientTop: { value: 0 }, clientHeight: { value: 100 }, scrollHeight: { value: 500 } });
    const trigger = field();
    limitedSpace(30, [42, 42, 42, 42, 42]);
    const scrollIntoView = vi.fn();
    Object.defineProperty(trigger, "scrollIntoView", { value: scrollIntoView });
    if (method === "mouse") fireEvent.pointerDown(trigger, { pointerType: "mouse", button: 0 });
    else key(method);
    expect(scrollIntoView).not.toHaveBeenCalled();
    expect(shell.scrollTop).toBe(0);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(carrier()).toHaveValue("");
  });

  it.each(["wheel", "scrollbar"])("updates keyboard-opened rows after %s scrolling under a stationary pointer", method => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const list = screen.getByRole("listbox");
    const next = screen.getByRole("option", { name: "Lindenhof 3" });
    const hit = vi.fn((): Element => next);
    Object.defineProperty(document, "elementFromPoint", { configurable: true, value: hit });
    try {
      if (method === "wheel") fireEvent.wheel(list, { clientX: 75, clientY: 100, deltaY: 42 });
      else fireEvent.pointerDown(list, { pointerType: "mouse", clientX: 75, clientY: 100 });
      list.scrollTop = 42;
      fireEvent.scroll(list);
      expect(hit).toHaveBeenCalledWith(75, 100);
      expect(active()).toBe(next);
      expect(carrier()).toHaveValue("");
      hit.mockReturnValue(document.body);
      fireEvent.scroll(list);
      expect(active()).toBe(next);
      key("End");
      fireEvent.scroll(list);
      expect(active()).toHaveTextContent("Amselweg");
    } finally {
      Reflect.deleteProperty(document, "elementFromPoint");
    }
  });

  it("moves the single active state on pointer movement without changing selection", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const selected = screen.getByRole("option", { name: "Alle Objekte" });
    const other = screen.getByRole("option", { name: "Lindenhof 3" });
    expect(selected).toHaveAttribute("data-active", "true");
    fireEvent.pointerMove(other, { pointerType: "mouse" });
    expect(selected).toHaveAttribute("aria-selected", "true");
    expect(selected).toHaveAttribute("data-active", "false");
    expect(other).toHaveAttribute("data-active", "true");
    expect(other).toHaveAttribute("aria-selected", "false");
    key("ArrowDown");
    expect(other).toHaveAttribute("data-active", "false");
    expect(selected).toHaveAttribute("aria-selected", "true");
  });

  it("forgets the pointer position when a form reset closes the list", async () => {
    render(<form><Select aria-label="Haus">{options}</Select></form>);
    const hover = () => fireEvent.pointerMove(screen.getByRole("option", { name: "Ährenweg" }),
      { pointerType: "mouse", clientX: 75, clientY: 100 });
    key("Enter");
    hover();
    await act(async () => carrier().form!.reset());
    await waitFor(() => expect(field()).toHaveAttribute("aria-expanded", "false"));
    key("Enter");
    hover();
    expect(active()).toHaveTextContent("Ährenweg");
  });

  it("tracks the row under a stationary pointer on list scroll, keeping keyboard ownership until actual pointer movement", () => {
    render(<Select aria-label="Haus">{options}</Select>);
    key("Enter");
    const list = screen.getByRole("listbox");
    const linden = screen.getByRole("option", { name: "Lindenhof 3" });
    const aehren = screen.getByRole("option", { name: "Ährenweg" });
    const amsel = screen.getByRole("option", { name: "Amselweg" });
    const hit = vi.fn((): Element => aehren.firstElementChild!);
    Object.defineProperty(document, "elementFromPoint", { configurable: true, value: hit });
    try {
      fireEvent.pointerMove(linden, { pointerType: "mouse", clientX: 75, clientY: 100 });
      expect(active()).toBe(linden);
      list.scrollTop = 42;
      fireEvent.scroll(list);
      expect(hit).toHaveBeenCalledWith(75, 100);
      expect(active()).toBe(aehren);
      expect(carrier()).toHaveValue("");
      key("End");
      fireEvent.scroll(list);
      fireEvent.pointerMove(aehren, { pointerType: "mouse", clientX: 75, clientY: 100 });
      expect(active()).toBe(amsel);
      fireEvent.pointerDown(aehren, { pointerType: "mouse", clientX: 75, clientY: 100 });
      expect(active()).toBe(aehren);
      expect(carrier()).toHaveValue("");
      fireEvent.pointerMove(linden, { pointerType: "mouse", clientX: 76, clientY: 100 });
      expect(active()).toBe(linden);
      fireEvent.pointerLeave(list, { pointerType: "mouse", clientX: 10, clientY: 100 });
      fireEvent.scroll(list);
      expect(active()).toBe(linden);
    } finally {
      Reflect.deleteProperty(document, "elementFromPoint");
    }
  });

  it.each([
    [".ui-select", { position: "relative" }],
    [".ui-select > select", { appearance: "none", height: "0", "min-height": "0", "margin-inline-end": "calc(1em + 8px + 12px)" }],
    [".ui-select-trigger", { gap: "8px" }],
    [".ui-select-option", { gap: "8px", "padding-inline": "var(--select-padding-start) var(--select-padding-end)" }],
    [".ui-select-list::-webkit-scrollbar", { width: "10px" }],
    [".ui-select-list", { "box-sizing": "border-box" }],
  ] as const)("keeps sizing declarations for %s", (selector, expected) => {
    const declarations: Record<string, string> = {};
    postcss.parse(css).walkRules(selector, rule => {
      rule.walkDecls(declaration => { declarations[declaration.prop] = declaration.value; });
    });
    expect(declarations).toMatchObject(expected);
  });

  it("forwards focus to the visible button", () => {
    const ref = createRef<HTMLButtonElement>();
    render(<Select ref={ref} aria-label="Haus">{options}</Select>);
    ref.current!.focus();
    expect(field()).toHaveFocus();
  });
});

it("omits the check mark when only an unavailable placeholder remains", () => {
  render(<Select aria-label="Haus" value=""><option disabled value="">Keine Objekte</option></Select>);
  key("ArrowDown");
  expect(screen.getByRole("option").querySelector("svg")).toBeNull();
});
