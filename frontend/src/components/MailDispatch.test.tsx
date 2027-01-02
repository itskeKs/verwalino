import { ConfirmProvider } from "./ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { MailDispatch } from "./MailDispatch";
import type { MailKind } from "../api/mail";

const recipients = [{ person_id: "p1", name: "Anna Beispiel", email: "anna@example.test" }, { person_id: "p2", name: "Ohne Adresse", email: null }];
const attempt = { id: "a1", person_id: "p1", email: "anna@example.test", status: "accepted", created_at: "2026-10-21T12:00:00Z", completed_at: "2026-10-21T12:00:01Z" };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
function view(role = "OWNER_ADMIN", documentId = "doc1", kind: MailKind = "dunning") {
  return <AuthCtx.Provider value={{ loading: false, session: { user_id: "u1", organization_id: "o1", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><ConfirmProvider><MailDispatch kind={kind} documentId={documentId} /></ConfirmProvider></AuthCtx.Provider>;
}
function select(personId = "p1") { chooseOption(screen.getByLabelText("E-Mail-Empfänger"), personId); }
const send = () => screen.getByRole("button", { name: "E-Mail-Versand bestätigen" });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("shows the shared loading line while the session loads", () => {
  render(<AuthCtx.Provider value={{ loading: true, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MailDispatch kind="dunning" documentId="doc1" /></AuthCtx.Provider>);
  expect(screen.getByRole("status")).toHaveTextContent("Wird geladen …");
});

it("stacks the recipient label and field above the dispatch action", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [] })));
  render(view());
  const field = await screen.findByRole("combobox", { name: "E-Mail-Empfänger" }) as HTMLButtonElement;
  const row = field.closest(".ui-select")?.parentElement;
  expect(row).toHaveClass("select-caption-stack");
  expect(field.labels?.[0].parentElement).toBe(row);
  expect(row?.parentElement).toHaveClass("grid", "gap-4");
  expect(send().parentElement).toHaveClass("actions");
  expect(send().parentElement?.parentElement).toBe(row?.parentElement);
});

it("puts both actions in action groups, so that they fill the row of a phone like the buttons of every other card", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [] })));
  render(view());
  await screen.findByRole("combobox", { name: "E-Mail-Empfänger" });
  for (const name of ["Versandhistorie neu laden", "E-Mail-Versand bestätigen"])
    expect(screen.getByRole("button", { name }).parentElement).toHaveClass("actions");
});

it.each([
  ["Der Mailserver ist nicht erreichbar", "Der Mailserver ist nicht erreichbar."],
  ["Der Mailserver ist nicht erreichbar.", "Der Mailserver ist nicht erreichbar."],
  ["Der Mailserver ist nicht erreichbar!", "Der Mailserver ist nicht erreichbar!"],
])("ends the text of the server with a full stop before the advice: %s", async (detail, shown) => {
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => options?.method === "POST" ? json({ detail }, 502) : json({ recipients, attempts: [] })));
  render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select(); fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  expect(await screen.findByRole("alert")).toHaveTextContent(`Versandversuch: ${shown} Vor einem erneuten Versuch die Historie prüfen.`);
});

it.each(["OWNER_ADMIN", "CLERK"])("requires explicit selection and email, confirms local dispatch for %s", async role => {
  const fetch = vi.fn(async (_url: string, options?: RequestInit) => options?.method === "POST" ? json(attempt) : json({ recipients, attempts: [] }));
  vi.stubGlobal("fetch", fetch);
  render(view(role));
  await screen.findByLabelText("E-Mail-Empfänger");
  expect(send()).toBeDisabled(); select("p2"); expect(send()).toBeDisabled();
  select(); expect(screen.getByText("E-Mail: anna@example.test")).toBeVisible();
  fireEvent.click(send()); expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("dialog")).toHaveTextContent(/Anna Beispiel.*anna@example.test.*lokal.*kein.*Zustellnachweis/s);
  await confirmInApp("Abbrechen");
  fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  await waitFor(() => expect(fetch.mock.calls.some(([, options]) => options?.method === "POST")).toBe(true));
  const [url, options] = fetch.mock.calls.find(([, options]) => options?.method === "POST")!;
  expect(url).toBe("/api/mail/dunning/doc1");
  expect(JSON.parse(options!.body as string)).toEqual({ person_id: "p1", request_id: expect.any(String) });
  expect(options?.credentials).toBe("include");
});

it("allows read-only history without send controls and labels outcomes honestly", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [attempt, { ...attempt, id: "a2", status: "failed" }, { ...attempt, id: "a3", status: "unknown" }, { ...attempt, id: "a4", status: "prepared" }] })));
  render(view("READ_ONLY"));
  expect(await screen.findByText("SMTP angenommen (kein Zustellnachweis)")).toBeVisible();
  expect(screen.getByText("Fehlgeschlagen")).toBeVisible();
  expect(screen.getByText("Ausgang unklar – vor erneutem Versand prüfen (vorbereitet)")).toBeVisible();
  expect(screen.getAllByText("Ausgang unklar – vor erneutem Versand prüfen").length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: /Versand bestätigen/ })).toBeNull();
  expect(screen.queryByLabelText("E-Mail-Empfänger")).toBeNull();
});

it.each(["prepared", "unknown"])("blocks a new attempt for existing %s status", async status => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [{ ...attempt, status, completed_at: null }] })));
  render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select(); expect(send()).toBeDisabled();
});

it("shows HTTP loading errors and reloads before permitting sends", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ detail: "Kein Zugriff" }, 403)).mockResolvedValue(json({ recipients, attempts: [] })));
  render(view()); expect(await screen.findByRole("alert")).toHaveTextContent("Kein Zugriff");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await screen.findByLabelText("E-Mail-Empfänger"); select(); expect(send()).toBeEnabled();
});

it("preserves request_id on an explicit network retry and locks double submits", async () => {
  let reject!: (error: Error) => void;
  let posts = 0;
  const fetch = vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method !== "POST") return json({ recipients, attempts: [] });
    posts++;
    if (posts === 1) return new Promise<Response>((_, no) => { reject = no; });
    return json(attempt);
  });
  vi.stubGlobal("fetch", fetch); render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select();
  const button = send(); fireEvent.click(button); fireEvent.click(button); await confirmInApp("E-Mail versenden"); expect(posts).toBe(1);
  await act(async () => reject(new TypeError("Netz getrennt")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Versandversuch: Der Server ist nicht erreichbar.");
  await waitFor(() => expect(screen.getByRole("button", { name: "Denselben Versandversuch wiederholen" })).toBeEnabled());
  expect(fetch.mock.calls.filter(([, options]) => !options?.method).length).toBe(2);
  fireEvent.click(screen.getByRole("button", { name: "Denselben Versandversuch wiederholen" }));
  await confirmInApp("E-Mail versenden");
  await waitFor(() => expect(posts).toBe(2));
  const bodies = fetch.mock.calls.filter(([, options]) => options?.method === "POST").map(([, options]) => JSON.parse(options!.body as string));
  expect(bodies[1]).toEqual(bodies[0]);
});

it("refetches network failures and prevents retry when the observed outcome is unresolved", async () => {
  let posted = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === "POST") { posted = true; throw new TypeError("Netzfehler"); }
    return json({ recipients, attempts: posted ? [{ ...attempt, status: "unknown", completed_at: null }] : [] });
  }));
  render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select(); fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  await screen.findAllByText("Ausgang unklar – vor erneutem Versand prüfen");
  expect(screen.getByRole("button", { name: "Denselben Versandversuch wiederholen" })).toBeDisabled();
});

it.each(["accepted", "failed"])("uses a fresh request_id only for an explicit new completed %s attempt", async status => {
  let posts = 0;
  const fetch = vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method === "POST") { posts++; return json({ ...attempt, status }); }
    return json({ recipients, attempts: posts ? [{ ...attempt, status }] : [] });
  });
  vi.stubGlobal("fetch", fetch); render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select(); fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  await waitFor(() => expect(send()).toBeEnabled()); fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  await waitFor(() => expect(posts).toBe(2));
  const bodies = fetch.mock.calls.filter(([, options]) => options?.method === "POST").map(([, options]) => JSON.parse(options!.body as string));
  expect(bodies[0].request_id).not.toBe(bodies[1].request_id);
});

it("discards stale document loads after navigation", async () => {
  let resolve!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn((url: string) => url.endsWith("doc1") ? new Promise<Response>(yes => { resolve = yes; }) : Promise.resolve(json({ recipients: [{ ...recipients[0], name: "Neues Dokument" }], attempts: [] }))));
  const { rerender } = render(view()); rerender(view("OWNER_ADMIN", "doc2"));
  await screen.findByRole("option", { hidden: true, name: "Neues Dokument" });
  await act(async () => resolve(json({ recipients, attempts: [attempt] })));
  expect(screen.queryByRole("option", { hidden: true, name: "Anna Beispiel" })).toBeNull();
  expect(send()).toBeDisabled();
});

it.each(["prepared", "unknown"])("never retries or creates a new attempt automatically after POST returns %s", async status => {
  const fetch = vi.fn(async (_url: string, options?: RequestInit) => options?.method === "POST"
    ? json({ ...attempt, status, completed_at: null }) : json({ recipients, attempts: [] }));
  vi.stubGlobal("fetch", fetch); render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select(); fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  await screen.findAllByText("Ausgang unklar – vor erneutem Versand prüfen");
  await waitFor(() => expect(screen.queryByText("Versand läuft...")).toBeNull());
  expect(send()).toBeDisabled();
  expect(fetch.mock.calls.filter(([, options]) => options?.method === "POST")).toHaveLength(1);
});

it("blocks stale history after a refresh failure until a successful explicit reload", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(json({ recipients, attempts: [] }))
    .mockResolvedValueOnce(json({ detail: "Historie nicht verfügbar" }, 503))
    .mockResolvedValueOnce(json({ recipients, attempts: [] }));
  vi.stubGlobal("fetch", fetch); render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select();
  fireEvent.click(screen.getByRole("button", { name: "Versandhistorie neu laden" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Versandhistorie konnte nicht geladen werden: Historie nicht verfügbar");
  expect(screen.getByText(/möglicherweise veraltet/)).toBeVisible(); expect(send()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await waitFor(() => expect(send()).toBeEnabled()); expect(screen.queryByRole("alert")).toBeNull();
});

it("ignores late POST responses after switching documents", async () => {
  let resolve!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => options?.method === "POST"
    ? new Promise<Response>(yes => { resolve = yes; }) : json({ recipients, attempts: [] })));
  const { rerender } = render(view()); await screen.findByLabelText("E-Mail-Empfänger"); select(); fireEvent.click(send()); await confirmInApp("E-Mail versenden");
  rerender(view("OWNER_ADMIN", "doc2")); await screen.findByLabelText("E-Mail-Empfänger");
  await act(async () => resolve(json(attempt)));
  expect(screen.queryByText("SMTP angenommen (kein Zustellnachweis)")).toBeNull();
  expect(nativeSelect(screen.getByLabelText("E-Mail-Empfänger"))).toHaveValue(""); expect(send()).toBeDisabled();
});


it.each(["dunning", "settlement", "invitation"] as const)("links each %s attempt to its stored PDF, including for read-only users", async kind => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [attempt, { ...attempt, id: "a2", status: "prepared", completed_at: null }] })));
  render(view("READ_ONLY", "doc1", kind));
  const links = await screen.findAllByRole("link", { name: "Versand-PDF öffnen" });
  expect(links).toHaveLength(2);
  expect(links.map(link => link.getAttribute("href"))).toEqual([
    `/api/mail/${kind}/doc1/a1/pdf`, `/api/mail/${kind}/doc1/a2/pdf`,
  ]);
  for (const link of links) {
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener");
  }
});

const missingAddress = { code: "owner_address_missing", owners: [{ person_id: "p9", name: "Anna Berg" }] };
const inRouter = (role = "OWNER_ADMIN") => <MemoryRouter>{view(role, "meeting1", "invitation")}</MemoryRouter>;

it.each(["OWNER_ADMIN", "CLERK", "READ_ONLY"])("names the owner without a postal address in a note, not an error, for %s", async role => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [attempt], blocker: missingAddress })));
  render(inRouter(role));
  const note = await screen.findByRole("note");
  expect(note).toHaveTextContent("Für die Einladung fehlt die Postanschrift von:");
  expect(within(note).getByRole("link", { name: "Anna Berg" })).toHaveAttribute("href", "/personen/p9");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText(/konnte nicht geladen werden|HTTP 422/)).toBeNull();
  expect(screen.queryByText(/möglicherweise veraltet/)).toBeNull();
  // No send controls while the precondition is open, but the attempts stay listed.
  expect(screen.queryByLabelText("E-Mail-Empfänger")).toBeNull();
  expect(screen.queryByRole("button", { name: /Versand bestätigen/ })).toBeNull();
  expect(screen.getByText("SMTP angenommen (kein Zustellnachweis)")).toBeVisible();
  expect(screen.getByRole("link", { name: "Versand-PDF öffnen" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Versandhistorie neu laden" })).toBeEnabled();
});

it("names every owner without a postal address and links each person", async () => {
  const owners = [{ person_id: "p9", name: "Anna Berg" }, { person_id: "p8", name: "Karl Weiß" }, { person_id: "p7", name: "" }];
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [], blocker: { code: "owner_address_missing", owners } })));
  render(inRouter());
  const note = await screen.findByRole("note");
  expect(note).toHaveTextContent("Für die Einladung fehlt die Postanschrift von:");
  expect(within(note).getAllByRole("link").map(link => link.textContent)).toEqual(["Anna Berg", "Karl Weiß", "Person ohne Namen"]);
  expect(within(note).getAllByRole("link").map(link => link.getAttribute("href"))).toEqual(["/personen/p9", "/personen/p8", "/personen/p7"]);
});

it("says that no owner is entered at the meeting date and links the units of the property", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients: [], attempts: [], blocker: { code: "no_owner_at_meeting_date", property_id: "prop1" } })));
  render(inRouter());
  const note = await screen.findByRole("note");
  expect(note).toHaveTextContent("Zum Versammlungstermin ist noch kein Eigentümer eingetragen.");
  expect(within(note).getByRole("link", { name: "Einheiten" })).toHaveAttribute("href", "/objekte/prop1");
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByLabelText("E-Mail-Empfänger")).toBeNull();
  expect(screen.getByText("Keine Versandversuche vorhanden.")).toBeVisible();
});

it("offers the recipients again once the history has no open precondition", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ recipients, attempts: [], blocker: missingAddress }))
    .mockResolvedValue(json({ recipients, attempts: [], blocker: null })));
  render(inRouter());
  await screen.findByRole("note");
  fireEvent.click(screen.getByRole("button", { name: "Versandhistorie neu laden" }));
  await screen.findByLabelText("E-Mail-Empfänger");
  expect(screen.queryByRole("note")).toBeNull();
});

it("keeps the error line for a real load failure of an invitation history", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Interner Fehler" }, 500)));
  render(inRouter());
  expect(await screen.findByRole("button", { name: "Erneut laden" })).toBeEnabled();
  expect(await screen.findByRole("alert")).toHaveTextContent("Versandhistorie konnte nicht geladen werden: Interner Fehler");
  expect(screen.queryByRole("note")).toBeNull();
});


it("labels every settlement history cell and uses a dash for an unavailable recipient name", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ recipients, attempts: [{ ...attempt, person_id: "former-recipient-id" }, { ...attempt, id: "a2" }] })));
  render(view("READ_ONLY", "doc1", "settlement"));
  const table = await screen.findByRole("table");
  for (const cell of within(table).getAllByRole("cell")) expect(cell).toHaveAttribute("data-label", expect.stringMatching(/\S/));
  expect(within(table).getByRole("cell", { name: "—" })).toBeVisible();
  expect(within(table).getByRole("cell", { name: "Anna Beispiel" })).toBeVisible();
  expect(table).not.toHaveTextContent("former-recipient-id");
});

it("says in German that the server could not be reached and breaks a long name and address without spelling them out", async () => {
  const name = "N".repeat(70), email = `${"e".repeat(60)}@example.invalid`;
  vi.stubGlobal("fetch", vi.fn()
    .mockResolvedValueOnce(json({ recipients: [{ person_id: "p", name, email }], attempts: [{ ...attempt, person_id: "p", email }] }))
    .mockRejectedValue(new TypeError("Failed to fetch")));
  const view_ = render(view());
  await screen.findByLabelText("E-Mail-Empfänger");
  const cells = Array.from(view_.container.querySelectorAll("tbody td")).slice(0, 2);
  for (const cell of cells) expect(cell.querySelector(".breakable-token")).not.toBeNull();
  expect(view_.container.querySelector(".cell-name")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Versandhistorie neu laden" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Der Server ist nicht erreichbar.");
  expect(alert).not.toHaveTextContent("Failed to fetch");
});
