import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useConfirm } from "./useConfirm";
import { ConfirmProvider } from "./confirm-dialog";
import { ListState } from "./list-state";
import { Notice } from "./notice";
import { MonthSelect } from "./month-select";
import { DataTable } from "./table";
import { chooseOption } from "../../test/select";

it("labels new rows from headings, respecting spans, overrides and actions", async () => {
  const view = (count: number) => <DataTable>
    <thead><tr><th>Name</th><th>Ort</th><th>Tag</th><th /></tr></thead>
    <tbody>{Array.from({ length: count }, (_, i) => <tr key={i}>
      <td colSpan={2}>Ada</td><td data-label={i ? undefined : "Datum"}>Heute</td><td>Aktion</td>
    </tr>)}</tbody>
  </DataTable>;
  const { rerender } = render(view(1));
  rerender(view(2));
  await Promise.resolve();
  expect(screen.getAllByRole("cell").map(cell => cell.dataset.label ?? cell.dataset.header)).toEqual(["Name", "Datum", undefined, "Name", "Tag", undefined]);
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
    expect(within(dialog).getByText("Löschen")).toHaveClass("btn--danger");
    if (action === "Escape") fireEvent.keyDown(document, { key: action });
    else fireEvent.click(within(dialog).getByText(action));
    await Promise.resolve();
    expect(result).toHaveBeenLastCalledWith(action === "Löschen");
  }
});

it.each([["info","note"], ["success","status"], ["warning","note"], ["error","alert"]] as const)("announces %s", (tone, role) => {
  render(<Notice tone={tone}>Nachricht</Notice>);
  expect(screen.getByRole(role)).toHaveTextContent("Nachricht");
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

it("displays names while submitting month numbers", () => {
  const change = vi.fn();
  render(<MonthSelect label="Monat" value="1" onChange={event => change(event.target.value)} />);
  expect(screen.getByRole("combobox")).toHaveTextContent("Januar");
  chooseOption(screen.getByRole("combobox"), "12");
  expect(change).toHaveBeenCalledWith("12");
});
