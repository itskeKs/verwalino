import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as endpoints from "../api/endpoints";
import { api, ApiError } from "../api/client";
import type { AnlageVSummary, ManagementType, Property, PropertyYearReport } from "../api/types";
import { ReportsPage } from "./ReportsPage";
import { AuthCtx } from "../auth/useAuth";

const property = (id: string, name: string, management_type: ManagementType = "MIET"): Property => ({ id, name, street: "", zip_code: "", city: "", management_type, fiscal_year_start_month: 1, mea_denominator: null, mea_scale_status: "CONFIRMED" });
const report: PropertyYearReport = {
  property_id: "p1", property_name: "Sonnenhof", year: 2026,
  period_start: "2026-01-01", period_end: "2026-12-31", accounting_scope_id: null,
  income_date_basis: "value_date", expense_date_basis: "invoice_date",
  income: [{ payment_type: "KALTMIETE", amount: "700.00" }, { payment_type: "NK_VORAUSZAHLUNG", amount: "150.00" }, { payment_type: "HK_VORAUSZAHLUNG", amount: "-50.00" }],
  expenses: [{ category_id: "secret-category-id", category_code: "WASSER", category_name: "Wasser", tenant_apportionability: "UMLAGEFAEHIG", amount: "100.00" }, { category_id: "other-id", category_code: "REPARATUR", category_name: "Reparatur", tenant_apportionability: "TEILWEISE_PRUEFEN", amount: "25.00" }],
  income_total: "800.00", expense_total: "125.00", balance: "675.00",
  footnote: "Serverhinweis: keine vollständige Steuererklärung und keine steuerliche Einordnung.",
};
function deferred<T>() { let resolve!: (value: T) => void; let reject!: (reason: unknown) => void; const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
const anlageV: AnlageVSummary = {
  property_id: "p1", property_name: "Sonnenhof", year: 2026, accounting_scope_id: null,
  lines: [{ key: "rent", label: "Mieteinnahmen für Wohnungen (ohne Umlagen)", section: "Einnahmen", amount: "1234.56", note: "[§/fachlich] Wohnraummiete und Zufluss prüfen." },
    { key: "water", label: "Wasserversorgung / Entwässerung", section: "Werbungskosten", amount: "100.03", note: "[§/fachlich] Abfluss prüfen." }],
  unmapped: [{ code: "UNKNOWN", label: "Unbekannte Kosten mit einem sehr langen deutschen Namen", section: "Werbungskosten", amount: "-0.01", note: "[§/fachlich] Keine eindeutige Zuordnung." }],
  reconciliation: [{ section: "Einnahmen", mapped_total: "1234.56", unmapped_total: "0.00", report_total: "1234.56", difference: "0.00" },
    { section: "Werbungskosten", mapped_total: "100.03", unmapped_total: "-0.01", report_total: "100.02", difference: "0.00" }],
  footnote: "Zuordnungshilfe, keine Steuerberatung. Zeilennummern je Formularjahr prüfen.",
};
let click: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  vi.spyOn(endpoints, "listProperties").mockResolvedValue([property("p1", "Sonnenhof"), property("p2", "Parkhof")]);
  vi.spyOn(endpoints, "getPropertyYearReport").mockResolvedValue(report);
  vi.spyOn(endpoints, "getPropertyYearReportCsv").mockResolvedValue(new Blob(["server CSV"], { type: "text/csv" }));
  vi.spyOn(endpoints, "getAnlageVSummary").mockResolvedValue(anlageV);
  vi.spyOn(endpoints, "getAnlageVSummaryCsv").mockResolvedValue(new Blob(["Anlage V CSV"], { type: "text/csv" }));
  vi.spyOn(api, "get").mockResolvedValue({ items: [{ id: "scope1", property_id: "p1", label: "Sonnenhof Jahreskreis", scope_type: "MIET", valid_from: "2026-01-01", valid_to: "2026-12-31" }], next_cursor: null });
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:report"), revokeObjectURL: vi.fn() }));
  click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function choose() {
  const user = userEvent.setup();
  await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
  chooseOption(screen.getByRole("combobox", { name: "Objekt *" }), "p1");
  fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2026" } });
  await screen.findByRole("option", { hidden: true, name: /Sonnenhof Jahreskreis/ });
  return user;
}
async function load() { const user = await choose(); await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" })); await screen.findByRole("table", { name: "Einnahmen" }); return user; }
// The region is there while its summary still loads; the reconciliation table only comes with the summary.
async function anlageVPanel() {
  const panel = await screen.findByRole("region", { name: "Anlage V" });
  await within(panel).findByRole("table", { name: "Abgleich mit der Jahresübersicht" });
  return panel;
}

describe("Objekt-Jahresübersicht", () => {
  it("starts with the current year and lists the expenses without their category codes", async () => {
    render(<ReportsPage />);
    expect(screen.getByLabelText("Jahr *")).toHaveValue(new Date().getFullYear());
    await load();
    const expenses = screen.getByRole("table", { name: "Ausgaben" });
    expect(within(expenses).getAllByRole("columnheader").map(cell => cell.textContent)).toEqual(["Kategorie", "Umlagefähigkeit", "Betrag (EUR)"]);
    expect(within(expenses).queryByText("REPARATUR")).toBeNull();
  });
  it("says that the server cannot be reached, never the browser's own words, for a lost report", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    vi.mocked(endpoints.getPropertyYearReport).mockImplementationOnce(() => api.post("/api/reports/property-year", {}));
    render(<ReportsPage />);
    const user = await choose();
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
  });
  it("lets the name of a property break in the heading of the overview", async () => {
    const name = "OBJEKT" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ".repeat(3);
    vi.spyOn(endpoints, "getPropertyYearReport").mockResolvedValue({ ...report, property_name: name });
    render(<ReportsPage />);
    await load();
    const heading = await screen.findByRole("heading", { level: 2, name: `${name} · 2026` });
    expect(heading.querySelector(".breakable-token")).toHaveTextContent(name);
  });
  it("keeps the property label and field in a caption stack", async () => {
    render(<ReportsPage />);
    await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
    const field = screen.getByRole("combobox", { name: "Objekt *" }) as HTMLButtonElement;
    const row = field.closest(".ui-select")?.parentElement;
    expect(row).toHaveClass("select-caption-stack");
    expect(screen.getByLabelText("Jahr *").parentElement).toHaveClass("select-caption-stack");
    expect(field.labels?.[0].parentElement).toBe(row);
  });
  it("names reserve payouts as pass-through and retains the server totals", async () => {
    vi.mocked(endpoints.getPropertyYearReport).mockResolvedValue({ ...report,
      income: [{ payment_type: "HAUSGELD_VORSCHUSS", amount: "24000.00" }, { payment_type: "RUECKLAGENENTNAHME", amount: "-8000.00" }],
      expenses: [{ ...report.expenses[1], category_code: "INSTANDSETZUNG", amount: "8000.00" }],
      income_total: "24000.00", expense_total: "8000.00", balance: "16000.00" });
    render(<ReportsPage />); await load();
    const overview = screen.getByRole("region", { name: "Jahresübersicht" });
    const payout = within(overview).getByRole("row", { name: "Rücklagenentnahme (durchlaufend) -8.000,00 €" });
    expect(payout).toBeVisible();
    expect(within(overview).queryByText(/Unbekannter Zahlungstyp/)).toBeNull();
    for (const amount of ["24.000,00 €", "8.000,00 €", "16.000,00 €"]) {
      expect(within(overview).getAllByText(amount).length).toBeGreaterThan(0);
    }
  });
  it("uses the server income total while keeping the deposit separate and naming tenant backpayments", async () => {
    vi.mocked(endpoints.getPropertyYearReport).mockResolvedValue({ ...report,
      income: [...report.income, { payment_type: "KAUTION", amount: "2250.00" }, { payment_type: "NACHZAHLUNG", amount: "75.00" }],
      income_total: "875.00", balance: "750.00" });
    vi.mocked(endpoints.getAnlageVSummary).mockResolvedValue({ ...anlageV,
      unmapped: [{ code: "KAUTION", label: "KAUTION", section: "Einnahmen", amount: "2250.00", note: "Durchlaufend, nicht in den Einnahmen enthalten." }],
      reconciliation: [{ section: "Einnahmen", mapped_total: "875.00", unmapped_total: "0.00", report_total: "875.00", difference: "0.00" }] });
    render(<ReportsPage />); await load();
    const overview = screen.getByRole("region", { name: "Jahresübersicht" });
    expect(within(overview).getByText("Kaution (durchlaufend)")).toBeVisible();
    expect(within(overview).getByText("Nachzahlung (Mieter)")).toBeVisible();
    expect(within(overview).getAllByText("2.250,00 €").length).toBeGreaterThan(0);
    expect(within(overview).getAllByText("875,00 €").length).toBeGreaterThan(0);
    const panel = await anlageVPanel();
    expect(within(panel).getByText("2.250,00 €")).toBeVisible();
    expect(within(panel).getByRole("table", { name: "Abgleich mit der Jahresübersicht" })).toHaveTextContent("875,00 €0,00 €875,00 €0,00 €");
  });
  it("shows Anlage V lines, unassigned amounts and server reconciliation with German euro formatting", async () => {
    render(<ReportsPage />); await load();
    const panel = await anlageVPanel();
    expect(within(panel).getByText("Mieteinnahmen für Wohnungen (ohne Umlagen)")).toBeVisible();
    expect(within(panel).getAllByText("1.234,56 €").length).toBeGreaterThan(0);
    expect(within(panel).getAllByText("-0,01 €").length).toBeGreaterThan(0);
    expect(within(panel).getByText(anlageV.unmapped[0].label)).toBeVisible();
    expect(within(panel).getByText("Zuordnungshilfe, keine Steuerberatung")).toBeVisible();
    expect(within(panel).getByRole("table", { name: "Abgleich mit der Jahresübersicht" })).toBeVisible();
    expect(endpoints.getAnlageVSummary).toHaveBeenCalledWith({ property_id: "p1", year: 2026 });
  });
  it("shows the Anlage V panel for a rental and a mixed property", async () => {
    for (const type of ["MIET", "MISCH"] as const) {
      vi.mocked(endpoints.listProperties).mockResolvedValue([property("p1", "Sonnenhof", type), property("p2", "Parkhof")]);
      render(<ReportsPage />); await load();
      expect(await screen.findByRole("region", { name: "Anlage V" })).toBeVisible();
      expect(endpoints.getAnlageVSummary).toHaveBeenLastCalledWith({ property_id: "p1", year: 2026 });
      cleanup();
    }
  });
  it("shows the year overview of a WEG property without the Anlage V panel and without asking for it", async () => {
    vi.mocked(endpoints.listProperties).mockResolvedValue([property("p1", "Sonnenhof", "WEG"), property("p2", "Parkhof")]);
    vi.mocked(endpoints.getPropertyYearReport).mockResolvedValue({ ...report,
      income: [{ payment_type: "HAUSGELD_VORSCHUSS", amount: "24000.00" }],
      expenses: [{ ...report.expenses[1], category_code: "INSTANDSETZUNG", amount: "8000.00" }],
      income_total: "24000.00", expense_total: "8000.00", balance: "16000.00" });
    render(<ReportsPage />); await load();
    const overview = screen.getByRole("region", { name: "Jahresübersicht" });
    expect(within(screen.getByRole("table", { name: "Einnahmen" })).getByText("24.000,00 €")).toBeVisible();
    expect(within(screen.getByRole("table", { name: "Ausgaben" })).getByText("8.000,00 €")).toBeVisible();
    expect(within(overview).getByRole("button", { name: "CSV herunterladen" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Anlage V" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Anlage V als CSV herunterladen" })).toBeNull();
    expect(endpoints.getAnlageVSummary).not.toHaveBeenCalled();
  });
  it("downloads the separate Anlage V CSV with the displayed scope", async () => {
    render(<ReportsPage />); const user = await choose();
    chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    const link = await screen.findByRole("link", { name: "Anlage V als CSV herunterladen" });
    expect(link).toHaveAttribute("href", "/api/reports/property-year/anlage-v.csv?property_id=p1&year=2026&accounting_scope_id=scope1");
    expect(endpoints.getAnlageVSummary).toHaveBeenCalledWith({ property_id: "p1", year: 2026, accounting_scope_id: "scope1" });
    await user.click(link);
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(endpoints.getAnlageVSummaryCsv).toHaveBeenCalledWith({ property_id: "p1", year: 2026, accounting_scope_id: "scope1" });
    expect((click.mock.instances[0] as HTMLAnchorElement).download).toBe("anlage-v-2026.csv");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:report");
  });
  it("keeps the overview when Anlage V fails and retries without changing the selection", async () => {
    vi.mocked(endpoints.getAnlageVSummary).mockRejectedValueOnce(new Error("Zuordnung nicht erreichbar"));
    render(<ReportsPage />); const user = await load();
    expect(await screen.findByRole("alert")).toHaveTextContent("Zuordnung nicht erreichbar");
    expect(screen.getByRole("table", { name: "Einnahmen" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Erneut laden" }));
    expect(await screen.findByRole("link", { name: "Anlage V als CSV herunterladen" })).toBeVisible();
  });
  it("clears a pending Anlage V response and its download when the year changes", async () => {
    const pending = deferred<AnlageVSummary>();
    vi.mocked(endpoints.getAnlageVSummary).mockReturnValueOnce(pending.promise);
    render(<ReportsPage />); await load();
    expect(await screen.findByRole("status")).toHaveTextContent("Wird geladen");
    fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2027" } });
    await act(async () => pending.resolve(anlageV));
    expect(screen.queryByRole("region", { name: "Anlage V" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Anlage V als CSV herunterladen" })).toBeNull();
  });
  it("shows empty-year and unassigned empty states without claiming a completed tax return", async () => {
    vi.mocked(endpoints.getAnlageVSummary).mockResolvedValue({ ...anlageV, lines: anlageV.lines.map(row => ({ ...row, amount: "0.00" })), unmapped: [],
      reconciliation: anlageV.reconciliation.map(row => ({ ...row, mapped_total: "0.00", unmapped_total: "0.00", report_total: "0.00", difference: "0.00" })) });
    render(<ReportsPage />); await load();
    expect(await screen.findByText("Keine Beträge im Zeitraum vorhanden.")).toBeVisible();
    expect(screen.getByText("Keine nicht zugeordneten Beträge vorhanden.")).toBeVisible();
  });
  it.each(["property", "year", "scope", "unmount"])("discards a late Anlage V download after %s", async kind => {
    const pending = deferred<Blob>(); vi.mocked(endpoints.getAnlageVSummaryCsv).mockReturnValueOnce(pending.promise);
    const view = render(<ReportsPage />); await load();
    const link = await screen.findByRole("link", { name: "Anlage V als CSV herunterladen" });
    act(() => { fireEvent.click(link); fireEvent.click(link); });
    expect(endpoints.getAnlageVSummaryCsv).toHaveBeenCalledTimes(1);
    if (kind === "unmount") view.unmount();
    if (kind === "property") chooseOption(screen.getByLabelText("Objekt *"), "p2");
    if (kind === "year") fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2027" } });
    if (kind === "scope") chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    await act(async () => pending.resolve(new Blob(["CSV"])));
    expect(click).not.toHaveBeenCalled(); expect(URL.createObjectURL).not.toHaveBeenCalled();
  });
  it("keeps Anlage V visible after export denial and permits retry", async () => {
    vi.mocked(endpoints.getAnlageVSummaryCsv).mockRejectedValueOnce(new ApiError(404, "Export nicht zugänglich"));
    render(<ReportsPage />); const user = await load();
    const link = await screen.findByRole("link", { name: "Anlage V als CSV herunterladen" });
    await user.click(link);
    expect(await screen.findByRole("alert")).toHaveTextContent("Export nicht zugänglich");
    expect(screen.getByRole("table", { name: "Anlage V Einnahmen" })).toBeVisible();
    await user.click(link); await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  });
  it("does not fetch reports initially or on selection; renders exact income, expenses, totals, bases and server footnote", async () => {
    render(<ReportsPage />);
    const user = await choose();
    expect(endpoints.getPropertyYearReport).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "CSV herunterladen" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    const income = await screen.findByRole("table", { name: "Einnahmen" });
    expect(within(income).getByText("Kaltmiete")).toBeVisible();
    for (const amount of ["700,00 €", "150,00 €", "-50,00 €"]) expect(within(income).getByText(amount)).toBeVisible();
    const expenses = screen.getByRole("table", { name: "Ausgaben" });
    expect(within(expenses).getByText("Wasser")).toBeVisible();
    expect(within(expenses).getByText("100,00 €")).toBeVisible();
    expect(within(expenses).getByText("25,00 €")).toBeVisible();
    expect(within(expenses).getByText("Teilweise umlagefähig")).toBeVisible();
    expect(screen.queryByText("secret-category-id")).toBeNull();
    for (const amount of ["800,00 €", "125,00 €", "675,00 €"]) expect(screen.getByText(amount)).toBeVisible();
    expect(screen.getByText(/Wertstellungsdatum/)).toBeVisible();
    expect(screen.getByText(/Rechnungsdatum/)).toBeVisible();
    expect(screen.getByText(report.footnote)).toBeVisible();
    expect(endpoints.getPropertyYearReport).toHaveBeenCalledWith({ property_id: "p1", year: 2026 });
  });
  it("names tenant backpayments and labels unknown historical payment types without codes", async () => {
    vi.mocked(endpoints.getPropertyYearReport).mockResolvedValue({ ...report,
      income: [{ payment_type: "NACHZAHLUNG", amount: "10.00" },
        { payment_type: "ALT_ERSTATTUNG", amount: "-2.00" }],
    });
    render(<ReportsPage />); await load();
    const income = screen.getByRole("table", { name: "Einnahmen" });
    expect(within(income).getByText("Nachzahlung (Mieter)")).toBeVisible();
    expect(within(income).getByText("Unbekannter Zahlungstyp")).toBeVisible();
  });
  it("preserves large amounts, signed cents and server totals without client arithmetic", async () => {
    vi.mocked(endpoints.getPropertyYearReport).mockResolvedValue({ ...report, income: [{ payment_type: "KAUTION", amount: "123456789012345678901234.91" }], expenses: [], income_total: "123456789012345678901234.91", expense_total: "0.01", balance: "-0.09" });
    render(<ReportsPage />); await load();
    expect(screen.getAllByText("123.456.789.012.345.678.901.234,91 €")).toHaveLength(2);
    expect(screen.getByText("-0,09 €")).toBeVisible();
    expect(screen.getByText("0,01 €")).toBeVisible();
  });
  it.each(["", "0", "10000", "2026.5", "-1"])("rejects invalid year %s without a request", async year => {
    render(<ReportsPage />); const user = await choose();
    fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: year } });
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(endpoints.getPropertyYearReport).not.toHaveBeenCalled();
  });
  it.each([1, 9999])("accepts year %s without a current/future rule", async year => {
    render(<ReportsPage />); const user = await choose();
    fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: String(year) } });
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    await waitFor(() => expect(endpoints.getPropertyYearReport).toHaveBeenCalledWith({ property_id: "p1", year }));
  });
  it("allows READ_ONLY to read and leaves export authorization to the backend", async () => {
    vi.mocked(endpoints.getPropertyYearReportCsv).mockRejectedValueOnce(new ApiError(403, "Exportberechtigung fehlt"));
    render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "reader", organization_id: "org", role: "READ_ONLY" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><ReportsPage /></AuthCtx.Provider>);
    const user = await load();
    expect(screen.queryByRole("button", { name: /speichern|buchen|anlegen/i })).toBeNull();
    await user.click(screen.getByRole("button", { name: "CSV herunterladen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Exportberechtigung fehlt");
    expect(screen.getByRole("table", { name: "Einnahmen" })).toBeVisible(); expect(click).not.toHaveBeenCalled();
  });
  it("requires an object and never exposes raw UUID inputs or write actions", async () => {
    render(<ReportsPage />);
    await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
    fireEvent.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(endpoints.getPropertyYearReport).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox", { name: /UUID/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /speichern|buchen|anlegen/i })).toBeNull();
  });
  it("uses a property-bound READ scope and sends an explicit circle after 409", async () => {
    vi.mocked(endpoints.getPropertyYearReport).mockRejectedValueOnce(new ApiError(409, "Bitte wählen Sie einen Abrechnungskreis für dieses Objekt."));
    render(<ReportsPage />); const user = await choose();
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Bitte wählen Sie einen Abrechnungskreis für dieses Objekt.");
    expect(api.get).toHaveBeenCalledWith(expect.stringContaining("capability=read"), expect.anything());
    const scope = screen.getByRole("combobox", { name: "Abrechnungskreis" });
    chooseOption(scope, "scope1");
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    await screen.findByRole("table", { name: "Einnahmen" });
    expect(endpoints.getPropertyYearReport).toHaveBeenLastCalledWith({ property_id: "p1", year: 2026, accounting_scope_id: "scope1" });
    expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes("property_id=p1") && url.includes("capability=read"))).toBe(true);
  });
  it.each([403, 404, 409, 422, 0])("retains inputs after report error %s and permits retry", async status => {
    vi.mocked(endpoints.getPropertyYearReport).mockRejectedValueOnce(status ? new ApiError(status, `Fehler ${status}`) : new Error("Netzwerkfehler"));
    render(<ReportsPage />); const user = await choose(); await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(status ? `Fehler ${status}` : "Netzwerkfehler");
    expect(nativeSelect(screen.getByLabelText("Objekt *"))).toHaveValue("p1"); expect(screen.getByLabelText("Jahr *")).toHaveValue(2026);
    expect(screen.queryByRole("table")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(await screen.findByRole("table", { name: "Einnahmen" })).toBeVisible();
  });
  it.each(["property", "year", "scope"])("invalidates report and download on %s change until explicit recompute", async kind => {
    render(<ReportsPage />); await load();
    if (kind === "property") chooseOption(screen.getByLabelText("Objekt *"), "p2");
    if (kind === "year") fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2027" } });
    if (kind === "scope") chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("button", { name: "CSV herunterladen" })).toBeNull();
    expect(endpoints.getPropertyYearReport).toHaveBeenCalledTimes(1);
  });
  it.each(["property", "year", "scope"])("ignores a late report response after %s change", async kind => {
    const pending = deferred<PropertyYearReport>(); vi.mocked(endpoints.getPropertyYearReport).mockReturnValueOnce(pending.promise);
    render(<ReportsPage />); const user = await choose(); await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    if (kind === "property") chooseOption(screen.getByLabelText("Objekt *"), "p2");
    if (kind === "year") fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2027" } });
    if (kind === "scope") chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    await act(async () => pending.resolve(report));
    expect(screen.queryByRole("table")).toBeNull(); expect(screen.queryByRole("button", { name: "CSV herunterladen" })).toBeNull();
  });
  it("suppresses synchronous duplicate report submits and late responses after unmount", async () => {
    const pending = deferred<PropertyYearReport>(); vi.mocked(endpoints.getPropertyYearReport).mockReturnValueOnce(pending.promise);
    const view = render(<ReportsPage />); await choose();
    const button = screen.getByRole("button", { name: "Übersicht anzeigen" });
    act(() => { button.click(); button.click(); });
    expect(endpoints.getPropertyYearReport).toHaveBeenCalledTimes(1);
    view.unmount(); await act(async () => pending.resolve(report));
    expect(screen.queryByRole("table")).toBeNull();
  });
  it.each(["resolve", "reject"])("ignores an older report %s after a newer report succeeds", async outcome => {
    const old = deferred<PropertyYearReport>(); vi.mocked(endpoints.getPropertyYearReport).mockReturnValueOnce(old.promise).mockResolvedValueOnce({ ...report, year: 2027, balance: "123.45" });
    render(<ReportsPage />); const user = await choose(); await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2027" } });
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" })); await screen.findByText("123,45 €");
    await act(async () => { if (outcome === "resolve") old.resolve(report); else old.reject(new Error("Veralteter Fehler")); });
    expect(screen.getByText("123,45 €")).toBeVisible(); expect(screen.queryByRole("alert")).toBeNull();
  });
  it("preserves an explicit READ circle through failed report retry and uses it for CSV", async () => {
    vi.mocked(endpoints.getPropertyYearReport).mockRejectedValueOnce(new ApiError(403, "Kreiszugriff verweigert"));
    render(<ReportsPage />); const user = await choose(); chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" })); await screen.findByRole("alert");
    expect(nativeSelect(screen.getByLabelText("Abrechnungskreis"))).toHaveValue("scope1");
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" })); await screen.findByRole("table", { name: "Einnahmen" });
    await user.click(screen.getByRole("button", { name: "CSV herunterladen" }));
    expect(endpoints.getPropertyYearReportCsv).toHaveBeenCalledWith({ property_id: "p1", year: 2026, accounting_scope_id: "scope1" });
  });
  it("clears a selected circle when changing property", async () => {
    render(<ReportsPage />); const user = await choose(); chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    chooseOption(screen.getByLabelText("Objekt *"), "p2");
    expect(nativeSelect(screen.getByLabelText("Abrechnungskreis"))).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "Übersicht anzeigen" }));
    expect(endpoints.getPropertyYearReport).toHaveBeenCalledWith({ property_id: "p2", year: 2026 });
  });
  it("retries lookup failures without sending any report query", async () => {
    vi.mocked(endpoints.listProperties).mockRejectedValueOnce(new Error("Objekte nicht erreichbar"));
    render(<ReportsPage />); const user = userEvent.setup();
    expect(await screen.findByRole("alert")).toHaveTextContent("Objekte nicht erreichbar");
    await user.click(screen.getByRole("button", { name: "Objekte erneut laden" })); await screen.findByRole("option", { hidden: true, name: "Sonnenhof" });
    expect(screen.queryByRole("alert")).toBeNull(); expect(endpoints.getPropertyYearReport).not.toHaveBeenCalled();
  });
  it("downloads server blob through a real anchor with a revoked object URL and exact report query", async () => {
    render(<ReportsPage />); const user = await load();
    await user.click(screen.getByRole("button", { name: "CSV herunterladen" }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(endpoints.getPropertyYearReportCsv).toHaveBeenCalledWith({ property_id: "p1", year: 2026 });
    expect(URL.createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    const anchor = click.mock.instances[0] as HTMLAnchorElement;
    expect(anchor.download).toBe("objekt-jahresuebersicht-2026.csv"); expect(anchor.href).toBe("blob:report");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:report");
  });
  it("revokes the blob URL and keeps the report when triggering the browser download fails", async () => {
    click.mockImplementationOnce(() => { throw new Error("Download konnte nicht gestartet werden"); });
    render(<ReportsPage />); const user = await load();
    await user.click(screen.getByRole("button", { name: "CSV herunterladen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Download konnte nicht gestartet werden");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:report");
    expect(document.querySelector("a[download]")).toBeNull();
    expect(screen.getByRole("table", { name: "Einnahmen" })).toBeVisible();
  });
  it.each([403, 404, 409, 0])("keeps the report ready after CSV error %s without a false success", async status => {
    vi.mocked(endpoints.getPropertyYearReportCsv).mockRejectedValueOnce(status ? new ApiError(status, `Exportfehler ${status}`) : new Error("Downloadnetzfehler"));
    render(<ReportsPage />); const user = await load(); await user.click(screen.getByRole("button", { name: "CSV herunterladen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(status ? `Exportfehler ${status}` : "Downloadnetzfehler");
    expect(screen.getByRole("table", { name: "Einnahmen" })).toBeVisible(); expect(click).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "CSV herunterladen" })); await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  });
  it.each(["property", "year", "scope", "unmount"])("does not start a late download after %s", async kind => {
    const pending = deferred<Blob>(); vi.mocked(endpoints.getPropertyYearReportCsv).mockReturnValueOnce(pending.promise);
    const view = render(<ReportsPage />); await load();
    const button = screen.getByRole("button", { name: "CSV herunterladen" });
    act(() => { button.click(); button.click(); });
    expect(endpoints.getPropertyYearReportCsv).toHaveBeenCalledTimes(1);
    if (kind === "unmount") view.unmount();
    if (kind === "property") chooseOption(screen.getByLabelText("Objekt *"), "p2");
    if (kind === "year") fireEvent.change(screen.getByLabelText("Jahr *"), { target: { value: "2027" } });
    if (kind === "scope") chooseOption(screen.getByLabelText("Abrechnungskreis"), "scope1");
    await act(async () => pending.resolve(new Blob(["CSV"])));
    expect(click).not.toHaveBeenCalled(); expect(URL.createObjectURL).not.toHaveBeenCalled();
  });
});
