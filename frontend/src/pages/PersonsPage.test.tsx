import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { PersonsPage } from "./PersonsPage";

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
it("keeps the person list mounted during a saved edit refresh", async () => {
  let finish!: (value: Response) => void;
  let saved = false;
  const person = { id: "person", first_name: "Anna", last_name: "Beispiel", street: "", zip_code: "", city: "", can_prepare: true };
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === "PUT") { saved = true; return json({ ...person, last_name: "Neu" }); }
    return saved ? new Promise<Response>(resolve => { finish = resolve; }) : json({ items: [person], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><PersonsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole("link", { name: "Anna Beispiel" });
  const table = screen.getByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Bearbeiten" }));
  fireEvent.change(screen.getByLabelText("Nachname *"), { target: { value: "Neu" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Person gespeichert.");
  await waitFor(() => expect(finish).toBeTypeOf("function"));
  expect(table).toBeInTheDocument();
  await act(async () => finish(json({ items: [{ ...person, last_name: "Neu" }], next_cursor: null })));
  expect(await screen.findByRole("link", { name: "Anna Neu" })).toBeVisible();
});


it.each([401, 403, 500])("handles an open private person editor when the retained-list refresh returns %s", async status => {
  let refresh!: (value: Response) => void;
  let saved = false;
  const persons = ['A', 'B'].map(id => ({ id, first_name: 'Kontakt', last_name: id, street: '', zip_code: '', city: '', can_prepare: true,
    email: `privat-${id}@example.invalid`, iban: 'DE89370400440532013000' }));
  vi.stubGlobal('fetch', vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === 'PUT') { saved = true; return json(persons[0]); }
    return saved ? new Promise<Response>(resolve => { refresh = resolve; }) : json({ items: persons, next_cursor: null });
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: 'u', organization_id: 'o', role: 'CLERK' }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><PersonsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole('link', { name: 'Kontakt A' });
  fireEvent.click(within(screen.getByRole('link', { name: 'Kontakt A' }).closest('tr')!).getByRole('button', { name: 'Bearbeiten' }));
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(refresh).toBeTypeOf('function'));
  fireEvent.click(within(screen.getByRole('link', { name: 'Kontakt B' }).closest('tr')!).getByRole('button', { name: 'Bearbeiten' }));
  fireEvent.change(screen.getByLabelText('Telefon'), { target: { value: '030 987654' } });
  await act(async () => refresh(json({ detail: 'Zugriff auf Kontakte nicht verfügbar' }, status)));
  await screen.findByText(/Zugriff auf Kontakte nicht verfügbar/);
  if (status === 500) {
    expect(screen.getByLabelText('E-Mail')).toHaveValue('privat-B@example.invalid');
    expect(screen.getByLabelText('Telefon')).toHaveValue('030 987654');
  } else {
    expect(screen.queryByLabelText('E-Mail')).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue('DE89370400440532013000')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Kontakt B' })).not.toBeInTheDocument();
  }
});

it.each([401, 403])("invalidates an outstanding person save after the list confirms access loss %s", async status => {
  let refresh!: (value: Response) => void;
  let secondSave!: (value: Response) => void;
  let writes = 0;
  const persons = ['A', 'B'].map(id => ({ id, first_name: 'Kontakt', last_name: id, street: '', zip_code: '', city: '', can_prepare: true, email: `privat-${id}@example.invalid` }));
  const fetchMock = vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === 'PUT') { writes++; return writes === 1 ? json(persons[0]) : new Promise<Response>(resolve => { secondSave = resolve; }); }
    return writes ? new Promise<Response>(resolve => { refresh = resolve; }) : json({ items: persons, next_cursor: null });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: 'u', organization_id: 'o', role: 'CLERK' }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><PersonsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole('link', { name: 'Kontakt A' });
  for (const id of ['A', 'B']) {
    fireEvent.click(within(screen.getByRole('link', { name: `Kontakt ${id}` }).closest('tr')!).getByRole('button', { name: 'Bearbeiten' }));
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    if (id === 'A') await waitFor(() => expect(refresh).toBeTypeOf('function'));
  }
  await act(async () => refresh(json({ detail: 'Zugriff entzogen' }, status)));
  await screen.findByText(/Zugriff entzogen/);
  const reads = fetchMock.mock.calls.filter(([, options]) => !options?.method).length;
  await act(async () => secondSave(json(persons[1])));
  expect(screen.queryByLabelText('E-Mail')).not.toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, options]) => !options?.method)).toHaveLength(reads);
});

it("retries a failed list refresh from the first page, not from the stale cursor", async () => {
  const person = { id: "person", first_name: "Anna", last_name: "Beispiel", street: "", zip_code: "", city: "", can_prepare: true };
  let saved = false;
  let refreshFailed = false;
  const fetchMock = vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === "PUT") { saved = true; return json({ ...person, last_name: "Neu" }); }
    if (!saved) return json({ items: [person], next_cursor: "stale" });
    if (!refreshFailed) { refreshFailed = true; return json({ detail: "Server nicht erreichbar" }, 500); }
    return json({ items: [{ ...person, last_name: "Neu" }], next_cursor: null });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><PersonsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole("link", { name: "Anna Beispiel" });
  fireEvent.click(screen.getByRole("button", { name: "Bearbeiten" }));
  fireEvent.change(screen.getByLabelText("Nachname *"), { target: { value: "Neu" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  fireEvent.click(await screen.findByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("link", { name: "Anna Neu" })).toBeVisible();
  const reads = fetchMock.mock.calls.filter(([, options]) => !options?.method).map(([url]) => String(url));
  expect(reads).toHaveLength(3);
  expect(reads[2]).not.toContain("cursor=");
});

it("retries a failed next page at its cursor", async () => {
  const people = ["A", "B"].map(id => ({ id, first_name: "Kontakt", last_name: id, street: "", zip_code: "", city: "", can_prepare: true }));
  let failed = false;
  const fetchMock = vi.fn(async (url: string) => {
    if (!String(url).includes("cursor=")) return json({ items: [people[0]], next_cursor: "next" });
    if (!failed) { failed = true; return json({ detail: "Server nicht erreichbar" }, 500); }
    return json({ items: [people[1]], next_cursor: null });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><PersonsPage /></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(await screen.findByRole("button", { name: "Weitere laden" }));
  fireEvent.click(await screen.findByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("link", { name: "Kontakt B" })).toBeVisible();
  expect(fetchMock.mock.calls.map(([url]) => String(url)).filter(url => url.includes("cursor=next"))).toHaveLength(2);
});

const clerk = { loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };
const anna = { id: "anna", first_name: "Anna", last_name: "Beispiel", street: "Ringweg 2", zip_code: "10115", city: "Berlin", can_prepare: true };
function showPersons(items: unknown[]) {
  const fetchMock = vi.fn(async (_url: string, options?: RequestInit) => options?.method === "PUT" ? json(items[0]) : json({ items, next_cursor: null }));
  vi.stubGlobal("fetch", fetchMock);
  render(<AuthCtx.Provider value={clerk}><MemoryRouter><PersonsPage /></MemoryRouter></AuthCtx.Provider>);
  return fetchMock;
}

it("keeps what was typed when the button of the open form is pressed again, and returns the focus to it", async () => {
  showPersons([anna]);
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  const add = screen.getByRole("button", { name: "+ Neue Person" });
  for (const opener of [edit, add]) {
    fireEvent.click(opener);
    fireEvent.change(screen.getByLabelText("Straße"), { target: { value: "Neue Gasse 1" } });
    fireEvent.click(opener);
    expect(screen.getByLabelText("Straße")).toHaveValue("Neue Gasse 1");
    expect(screen.getByLabelText("Vorname")).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(opener).toHaveFocus();
  }
});

it("returns the focus to the row's button after the person is saved", async () => {
  showPersons([anna]);
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  fireEvent.click(edit);
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await screen.findByRole("status");
  await waitFor(() => expect(edit).toHaveFocus());
});

it("states a refused person save in the form above its buttons, in view, and drops it with the next form", async () => {
  const scroll = watchScrolls();
  const fetchMock = showPersons([anna]);
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  fetchMock.mockResolvedValueOnce(json({ detail: "Kontakt wurde geändert; bitte neu laden" }, 409));
  const save = screen.getByRole("button", { name: "Speichern" });
  fireEvent.click(save);
  const alert = await screen.findByRole("alert");
  expect(save.closest("form")).toContainElement(alert);
  expect(alert.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Person" }));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it.each([["zip_code", "PLZ"], ["iban", "IBAN"], ["bic", "BIC"]])("states the refused %s at its field until it is edited", async (field, label) => {
  const message = `${label} ungültig: Beispiel.`;
  const fetchMock = showPersons([anna]);
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  fetchMock.mockResolvedValueOnce(json({ detail: { code: `person_${field}_invalid`, field, message } }, 422));
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  const input = screen.getByLabelText(label);
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveAccessibleDescription(message);
  fireEvent.change(input, { target: { value: "1" } });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(input).toHaveAttribute("aria-invalid", "false");
});

it("gives the focus to the page heading when the button that opened the form is gone", async () => {
  let rows: unknown[] = [anna];
  vi.stubGlobal("fetch", vi.fn(async () => json({ items: rows, next_cursor: null })));
  render(<AuthCtx.Provider value={clerk}><MemoryRouter><main><PersonsPage /></main></MemoryRouter></AuthCtx.Provider>);
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  fireEvent.click(edit);
  rows = [];
  fireEvent.change(screen.getByLabelText("Personen suchen"), { target: { value: "Niemand" } });
  fireEvent.click(screen.getByRole("button", { name: "Suchen" }));
  await screen.findByText("Keine Personen für diese Suche gefunden.");
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(screen.getByRole("heading", { level: 1, name: "Personen" })).toHaveFocus();
});

it("puts the button of a person row at its right edge", async () => {
  showPersons([anna]);
  expect((await screen.findByRole("button", { name: "Bearbeiten" })).parentElement).toHaveClass("actions", "justify-end");
});

it("shows the loading and empty hint below the open form, so that the form does not move", async () => {
  showPersons([]);
  const hint = await screen.findByText("Keine Personen vorhanden.");
  expect(document.querySelector(".paged-table")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Person" }));
  const form = screen.getByRole("heading", { name: "Neue Person anlegen" });
  expect(form.compareDocumentPosition(screen.getByText("Keine Personen vorhanden.")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(hint).toBeInTheDocument();
});

it("says that the server cannot be reached when a person cannot be saved", async () => {
  const fetchMock = showPersons([anna]);
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});

/** jsdom has no `scrollIntoView`: the calls are recorded, each with the element it scrolled. */
function watchScrolls() {
  const scroll = vi.fn();
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scroll });
  return scroll;
}
afterEach(() => { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); });
