import { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import postcss from "postcss";
import { expect, it, vi } from "vitest";
import { useConfirm } from "./useConfirm";
import { ConfirmProvider } from "./confirm-dialog";
import { ListState } from "./list-state";
import { Notice } from "./notice";
import { MonthSelect } from "./month-select";
import { DataTable } from "./table";
import { chooseOption, nativeSelect } from "../../test/select";
import tableCss from "./table.css?raw";
import indexCss from "../../index.css?raw";

it("labels new rows from headings, respecting spans, overrides and actions", async () => {
  const view = (count: number) => <DataTable>
    <thead><tr><th colSpan={2}>Kontakt</th><th>Tag</th><th rowSpan={2}>Aktion</th><th /></tr>
      <tr><th>Name</th><th>Ort</th><th>Datum des Eintrags</th><th /></tr></thead>
    <tbody>{Array.from({ length: count }, (_, i) => <tr key={i}>
      <td colSpan={2}>Ada</td><td data-label={i ? undefined : "Datum"}>Heute</td><td data-label="">Aktion</td><td>Mehr</td>
    </tr>)}</tbody>
  </DataTable>;
  const { rerender } = render(view(1));
  rerender(view(2));
  await Promise.resolve();
  expect(screen.getAllByRole("cell").map(cell => cell.dataset.header)).toEqual([
    undefined, undefined, undefined, undefined,
    undefined, "Datum des Eintrags", undefined, undefined,
  ]);
  expect(screen.getAllByText("Heute")[0]).toHaveAttribute("data-label", "Datum");
  expect(screen.getAllByText("Aktion", { selector: "td" })[0]).toHaveAttribute("data-label", "");
});

it("names the table for assistive technology", () => {
  render(<DataTable aria-label="Miethistorie"><tbody><tr><td>A</td></tr></tbody></DataTable>);
  expect(screen.getByRole("table", { name: "Miethistorie" })).toHaveClass("data-table");
});

it("treats the row that only hosts a nested table as a frame, whatever the nested table is", () => {
  let frame = "";
  postcss.parse(tableCss).walkRules(rule => { if (rule.selector.includes(":only-child .data-table)")) frame = rule.selector; });
  render(<DataTable><tbody>
    <tr data-testid="record"><td>Anna</td><td>01.01.2023</td></tr>
    <tr data-testid="frame"><td colSpan={2}>
      <section><h3>Mietänderungen</h3><DataTable wide><tbody><tr data-testid="nested"><td>01.01.2024</td></tr></tbody></DataTable></section>
    </td></tr>
    <tr data-testid="plain"><td colSpan={2}>Gesamt</td></tr>
  </tbody></DataTable>);
  const frames = ["record", "frame", "plain", "nested"].filter(id => screen.getByTestId(id).matches(frame));
  expect(frames).toEqual(["frame"]);
});

it("stacks only a wide table up to 1024 px", () => {
  const { container } = render(<><DataTable wide><tbody><tr><td>A</td></tr></tbody></DataTable><DataTable><tbody><tr><td>B</td></tr></tbody></DataTable></>);
  expect([...container.querySelectorAll(".table-wrap")].map(wrap => wrap.classList.contains("table-wrap--wide"))).toEqual([true, false]);
});

it("resolves destructive confirmation on cancel, Escape and acceptance", async () => {
  const result = vi.fn();
  function Trigger() {
    const confirm = useConfirm();
    return <button onClick={() => void confirm({title: "Löschen?", description: "Der Eintrag entfällt.", action: "Löschen", destructive: true}).then(result)}>Start</button>;
  }
  render(<ConfirmProvider><Trigger /></ConfirmProvider>);
  for (const action of ["Abbrechen", "Escape", "Löschen"]) {
    fireEvent.click(screen.getByText("Start"));
    const dialog = screen.getByRole("dialog");
    expect(dialog.querySelector(".dialog-heading")).toHaveTextContent("Der Eintrag entfällt.");
    const first = dialog.querySelector(".dialog-footer button");
    expect(first).toHaveClass("btn--primary");
    expect(first).toHaveTextContent("Abbrechen");
    expect(within(dialog).getByText("Löschen")).toHaveClass("btn--danger");
    if (action === "Escape") fireEvent.keyDown(document, { key: action });
    else fireEvent.click(within(dialog).getByText(action));
    await Promise.resolve();
    expect(result).toHaveBeenLastCalledWith(action === "Löschen");
  }
});

it("breaks a long name in the title and the description of a confirmation like any other free text", () => {
  const name = "Vorderhausundseitenflügelgemeinschaftsanlage";
  function Trigger() {
    const confirm = useConfirm();
    return <button onClick={() => void confirm({ title: `${name} löschen?`, description: `${name} entfällt.`, action: "Löschen" })}>Start</button>;
  }
  render(<ConfirmProvider><Trigger /></ConfirmProvider>);
  fireEvent.click(screen.getByText("Start"));
  const dialog = screen.getByRole("dialog");
  expect([...dialog.querySelectorAll(".breakable-token")].map(token => token.textContent)).toEqual([name, name]);
  expect(dialog.querySelector(".break-words")).toBeNull();
});

it.each([["info","note"], ["success","status"], ["warning","note"], ["error","alert"]] as const)("announces %s", (tone, role) => {
  render(<Notice tone={tone}>Nachricht</Notice>);
  expect(screen.getByRole(role)).toHaveTextContent("Nachricht");
});

const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve));

it("brings a save confirmation into view once when it appears and leaves other notices where they are", async () => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    const { rerender } = render(<Notice tone="success">Gespeichert.</Notice>);
    await nextFrame();
    expect(scroll).not.toHaveBeenCalled();
    rerender(<Notice key="saved" tone="success" confirmation onClose={() => {}}>Gespeichert.</Notice>);
    await nextFrame();
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(scroll).toHaveBeenLastCalledWith({ block: "nearest" });
    expect(scroll.mock.contexts[0]).toBe(screen.getByRole("status"));
    rerender(<Notice key="saved" tone="success" confirmation onClose={() => {}}>Gespeichert.</Notice>);
    await nextFrame();
    expect(scroll).toHaveBeenCalledTimes(1);
    rerender(<Notice key="saved" tone="success" confirmation onClose={() => {}}>Erneut gespeichert.</Notice>);
    await nextFrame();
    expect(scroll).toHaveBeenCalledTimes(2);
  } finally {
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  }
});

const nextTask = () => new Promise(resolve => setTimeout(resolve));

it("lets a save confirmation be closed by its button and by the next edit of a field outside it", async () => {
  const close = vi.fn();
  render(<><input aria-label="Feld" /><Notice tone="success" confirmation onClose={close}>Gespeichert.</Notice></>);
  fireEvent.click(screen.getByRole("button", { name: "Schließen" }));
  expect(close).toHaveBeenCalledTimes(1);
  fireEvent.input(screen.getByLabelText("Feld"), { target: { value: "x" } });
  await waitFor(() => expect(close).toHaveBeenCalledTimes(2));
  fireEvent.change(screen.getByLabelText("Feld"), { target: { value: "y" } });
  await waitFor(() => expect(close).toHaveBeenCalledTimes(3));
  fireEvent.click(screen.getByLabelText("Feld"));
  await nextTask();
  expect(close).toHaveBeenCalledTimes(3);
});

it("closes a save confirmation only after the edit has been handled, so a controlled field keeps its keystroke", async () => {
  const close = vi.fn();
  const seen: number[] = [];
  render(<><input aria-label="Feld" /><Notice tone="success" confirmation onClose={close}>Gespeichert.</Notice></>);
  screen.getByLabelText("Feld").addEventListener("input", () => seen.push(close.mock.calls.length));
  fireEvent.input(screen.getByLabelText("Feld"), { target: { value: "x" } });
  await Promise.resolve(); // a native input event runs the microtasks between its listeners (the field's own handler is one)
  expect(seen).toEqual([0]);
  expect(close).not.toHaveBeenCalled();
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
});

it("hands the focus to the page heading when the close button of a notice takes it along", async () => {
  function Page() {
    const [open, setOpen] = useState(true);
    return <main><h1>Seite</h1>{open && <Notice tone="success" confirmation onClose={() => setOpen(false)}>Gespeichert.</Notice>}</main>;
  }
  render(<Page />);
  const button = screen.getByRole("button", { name: "Schließen" });
  button.focus();
  fireEvent.click(button);
  expect(screen.queryByRole("status")).toBeNull();
  await waitFor(() => expect(screen.getByRole("heading", { name: "Seite" })).toHaveFocus());
  expect(screen.getByRole("heading", { name: "Seite" })).toHaveAttribute("tabindex", "-1");
});

it("leaves the focus where it is when something else holds it after the notice closed", async () => {
  render(<main><h1>Seite</h1><button>Anderes</button><Notice tone="success" confirmation onClose={() => {}}>Gespeichert.</Notice></main>);
  fireEvent.click(screen.getByRole("button", { name: "Schließen" }));
  screen.getByRole("button", { name: "Anderes" }).focus();
  await new Promise(resolve => setTimeout(resolve));
  expect(screen.getByRole("button", { name: "Anderes" })).toHaveFocus();
});

it("gives a notice without a close handler no button and no listener", () => {
  const close = vi.fn();
  render(<><input aria-label="Feld" /><Notice tone="success">Gespeichert.</Notice><Notice tone="info" onClose={close}>Hinweis</Notice></>);
  expect(screen.getAllByRole("button", { name: "Schließen" })).toHaveLength(1);
  fireEvent.input(screen.getByLabelText("Feld"), { target: { value: "x" } });
  expect(close).not.toHaveBeenCalled();
});

it("offers the retry only to a page that hands one in", () => {
  const { rerender } = render(<ListState loading={false} error="Fehler" retry={() => {}} empty={null} />);
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeVisible();
  rerender(<ListState loading={false} error="Fehler" empty={null} />);
  expect(screen.getByRole("alert")).toHaveTextContent("Fehler");
  expect(screen.queryByRole("button")).toBeNull();
});

it("keeps loading, retry and empty actions mutually exclusive", () => {
  const retry = vi.fn();
  const view = (loading: boolean, error: string | null) => <ListState loading={loading} error={error} retry={retry} empty="Keine Personen vorhanden." action={<button>Anlegen</button>} />;
  const { rerender } = render(view(true, null));
  expect(screen.getByRole("status")).toHaveTextContent("Wird geladen …");
  rerender(view(false, "Fehler"));
  expect(screen.queryByText("Anlegen")).toBeNull();
  fireEvent.click(screen.getByText("Erneut laden"));
  expect(retry).toHaveBeenCalledOnce();
  rerender(view(false, null));
  expect(screen.getByText("Anlegen")).toBeVisible();
});

it("lets a container that owns its gap take the padding off an empty hint", () => {
  const { rerender } = render(<ListState loading={false} error={null} empty="Keine Einheiten vorhanden." />);
  expect(screen.getByText("Keine Einheiten vorhanden.")).toHaveClass("empty-hint");
  expect(screen.getByText("Keine Einheiten vorhanden.")).not.toHaveClass("empty-hint--flush");
  rerender(<ListState flush loading={false} error={null} empty="Keine Einheiten vorhanden." />);
  expect(screen.getByText("Keine Einheiten vorhanden.")).toHaveClass("empty-hint", "empty-hint--flush");
  let padding = "";
  postcss.parse(indexCss).walkRules(".empty-hint--flush", rule => rule.walkDecls("padding-block", decl => { padding = decl.value; }));
  expect(padding).toBe("0");
});

it("displays names while submitting month numbers", () => {
  const change = vi.fn();
  render(<MonthSelect label="Monat" value="1" onChange={event => change(event.target.value)} />);
  expect(screen.getByRole("combobox")).toHaveTextContent("Januar");
  chooseOption(screen.getByRole("combobox"), "12");
  expect(change).toHaveBeenCalledWith("12");
});

it("offers a leading empty choice only when the month may be left out or must be chosen on purpose", () => {
  const labels = () => Array.from(nativeSelect(screen.getByRole("combobox")).options, option => option.textContent);
  const { unmount } = render(<MonthSelect label="Monat" value="" onChange={() => undefined} />);
  expect(labels()[0]).toBe("Januar");
  unmount();
  const change = vi.fn();
  render(<MonthSelect label="Monat" emptyLabel="Bitte ausdrücklich wählen" value="" onChange={event => change(event.target.value)} />);
  expect(labels()).toEqual(["Bitte ausdrücklich wählen", "Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]);
  expect(nativeSelect(screen.getByRole("combobox"))).toHaveValue("");
  expect(screen.getByRole("combobox")).toHaveTextContent("Bitte ausdrücklich wählen");
  chooseOption(screen.getByRole("combobox"), "3");
  expect(change).toHaveBeenCalledWith("3");
});
