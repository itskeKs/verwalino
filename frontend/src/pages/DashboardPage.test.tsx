import { chooseOption } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import * as endpoints from "../api/endpoints";
import { api, ApiError } from "../api/client";
import { DashboardPage } from "./DashboardPage";
import styles from "./DashboardPage.css?raw";
import type { DeadlineItem, EconomicPlan, Property, Task } from "../api/types";
import { useDeploymentMode } from "../auth/useDeploymentMode";
import { TODAY_BAR_MIN_WIDTH } from "../components/navigation";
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
// The page counts days in Europe/Berlin; a local-date helper is a day early on a UTC machine before Berlin midnight.
const iso = (d: Date) => new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Berlin" }).format(d);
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
it.each([{ tasks: [] }, { tasks: [task] }])("hides pagination and retry on an unpaged due-task result ($tasks.length rows)", async ({ tasks }) => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: tasks, next_offset: null });
  show();
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  await queue.findByText(`${tasks.length} ${tasks.length === 1 ? "Vorgang" : "Vorgänge"}`);
  expect(queue.queryByRole("button", { name: "Vorherige Aufgaben" })).toBeNull();
  expect(queue.queryByRole("button", { name: "Weitere Aufgaben" })).toBeNull();
  expect(queue.queryByRole("button", { name: "Erneut laden" })).toBeNull();
  expect(queue.getByRole("link", { name: "Alle Aufgaben" })).toHaveAttribute("href", "/aufgaben");
});
it("offers only available task pages, keeps the clicked button during loading and permits retry or going back after failure", async () => {
  const firstPage = { items: [task], next_offset: 50 };
  const lastPage = { items: [{ ...task, id: "last", title: "Letzte Aufgabe" }], next_offset: null };
  let finish!: (page: typeof lastPage) => void;
  let fail!: (error: Error) => void;
  vi.mocked(endpoints.listTasks)
    .mockResolvedValueOnce(firstPage)
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce(firstPage)
    .mockReturnValueOnce(new Promise((_resolve, reject) => { fail = reject; }))
    .mockResolvedValueOnce(lastPage)
    .mockResolvedValue(firstPage);
  show();
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  const next = await queue.findByRole("button", { name: "Weitere Aufgaben" });
  expect(next).toHaveClass("btn");
  expect(queue.queryByRole("button", { name: "Vorherige Aufgaben" })).toBeNull();
  expect(queue.queryByRole("button", { name: "Erneut laden" })).toBeNull();
  expect(screen.getByRole("button", { name: /^Erledigen/ })).toHaveClass("btn");
  fireEvent.click(next);
  expect(queue.getByRole("button", { name: "Weitere Aufgaben" })).toBe(next);
  expect(next).toBeDisabled();
  expect(queue.getByRole("heading", { name: "Fällig" })).toHaveFocus();
  await act(async () => finish(lastPage));
  const previous = await queue.findByRole("button", { name: "Vorherige Aufgaben" });
  await waitFor(() => expect(previous).toBeEnabled());
  expect(previous).toHaveClass("btn");
  expect(queue.queryByRole("button", { name: "Weitere Aufgaben" })).toBeNull();
  fireEvent.click(previous);
  expect(queue.getByRole("button", { name: "Vorherige Aufgaben" })).toBe(previous);
  expect(previous).toBeDisabled();
  fireEvent.click(await queue.findByRole("button", { name: "Weitere Aufgaben" }));
  await waitFor(() => expect(endpoints.listTasks).toHaveBeenCalledTimes(4));
  await act(async () => fail(new Error("Offline")));
  const error = await queue.findByRole("alert");
  expect(error).toHaveTextContent("Aufgaben konnten nicht geladen werden.");
  expect(queue.queryByRole("button", { name: "Weitere Aufgaben" })).toBeNull();
  expect(queue.getByRole("button", { name: "Vorherige Aufgaben" })).toBeEnabled();
  const retry = within(error).getByRole("button", { name: "Erneut laden" });
  expect(retry).toHaveClass("btn");
  retry.focus();
  fireEvent.click(retry);
  expect(queue.getByRole("heading", { name: "Fällig" })).toHaveFocus();
  await queue.findByRole("button", { name: "Akte öffnen: Letzte Aufgabe" });
  expect(queue.queryByRole("button", { name: "Erneut laden" })).toBeNull();
  fireEvent.click(queue.getByRole("button", { name: "Vorherige Aufgaben" }));
  await queue.findByRole("button", { name: "Akte öffnen: Morgen erledigen" });
  expect(queue.queryByRole("button", { name: "Vorherige Aufgaben" })).toBeNull();
});
it("shows the organization separately above the work overview heading", async () => {
  vi.mocked(endpoints.getMyOrganization).mockResolvedValue({ id: "org", name: "Sabine Muster Hausverwaltung" });
  show();
  // The heading is there before the organization has arrived.
  const organization = await screen.findByText("Sabine Muster Hausverwaltung");
  const heading = screen.getByRole("heading", { name: /^Arbeitsübersicht$/ });
  expect(heading).toBeVisible();
  expect(organization.compareDocumentPosition(heading) & 4).toBeTruthy();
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
it("hides the caption of the assignee in a row, never a long name", async () => {
  const name = "Hohenlohe-Schillingsfürst-Wartenberg";
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [{ ...task, assigned_user_name: name }], next_offset: null });
  const { container } = show();
  const sheet = document.createElement("style");
  sheet.textContent = styles;
  container.append(sheet);
  await screen.findByRole("button", { name: /^Akte öffnen: Morgen erledigen/ });
  const assignee = container.querySelector(".today-row-assignee")!;
  expect(within(assignee as HTMLElement).getByText("Zuständig:")).not.toBeVisible();
  expect(within(assignee as HTMLElement).getByText(name)).toBeVisible();
});
it("shows tomorrow through seven calendar days inclusive, and removes only after server success", async () => {
  // As the server does, the list drops the task only once it is completed.
  let completed = false;
  vi.mocked(endpoints.listTasks).mockImplementation(async () => ({ items: completed ? [] : [task], next_offset: null }));
  vi.mocked(endpoints.updateTask).mockImplementation(async () => { completed = true; return { ...task, completed }; });
  show(); expect(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeVisible();
  const through = new Date(); through.setDate(through.getDate() + 7);
  expect(endpoints.listTasks).toHaveBeenCalledWith(expect.objectContaining({ completed: false, due_until: iso(through) }));
  fireEvent.click(screen.getByRole("button", { name: /^Erledigen/ }));
  // The empty hint appears once the save and the reload after it have ended.
  await screen.findByText("Keine fälligen Vorgänge vorhanden.");
  expect(endpoints.updateTask).toHaveBeenCalledWith("task", { completed: true });
  expect(screen.queryByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeNull();
});
it("does not call unscoped financial GET when explicit scope is required, independently loads counts and tasks", async () => {
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  show(); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(await screen.findByText("Finanzielle Fristen: Abrechnungskreis auswählen")).toBeVisible();
  expect(endpoints.listFristen).not.toHaveBeenCalled(); expect(endpoints.listProperties).toHaveBeenCalled();
  expect(screen.queryByText(/Alles erledigt/)).toBeNull();
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope");
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), "scope"));
});
it("retains authorized legacy unscoped financial overview", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [], next_offset: null });
  show(); await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), undefined));
  // Tasks and the unscoped deadline monitor both loaded and nothing is due: the page says so, and counts zero.
  expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
  expect(screen.getByRole("link", { name: /^Fristen überfällig 0/ })).toBeVisible();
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
  show(role); await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` }); expect(screen.queryByRole("button", { name: /^Erledigen/ })).toBeNull();
});
it.each([
  [409, "Aufgabe bereits erledigt", false, "Aufgabe bereits erledigt"],
  [500, "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.", true, "Bitte erneut versuchen."],
] as const)("refreshes the task list after API %s and keeps the refusal visible", async (status, detail, rowRemains, message) => {
  vi.mocked(endpoints.updateTask).mockRejectedValueOnce(new ApiError(status, detail));
  vi.mocked(endpoints.listTasks).mockResolvedValueOnce({ items: [task], next_offset: null })
    .mockResolvedValueOnce({ items: rowRemains ? [task] : [], next_offset: null })
    .mockResolvedValue({ items: [], next_offset: null });
  show();
  const row = { name: `Akte öffnen: ${task.title}` };
  await screen.findByRole("button", row);
  fireEvent.click(screen.getByRole("button", { name: /^Erledigen/ }));
  await waitFor(() => expect(endpoints.listTasks).toHaveBeenCalledTimes(2));
  expect(screen.getByRole("alert")).toHaveTextContent(`Aufgabe konnte nicht erledigt werden. ${message}`);
  expect(screen.getByRole("alert")).not.toHaveTextContent("ApiError");
  if (rowRemains) {
    expect(await screen.findByRole("button", row)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /^Erledigen/ }));
    await waitFor(() => expect(endpoints.listTasks).toHaveBeenCalledTimes(3));
    expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  } else {
    expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
    expect(screen.queryByRole("button", row)).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent(message);
  }
});
it.each([false, true])("keeps the completion refusal when a fresh list selects another row (mobile=%s)", async mobile => {
  if (mobile) phone();
  const replacement = { ...task, id: "other", title: "Heizung ablesen" };
  vi.mocked(endpoints.listTasks).mockResolvedValueOnce({ items: [task, replacement], next_offset: null })
    .mockResolvedValueOnce({ items: [replacement], next_offset: null })
    .mockResolvedValue({ items: [], next_offset: null });
  vi.mocked(endpoints.updateTask).mockRejectedValueOnce(new ApiError(409, "Bereits erledigt"));
  show();
  if (mobile) fireEvent.click(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` }));
  fireEvent.click(await screen.findByRole("button", { name: `Erledigen: ${task.title}` }));
  await waitFor(() => expect(endpoints.listTasks).toHaveBeenCalledTimes(2));
  const nextRow = await screen.findByRole("button", { name: `Akte öffnen: ${replacement.title}` });
  expect(screen.queryByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("Bereits erledigt");
  fireEvent.click(nextRow);
  expect(screen.getByRole("alert")).toHaveTextContent("Bereits erledigt");
  fireEvent.click(screen.getByRole("button", { name: `Erledigen: ${replacement.title}` }));
  expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});
it("places the compact empty message and task link in the same pagination container", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [], next_offset: null });
  show();
  const message = await screen.findByText("Keine fälligen Vorgänge vorhanden.");
  const link = screen.getByRole("link", { name: "Alle Aufgaben" });
  expect(message).toHaveClass("empty-hint");
  expect(link.parentElement).toHaveClass("today-pagination");
  expect(message.parentElement).toBe(link.parentElement);
});
it("keeps the due heading and long page count in the heading group", async () => {
  const items = Array.from({ length: 50 }, (_, i) => ({ ...task, id: `row-${i}`, title: `Aufgabe ${i}` }));
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items, next_offset: 50 });
  show();
  const count = await screen.findByText("50 Vorgänge auf dieser Seite · weitere vorhanden");
  const heading = screen.getByRole("heading", { name: "Fällig", level: 2 });
  expect(count.parentElement).toHaveClass("today-list-heading");
  expect(heading.parentElement).toBe(count.parentElement);
  expect(heading).toHaveClass("shrink-0", "whitespace-nowrap");
});
it("offers a way back when completing the final row on a later page", async () => {
  const last = { ...task, id: "last", title: "Letzte Aufgabe" };
  vi.mocked(endpoints.listTasks).mockResolvedValueOnce({ items: [task], next_offset: 50 })
    .mockResolvedValueOnce({ items: [last], next_offset: null })
    .mockResolvedValueOnce({ items: [], next_offset: null })
    .mockResolvedValue({ items: [task], next_offset: null });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Weitere Aufgaben" }));
  fireEvent.click(await screen.findByRole("button", { name: `Erledigen: ${last.title}` }));
  expect(await screen.findByText("Auf dieser Seite gibt es keine Treffer.")).toBeVisible();
  expect(screen.queryByRole("button", { name: `Akte öffnen: ${last.title}` })).toBeNull();
  expect(screen.queryByRole("button", { name: "Weitere Aufgaben" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Vorherige Aufgaben" }));
  expect(await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeVisible();
  expect(endpoints.listTasks).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 0 }));
});
it.each([
  [409, "Fristenkontext geändert", "Fristenkontext geändert"],
  [503, "Service Unavailable", "Bitte erneut versuchen."],
] as const)("shows a plain German dashboard deadline error on API %s", async (status, detail, message) => {
  vi.mocked(endpoints.getFristenContext).mockRejectedValue(new ApiError(status, detail));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent(`Fristen konnten nicht geladen werden. ${message}`);
  expect(screen.getByRole("alert")).not.toHaveTextContent("ApiError");
});
it("shows master data and task read errors without the error class prefix", async () => {
  vi.mocked(endpoints.listProperties).mockRejectedValue(new ApiError(403, "Objekte nicht verfügbar"));
  vi.mocked(endpoints.listTasks).mockRejectedValue(new ApiError(409, "Aufgaben nicht verfügbar"));
  show();
  expect(await screen.findByText("Stammdaten konnten nicht vollständig geladen werden. Objekte nicht verfügbar")).toBeVisible();
  expect(await screen.findByText("Aufgaben konnten nicht geladen werden. Aufgaben nicht verfügbar")).toBeVisible();
});
it("says one sentence once when several master data requests fail the same way, with one request ID", async () => {
  let request = 0;
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Interner Serverfehler" }),
    { status: 500, headers: { "Content-Type": "application/json", "X-Request-ID": `anfrage-${++request}` } })));
  vi.mocked(endpoints.getMyOrganization).mockImplementation(() => api.get("/api/organizations/me"));
  vi.mocked(endpoints.listProperties).mockImplementation(() => api.get("/api/properties"));
  vi.mocked(endpoints.listPersons).mockImplementation(() => api.get("/api/persons"));
  show();
  const notice = await screen.findByText(/^Stammdaten konnten nicht vollständig geladen werden\./);
  expect(notice).toHaveTextContent("Stammdaten konnten nicht vollständig geladen werden. Interner Serverfehler (Request-ID: anfrage-3)", { normalizeWhitespace: true });
  expect(notice.textContent!.match(/Interner Serverfehler/g)).toHaveLength(1);
});

it("names one deadline, property, person and open item in the singular", async () => {
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "p1", name: "Haus" }] as never);
  vi.mocked(endpoints.listPersons).mockResolvedValue([{ id: "person" }] as never);
  vi.mocked(endpoints.listFristen).mockResolvedValue([
    { kind: "OFFENE_POSTEN", detail: "1 überfälliger Posten", due_date: null, status: "OVERDUE", property_id: null, reference: "Überfällige offene Posten", is_statutory: false, is_provisional: false },
  ]);
  show();
  const totals = within(await screen.findByLabelText("Kennzahlen"));
  await totals.findByRole("link", { name: /^Objekt 1$/ });
  expect(totals.getByRole("link", { name: /^Person 1$/ })).toBeVisible();
  expect(totals.getByRole("link", { name: "Frist überfällig 1" })).toBeVisible();
  expect(totals.getByRole("link", { name: "Überfälliger Posten 1 Mahnwesen prüfen" })).toBeVisible();
});

it("marks the fields of a work row that hold no value, so a stacked row can leave them out", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [{ ...task, id: "bare", due_date: iso(new Date()), assigned_user_name: null }], next_offset: null });
  show();
  const row = (await screen.findByRole("button", { name: /Akte öffnen: Morgen erledigen/ })).nextElementSibling!;
  const empty = Array.from(row.querySelectorAll(".today-empty"));
  expect(empty.map(field => field.textContent)).toEqual(["—", "—"]);
});

it("ignores an old unscoped legacy response after scope selection", async () => {
  let resolve!: (rows: Awaited<ReturnType<typeof endpoints.listFristen>>) => void;
  vi.mocked(endpoints.listFristen).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  show(); await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledTimes(1));
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope");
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
  await within(card).findByText("18 / 20");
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
  phone();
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
  expect(within(amounts).getAllByText("1.234,56 €")).toHaveLength(1);
  expect(within(amounts).getByRole("row", { name: "Saldo der Einheit (inkl. Sonderzahlungen) Rückstand 1.734,56 €" })).toBeVisible();
  expect(within(amounts).queryByText(/Guthaben/)).toBeNull();
  expect(statement).toHaveBeenCalledWith("unit", `${currentYear}-01-01`, expect.any(String), "plan", undefined, expect.any(String));
  fireEvent.click(dossier.getByRole("button", { name: "Zurück zur Arbeitsübersicht" }));
  expect(screen.getByRole("searchbox", { name: "Vorgänge suchen" })).toHaveValue("gartenflügel");
  expect(screen.getByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ })).toHaveFocus();
});

it("labels a negative unit balance as a credit without a sign, including special payments", async () => {
  withHausgeld().mockResolvedValue({
    open_items: [
      { period_year: currentYear, period_month: 1, payment_type: "HAUSGELD_VORSCHUSS", soll: "1500.00", ist: "1700.00", open_amount: "-200.00", is_due: true, due_date: `${currentYear}-01-03` },
      { period_year: currentYear, period_month: 1, payment_type: "SONDERZAHLUNG", soll: "500.00", ist: "800.00", open_amount: "-300.00", is_due: true, due_date: `${currentYear}-01-03` },
    ], owners: [], soll_total: "2000.00", ist_total: "2500.00", balance: "-500.00", due_balance: "-500.00", not_yet_due_balance: "0.00",
  });
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  expect(await dossierOf().findByRole("row", { name: "Saldo der Einheit (inkl. Sonderzahlungen) Guthaben 500,00 €" })).toBeVisible();
  // The column „Offen“ names an owed month by its heading and an overpaid month by the word.
  const month = dossierOf().getByRole("row", { name: /^Januar \d{4} 1\.500,00 € 1\.700,00 € Guthaben 200,00 €$/ });
  expect(month).toBeVisible();
  // The direction word never breaks inside the word in a narrow column.
  expect(within(month).getByText("Guthaben 200,00 €")).toHaveClass("hausgeld-direction");
});

it("shows a Hausgeld balance of zero as a plain amount, with no direction", async () => {
  withHausgeld().mockResolvedValue({
    open_items: [{ period_year: currentYear, period_month: 1, payment_type: "HAUSGELD_VORSCHUSS", soll: "1500.00", ist: "1500.00", open_amount: "0.00", is_due: true, due_date: `${currentYear}-01-03` }],
    owners: [], soll_total: "1500.00", ist_total: "1500.00", balance: "0.00", due_balance: "0.00", not_yet_due_balance: "0.00",
  });
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  expect(await dossierOf().findByRole("row", { name: "Saldo der Einheit (inkl. Sonderzahlungen) 0,00 €" })).toBeVisible();
});

// The „Nächster Schritt“ bar sticks to the bottom: its height is the room a control keeps clear when the keyboard scrolls it into view.
it("keeps the room under the sticky bar as long as the bar is shown", async () => {
  show();
  const root = (await screen.findByRole("region", { name: "Fällige Aufgaben und Fristen" })).closest<HTMLElement>(".today")!;
  await screen.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(root.querySelector(".today-action")).not.toBeNull();
  expect(root.style.getPropertyValue("--sticky-clearance")).toMatch(/^\d+px$/);
});

it("keeps unavailable Hausgeld separate from a real zero and preserves a read-only next step", async () => {
  withHausgeld().mockRejectedValue(new Error("Zugriff verweigert"));
  show("READ_ONLY");
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = within(screen.getByRole("region", { name: "Vorgangsakte" }));
  expect(await dossier.findByRole("alert")).toHaveTextContent("Hausgeld nicht verfügbar");
  expect(dossier.queryByText("0,00 €")).toBeNull();
  expect(screen.queryByRole("button", { name: /^Erledigen/ })).toBeNull();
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
    chooseOption(selector, value);
    await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), value));
    expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
  }
  chooseOption(selector, "weg-read");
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
  expect(screen.queryByText("Keine passenden Vorgänge vorhanden.")).toBeNull();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("button", { name: "Akte öffnen: Schlüssel prüfen" })).toBeVisible();
  expect(search).toHaveValue("schlüssel");
});

function phone() {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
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
  expect(screen.queryByText("Keine fälligen Vorgänge vorhanden.")).toBeNull();
  await act(async () => resolve([]));
  expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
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
  expect(screen.queryByRole("button", { name: /^Erledigen/ })).toBeNull();
  expect(endpoints.unitStatement).not.toHaveBeenCalled();
});

it("narrows the queue by property and to deadlines, and sends the property to the task API", async () => {
  withHausgeld();
  vi.mocked(endpoints.listFristen).mockResolvedValue([
    overdueDeadline, { ...overdueDeadline, kind: "WIRTSCHAFTSPLAN", reference: "Plan Fremdobjekt", property_id: "other" },
  ]);
  show();
  await screen.findByRole("button", { name: /Akte öffnen: Wirtschaftsplan/ });
  chooseOption(screen.getByRole("combobox", { name: "Objekt" }), "weg");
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
  fireEvent.click(failed.getByRole("button", { name: "Erneut laden" }));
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
  fireEvent.click(screen.getByRole("button", { name: /^Erledigen/ }));
  const queue = await screen.findByRole("region", { name: "Fällige Aufgaben und Fristen" });
  expect(screen.queryByRole("region", { name: "Vorgangsakte" })).toBeNull();
  expect(within(queue).queryByRole("button", { name: `Akte öffnen: ${task.title}` })).toBeNull();
  expect(await within(queue).findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const dossierOf = () => within(screen.getByRole("region", { name: "Vorgangsakte" }));

it("says Hausgeld loads while the deadline context is pending, never that the scope is wrong", async () => {
  withHausgeld();
  const context = deferred<{ requires_accounting_scope: boolean }>();
  vi.mocked(endpoints.getFristenContext).mockReturnValue(context.promise);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = dossierOf();
  expect(dossier.getByText("Hausgeld wird geladen…")).toBeVisible();
  expect(dossier.queryByText(/derzeit nicht verfügbar/)).toBeNull();
  expect(dossier.queryByText(/Kein Hausgeld im ausgewerteten Zeitraum/)).toBeNull();
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
  await act(async () => context.resolve({ requires_accounting_scope: false }));
  expect(await dossier.findByRole("table", { name: /Hausgeld/ })).toBeVisible();
});

it("reports a failed deadline context in the Hausgeld section with a retry, not as a scope hint", async () => {
  withHausgeld();
  const retry = deferred<{ requires_accounting_scope: boolean }>();
  vi.mocked(endpoints.getFristenContext).mockRejectedValueOnce(new Error("Kontext offline")).mockReturnValueOnce(retry.promise);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = dossierOf();
  expect(await dossier.findByRole("alert")).toHaveTextContent("Hausgeld nicht verfügbar. Der Fristenkontext konnte nicht geladen werden.");
  expect(dossier.queryByText(/WEG-Abrechnungskreis/)).toBeNull();
  expect(dossier.queryByText(/Kein Hausgeld im ausgewerteten Zeitraum/)).toBeNull();
  fireEvent.click(dossier.getByRole("button", { name: "Hausgeld erneut laden" }));
  expect(await dossier.findByText("Hausgeld wird geladen…")).toBeVisible();
  expect(dossier.queryByRole("alert")).toBeNull();
  await act(async () => retry.resolve({ requires_accounting_scope: false }));
  expect(await dossier.findByRole("table", { name: /Hausgeld/ })).toBeVisible();
});

it("shows Hausgeld as loading after every scope change and as scope-dependent only once the context is known", async () => {
  withHausgeld();
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const dossier = dossierOf();
  const hint = /Hausgeld derzeit nicht verfügbar\. Prüfen Sie den WEG-Abrechnungskreis für dieses Objekt in der Arbeitsübersicht\./;
  expect(await dossier.findByText(hint)).toBeVisible();
  const toWeg = deferred<{ requires_accounting_scope: boolean }>();
  vi.mocked(endpoints.getFristenContext).mockReturnValueOnce(toWeg.promise);
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "weg-read");
  expect(await dossier.findByText("Hausgeld wird geladen…")).toBeVisible();
  expect(dossier.queryByText(/derzeit nicht verfügbar/)).toBeNull();
  await act(async () => toWeg.resolve({ requires_accounting_scope: true }));
  expect(await dossier.findByRole("table", { name: /Hausgeld/ })).toBeVisible();
  const toRental = deferred<{ requires_accounting_scope: boolean }>();
  vi.mocked(endpoints.getFristenContext).mockReturnValueOnce(toRental.promise);
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "rental");
  expect(await dossier.findByText("Hausgeld wird geladen…")).toBeVisible();
  expect(dossier.queryByRole("table")).toBeNull();
  await act(async () => toRental.resolve({ requires_accounting_scope: true }));
  expect(await dossier.findByText(hint)).toBeVisible();
  expect(dossier.queryByRole("table")).toBeNull();
});

it("keeps plain counts when the whole list is on one page", async () => {
  show();
  const queue = within(await screen.findByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  await queue.findByRole("button", { name: `Akte öffnen: ${task.title}` });
  expect(queue.getByText("1 Vorgang")).toBeVisible();
  expect(queue.getByRole("heading", { level: 3 })).toHaveTextContent(/^Fällig · 1$/);
});

it("counts nothing while the task page loads, so deadlines alone are not read as the total", async () => {
  vi.mocked(endpoints.listFristen).mockResolvedValue([overdueDeadline]);
  const request = deferred<{ items: Task[]; next_offset: number | null }>();
  vi.mocked(endpoints.listTasks).mockReturnValue(request.promise);
  show();
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  await queue.findByRole("button", { name: /Akte öffnen: Betriebskostenabrechnung/ });
  expect(queue.getByText("Wird geladen …")).toBeVisible();
  expect(queue.queryByText(/\d+ Vorg/)).toBeNull();
  expect(queue.getByRole("heading", { level: 3 })).toHaveTextContent(/^Überfällig$/);
  await act(async () => request.resolve({ items: [task], next_offset: null }));
  expect(await queue.findByText("2 Vorgänge")).toBeVisible();
  expect(queue.getAllByRole("heading", { level: 3 }).map(heading => heading.textContent)).toEqual(["Überfällig · 1", "Fällig · 1"]);
});

it("never presents one task page as the total, lists deadlines once and shows later overdue tasks once loaded", async () => {
  const bulk = (index: number): Task => ({
    ...task, id: `bulk-${index}`, title: `Vorgang ${String(index).padStart(3, "0")}`, due_date: iso(index >= 110 ? yesterday : tomorrow),
  });
  vi.mocked(endpoints.listTasks).mockImplementation(async ({ offset = 0 } = {}) => ({
    items: Array.from({ length: Math.min(50, 120 - offset) }, (_, index) => bulk(offset + index)),
    next_offset: offset + 50 < 120 ? offset + 50 : null,
  }));
  vi.mocked(endpoints.listFristen).mockResolvedValue([overdueDeadline, { ...overdueDeadline, kind: "WIRTSCHAFTSPLAN", reference: "Plan 2026", status: "DUE" }]);
  show();
  const region = await screen.findByRole("region", { name: "Fällige Aufgaben und Fristen" });
  const queue = within(region);
  // Plain DOM reads: role queries over fifty rows are slow in jsdom.
  const names = () => [...region.querySelectorAll("button.today-row")].map(row => row.getAttribute("aria-label") ?? "");
  const groups = () => [...region.querySelectorAll("h3")].map(heading => heading.textContent);
  const deadlineRows = () => names().filter(name => /^Akte öffnen: (Betriebskostenabrechnung|Wirtschaftsplan)/.test(name));
  const loaded = (name: string) => waitFor(() => expect(names()).toContain(name));

  await waitFor(() => expect(names()).toHaveLength(52));
  expect(names()).toContain("Akte öffnen: Vorgang 000");
  expect(deadlineRows()).toHaveLength(2);
  expect(queue.getByText("52 Vorgänge auf dieser Seite · weitere vorhanden")).toBeVisible();
  expect(groups()).toEqual(["Überfällig · 1 auf dieser Seite", "Fällig · 51 auf dieser Seite"]);

  fireEvent.click(queue.getByText("Weitere Aufgaben"));
  await loaded("Akte öffnen: Vorgang 050");
  expect(names()).toHaveLength(50);
  expect(deadlineRows()).toHaveLength(0);
  expect(queue.getByText("50 Vorgänge auf dieser Seite · weitere vorhanden")).toBeVisible();
  expect(groups()).toEqual(["Fällig · 50 auf dieser Seite"]);

  fireEvent.click(queue.getByText("Weitere Aufgaben"));
  await loaded("Akte öffnen: Vorgang 115");
  expect(names()).toHaveLength(20);
  expect(new Set(names()).size).toBe(20);
  expect(names().filter(name => name === "Akte öffnen: Vorgang 115")).toHaveLength(1);
  expect(deadlineRows()).toHaveLength(0);
  expect(queue.getByText("20 Vorgänge auf dieser Seite")).toBeVisible();
  expect(groups()).toEqual(["Überfällig · 10 auf dieser Seite", "Fällig · 10 auf dieser Seite"]);
  expect(queue.queryByText("Weitere Aufgaben")).toBeNull();

  fireEvent.click(queue.getByText("Vorherige Aufgaben"));
  await loaded("Akte öffnen: Vorgang 099");
  fireEvent.click(queue.getByText("Vorherige Aufgaben"));
  await waitFor(() => expect(names()).toHaveLength(52));
  expect(names()).toContain("Akte öffnen: Vorgang 000");
  expect(deadlineRows()).toHaveLength(2);

  fireEvent.click(screen.getByRole("button", { name: "Fristen" }));
  expect(names()).toHaveLength(2);
  expect(queue.getByText("2 Vorgänge")).toBeVisible();
  expect(groups()).toEqual(["Überfällig · 1", "Fällig · 1"]);
}, 30000);

it("does not count tasks as complete when a later search page failed", async () => {
  vi.mocked(endpoints.listTasks).mockImplementation(async ({ offset = 0 } = {}) => {
    if (offset === 0) return { items: [{ ...task, title: "Schlüssel abholen" }], next_offset: 50 };
    throw new Error("Seite offline");
  });
  show();
  fireEvent.change(await screen.findByRole("searchbox", { name: "Vorgänge suchen" }), { target: { value: "schlüssel" } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Seite offline");
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  expect(queue.getByText("1 Vorgang geladen")).toBeVisible();
  expect(queue.getByRole("heading", { level: 3 })).toHaveTextContent(/^Fällig · 1 geladen$/);
});

it("offers no selection instruction for an empty list and says why a failed request has no record", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [], next_offset: null });
  show();
  expect(await screen.findByText("Keine fälligen Vorgänge vorhanden.")).toBeVisible();
  expect(dossierOf().getByText("Kein Vorgang zum Anzeigen.")).toBeVisible();
  expect(screen.queryByText(/Wählen Sie einen Vorgang/)).toBeNull();
  cleanup();
  vi.mocked(endpoints.listTasks).mockRejectedValue(new Error("Aufgaben offline"));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("Aufgaben offline");
  expect(dossierOf().getByText("Kein Vorgang zum Anzeigen: Die Aufgaben konnten nicht geladen werden.")).toBeVisible();
  expect(screen.queryByText(/Wählen Sie einen Vorgang/)).toBeNull();
});

it("tells a unit task's file that Hausgeld is unknown when the property list failed, not while it loads", async () => {
  withHausgeld();
  const properties = deferred<Property[]>();
  vi.mocked(endpoints.listProperties).mockReturnValue(properties.promise);
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [wegTask], next_offset: null });
  show();
  const dossier = dossierOf();
  await dossier.findByText("Hausgeld prüfen");
  const unknown = "Ob für diese Einheit Hausgeld gilt, ist unbekannt: Die Objektliste konnte nicht geladen werden.";
  expect(dossier.queryByText(unknown)).toBeNull();
  await act(async () => properties.reject(new Error("Objekte offline")));
  expect(await dossier.findByText(unknown)).toBeVisible();
  expect(dossier.queryByText(/Hausgeld wird geladen/)).toBeNull();
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
});

it("names the task that Erledigen completes, in the action and in the sentence beside it", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [task, { ...task, id: "other", title: "Heizung ablesen" }], next_offset: null });
  show();
  const first = await screen.findByRole("button", { name: `Erledigen: ${task.title}` });
  // The name is an attribute of the button, not text of a hidden child: a browser composes a name from
  // the rendered children, which jsdom (no stylesheet) does not reproduce; CI's browser run failed on it.
  expect(first).toHaveAttribute("aria-label", `Erledigen: ${task.title}`);
  expect(first.textContent).toBe("Erledigen");
  expect(screen.getByText(`Die Aufgabe „${task.title}“ wird als erledigt markiert.`)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Akte öffnen: Heizung ablesen" }));
  expect(screen.getByRole("button", { name: "Erledigen: Heizung ablesen" })).toBeVisible();
  expect(screen.getByText("Die Aufgabe „Heizung ablesen“ wird als erledigt markiert.")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Erledigen: Heizung ablesen" }));
  await waitFor(() => expect(endpoints.updateTask).toHaveBeenCalledWith("other", { completed: true }));
});


it("populates the first displayed desktop dossier, including Hausgeld, on load", async () => {
  const statement = withHausgeld();
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [wegTask], next_offset: null });
  show();
  await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ });
  expect(dossierOf().getByText("Hausgeld prüfen")).toBeVisible();
  expect(await dossierOf().findByRole("table", { name: /Hausgeld/ })).toBeVisible();
  expect(statement).toHaveBeenCalledTimes(1);
});

it("keeps rental tasks of mixed properties free of Hausgeld and formats the lease date", async () => {
  withHausgeld();
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "MISCH" } as Property]);
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [{ ...wegTask, lease_agreement_id: "lease", lease_label: "Vertrag ab 2025-01-01 · Einheit Wohnung 04" }], next_offset: null });
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  expect(dossierOf().getByText("Vertrag ab 01.01.2025")).toBeVisible();
  expect(dossierOf().getAllByText("Wohnung 04")).toHaveLength(1);
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "weg-read");
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), "weg-read"));
  expect(dossierOf().queryByText(/^Hausgeld (wird|nicht|derzeit)/)).toBeNull();
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
});

it("searches the displayed lease date instead of the API's ISO label", async () => {
  vi.mocked(endpoints.listTasks).mockResolvedValue({ items: [{ ...wegTask, lease_agreement_id: "lease", lease_label: "Vertrag ab 2025-01-01 · Einheit Wohnung 04" }], next_offset: null });
  show();
  const search = await screen.findByRole("searchbox", { name: "Vorgänge suchen" });
  fireEvent.change(search, { target: { value: "01.01.2025" } });
  expect(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ })).toBeVisible();
  fireEvent.change(search, { target: { value: "2025-01-01" } });
  expect(await screen.findByText("Keine passenden Vorgänge vorhanden.")).toBeVisible();
});

it("explains why a scoped mixed property needs its matching WEG scope", async () => {
  withHausgeld();
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "MISCH" } as Property]);
  const scope = vi.spyOn(api, "get");
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  const hint = "Hausgeld derzeit nicht verfügbar. Prüfen Sie den WEG-Abrechnungskreis für dieses Objekt in der Arbeitsübersicht.";
  expect(await dossierOf().findByText(hint)).toBeVisible();
  for (const value of ["rental", "other"]) {
    chooseOption(screen.getByLabelText("Abrechnungskreis"), value);
    expect(await dossierOf().findByText(hint)).toBeVisible();
  }
  expect(scope.mock.calls.some(([url]) => url.startsWith("/api/accounting-scopes/"))).toBe(false);
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
});

it("reads Hausgeld without a selected scope for a mixed unit in a legacy unscoped organization", async () => {
  const statement = withHausgeld();
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "MISCH" } as Property]);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  expect(await dossierOf().findByRole("table", { name: /Hausgeld/ })).toBeVisible();
  expect(statement).toHaveBeenCalledWith("unit", expect.any(String), expect.any(String), "plan", undefined, expect.any(String));
});

it("shows a mixed unit's context loading and failed outcomes before checking membership", async () => {
  withHausgeld();
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "MISCH" } as Property]);
  const context = deferred<{ requires_accounting_scope: boolean }>();
  vi.mocked(endpoints.getFristenContext).mockReturnValue(context.promise);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  expect(dossierOf().getByText("Hausgeld wird geladen…")).toBeVisible();
  await act(async () => context.reject(new Error("Kontext offline")));
  expect(await dossierOf().findByRole("alert")).toHaveTextContent("Hausgeld nicht verfügbar. Der Fristenkontext konnte nicht geladen werden.");
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
});

const mixedScope = { id: "weg-read", property_id: "weg", scope_type: "WEG" };

it.each([
  { name: "excludes the selected unit", whole_property: false, units: [{ unit_id: "other" }], included: false },
  { name: "includes the selected unit", whole_property: false, units: [{ unit_id: "unit" }], included: true },
  { name: "covers the whole property", whole_property: true, units: [], included: true },
])("checks a mixed-property unit before reading Hausgeld when the WEG scope $name", async ({ whole_property, units, included }) => {
  const statement = withHausgeld();
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "MISCH" } as Property]);
  const membership = deferred<typeof mixedScope & { whole_property: boolean; units: { unit_id: string }[] }>();
  const scope = vi.spyOn(api, "get").mockReturnValue(membership.promise);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "weg-read");
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), "weg-read"));
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
  expect(dossierOf().getByText("Hausgeld wird geladen…")).toBeVisible();
  expect(scope).toHaveBeenCalledWith("/api/accounting-scopes/weg-read?capability=read");
  await act(async () => membership.resolve({ ...mixedScope, whole_property, units }));
  if (included) {
    expect(await dossierOf().findByRole("table", { name: /Hausgeld/ })).toBeVisible();
    expect(statement).toHaveBeenCalledWith("unit", expect.any(String), expect.any(String), "plan", "weg-read", expect.any(String));
  } else {
    expect(dossierOf().queryByRole("table", { name: /Hausgeld/ })).toBeNull();
    expect(dossierOf().queryByText(/^Hausgeld (wird|nicht|derzeit)/)).toBeNull();
    expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
    expect(statement).not.toHaveBeenCalled();
  }
});

it("reports failed mixed-unit membership with a next step and does not read Hausgeld", async () => {
  const statement = withHausgeld();
  vi.mocked(endpoints.getFristenContext).mockResolvedValue({ requires_accounting_scope: true });
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "weg", name: longName, management_type: "MISCH" } as Property]);
  vi.spyOn(api, "get").mockRejectedValue(new Error("Scope offline"));
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Hausgeld prüfen/ }));
  chooseOption(screen.getByLabelText("Abrechnungskreis"), "weg-read");
  await waitFor(() => expect(endpoints.listFristen).toHaveBeenCalledWith(expect.any(String), "weg-read"));
  expect(endpoints.listEconomicPlans).not.toHaveBeenCalled();
  const dossier = dossierOf();
  expect(await dossier.findByRole("alert")).toHaveTextContent("Hausgeld derzeit nicht verfügbar. Die Zugehörigkeit der Einheit zum WEG-Abrechnungskreis konnte nicht geprüft werden. Laden Sie die Seite erneut.");
  expect(dossier.queryByText("Hausgeld wird geladen…")).toBeNull();
  expect(statement).not.toHaveBeenCalled();
});

it.each(["pending", "failed"])("labels both counts as incomplete with the deadline monitor %s", async status => {
  const request = deferred<DeadlineItem[]>();
  vi.mocked(endpoints.listFristen).mockReturnValue(request.promise);
  show();
  if (status === "failed") await act(async () => request.reject(new Error("offline")));
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  await queue.findByRole("button", { name: /Akte öffnen: Morgen erledigen/ });
  const note = status === "pending" ? "Fristen werden geladen" : "Fristen fehlen";
  expect(queue.getByText(`1 Vorgang · ${note}`)).toBeVisible();
  expect(queue.getByRole("heading", { level: 3 })).toHaveTextContent(`Fällig · 1 · ${note}`);
});

it("does not fetch task pages under the deadline filter, even with a search", async () => {
  show();
  await screen.findByRole("button", { name: /Akte öffnen: Morgen erledigen/ });
  vi.mocked(endpoints.listTasks).mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Fristen" }));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Frist" } });
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 300)); });
  expect(endpoints.listTasks).not.toHaveBeenCalled();
});

it("keeps organization-wide open items in the overdue group and metric under a property filter", async () => {
  withHausgeld();
  vi.mocked(endpoints.listFristen).mockResolvedValue([{ ...overdueDeadline, kind: "OFFENE_POSTEN", status: "OVERDUE", due_date: null, property_id: null, detail: "3 überfällige(r) Posten (Mahnwesen prüfen)." }]);
  show();
  await screen.findByRole("button", { name: /Akte öffnen: Überfällige offene Posten/ });
  chooseOption(screen.getByRole("combobox", { name: "Objekt" }), "weg");
  fireEvent.click(screen.getByRole("button", { name: "Fristen" }));
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  expect(queue.getByRole("button", { name: /Akte öffnen: Überfällige offene Posten/ })).toBeVisible();
  expect(queue.getByRole("heading", { level: 3 })).toHaveTextContent(/^Überfällig · 1$/);
  expect(screen.getByRole("link", { name: "Frist überfällig 1" })).toBeVisible();
  expect(screen.getByRole("link", { name: /Überfällige Posten 3/ })).toBeVisible();
});

it("puts the phone dossier in router history with its own h1 and restores the filtered queue on Back", async () => {
  phone();
  function BrowserBack() {
    const navigate = useNavigate();
    return <button onClick={() => navigate(-1)}>Browser Back</button>;
  }
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter><BrowserBack /><DashboardPage /></MemoryRouter>
  </AuthCtx.Provider>);
  expect(vi.mocked(window.matchMedia)).toHaveBeenCalledWith(`not all and (min-width: ${TODAY_BAR_MIN_WIDTH}px)`);
  fireEvent.click(screen.getByRole("button", { name: "Meine Aufgaben" }));
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Morgen" } });
  fireEvent.click(await screen.findByRole("button", { name: /Akte öffnen: Morgen erledigen/ }));
  expect(screen.getByRole("heading", { level: 1, name: "Vorgangsakte" })).toHaveFocus();
  expect(dossierOf().getByRole("heading", { level: 2, name: task.title })).toBeVisible();
  expect(dossierOf().queryByRole("heading", { level: 3 })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Browser Back" }));
  expect(screen.getByRole("button", { name: "Meine Aufgaben" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("searchbox")).toHaveValue("Morgen");
  expect(screen.getByRole("button", { name: /Akte öffnen: Morgen erledigen/ })).toHaveFocus();
});


it("classifies the overdue-open-items row as overdue, just as the monitor and metric do", async () => {
  vi.mocked(endpoints.listFristen).mockResolvedValue([{ ...overdueDeadline, kind: "OFFENE_POSTEN", status: "OVERDUE", due_date: null, property_id: null, detail: "3 überfällige(r) Posten (Mahnwesen prüfen)." }]);
  show();
  await screen.findByRole("button", { name: /Akte öffnen: Überfällige offene Posten/ });
  fireEvent.click(screen.getByRole("button", { name: "Fristen" }));
  const queue = within(screen.getByRole("region", { name: "Fällige Aufgaben und Fristen" }));
  expect(queue.getByRole("heading", { level: 3 })).toHaveTextContent(/^Überfällig · 1$/);
  expect(screen.getByRole("link", { name: "Frist überfällig 1" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Überfällige Posten 3 Mahnwesen prüfen" })).toBeVisible();
});
