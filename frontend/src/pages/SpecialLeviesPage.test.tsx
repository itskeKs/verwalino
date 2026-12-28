import { dateValue } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import SpecialLeviesPage from "./SpecialLeviesPage";
import { createSpecialLevy, listSpecialLevies } from "../api/endpoints";

const auth = vi.hoisted(() => ({ role: "CLERK" }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { role: auth.role } }) }));
vi.mock("../components/AccountingScopeSelector", () => ({ AccountingScopeSelector: (p: { propertyId?: string; capability: string; label?: string; onChange: (id: string | null) => void }) => <select aria-label={p.label ?? `Abrechnungskreis ${p.capability}`} onChange={e => p.onChange(e.target.value || null)}><option value="">Kreis wählen</option><option value={`scope-${p.propertyId}`}>WEG Gesamtobjekt</option><option value="scope-other">Weiterer WEG-Kreis</option></select> }));
const levy = { id: "levy", property_id: "p1", accounting_scope_id: "scope-p1", amount: "10000.00", due_date: "2026-06-15", resolution_id: null, allocations: [
  { owner_profile_id: "o1", unit_id: "u1", mea: "300.000000", amount: "3000.00" },
  { owner_profile_id: "o2", unit_id: "u2", mea: "300.000000", amount: "3000.00" },
  { owner_profile_id: "o3", unit_id: "u3", mea: "400.000000", amount: "4000.00" },
] };
let getRows: () => Promise<typeof levy[]>;
beforeEach(() => {
  auth.role = "CLERK"; getRows = async () => [];
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url === "/api/properties") return [{ id: "p1", name: "Sonnenhof", management_type: "WEG" }, { id: "p2", name: "Parkhof", management_type: "WEG" }];
    if (url.startsWith("/api/units")) return [1, 2, 3].map(n => ({ id: `u${n}`, property_id: "p1", number: String(n), usage_type: n === 3 ? "STELLPLATZ" : "WOHNUNG" }));
    if (url === "/api/owner-profiles") return [1, 2, 3].map(n => ({ id: `o${n}`, person_id: `person${n}` }));
    if (url.startsWith("/api/meetings?")) return [{ id: "meeting", property_id: "p1", meeting_date: "2026-05-15" }];
    if (url === "/api/meetings/meeting/agenda") return [{ id: "top", item_number: 3 }];
    if (url === "/api/meetings/meeting/resolutions") return [{ id: "resolution", agenda_item_id: "top", result: "ANGENOMMEN", wording: "Dachreparatur" }, { id: "rejected", result: "ABGELEHNT", wording: "Abgelehnte Maßnahme" }];
    if (url.startsWith("/api/meetings/register/")) return [{ id: "entry", resolution_id: "resolution", resolution_date: "2026-05-15" }];
    if (url === "/api/persons") return [1, 2, 3].map(n => ({ id: `person${n}`, first_name: "Ada", last_name: `Besitzer ${n}` }));
    if (url.startsWith("/api/special-levies?")) return getRows();
    throw new Error(`Unexpected GET ${url}`);
  });
  vi.spyOn(api, "post").mockResolvedValue(levy);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
function show() { return render(<MemoryRouter><SpecialLeviesPage /></MemoryRouter>); }
async function choose() {
  await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p1");
  chooseOption(screen.getByLabelText("Abrechnungskreis read"), "scope-p1");
  await screen.findByText("Keine Sonderumlagen vorhanden.");
  if (auth.role === "CLERK" || auth.role === "OWNER_ADMIN") await screen.findByRole("option", { hidden: true, name: "15.05.2026 · TOP 3 · Dachreparatur" });
  if (auth.role === "CLERK" || auth.role === "OWNER_ADMIN") chooseOption(screen.getByLabelText("Abrechnungskreis der Sonderumlage"), "scope-p1");
}
function fill(amount = "10000,00", date = "2026-06-15") {
  chooseOption(screen.getByLabelText("Beschluss *"), "resolution");
  fireEvent.change(screen.getByLabelText("Betrag (EUR) *"), { target: { value: amount } });
  fireEvent.change(screen.getByLabelText("Fällig am *"), { target: { value: date } });
}
it("does not issue an unscoped GET, and links existing workflows", async () => {
  show(); await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  expect(vi.mocked(api.get).mock.calls.some(([url]) => url.startsWith("/api/special-levies"))).toBe(false);
  expect(screen.getByRole("link", { name: "Eigentümerkonto" })).toHaveAttribute("href", "/mietkonto");
  expect(screen.getByRole("link", { name: "Mahnungen" })).toHaveAttribute("href", "/mahnungen");
});
it("shows the shared loading line while the master data loads", async () => {
  show();
  expect(screen.getByText("Wird geladen …")).toBeVisible();
  await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  expect(screen.queryByText("Wird geladen …")).toBeNull();
});
it("creates an exact decimal payload and displays only frozen server shares with human labels", async () => {
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await screen.findByText("Ada Besitzer 1");
  expect(api.post).toHaveBeenCalledWith("/api/special-levies", { property_id: "p1", accounting_scope_id: "scope-p1", amount: "10000.00", due_date: "2026-06-15", resolution_id: "resolution" });
  expect(screen.getAllByText("3.000,00 €")).toHaveLength(2);
  expect(screen.getByText("4.000,00 €")).toBeVisible();
  // Every unit is „Einheit“ with its own number: a parking space is no „Wohnung“.
  expect(screen.getByText("Einheit 3")).toBeVisible();
  expect(screen.queryByText(/Wohnung/)).not.toBeInTheDocument();
  expect(screen.getAllByText("300")).toHaveLength(2);
  expect(screen.getByText("400")).toBeVisible();
});
it("sets the shares of a levy in numeric cells under numeric headings, so an amount never splits across lines", async () => {
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await screen.findByText("Ada Besitzer 1");
  const table = screen.getByRole("table");
  expect(within(table).getByRole("columnheader", { name: "Anteil" })).toHaveClass("numeric");
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(3);
  for (const row of rows) expect(within(row).getAllByRole("cell")[3]).toHaveClass("numeric");
});
it.each(["READ_ONLY", "UNKNOWN"])("%s cannot save but can list in READ scope", async role => {
  auth.role = role; show(); await choose();
  expect(screen.queryByLabelText("Betrag (EUR) *")).toBeNull();
  expect(screen.queryByRole("button", { name: "Sonderumlage anlegen" })).toBeNull();
});
it.each(["0", "0,00", "-1", "1e4", "1.001", "1000000000000", "NaN", "6.000,0x"])("rejects invalid amount %s", async amount => {
  show(); await choose(); fill(amount); fireEvent.submit(screen.getByRole("button", { name: "Sonderumlage anlegen" }).closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent(/^Betrag \(EUR\): /); expect(api.post).not.toHaveBeenCalled();
});
it("names the accepted notation when a typed amount is refused", async () => {
  show(); await choose(); fill("abc"); fireEvent.submit(screen.getByRole("button", { name: "Sonderumlage anlegen" }).closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("Betrag (EUR): Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(screen.getByLabelText("Betrag (EUR) *")).toHaveValue("abc");
});
it.each([["6.000,00", "6000.00"], ["1.200,00", "1200.00"], ["6000,00", "6000.00"], ["1234,5", "1234.50"], ["6000.00", "6000.00"]])("sends the typed amount %s as %s", async (typed, sent) => {
  show(); await choose(); fill(typed); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/special-levies", expect.objectContaining({ amount: sent })));
});
it("accepts the Numeric(14,2) maximum without float conversion", async () => {
  show(); await choose(); fill("999999999999,99"); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/special-levies", expect.objectContaining({ amount: "999999999999.99" })));
});
it.each([401, 403, 404, 409, 422])("retains inputs after HTTP %s and permits retry", async status => {
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(status, "Speichern fehlgeschlagen"));
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Speichern fehlgeschlagen");
  expect(screen.getByLabelText("Betrag (EUR) *")).toHaveValue("10000,00");
  fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" })); await screen.findByText("Ada Besitzer 1");
});
it("prevents duplicate submits and a late list cannot erase created shares", async () => {
  let resolveList!: (value: typeof levy[]) => void; let resolvePost!: (value: typeof levy) => void;
  show(); await choose();
  getRows = () => new Promise(resolve => { resolveList = resolve; });
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
  vi.mocked(api.post).mockImplementation(() => new Promise(resolve => { resolvePost = resolve; }));
  fill(); const form = screen.getByRole("button", { name: "Sonderumlage anlegen" }).closest("form")!;
  fireEvent.submit(form); fireEvent.submit(form); expect(api.post).toHaveBeenCalledTimes(1);
  await act(async () => { resolvePost(levy); }); await screen.findByText("Ada Besitzer 1");
  await act(async () => { resolveList([]); }); expect(screen.getByText("Ada Besitzer 1")).toBeVisible();
});
it("resets scopes and results on property changes, ignoring old requests", async () => {
  let resolve!: (value: typeof levy[]) => void;
  show(); await choose(); getRows = () => new Promise(r => { resolve = r; });
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p2");
  await act(async () => { resolve([levy]); }); expect(screen.queryByText("Ada Besitzer 1")).toBeNull();
  fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte den Abrechnungskreis der Sonderumlage wählen.");
  expect(api.post).not.toHaveBeenCalled();
});
it("retries a failed list request", async () => {
  show(); await choose(); getRows = async () => { throw new Error("Netzwerkfehler"); };
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" })); await screen.findByText("Netzwerkfehler");
  getRows = async () => [levy]; fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" })); await screen.findByText("Ada Besitzer 1");
});
it("shows a refusal once when the list and the creation fail for the same reason", async () => {
  const refusal = "Das Bankkonto „Laufendes Konto“ hat noch keinen Abrechnungskreis.";
  show(); await choose();
  getRows = async () => { throw new ApiError(409, refusal, "SCOPE_ACCOUNT_UNCLASSIFIED"); };
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" })); await screen.findByText(refusal);
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, refusal, "SCOPE_ACCOUNT_UNCLASSIFIED"));
  fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
  expect(await screen.findAllByRole("alert")).toHaveLength(1);
  expect(screen.getAllByText(refusal)).toHaveLength(1);
});
it("shows only the current refusal when another account is named by the creation than by the list", async () => {
  const refusal = (name: string) => new ApiError(409, `Das Bankkonto „${name}“ hat noch keinen Abrechnungskreis.`, "SCOPE_ACCOUNT_UNCLASSIFIED");
  show(); await choose();
  getRows = async () => { throw refusal("Konto A"); };
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" })); await screen.findByText(/Konto A/);
  vi.mocked(api.post).mockRejectedValueOnce(refusal("Konto B"));
  fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await screen.findByText(/Konto B/);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(screen.queryByText(/Konto A/)).toBeNull();
  getRows = async () => { throw refusal("Konto C"); };
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" })); await screen.findByText(/Konto C/);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(screen.queryByText(/Konto B/)).toBeNull();
});
it("keeps failures with different causes apart", async () => {
  show(); await choose();
  getRows = async () => { throw new ApiError(409, "Das Bankkonto „Konto A“ hat noch keinen Abrechnungskreis.", "SCOPE_ACCOUNT_UNCLASSIFIED"); };
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" })); await screen.findByText(/Konto A/);
  vi.mocked(api.post).mockRejectedValueOnce(new Error("Netzwerk unterbrochen"));
  fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await screen.findByText("Netzwerk unterbrochen");
  expect(screen.getAllByRole("alert")).toHaveLength(2);
});
it("sanitizes extra fields and URL-encodes endpoint filters", async () => {
  const body = { property_id: "p1", accounting_scope_id: "scope-p1", amount: "10000.00", due_date: "2026-06-15", resolution_id: "resolution", allocations: levy.allocations };
  await createSpecialLevy(body);
  expect(api.post).toHaveBeenCalledWith("/api/special-levies", { property_id: "p1", accounting_scope_id: "scope-p1", amount: "10000.00", due_date: "2026-06-15", resolution_id: "resolution" });
  await listSpecialLevies("scope&1", "property/1");
  expect(api.get).toHaveBeenCalledWith("/api/special-levies?accounting_scope_id=scope%261&property_id=property%2F1");
});


it("retains inputs after a network failure", async () => {
  vi.mocked(api.post).mockRejectedValueOnce(new Error("Netzwerk unterbrochen"));
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Netzwerk unterbrochen");
  expect(dateValue(screen.getByLabelText("Fällig am *"))).toBe("2026-06-15");
  expect(screen.getByRole("button", { name: "Sonderumlage anlegen" })).toBeEnabled();
});
it("rejects an invalid due date without imposing a future-only restriction", async () => {
  show(); await choose(); fill("1", "");
  fireEvent.submit(screen.getByRole("button", { name: "Sonderumlage anlegen" }).closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("gültiges Fälligkeitsdatum");
  expect(api.post).not.toHaveBeenCalled();
  fill("0,01", "2020-02-29"); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/special-levies", expect.objectContaining({ amount: "0.01", due_date: "2020-02-29" })));
});
it("ignores a completed creation after switching the property", async () => {
  let finish!: (value: typeof levy) => void;
  vi.mocked(api.post).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p2");
  await act(async () => { finish(levy); });
  expect(screen.queryByText("Ada Besitzer 1")).toBeNull();
  expect(nativeSelect(screen.getByLabelText("WEG-Objekt *"))).toHaveValue("p2");
});
it("ignores late creation results after unmount", async () => {
  let finish!: (value: typeof levy) => void;
  vi.mocked(api.post).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const view = show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  view.unmount(); await act(async () => { finish(levy); }); expect(api.post).toHaveBeenCalledTimes(1);
});
it("preserves newly created shares when switching the listing to the preparation scope", async () => {
  const created = { ...levy, accounting_scope_id: "scope-other" };
  vi.mocked(api.post).mockResolvedValue(created);
  show(); await choose();
  const prepare = screen.getByLabelText("Abrechnungskreis der Sonderumlage");
  chooseOption(prepare, "scope-other");
  fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalled());
  await waitFor(() => expect(api.get).toHaveBeenCalledWith("/api/special-levies?accounting_scope_id=scope-other&property_id=p1"));
  await act(async () => {});
  expect(screen.getByText("Ada Besitzer 1")).toBeVisible();
});

it("requires an adopted resolution and retains financial inputs when missing", async () => {
  show(); await choose(); fill();
  chooseOption(screen.getByLabelText("Beschluss *"), "");
  fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Eine Sonderumlage braucht einen Beschluss.");
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Betrag (EUR) *")).toHaveValue("10000,00");
  expect(dateValue(screen.getByLabelText("Fällig am *"))).toBe("2026-06-15");
  expect(nativeSelect(screen.getByLabelText("Beschluss *"))).toBeRequired();
  expect(screen.queryByRole("option", { hidden: true, name: /Abgelehnte Maßnahme/ })).toBeNull();
});
it("labels an unlinked levy and replaces the one-time form with the confirmed reference", async () => {
  vi.spyOn(api, "put").mockResolvedValue({ ...levy, resolution_id: "resolution" });
  show(); await choose(); getRows = async () => [levy];
  fireEvent.click(screen.getByRole("button", { name: "Aktualisieren" }));
  expect(await screen.findByText("ohne Beschlussbezug")).toBeVisible();
  chooseOption(screen.getByLabelText("Beschluss einmalig zuordnen"), "resolution");
  fireEvent.click(screen.getByRole("button", { name: "Beschluss zuordnen" }));
  expect(await screen.findByRole("link", { name: "15.05.2026 · TOP 3" })).toHaveAttribute("href", "/beschluss-sammlung?property_id=p1#beschluss-entry");
  expect(api.put).toHaveBeenCalledWith("/api/special-levies/levy/resolution", { resolution_id: "resolution" });
  expect(screen.queryByText("ohne Beschlussbezug")).toBeNull();
  expect(screen.queryByRole("button", { name: "Beschluss zuordnen" })).toBeNull();
  expect(screen.getAllByText("3.000,00 €")).toHaveLength(2);
});

it("confirms a saved levy, empties the amount and leaves no stale filter hint", async () => {
  show(); await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p1");
  await screen.findByRole("option", { hidden: true, name: "15.05.2026 · TOP 3 · Dachreparatur" });
  chooseOption(screen.getByLabelText("Abrechnungskreis der Sonderumlage"), "scope-p1");
  expect(screen.getByText("Bitte WEG-Objekt und Abrechnungskreis wählen.")).toBeVisible();
  fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect((await screen.findByText("Sonderumlage gespeichert.")).closest("[role=status]")).not.toBeNull();
  expect(screen.getByRole("button", { name: "Sonderumlage anlegen" }).closest("form")).toContainElement(screen.getByRole("status"));
  expect(screen.getByRole("button", { name: "Schließen" })).toBeVisible();
  expect(screen.getByText("Ada Besitzer 1")).toBeVisible();
  expect(screen.getByLabelText("Betrag (EUR) *")).toHaveValue("");
  expect(screen.queryByText("Bitte WEG-Objekt und Abrechnungskreis wählen.")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});
it("clears an earlier refusal when the save succeeds", async () => {
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, "Speichern fehlgeschlagen"));
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Speichern fehlgeschlagen");
  expect(screen.queryByText("Sonderumlage gespeichert.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByText("Sonderumlage gespeichert.")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});
it("withdraws the confirmation when the next entry begins", async () => {
  show(); await choose(); fill(); fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  await screen.findByText("Sonderumlage gespeichert.");
  fireEvent.change(screen.getByLabelText("Betrag (EUR) *"), { target: { value: "500" } });
  expect(screen.queryByText("Sonderumlage gespeichert.")).toBeNull();
});
it("names the form's circle when a save is tried without one", async () => {
  show(); await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p1");
  await screen.findByRole("option", { hidden: true, name: "15.05.2026 · TOP 3 · Dachreparatur" });
  fill(); expect(screen.queryByText("Bitte den Abrechnungskreis der Sonderumlage wählen.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sonderumlage anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte den Abrechnungskreis der Sonderumlage wählen.");
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Betrag (EUR) *")).toHaveValue("10000,00");
  chooseOption(screen.getByLabelText("Abrechnungskreis der Sonderumlage"), "scope-p1");
  expect(screen.queryByText("Bitte den Abrechnungskreis der Sonderumlage wählen.")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("says in German that the server could not be reached", async () => {
  vi.restoreAllMocks();
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  try {
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});

it("offers its selects without dashes and breaks a long owner name and unit number", async () => {
  const long = "B".repeat(60), answer = vi.mocked(api.get).getMockImplementation()!;
  vi.mocked(api.get).mockImplementation(async (url, options) => {
    if (url === "/api/persons") return [1, 2, 3].map(n => ({ id: `person${n}`, first_name: "Ada", last_name: long }));
    if (url.startsWith("/api/units")) return [1, 2, 3].map(n => ({ id: `u${n}`, property_id: "p1", number: long, usage_type: "WOHNUNG" }));
    return answer(url, options);
  });
  getRows = async () => [levy];
  const view = show();
  await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  const options = (name: string) => nativeSelect(screen.getByLabelText(name)).options[0].text;
  expect(options("WEG-Objekt *")).toBe("WEG-Objekt wählen");
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p1");
  chooseOption(screen.getByLabelText("Abrechnungskreis read"), "scope-p1");
  await screen.findByRole("table");
  expect(options("Beschluss *")).toBe("Angenommenen Beschluss wählen");
  for (const cell of Array.from(view.container.querySelector("tbody tr")!.children).slice(0, 2))
    expect(cell.querySelector(".breakable-token")).toHaveTextContent(long);
});
