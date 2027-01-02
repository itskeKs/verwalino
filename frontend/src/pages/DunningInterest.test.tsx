import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api } from "../api/client";
import { DunningNoticesPage } from "./DunningNoticesPage";
import { DunningNoticeDetailPage } from "./DunningNoticeDetailPage";
import { OpenItemsPage } from "./OpenItemsPage";

const auth = vi.hoisted(() => ({ role: "CLERK", organization_id: "org" }));
vi.mock("../auth/useAuth", async importOriginal => ({ ...await importOriginal<typeof import("../auth/useAuth")>(), useAuth: () => ({ session: auth }) }));
vi.mock("../components/AccountingScopeSelector", () => ({ AccountingScopeSelector: (p: { onChange: (id: string) => void; onValidityChange: (valid: boolean) => void }) => <button type="button" onClick={() => { p.onChange("scope"); p.onValidityChange(true); }}>Kreis wählen</button> }));
const notice = { id: "notice", status: "issued", level: 1, issue_date: "2026-03-02", due_date: "2026-03-16", principal_amount: "700.00", fee_amount: "0.00", interest_amount: "8.63", total_amount: "708.63", included_items: [], interest_snapshot: { base_interest_rate: "2.50", annual_rate: "7.50", reference_date: "2026-03-02", items: [{ payment_type: "KALTMIETE", period_year: 2026, period_month: 1, due_date: "2026-01-01", days: 60, principal: "700.00", interest: "8.63" }] } };
const defaults = { fee_level_1: "0.00", fee_level_2: "2.50", fee_level_3: "2.50", default_interest_enabled: false, base_rate_covered_until: "2026-12-31" };
let settings: () => Promise<typeof defaults>;
beforeEach(() => {
  auth.role = "CLERK"; auth.organization_id = "org";
  settings = async () => defaults;
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url === "/api/dunning/settings") return settings();
    if (url === "/api/dunning/notice") return notice;
    if (url.startsWith("/api/dunning")) return [];
    if (url === "/api/tenant-profiles") return [{ id: "tenant", person_id: "person" }];
    if (url === "/api/owner-profiles") return [{ id: "owner", person_id: "person" }];
    if (url === "/api/persons") return [{ id: "person", first_name: "Ada", last_name: "Test" }];
    if (url.startsWith("/api/leases")) return [{ id: "lease", tenant_profile_id: "tenant", unit_id: "unit", valid_from: "2026-01-01" }];
    if (url.startsWith("/api/units")) return [{ id: "unit", property_id: "property", number: "2" }];
    if (url.startsWith("/api/properties")) return [{ id: "property", name: "Haus", management_type: "WEG" }];
    if (url.startsWith("/api/economic-plans")) return [];
    throw new Error(`Unexpected GET ${url}`);
  });
  vi.spyOn(api, "post").mockResolvedValue(notice);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
function show() { return render(<MemoryRouter initialEntries={["/mahnungen?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease"]}><Routes><Route path="/mahnungen" element={<DunningNoticesPage />} /><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>); }
async function ready() { await within(nativeSelect(screen.getByLabelText("Mietvertrag *"))).findByRole("option", { hidden: true, name: /Ada Test · Haus · Einheit 2 · Vertrag ab/ }); fireEvent.click(screen.getByRole("button", { name: "Kreis wählen" })); }
it("reads organization settings without offering a clerk an edit", async () => {
  show(); await ready();
  expect(await screen.findByLabelText("Mahngebühr Stufe 2 (EUR)")).toHaveValue("2,50");
  expect(screen.getByLabelText("Mahngebühr Stufe 2 (EUR)")).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Verzugszinsen automatisch berechnen")).toBeDisabled();
  expect(screen.queryByText("Mahneinstellungen speichern")).toBeNull();
});

it("an administrator saves the three fees as exact decimal text and enables interest", async () => {
  auth.role = "OWNER_ADMIN";
  const updated = { fee_level_1: "0.00", fee_level_2: "3.00", fee_level_3: "4.00", default_interest_enabled: true };
  vi.spyOn(api, "put").mockResolvedValue(updated);
  show(); await ready();
  const fee = await screen.findByLabelText("Mahngebühr Stufe 2 (EUR)");
  fireEvent.change(fee, { target: { value: "3,00" } });
  fireEvent.change(screen.getByLabelText("Mahngebühr Stufe 3 (EUR)"), { target: { value: "4,00" } });
  fireEvent.click(screen.getByLabelText("Verzugszinsen automatisch berechnen"));
  fireEvent.submit(fee.closest("form")!);
  expect(api.put).toHaveBeenCalledWith("/api/dunning/settings", updated);
  await screen.findByText("Mahneinstellungen gespeichert.");
});

it("creates the tenant notice without a manual rate", async () => {
  show(); await ready();
  expect(screen.queryByLabelText("Basiszinssatz (%)")).toBeNull();
  fireEvent.submit(screen.getByRole("button", { name: "Entwurf anlegen" }).closest("form")!);
  await screen.findByText("Verzugszinsen");
  expect(api.post).toHaveBeenCalledWith("/api/dunning/tenant", expect.objectContaining({ accounting_scope_id: "scope" }));
  expect(vi.mocked(api.post).mock.calls[0][1]).not.toHaveProperty("base_interest_rate");
});

it("shows frozen interest, rates, reference date and item days without recalculation", async () => {
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  expect(await screen.findByText("Verzugszinsen")).toBeVisible();
  expect(screen.getAllByText("8,63 €").length).toBeGreaterThan(0);
  expect(screen.getByText("708,63 €")).toBeVisible();
  expect(screen.getByText("Basiszinssatz: 2,5 %")).toBeVisible(); expect(screen.getByText(/Jahreszinssatz: 7,5 %/)).toBeVisible();
  expect(screen.getAllByText("02.03.2026").length).toBeGreaterThan(0);
  const row = screen.getByRole("row", { name: /Kaltmiete/ });
  expect(within(row).getByText("60")).toBeVisible(); expect(within(row).getByText("01.01.2026")).toBeVisible();
});

it("puts complete principal, interest and open amounts before descriptive columns", async () => {
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? {
    ...notice,
    included_items: Array.from({ length: 12 }, (_, month) => ({ payment_type: "NK_VORAUSZAHLUNG", period_year: 2026, period_month: month + 1, soll: "1234.56", ist: "0.00", open_amount: "1234.56" })),
    interest_snapshot: { ...notice.interest_snapshot, items: Array.from({ length: 12 }, (_, month) => ({ ...notice.interest_snapshot.items[0], period_month: month + 1, principal: "1234.56", interest: "15.22" })) },
  } : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  await screen.findByText("Eingefrorene Zinsberechnung");
  const tables = screen.getAllByRole("table").filter(table => within(table).queryAllByRole("columnheader").length);
  expect(within(tables[0]).getAllByRole("columnheader").map(cell => cell.textContent)).toEqual(["Hauptforderung", "Zinsen", "Typ", "Periode", "Fälligkeit", "Tage"]);
  expect(within(tables[1]).getAllByRole("columnheader").map(cell => cell.textContent)).toEqual(["Offen", "Soll", "Ist", "Periode", "Typ"]);
  expect(within(tables[0]).getAllByRole("cell").slice(0, 2).map(cell => cell.textContent)).toEqual(["1.234,56 €", "15,22 €"]);
  expect(within(tables[1]).getAllByRole("cell").slice(0, 3).map(cell => cell.textContent)).toEqual(["1.234,56 €", "1.234,56 €", "0,00 €"]);
  for (const table of tables) expect(within(table).getAllByRole("row")).toHaveLength(13);
});

it("names an item without a year by its due date, so that two refunds of one type read differently", async () => {
  // A refund of the new rule stores no year at all (null) and its value date; the old rule stored the year 0 and the first of January of the year it was made in.
  const refund = (open: string, due_date?: string, period_year: number | null = null) => ({ payment_type: "HAUSGELD_VORSCHUSS", period_year, period_month: null, soll: "0.00", ist: `-${open}`, open_amount: open, ...(due_date ? { due_date } : {}) });
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? { ...notice, interest_snapshot: null, included_items: [
    { payment_type: "HAUSGELD_VORSCHUSS", period_year: 2026, period_month: 3, soll: "400.00", ist: "0.00", open_amount: "400.00", due_date: "2026-03-06" },
    refund("50.00", "2026-03-10"), refund("30.00", "2026-03-25"), refund("20.00"),
  ] } : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  await screen.findByText("Rückstandsaufstellung");
  const table = screen.getAllByRole("table").find(candidate => within(candidate).queryByRole("columnheader", { name: "Periode" }))!;
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map(row => within(row).getAllByRole("cell").map(cell => cell.textContent))).toEqual([
    ["400,00 €", "400,00 €", "0,00 €", "März 2026", "Hausgeld-Vorschuss"],
    ["50,00 €", "0,00 €", "-50,00 €", "Fällig am 10.03.2026", "Hausgeld-Vorschuss"],
    ["30,00 €", "0,00 €", "-30,00 €", "Fällig am 25.03.2026", "Hausgeld-Vorschuss"],
    ["20,00 €", "0,00 €", "-20,00 €", "—", "Hausgeld-Vorschuss"],
  ]);
});

it("shows a notice issued under the old rule as it showed it: the year 0 with the first of January it stored is no due date", async () => {
  const stored = (open: string, due_date: string, period_year: number | null) => ({ payment_type: "HAUSGELD_VORSCHUSS", period_year, period_month: null, soll: "0.00", ist: `-${open}`, open_amount: open, due_date });
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? { ...notice, interest_snapshot: null, included_items: [
    stored("50.00", "2026-01-01", 0), stored("30.00", "2026-01-01", null),
  ] } : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  await screen.findByText("Rückstandsaufstellung");
  const table = screen.getAllByRole("table").find(candidate => within(candidate).queryByRole("columnheader", { name: "Periode" }))!;
  const periods = within(table).getAllByRole("row").slice(1).map(row => within(row).getAllByRole("cell")[3].textContent);
  // The year 0 (old rule) reads "—" as it always did; no year at all with a date (new rule) reads the value date, also on 1 January.
  expect(periods).toEqual(["—", "Fällig am 01.01.2026"]);
});

const segmented = (premium: 5 | 9, extra: object = {}) => ({
  ...notice, interest_amount: premium === 9 ? "5.91" : "3.64",
  interest_snapshot: { premium, reference_date: "2026-10-31", ...extra, items: [{
    payment_type: "KALTMIETE", period_year: 2026, period_month: 4, due_date: "2026-04-07", days: 207, principal: "100.00", interest: premium === 9 ? "5.91" : "3.64",
    segments: [{ start: "2026-04-08", end: "2026-06-30", days: 84, principal: "100.00", base_interest_rate: "1.27", annual_rate: `${1.27 + premium}`, interest: "2.36" }],
  }] },
});
const showNotice = (stored: object) => {
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? stored : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
};
it.each([
  [9, 2, "Der Aufschlag richtet sich nach der Nutzung der Einheit: Die Einheit wird gewerblich genutzt, deshalb wurden 9 Prozentpunkte angewendet (Annahme: kein Verbraucher). Für jede andere Einheit gelten 5 Prozentpunkte."],
  [5, 1, "Der Aufschlag richtet sich nach der Nutzung der Einheit: Die Einheit wird nicht gewerblich genutzt, deshalb wurden 5 Prozentpunkte angewendet. Für eine gewerblich genutzte Einheit gelten 9 Prozentpunkte (Annahme: kein Verbraucher)."],
] as const)("names the %i point premium and the unit's usage it follows from", async (premium, paragraph, sentence) => {
  showNotice(segmented(premium, { premium_rule: "unit_usage" }));
  expect(await screen.findByText(`Basiszinssatz + ${premium} Prozentpunkte (§ 288 Abs. ${paragraph} BGB)`)).toBeVisible();
  expect(screen.getByText(sentence)).toBeVisible();
});

it("writes the rates of an interest segment as percentages without trailing zeros", async () => {
  const stored = segmented(9);
  const [item] = stored.interest_snapshot.items;
  showNotice({ ...stored, interest_snapshot: { ...stored.interest_snapshot, items: [{ ...item, segments: [{ ...item.segments[0], annual_rate: "10.5000", base_interest_rate: "1.5000" }] }] } });
  const row = await screen.findByRole("row", { name: /08\.04\.2026 bis 30\.06\.2026/ });
  expect(within(row).getByRole("cell", { name: "10,5 %" })).toBeVisible();
  expect(within(row).getByRole("cell", { name: "1,5 %" })).toBeVisible();
});

it.each([5, 9] as const)("names no unit rule on a %i point notice that stored none (issued before, owner notices)", async premium => {
  showNotice(segmented(premium));
  expect(await screen.findByText(`Basiszinssatz + ${premium} Prozentpunkte (§ 288 Abs. ${premium === 9 ? 2 : 1} BGB)`)).toBeVisible();
  expect(screen.queryByText(/Nutzung der Einheit/)).toBeNull();
});

it.each(["KALTMIETE", "NK_VORAUSZAHLUNG"])("shows the stored interest start only on the new %s row alongside legacy data", async payment_type => {
  const legacy = notice.interest_snapshot.items[0];
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? {
    ...notice, interest_snapshot: { ...notice.interest_snapshot, items: [legacy,
      { ...legacy, payment_type, interest_start: "2026-04-08" }] },
  } : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  expect(await screen.findByText(/Zinsbeginn:/)).toHaveTextContent("08.04.2026");
  expect(screen.getAllByText(/Zinsbeginn:/)).toHaveLength(1);
  expect(screen.queryByText(/02.01.2026/)).toBeNull();
});

it.each([
  ["2026-11-01T12:26:04.611054+00:00", "01.11.2026, 13:26 Uhr"],
  ["2026-07-01T12:26:04+00:00", "01.07.2026, 14:26 Uhr"],
])("formats the issued instant %s consistently in German time", async (issued_at, expected) => {
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? { ...notice, issued_at } : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  expect(await screen.findByText(`Ausgestellt am: ${expected}`)).toBeVisible();
  expect(screen.getByRole("row", { name: `Ausgestellt am ${expected}` })).toBeVisible();
  expect(screen.queryByText(issued_at)).toBeNull();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
it("posts owner scope without a plan or manual interest rate", async () => {
  show(); await ready();
  chooseOption(screen.getByLabelText("Empfängertyp *"), "owner");
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "property");
  chooseOption(screen.getByLabelText("Einheit *"), "unit");
  fireEvent.click(screen.getByRole("button", { name: "Kreis wählen" }));
  const button = screen.getByRole("button", { name: "Entwurf anlegen" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.submit(button.closest("form")!);
  await screen.findByText("Verzugszinsen");
  expect(api.post).toHaveBeenCalledWith("/api/dunning/owner", expect.objectContaining({ unit_id: "unit", economic_plan_id: null, accounting_scope_id: "scope" }));
  expect(vi.mocked(api.post).mock.calls[0][1]).not.toHaveProperty("owner_profile_id");
  expect(vi.mocked(api.post).mock.calls[0][1]).not.toHaveProperty("base_interest_rate");
});

it("preserves input on POST error and synchronously locks duplicate submissions", async () => {
  const post = deferred<unknown>(); vi.mocked(api.post).mockReturnValue(post.promise);
  show(); await ready();
  const input = screen.getByLabelText("Mahngebühr (abweichend)"); fireEvent.change(input, { target: { value: "4" } });
  act(() => { fireEvent.submit(input.closest("form")!); fireEvent.submit(input.closest("form")!); });
  expect(api.post).toHaveBeenCalledTimes(1); expect(input).toBeDisabled();
  await act(async () => post.reject(new Error("POST offline")));
  expect(await screen.findByText(/POST offline/)).toBeVisible(); expect(input).toHaveValue("4"); expect(input).toBeEnabled();
});
it.each(["READ_ONLY", "UNKNOWN"])("%s cannot create even with a creation URL", async role => {
  auth.role = role; show(); await screen.findByText("Keine Mahnungen vorhanden.");
  expect(screen.queryByLabelText("Basiszinssatz (%)")).toBeNull();
  expect(screen.queryByRole("button", { name: "+ Neue Mahnung" })).toBeNull(); expect(api.post).not.toHaveBeenCalled();
});
const withoutInterest = { ...notice, interest_amount: "0.00", interest_snapshot: null, total_amount: "700.00" };
it("says why an issued notice without a stored calculation shows no interest figure, and keeps the PDF action", async () => {
  showNotice(withoutInterest);
  const row = (await screen.findByText("Verzugszinsen")).closest("tr")!;
  expect(within(row).getByText("nicht berechnet")).toBeVisible();
  expect(screen.getAllByText("0,00 €")).toHaveLength(1); // the fee only: "0,00 €" never stands for interest that was not calculated
  expect(screen.getByText(/Für diese Mahnung wurden keine Verzugszinsen berechnet\./)).toHaveTextContent(
    "Sie werden nur berechnet, wenn „Verzugszinsen automatisch berechnen“ unter „Mahneinstellungen“ beim Anlegen des Entwurfs eingeschaltet ist; " +
    "eine später eingeschaltete Einstellung ändert eine bestehende Mahnung nicht. Eine ausgestellte Mahnung ist unveränderbar.");
  expect(within(screen.getByText("Gesamtsumme").closest("tr")!).getByText("700,00 €")).toBeVisible();
  expect(screen.queryByText("Eingefrorene Zinsberechnung")).toBeNull();
  expect(screen.getByRole("button", { name: "PDF herunterladen" })).toBeVisible();
});
it("tells the manager of a draft without interest to make the draft anew", async () => {
  showNotice({ ...withoutInterest, status: "draft" });
  expect(await screen.findByText(/Für diese Mahnung wurden keine Verzugszinsen berechnet\./)).toHaveTextContent(
    "Sollen Verzugszinsen enthalten sein, löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.");
  expect(screen.queryByText(/Eine ausgestellte Mahnung ist unveränderbar/)).toBeNull();
});
it("shows a calculated interest of 0,00 € as a figure without the explanation", async () => {
  const { items: [item] } = notice.interest_snapshot;
  showNotice({ ...notice, interest_amount: "0.00", total_amount: "700.00",
    interest_snapshot: { ...notice.interest_snapshot, items: [{ ...item, days: 1, interest: "0.00" }] } });
  const row = (await screen.findByText("Verzugszinsen")).closest("tr")!;
  expect(within(row).getByText("0,00 €")).toBeVisible();
  expect(screen.queryByText("nicht berechnet")).toBeNull();
  expect(screen.queryByText(/keine Verzugszinsen berechnet/)).toBeNull();
});

it("ignores stale settings from another organization", async () => {
  const old = deferred<typeof defaults>(); settings = () => old.promise;
  const page = show(); await ready();
  const next = deferred<typeof defaults>(); settings = () => next.promise;
  auth.organization_id = "other-org";
  page.rerender(<MemoryRouter><Routes><Route path="/mahnungen" element={<DunningNoticesPage />} /></Routes></MemoryRouter>);
  await act(async () => old.resolve({ ...defaults, fee_level_2: "99.00" }));
  expect(screen.queryByLabelText("Mahngebühr Stufe 2 (EUR)")).toBeNull();
  await act(async () => next.resolve({ ...defaults, fee_level_2: "3.00" }));
  expect(screen.getByLabelText("Mahngebühr Stufe 2 (EUR)")).toHaveValue("3,00");
});
it("does not fetch current settings or offer PDF for a frozen draft", async () => {
  vi.mocked(api.get).mockImplementation(async url => url === "/api/dunning/notice" ? { ...notice, status: "draft", interest_amount: "8.6300", total_amount: "708.6300" } : []);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /></Routes></MemoryRouter>);
  await screen.findAllByText("8,63 €"); expect(screen.getByText("708,63 €")).toBeVisible();
  expect(screen.queryByRole("button", { name: "PDF herunterladen" })).toBeNull();
  expect(api.get).not.toHaveBeenCalledWith("/api/dunning/settings");
});

it("names the resolution of the owners in the fee line of an owner notice, and plain Mahngebühr without one", async () => {
  showNotice({ ...notice, unit_id: "unit", addressee: "Ada Test", fee_amount: "5.00", total_amount: "713.63", fee_resolved_on: "2026-03-12" });
  const row = (await screen.findByText("Mahngebühr (Beschluss vom 12.03.2026)")).closest("tr")!;
  expect(within(row).getByText("5,00 €")).toBeVisible();
  cleanup();
  showNotice({ ...notice, unit_id: "unit", addressee: "Ada Test", fee_resolved_on: null });
  const plain = (await screen.findByText("Mahngebühr")).closest("tr")!;
  expect(within(plain).getByText("0,00 €")).toBeVisible();
  expect(screen.queryByText(/Beschluss vom/)).toBeNull();
});

it("says in the settings that the organization fees apply to tenants only and where owners' fees are held", async () => {
  show(); await ready();
  const note = await screen.findByText(/Die Mahngebühren gelten nur für Mieter/);
  expect(note).toHaveTextContent("die die Eigentümer der WEG beschlossen haben und die am Objekt hinterlegt ist, sonst keine Gebühr");
});

it("allows a reader to inspect a draft's amounts without issuance or deletion controls", async () => {
  auth.role = "READ_ONLY";
  showNotice({ ...withoutInterest, status: "draft" });
  expect(await screen.findByText("Hauptforderung (Rückstand)")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Mahnung ausgeben" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Entwurf (verwerfen|löschen)/ })).toBeNull();
});

const UNREACHABLE = "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.";
const routed = (path: string) => render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/mahnungen" element={<DunningNoticesPage />} /><Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} /><Route path="/offene-posten" element={<OpenItemsPage />} /></Routes></MemoryRouter>);

it("keeps the way back and the title when the notice cannot be loaded", async () => {
  vi.restoreAllMocks();
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  routed("/mahnungen/notice");
  expect(await screen.findByRole("alert")).toHaveTextContent(UNREACHABLE);
  expect(screen.getByRole("heading", { level: 1, name: "Mahnung" })).toBeVisible();
  expect(screen.getByRole("link", { name: "← Alle Mahnungen" })).toHaveAttribute("href", "/mahnungen");
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
  vi.unstubAllGlobals();
});

it.each(["/mahnungen", "/offene-posten"])("names an unreachable server in German on %s", async path => {
  vi.restoreAllMocks();
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  routed(path);
  expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent(UNREACHABLE);
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  vi.unstubAllGlobals();
});
