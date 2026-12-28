import { chooseOption } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DashboardPage } from "./DashboardPage";
import { FristenmonitorPage } from "./FristenmonitorPage";
import { getMyOrganization, getFristenContext, listTasks, listFristen, listPersons, listProperties } from "../api/endpoints";
import type { DeadlineItem, TaskPage } from "../api/types";

vi.mock("../api/endpoints", () => ({ getOrganizationQuota: vi.fn(async () => ({ plan: "unlimited" })), getMyOrganization: vi.fn(), getFristenContext: vi.fn(), listTasks: vi.fn(), listFristen: vi.fn(), listPersons: vi.fn(), listProperties: vi.fn() }));
// Offers one rental and one WEG scope and reports the chosen scope's type like the real selector does.
vi.mock("../components/AccountingScopeSelector", () => ({
  AccountingScopeSelector: ({ onChange }: { onChange: (id: string | null, scopeType?: string | null) => void }) => (
    <select aria-label="Abrechnungskreis" onChange={e => onChange(e.target.value || null, e.target.selectedOptions[0]?.dataset.type ?? null)}>
      <option value="">Wählen</option>
      <option value="rental" data-type="MIET">Mietkreis</option>
      <option value="weg" data-type="WEG">WEG-Kreis</option>
    </select>
  ),
}));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: null }) }));
afterEach(cleanup);
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(getFristenContext).mockResolvedValue({ requires_accounting_scope: false });
  vi.mocked(listTasks).mockResolvedValue({ items: [], next_offset: null });
  vi.mocked(getMyOrganization).mockResolvedValue({ name: "Testverwaltung" } as Awaited<ReturnType<typeof getMyOrganization>>);
  vi.mocked(listProperties).mockResolvedValue([{ id: "p1", name: "First" }, { id: "p2", name: "Second" }] as Awaited<ReturnType<typeof listProperties>>);
  vi.mocked(listPersons).mockResolvedValue([{}] as Awaited<ReturnType<typeof listPersons>>);
});
const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const item: DeadlineItem = { property_id: "property", kind: "BK_ABRECHNUNG", status: "OVERDUE", reference: "Altes Objekt", due_date: "2025-12-31", detail: "Abrechnung fehlt", is_statutory: true, is_provisional: false };
// The OFFENE_POSTEN rows of GET /api/fristen exactly as backend/app/engine/fristen.py emits them.
const noOverdueItems: DeadlineItem = { kind: "OFFENE_POSTEN", reference: "Ueberfaellige offene Posten", due_date: null, status: "OK", is_statutory: false, is_provisional: false, property_id: null, detail: "Keine ueberfaelligen offenen Posten." };
const overdueItems = (count: number): DeadlineItem => ({ ...noOverdueItems, status: "OVERDUE", detail: `${count} ueberfaellige(r) Posten (Mahnwesen pruefen).` });
const overdueCard = () => within(screen.getByRole("link", { name: /^Überfällige Posten/ }));
const expectNoAllClear = () => {
  expect(screen.queryAllByText(/alles im grünen Bereich|Alles erledigt|keine offenen Posten|Keine überfälligen oder fälligen|Alle fälligen Fristen sind erledigt|Keine Fristen vorhanden|Keine fälligen Vorgänge|Keine passenden Vorgänge|Kein Hausgeld im ausgewerteten Zeitraum/i)).toHaveLength(0);
};

it("keeps successful master counts and marks failed dashboard finance unavailable, including while loading", async () => {
  const request = deferred<DeadlineItem[]>();
  vi.mocked(listFristen).mockReturnValue(request.promise);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  expectNoAllClear();
  await act(async () => request.reject(new Error("Financial overview requires scope")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Financial overview requires scope");
  expectNoAllClear();
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Arbeitsübersicht$/);
  expect(screen.getByText("Testverwaltung", { exact: true })).toBeInTheDocument();
  expect(within(screen.getByRole("link", { name: /^Objekte/ })).getByText("2")).toBeInTheDocument();
  expect(within(screen.getByRole("link", { name: /^Person 1/ })).getByText("1")).toBeInTheDocument();
  for (const label of [/^Fristen überfällig/, /^Überfällige Posten/]) {
    expect(within(screen.getByRole("link", { name: label })).getByText("—")).toBeInTheDocument();
  }
});

it("does not invent missing financial counts or failed master counts", async () => {
  vi.mocked(listFristen).mockResolvedValue([]);
  vi.mocked(listProperties).mockRejectedValue(new Error("Properties unavailable"));
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  // The master data notice and the rent figures card both report the failed property list.
  await screen.findAllByRole("alert");
  expect(within(screen.getByRole("link", { name: /^Objekte/ })).getByText("—")).toBeInTheDocument();
  expect(within(screen.getByRole("link", { name: /^Überfällige Posten/ })).getByText("—")).toBeInTheDocument();
  expect(screen.queryByText("keine offenen Posten")).toBeNull();
  expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeInTheDocument();
});

it("shows no empty-list result while the task request is pending or after it failed", async () => {
  vi.mocked(listFristen).mockResolvedValue([]);
  const request = deferred<TaskPage>();
  vi.mocked(listTasks).mockReturnValue(request.promise);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  expect(await screen.findByText("Wird geladen …")).toBeInTheDocument();
  expectNoAllClear();
  await act(async () => request.reject(new Error("Aufgaben offline")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Aufgaben offline");
  expectNoAllClear();
  expect(screen.getByText("Kein Vorgang zum Anzeigen: Die Aufgaben konnten nicht geladen werden.")).toBeInTheDocument();
});

it("shows no empty-list result for deadlines or for a failed monitor behind the deadline filter", async () => {
  const request = deferred<DeadlineItem[]>();
  vi.mocked(listFristen).mockReturnValue(request.promise);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Fristen" }));
  expect(screen.getByText("Fristen werden geladen…")).toBeInTheDocument();
  expectNoAllClear();
  await act(async () => request.reject(new Error("Monitor offline")));
  expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent("Monitor offline");
  expectNoAllClear();
  expect(screen.getByText("Finanzielle Fristen sind derzeit nicht verfügbar.")).toBeInTheDocument();
});

it("shows no clear or empty result when the deadline monitor fails", async () => {
  const request = deferred<DeadlineItem[]>();
  vi.mocked(listFristen).mockReturnValue(request.promise);
  render(<FristenmonitorPage />);
  expectNoAllClear();
  await act(async () => request.reject(new Error("Scope required")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Scope required");
  expectNoAllClear();
});

it("hides the previous date's deadlines while loading and after failure", async () => {
  const next = deferred<DeadlineItem[]>();
  vi.mocked(listFristen).mockResolvedValueOnce([item]).mockReturnValueOnce(next.promise);
  render(<FristenmonitorPage />);
  await screen.findByText("Altes Objekt");
  fireEvent.change(screen.getByLabelText("Stichtag"), { target: { value: "2026-01-01" } });
  expect(screen.queryByText("Altes Objekt")).toBeNull();
  expect(screen.queryByText(/1 Frist\(en\)/)).toBeNull();
  await act(async () => next.reject(new Error("Scope expired")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Scope expired");
  expect(screen.queryByText("Altes Objekt")).toBeNull();
  expectNoAllClear();
});

it("ignores an obsolete response when reference dates change quickly", async () => {
  const old = deferred<DeadlineItem[]>();
  vi.mocked(listFristen).mockReturnValueOnce(old.promise).mockRejectedValueOnce(new Error("Current date unavailable"));
  render(<FristenmonitorPage />);
  fireEvent.change(screen.getByLabelText("Stichtag"), { target: { value: "2026-01-01" } });
  await screen.findByRole("alert");
  await act(async () => old.resolve([item]));
  expect(screen.getByRole("alert")).toHaveTextContent("Current date unavailable");
  expect(screen.queryByText("Altes Objekt")).toBeNull();
  expectNoAllClear();
});

it("preserves completed deadlines after a successful response", async () => {
  vi.mocked(listFristen).mockResolvedValue([noOverdueItems]);
  render(<FristenmonitorPage />);
  expect(await screen.findByText("Alle fälligen Fristen sind erledigt.")).toBeInTheDocument();
});

it("shows overdue open items with the overdue badge in the monitor", async () => {
  vi.mocked(listFristen).mockResolvedValue([overdueItems(33)]);
  render(<FristenmonitorPage />);
  const row = within(await screen.findByRole("row", { name: /Überfällige offene Posten/ }));
  expect(row.getByText("Überfällig", { exact: true })).toBeVisible();
  expect(row.queryByText("Fällig", { exact: true })).toBeNull();
});

it("shows 0 and the zero copy on a fresh organization without a scope", async () => {
  vi.mocked(listFristen).mockResolvedValue([noOverdueItems]);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  await screen.findByText("keine offenen Posten");
  expect(overdueCard().getByText("0")).toBeInTheDocument();
  expect(screen.queryByText("Für diesen Bereich nicht ausgewiesen")).toBeNull();
});

it("shows 0 for a rental scope that has no overdue items", async () => {
  vi.mocked(getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(listFristen).mockResolvedValue([noOverdueItems]);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Abrechnungskreis" }), "rental");
  await screen.findByText("keine offenen Posten");
  expect(listFristen).toHaveBeenLastCalledWith(expect.any(String), "rental");
  expect(overdueCard().getByText("0")).toBeInTheDocument();
  expect(screen.queryByText("Für diesen Bereich nicht ausgewiesen")).toBeNull();
});

it("keeps a WEG scope without overdue items as not reported instead of 0", async () => {
  vi.mocked(getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(listFristen).mockResolvedValue([noOverdueItems]);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Abrechnungskreis" }), "weg");
  await screen.findByText("Für diesen Bereich nicht ausgewiesen");
  expect(listFristen).toHaveBeenLastCalledWith(expect.any(String), "weg");
  expect(overdueCard().getByText("—")).toBeInTheDocument();
  expect(screen.queryByText("keine offenen Posten")).toBeNull();
});

it("shows 0 again after switching from a WEG scope to a rental scope", async () => {
  vi.mocked(getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(listFristen).mockResolvedValue([noOverdueItems]);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  const selector = await screen.findByRole("combobox", { name: "Abrechnungskreis" });
  chooseOption(selector, "weg");
  await screen.findByText("Für diesen Bereich nicht ausgewiesen");
  chooseOption(selector, "rental");
  await screen.findByText("keine offenen Posten");
  expect(overdueCard().getByText("0")).toBeInTheDocument();
});

it("shows the count of an OVERDUE row in a rental and in a WEG scope", async () => {
  vi.mocked(getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(listFristen).mockResolvedValue([overdueItems(33)]);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  const selector = await screen.findByRole("combobox", { name: "Abrechnungskreis" });
  for (const scope of ["rental", "weg"]) {
    chooseOption(selector, scope);
    await screen.findByText("Mahnwesen prüfen");
    expect(overdueCard().getByText("33")).toBeInTheDocument();
    expect(screen.queryByText("Für diesen Bereich nicht ausgewiesen")).toBeNull();
  }
});

it("reads the count from the text of an OVERDUE row only, never from an OK row", async () => {
  vi.mocked(listFristen).mockResolvedValue([{ ...noOverdueItems, detail: "Keine ueberfaelligen offenen Posten (Stand 2026-12-08)." }]);
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  await screen.findByText("keine offenen Posten");
  expect(overdueCard().getByText("0")).toBeInTheDocument();
  expect(overdueCard().queryByText("2026")).toBeNull();
});

it("marks both cards unavailable while no scope is chosen and the overview requires one", async () => {
  vi.mocked(getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  render(<MemoryRouter><DashboardPage /></MemoryRouter>);
  await screen.findByText("Finanzielle Fristen: Abrechnungskreis auswählen");
  for (const label of [/^Fristen überfällig/, /^Überfällige Posten/]) {
    const card = within(screen.getByRole("link", { name: label }));
    expect(card.getByText("—")).toBeInTheDocument();
    expect(card.getByText("Nicht verfügbar")).toBeInTheDocument();
  }
  expect(listFristen).not.toHaveBeenCalled();
  expectNoAllClear();
});
