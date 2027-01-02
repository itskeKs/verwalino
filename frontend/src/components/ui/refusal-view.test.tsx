import { useState, type FormEvent } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Notice } from "./notice";
import { withRefusalView } from "../../test/refusalView";

withRefusalView();

const scroll = vi.fn();
beforeEach(() => {
  scroll.mockClear();
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scroll });
});
afterEach(() => { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); });

type Answer = { message?: string; saved?: boolean; field?: boolean };
let answer: (result: Answer) => void;

/** A form whose general refusal stands at its top, far above the button that is pressed. */
function Form({ local }: { local?: Answer }) {
  const [state, setState] = useState<Answer>({});
  const [other, setOther] = useState("");
  function save(event?: FormEvent) {
    event?.preventDefault();
    if (local) { setState({ ...local }); return; }
    setState({});
    void new Promise<Answer>(resolve => { answer = resolve; }).then(setState);
  }
  return <main>
    {other && <p role="alert">{other}</p>}
    <button type="button" onClick={() => setOther("Liste nicht geladen.")}>Neu laden</button>
    <button type="button">Details</button>
    <form onSubmit={save}>
      {state.message && !state.field && <Notice tone="error">{state.message}</Notice>}
      <label>Betrag<input aria-invalid={state.field || undefined} aria-describedby={state.field ? "why" : undefined} /></label>
      {state.field && <span id="why" role="alert">{state.message}</span>}
      <label>Notiz<input /></label>
      <button>Anlegen</button>
      <button type="button">Abbrechen</button>
      {state.saved && <Notice tone="success">Gespeichert.</Notice>}
    </form>
    <button type="button" onClick={() => save()}>Berechnen</button>
  </main>;
}
const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve)); });
const press = (name: string) => userEvent.click(screen.getByRole("button", { name }));

it("brings the refusal of a submit into view, stated at once", async () => {
  render(<Form local={{ message: "Bitte einen Mieter wählen." }} />);
  await press("Anlegen");
  await settle();
  expect(scroll.mock.contexts).toEqual([screen.getByRole("alert")]);
  expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
});

it("puts the focus on the refused field and shows the message at it", async () => {
  render(<Form local={{ message: "Bitte einen gültigen Betrag eingeben.", field: true }} />);
  await press("Anlegen");
  await settle();
  expect(screen.getByLabelText("Betrag")).toHaveFocus();
  expect(scroll.mock.contexts).toEqual([screen.getByRole("alert")]);
});

it("shows it again when the same submit is refused with the same words", async () => {
  render(<Form local={{ message: "Bitte einen Mieter wählen." }} />);
  await press("Anlegen"); await settle();
  await press("Anlegen"); await settle();
  expect(scroll).toHaveBeenCalledTimes(2);
});

it.each(["Anlegen", "Berechnen"])("waits for the answer of the server after „%s“", async button => {
  render(<Form />);
  await press(button); await settle();
  expect(scroll).not.toHaveBeenCalled();
  await act(async () => answer({ message: "Der Zeitraum ist gesperrt." }));
  await settle();
  expect(scroll.mock.contexts).toEqual([screen.getByRole("alert")]);
});

it("does not take the focus from a control the user went on to", async () => {
  render(<Form />);
  await press("Anlegen");
  screen.getByLabelText("Notiz").focus();
  await act(async () => answer({ message: "Betrag zu hoch.", field: true }));
  await settle();
  expect(screen.getByLabelText("Notiz")).toHaveFocus();
  expect(scroll).toHaveBeenCalledTimes(1);
});

it("leaves the page alone when nobody pressed anything, after a save and after the next edit", async () => {
  const { rerender } = render(<main />);
  rerender(<main><Notice tone="error">Die Liste konnte nicht geladen werden.</Notice></main>);
  await settle();
  expect(scroll).not.toHaveBeenCalled();
  rerender(<Form />);
  await press("Anlegen");
  await act(async () => answer({ saved: true }));
  await settle();
  const late = document.createElement("p");
  late.setAttribute("role", "alert"); late.textContent = "Später";
  document.body.append(late);
  await settle();
  late.remove();
  await press("Anlegen");
  fireEvent.input(screen.getByLabelText("Notiz"), { target: { value: "x" } });
  await act(async () => answer({ message: "Der Zeitraum ist gesperrt." }));
  await settle();
  expect(scroll).not.toHaveBeenCalled();
});

it("does not mistake an older message elsewhere for the answer", async () => {
  render(<Form />);
  await press("Neu laden"); await settle();
  scroll.mockClear();
  await press("Anlegen"); await settle();
  expect(scroll).not.toHaveBeenCalled();
  await act(async () => answer({ message: "Der Zeitraum ist gesperrt." }));
  await settle();
  expect(scroll.mock.contexts).toEqual([screen.getByText("Der Zeitraum ist gesperrt.").closest("[role=alert]")]);
});

/** A message of its own, such as a load or a poll that fails: nothing the user pressed asked for it. */
async function unrelated() {
  const message = document.createElement("p");
  message.setAttribute("role", "alert"); message.textContent = "Stand nicht geladen.";
  document.body.append(message);
  await settle();
  message.remove();
}

it.each([
  ["a key", () => fireEvent.keyDown(document.body, { key: "Tab" })],
  ["a pointer press", () => fireEvent.pointerDown(document.body)],
  ["the wheel", () => fireEvent.wheel(document.body)],
  ["a touch", () => fireEvent.touchStart(document.body)],
])("leaves the page alone for a message after %s that followed a press without an answer", async (_, goOn) => {
  render(<Form />);
  await press("Details"); await settle();
  goOn();
  await unrelated();
  expect(scroll).not.toHaveBeenCalled();
});

it("leaves the page alone for a message that comes long after a press without an answer", async () => {
  render(<Form />);
  await press("Details"); await settle();
  const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 10_001);
  await unrelated();
  clock.mockRestore();
  expect(scroll).not.toHaveBeenCalled();
});

it("brings the refusal into view when the form is sent with Enter", async () => {
  render(<Form local={{ message: "Bitte einen Mieter wählen." }} />);
  await userEvent.type(screen.getByLabelText("Notiz"), "x{Enter}");
  await settle();
  expect(scroll.mock.contexts).toEqual([screen.getByRole("alert")]);
});

it.each([
  ["pressed", () => fireEvent.pointerDown(screen.getByRole("button", { name: "Anlegen" }))],
  ["tapped", () => { const button = screen.getByRole("button", { name: "Anlegen" }); fireEvent.pointerDown(button); fireEvent.touchStart(button); }],
])("brings the refusal into view when the button was %s a second time while the answer was on its way", async (_, again) => {
  render(<Form />);
  await press("Anlegen");
  again();
  await act(async () => { answer({ message: "Bitte einen Mieter wählen." }); });
  await settle();
  expect(scroll.mock.contexts).toEqual([screen.getByRole("alert")]);
});

it("leaves the page alone when another button of the same form is pressed while the answer is on its way", async () => {
  render(<Form />);
  await press("Anlegen");
  fireEvent.pointerDown(screen.getByRole("button", { name: "Abbrechen" }));
  await act(async () => { answer({ message: "Bitte einen Mieter wählen." }); });
  await settle();
  expect(scroll).not.toHaveBeenCalled();
});
