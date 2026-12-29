import { chooseOption, nativeSelect } from "../test/select";
import { api, ApiError } from "../api/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import type { Mock, MockInstance } from "vitest";
import { AuthCtx } from "../auth/useAuth";
import { PaymentsPage } from "./PaymentsPage";
import { withRefusalView } from "../test/refusalView";

withRefusalView();

const adminAuth = { loading: false, session: { user_id: "admin", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };

const json = (data: unknown) => new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
beforeEach(() => {
  const fixtures: Record<string, unknown[]> = {
    "/api/payments": [],
    "/api/bank-accounts": [{ id: "deposit-account", property_id: "property", label: "Kautionskonto", account_type: "KAUTION" }],
    "/api/properties": [{ id: "property", name: "Testhaus" }],
    "/api/leases": [{ id: "lease", tenant_profile_id: "tenant", unit_id: "unit", valid_from: "2026-01-01", valid_to: null }],
    "/api/tenant-profiles": [{ id: "tenant", person_id: "person" }],
    "/api/owner-profiles": [{ id: "owner", person_id: "person" }],
    "/api/persons": [{ id: "person", first_name: "Ada", last_name: "Test" }],
    "/api/units": [],
    "/api/ownership": [],
  };
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    if (options?.method && options.method !== "GET") throw new Error("No mutation expected");
    if (input in fixtures) return json(fixtures[input]);
    throw new Error(`Unexpected URL: ${input}`);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function openCreate() {
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><PaymentsPage /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByText("Keine Zahlungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Zahlung" }));
}
function expectExplicitSelect(labelText: string) {
  const label = Array.from(document.querySelectorAll("label")).find(item => item.firstChild?.textContent?.trim() === labelText);
  const select = label?.querySelector<HTMLButtonElement>('[role="combobox"]');
  expect(select).toHaveAttribute("aria-label", labelText);
  expect(screen.getByLabelText(labelText, { exact: true })).toBe(select);
  expect(select).toHaveAccessibleName(labelText);
  return select!;
}

it.each(["Bankkonto *", "Zahlungstyp *", "Richtung *", "Mieter *", "Mietvertrag"])("explicitly names %s for exact browser label lookup", async label => {
  await openCreate();
  expectExplicitSelect(label);
});
it("offers the reserve share payment type with its umlaut", async () => {
  await openCreate();
  const type = expectExplicitSelect("Zahlungstyp *");
  expect(within(nativeSelect(type)).getByRole("option", { hidden: true, name: "Rücklagenanteil" })).toHaveValue("RUECKLAGENANTEIL");
});
it("explicitly names Eigentümer after switching to an owner payment type", async () => {
  await openCreate();
  const type = Array.from(document.querySelectorAll("label")).find(item => item.firstChild?.textContent?.trim() === "Zahlungstyp *")!.querySelector<HTMLButtonElement>('[role="combobox"]')!;
  chooseOption(type, "HAUSGELD_VORSCHUSS");
  expectExplicitSelect("Eigentümer *");
});
it('offers a reserve withdrawal without an owner or tenant counterparty', async () => {
  await openCreate();
  chooseOption(expectExplicitSelect('Zahlungstyp *'), 'RUECKLAGENENTNAHME');
  expect(nativeSelect(screen.getByLabelText('Zahlungstyp *', { exact: true }))).toHaveValue('RUECKLAGENENTNAHME');
  expect(await screen.findByLabelText('Bestätigter Kostenbeleg *')).toBeInTheDocument();
  expect(screen.getByLabelText('Beschluss-Sammlung *')).toBeInTheDocument();
  expect(screen.queryByLabelText('Eigentümer *', { exact: true })).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Mieter *', { exact: true })).not.toBeInTheDocument();
});
it('shows the German app refusal when a manual reserve payout has no evidence', async () => {
  const fetchMock = vi.mocked(fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => String(url).includes('/cost-entries') || String(url).includes('/meetings/register/')
    ? Promise.resolve(json([])) : original(url, init));
  await openCreate();
  chooseOption(screen.getByLabelText('Bankkonto *', { exact: true }), 'deposit-account');
  chooseOption(screen.getByLabelText('Zahlungstyp *', { exact: true }), 'RUECKLAGENENTNAHME');
  fireEvent.change(screen.getByLabelText('Betrag *', { exact: true }), { target: { value: '1200.00' } });
  fireEvent.change(screen.getByLabelText('Wertstellungsdatum *', { exact: true }), { target: { value: '2025-02-01' } });
  await waitFor(() => expect(screen.getByLabelText('Bestätigter Kostenbeleg *')).toBeEnabled());
  await userEvent.click(screen.getByRole('button', { name: 'Anlegen' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Bitte verknüpfen Sie einen bestätigten Kostenbeleg und einen Beschluss aus der Beschluss-Sammlung.');
  expect(screen.getByLabelText('Betrag *', { exact: true })).toHaveValue('1200.00');
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
});
it.each(["IN", "OUT"])("supports KAUTION %s through the existing payment fields", async direction => {
  await openCreate();
  chooseOption(expectExplicitSelect("Bankkonto *"), "deposit-account");
  chooseOption(expectExplicitSelect("Zahlungstyp *"), "KAUTION");
  chooseOption(expectExplicitSelect("Richtung *"), direction);
  chooseOption(expectExplicitSelect("Mieter *"), "tenant");
  chooseOption(expectExplicitSelect("Mietvertrag *"), "lease");
  expect(nativeSelect(screen.getByLabelText("Bankkonto *", { exact: true }))).toHaveValue("deposit-account");
  expect(nativeSelect(screen.getByLabelText("Zahlungstyp *", { exact: true }))).toHaveValue("KAUTION");
  expect(nativeSelect(screen.getByLabelText("Richtung *", { exact: true }))).toHaveValue(direction);
  expect(nativeSelect(screen.getByLabelText("Mieter *", { exact: true }))).toHaveValue("tenant");
  expect(nativeSelect(screen.getByLabelText("Mietvertrag *", { exact: true }))).toHaveValue("lease");
  expect(screen.getByLabelText("Betrag *", { exact: true })).toBeRequired();
  expect(screen.getByLabelText("Wertstellungsdatum *", { exact: true })).toBeRequired();
});

// The form is long: „Anlegen“ stands far below the fields and the top of the form.
it.each([
  ["KALTMIETE", "Mieter *", {}], ["HAUSGELD_VORSCHUSS", "Eigentümer *", {}], ["KAUTION", "Mietvertrag *", { "Mieter *": "tenant" }],
] as const)("marks the missing counterparty of %s at „%s“ and sends nothing", async (type, missing, chosen) => {
  const post = vi.spyOn(api, "post").mockResolvedValue({ id: "payment-1" });
  await openCreate();
  chooseOption(expectExplicitSelect("Bankkonto *"), "deposit-account");
  chooseOption(expectExplicitSelect("Zahlungstyp *"), type);
  for (const [label, value] of Object.entries(chosen)) chooseOption(expectExplicitSelect(label), value);
  fireEvent.change(screen.getByLabelText("Betrag *"), { target: { value: "700,00" } });
  fireEvent.change(screen.getByLabelText("Wertstellungsdatum *"), { target: { value: "2026-02-01" } });
  await userEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  const field = expectExplicitSelect(missing);
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte wählen Sie einen Eintrag aus.");
  expect(field.closest("label")).toContainElement(screen.getByRole("alert"));
  expect(field).toHaveFocus();
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(post).not.toHaveBeenCalled();
});

it("puts the focus on a refused amount and states a refusal of the server directly above the buttons", async () => {
  const post = vi.spyOn(api, "post").mockRejectedValue(new ApiError(422, "Der Zeitraum ist gesperrt."));
  await openCreate();
  chooseOption(expectExplicitSelect("Bankkonto *"), "deposit-account");
  chooseOption(expectExplicitSelect("Mieter *"), "tenant");
  const amount = screen.getByLabelText("Betrag *");
  fireEvent.change(amount, { target: { value: "abc" } });
  fireEvent.change(screen.getByLabelText("Wertstellungsdatum *"), { target: { value: "2026-02-01" } });
  await userEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  await waitFor(() => expect(amount).toHaveFocus());
  expect(post).not.toHaveBeenCalled();
  fireEvent.change(amount, { target: { value: "700,00" } });
  await userEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  const refusal = (await screen.findByText("Der Zeitraum ist gesperrt.")).closest<HTMLElement>("[role=alert]")!;
  expect(refusal.closest("form > *")!.nextElementSibling).toBe(screen.getByRole("button", { name: "Anlegen" }).closest(".form-actions"));
});

describe("typed payment amount", () => {
  const submit = () => fireEvent.submit(screen.getByLabelText("Betrag *", { exact: true }).closest("form")!);
  it.each([["3.000,00", "3000.00"], ["700,00", "700.00"], ["3000.00", "3000.00"], ["0,50", "0.50"]])("sends the typed amount %s as %s", async (typed, sent) => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ id: "payment-1" });
    await openCreate();
    expect(screen.getByLabelText("Betrag *", { exact: true })).toHaveAttribute("placeholder", "700,00");
    fireEvent.change(screen.getByLabelText("Betrag *", { exact: true }), { target: { value: typed } });
    submit();
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/payments", expect.objectContaining({ amount: sent })));
  });
  // The database holds `amount > 0` (ck_payment_amount_positive; the direction carries the sign), so a zero or negative
  // amount is refused at the field before it is sent.
  it.each(["abc", "3.000", "3,000.00", "", "0", "0,00", "-5", "-5,00"])("keeps the typed amount %j, names the field in German and sends nothing", async typed => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ id: "payment-1" });
    await openCreate();
    fireEvent.change(screen.getByLabelText("Betrag *", { exact: true }), { target: { value: typed } });
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Betrag: Bitte einen positiven Betrag wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
    expect(screen.getByLabelText("Betrag *", { exact: true })).toHaveValue(typed);
    expect(post).not.toHaveBeenCalled();
  });
  it("chooses the optional period month by name before the year, and sends its number", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ id: "payment-1" });
    await openCreate();
    const month = screen.getByRole("combobox", { name: "Periode Monat" });
    expect(month.compareDocumentPosition(screen.getByLabelText("Periode Jahr"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    // A year takes a whole number in a range, as „Baujahr“ does, so the shared refusal names the range.
    expect(screen.getByLabelText("Periode Jahr")).toHaveAttribute("min", "2000");
    expect(screen.getByLabelText("Periode Jahr")).toHaveAttribute("max", "2100");
    expect(screen.getByLabelText("Periode Jahr")).toHaveAttribute("step", "1");
    expect(within(nativeSelect(month)).getAllByRole("option", { hidden: true }).map(option => option.textContent).slice(0, 3)).toEqual(["Ohne Monat", "Januar", "Februar"]);
    expect(nativeSelect(month)).toHaveValue("");
    chooseOption(month, "3");
    fireEvent.change(screen.getByLabelText("Betrag *", { exact: true }), { target: { value: "700,00" } });
    submit();
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/payments", expect.objectContaining({ period_month: 3 })));
  });
  it("keeps the SEPA panel in a card of its own", async () => {
    await openCreate();
    fireEvent.click(screen.getByRole("button", { name: "SEPA-Lastschrift öffnen" }));
    expect(document.getElementById("payments-sepa")).toHaveClass("card");
  });
});

describe("T40 filtered list CSV", () => {
  const route = "/api/payments";
  const outputName = "Listensaldo";
  const row = (id: string, amount: string) => ({ id, amount, direction: id === "out" ? "OUT" : "IN", bank_account_id: "account", value_date: "2026-01-01", payment_type: "KALTMIETE", status: "draft" });
  const response = (data: unknown) => new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
  function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason: unknown) => void;
    const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
    return { promise, resolve, reject };
  }
  let rows: unknown[];
  let fetchMock: Mock<(input: string, options?: RequestInit) => Promise<Response>>;
  let click: MockInstance<() => void>;
  let createUrl: Mock<(blob: Blob | MediaSource) => string>;
  let revokeUrl: Mock<(url: string) => void>;
  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  beforeEach(() => {
    rows = [row("in", "700.00"), row("out", "50.00")];
    fetchMock = vi.fn(async (input: string, options?: RequestInit) => {
      if (options?.method && options.method !== "GET") throw new Error("No writes expected");
      if (input.startsWith(route + "/export.csv")) return new Response("\ufeffID;Betrag\r\n");
      if (input.split("?")[0] === route) return response(rows);
      if (input === "/api/bank-accounts") return response([{ id: "account", label: "Konto", property_id: "property" }]);
      if (input === "/api/properties") return response([{ id: "property", name: "Haus" }]);
      return response([]);
    });
    vi.stubGlobal("fetch", fetchMock);
    createUrl = vi.fn().mockReturnValue("blob:test-csv");
    revokeUrl = vi.fn();
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = revokeUrl;
    click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  });
  afterEach(() => {
    cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals();
    URL.createObjectURL = originalCreate; URL.revokeObjectURL = originalRevoke;
  });
  function open(query = "") { return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "reader", organization_id: "org", role: "READ_ONLY" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/zahlungen" + query]}><PaymentsPage /></MemoryRouter></AuthCtx.Provider>); }
  const csv = () => screen.getByRole("button", { name: "CSV herunterladen" });
  const exportCalls = () => fetchMock.mock.calls.filter(([url]) => url.startsWith(route + "/export.csv"));
  async function loaded() { await screen.findByRole("status", { name: outputName }); }

  it.each(["list", "change event"])("keeps the loaded list and CSV usable when reselecting the same status with %s", async method => {
    function CurrentUrl() {
      const location = useLocation();
      return <span data-testid="current-url">{location.search}{location.hash}</span>;
    }
    rows = [
      { ...row("in", "700.00"), status: "booked" },
      { ...row("out", "50.00"), status: "booked" },
    ];
    const query = "?status=booked&bank_account_id=account&payment_type=KALTMIETE&keep=a%2Fb#selection";
    render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={["/zahlungen" + query]}><PaymentsPage /><CurrentUrl /></MemoryRouter></AuthCtx.Provider>);
    await loaded();
    const table = screen.getByRole("table");
    const tableBefore = table.innerHTML;
    const status = screen.getByRole("combobox", { name: "Statusfilter" });
    expect(nativeSelect(status)).toHaveValue("booked");
    if (method === "list") chooseOption(status, "booked");
    else chooseOption(nativeSelect(status), "booked");
    await loaded();
    expect(screen.queryByText("Lade...")).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toBe(table);
    expect(table.innerHTML).toBe(tableBefore);
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("650,00 €");
    expect(screen.getByTestId("current-url").textContent).toBe(query);
    expect(csv()).toBeEnabled();
    expect(fetchMock.mock.calls.filter(([url]) => url.split("?")[0] === route)).toHaveLength(1);
    fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const listUrl = fetchMock.mock.calls.find(([url]) => url.split("?")[0] === route)![0];
    expect(exportCalls()[0][0]).toBe(route + "/export.csv" + listUrl.slice(route.length));
  });

  it("refreshes the selected filters and their CSV when a warned draft finishes saving", async () => {
    const save = deferred<Response>();
    const draft = { ...row("saved-deposit", "1500.00"), payment_type: "KAUTION" };
    const filteredList = route + "?payment_type=KAUTION";
    const original = fetchMock.getMockImplementation()!;
    let saved = false;
    fetchMock.mockImplementation((url, options) => {
      if (url === route && options?.method === "POST") return save.promise;
      if (url === filteredList) return Promise.resolve(response(saved ? [draft] : []));
      return original(url, options);
    });
    open();
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "+ Neue Zahlung" }));
    chooseOption(expectExplicitSelect("Zahlungstyp *"), "KAUTION");
    const amount = screen.getByLabelText("Betrag *", { exact: true });
    fireEvent.change(amount, { target: { value: "1.500,00" } });
    fireEvent.submit(amount.closest("form")!);
    expect(fetchMock).toHaveBeenCalledWith(route, expect.objectContaining({ method: "POST" }));

    chooseOption(screen.getByRole("combobox", { name: "Zahlungstypfilter" }), "KAUTION");
    await screen.findByText("Keine Zahlungen vorhanden.");
    const beforeSave = fetchMock.mock.calls.length;
    await act(async () => {
      saved = true;
      save.resolve(response({ ...draft, account_type_warning: "DEPOSIT_ACCOUNT_TYPE_MISMATCH" }));
    });

    const refresh = fetchMock.mock.calls.slice(beforeSave).filter(([url]) => url.split("?")[0] === route);
    expect(refresh.map(([url]) => url)).toEqual([filteredList]);
    expect(screen.getByText("Kautionszahlungen gehören auf ein Kautionskonto.")).toBeVisible();
    expect(screen.getByRole("link", { name: "Entwurf öffnen" })).toHaveAttribute("href", "/zahlungen/saved-deposit");
    expect(await screen.findByRole("cell", { name: "Kaution" })).toBeVisible();
    expect(screen.queryByText("Lade...")).not.toBeInTheDocument();
    expect(csv()).toBeEnabled();
    fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(exportCalls()[0][0]).toBe(route + "/export.csv?payment_type=KAUTION");
  });

  it("names each filter exactly and displays the signed sum of all displayed statuses, not a bank balance", async () => {
    open();
    for (const label of ["Statusfilter", "Bankkontofilter", "Zahlungstypfilter"]) expect(screen.getByRole("combobox", { name: label })).toBeInTheDocument();
    expect(csv()).toBeDisabled();
    await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("650,00 €");
    expect(screen.getByText(/angezeigten.*Zeilen/)).toBeInTheDocument();
    expect(exportCalls()).toHaveLength(0);
    expect(csv()).toBeEnabled();
  });

  it("downloads the backend Blob with precisely the visible list filters, a safe filename, and revocation", async () => {
    open("?status=booked&bank_account_id=account&payment_type=KALTMIETE&ignored=private&lease_agreement_id=hidden"); await loaded();
    fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const listUrl = fetchMock.mock.calls.find(([url]) => url.split("?")[0] === route)![0];
    expect(exportCalls()[0][0]).toBe(route + "/export.csv" + listUrl.slice(route.length));
    expect(exportCalls()[0][1]!.credentials).toBe("include");
    expect(Array.from(new Uint8Array(await (createUrl.mock.calls[0][0] as Blob).arrayBuffer()))).toEqual(Array.from(new TextEncoder().encode("\ufeffID;Betrag\r\n")));
    const anchor = click.mock.instances[0] as HTMLAnchorElement;
    expect(anchor.download).toBe("zahlungen.csv");
    expect(anchor.href).toBe("blob:test-csv");
    expect(anchor.isConnected).toBe(false);
    expect(revokeUrl).toHaveBeenCalledWith("blob:test-csv");
  });

  it("uses exact large signed cents beyond the individual amount limit", async () => {
    rows = [row("one", "999999999999.99"), row("two", "999999999999.99"), row("out", "0.01")];
    open(); await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("1.999.999.999.999,97 €");
  });

  it("aggregates cents above Number.MAX_SAFE_INTEGER without losing a cent", async () => {
    rows = [...Array.from({ length: 100 }, (_, index) => row(`large-${index}`, "999999999999.99")), row("out", "0.01")];
    open(); await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("99.999.999.999.998,99 €");
  });

  it("keeps negative corrections exact", async () => {
    rows = [row("one", "-0.03"), row("two", "0.01")]; open(); await loaded();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("-0,02 €");
  });

  it("allows successful empty datasets to download their CSV header", async () => {
    rows = []; open(); await loaded(); fireEvent.click(csv());
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("0,00 €");
  });

  it.each([403, 404, 409, 422, "network"] as const)("keeps the list readable after export rejection %s and allows retry, including read-only callers", async status => {
    open(); await loaded();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("export.csv")) {
        if (status === "network") throw new Error("Netzwerkfehler");
        return new Response(JSON.stringify({ detail: "CSV nicht erlaubt" }), { status });
      }
      return defaultFetch(url, options);
    });
    fireEvent.click(csv());
    await screen.findByRole("alert");
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("650,00 €");
    expect(click).not.toHaveBeenCalled(); expect(createUrl).not.toHaveBeenCalled();
    expect(csv()).toBeEnabled();
    fetchMock.mockImplementation(defaultFetch);
    fireEvent.click(csv()); await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  });

  it.each([
    ["a lost request", new TypeError("Failed to fetch"), "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut."],
    ["a refusal", new Response(JSON.stringify({ detail: "CSV nicht erlaubt." }), { status: 403 }), "CSV nicht erlaubt. Bitte CSV herunterladen erneut versuchen."],
  ])("asks once to try again after %s of the CSV", async (_, outcome, sentence) => {
    open(); await loaded();
    fetchMock.mockImplementation(async () => { if (outcome instanceof Error) throw outcome; return outcome; });
    fireEvent.click(csv());
    expect((await screen.findByRole("alert")).textContent).toBe(sentence);
  });

  it("does not export after a failed list or lookup and offers list retry", async () => {
    fetchMock.mockRejectedValue(new Error("Liste fehlgeschlagen")); open();
    await screen.findByText("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut."); expect(csv()).toBeDisabled();
    expect(screen.queryByRole("status", { name: outputName })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
    expect(exportCalls()).toHaveLength(0);
  });

  it("blocks export until lookup Promise.all has completed", async () => {
    const pending = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => url === "/api/properties" ? pending.promise : defaultFetch(url, options));
    open(); await act(async () => {}); expect(csv()).toBeDisabled();
    await act(async () => pending.resolve(response([{ id: "property", name: "Haus" }])));
    await loaded(); expect(csv()).toBeEnabled();
  });

  it.each(["resolve", "reject"])("ignores stale list %s, including sums and export query", async outcome => {
    const old = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => url === route ? old.promise : defaultFetch(url, options));
    open();
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "booked");
    await loaded();
    await act(async () => { if (outcome === "resolve") old.resolve(response([row("old", "999.00")])); else old.reject(new Error("Veralteter Fehler")); });
    expect(screen.queryByText(/Veralteter Fehler/)).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("650,00 €");
    fireEvent.click(csv()); await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(exportCalls()[0][0]).toContain("status=booked");
  });

  it.each(["resolve", "reject"])("invalidates a pending export on filter change, late %s is inert", async outcome => {
    const pending = deferred<Response>(); open(); await loaded();
    fetchMock.mockImplementationOnce(() => pending.promise);
    fireEvent.click(csv()); fireEvent.click(csv()); expect(exportCalls()).toHaveLength(1);
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "booked");
    await loaded();
    await act(async () => { if (outcome === "resolve") pending.resolve(new Response("old")); else pending.reject(new Error("Veralteter Export")); });
    expect(click).not.toHaveBeenCalled(); expect(createUrl).not.toHaveBeenCalled();
    expect(screen.queryByText(/Veralteter Export/)).not.toBeInTheDocument();
    expect(csv()).toBeEnabled();
  });

  it("ignores the old export rejection while a newer export is pending", async () => {
    const old = deferred<Response>(); const latest = deferred<Response>();
    open(); await loaded();
    fetchMock.mockImplementationOnce(() => old.promise); fireEvent.click(csv());
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "booked");
    await loaded();
    fetchMock.mockImplementationOnce(() => latest.promise); fireEvent.click(csv());
    await act(async () => old.reject(new Error("Alter Exportfehler")));
    expect(csv()).toBeDisabled(); expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await act(async () => latest.resolve(new Response("current")));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(csv()).toBeEnabled();
  });

  it("does not show or export the previous success when the next list fails, and can retry", async () => {
    open(); await loaded();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementationOnce(async () => { throw new Error("Aktuelle Liste fehlgeschlagen"); });
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "booked");
    await screen.findByText("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
    expect(csv()).toBeDisabled(); expect(screen.queryByRole("status", { name: outputName })).not.toBeInTheDocument();
    fetchMock.mockImplementation(defaultFetch);
    fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
    await loaded(); expect(csv()).toBeEnabled();
  });

  it.each(["resolve", "reject"])("ignores export %s after unmount", async outcome => {
    const pending = deferred<Response>(); const view = open(); await loaded();
    fetchMock.mockImplementationOnce(() => pending.promise); fireEvent.click(csv()); view.unmount();
    await act(async () => { if (outcome === "resolve") pending.resolve(new Response("old")); else pending.reject(new Error("late")); });
    expect(click).not.toHaveBeenCalled(); expect(createUrl).not.toHaveBeenCalled();
  });

  it.each([["Statusfilter", "booked"], ["Bankkontofilter", "account"], ["Zahlungstypfilter", "KAUTION"]])("blocks a current list and pending download synchronously when %s changes", async (label, value) => {
    const pendingExport = deferred<Response>(); const pendingList = deferred<Response>();
    open(); await loaded();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => {
      if (url.includes("export.csv")) return pendingExport.promise;
      if (url.startsWith(route)) return pendingList.promise;
      return defaultFetch(url, options);
    });
    fireEvent.click(csv());
    chooseOption(screen.getByRole("combobox", { name: label }), value);
    expect(csv()).toBeDisabled(); expect(screen.queryByRole("status", { name: outputName })).not.toBeInTheDocument();
    await act(async () => pendingExport.resolve(new Response("old")));
    expect(click).not.toHaveBeenCalled(); expect(csv()).toBeDisabled();
    await act(async () => pendingList.resolve(response([row("new", "12.34")])));
    await loaded(); expect(csv()).toBeEnabled();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("12,34 €");
  });

  it.each(["resolve", "reject"])("does not allow a stale lookup %s to overwrite current rows or error", async outcome => {
    const oldLookup = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    let calls = 0;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => {
      if (url === "/api/properties" && calls++ === 0) return oldLookup.promise;
      return defaultFetch(url, options);
    });
    open();
    chooseOption(screen.getByRole("combobox", { name: "Statusfilter" }), "booked");
    await loaded();
    await act(async () => { if (outcome === "resolve") oldLookup.resolve(response([{ id: "old", name: "Veraltetes Haus" }])); else oldLookup.reject(new Error("Alter Lookupfehler")); });
    expect(screen.queryByText(/Veraltetes Haus|Alter Lookupfehler/)).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: outputName })).toHaveTextContent("650,00 €");
    expect(csv()).toBeEnabled();
  });

  it.each(["resolve", "reject"])("does not update a list after unmount (%s)", async outcome => {
    const pending = deferred<Response>();
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((url: string, options?: RequestInit) => url === route ? pending.promise : defaultFetch(url, options));
    const view = open(); view.unmount();
    await act(async () => { if (outcome === "resolve") pending.resolve(response(rows)); else pending.reject(new Error("late list")); });
    expect(exportCalls()).toHaveLength(0); expect(click).not.toHaveBeenCalled();
  });

  it("guards an old export click in the same React batch as a filter change", async () => {
    open(); await loaded();
    const button = csv();
    act(() => {
      chooseOption(nativeSelect(screen.getByRole("combobox", { name: "Statusfilter" })), "booked");
      fireEvent.click(button);
    });
    await loaded(); expect(exportCalls()).toHaveLength(0);
  });

  it("revokes and removes the anchor even if clicking fails, then permits retry", async () => {
    open(); await loaded(); click.mockImplementationOnce(() => { throw new Error("Download fehlgeschlagen"); });
    fireEvent.click(csv()); await screen.findByRole("alert");
    expect(revokeUrl).toHaveBeenCalledWith("blob:test-csv");
    expect(document.querySelector("a[download]")).toBeNull(); expect(csv()).toBeEnabled();
  });
});

it.each([
  [new ApiError(404, "Zahlungen konnten nicht geladen werden."), "Zahlungen konnten nicht geladen werden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert. Bitte erneut anmelden."],
  [new Error("Synthetic network failure"), "Synthetic network failure"],
])("renders load errors without the API class prefix and preserves auth and fallback: %s", async (error, expected) => {
  const get = vi.spyOn(api, "get").mockRejectedValue(error);
  try {
    render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><PaymentsPage /></MemoryRouter></AuthCtx.Provider>);
    const rendered = await screen.findByText(expected, { exact: true });
    expect(rendered.firstChild?.textContent?.trim()).toBe(expected);
    expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  } finally { get.mockRestore(); }
});

// An owner payment names the unit it pays (#1124): Bernd Brandt holds unit 2 and the Stellplatz 3 of Testhaus, a unit of another
// property and (corrected) unit 1; Anna Albers holds unit 1 only.
function stubUnitPayments(extra: Record<string, unknown> = {}) {
  const fixtures: Record<string, unknown> = {
    "/api/payments": [],
    "/api/bank-accounts": [{ id: "giro", property_id: "property", label: "Giro", account_type: "LAUFEND" }],
    "/api/properties": [{ id: "property", name: "Testhaus" }, { id: "other", name: "Zweithaus" }],
    "/api/leases": [],
    "/api/tenant-profiles": [{ id: "tenant", person_id: "anna" }],
    "/api/owner-profiles": [{ id: "bernd", person_id: "bernd" }, { id: "anna", person_id: "anna" }],
    "/api/persons": [{ id: "bernd", first_name: "Bernd", last_name: "Brandt" }, { id: "anna", first_name: "Anna", last_name: "Albers" }],
    "/api/units": [
      { id: "u1", property_id: "property", number: "1" }, { id: "u2", property_id: "property", number: "2" },
      { id: "u3", property_id: "property", number: "3" }, { id: "u7", property_id: "other", number: "7" },
    ],
    "/api/ownership": [
      { id: "o1", unit_id: "u2", owner_profile_id: "bernd", valid_from: "2020-01-01", valid_to: null, corrected_at: null },
      { id: "o2", unit_id: "u3", owner_profile_id: "bernd", valid_from: "2020-01-01", valid_to: "2025-01-01", corrected_at: null },
      { id: "o3", unit_id: "u7", owner_profile_id: "bernd", valid_from: "2020-01-01", valid_to: null, corrected_at: null },
      { id: "o4", unit_id: "u1", owner_profile_id: "bernd", valid_from: "2020-01-01", valid_to: null, corrected_at: "2026-02-01T10:00:00Z" },
      { id: "o5", unit_id: "u1", owner_profile_id: "anna", valid_from: "2020-01-01", valid_to: null, corrected_at: null },
    ],
    ...extra,
  };
  const fetchMock = vi.fn(async (input: string, options?: RequestInit) => {
    if (options?.method === "POST" && input === "/api/payments") return json({ id: "created" });
    if (input in fixtures) return json(fixtures[input]);
    throw new Error(`Unexpected URL: ${input}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
const unitOptions = (select: HTMLElement) => within(nativeSelect(select)).getAllByRole("option", { hidden: true }).map(option => option.textContent);
async function chooseOwnerPayment(owner: string) {
  await openCreate();
  chooseOption(expectExplicitSelect("Bankkonto *"), "giro");
  chooseOption(expectExplicitSelect("Zahlungstyp *"), "HAUSGELD_VORSCHUSS");
  chooseOption(expectExplicitSelect("Eigentümer *"), owner);
  return expectExplicitSelect("Einheit");
}

it("offers the units the chosen owner ever held in the property of the account, and „Nicht angegeben“", async () => {
  stubUnitPayments();
  const unit = await chooseOwnerPayment("bernd");
  // Unit 3 is offered although the ownership ended in 2025; the unit of another property and the corrected entry are not.
  expect(unitOptions(unit)).toEqual(["Nicht angegeben", "2", "3"]);
  expect(nativeSelect(unit)).toHaveValue("");
});

it("preselects the only unit the owner ever held in the property, and keeps „Nicht angegeben“ available", async () => {
  stubUnitPayments();
  const unit = await chooseOwnerPayment("anna");
  expect(unitOptions(unit)).toEqual(["Nicht angegeben", "1"]);
  expect(nativeSelect(unit)).toHaveValue("u1");
  chooseOption(unit, "");
  expect(nativeSelect(unit)).toHaveValue("");
});

it("sends the chosen unit with the new payment, or none when „Nicht angegeben“ stays", async () => {
  const fetchMock = stubUnitPayments();
  const unit = await chooseOwnerPayment("bernd");
  fireEvent.change(screen.getByPlaceholderText("700,00"), { target: { value: "20,00" } });
  fireEvent.change(screen.getByLabelText("Wertstellungsdatum *"), { target: { value: "2026-03-02" } });
  chooseOption(unit, "u3");
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  await waitFor(() => expect(fetchMock.mock.calls.some(([, options]) => options?.method === "POST")).toBe(true));
  const body = () => JSON.parse(fetchMock.mock.calls.find(([, options]) => options?.method === "POST")![1]!.body as string);
  expect(body()).toMatchObject({ bank_account_id: "giro", owner_profile_id: "bernd", payment_type: "HAUSGELD_VORSCHUSS", amount: "20.00", unit_id: "u3" });
});

it("sends no unit when the owner holds several and none was chosen", async () => {
  const fetchMock = stubUnitPayments();
  await chooseOwnerPayment("bernd");
  fireEvent.change(screen.getByPlaceholderText("700,00"), { target: { value: "20,00" } });
  fireEvent.change(screen.getByLabelText("Wertstellungsdatum *"), { target: { value: "2026-03-02" } });
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  await waitFor(() => expect(fetchMock.mock.calls.some(([, options]) => options?.method === "POST")).toBe(true));
  expect(JSON.parse(fetchMock.mock.calls.find(([, options]) => options?.method === "POST")![1]!.body as string).unit_id).toBeNull();
});

it("offers no unit for a rent payment or a reserve withdrawal, and forgets the unit when the owner changes", async () => {
  stubUnitPayments();
  const unit = await chooseOwnerPayment("bernd");
  chooseOption(unit, "u2");
  chooseOption(expectExplicitSelect("Eigentümer *"), "anna");
  expect(nativeSelect(expectExplicitSelect("Einheit"))).toHaveValue("u1");
  for (const type of ["KALTMIETE", "RUECKLAGENENTNAHME"]) {
    chooseOption(expectExplicitSelect("Zahlungstyp *"), type);
    expect(screen.queryByLabelText("Einheit")).not.toBeInTheDocument();
  }
});

it("shows the unit a payment names under its counterparty", async () => {
  stubUnitPayments({ "/api/payments": [{
    id: "p1", bank_account_id: "giro", property_id: "property", direction: "IN", amount: "40.00", value_date: "2026-03-02",
    payment_type: "HAUSGELD_VORSCHUSS", owner_profile_id: "bernd", tenant_profile_id: null, unit_id: "u2", status: "booked",
    period_year: 2026, period_month: 3, reverses_id: null, reversed_by_id: null,
  }, {
    id: "p2", bank_account_id: "giro", property_id: "property", direction: "IN", amount: "20.00", value_date: "2026-03-02",
    payment_type: "HAUSGELD_VORSCHUSS", owner_profile_id: "bernd", tenant_profile_id: null, unit_id: null, status: "booked",
    period_year: 2026, period_month: 3, reverses_id: null, reversed_by_id: null,
  }] });
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><PaymentsPage /></MemoryRouter></AuthCtx.Provider>);
  const rows = (await screen.findAllByRole("row")).slice(1);
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByText("Einheit: 2")).toBeInTheDocument();
  expect(within(rows[1]).queryByText(/Einheit/)).not.toBeInTheDocument();
});

it("keeps the successful draft accessible beside the account type warning", async () => {
  const post = vi.spyOn(api, "post").mockResolvedValue({
    id: "saved-deposit", status: "draft", account_type_warning: "DEPOSIT_ACCOUNT_TYPE_MISMATCH",
  });
  try {
    await openCreate();
    chooseOption(expectExplicitSelect("Zahlungstyp *"), "KAUTION");
    const amount = screen.getByLabelText("Betrag *", { exact: true });
    fireEvent.change(amount, { target: { value: "1.500,00" } });
    fireEvent.submit(amount.closest("form")!);

    const warning = await screen.findByText("Kautionszahlungen gehören auf ein Kautionskonto.");
    expect(warning.closest('[role="note"]')).toBeInTheDocument();
    expect(screen.getByText("Zahlung als Entwurf gespeichert.").closest('[role="status"]')).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Entwurf öffnen" })).toHaveAttribute("href", "/zahlungen/saved-deposit");
    expect(post).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Anlegen" })).not.toBeInTheDocument();
  } finally {
    post.mockRestore();
  }
});

it("shows a refused payment inside the form and keeps the entered amount", async () => {
  vi.spyOn(api, "post").mockRejectedValueOnce(new ApiError(409, "Abrechnungskreis fehlt."));
  await openCreate();
  const amount = screen.getByLabelText("Betrag *");
  fireEvent.change(amount, { target: { value: "850,00" } });
  fireEvent.submit(amount.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("Abrechnungskreis fehlt.");
  expect(amount.closest("form")).toContainElement(screen.getByRole("alert"));
  expect(amount).toHaveValue("850,00");
});

function withAccounts(accounts: object[]) {
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation((url, options) => String(url) === "/api/bank-accounts" ? Promise.resolve(json(accounts)) : original(url, options));
}
const ended = { id: "ended-account", property_id: "property", label: "Altkonto", account_type: "LAUFEND", is_active: false };

it("offers no ended account for a new payment and names it as ended in the filter", async () => {
  withAccounts([{ id: "open-account", property_id: "property", label: "Mietkonto", account_type: "LAUFEND", is_active: true }, ended]);
  await openCreate();
  const options = (name: string) => within(nativeSelect(screen.getByRole("combobox", { name }))).getAllByRole("option", { hidden: true }).map(option => option.textContent);
  expect(options("Bankkonto *")).toEqual(["Konto wählen", "Mietkonto (Testhaus)"]);
  expect(options("Bankkontofilter")).toEqual(["Alle Konten", "Mietkonto (Testhaus)", "Altkonto (Testhaus) (beendet)"]);
  expect(screen.queryByText(/Kein aktives Bankkonto/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "SEPA-Lastschrift öffnen" }));
  expect(options("SEPA-Bankkonto *")).toEqual(["Bitte ausdrücklich wählen", "Mietkonto · Testhaus"]);
});

it("says that no account is open when every account has ended", async () => {
  withAccounts([ended]);
  await openCreate();
  expect(screen.getByRole("note")).toHaveTextContent("Kein aktives Bankkonto vorhanden. Legen Sie unter Bankkonten ein Konto an.");
});

it("names an unreachable server in German, not in the words of the browser", async () => {
  vi.mocked(fetch).mockRejectedValue(new TypeError("Failed to fetch"));
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter><PaymentsPage /></MemoryRouter></AuthCtx.Provider>);
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
});

it.each(["KALTMIETE", "SONDERZAHLUNG", "KAUTION"])("goes back to „Eingang“ when „Rücklagenentnahme“ is left for %s", async type => {
  await openCreate();
  chooseOption(expectExplicitSelect("Zahlungstyp *"), "RUECKLAGENENTNAHME");
  expect(nativeSelect(screen.getByLabelText("Richtung *", { exact: true }))).toHaveValue("OUT");
  chooseOption(expectExplicitSelect("Zahlungstyp *"), type);
  expect(nativeSelect(screen.getByLabelText("Richtung *", { exact: true }))).toHaveValue("IN");
});

// Carla Carstens owns in Zweithaus only; „Leerhaus“ has no owner at all.
const twoProperties = () => stubUnitPayments({
  "/api/bank-accounts": ["property", "other", "empty"].map(id => ({ id: `giro-${id}`, property_id: id, label: `Giro ${id}`, account_type: "LAUFEND" })),
  "/api/properties": [{ id: "property", name: "Testhaus" }, { id: "other", name: "Zweithaus" }, { id: "empty", name: "Leerhaus" }],
  "/api/owner-profiles": [{ id: "bernd", person_id: "bernd" }, { id: "anna", person_id: "anna" }, { id: "carla", person_id: "carla" }],
  "/api/persons": [{ id: "bernd", first_name: "Bernd", last_name: "Brandt" }, { id: "anna", first_name: "Anna", last_name: "Albers" }, { id: "carla", first_name: "Carla", last_name: "Carstens" }],
  "/api/ownership": [
    { id: "o1", unit_id: "u1", owner_profile_id: "anna", valid_from: "2020-01-01", valid_to: null, corrected_at: null },
    { id: "o2", unit_id: "u2", owner_profile_id: "bernd", valid_from: "2020-01-01", valid_to: "2025-01-01", corrected_at: null },
    { id: "o3", unit_id: "u7", owner_profile_id: "bernd", valid_from: "2020-01-01", valid_to: null, corrected_at: null },
    { id: "o4", unit_id: "u7", owner_profile_id: "carla", valid_from: "2020-01-01", valid_to: null, corrected_at: null },
    { id: "o5", unit_id: "u1", owner_profile_id: "carla", valid_from: "2020-01-01", valid_to: null, corrected_at: "2026-02-01T10:00:00Z" },
  ],
});
const ownerNames = () => within(nativeSelect(screen.getByLabelText("Eigentümer *", { exact: true }))).getAllByRole("option", { hidden: true }).map(option => option.textContent);
const noOwnerHint = /Im Objekt dieses Bankkontos ist kein Eigentum erfasst/;

it("offers only owners who ever held a unit in the property of the chosen account, and says so when there is none", async () => {
  twoProperties();
  await openCreate();
  chooseOption(expectExplicitSelect("Zahlungstyp *"), "SONDERZAHLUNG");
  chooseOption(expectExplicitSelect("Bankkonto *"), "giro-property");
  expect(ownerNames()).toEqual(["Eigentümer wählen", "Bernd Brandt", "Anna Albers"]);
  expect(screen.queryByText(noOwnerHint)).toBeNull();
  chooseOption(expectExplicitSelect("Bankkonto *"), "giro-empty");
  expect(ownerNames()).toEqual(["Eigentümer wählen"]);
  expect(screen.getByText(noOwnerHint)).toBeVisible();
});

it("drops a chosen owner who holds nothing in the property of another account, and keeps one who does", async () => {
  twoProperties();
  await openCreate();
  chooseOption(expectExplicitSelect("Zahlungstyp *"), "HAUSGELD_VORSCHUSS");
  chooseOption(expectExplicitSelect("Bankkonto *"), "giro-property");
  chooseOption(expectExplicitSelect("Eigentümer *"), "bernd");
  chooseOption(expectExplicitSelect("Bankkonto *"), "giro-other");
  expect(nativeSelect(screen.getByLabelText("Eigentümer *", { exact: true }))).toHaveValue("bernd");
  chooseOption(expectExplicitSelect("Eigentümer *"), "carla");
  chooseOption(expectExplicitSelect("Bankkonto *"), "giro-property");
  expect(nativeSelect(screen.getByLabelText("Eigentümer *", { exact: true }))).toHaveValue("");
});

it("confirms a discarded draft once and does not promise that every discarded draft is listed", async () => {
  function State() { return <output data-testid="state">{JSON.stringify(useLocation().state)}</output>; }
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={[{ pathname: "/zahlungen", state: { notice: "Der Zahlungsentwurf wurde verworfen." } }]}><PaymentsPage /><State /></MemoryRouter></AuthCtx.Provider>);
  expect(screen.getByText("Der Zahlungsentwurf wurde verworfen.").closest("[role=status]")).not.toBeNull();
  await waitFor(() => expect(screen.getByTestId("state")).toHaveTextContent("null"));
  expect(await screen.findByText(/Eingänge minus Ausgänge/)).toHaveTextContent(
    "Eingänge minus Ausgänge aller angezeigten Zeilen, einschließlich Entwürfen, Stornos und aufbewahrter verworfener Zahlungen je Filter. Kein tatsächlicher Kontostand.");
});
