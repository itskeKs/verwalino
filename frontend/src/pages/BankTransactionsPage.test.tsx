import { chooseOption, nativeSelect } from "../test/select";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation, useNavigate, type Location, type MemoryRouterProps } from "react-router-dom";
import type { BankAssignmentLine } from "../api/types";
import { AuthCtx, type AuthContextValue } from "../auth/useAuth";
import { BankTransactionsPage } from "./BankTransactionsPage";

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
const transaction = { id: "tx", bank_account_id: "a", booking_date: "2026-01-02", value_date: "2026-01-03", amount: "-1234567890123456.78", counterparty_name: "Muster GmbH", counterparty_iban: "DE123", purpose: "Heizung", status: "NEU" };
const preview = { count: 3, new_count: 3, duplicate_count: 0, imported_count: 0, total_amount: "12.30", new_total_amount: "12.30", date_from: "2026-01-02", date_to: "2026-01-03", transactions: [{ ...transaction, import_hash: "hash", is_duplicate: false }], preview_truncated: true };
const auth = (role = "OWNER_ADMIN"): AuthContextValue => ({ loading: false, session: { role, user_id: "user", organization_id: "org" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() });
function setup(handler?: (url: string, options?: RequestInit) => Promise<Response>, role = "OWNER_ADMIN", initial = "/bankkonten/a/umsaetze?import=1") {
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    if (handler) return handler(url, options);
    return fallback(url);
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<AuthCtx.Provider value={auth(role)}><MemoryRouter initialEntries={[initial]}><Link to="/bankkonten/b/umsaetze?import=1">Anderes Konto</Link><Routes><Route path="/bankkonten/:id/umsaetze" element={<BankTransactionsPage />} /></Routes></MemoryRouter></AuthCtx.Provider>);
  return fetchMock;
}
function fallback(url: string) {
  return Promise.resolve(json(isTransactionList(url) ? { items: [transaction], next_offset: null } : { id: url.split("/").pop(), label: "Hauskonto", iban: "DE123" }));
}
const isTransactionList = (url: string) => url.includes("/bank-transactions?") || url.includes("/transactions?");
const choose = (name = "umsatz.csv") => fireEvent.change(screen.getByLabelText("Kontoauszug"), { target: { files: [new File(["csv"], name, { type: "text/csv" })] } });
afterEach(() => vi.unstubAllGlobals());
// A sum stands in a span of its own, so a sentence that holds one is compared by the whole text of its element.
const wholeText = (tag: string, expected: string | RegExp) => (_: string, element: Element | null) => element?.tagName === tag
  && (typeof expected === "string" ? element.textContent === expected : expected.test(element.textContent ?? ""));

it("lädt Konto und exakte deutsche Beträge, paginiert und setzt Filter auf Seite 0 zurück", async () => {
  const fetchMock = setup(async url => {
    if (!isTransactionList(url)) return fallback(url);
    const params = new URL(url, "http://test").searchParams;
    return json({ items: [{ ...transaction, purpose: params.get("offset") === "50" ? "Seite zwei" : "Heizung" }], next_offset: params.get("offset") === "50" ? null : 50 });
  });
  expect(await screen.findByText("Heizung")).toBeInTheDocument();
  expect(within(screen.getByRole("table")).getByText("-1.234.567.890.123.456,78 €")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /Hauskonto/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
  expect(await screen.findByText("Seite zwei")).toBeInTheDocument();
  chooseOption(screen.getByLabelText("Status"), "ZUGEORDNET");
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes("status=ZUGEORDNET") && url.includes("offset=0") && url.includes("limit=50"))).toBe(true));
  expect(await screen.findByText("Heizung")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Zurück" })).toBeNull();
});

it.each([{ items: [] }, { items: [transaction] }])("does not render paging controls on an unpaged bank list ($items.length rows)", async ({ items }) => {
  setup(async url => isTransactionList(url) ? json({ items, next_offset: null }) : fallback(url));
  await screen.findByText(items.length ? "Heizung" : "Keine Umsätze mit Status Neu.");
  expect(screen.queryByRole("button", { name: "Zurück" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Weiter" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Erneut laden" })).toBeNull();
});
it("shows only available bank pages, preserves clicked controls while loading and permits returning from a failed page", async () => {
  let finish!: (response: Response) => void;
  let fail!: (response: Response) => void;
  let laterLoads = 0;
  setup(url => {
    if (!isTransactionList(url)) return fallback(url);
    if (new URL(url, "http://test").searchParams.get("offset") === "0") {
      return Promise.resolve(json({ items: [transaction], next_offset: 50 }));
    }
    return new Promise(resolve => {
      if (laterLoads++ === 0) finish = resolve;
      else fail = resolve;
    });
  });
  const next = await screen.findByRole("button", { name: "Weiter" });
  expect(screen.queryByRole("button", { name: "Zurück" })).toBeNull();
  fireEvent.click(next);
  expect(screen.getByRole("button", { name: "Weiter" })).toBe(next);
  expect(next).toBeDisabled();
  expect(screen.getByRole("heading", { name: "Umsätze" })).toHaveFocus();
  await act(async () => finish(json({ items: [{ ...transaction, id: "last", purpose: "Letzter Umsatz" }], next_offset: null })));
  await screen.findByText("Letzter Umsatz");
  expect(screen.queryByRole("button", { name: "Weiter" })).toBeNull();
  const previous = screen.getByRole("button", { name: "Zurück" });
  fireEvent.click(previous);
  expect(screen.getByRole("button", { name: "Zurück" })).toBe(previous);
  expect(previous).toBeDisabled();
  await screen.findByText("Heizung");
  fireEvent.click(screen.getByRole("button", { name: "Weiter" }));
  await act(async () => fail(json({ detail: "Liste nicht verfügbar" }, 503)));
  expect(await screen.findByRole("alert")).toHaveTextContent("Liste nicht verfügbar");
  expect(screen.queryByRole("button", { name: "Weiter" })).toBeNull();
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Zurück" }));
  await screen.findByText("Heizung");
  expect(screen.queryByRole("button", { name: "Zurück" })).toBeNull();
});

it("hides forward when refreshing after a mutation fails on a page with a known next offset", async () => {
  let ignored = false;
  let fail = true;
  setup(async url => {
    if (url.endsWith("/ignore")) { ignored = true; return json({ status: "IGNORIERT" }); }
    if (!isTransactionList(url)) return fallback(url);
    if (ignored && fail) return json({ detail: "Liste nicht verfügbar" }, 503);
    return json({ items: [ignored ? { ...transaction, id: "replacement", purpose: "Ersatz" } : transaction], next_offset: 50 });
  });
  await screen.findByRole("button", { name: "Weiter" });
  fireEvent.click(await screen.findByRole("button", { name: "Ignorieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Liste nicht verfügbar");
  expect(screen.queryByRole("button", { name: "Weiter" })).toBeNull();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("button", { name: "Weiter" })).toBeEnabled();
});
it("offers a way back when ignoring the final transaction on a later page", async () => {
  let ignored = false;
  const fetchMock = setup(async url => {
    if (url.endsWith("/ignore")) { ignored = true; return json({ status: "IGNORIERT" }); }
    if (!isTransactionList(url)) return fallback(url);
    const offset = new URL(url, "http://test").searchParams.get("offset");
    return offset === "0" ? json({ items: [transaction], next_offset: ignored ? null : 50 })
      : json({ items: ignored ? [] : [{ ...transaction, id: "last", purpose: "Letzter Umsatz" }], next_offset: null });
  });
  fireEvent.click(await screen.findByRole("button", { name: "Weiter" }));
  await screen.findByText("Letzter Umsatz");
  fireEvent.click(await screen.findByRole("button", { name: "Ignorieren" }));
  expect(await screen.findByText("Keine Umsätze mit Status Neu.")).toBeVisible();
  expect(screen.queryByText("Letzter Umsatz")).toBeNull();
  expect(screen.queryByRole("button", { name: "Weiter" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Zurück" }));
  expect(await screen.findByText("Heizung")).toBeVisible();
  expect(fetchMock.mock.calls.filter(([url]) => isTransactionList(url)).at(-1)?.[0]).toContain("offset=0");
});

it("sendet nur Vorschau bis zur expliziten Übernahme und meldet wiederholte Importe mit 0 neuen Umsätzen", async () => {
  let writes = 0;
  const fetchMock = setup(async (url) => {
    if (url.includes("/imports")) return json(url.endsWith("dry_run=true") ? { ...preview, new_count: writes ? 0 : 3, duplicate_count: writes ? 3 : 0 } : { ...preview, imported_count: writes++ ? 0 : 3 });
    return fallback(url);
  });
  await screen.findByText("Heizung");
  choose();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  await screen.findByRole("heading", { name: "Importvorschau" });
  expect(writes).toBe(0);
  const call = fetchMock.mock.calls.find(([url]) => url.endsWith("dry_run=true"))!;
  expect(call[0]).toBe("/api/bank-accounts/a/imports?dry_run=true");
  expect(call[1]).toMatchObject({ method: "POST", credentials: "include" });
  expect(call[1]?.body).toBeInstanceOf(FormData);
  expect((call[1]?.body as FormData).get("file")).toBeInstanceOf(File);
  expect(screen.getByText(/Vorschau.*gekürzt/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Übernehmen" }));
  await screen.findByText("3 neue Umsätze importiert.");
  // The banner and the revision bump commit together; the list reload is issued by the load effect, which flushes after the banner.
  await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => isTransactionList(url)).length).toBeGreaterThan(1));
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  await screen.findByRole("heading", { name: "Importvorschau" });
  fireEvent.click(screen.getByRole("button", { name: "Übernehmen" }));
  await screen.findByText("0 neue Umsätze importiert.");
});

it("verwirft eine Vorschau nach Dateiwechsel und schützt laufende Requests vor Doppelklicks", async () => {
  let resolve!: (response: Response) => void;
  const fetchMock = setup(url => url.includes("/imports") ? new Promise<Response>(r => { resolve = r; }) : fallback(url));
  await screen.findByText("Heizung");
  choose();
  const button = screen.getByRole("button", { name: "Vorschau erstellen" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(fetchMock.mock.calls.filter(([url]) => url.includes("/imports"))).toHaveLength(1);
  choose("neu.csv");
  await act(async () => resolve(json(preview)));
  expect(screen.queryByRole("heading", { name: "Importvorschau" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Übernehmen" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  await act(async () => resolve(json(preview)));
  await screen.findByRole("heading", { name: "Importvorschau" });
  choose("dritte.csv");
  expect(screen.queryByRole("button", { name: "Übernehmen" })).not.toBeInTheDocument();
});

it("zeigt API- und Netzwerkfehler beim Import und bietet keine Übernahme ohne Vorschau", async () => {
  let attempts = 0;
  setup(async url => {
    if (!url.includes("/imports")) return fallback(url);
    if (attempts++ === 0) return json({ detail: "CSV ungültig" }, 422);
    throw new TypeError("Netzwerk nicht erreichbar");
  });
  await screen.findByText("Heizung");
  choose();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  await screen.findByText("CSV ungültig");
  expect(screen.queryByRole("button", { name: "Übernehmen" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  await screen.findByText("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
});

it("zeigt Lade-, Fehler- und Leerzustände der Liste", async () => {
  let resolve!: (response: Response) => void;
  let attempts = 0;
  setup(url => {
    if (!isTransactionList(url)) return fallback(url);
    if (attempts++ === 0) return new Promise<Response>(r => { resolve = r; });
    return Promise.resolve(json({ items: [], next_offset: null }));
  });
  expect(screen.getByText("Wird geladen …")).toBeInTheDocument();
  await act(async () => resolve(json({ detail: "Liste nicht verfügbar" }, 503)));
  await screen.findByText("Liste nicht verfügbar");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
});

it("lässt READ_ONLY Umsätze sehen, aber auch bei import=1 keinen Import auslösen", async () => {
  setup(undefined, "READ_ONLY");
  await screen.findByText("Heizung");
  expect(screen.queryByLabelText("Kontoauszug")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Kontoauszug importieren" })).not.toBeInTheDocument();
});

it("übernimmt beim Kontowechsel weder alte Liste noch alte Importvorschau", async () => {
  let resolveList!: (response: Response) => void;
  let resolveImport!: (response: Response) => void;
  setup(url => {
    if (url.includes("/a/imports")) return new Promise<Response>(r => { resolveImport = r; });
    if ((url.includes("/a/transactions") || isTransactionList(url) && url.includes("bank_account_id=a"))) return new Promise<Response>(r => { resolveList = r; });
    if ((url.includes("/b/transactions") || isTransactionList(url) && url.includes("bank_account_id=b"))) return Promise.resolve(json({ items: [], next_offset: null }));
    return fallback(url);
  });
  await screen.findByLabelText("Kontoauszug");
  choose();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  fireEvent.click(screen.getByRole("link", { name: "Anderes Konto" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  await act(async () => { resolveList(json({ items: [transaction], next_offset: null })); resolveImport(json(preview)); });
  expect(screen.queryByText("Heizung")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Importvorschau" })).not.toBeInTheDocument();
});

it("sperrt doppelte Übernahme und zeigt Übernahmefehler ohne Erfolgsmeldung", async () => {
  let resolve!: (response: Response) => void;
  const fetchMock = setup(url => {
    if (url.endsWith("dry_run=true")) return Promise.resolve(json(preview));
    if (url.endsWith("dry_run=false")) return new Promise<Response>(r => { resolve = r; });
    return fallback(url);
  });
  await screen.findByText("Heizung");
  choose();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  const takeOver = await screen.findByRole("button", { name: "Übernehmen" });
  fireEvent.click(takeOver);
  fireEvent.click(takeOver);
  expect(takeOver).toBeDisabled();
  expect(screen.getByLabelText("Kontoauszug")).toBeDisabled();
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("dry_run=false"))).toHaveLength(1);
  await act(async () => resolve(json({ detail: "Import fehlgeschlagen" }, 503)));
  await screen.findByText("Import fehlgeschlagen");
  expect(screen.queryByText(/neue Umsätze importiert/)).not.toBeInTheDocument();
  expect(takeOver).toBeEnabled();
});

it("beschriftet den Statusfilter eindeutig ohne Optionstexte im Label", async () => {
  setup();
  await screen.findByText("Heizung");
  const select = screen.getByRole("combobox") as HTMLButtonElement;
  expect(select.labels?.[0].textContent).toBe("Status");
  const row = select.closest(".ui-select")?.parentElement;
  expect(row).toHaveClass("select-caption-stack");
  expect(select.labels?.[0].parentElement).toBe(row);
});

it("bietet alle vom Import unterstützten Dateiformate an", async () => {
  setup();
  await screen.findByText("Heizung");
  const input = screen.getByLabelText("Kontoauszug") as HTMLInputElement;
  for (const extension of [".csv", ".xml", ".zip"]) expect(input.accept.split(",")).toContain(extension);
});

it("öffnet den Import erst auf Wunsch, wenn import=1 nicht gesetzt ist", async () => {
  setup(undefined, "CLERK", "/bankkonten/a/umsaetze");
  await screen.findByText("Heizung");
  expect(screen.queryByLabelText("Kontoauszug")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Kontoauszug importieren" }));
  expect(screen.getByLabelText("Kontoauszug")).toBeInTheDocument();
});

const cold = { payment_type: "KALTMIETE", amount: "700.00", open_amount: "700.00", period_year: 2026, period_month: 1, lease_agreement_id: "lease", tenant_profile_id: "tenant", owner_profile_id: null };
const utilities = { ...cold, payment_type: "NK_VORAUSZAHLUNG", amount: "150.00", open_amount: "150.00" };
const suggestion = { target_name: "Anna Muster", confidence: "HIGH", lines: [cold, utilities], reasons: ["IBAN und Warmmiete passen"], requires_review: false, unallocated_amount: "0.00" };
const warm = { ...transaction, amount: "850.00", suggestions: [suggestion] };
const targets: Record<string, unknown> = {
  "/api/cost-entries": [
    { id: "cost", property_id: "property", status: "confirmed", superseded_by_id: null, document_number: "Strom Sonnenhof", invoice_date: "2026-01-01", gross_amount: "120.00", bank_open_amount: "60.00" },
    { id: "paid", property_id: "property", status: "confirmed", superseded_by_id: null, document_number: "Bezahlt", gross_amount: "60.00", bank_open_amount: "0.00" },
    { id: "draft", property_id: "property", status: "needs_review", superseded_by_id: null, document_number: "Entwurf", bank_open_amount: "60.00" },
    { id: "old", property_id: "property", status: "confirmed", superseded_by_id: "cost", document_number: "Ersetzt", bank_open_amount: "60.00" },
    { id: "foreign", property_id: "foreign", status: "confirmed", superseded_by_id: null, document_number: "Fremd", bank_open_amount: "60.00" },
  ],
  "/api/units": [{ id: "unit", property_id: "property", number: "1" }, { id: "foreign-unit", property_id: "foreign", number: "Fremd" }],
  "/api/leases": [{ id: "lease", unit_id: "unit", tenant_profile_id: "tenant", valid_from: "2025-01-01", valid_to: null }, { id: "foreign-lease", unit_id: "foreign-unit", tenant_profile_id: "tenant", valid_from: "2025-01-01", valid_to: null }],
  "/api/tenant-profiles": [{ id: "tenant", person_id: "person" }],
  "/api/owner-profiles": [{ id: "owner", person_id: "person" }],
  "/api/persons": [{ id: "person", first_name: "Anna", last_name: "Muster" }],
  "/api/ownership": [{ id: "ownership", unit_id: "unit", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: null }],
};
function assignmentSetup(item: unknown = warm, role = "OWNER_ADMIN", mutation?: (url: string, options?: RequestInit) => Promise<Response>, overrides: Record<string, unknown> = {}) {
  let processed = false;
  return setup(async (url, options) => {
    if (options?.method === "POST" && /\/(assign|ignore)$/.test(url)) {
      if (mutation) return mutation(url, options);
      processed = true;
      return json({ id: "tx", status: url.endsWith("/ignore") ? "IGNORIERT" : "ZUGEORDNET", payments: [] });
    }
    if (isTransactionList(url)) return json({ items: processed ? [] : [item], next_offset: null });
    const path = url.split("?")[0];
    const known = { ...targets, ...overrides };
    if (path in known) return json(known[path]);
    return json({ id: "a", property_id: "property", label: "Hauskonto", iban: "DE123" });
  }, role, "/bankkonten/a/umsaetze");
}
const posts = (fetchMock: ReturnType<typeof assignmentSetup>) => fetchMock.mock.calls.filter(([, options]) => options?.method === "POST");
// A field of the split form is there before the targets have arrived, and stays disabled until then.
async function loadedField(label: string) {
  const field = await screen.findByLabelText(label);
  await waitFor(() => expect(field).toBeEnabled());
  return field;
}

it("assigns a negative bank debit to one existing cost and shows the remaining coverage", async () => {
  const fetchMock = assignmentSetup({ ...warm, amount: "-60.00", suggestions: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const dialog = await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  const picker = await within(dialog).findByLabelText("Kostenposition");
  const option = await within(nativeSelect(picker)).findByRole("option", { hidden: true, name: /Strom Sonnenhof.*60,00.*120,00/ });
  // No element holds a sum together inside an option: the space before the sign does not break.
  expect(option.textContent).toBe("Strom Sonnenhof · offen: 60,00\u00a0€ · gesamt: 120,00\u00a0€");
  for (const excluded of ["Bezahlt", "Entwurf", "Ersetzt", "Fremd"]) expect(within(nativeSelect(picker)).queryByRole("option", { hidden: true, name: new RegExp(excluded) })).not.toBeInTheDocument();
  chooseOption(picker, "cost");
  fireEvent.click(within(dialog).getByRole("button", { name: "Kostenposition zuordnen" }));
  await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string)).toEqual({ cost_entry_id: "cost" });
});

it("keeps outgoing refund and reserve assignment available when choosing payment booking", async () => {
  assignmentSetup({ ...warm, amount: "-60.00", suggestions: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const mode = await screen.findByLabelText("Zuordnen als");
  chooseOption(mode, "payment");
  expect(await screen.findByLabelText("Zahlungstyp")).toBeInTheDocument();
  expect(screen.getByRole("option", { hidden: true, name: "Rücklagenentnahme" })).toBeInTheDocument();
});

it("keeps the selected cost after a concurrent coverage conflict and can refresh the costs", async () => {
  const fetchMock = assignmentSetup({ ...warm, amount: "-60.00", suggestions: [] }, "OWNER_ADMIN", async () =>
    json({ detail: "Der offene Betrag wurde inzwischen geändert." }, 409));
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const picker = await screen.findByLabelText("Kostenposition");
  await screen.findByRole("option", { hidden: true, name: /Strom Sonnenhof/ });
  chooseOption(picker, "cost");
  fireEvent.click(screen.getByRole("button", { name: "Kostenposition zuordnen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der offene Betrag wurde inzwischen geändert.");
  expect(nativeSelect(picker)).toHaveValue("cost");
  fireEvent.click(screen.getByRole("button", { name: "Kostenpositionen neu laden" }));
  await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.startsWith("/api/cost-entries?")).length).toBe(2));
  expect(nativeSelect(picker)).toHaveValue("");
});

it("lays out split rows as full-width form grids with shared actions at the bottom", async () => {
  assignmentSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const dialog = await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  await within(dialog).findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  const form = dialog.querySelector("form")!;
  expect(form).toHaveClass("form-grid", "min-w-0");
  expect(form.querySelector("fieldset")).toHaveClass("contents", "min-w-0");
  for (const row of within(dialog).getAllByRole("group", { name: /Splitzeile/ })) {
    expect(row).toHaveClass("form-grid", "form-full-width", "min-w-0");
    for (const name of ["Mietvertrag", "Notiz"]) {
      expect(within(row).getByLabelText(name).closest("label")).toHaveClass("form-full-width");
    }
  }
  const submit = within(dialog).getByRole("button", { name: "Zuordnung buchen" });
  const cancel = within(dialog).getByRole("button", { name: "Abbrechen" });
  expect(submit.parentElement).toHaveClass("dialog-footer");
  expect(cancel.parentElement).toBe(submit.parentElement);
  expect((submit as HTMLButtonElement).form).toBe(form);
});

it("shows a structured rent counterparty refusal in the split form and allows retry", async () => {
  const message = "Dieser Zahlungstyp gehört zu einem Mietverhältnis, nicht zu einem Eigentümer.";
  const mutation = vi.fn()
    .mockResolvedValueOnce(json({ detail: { code: "PAYMENT_COUNTERPARTY_TYPE_MISMATCH", message } }, 422))
    .mockResolvedValueOnce(json({ id: "tx", status: "ZUGEORDNET", payments: [] }));
  const fetchMock = assignmentSetup(warm, "OWNER_ADMIN", mutation);
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const dialog = await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  await within(dialog).findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  expect(within(dialog).queryByLabelText("Eigentümer")).not.toBeInTheDocument();

  const submit = within(dialog).getByRole("button", { name: "Zuordnung buchen" });
  fireEvent.click(submit);
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(message);
  expect(within(dialog).getAllByLabelText("Betrag (EUR)")[0]).toHaveValue("700,00");
  expect(within(dialog).getAllByLabelText("Betrag (EUR)")[0]).toHaveAttribute("placeholder", "700,00");
  expect(nativeSelect(within(dialog).getAllByLabelText("Mietvertrag")[0])).toHaveValue("lease");
  expect(submit).toBeEnabled();

  fireEvent.click(submit);
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  expect(posts(fetchMock)).toHaveLength(2);
});

it("locks split fields and actions during a double submission and retains inputs after refusal", async () => {
  let finish!: (response: Response) => void;
  const fetchMock = assignmentSetup(warm, "OWNER_ADMIN", () => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  const note = screen.getAllByLabelText("Notiz")[0];
  fireEvent.change(note, { target: { value: "April geprüft" } });
  const submit = screen.getByRole("button", { name: "Zuordnung buchen" });
  fireEvent.click(submit);
  fireEvent.click(submit);
  expect(posts(fetchMock)).toHaveLength(1);
  for (const control of [submit, note, screen.getByRole("button", { name: "Abbrechen" }), screen.getByRole("button", { name: "Zeile hinzufügen" }), ...screen.getAllByLabelText("Betrag (EUR)")]) {
    expect(control).toBeDisabled();
  }
  await act(async () => finish(json({ detail: "Buchung derzeit nicht möglich" }, 409)));
  expect(await screen.findByRole("alert")).toHaveTextContent("Buchung derzeit nicht möglich");
  expect(note).toHaveValue("April geprüft");
  expect(note).toBeEnabled();
  expect(screen.getAllByLabelText("Betrag (EUR)")[0]).toHaveValue("700,00");
  expect(submit).toBeEnabled();
});

it("übernimmt Warmmiete über die globale Kontoliste mit exakt 700 KALT und 150 NK ohne Vorschlagsmetadaten", async () => {
  const fetchMock = assignmentSetup();
  await screen.findByText("IBAN und Warmmiete passen");
  expect(screen.getByText("Anna Muster · hohe Übereinstimmung")).toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([url]) => url.startsWith("/api/bank-transactions?") && url.includes("bank_account_id=a") && url.includes("status=NEU"))).toBe(true);
  expect(posts(fetchMock)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Vorschlag übernehmen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(posts(fetchMock)).toHaveLength(1);
  expect(posts(fetchMock)[0][0]).toBe("/api/bank-transactions/tx/assign");
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string)).toEqual({ lines: [cold, utilities].map(({ payment_type, amount, period_year, period_month, lease_agreement_id, tenant_profile_id }) => ({ payment_type, amount, period_year, period_month, lease_agreement_id, tenant_profile_id })) });
});

it.each([
  ["850.00", "LOW", "geringe Übereinstimmung"],
  ["-850.00", "MEDIUM", "mittlere Übereinstimmung"],
  ["850.00", "HIGH", "hohe Übereinstimmung"],
] as const)("shows German direction and confidence labels in the dossier and split dialog (%s, %s)", async (amount, confidence, label) => {
  assignmentSetup({ ...warm, amount, suggestions: [{ ...suggestion, confidence }] });
  const dossier = await screen.findByRole("region", { name: "Umsatzakte" });
  const outgoing = amount.startsWith("-");
  const direction = outgoing ? "Ausgang" : "Eingang";
  expect(await within(dossier).findByText(`Anna Muster · ${label}`)).toBeVisible();
  expect(within(dossier).getByText(`${direction} · Neu`)).toBeVisible();
  expect(dossier).not.toHaveTextContent(/\b(?:LOW|MEDIUM|HIGH|IN|OUT)\b/);
  fireEvent.click(within(dossier).getByRole("button", { name: "Aufteilen" }));
  const dialog = await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  expect(dialog).toHaveAccessibleDescription(new RegExp(`· ${direction}\\.`));
  expect(dialog.style.maxWidth).toBe("48rem");
  if (outgoing) chooseOption(within(dialog).getByLabelText("Zuordnen als"), "payment");
  expect(await within(dialog).findByText(`Anna Muster · ${label}`)).toBeVisible();
  expect(dialog).not.toHaveTextContent(/\b(?:LOW|MEDIUM|HIGH|IN|OUT)\b/);
});

// An owner's suggestion names the unit of each open item (#1125): Bernd pays 60,00 EUR for unit 2 (40,00) and the Stellplatz (20,00).
const hausgeld = { payment_type: "HAUSGELD_VORSCHUSS", period_year: 2026, period_month: 3, lease_agreement_id: null, tenant_profile_id: null, owner_profile_id: "owner" };
const ownerSuggestion = { target_name: "Anna Muster", confidence: "HIGH", reasons: ["IBAN stimmt überein."], requires_review: false, unallocated_amount: "0.00",
  lines: [{ ...hausgeld, amount: "40.00", open_amount: "40.00", unit_id: "unit" }, { ...hausgeld, amount: "20.00", open_amount: "20.00", unit_id: "unit-3" }] };
const twoUnits = { "/api/units": [{ id: "unit", property_id: "property", number: "2" }, { id: "unit-3", property_id: "property", number: "3" }],
  "/api/ownership": [{ id: "o1", unit_id: "unit", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: null }, { id: "o2", unit_id: "unit-3", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: null }] };

it("nennt die Einheit jedes vorgeschlagenen Postens und übernimmt den Vorschlag mit seinen Einheiten", async () => {
  const fetchMock = assignmentSetup({ ...warm, amount: "60.00", suggestions: [ownerSuggestion] }, "OWNER_ADMIN", undefined, twoUnits);
  expect(await screen.findByText(wholeText("LI", /Hausgeld-Vorschuss · März 2026 · Einheit 2 · 40,00 € \(offen: 40,00 €\)/))).toBeInTheDocument();
  expect(screen.getByText(wholeText("LI", /Hausgeld-Vorschuss · März 2026 · Einheit 3 · 20,00 € \(offen: 20,00 €\)/))).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Vorschlag übernehmen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string)).toEqual({ lines: [
    { payment_type: "HAUSGELD_VORSCHUSS", amount: "40.00", period_year: 2026, period_month: 3, owner_profile_id: "owner", unit_id: "unit" },
    { payment_type: "HAUSGELD_VORSCHUSS", amount: "20.00", period_year: 2026, period_month: 3, owner_profile_id: "owner", unit_id: "unit-3" }] });
});

it("füllt im Aufteilen-Dialog die Einheit jeder Zeile aus dem Vorschlag", async () => {
  assignmentSetup({ ...warm, amount: "60.00", suggestions: [{ ...ownerSuggestion, requires_review: true }] }, "OWNER_ADMIN", undefined, twoUnits);
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  const dialog = await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  // Both unit fields are there, still empty, before the targets have arrived.
  await waitFor(() => expect(within(dialog).getAllByLabelText("Einheit").map(select => nativeSelect(select).value)).toEqual(["unit", "unit-3"]));
});

it.each([
  { ...suggestion, confidence: "LOW" },
  { ...suggestion, requires_review: true },
  { ...suggestion, unallocated_amount: "1.00" },
  { ...suggestion, lines: [{ ...cold, amount: null }, { ...utilities, amount: null }], unallocated_amount: "600.00" },
  { ...suggestion, lines: [{ ...cold, amount: "850.001" }] },
  { ...suggestion, lines: [] },
])("öffnet unvollständige/prüfpflichtige Vorschläge ohne POST im Dialog ($confidence)", async candidate => {
  const fetchMock = assignmentSetup({ ...warm, suggestions: [candidate] });
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  expect(await screen.findByRole("dialog", { name: "Umsatz aufteilen" })).toBeInTheDocument();
  expect(posts(fetchMock)).toHaveLength(0);
});

it("erzwingt bei Teilzahlung 600 die exakte positive Aufteilung und behält Eingaben bei Fehlern", async () => {
  const fetchMock = assignmentSetup({ ...warm, amount: "600.00", suggestions: [{ ...suggestion, lines: [{ ...cold, amount: null }, { ...utilities, amount: null }], requires_review: true, unallocated_amount: "600.00" }] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findByRole("dialog");
  await waitFor(() => expect(nativeSelect(screen.getAllByLabelText("Mietvertrag")[0])).toHaveValue("lease"));
  const amounts = screen.getAllByLabelText("Betrag (EUR)");
  fireEvent.change(amounts[0], { target: { value: "500,01" } });
  fireEvent.change(amounts[1], { target: { value: "100,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/Summe/);
  expect(posts(fetchMock)).toHaveLength(0);
  fireEvent.change(amounts[0], { target: { value: "500,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string).lines.map((line: { amount: string }) => line.amount)).toEqual(["500.00", "100.00"]);
});

it("ermöglicht manuelle Miet- und Eigentümerziele ohne Vorschlag nur im Bankobjekt", async () => {
  const fetchMock = assignmentSetup({ ...warm, suggestions: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const lease = await screen.findByLabelText("Mietvertrag");
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  expect(screen.queryByRole("option", { hidden: true, name: /Fremd/ })).not.toBeInTheDocument();
  chooseOption(lease, "lease");
  fireEvent.change(screen.getByLabelText("Betrag (EUR)"), { target: { value: "700,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Zeile hinzufügen" }));
  chooseOption(screen.getAllByLabelText("Zahlungstyp")[1], "HAUSGELD_VORSCHUSS");
  chooseOption(screen.getByLabelText("Eigentümer"), "owner");
  fireEvent.change(screen.getAllByLabelText("Betrag (EUR)")[1], { target: { value: "150,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  const lines = JSON.parse(posts(fetchMock)[0][1]!.body as string).lines;
  expect(lines[0]).toMatchObject({ lease_agreement_id: "lease", tenant_profile_id: "tenant", amount: "700.00" });
  expect(lines[1]).toMatchObject({ owner_profile_id: "owner", amount: "150.00" });
  expect(lines[1]).not.toHaveProperty("tenant_profile_id");
  expect(lines[1]).not.toHaveProperty("lease_agreement_id");
});

it("zeigt negative Bankumsätze vorzeichenbehaftet, sendet aber positive Splitbeträge ohne direction", async () => {
  const fetchMock = assignmentSetup({ ...warm, amount: "-850.00" });
  await within(await screen.findByRole("table")).findByText("-850,00 €");
  fireEvent.click(screen.getByRole("button", { name: "Vorschlag übernehmen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  const lines = JSON.parse(posts(fetchMock)[0][1]!.body as string).lines;
  expect(lines.map((line: { amount: string }) => line.amount)).toEqual(["700.00", "150.00"]);
  expect(lines[0]).not.toHaveProperty("direction");
});

it.each(["READ_ONLY", "TENANT"]) ("versteckt alle Mutationsbuttons für %s", async role => {
  const fetchMock = assignmentSetup(warm, role);
  await screen.findByText("IBAN und Warmmiete passen");
  for (const name of ["Vorschlag übernehmen", "Aufteilen", "Ignorieren"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  expect(posts(fetchMock)).toHaveLength(0);
});

it.each(["ZUGEORDNET", "IGNORIERT"])("bietet für verarbeitete Umsätze (%s) keine Mutationen", async status => {
  assignmentSetup({ ...warm, status });
  await screen.findByText("Heizung");
  for (const name of ["Vorschlag übernehmen", "Aufteilen", "Ignorieren"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
});

it("ignoriert ausdrücklich und lädt denselben Statusfilter neu", async () => {
  const fetchMock = assignmentSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Ignorieren" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(posts(fetchMock)[0][0]).toBe("/api/bank-transactions/tx/ignore");
  expect(fetchMock.mock.calls.filter(([url]) => url.includes("status=NEU"))).toHaveLength(2);
});

it("sperrt doppelte Buchung synchron während eines laufenden Requests", async () => {
  let resolve!: (response: Response) => void;
  const fetchMock = assignmentSetup(warm, "CLERK", () => new Promise(r => { resolve = r; }));
  const button = await screen.findByRole("button", { name: "Vorschlag übernehmen" });
  fireEvent.click(button); fireEvent.click(button);
  expect(posts(fetchMock)).toHaveLength(1);
  expect(button).toBeDisabled();
  expect(screen.getByRole("button", { name: "Ignorieren" })).toBeDisabled();
  await act(async () => resolve(json({ detail: "Keine Buchungsberechtigung" }, 403)));
  expect(await screen.findByRole("alert")).toHaveTextContent("Keine Buchungsberechtigung");
  expect(button).toBeEnabled();
});

it.each([409, 422])("zeigt Buchungsfehler %s im Dialog ohne Eingabeverlust oder Erfolg", async status => {
  assignmentSetup(warm, "OWNER_ADMIN", async () => json({ detail: status === 409 ? "Bereits verarbeitet" : "Ungültige Zuordnung" }, status));
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(status === 409 ? "Bereits verarbeitet" : "Ungültige Zuordnung");
  expect(screen.getAllByLabelText("Betrag (EUR)")[0]).toHaveValue("700,00");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(screen.queryByText("Umsatz zugeordnet.")).not.toBeInTheDocument();
});

it("meldet Netzwerkfehler beim Ignorieren sichtbar und erlaubt Wiederholung", async () => {
  assignmentSetup(warm, "OWNER_ADMIN", async () => { throw new TypeError("Netzwerk nicht erreichbar"); });
  fireEvent.click(await screen.findByRole("button", { name: "Ignorieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.getByRole("button", { name: "Ignorieren" })).toBeEnabled();
});

it("verlangt bei mehreren passenden Vorschlägen explizite Auswahl im Dialog", async () => {
  const fetchMock = assignmentSetup({ ...warm, suggestions: [suggestion, { ...suggestion, target_name: "Andere Zuordnung" }] });
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  expect(posts(fetchMock)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Vorschlag 1 laden: Anna Muster" }));
  await waitFor(() => expect(nativeSelect(screen.getAllByLabelText("Mietvertrag")[0])).toHaveValue("lease"));
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(posts(fetchMock)).toHaveLength(1);
});

it.each(["-850.00", "0", "850.001", "1e3", "1000000000000.00", "NaN"])("verhindert ungültigen Splitbetrag %s vor dem POST", async amount => {
  const fetchMock = assignmentSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  fireEvent.change(screen.getAllByLabelText("Betrag (EUR)")[0], { target: { value: amount } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/Betrag.*positiven Betrag/);
  expect(posts(fetchMock)).toHaveLength(0);
});

it("retains an invalid deposit amount and then books the grouped amount to the selected lease", async () => {
  const fetchMock = assignmentSetup({ ...warm, amount: "2250.00", suggestions: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  chooseOption(screen.getByLabelText("Zahlungstyp"), "KAUTION");
  chooseOption(screen.getByLabelText("Mietvertrag"), "lease");
  const amount = screen.getByLabelText("Betrag (EUR)");
  const book = screen.getByRole("button", { name: "Zuordnung buchen" });
  fireEvent.change(amount, { target: { value: "abc" } });
  fireEvent.click(book);
  expect(await screen.findByRole("alert")).toHaveTextContent(/Betrag.*2\.250,00/);
  expect(amount).toHaveValue("abc");
  expect(nativeSelect(screen.getByLabelText("Mietvertrag"))).toHaveValue("lease");
  expect(posts(fetchMock)).toHaveLength(0);

  fireEvent.change(amount, { target: { value: "2.250,00" } });
  expect(screen.getByText(wholeText("P", "Restbetrag: 0,00 €"))).toBeVisible();
  fireEvent.click(book);
  await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string).lines).toEqual([
    expect.objectContaining({ payment_type: "KAUTION", amount: "2250.00", lease_agreement_id: "lease" }),
  ]);
});

it("entfernt Splitzeilen ohne versteckte Restbuchung und prüft Perioden", async () => {
  const fetchMock = assignmentSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  fireEvent.click(screen.getAllByRole("button", { name: "Zeile entfernen" })[1]);
  expect(screen.getAllByLabelText("Betrag (EUR)")).toHaveLength(1);
  fireEvent.change(screen.getByLabelText("Betrag (EUR)"), { target: { value: "850,00" } });
  fireEvent.change(screen.getByLabelText("Periode Jahr"), { target: { value: "10000" } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/Periode/);
  expect(posts(fetchMock)).toHaveLength(0);
  fireEvent.change(screen.getByLabelText("Periode Jahr"), { target: { value: "2026" } });
  chooseOption(screen.getByRole("combobox", { name: "Periode Monat" }), "Februar");
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string).lines).toEqual([{ payment_type: "KALTMIETE", amount: "850.00", period_year: 2026, period_month: 2, lease_agreement_id: "lease", tenant_profile_id: "tenant" }]);
});

it("meldet Zielladefehler und erlaubt Wiederholung ohne rohe UUID-Eingabe", async () => {
  let failed = false;
  const fetchMock = setup(async (url) => {
    if (isTransactionList(url)) return json({ items: [{ ...warm, suggestions: [] }], next_offset: null });
    const path = url.split("?")[0];
    if (path === "/api/leases" && !failed) { failed = true; return json({ detail: "Ziele nicht verfügbar" }, 503); }
    if (path in targets) return json(targets[path]);
    return json({ id: "a", label: "Hauskonto", property_id: "property" });
  }, "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Ziele nicht verfügbar");
  expect(screen.getByRole("button", { name: "Zuordnung buchen" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  expect(screen.getByRole("button", { name: "Zuordnung buchen" })).toBeEnabled();
  expect(posts(fetchMock)).toHaveLength(0);
});

it("übernimmt nach Kontowechsel keine alte Mutationsantwort", async () => {
  let resolve!: (response: Response) => void;
  setup(async (url, options) => {
    if (options?.method === "POST") return new Promise<Response>(r => { resolve = r; });
    if (isTransactionList(url)) return json({ items: url.includes("bank_account_id=b") ? [] : [warm], next_offset: null });
    return json({ id: "a", label: "Hauskonto", property_id: "property" });
  }, "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  fireEvent.click(screen.getByRole("link", { name: "Anderes Konto" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  await act(async () => resolve(json({ id: "tx", status: "ZUGEORDNET", payments: [] })));
  expect(screen.queryByText("Umsatz zugeordnet.")).not.toBeInTheDocument();
});

it("lädt bei Alle explizit status=ALL und zeigt NEU, Zugeordnet und Ignoriert ohne NEU-Fallback", async () => {
  const allItems = [
    { ...transaction, id: "new", purpose: "Offene Warmmiete", status: "NEU" },
    { ...transaction, id: "assigned", purpose: "Verbuchte Warmmiete", status: "ZUGEORDNET" },
    { ...transaction, id: "ignored", purpose: "Ignorierter Umsatz", status: "IGNORIERT" },
  ];
  const fetchMock = setup(async url => {
    if (!isTransactionList(url)) return fallback(url);
    const status = new URL(url, "http://test").searchParams.get("status");
    return json({ items: status === "ALL" ? allItems : [allItems[0]], next_offset: null });
  });
  await screen.findByText("Offene Warmmiete");
  const filter = screen.getByLabelText("Status");
  expect(nativeSelect(filter)).toHaveValue("NEU");
  expect(screen.getByRole("option", { hidden: true, name: /^Alle$/ })).toHaveValue("");
  chooseOption(filter, "");
  expect(await screen.findByText("Verbuchte Warmmiete")).toBeInTheDocument();
  expect(screen.getByText("Ignorierter Umsatz")).toBeInTheDocument();
  expect(screen.getByText("Offene Warmmiete")).toBeInTheDocument();
  expect(nativeSelect(filter)).toHaveValue("");
  const lists = fetchMock.mock.calls.filter(([url]) => isTransactionList(url));
  expect(lists).toHaveLength(2);
  const query = new URL(lists[1][0], "http://test").searchParams;
  expect(query.get("status")).toBe("ALL");
  expect(query.get("bank_account_id")).toBe("a");
  expect(query.get("offset")).toBe("0");
  expect(query.get("limit")).toBe("50");
  chooseOption(filter, "NEU");
  await waitFor(() => expect(screen.queryByText("Verbuchte Warmmiete")).not.toBeInTheDocument());
  expect(await screen.findByText("Offene Warmmiete")).toBeInTheDocument();
  expect(new URL(fetchMock.mock.calls.filter(([url]) => isTransactionList(url)).at(-1)![0], "http://test").searchParams.get("status")).toBe("NEU");
});

it.each(["Mietvertrag", "Zahlungstyp"])("beschriftet beide Split-Comboboxen exakt mit %s ohne Optionstexte", async label => {
  assignmentSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  const selects = screen.getAllByRole("combobox", { name: new RegExp(`^${label}$`) });
  expect(selects).toHaveLength(2);
  for (const select of selects) {
    expect(select).toHaveAccessibleName(label);
    expect(select).toHaveAttribute("aria-label", label);
  }
});

it("beschriftet die Eigentümer-Combobox exakt ohne Optionstexte", async () => {
  assignmentSetup({ ...warm, suggestions: [{ ...suggestion, lines: [{ ...cold, payment_type: "HAUSGELD_VORSCHUSS", amount: "850.00", lease_agreement_id: null, tenant_profile_id: null, owner_profile_id: "owner" }] }] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findByRole("option", { hidden: true, name: /Anna Muster.*Einheit/ });
  const select = screen.getByRole("combobox", { name: /^Eigentümer$/ });
  expect(select).toHaveAccessibleName("Eigentümer");
  expect(select).toHaveAttribute("aria-label", "Eigentümer");
});

it("nennt die Einheiten eines Eigentümers nur nach den gültigen Eigentümerzeilen, nicht nach der korrigierten", async () => {
  const original = targets["/api/ownership"];
  // The share of unit 1 was corrected: the mistaken row stays in the history beside its replacement.
  targets["/api/ownership"] = [
    { id: "mistaken", unit_id: "unit", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: null, mea_share: "30.000000", corrected_at: "2026-02-01T10:00:00Z", corrected_by_name: "Verwalter" },
    { id: "replacement", unit_id: "unit", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: null, mea_share: "50.000000", corrected_at: null, corrected_by_name: null },
  ];
  try {
    assignmentSetup({ ...warm, suggestions: [] });
    fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
    chooseOption(await loadedField("Zahlungstyp"), "HAUSGELD_VORSCHUSS");
    const select = await screen.findByLabelText("Eigentümer");
    await within(nativeSelect(select)).findByRole("option", { hidden: true, name: /Anna Muster/ });
    expect(within(nativeSelect(select)).getAllByRole("option", { hidden: true }).map(option => option.textContent)).toEqual(["Eigentümer wählen", "Anna Muster · Einheit 1"]);
  } finally {
    targets["/api/ownership"] = original;
  }
});

async function splitIntoOwnerLine() {
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  chooseOption(await loadedField("Zahlungstyp"), "HAUSGELD_VORSCHUSS");
  const owner = await screen.findByLabelText("Eigentümer");
  await within(nativeSelect(owner)).findByRole("option", { hidden: true, name: /Anna Muster/ });
  chooseOption(owner, "owner");
  fireEvent.change(screen.getByLabelText("Betrag (EUR)"), { target: { value: "850,00" } });
  return screen.getByLabelText("Einheit");
}
const assignedLine = (fetchMock: ReturnType<typeof assignmentSetup>) => JSON.parse(posts(fetchMock)[0][1]!.body as string).lines[0];

it("wählt für einen Eigentümer mit genau einer Einheit diese vor und sendet sie mit der Zeile", async () => {
  const fetchMock = assignmentSetup({ ...warm, suggestions: [] });
  const unit = await splitIntoOwnerLine();
  expect(within(nativeSelect(unit)).getAllByRole("option", { hidden: true }).map(option => option.textContent)).toEqual(["Nicht angegeben", "1"]);
  expect(nativeSelect(unit)).toHaveValue("unit");
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(assignedLine(fetchMock)).toMatchObject({ payment_type: "HAUSGELD_VORSCHUSS", owner_profile_id: "owner", unit_id: "unit", amount: "850.00" });
});

it("bietet bei mehreren Einheiten des Eigentümers jede an, wählt keine vor und sendet nur die gewählte", async () => {
  const units = targets["/api/units"], ownership = targets["/api/ownership"];
  targets["/api/units"] = [...units as unknown[], { id: "stellplatz", property_id: "property", number: "S 3" }, { id: "other-unit", property_id: "property", number: "9" }];
  targets["/api/ownership"] = [...ownership as unknown[],
    { id: "garage", unit_id: "stellplatz", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: "2026-01-01", corrected_at: null },
    { id: "mistaken", unit_id: "other-unit", owner_profile_id: "owner", valid_from: "2025-01-01", valid_to: null, corrected_at: "2026-02-01T10:00:00Z" }];
  try {
    const fetchMock = assignmentSetup({ ...warm, suggestions: [] });
    const unit = await splitIntoOwnerLine();
    expect(within(nativeSelect(unit)).getAllByRole("option", { hidden: true }).map(option => option.textContent)).toEqual(["Nicht angegeben", "1", "S 3"]);
    expect(nativeSelect(unit)).toHaveValue("");
    chooseOption(unit, "stellplatz");
    fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
    await screen.findByText("Keine Umsätze mit Status Neu.");
    expect(assignedLine(fetchMock)).toMatchObject({ owner_profile_id: "owner", unit_id: "stellplatz" });
  } finally {
    targets["/api/units"] = units;
    targets["/api/ownership"] = ownership;
  }
});

it("sendet keine Einheit, wenn „Nicht angegeben“ gewählt wurde", async () => {
  const fetchMock = assignmentSetup({ ...warm, suggestions: [] });
  const unit = await splitIntoOwnerLine();
  chooseOption(unit, "");
  expect(nativeSelect(unit)).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung buchen" }));
  await screen.findByText("Keine Umsätze mit Status Neu.");
  expect(assignedLine(fetchMock)).not.toHaveProperty("unit_id");
});

it("zeigt die Einheitenauswahl nicht für eine Mietzeile", async () => {
  assignmentSetup({ ...warm, suggestions: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findByLabelText("Mietvertrag");
  expect(screen.queryByLabelText("Einheit")).not.toBeInTheDocument();
});

it("beschriftet die Zielart-Combobox exakt ohne Mietvertrags- und Eigentümeroptionen im Namen", async () => {
  assignmentSetup({ ...warm, suggestions: [{ ...suggestion, lines: [{ ...cold, payment_type: "NACHZAHLUNG", amount: "850.00" }] }] });
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  await screen.findByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  const select = screen.getByRole("combobox", { name: /^Zielart$/ });
  expect(select).toHaveAccessibleName("Zielart");
  expect(select).toHaveAttribute("aria-label", "Zielart");
});


it('keeps a reserve payout without evidence as a draft and explains the next step', async () => {
  const fetchMock = assignmentSetup({ ...transaction, amount: '-200.01', suggestions: [] }, 'OWNER_ADMIN', async () =>
    json({ id: 'tx', status: 'ZUGEORDNET', payments: [{ id: 'payout', status: 'draft' }] }));
  await screen.findByText('Heizung');
  fireEvent.click(screen.getByRole('button', { name: /Aufteilen/ }));
  chooseOption(await screen.findByLabelText('Zuordnen als'), 'payment');
  chooseOption(await loadedField('Zahlungstyp'), 'RUECKLAGENENTNAHME');
  fireEvent.change(screen.getByLabelText('Betrag (EUR)'), { target: { value: '200,01' } });
  expect(screen.queryByLabelText('Mietvertrag')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Eigentümer')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Einheit')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Als Entwurf übernehmen' }));
  expect(await screen.findByText(/Rücklagenentnahme als Entwurf übernommen/)).toBeInTheDocument();
  expect(JSON.parse(posts(fetchMock)[0][1]!.body as string).lines[0]).toMatchObject({ payment_type: 'RUECKLAGENENTNAHME', amount: '200.01' });
});


it("retains transaction rows during the refresh after a real assignment", async () => {
  let finish!: (value: Response) => void;
  let saved = false;
  const suggestion = { target_name: "Anna Beispiel", confidence: "HIGH", requires_review: false, unallocated_amount: "0.00", reasons: [], lines: [{ payment_type: "KALTMIETE", amount: "700.00", open_amount: "700.00", period_year: 2026, period_month: 1, lease_agreement_id: "lease", tenant_profile_id: "tenant" }] };
  setup(async (url, options) => {
    if (options?.method === "POST") { saved = true; return json({ id: "tx", status: "ZUGEORDNET", payments: [] }); }
    if (isTransactionList(url)) return saved ? new Promise<Response>(resolve => { finish = resolve; }) : json({ items: [{ ...transaction, amount: "700.00", suggestions: [suggestion] }], next_offset: null });
    return fallback(url);
  }, "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  await screen.findByText("Heizung");
  const table = screen.getByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Vorschlag übernehmen" }));
  await screen.findByText("Umsatz zugeordnet.");
  await waitFor(() => expect(finish).toBeTypeOf("function"));
  expect(table).toBeInTheDocument();
  await act(async () => finish(json({ items: [], next_offset: null })));
  expect(await screen.findByText("Keine Umsätze mit Status Neu.")).toBeVisible();
});


it.each([403, 500])("handles post-save refresh failure %s without inventing empty results", async status => {
  let saved = false;
  setup(async (url, options) => {
    if (options?.method === "POST") { saved = true; return json({ id: "tx", status: "IGNORIERT" }); }
    if (isTransactionList(url)) return saved ? json({ detail: "Nachladen fehlgeschlagen" }, status) : json({ items: [transaction], next_offset: null });
    return fallback(url);
  }, "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  await screen.findByText("Heizung");
  fireEvent.click(screen.getByRole("button", { name: "Ignorieren" }));
  await screen.findByRole("alert");
  expect(screen.getByRole("status")).toHaveTextContent("Umsatz ignoriert.");
  expect(screen.queryByText("Keine Umsätze mit Status Neu.")).not.toBeInTheDocument();
  if (status === 403) expect(screen.queryByText("Heizung")).not.toBeInTheDocument();
  else { expect(screen.getByText("Heizung")).toBeVisible(); expect(screen.queryByRole("button", { name: "Ignorieren" })).not.toBeInTheDocument(); }
});


async function openRetainedTransactionEditor(status: number, pendingSave = false) {
  let refresh!: (value: Response) => void;
  let finishSave!: (value: Response) => void;
  let saved = false;
  const items = ['A', 'B'].map(id => ({ ...warm, id, counterparty_name: `Privater Kontakt ${id}`, purpose: `Privater Umsatz ${id}` }));
  const fetchMock = setup(async (url, options) => {
    if (options?.method === 'POST') {
      if (url.endsWith('/assign') && pendingSave) return new Promise<Response>(resolve => { finishSave = resolve; });
      saved = true;
      return json({ id: 'A', status: 'IGNORIERT' });
    }
    if (isTransactionList(url)) return saved ? new Promise<Response>(resolve => { refresh = resolve; }) : json({ items, next_offset: null });
    const path = url.split('?')[0];
    return path in targets ? json(targets[path]) : json({ id: 'a', property_id: 'property', label: 'Hauskonto', iban: 'DE123' });
  }, 'OWNER_ADMIN', '/bankkonten/a/umsaetze');
  await screen.findByText('Privater Umsatz A');
  fireEvent.click(within(screen.getByText('Privater Umsatz A').closest('tr')!).getByRole('button', { name: /Umsatz prüfen/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Ignorieren' }));
  await waitFor(() => expect(refresh).toBeTypeOf('function'));
  fireEvent.click(within(screen.getByText('Privater Umsatz B').closest('tr')!).getByRole('button', { name: /Umsatz prüfen/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Aufteilen' }));
  const dialog = await screen.findByRole('dialog', { name: 'Umsatz aufteilen' });
  await within(dialog).findAllByRole('option', { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  fireEvent.change(within(dialog).getAllByLabelText('Notiz')[0], { target: { value: 'Private Zuordnungsnotiz' } });
  if (pendingSave) {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Zuordnung buchen' }));
    await waitFor(() => expect(finishSave).toBeTypeOf('function'));
  }
  await act(async () => refresh(json({ detail: 'Zugriff auf Umsätze nicht verfügbar' }, status)));
  return { dialog, fetchMock, finishSave };
}

it.each([401, 403, 500])("handles a protected transaction dialog when the retained-list refresh returns %s", async status => {
  const { dialog } = await openRetainedTransactionEditor(status);
  if (status === 500) {
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getAllByLabelText('Notiz')[0]).toHaveValue('Private Zuordnungsnotiz');
    expect(dialog).toHaveTextContent('Privater Kontakt B');
  } else {
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText(/Privater Kontakt B/)).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue('Private Zuordnungsnotiz')).not.toBeInTheDocument();
  }
});

it.each([401, 403])("invalidates an outstanding assignment after access loss %s", async status => {
  const { fetchMock, finishSave } = await openRetainedTransactionEditor(status, true);
  const reads = fetchMock.mock.calls.filter(([, options]) => !options?.method).length;
  await act(async () => finishSave(json({ id: 'B', status: 'ZUGEORDNET', payments: [] })));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.queryByText('Umsatz zugeordnet.')).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, options]) => !options?.method)).toHaveLength(reads);
});

// An empty list under a Status filter says which filter is active and offers the movements the filter hides.
function statusFilteredList(booked: unknown = { ...transaction, amount: "850.00", status: "ZUGEORDNET" }) {
  return setup(async url => {
    if (!isTransactionList(url)) return fallback(url);
    const status = new URL(url, "http://test").searchParams.get("status");
    return json({ items: status === "NEU" ? [] : [booked], next_offset: null });
  }, "OWNER_ADMIN", "/bankkonten/a/umsaetze");
}
const listRequests = (fetchMock: ReturnType<typeof setup>, status: string) =>
  fetchMock.mock.calls.filter(([url]) => isTransactionList(url) && url.includes(`status=${status}`) && url.includes("offset=0"));

it("names the active Status filter on an empty list and shows the booked movements on request", async () => {
  const fetchMock = statusFilteredList();
  expect(await screen.findByText("Keine Umsätze mit Status Neu.")).toBeVisible();
  expect(screen.queryByText("Keine Umsätze vorhanden.")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Alle Umsätze anzeigen" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Zugeordnete Umsätze anzeigen" }));
  expect(await screen.findByText("Heizung")).toBeVisible();
  expect(nativeSelect(screen.getByLabelText("Status"))).toHaveValue("ZUGEORDNET");
  expect(screen.getByText("Zugeordnet", { selector: "td" })).toBeVisible();
  expect(listRequests(fetchMock, "ZUGEORDNET")).toHaveLength(1);
  expect(screen.queryByText(/Keine Umsätze/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Umsätze anzeigen/ })).not.toBeInTheDocument();
});

it("offers all movements from the empty Neu list and leaves the page on the Alle filter", async () => {
  const fetchMock = statusFilteredList();
  await screen.findByText("Keine Umsätze mit Status Neu.");
  fireEvent.click(screen.getByRole("button", { name: "Alle Umsätze anzeigen" }));
  expect(await screen.findByText("Heizung")).toBeVisible();
  expect(nativeSelect(screen.getByLabelText("Status"))).toHaveValue("");
  expect(listRequests(fetchMock, "ALL")).toHaveLength(1);
  expect(screen.queryByText(/Keine Umsätze/)).not.toBeInTheDocument();
});

it("names the filter for every Status and says nothing about a filter under Alle", async () => {
  setup(async url => isTransactionList(url) ? json({ items: [], next_offset: null }) : fallback(url), "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  expect(await screen.findByText("Keine Umsätze mit Status Neu.")).toBeVisible();
  for (const [value, label] of [["ZUGEORDNET", "Zugeordnet"], ["IGNORIERT", "Ignoriert"]]) {
    chooseOption(screen.getByLabelText("Status"), value);
    expect(await screen.findByText(`Keine Umsätze mit Status ${label}.`)).toBeVisible();
    expect(screen.getByRole("button", { name: "Alle Umsätze anzeigen" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Zugeordnete Umsätze anzeigen" })).not.toBeInTheDocument();
  }
  chooseOption(screen.getByLabelText("Status"), "");
  expect(await screen.findByText("Keine Umsätze vorhanden.")).toBeVisible();
  expect(screen.queryByText(/Keine Umsätze mit Status/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Umsätze anzeigen/ })).not.toBeInTheDocument();
});

it("shows Nicht aufgeteilt only for a suggestion that leaves an amount open", async () => {
  const open = { ...suggestion, lines: [{ ...cold, amount: null }, { ...utilities, amount: null }], requires_review: true, unallocated_amount: "600.00" };
  setup(async url => isTransactionList(url) ? json({ items: [
    { ...warm, id: "resolved", purpose: "Vollständig" },
    { ...warm, id: "open", purpose: "Teilweise", amount: "600.00", suggestions: [open] },
  ], next_offset: null }) : fallback(url), "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  const resolved = (await screen.findByText("Vollständig")).closest("tr")!;
  const unresolved = screen.getByText("Teilweise").closest("tr")!;
  const dossier = screen.getByRole("region", { name: "Umsatzakte" });
  fireEvent.click(within(resolved).getByRole("button", { name: /Umsatz prüfen/ }));
  expect(within(dossier).getByText(/Anna Muster/)).toBeVisible();
  expect(within(dossier).queryByText(/Nicht aufgeteilt/)).not.toBeInTheDocument();
  fireEvent.click(within(unresolved).getByRole("button", { name: /Umsatz prüfen/ }));
  expect(within(dossier).getByText(wholeText("P", "Nicht aufgeteilt: 600,00 €"))).toBeVisible();
});

it("leaves the server-side permission check out of the Aufteilen dialog text", async () => {
  assignmentSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Aufteilen" }));
  const dialog = await screen.findByRole("dialog", { name: "Umsatz aufteilen" });
  expect(dialog).toHaveAccessibleDescription(/Splitbeträge immer positiv, z\. B\. 700,00\.$/);
  expect(dialog).not.toHaveTextContent(/serverseitig|Buchungsberechtigung/);
});

it("keeps assignment success and names each affected split payment", async () => {
  assignmentSetup(warm, "OWNER_ADMIN", async () => json({ id: "tx", status: "ZUGEORDNET", payments: [
    { id: "deposit", payment_type: "KAUTION", status: "booked", amount: "700.00", account_type_warning: "DEPOSIT_ACCOUNT_TYPE_MISMATCH" },
    { id: "reserve", payment_type: "RUECKLAGENANTEIL", status: "booked", amount: "100.00", account_type_warning: "RESERVE_ACCOUNT_TYPE_MISMATCH" },
    { id: "rent", payment_type: "KALTMIETE", status: "booked", amount: "50.00" },
  ] }));
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  const outcome = await screen.findByText("Umsatz zugeordnet.");
  const region = outcome.closest('[role="status"]') as HTMLElement;
  expect(region).not.toHaveClass("sticky");
  expect(region).not.toHaveStyle({ position: "sticky" });
  expect(region).toHaveTextContent("Kautionszahlungen gehören auf ein Kautionskonto.");
  expect(region).toHaveTextContent("Rücklagenzahlungen gehören auf ein Rücklagenkonto.");
  expect(within(region).getByRole("link", { name: "Kaution · 700,00 €" })).toHaveAttribute("href", "/zahlungen/deposit");
  expect(within(region).getByRole("link", { name: "Rücklagenanteil · 100,00 €" })).toHaveAttribute("href", "/zahlungen/reserve");
  expect(within(region).getByRole("link", { name: "Kaltmiete · 50,00 €" })).toHaveAttribute("href", "/zahlungen/rent");
  expect(within(region).getAllByRole("link")).toHaveLength(3);
});

it("keeps the assignment confirmation but clears payment amounts when account access is lost", async () => {
  let assigned = false;
  setup(async (url, options) => {
    if (url === "/api/bank-transactions/tx/assign" && options?.method === "POST") {
      assigned = true;
      return json({ id: "tx", status: "ZUGEORDNET", payments: [
        { id: "deposit", payment_type: "KAUTION", status: "booked", amount: "850.00", account_type_warning: "DEPOSIT_ACCOUNT_TYPE_MISMATCH" },
      ] });
    }
    if (isTransactionList(url)) return assigned ? json({ detail: "Kein Zugriff" }, 403) : json({ items: [warm], next_offset: null });
    return fallback(url);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Kein Zugriff");
  expect(screen.getByRole("status")).toHaveTextContent("Umsatz zugeordnet.");
  expect(screen.queryByRole("link", { name: "Kaution · 850,00 €" })).not.toBeInTheDocument();
});

it("selects a single transaction for review and keeps direct booking consequences with its proposals", async () => {
  const longName = "Wohnungseigentümergemeinschaft Am langen Sonnenhof mit Vorderhaus und Wintergarten";
  const many = Array.from({ length: 50 }, (_, index) => ({ ...warm, id: `row-${index}`, purpose: `Umsatz ${index}`, counterparty_name: longName }));
  const fetchMock = setup(async url => isTransactionList(url) ? json({ items: many, next_offset: 50 }) : fallback(url), "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  const row = (await screen.findByText("Umsatz 49")).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: /Umsatz prüfen/ }));
  const dossier = screen.getByRole("region", { name: "Umsatzakte" });
  expect(dossier).toHaveTextContent("Umsatz 49");
  expect(dossier).toHaveTextContent(longName);
  expect(dossier).toHaveTextContent("Hauskonto");
  expect(dossier).toHaveTextContent("Vorgeschlagene Zuordnung");
  expect(dossier).toHaveTextContent("Zahlungen werden gebucht");
  expect(screen.getAllByRole("button", { name: "Aufteilen" })).toHaveLength(1);
  expect(posts(fetchMock)).toHaveLength(0);
});

it("returns a mobile reader to the same filtered transaction with focus and no booking actions", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  setup(async url => isTransactionList(url) ? json({ items: [warm], next_offset: null }) : fallback(url), "READ_ONLY", "/bankkonten/a/umsaetze");
  const row = (await screen.findByText("Heizung")).closest("tr")!;
  const review = within(row).getByRole("button", { name: /Umsatz prüfen/ });
  fireEvent.click(review);
  const dossier = screen.getByRole("region", { name: "Umsatzakte" });
  expect(dossier).toBeVisible();
  expect(screen.queryByRole("button", { name: "Aufteilen" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Vorschlag übernehmen" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Zurück zu den Umsätzen" }));
  await waitFor(() => expect(review).toHaveFocus());
  expect(nativeSelect(screen.getByLabelText("Status"))).toHaveValue("NEU");
});

it("cancels the mobile proposal without assigning and returns to the selected transaction", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  const fetchMock = assignmentSetup();
  const row = (await screen.findByText("Heizung")).closest("tr")!;
  const review = within(row).getByRole("button", { name: /Umsatz prüfen/ });
  fireEvent.click(review);
  const dossier = screen.getByRole("region", { name: "Umsatzakte" });
  const split = within(dossier).getByRole("button", { name: "Aufteilen" });
  fireEvent.click(split);
  const dialog = screen.getByRole("dialog", { name: "Umsatz aufteilen" });
  await within(dialog).findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
  fireEvent.change(within(dialog).getAllByLabelText("Betrag (EUR)")[0], { target: { value: "999,99" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
  await waitFor(() => expect(split).toHaveFocus());
  expect(dossier).toHaveTextContent("Neu");
  expect(posts(fetchMock)).toHaveLength(0);
  fireEvent.click(within(dossier).getByRole("button", { name: "Zurück zu den Umsätzen" }));
  await waitFor(() => expect(review).toHaveFocus());
  expect(nativeSelect(screen.getByLabelText("Status"))).toHaveValue("NEU");
  expect(within(row).getByText("Neu")).toBeVisible();
});

it("shows an unavailable account in the mobile review and prevents booking", async () => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  const fetchMock = setup(async url => isTransactionList(url) ? json({ items: [warm], next_offset: null }) : json({ detail: "Konto nicht erreichbar" }, 503));
  const row = (await screen.findByText("Heizung")).closest("tr")!;
  fireEvent.click(within(row).getByRole("button", { name: /Umsatz prüfen/ }));
  const dossier = screen.getByRole("region", { name: "Umsatzakte" });
  expect(await within(dossier).findByRole("alert")).toHaveTextContent("Konto nicht erreichbar");
  expect(within(dossier).getByRole("button", { name: "Aufteilen" })).toBeDisabled();
  expect(within(dossier).getByRole("button", { name: "Vorschlag übernehmen" })).toBeDisabled();
  expect(posts(fetchMock)).toHaveLength(0);
});

it("uses German receipt labels for every API bank payment type", async () => {
  const expected: Record<BankAssignmentLine["payment_type"], string> = {
    KALTMIETE: "Kaltmiete",
    NK_VORAUSZAHLUNG: "Betriebskosten-Vorauszahlung",
    HK_VORAUSZAHLUNG: "Heizkosten-Vorauszahlung",
    KAUTION: "Kaution",
    HAUSGELD_VORSCHUSS: "Hausgeld-Vorschuss",
    RUECKLAGENANTEIL: "Rücklagenanteil",
    RUECKLAGENENTNAHME: "Rücklagenentnahme",
    SONDERZAHLUNG: "Sonder-/Nachzahlung",
    NACHZAHLUNG: "Nachzahlung",
  };
  assignmentSetup(warm, "OWNER_ADMIN", async () => json({ id: "tx", status: "ZUGEORDNET", payments:
    Object.keys(expected).map(payment_type => ({ id: payment_type, payment_type, status: "booked", amount: "10.00" }))
  }));
  fireEvent.click(await screen.findByRole("button", { name: "Vorschlag übernehmen" }));
  await screen.findByText("Umsatz zugeordnet.");
  const receipt = screen.getByRole("status");
  for (const [type, label] of Object.entries(expected)) {
    expect(within(receipt).getByRole("link", { name: `${label} · 10,00 €` })).toHaveAttribute("href", `/zahlungen/${type}`);
  }
});

it.each([
  [false, "Vorschlag übernehmen"], [false, "Ignorieren"], [false, "Aufteilen"],
  [true, "Vorschlag übernehmen"], [true, "Ignorieren"], [true, "Aufteilen"],
] as const)("focuses the receipt after the row disappears (mobile: %s, action: %s)", async (mobile, action) => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: mobile, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  const fetchMock = assignmentSetup();
  if (mobile) {
    const row = (await screen.findByText("Heizung")).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: /Umsatz prüfen/ }));
  }
  const button = await screen.findByRole("button", { name: action });
  button.focus();
  fireEvent.click(button);
  if (action === "Aufteilen") {
    await screen.findAllByRole("option", { hidden: true, name: /Anna Muster.*01\.01\.2025/ });
    const submit = screen.getByRole("button", { name: "Zuordnung buchen" });
    submit.focus();
    fireEvent.click(submit);
  }
  await screen.findByText("Keine Umsätze mit Status Neu.");
  const receipt = screen.getByRole("status");
  expect(receipt).toHaveTextContent(action === "Ignorieren" ? "Umsatz ignoriert." : "Umsatz zugeordnet.");
  expect(posts(fetchMock)).toHaveLength(1);
  const focused = receipt.querySelector("[tabindex='-1']");
  expect(focused).toBeInTheDocument();
  await waitFor(() => expect(focused).toHaveFocus());
});

it.each([
  [false, "Vorschlag übernehmen"], [false, "Ignorieren"],
  [true, "Vorschlag übernehmen"], [true, "Ignorieren"],
] as const)("shows a refused booking in the dossier (mobile: %s, action: %s)", async (mobile, action) => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: mobile, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  const fetchMock = assignmentSetup(warm, "OWNER_ADMIN", async () => json({ detail: "Umsatz konnte nicht verarbeitet werden" }, 409));
  const row = (await screen.findByText("Heizung")).closest("tr")!;
  if (mobile) fireEvent.click(within(row).getByRole("button", { name: /Umsatz prüfen/ }));
  const dossier = screen.getByRole("region", { name: "Umsatzakte" });
  fireEvent.click(within(dossier).getByRole("button", { name: action }));
  const actions = dossier.querySelector(".bank-review-actions") as HTMLElement;
  expect(await within(actions).findByRole("alert")).toHaveTextContent("Umsatz konnte nicht verarbeitet werden");
  expect(within(row).getByText("Neu")).toBeInTheDocument();
  expect(within(dossier).getByRole("button", { name: action })).toBeEnabled();
  expect(posts(fetchMock)).toHaveLength(1);
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("explains that competing suggestions may stay open even when unit names cannot load", async () => {
  const fetchMock = setup(async url => {
    if (isTransactionList(url)) return json({ items: [{ ...warm, suggestions: [ownerSuggestion, { ...ownerSuggestion, target_name: "Andere Zuordnung" }] }], next_offset: null });
    if (url.startsWith("/api/units")) return json({ detail: "Einheiten nicht erreichbar" }, 503);
    return json({ id: "a", property_id: "property", label: "Hauskonto" });
  }, "READ_ONLY", "/bankkonten/a/umsaetze");
  const dossier = await screen.findByRole("region", { name: "Umsatzakte" });
  expect(await within(dossier).findByText("Einheiten konnten nicht geladen werden.")).toBeVisible();
  expect(within(dossier).getByText("Sie können den Umsatz ansehen.")).toBeVisible();
  expect(within(dossier).getByText("Der Umsatz kann offen bleiben.")).toBeVisible();
  expect(within(dossier).queryByRole("button", { name: "Vorschlag übernehmen" })).not.toBeInTheDocument();
  expect(posts(fetchMock)).toHaveLength(0);
});

function historyControls(readLocation: (location: Location) => void) {
  return function HistoryControls() {
    const location = useLocation();
    const navigate = useNavigate();
    readLocation(location);
    return <><button onClick={() => navigate(-1)}>Browser Back</button><button onClick={() => navigate(1)}>Browser Forward</button></>;
  };
}

function historySetup(entries: MemoryRouterProps["initialEntries"], readLocation: (location: Location) => void) {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (isTransactionList(url)) return json({ items: url.includes("status=ALL") ? [warm, { ...warm, id: "booked", status: "ZUGEORDNET", purpose: "Gebuchter Umsatz" }] : [warm], next_offset: null });
    return fallback(url);
  }));
  const HistoryControls = historyControls(readLocation);
  return render(<StrictMode><AuthCtx.Provider value={auth()}><MemoryRouter initialEntries={entries}>
    <HistoryControls /><Routes><Route path="/bankkonten/:id/umsaetze" element={<BankTransactionsPage />} /><Route path="/bankkonten" element={<h1>Kontenübersicht</h1>} /></Routes>
  </MemoryRouter></AuthCtx.Provider></StrictMode>);
}

it("discards a stale dossier state on reload and returns Back to the preceding page", async () => {
  let location!: Location;
  const listPath = "/bankkonten/a/umsaetze";
  const first = historySetup(["/bankkonten", listPath], current => { location = current; });
  const listLocation = location;
  fireEvent.click(await screen.findByRole("button", { name: /Umsatz prüfen/ }));
  expect(screen.getByRole("region", { name: "Umsatzakte" })).toBeVisible();
  const fileLocation = location;
  first.unmount();

  // Recreate the actual list and file history entries with a new page instance (reload).
  historySetup(["/bankkonten", listLocation, fileLocation], current => { location = current; });
  await screen.findByText("Heizung");
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).not.toBeInTheDocument();
  expect(location.state?.bankDossier).toBeUndefined();
  chooseOption(screen.getByLabelText("Status"), "");
  await screen.findByText("Gebuchter Umsatz");
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Browser Back" }));
  expect(screen.getByRole("heading", { name: "Kontenübersicht" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Browser Forward" }));
  await screen.findByText("Heizung");
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Browser Forward" }));
  expect(location.state?.bankDossier).toBeUndefined();
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).not.toBeInTheDocument();
});

it("clears an invalid direct-entry dossier even when a later filter includes that transaction", async () => {
  let location!: Location;
  historySetup([{ pathname: "/bankkonten/a/umsaetze", state: { bankDossier: "booked" } }], current => { location = current; });
  await screen.findByText("Heizung");
  expect(location.state?.bankDossier).toBeUndefined();
  chooseOption(screen.getByLabelText("Status"), "");
  await screen.findByText("Gebuchter Umsatz");
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).not.toBeInTheDocument();
});

it("identifies a refused booking after phone Back during the request", async () => {
  historySetup(["/bankkonten/a/umsaetze"], () => {});
  fireEvent.click(await screen.findByRole("button", { name: /Umsatz prüfen/ }));
  let finish!: (response: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByRole("button", { name: "Vorschlag übernehmen" }));
  fireEvent.click(screen.getByText("Browser Back"));
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).toBeNull();
  await act(async () => finish(json({ detail: "Bereits verarbeitet" }, 409)));
  expect(screen.getByRole("alert")).toHaveTextContent("02.01.2026 · 850,00 € · Heizung: Bereits verarbeitet");
  fireEvent.click(screen.getByRole("button", { name: /Umsatz prüfen/ }));
  expect(screen.queryByRole("alert")).toBeNull();
});

const otherTransaction = { ...warm, id: "other", purpose: "Wasser", amount: "75.00" };

it("identifies a failed ignore after a desktop filter change during the request", async () => {
  let finish!: (response: Response) => void;
  setup(async (url, options) => {
    if (options?.method === "POST") return new Promise(resolve => { finish = resolve; });
    if (isTransactionList(url)) return json({ items: url.includes("status=ALL") ? [otherTransaction, warm] : [warm], next_offset: null });
    return fallback(url);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Ignorieren" }));
  chooseOption(screen.getByLabelText("Status"), "");
  await screen.findByText("Wasser");
  await act(async () => finish(json({ detail: "Speichern fehlgeschlagen" }, 500)));
  expect(screen.getByRole("alert")).toHaveTextContent("02.01.2026 · 850,00 € · Heizung: Speichern fehlgeschlagen");
  expect(within(screen.getByRole("region", { name: "Umsatzakte" })).queryByRole("alert")).toBeNull();
});

it("keeps the first transaction's refusal outside the second file until reselecting the first", async () => {
  setup(async (url, options) => {
    if (options?.method === "POST") return json({ detail: "Bereits verarbeitet" }, 409);
    if (isTransactionList(url)) return json({ items: [warm, otherTransaction], next_offset: null });
    return fallback(url);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Ignorieren" }));
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: /Umsatz prüfen: .*Wasser/ }));
  const dossier = within(screen.getByRole("region", { name: "Umsatzakte" }));
  expect(dossier.getByText("Verwendungszweck: Wasser")).toBeVisible();
  expect(dossier.queryByRole("alert")).toBeNull();
  expect(screen.getByRole("alert")).toHaveTextContent("Heizung: Bereits verarbeitet");
  fireEvent.click(screen.getByRole("button", { name: /Umsatz prüfen: .*Heizung/ }));
  expect(screen.queryByRole("alert")).toBeNull();
});

it("leaves no dead Forward step after the stale file bounce on one mounted page", async () => {
  const pathname = "/bankkonten/a/umsaetze";
  historySetup(["/bankkonten", { pathname, key: "list" },
    { pathname, key: "file", state: { bankDossier: "tx", bankDossierFrom: "list" } }], () => {});
  await screen.findByText("Heizung");
  expect(screen.queryByRole("region", { name: "Umsatzakte" })).toBeNull();
  fireEvent.click(screen.getByText("Browser Forward"));
  if (screen.queryByRole("region", { name: "Umsatzakte" })) {
    expect(screen.getByText("Verwendungszweck: Heizung")).toBeVisible();
    fireEvent.click(screen.getByText("Browser Back"));
    expect(screen.getByRole("region", { name: "Umsatzliste" })).toBeVisible();
  }
  fireEvent.click(screen.getByText("Browser Back"));
  expect(screen.getByRole("heading", { name: "Kontenübersicht" })).toBeVisible();
});

it.each(["Vorschlag übernehmen", "Ignorieren"])("announces a pending direct action in the file for %s", async action => {
  let finish!: (response: Response) => void;
  assignmentSetup(warm, "OWNER_ADMIN", () => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(await screen.findByRole("button", { name: action }));
  const dossier = within(screen.getByRole("region", { name: "Umsatzakte" }));
  expect(dossier.getByRole("status")).toHaveTextContent("Bitte warten…");
  await act(async () => finish(json({ detail: "Bereits verarbeitet" }, 409)));
  expect(dossier.queryByRole("status")).toBeNull();
});

it("shows only the way back, the heading and the loading line until the account is known", async () => {
  let release!: (response: Response) => void;
  setup(url => url === "/api/bank-accounts/a" ? new Promise<Response>(resolve => { release = resolve; }) : fallback(url), "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  await act(async () => {});
  expect(screen.getByRole("heading", { level: 1, name: "Umsätze" })).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent("Wird geladen …");
  expect(screen.getByRole("link", { name: "← Bankkonten" })).toHaveClass("link");
  expect(screen.queryByRole("button", { name: "Kontoauszug importieren" })).toBeNull();
  expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
  await act(async () => release(json({ id: "a", label: "Hauskonto", iban: "DE123" })));
  expect(screen.getByRole("heading", { level: 1, name: "Umsätze – Hauskonto" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Kontoauszug importieren" })).toBeEnabled();
  expect(screen.getByRole("heading", { level: 2, name: "Umsätze" })).toBeVisible();
});

it("offers no import for an ended account and says why", async () => {
  const fetchMock = setup(url => isTransactionList(url) ? fallback(url) : Promise.resolve(json({ id: "a", label: "Altkonto", is_active: false })));
  expect(await screen.findByText("Dieses Bankkonto ist beendet. Neue Umsätze können nicht importiert werden.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Kontoauszug importieren" })).toBeNull();
  expect(screen.queryByLabelText("Kontoauszug")).toBeNull();
  expect(fetchMock.mock.calls.filter(([url]) => url.includes("/imports"))).toHaveLength(0);
});

it.each([
  [{ count: 1, new_count: 1, duplicate_count: 0 }, "1 Umsatz: 1 neu, 0 Dubletten."],
  [{ count: 2, new_count: 1, duplicate_count: 1 }, "2 Umsätze: 1 neu, 1 Dublette."],
])("counts one statement line as „Umsatz“ (%j)", async (counts, sentence) => {
  setup(async url => url.includes("/imports") ? json({ ...preview, ...counts, imported_count: url.endsWith("dry_run=true") ? 0 : 1 }) : fallback(url));
  await screen.findByText("Heizung");
  choose();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  expect(await screen.findByText(sentence)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Übernehmen" }));
  expect(await screen.findByText("1 neuer Umsatz importiert.")).toBeVisible();
});

it("names an unreachable server in German, not in the words of the browser", async () => {
  setup(url => url.includes("/imports") ? Promise.reject(new TypeError("Failed to fetch")) : fallback(url));
  await screen.findByText("Heizung");
  choose();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
});

it("lets a long account label, counterparty and purpose break, and nothing else of the text", async () => {
  const long = "Sonnenhofstrasse".repeat(4);
  setup(async url => isTransactionList(url)
    ? json({ items: [{ ...transaction, counterparty_name: `${long} Muster`, purpose: `Miete ${long}` }], next_offset: null })
    : json({ id: "a", label: `Konto ${long}`, iban: "DE123" }), "OWNER_ADMIN", "/bankkonten/a/umsaetze");
  const heading = await screen.findByRole("heading", { level: 1, name: `Umsätze – Konto ${long}` });
  expect(heading.querySelector(".breakable-token")).toHaveTextContent(long);
  const dossier = await screen.findByRole("region", { name: "Umsatzakte" });
  await within(dossier).findByText(/Verwendungszweck:/);
  expect([...dossier.querySelectorAll(".bank-transaction-context .breakable-token")].map(node => node.textContent)).toEqual([long, long, long]);
});
