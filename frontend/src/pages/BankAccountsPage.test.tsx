import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { BankAccountsPage } from "./BankAccountsPage";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const json = (data: unknown) => new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
it("keeps the account table mounted while a confirmed edit refreshes", async () => {
  let finish!: (value: Response) => void;
  let saved = false;
  const account = { id: "konto", label: "Hauskonto", property_name: "Testhaus", account_type: "LAUFEND" };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === "PATCH") { saved = true; return json({ ...account, label: "Neues Hauskonto" }); }
    if (url.startsWith("/api/bank-accounts")) return saved ? new Promise<Response>(resolve => { finish = resolve; }) : json([account]);
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Hauskonto");
  const table = screen.getByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Bankkonto bearbeiten" }));
  fireEvent.change(screen.getByLabelText("Bezeichnung", { exact: true }), { target: { value: "Neues Hauskonto" } });
  fireEvent.click(screen.getByRole("button", { name: "Änderungen speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Bankkonto gespeichert.");
  expect(table).toBeInTheDocument();
  await act(async () => finish(json([{ ...account, label: "Neues Hauskonto" }])));
  expect(await screen.findByText("Neues Hauskonto")).toBeVisible();
});
it("hints the IBAN of a new account in blocks of four", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://test");
    if (url.pathname === "/api/bank-accounts") return json([]);
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(await screen.findByRole("button", { name: "+ Neues Bankkonto" }));
  expect(screen.getByLabelText(/^IBAN/)).toHaveAttribute("placeholder", "DE89 3704 0044 0532 0130 00");
});
it("clears incompatible scope when switching between deposit and reserve accounts", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://test");
    if (url.pathname === "/api/bank-accounts") return json([]);
    if (url.pathname === "/api/properties/page") return json({ items: [{ id: "property", name: "Testhaus", management_type: "MISCH" }], next_cursor: null });
    if (url.pathname === "/api/accounting-scopes/page") {
      const scopes = ["WEG", "MIET"].filter(kind => !url.searchParams.get("scope_type") || url.searchParams.get("scope_type") === kind);
      return json({ items: scopes.map(kind => ({ id: kind, property_id: "property", label: `Bereich ${kind}`, scope_type: kind, valid_from: "2025-01-01", valid_to: null })), next_cursor: null });
    }
    throw new Error(`Unexpected URL: ${input}`);
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Bankkonto" }));
  await screen.findAllByRole("option", { hidden: true, name: /Testhaus/ });
  chooseOption(screen.getByRole("combobox", { name: "Objekt *" }), "property");
  await screen.findByRole("option", { hidden: true, name: /Bereich WEG/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "WEG");
  chooseOption(screen.getByLabelText(/Kontotyp/), "KAUTION");
  await screen.findByRole("option", { hidden: true, name: /Bereich MIET/ });
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("");
  expect(screen.queryByRole("option", { hidden: true, name: /Bereich WEG/ })).toBeNull();
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "MIET");
  chooseOption(screen.getByLabelText(/Kontotyp/), "RUECKLAGE");
  await screen.findByRole("option", { hidden: true, name: /Bereich WEG/ });
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("");
  expect(screen.queryByRole("option", { hidden: true, name: /Bereich MIET/ })).toBeNull();
});

it("explicitly names the account type select for exact browser label lookup", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    if (input.startsWith("/api/bank-accounts")) return json([]);
    if (input.startsWith("/api/properties/page")) return json({ items: [], next_cursor: null });
    throw new Error(`Unexpected URL: ${input}`);
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Bankkonto" }));
  const label = Array.from(document.querySelectorAll("label")).find(item => item.firstChild?.textContent?.trim() === "Kontotyp *");
  const select = label?.querySelector<HTMLButtonElement>('[role="combobox"]');
  expect(select).toHaveAttribute("aria-label", "Kontotyp *");
  expect(screen.getByLabelText("Kontotyp *", { exact: true })).toBe(select);
  expect(select).toHaveAccessibleName("Kontotyp *");
  chooseOption(select!, "KAUTION");
  expect(nativeSelect(select!)).toHaveValue("KAUTION");
  chooseOption(select!, "LAUFEND");
  expect(nativeSelect(select!)).toHaveValue("LAUFEND");
  await screen.findByText("Keine Bankkonten vorhanden.");
});

it.each(["OWNER_ADMIN", "CLERK", "READ_ONLY"])("verlinkt Kontoumsätze und schützt den Importlink für %s", async role => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    if (input.startsWith("/api/bank-accounts")) return json([{ id: "konto", label: "Hauskonto", account_type: "LAUFEND", property_name: "Testhaus" }]);
    if (input.startsWith("/api/properties/page")) return json({ items: [], next_cursor: null });
    throw new Error(`Unexpected URL: ${input}`);
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  expect(await screen.findByRole("link", { name: "Umsätze" })).toHaveAttribute("href", "/bankkonten/konto/umsaetze");
  if (role === "READ_ONLY") {
    expect(screen.queryByRole("link", { name: "Kontoauszug importieren" })).not.toBeInTheDocument();
  } else {
    expect(screen.getByRole("link", { name: "Kontoauszug importieren" })).toHaveAttribute("href", "/bankkonten/konto/umsaetze?import=1");
  }
});


it("keeps the canonical account label during a second edit opened before refresh completes", async () => {
  let refresh!: (value: Response) => void;
  const account = { id: 'konto', label: 'Old label', property_name: 'Testhaus', account_type: 'LAUFEND', bank_name: null, iban: null, bic: null };
  const canonical = { ...account, label: 'Confirmed new label' };
  const changes: unknown[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'PATCH') { changes.push(JSON.parse(options.body as string)); return json(canonical); }
    if (url.startsWith('/api/bank-accounts')) return changes.length ? new Promise<Response>(resolve => { refresh = resolve; }) : json([account]);
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: 'u', organization_id: 'o', role: 'CLERK' }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Bankkonto bearbeiten' }));
  fireEvent.change(screen.getByLabelText('Bezeichnung', { exact: true }), { target: { value: canonical.label } });
  fireEvent.click(screen.getByRole('button', { name: 'Änderungen speichern' }));
  await waitFor(() => expect(refresh).toBeTypeOf('function'));
  fireEvent.click(screen.getByRole('button', { name: 'Bankkonto bearbeiten' }));
  await act(async () => refresh(json([canonical])));
  fireEvent.change(screen.getByLabelText('Bank', { exact: true }), { target: { value: 'New bank' } });
  fireEvent.click(screen.getByRole('button', { name: 'Änderungen speichern' }));
  await waitFor(() => expect(changes).toHaveLength(2));
  expect(changes).toEqual([{ label: canonical.label }, { bank_name: 'New bank' }]);
});

const adminAuth = { loading: false, session: { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() } as never;
const openAccount = { id: "offen", label: "Girokonto Testhaus", property_id: "property", property_name: "Testhaus", account_type: "LAUFEND", iban: null, bic: null, bank_name: null, is_active: true, accounting_scope_label: null };
const filedAccount = { ...openAccount, id: "zugeordnet", label: "Rücklagenkonto", account_type: "RUECKLAGE", accounting_scope_label: "WEG Testhaus" };

it("lists the accounts without an Abrechnungskreis behind the overview link", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    if (input.startsWith("/api/bank-accounts")) return json([openAccount, filedAccount]);
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={["/bankkonten?ohne_abrechnungskreis=1"]}><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Girokonto Testhaus");
  expect(screen.getByText("Nicht zugeordnet")).toBeVisible();
  expect(screen.queryByText("Rücklagenkonto")).toBeNull();
  expect(screen.getByRole("checkbox", { name: "Nur Konten ohne Abrechnungskreis" })).toBeChecked();
});

it("names the Abrechnungskreis of an account under its property, in one column", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => input.startsWith("/api/bank-accounts") ? json([openAccount, filedAccount]) : json({ items: [], next_cursor: null })));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Girokonto Testhaus");
  // Six columns, so that the words of the names stay whole inside the card from 1280 px.
  expect(screen.getAllByRole("columnheader").map(cell => cell.textContent)).toEqual(["Bezeichnung", "Objekt und Abrechnungskreis", "Kontotyp", "IBAN", "Bank", "Aktionen"]);
  const places = screen.getAllByRole("row").slice(1).map(row => row.querySelector('td[data-label="Objekt und Abrechnungskreis"]')!.textContent);
  expect(places).toEqual(["TesthausNicht zugeordnet", "TesthausWEG Testhaus"]);
});

it("says so when every account has an Abrechnungskreis", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => input.startsWith("/api/bank-accounts") ? json([filedAccount]) : json({ items: [], next_cursor: null })));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={["/bankkonten?ohne_abrechnungskreis=1"]}><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  expect(await screen.findByText("Alle Bankkonten haben einen Abrechnungskreis.")).toBeVisible();
});

it("assigns an Abrechnungskreis to an existing account with a reason", async () => {
  let assigned = false;
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const url = new URL(input, "http://test");
    if (options?.method === "POST") { assigned = true; calls.push({ url: url.pathname, body: JSON.parse(String(options.body)) }); return json({ id: "binding" }); }
    if (url.pathname === "/api/bank-accounts") return json([assigned ? { ...openAccount, accounting_scope_label: "WEG Testhaus" } : openAccount]);
    if (url.pathname === "/api/accounting-scopes/page") {
      expect(url.searchParams.get("capability")).toBe("prepare");
      expect(url.searchParams.get("property_id")).toBe("property");
      return json({ items: [{ id: "scope", property_id: "property", label: "WEG Testhaus", scope_type: "WEG", valid_from: "2025-01-01", valid_to: null }], next_cursor: null });
    }
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Girokonto Testhaus");
  fireEvent.click(screen.getByRole("button", { name: "Abrechnungskreis zuordnen" }));
  expect(screen.getByRole("button", { name: "Zuordnung speichern" })).toBeDisabled();
  await screen.findByRole("option", { hidden: true, name: /WEG Testhaus/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.change(screen.getByLabelText("Begründung *"), { target: { value: "Konto der Eigentümergemeinschaft" } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Abrechnungskreis zugeordnet.");
  expect(calls).toEqual([{ url: "/api/accounting-scopes/scope/bindings", body: { resource_type: "bank_account", resource_id: "offen", reason: "Konto der Eigentümergemeinschaft" } }]);
  await waitFor(() => expect(screen.queryByRole("button", { name: "Abrechnungskreis zuordnen" })).toBeNull());
  expect(screen.getByText("WEG Testhaus")).toBeVisible();
});

it("keeps the dialog open with a German refusal when the assignment is not accepted", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const url = new URL(input, "http://test");
    if (options?.method === "POST") return new Response(JSON.stringify({ detail: "Der Datensatz kann diesem Abrechnungskreis nicht zugeordnet werden. Bitte prüfen Sie Art, Mandat, Zeitraum und Einheit sowie die Zuordnung zugehöriger Wirtschaftspläne, Korrekturen, Bankkonten und Kostenpositionen. Für die Sondereigentumsverwaltung (SEV) ist die Zuordnung noch nicht verfügbar." }), { status: 422, headers: { "Content-Type": "application/json" } });
    if (url.pathname === "/api/bank-accounts") return json([openAccount]);
    if (url.pathname === "/api/accounting-scopes/page") return json({ items: [{ id: "scope", property_id: "property", label: "WEG Testhaus", scope_type: "WEG", valid_from: "2025-01-01", valid_to: null }], next_cursor: null });
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Girokonto Testhaus");
  fireEvent.click(screen.getByRole("button", { name: "Abrechnungskreis zuordnen" }));
  await screen.findByRole("option", { hidden: true, name: /WEG Testhaus/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.change(screen.getByLabelText("Begründung *"), { target: { value: "Konto der Eigentümergemeinschaft" } });
  fireEvent.click(screen.getByRole("button", { name: "Zuordnung speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Abrechnungskreis passt nicht zu Objekt, Kontotyp oder Mandat dieses Bankkontos.");
  expect(screen.getByLabelText("Begründung *")).toHaveValue("Konto der Eigentümergemeinschaft");
});

it("offers the assignment to administrators only", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => input.startsWith("/api/bank-accounts") ? json([openAccount]) : json({ items: [], next_cursor: null })));
  render(<AuthCtx.Provider value={{ ...(adminAuth as object), session: { user_id: "u", organization_id: "o", role: "CLERK" } } as never}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Girokonto Testhaus");
  expect(screen.getByText("Nicht zugeordnet")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Abrechnungskreis zuordnen" })).toBeNull();
});

it("lets a 255-character account label wrap inside the assignment dialog", async () => {
  // One unbroken word has no break opportunity: without overflow-wrap it widens the dialog far past a 360 px screen.
  const label = `Girokonto${"G".repeat(246)}`;
  vi.stubGlobal("fetch", vi.fn(async (input: string) => input.startsWith("/api/bank-accounts") ? json([{ ...openAccount, label }]) : json({ items: [], next_cursor: null })));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText(label);
  fireEvent.click(screen.getByRole("button", { name: "Abrechnungskreis zuordnen" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.querySelector(".breakable-token")).toHaveTextContent(label);
  // The dialog body scrolls; the dialog itself carries no second scroll area.
  expect(dialog.className).not.toContain("overflow-y-auto");
  expect(within(dialog).getByRole("button", { name: "Zuordnung speichern" })).toBeInTheDocument();
});

const REFUSAL = "Ein laufendes Konto braucht eine IBAN.";

async function openNewAccountForm() {
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Bankkonto" }));
  await screen.findAllByRole("option", { hidden: true, name: /Testhaus/ });
  chooseOption(screen.getByRole("combobox", { name: "Objekt *" }), "property");
}

function stubCreate(answer: Response | null, bodies: unknown[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const url = new URL(input, "http://test");
    if (options?.method === "POST") { bodies.push(JSON.parse(String(options.body))); return answer ?? json({ id: "neu" }); }
    if (url.pathname === "/api/bank-accounts") return json([]);
    if (url.pathname === "/api/properties/page") return json({ items: [{ id: "property", name: "Testhaus", management_type: "MIET" }], next_cursor: null });
    return json({ items: [], next_cursor: null });
  }));
}

it("marks the IBAN as required for a Laufendes Konto only", async () => {
  stubCreate(null);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await openNewAccountForm();
  expect(screen.getByLabelText("IBAN *", { exact: true })).toBeVisible();
  chooseOption(screen.getByLabelText("Kontotyp *"), "RUECKLAGE");
  expect(screen.getByLabelText("IBAN", { exact: true })).toBeVisible();
  expect(screen.queryByLabelText("IBAN *", { exact: true })).toBeNull();
  chooseOption(screen.getByLabelText("Kontotyp *"), "KAUTION");
  expect(screen.getByLabelText("IBAN", { exact: true })).toBeVisible();
  chooseOption(screen.getByLabelText("Kontotyp *"), "LAUFEND");
  expect(screen.getByLabelText("IBAN *", { exact: true })).toBeVisible();
});

it("shows the refusal of an empty IBAN at the IBAN field and keeps the other entries", async () => {
  const bodies: unknown[] = [];
  const refusal = new Response(JSON.stringify({ detail: { code: "bank_account_iban_required", field: "iban", message: REFUSAL } }), { status: 422, headers: { "Content-Type": "application/json" } });
  stubCreate(refusal, bodies);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await openNewAccountForm();
  fireEvent.change(screen.getByLabelText("Bezeichnung *"), { target: { value: "Girokonto Mietobjekt" } });
  fireEvent.change(screen.getByLabelText("Bank"), { target: { value: "Commerzbank" } });
  fireEvent.submit(screen.getByRole("button", { name: "Speichern" }).closest("form")!);
  const message = await screen.findByText(REFUSAL);
  const iban = screen.getByLabelText("IBAN *", { exact: true });
  expect(iban).toHaveAttribute("aria-invalid", "true");
  expect(iban).toHaveAccessibleDescription(REFUSAL);
  expect(message).toHaveAttribute("role", "alert");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(bodies).toEqual([expect.objectContaining({ account_type: "LAUFEND", label: "Girokonto Mietobjekt", iban: null, bank_name: "Commerzbank" })]);
  expect(screen.getByLabelText("Bezeichnung *")).toHaveValue("Girokonto Mietobjekt");
  expect(screen.getByLabelText("Bank")).toHaveValue("Commerzbank");
  expect(screen.getByRole("heading", { name: "Neues Bankkonto anlegen" })).toBeVisible();
  fireEvent.change(iban, { target: { value: "DE89370400440532013000" } });
  expect(screen.queryByText(REFUSAL)).toBeNull();
  expect(iban).not.toHaveAttribute("aria-invalid", "true");
});

it("saves a Laufendes Konto with the IBAN and closes the form", async () => {
  const bodies: unknown[] = [];
  stubCreate(null, bodies);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await openNewAccountForm();
  fireEvent.change(screen.getByLabelText("Bezeichnung *"), { target: { value: "Girokonto Mietobjekt" } });
  fireEvent.change(screen.getByLabelText("IBAN *", { exact: true }), { target: { value: "DE89370400440532013000" } });
  fireEvent.submit(screen.getByRole("button", { name: "Speichern" }).closest("form")!);
  expect(await screen.findByRole("status")).toHaveTextContent("Bankkonto gespeichert.");
  expect(bodies).toEqual([expect.objectContaining({ iban: "DE89370400440532013000" })]);
  expect(screen.queryByRole("heading", { name: "Neues Bankkonto anlegen" })).toBeNull();
});

it("shows the refusal of an emptied IBAN in the edit dialog, keeps the stored IBAN and lets the correction through", async () => {
  const account = { id: "konto", label: "Girokonto Mietobjekt", property_id: "property", property_name: "Testhaus", account_type: "LAUFEND", iban: "DE89370400440532013000", bic: null, bank_name: "Commerzbank", is_active: true, accounting_scope_label: null };
  const bodies: unknown[] = [];
  let answer: Response | null = new Response(JSON.stringify({ detail: { code: "bank_account_iban_required", field: "iban", message: REFUSAL } }), { status: 422, headers: { "Content-Type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const url = new URL(input, "http://test");
    if (options?.method === "PATCH") {
      bodies.push(JSON.parse(String(options.body)));
      const given = answer; answer = null;
      return given ?? json({ ...account, iban: "DE02120300000000202051" });
    }
    if (url.pathname === "/api/bank-accounts") return json([account]);
    return json({ items: [], next_cursor: null });
  }));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("DE89 3704 0044 0532 0130 00");
  fireEvent.click(screen.getByRole("button", { name: "Bankkonto bearbeiten" }));
  const dialog = screen.getByRole("dialog", { name: "Bankkonto bearbeiten" });
  fireEvent.change(within(dialog).getByLabelText("IBAN"), { target: { value: "" } });
  fireEvent.change(within(dialog).getByLabelText("Bank"), { target: { value: "Postbank" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Änderungen speichern" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(REFUSAL);
  expect(bodies).toEqual([{ iban: null, bank_name: "Postbank" }]);
  expect(screen.getByRole("dialog", { name: "Bankkonto bearbeiten" })).toBeVisible();
  expect(within(dialog).getByLabelText("IBAN")).toHaveValue("");
  expect(within(dialog).getByLabelText("Bank")).toHaveValue("Postbank");
  expect(screen.getByText("DE89 3704 0044 0532 0130 00")).toBeInTheDocument();
  expect(screen.queryByRole("status")).toBeNull();
  fireEvent.change(within(dialog).getByLabelText("IBAN"), { target: { value: "DE02120300000000202051" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Änderungen speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Bankkonto gespeichert.");
  expect(bodies[1]).toEqual({ iban: "DE02120300000000202051", bank_name: "Postbank" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it.each(["Bankkonto bearbeiten", "Abrechnungskreis zuordnen"])("returns focus to the second account's %s action after dismissal", async action => {
  const user = userEvent.setup();
  vi.stubGlobal("fetch", vi.fn(async (input: string) => input.startsWith("/api/bank-accounts")
    ? json([openAccount, { ...openAccount, id: "second", label: "Zweites Konto" }])
    : json({ items: [], next_cursor: null })));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  const row = await screen.findByRole("row", { name: /Zweites Konto/ });
  const opener = within(row).getByRole("button", { name: action });
  await user.click(opener);
  const dialog = screen.getByRole("dialog", { name: action });
  await user.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
  expect(dialog).not.toBeInTheDocument();
  await waitFor(() => expect(opener).toHaveFocus());
});

it("keeps the typed account and focuses its first field when „+ Neues Bankkonto“ is pressed again", async () => {
  stubCreate(null);
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await openNewAccountForm();
  fireEvent.change(screen.getByLabelText("Bezeichnung *"), { target: { value: "Girokonto Mietobjekt" } });
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
  try {
    fireEvent.click(screen.getByRole("button", { name: "+ Neues Bankkonto" }));
    expect(screen.getByLabelText("Bezeichnung *")).toHaveValue("Girokonto Mietobjekt");
    const first = within(screen.getByRole("button", { name: "Speichern" }).closest("form")!).getByLabelText("Objekte durchsuchen");
    expect(first).toHaveFocus();
    expect(scroll.mock.contexts).toEqual([first]);
  } finally { Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView"); }
});

it.each(["Abbrechen", "Speichern"])("returns the focus to „+ Neues Bankkonto“ after „%s“", async action => {
  stubCreate(null);
  const focus = vi.spyOn(HTMLElement.prototype, "focus");
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  await openNewAccountForm();
  fireEvent.change(screen.getByLabelText("Bezeichnung *"), { target: { value: "Girokonto Mietobjekt" } });
  fireEvent.change(screen.getByLabelText("IBAN *", { exact: true }), { target: { value: "DE89370400440532013000" } });
  if (action === "Speichern") fireEvent.submit(screen.getByRole("button", { name: action }).closest("form")!);
  else fireEvent.click(screen.getByRole("button", { name: action }));
  const opener = screen.getByRole("button", { name: "+ Neues Bankkonto" });
  await waitFor(() => expect(opener).toHaveFocus());
  // A phone stands scrolled at the form, far below the button: the focus scrolls the button into view.
  expect(focus.mock.calls[focus.mock.contexts.lastIndexOf(opener)]).toEqual([]);
});

it("names an unreachable server in German, not in the words of the browser", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><BankAccountsPage /></MemoryRouter></AuthCtx.Provider>);
  // The list and the property filter each say it at their own place.
  await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
  for (const alert of screen.getAllByRole("alert")) expect(alert).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
});
