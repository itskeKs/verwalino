import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import * as endpoints from "../api/endpoints";
import { DashboardPage } from "./DashboardPage";
import type { DeadlineItem, EconomicPlan, Property, Task } from "../api/types";
import { useDeploymentMode } from "../auth/useDeploymentMode";
vi.mock("../auth/useDeploymentMode");
vi.mock("../components/AccountingScopeSelector", () => ({
  AccountingScopeSelector: ({ onChange }: { onChange: (id: string | null, kind?: string, propertyId?: string) => void }) => (
    <select aria-label="Abrechnungskreis" onChange={event => {
      const option = event.target.selectedOptions[0];
      onChange(option.value || null, option.dataset.kind, option.dataset.property);
    }}>
      <option value="">Wählen</option>
      <option value="scope">Kreis</option>
      <option value="rental" data-kind="MIET" data-property="weg">Mietkreis</option>
      <option value="other" data-kind="WEG" data-property="other">Anderes WEG-Objekt</option>
      <option value="weg-read" data-kind="WEG" data-property="weg">WEG-Kreis</option>
    </select>
  ),
}));
const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1);
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const task: Task = { id: "task", organization_id: "org", created_by: "user", assigned_user_id: "user", title: "Morgen erledigen", note: "", due_date: iso(tomorrow), completed: false, property_id: null, unit_id: null, lease_agreement_id: null, property_name: null, unit_number: null, lease_label: null, assigned_user_name: "Anna", created_at: "2026-10-21", updated_at: "2026-10-21" };
function show(role = "CLERK") { return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><DashboardPage /></MemoryRouter></AuthCtx.Provider>); }
beforeEach(() => {
  vi.mocked(useDeploymentMode).mockReturnValue({ mode: "hosted", error: false, mailAvailable: false, legalDocuments: null });
  vi.spyOn(endpoints, "getOrganizationQuota").mockResolvedValue({ plan: "unlimited", usage: { storage_bytes: 0, properties: 0, units: 0, ai_budget_usd: "0" }, limits: { storage_bytes: null, upload_bytes: null, properties: null, units: null, ai_budget_usd: null } });
  vi.spyOn(endpoints, "getMyOrganization").mockResolvedValue({ id: "org", name: "Büro" });
  vi.spyOn(endpoints, "listProperties").mockResolvedValue([]);
  vi.spyOn(endpoints, "listPersons").mockResolvedValue([]);
  vi.spyOn(endpoints, "getFristenContext").mockResolvedValue({ requires_accounting_scope: false });
  vi.spyOn(endpoints, "listFristen").mockResolvedValue([]);
  vi.spyOn(endpoints, "listTasks").mockResolvedValue({ items: [task], next_offset: null });
  vi.spyOn(endpoints, "updateTask").mockResolvedValue({ ...task, completed: true });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
it("uses shared button styling for due-task actions including pagination", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [task], next_offset: 50 });
  show();
  const region = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  const next = await region.findByRole("button", { name: "Weitere Aufgaben" });
  expect(next).toHaveClass("btn");
  expect(region.getByRole("button", { name: "Aufgaben erneut laden" })).toHaveClass("btn");
  expect(screen.getByRole("button", { name: "Erledigen" })).toHaveClass("btn");
  fireEvent.click(next);
  expect(region.getByRole("button", { name: "Vorherige Aufgaben" })).toHaveClass("btn");
});
it("shows the organization separately above the work overview heading", async () => {
  vi.mocked(endpoints.getMyOrganization).mockResolvedValue({ id: "org", name: "Sabine Muster Hausverwaltung" });
  show();
  const heading = await screen.findByRole("heading", { name: /^Arbeitsübersicht$/ });
  expect(heading).toBeVisible();
  expect(screen.getByText("Sabine Muster Hausverwaltung").compareDocumentPosition(heading) & 4).toBeTruthy();
  expect(heading).not.toHaveTextContent("Sabine Muster Hausverwaltung");
});
it("names the read-only role as the top bar and the users page do", async () => {
  show("READ_ONLY");
  expect(await screen.findByText("Hinweis: Sie sind als „Lesender Benutzer“ angemeldet und können Daten nur ansehen.")).toBeVisible();
});
it("omits organization context until it is available", async () => {
  vi.mocked(endpoints.getMyOrganization).mockRejectedValue(new Error("offline"));
  show();
  expect(await screen.findByRole("heading", { name: /^Arbeitsübersicht$/ })).toBeVisible();
  expect(screen.queryByText("Büro")).toBeNull();
});
it("shows tomorrow through seven calendar days inclusive, and removes only after server success", async () => {
  show(); expect(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeVisible();
  const through = new Date(); through.setDate(through.getDate() + 7);
  expect(endpoints.listTasks).toHaveBeenCalledWith(expect.objectContaining({ completed: false, due_until: iso(through) }));
  fireEvent.click(screen.getByRole("button", { name: "Erledigen" }));
  await waitFor(() => expect(endpoints.updateTask).toHaveBeenCalledWith("task", { completed: true }));
  await waitFor(() => expect(screen.queryByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeNull());
});
it("does not call unscoped financial GET when explicit scope is required, independently loads counts and tasks", async () => {
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  show(); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(await screen.findByText("Finanzielle Fristen: Abrechnungskreis auswählen")).toBeVisible();
  expect(endpoints.listFristen).not.toHaveBeenCalled(); expect(endpoints.listProperties).toHaveBeenCalled();
  expect(screen.queryByText(/Alles erledigt/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Abrechnungskreis"), { target: { value: "scope" } });
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), "scope"));
});
it("retains authorized legacy unscoped financial overview", async () => {
  show(); await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), undefined));
  expect(screen.queryByText("Finanzielle Fristen sind derzeit nicht verfügbar.")).toBeNull();
});
it("does not convert context failure to false and retries it", async () => {
  vi.mocked(endpoints.getFristenContext).mockRejectedValueOnce(new Error("Kontext offline"));
  show(); expect(await screen.findByRole("alert")).toHaveTextContent("Kontext offline");
  expect(endpoints.listFristen).not.toHaveBeenCalled(); expect(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Fristen erneut laden" }));
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledTimes(1));
});
it.each(["READ_ONLY", "UNKNOWN"])("does not offer task completion for %s", async role => {
  show(role); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` }); expect(screen.queryByRole("button", { name: "Erledigen" })).toBeNull();
});
it("keeps failed task completion visible and permits retry", async () => {
  vi.mocked(endpoints.updateTask).mockRejectedValueOnce(new Error("offline"));
  show(); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` }); fireEvent.click(screen.getByRole("button", { name: "Erledigen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("offline"); expect(screen.getByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Erledigen" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeNull());
});
it("ignores an old unscoped legacy response after scope selection", async () => {
  let resolve!: (rows: Awaited<ReturnType<typeof endpoints.listFristen>>) => void;
  vi.mocked(endpoints.listFristen).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  show(); await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledTimes(1));
  fireEvent.change(screen.getByLabelText("Abrechnungskreis"), { target: { value: "scope" } });
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledTimes(2));
  resolve([{ kind: "OFFENE_POSTEN", status: "OVERDUE", due_date: null, reference: "Private alte Zeile", detail: "12", property_id: "p", is_statutory: true, is_provisional: false }]);
  await waitFor(() => expect(screen.queryByText("Private alte Zeile")).toBeNull());
});

it("does not display undated, completed or later tasks as due", async () => {
  const later = new Date(); later.setDate(later.getDate() + 8);
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [task,
    { ...task, id: "no-date", title: "Ohne Datum", due_date: null },
    { ...task, id: "done", title: "Schon erledigt", completed: true },
    { ...task, id: "later", title: "Später", due_date: iso(later) },
  ], next_offset: null });
  show(); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(screen.queryByText("Ohne Datum")).toBeNull(); expect(screen.queryByText("Schon erledigt")).toBeNull(); expect(screen.queryByText("Später")).toBeNull();
});
it("never treats malformed deadline context as legacy false", async () => {
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({} as never);
  show(); expect(await screen.findByRole("alert")).toHaveTextContent("Fristenkontext nicht verfügbar");
  expect(endpoints.listFristen).not.toHaveBeenCalled();
});
it("exposes due tasks as a separately named dashboard region", async () => {
  show();
  expect(await screen.findByRole("region", { name: "Fällige Aufgaben und Fristen" })).toBeVisible();
  expect(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeVisible();
});

it("shows hosted usage and a warning at exactly ninety percent for any member", async () => {
  vi.mocked(endpoints.getOrganizationQuota).mockResolvedValue({ plan: "free", usage: { storage_bytes: 1932735284, properties: 18, units: 180, ai_budget_usd: "0" }, limits: { storage_bytes: 2147483648, upload_bytes: 26214400, properties: 20, units: 200, ai_budget_usd: "0" } });
  show("READ_ONLY");
  const card = await screen.findByRole("region", { name: "Kontingent" });
  expect(card).toHaveTextContent("18 / 20");
  expect(card).toHaveTextContent("180 / 200");
  expect(card).toHaveTextContent("GiB");
  expect(card).toHaveTextContent("Ihr Kontingent ist zu mindestens 90 % belegt.");
});

it("skips selfhost quota requests without loading or failure messages", async () => {
  vi.mocked(useDeploymentMode).mockReturnValue({ mode: "selfhost", error: false, mailAvailable: false, legalDocuments: null });
  vi.mocked(endpoints.getOrganizationQuota).mockRejectedValue(new Error("offline"));
  show();
  expect(screen.queryByText("Kontingent wird geladen …")).toBeNull();
  await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(endpoints.getOrganizationQuota).not.toHaveBeenCalled();
  expect(screen.queryByText("Kontingent nicht verfügbar.")).toBeNull();
});

it("hides unlimited quotas and never reports failed hosted usage as zero", async () => {
  show(); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(screen.queryByRole("region", { name: "Kontingent" })).toBeNull();
  cleanup();
  vi.mocked(endpoints.getOrganizationQuota).mockRejectedValue(new Error("offline"));
  show();
  expect(await screen.findByText("Kontingent nicht verfügbar.")).toBeVisible();
  expect(screen.queryByText("0 / 20")).toBeNull();
});

const longName = "Wohnanlage am Kastanienhof mit historischem Vorderhaus und Gartenflügel";
const wegTask = {
  ...task, id: "hausgeld", title: "Hausgeld prüfen", property_id: "weg",
  property_name: longName, unit_id: "unit", unit_number: "Wohnung 04",
};
const currentYear = new Date().getFullYear();
function withHausgeld() {
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "WEG" } as Property]);
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [task, wegTask], next_offset: null });
  vi.spyOn(endpoints, "listEconomicPlans").mockResolvedValue([{
    id: "plan", property_id: "weg", status: "finalized", superseded_by_id: null,
    period_start: `${currentYear}-01-01`, period_end: `${currentYear}-12-31`,
  } as EconomicPlan]);
  return vi.spyOn(endpoints, "unitStatement").mockResolvedValue({
    open_items: [
      { period_year: currentYear, period_month: 1, payment_type: "HAUSGELD_VORSCHUSS", soll: "1500.00", ist: "265.44", open_amount: "1234.56", is_due: true, due_date: `${currentYear}-01-03` },
      { period_year: currentYear, period_month: 1, payment_type: "SONDERZAHLUNG", soll: "500.00", ist: "0.00", open_amount: "500.00", is_due: true, due_date: `${currentYear}-01-03` },
    ], owners: [], soll_total: "2000.00", ist_total: "265.44", balance: "1734.56", due_balance: "1734.56", not_yet_due_balance: "0.00",
  });
}

it("finds a long property name, narrows the queue and shows the selected unit's authorized Hausgeld", async () => {
  const statement = withHausgeld();
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  show();
  const search = await screen.findByRole("searchbox", { name: "Vorgänge suchen" });
  fireEvent.change(search, { target: { value: "gartenflügel" } });
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  expect(queue.queryByRole("button", { name: /Morgen erledigen/ })).toBeNull();
  fireEvent.click(await queue.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(dossier.getByText(longName)).toBeVisible();
  expect(dossier.getByText("Wohnung 04")).toBeVisible();
  const amounts = await dossier.findByRole("table", { name: /Hausgeld/ });
  expect(within(amounts).getAllByText("1.234,56 €")).toHaveLength(2);
  expect(within(amounts).queryByText("1.734,56 €")).toBeNull();
  expect(statement).toHaveBeenCalledWith("unit", `${currentYear}-01-01`, expect.any(String), "plan", undefined, expect.any(String));
  fireEvent.click(dossier.getByRole("button", { name: "Zurück zur Arbeitsübersicht" }));
  expect(screen.getByRole("searchbox", { name: "Vorgänge suchen" })).toHaveValue("gartenflügel");
  expect(screen.getByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ })).toHaveFocus();
});

it("keeps unavailable Hausgeld separate from a real zero and preserves a read-only next step", async () => {
  withHausgeld().mockRejectedValue(new Error("Zugriff verweigert"));
  show("READ_ONLY");
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(await dossier.findByRole("alert")).toHaveTextContent("Hausgeld nicht verfügbar");
  expect(dossier.queryByText("0,00 €")).toBeNull();
  expect(screen.queryByRole("button", { name: "Erledigen" })).toBeNull();
  expect(screen.getByRole("link", { name: "Aufgaben ansehen" })).toHaveAttribute("href", "/aufgaben?unit_id=unit");
});

it("searches beyond the first task page while retaining the assignee filter", async () => {
  vi.mocked(endpoints.listTasks).mockImplementation(async ({ offset = 0 } = {}) => offset === 0
    ? { items: Array.from({ length: 50 }, (_, index) => ({ ...task, id: `task-${index}` })), next_offset: 50 }
    : { items: [{ ...task, id: "last-task", title: "Langes Dachflächenfenster prüfen" }], next_offset: null });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Meine Aufgaben" }));
  fireEvent.change(screen.getByRole("searchbox", { name: "Vorgänge suchen" }), { target: { value: "dachflächenfenster" } });
  expect(await screen.findByRole("button", { name: /Akte öffnen: Langes Dachflächenfenster/ })).toBeVisible();
  expect(endpoints.listTasks).toHaveBeenCalledWith(expect.objectContaining({ assigned_user_id: "user", offset: 50 }));
});

it("requires a matching WEG read scope without blocking tasks when Fristen fails", async () => {
  const statement = withHausgeld();
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(endpoints.listFristen).mockRejectedValue(new Error("Fristen offline"));
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const selector = screen.getByLabelText("Abrechnungskreis");
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
  for (const value of ["rental", "other"]) {
    fireEvent.change(selector, { target: { value } });
    await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), value));
    expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
  }
  fireEvent.change(selector, { target: { value: "weg-read" } });
  await waitFor(() => expect(statement).toHaveBeenCalledWith("unit", expect.any(String), expect.any(String), "plan", "weg-read", expect.any(String)));
  expect(await screen.findByRole("table", { name: /Hausgeld/ })).toBeVisible();
});

it("keeps matches from completed pages if a later page fails and retries the same search", async () => {
  let fail = true;
  vi.mocked(endpoints.listTasks).mockImplementation(async ({ offset = 0 } = {}) => {
    if (offset === 0) return { items: [{ ...task, title: "Schlüssel abholen" }], next_offset: 50 };
    if (fail) throw new Error("Seite offline");
    return { items: [{ ...task, id: "final", title: "Schlüssel prüfen" }], next_offset: null };
  });
  show();
  const search = await screen.findByRole("searchbox", { name: "Vorgänge suchen" });
  fireEvent.change(search, { target: { value: "schlüssel" } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Seite offline");
  expect(screen.getByRole("button", { name: "Akte öffnen: Schlüssel abholen" })).toBeVisible();
  expect(screen.queryByText("Keine passenden Vorgänge.")).toBeNull();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Aufgaben erneut laden" }));
  expect(await screen.findByRole("button", { name: "Akte öffnen: Schlüssel prüfen" })).toBeVisible();
  expect(search).toHaveValue("schlüssel");
});

function phone() {
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
}
const yesterday = new Date(); yesterday.setDate(yesterday.getDate() - 1);
const overdueDeadline: DeadlineItem = {
  kind: "BK_ABRECHNUNG", reference: "Abrechnung 2025", due_date: iso(yesterday), status: "OVERDUE",
  detail: "Die Frist ist abgelaufen.", property_id: "weg", is_statutory: true, is_provisional: false,
};

it("says that deadlines are loading, not unavailable, while the monitor request is pending", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [], next_offset: null });
  let resolve!: (rows: DeadlineItem[]) => void;
  vi.mocked(endpoints.listFristen).mockReturnValue(new Promise(r => { resolve = r; }));
  show();
  expect(await screen.findByText("Fristen werden geladen…")).toBeVisible();
  expect(screen.queryByText("Finanzielle Fristen sind derzeit nicht verfügbar.")).toBeNull();
  expect(screen.queryByText("Keine fälligen Vorgänge.")).toBeNull();
  await act(async () => resolve([]));
  expect(await screen.findByText("Keine fälligen Vorgänge.")).toBeVisible();
});

it("opens a deadline as a record whose only next step is the deadline monitor", async () => {
  withHausgeld();
  vi.mocked(endpoints.listFristen).mockResolvedValue([overdueDeadline]);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Betriebskostenabrechnung/ }));
  const dossier = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(dossier.getByText("Abrechnung 2025")).toBeVisible();
  expect(dossier.getByText("Die Frist ist abgelaufen.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Fristenmonitor öffnen" })).toHaveAttribute("href", "/fristen");
  expect(screen.queryByRole("button", { name: "Erledigen" })).toBeNull();
  expect(endpoints.unitStatement).not.toHaveBeenCalled();
});

it("narrows the queue by property and to deadlines, and sends the property to the task API", async () => {
  withHausgeld();
  vi.mocked(endpoints.listFristen).mockResolvedValue([
    overdueDeadline, { ...overdueDeadline, kind: "WIRTSCHAFTSPLAN", reference: "Plan Fremdobjekt", property_id: "other" },
  ]);
  show();
  await screen.findByRole("button", { name: /Akte öffnen: Wirtschaftsplan/ });
  fireEvent.change(screen.getByRole("combobox", { name: "Objekt" }), { target: { value: "weg" } });
  await waitFor(() => expect(endpoints.listTasks).toHaveBeenCalledWith(expect.objectContaining({ property_id: "weg" })));
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  expect(queue.queryByRole("button", { name: /Akte öffnen: Wirtschaftsplan/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Fristen" }));
  expect(queue.getByRole("button", { name: /Akte öffnen: Betriebskostenabrechnung/ })).toBeVisible();
  expect(queue.queryByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ })).toBeNull();
});

it.each<[string, string[], string]>([
  ["no finalized plan applies", [], "Kein gültiger finalisierter Wirtschaftsplan verfügbar."],
  ["two finalized plans apply", ["plan", "second"], "Mehrere finalisierte Wirtschaftspläne gelten für diesen Zeitraum."],
])("explains why Hausgeld is unavailable when %s, without inventing amounts", async (_case, planIds, message) => {
  const statement = withHausgeld();
  const plan = { property_id: "weg", status: "finalized", superseded_by_id: null, period_start: `${currentYear}-01-01`, period_end: `${currentYear}-12-31` };
  vi.mocked(endpoints.listEconomicPlans).mockResolvedValue(planIds.map(id => ({ ...plan, id }) as EconomicPlan));
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(await dossier.findByText(`Hausgeld nicht verfügbar. ${message}`)).toBeVisible();
  expect(dossier.queryByRole("table")).toBeNull();
  expect(dossier.queryByText(/€/)).toBeNull();
  expect(statement).not.toHaveBeenCalled();
});

it("reports a statement without Hausgeld rows instead of a zero, and retries a failed read", async () => {
  const statement = withHausgeld();
  statement.mockResolvedValueOnce({ open_items: [], owners: [], soll_total: "0.00", ist_total: "0.00", balance: "0.00", due_balance: "0.00", not_yet_due_balance: "0.00" });
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(await dossier.findByText("Kein Hausgeld im ausgewerteten Zeitraum ausgewiesen.")).toBeVisible();
  expect(dossier.queryByText(/€/)).toBeNull();
  cleanup();
  statement.mockRejectedValueOnce(new Error("offline"));
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const failed = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(await failed.findByRole("alert")).toHaveTextContent("Hausgeld nicht verfügbar");
  fireEvent.click(failed.getByRole("button", { name: "Hausgeld erneut laden" }));
  expect(await failed.findByRole("table", { name: /Hausgeld/ })).toBeVisible();
  expect(failed.queryByRole("alert")).toBeNull();
});

it("returns a phone to the queue when the opened record is completed", async () => {
  phone();
  show();
  fireEvent.click(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` }));
  expect(screen.queryByRole("region", { name: "Fällige Aufgaben und Fristen" })).toBeNull();
  vi.mocked(endpoints.updateTask).mockImplementation(async () => {
    vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [], next_offset: null });
    return { ...task, completed: true };
  });
  fireEvent.click(screen.getByRole("button", { name: "Erledigen" }));
  const queue = await screen.findByRole("region", { name: "Fällige Aufgaben und Fristen" });
  expect(screen.queryByRole("region", { name: "Vorgangsakte" })).toBeNull();
  expect(within(queue).queryByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeNull();
  expect(await within(queue).findByText("Keine fälligen Vorgänge.")).toBeVisible();
});
