import { APPORTIONABILITY_LABELS } from "../lib/costVocabulary";
import { chooseOption, nativeSelect } from "../test/select";
import { AuthCtx } from "../auth/useAuth";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { CostEntryDetailPage } from "./CostEntryDetailPage";
import * as api from "../api/endpoints";
import { ApiError } from "../api/client";
import type { CostEntry } from "../api/types";

const adminAuth = { loading: false, session: { user_id: "admin", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };

vi.mock("../api/endpoints", () => ({ getCostEntry: vi.fn(), updateCostEntry: vi.fn(), confirmCostEntry: vi.fn(), rejectCostEntry: vi.fn(), createCostEntryCorrection: vi.fn(), listCostCategories: vi.fn(), listProperties: vi.fn(), listInvoiceDocuments: vi.fn() }));
const entry: CostEntry = {
  id: "cost", organization_id: "org", property_id: "property", management_mandate_id: null,
  cost_category_id: "water", cost_category_plan_version: 1, vendor_id: null,
  invoice_date: "2026-12-15", service_period_from: "2026-01-01", service_period_to: "2026-12-31",
  gross_amount: "100.00", vat_amount: "0.00", vat_rate: "0", document_number: "Synthetic water",
  owner_distribution_key: "WOHNFLAECHE", tenant_distribution_key: "WOHNFLAECHE",
  tenant_apportionable: "UMLAGEFAEHIG", apportionable_tenant_amount: null,
  status: "needs_review", source: "MANUAL", confirmed_at: null, confirmed_by: null, superseded_by_id: null,
};
afterEach(cleanup);
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getCostEntry).mockResolvedValue(structuredClone(entry));
  vi.mocked(api.listCostCategories).mockResolvedValue([]);
  vi.mocked(api.listProperties).mockResolvedValue([]);
  vi.mocked(api.listInvoiceDocuments).mockResolvedValue([]);
  vi.mocked(api.updateCostEntry).mockResolvedValue({ ...entry, tenant_distribution_key: "VERBRAUCH" });
  vi.mocked(api.createCostEntryCorrection).mockResolvedValue({ ...entry, id: "new-cost" });
});
function show() {
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={["/kosten/cost"]}><Routes>
    <Route path="/kosten/:entryId" element={<CostEntryDetailPage />} />
  </Routes></MemoryRouter></AuthCtx.Provider>);
}
const expectedBody = {
  gross_amount: "100.00", vat_amount: "0.00", vat_rate: "0.00", invoice_date: "2026-12-15",
  service_period_from: "2026-01-01", service_period_to: "2026-12-31", cost_category_id: "water",
  vendor_id: null, document_number: "Synthetic water", owner_distribution_key: "WOHNFLAECHE",
  tenant_distribution_key: "VERBRAUCH", tenant_apportionable: "UMLAGEFAEHIG", apportionable_tenant_amount: null,
};
it("shows the German label of the saved category default", async () => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, tenant_apportionable: "GEMISCHT_PRUEFEN" });
  show();
  expect(await screen.findByRole("cell", { name: "Gemischt prüfen" })).toBeVisible();
});
it("aligns the gross amount of the details with the other values of the list, not to the end of the row", async () => {
  show();
  const value = (await screen.findByRole("rowheader", { name: "Bruttobetrag" })).nextElementSibling!;
  expect(value).toHaveTextContent("100,00");
  expect(value).not.toHaveClass("numeric");
  expect(screen.getByRole("link", { name: "← Alle Kostenpositionen" })).toHaveAttribute("href", "/kosten");
});
it.each(["edit", "correction"])("exposes exact native labels and canonical preselection in %s", async mode => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status: mode === "edit" ? "needs_review" : "confirmed", tenant_distribution_key: "VERBRAUCH" });
  show(); fireEvent.click(await screen.findByRole("button", { name: mode === "edit" ? "Bearbeiten" : "Korrektur erstellen" }));
  expect(nativeSelect(screen.getByLabelText("Verteilerschlüssel Mieter", { exact: true }))).toHaveValue("CONSUMPTION");
  expect(nativeSelect(screen.getByLabelText("Verteilerschlüssel Eigentümer", { exact: true }))).toHaveValue("AREA");
  const select = nativeSelect(screen.getByLabelText("Umlagefähigkeit", { exact: true }));
  expect(select).toHaveValue("full");
  expect(Array.from(select.options, option => option.label)).toEqual(Object.values(APPORTIONABILITY_LABELS));
});
it.each(["edit", "correction"])("sends only canonical database vocabulary through %s", async mode => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status: mode === "edit" ? "needs_review" : "confirmed" });
  show(); fireEvent.click(await screen.findByRole("button", { name: mode === "edit" ? "Bearbeiten" : "Korrektur erstellen" }));
  chooseOption(screen.getByLabelText("Verteilerschlüssel Mieter", { exact: true }), "CONSUMPTION");
  chooseOption(screen.getByLabelText("Verteilerschlüssel Eigentümer", { exact: true }), "AREA");
  chooseOption(screen.getByLabelText("Umlagefähigkeit", { exact: true }), "full");
  const submit = screen.getByRole("button", { name: mode === "edit" ? /^Speichern$/ : /^Korrektur erstellen$/ });
  fireEvent.click(submit);
  const mutate = mode === "edit" ? api.updateCostEntry : api.createCostEntryCorrection;
  await waitFor(() => expect(mutate).toHaveBeenCalledWith("cost", expectedBody));
  if (mode === "correction") expect(api.updateCostEntry).not.toHaveBeenCalled();
});
const FORMS = [["edit", "needs_review", "Bearbeiten", /^Speichern$/], ["correction", "confirmed", "Korrektur erstellen", /^Korrektur erstellen$/]] as const;
it.each(FORMS)("opens the stored amounts of the %s form in German notation", async (_mode, status, open) => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status, gross_amount: "1250.50", vat_amount: "199.67", vat_rate: "19.00", apportionable_tenant_amount: "1000.00" });
  show(); fireEvent.click(await screen.findByRole("button", { name: open }));
  expect(screen.getByLabelText("Bruttobetrag")).toHaveValue("1.250,50");
  expect(screen.getByLabelText("USt-Betrag")).toHaveValue("199,67");
  expect(screen.getByLabelText("USt-Satz (%)")).toHaveValue("19,00");
  expect(screen.getByLabelText("Umlagefähiger Betrag (Mieter)")).toHaveValue("1.000,00");
});
it.each(FORMS)("opens an item without optional amounts with empty fields in the %s form and sends them as null", async (mode, status, open, submit) => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status, vat_amount: null, vat_rate: null });
  show(); fireEvent.click(await screen.findByRole("button", { name: open }));
  expect(screen.getByLabelText("USt-Betrag")).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: submit }));
  const mutate = mode === "edit" ? api.updateCostEntry : api.createCostEntryCorrection;
  await waitFor(() => expect(mutate).toHaveBeenCalledWith("cost", expect.objectContaining({ gross_amount: "100.00", vat_amount: null, vat_rate: null })));
});
it.each(FORMS)("sends the typed German amounts of the %s form as decimals", async (mode, status, open, submit) => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status });
  show(); fireEvent.click(await screen.findByRole("button", { name: open }));
  fireEvent.change(screen.getByLabelText("Bruttobetrag"), { target: { value: "1.250,50" } });
  fireEvent.change(screen.getByLabelText("USt-Betrag"), { target: { value: "199,67" } });
  fireEvent.change(screen.getByLabelText("USt-Satz (%)"), { target: { value: "19" } });
  fireEvent.change(screen.getByLabelText("Umlagefähiger Betrag (Mieter)"), { target: { value: "250,00" } });
  fireEvent.click(screen.getByRole("button", { name: submit }));
  const mutate = mode === "edit" ? api.updateCostEntry : api.createCostEntryCorrection;
  await waitFor(() => expect(mutate).toHaveBeenCalledWith("cost", expect.objectContaining({
    gross_amount: "1250.50", vat_amount: "199.67", vat_rate: "19.00", apportionable_tenant_amount: "250.00",
  })));
});
it.each(FORMS)("refuses an amount of the %s form that is no amount, names its field, keeps the text and sends nothing", async (_mode, status, open, submit) => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status });
  show(); fireEvent.click(await screen.findByRole("button", { name: open }));
  fireEvent.change(screen.getByLabelText("Bruttobetrag"), { target: { value: "238" } });
  fireEvent.change(screen.getByLabelText("USt-Betrag"), { target: { value: "23x" } });
  fireEvent.click(screen.getByRole("button", { name: submit }));
  expect(await screen.findByRole("alert")).toHaveTextContent("USt-Betrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(screen.getByLabelText("USt-Betrag")).toHaveValue("23x");
  expect(screen.getByLabelText("USt-Betrag")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("Bruttobetrag")).not.toHaveAttribute("aria-invalid", "true");
  expect(api.updateCostEntry).not.toHaveBeenCalled();
  expect(api.createCostEntryCorrection).not.toHaveBeenCalled();
});
it.each(FORMS)("refuses a thousands dot without the decimal comma in the %s form", async (_mode, status, open, submit) => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status });
  show(); fireEvent.click(await screen.findByRole("button", { name: open }));
  fireEvent.change(screen.getByLabelText("Bruttobetrag"), { target: { value: "1.250" } });
  fireEvent.click(screen.getByRole("button", { name: submit }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/^Bruttobetrag: Bitte eine Zahl wie 1\.234,56/);
  expect(api.updateCostEntry).not.toHaveBeenCalled();
  expect(api.createCostEntryCorrection).not.toHaveBeenCalled();
});
it("shows the details of the new version and closes the form after a correction", async () => {
  const original: CostEntry = { ...entry, status: "confirmed", gross_amount: "238.00" };
  const corrected: CostEntry = { ...original, id: "new-cost", gross_amount: "250.00", status: "needs_review" };
  vi.mocked(api.getCostEntry).mockImplementation(async id => structuredClone(id === "new-cost" ? corrected : original));
  vi.mocked(api.createCostEntryCorrection).mockResolvedValue(corrected);
  show(); fireEvent.click(await screen.findByRole("button", { name: "Korrektur erstellen" }));
  fireEvent.change(screen.getByLabelText("Bruttobetrag"), { target: { value: "250.00" } });
  fireEvent.click(screen.getByRole("button", { name: /^Korrektur erstellen$/ }));
  await waitFor(() => expect(api.createCostEntryCorrection).toHaveBeenCalledWith("cost", expect.objectContaining({ gross_amount: "250.00" })));
  expect(await screen.findByRole("heading", { name: "Details" })).toBeInTheDocument();
  expect(api.getCostEntry).toHaveBeenLastCalledWith("new-cost");
  expect(screen.getByText("250,00 €")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Korrekturversion erstellen" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Bruttobetrag")).not.toBeInTheDocument();
});
it("keeps the correction form open with the error when the correction is refused", async () => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status: "confirmed" });
  vi.mocked(api.createCostEntryCorrection).mockRejectedValue(new ApiError(409, "Synthetic refusal"));
  show(); fireEvent.click(await screen.findByRole("button", { name: "Korrektur erstellen" }));
  fireEvent.click(screen.getByRole("button", { name: /^Korrektur erstellen$/ }));
  expect(await screen.findByText("Synthetic refusal")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Korrekturversion erstellen" })).toBeInTheDocument();
  expect(api.getCostEntry).toHaveBeenCalledTimes(1);
});

// Issue #991: the version that counts is the last confirmed one of the correction chain.
const confirmed: CostEntry = { ...entry, id: "confirmed", status: "confirmed", gross_amount: "100.00", document_number: "R-100", superseded_by_id: "rejected", counted_entry_id: "confirmed" };
const rejected: CostEntry = { ...entry, id: "rejected", status: "rejected", gross_amount: "80.00", document_number: "R-80", counted_entry_id: "confirmed" };
function chain(...items: CostEntry[]) {
  vi.mocked(api.getCostEntry).mockImplementation(async id => structuredClone(items.find(item => item.id === id) ?? entry));
}
function showAt(id: string) {
  render(<AuthCtx.Provider value={adminAuth}><MemoryRouter initialEntries={[`/kosten/${id}`]}><Routes>
    <Route path="/kosten/:entryId" element={<CostEntryDetailPage />} />
  </Routes></MemoryRouter></AuthCtx.Provider>);
}
it("tells a rejected correction that the confirmed version counts and corrects from that version (#991)", async () => {
  chain(confirmed, rejected);
  vi.mocked(api.createCostEntryCorrection).mockResolvedValue({ ...entry, id: "new-cost" });
  showAt("rejected");
  expect(await screen.findByText(/Diese Korrektur wurde verworfen und wird nicht gezählt\./)).toBeInTheDocument();
  expect(screen.getByText(/Gezählt wird die bestätigte Version über 100,00 €/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Zur bestätigten Version" })).toHaveAttribute("href", "/kosten/confirmed");
  expect(screen.queryByRole("button", { name: "Bestätigen" })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Neue Korrektur erstellen" }));
  expect(screen.getByText(/geht von der bestätigten Version über 100,00 € aus/)).toBeInTheDocument();
  // The form holds the confirmed content (100,00, R-100), not what was rejected (80,00, R-80).
  expect(screen.getByLabelText("Bruttobetrag")).toHaveValue("100,00");
  expect(screen.getByLabelText("Belegnummer")).toHaveValue("R-100");
  fireEvent.change(screen.getByLabelText("Bruttobetrag"), { target: { value: "90.00" } });
  fireEvent.click(screen.getByRole("button", { name: /^Korrektur erstellen$/ }));
  await waitFor(() => expect(api.createCostEntryCorrection).toHaveBeenCalledWith("rejected", expect.objectContaining({ gross_amount: "90.00", document_number: "R-100" })));
});
it("tells the confirmed item whose later correction is not confirmed that it still counts (#991)", async () => {
  chain(confirmed, rejected);
  showAt("confirmed");
  expect(await screen.findByText(/Diese Version gilt weiterhin und wird in Abrechnungen, Exporten und Berichten gezählt\./)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Korrekturversion" })).toHaveAttribute("href", "/kosten/rejected");
  expect(screen.queryByText(/wurde ersetzt durch/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Korrektur erstellen/ })).not.toBeInTheDocument();
});
// A confirmed item that a later correction replaced names the version that counts, never the raw forward pointer: that one
// stays on the first correction of the chain, which may be rejected (GoBD: a confirmed row is never rewritten).
const version = (id: string, status: CostEntry["status"], amount: string, next: string | null, counts: string | null): CostEntry =>
  ({ ...entry, id, status, gross_amount: amount, superseded_by_id: next, counted_entry_id: counts });
it.each([
  ["a → b confirmed: the page of a", "a", "b", "80,00 €", [version("a", "confirmed", "100.00", "b", "b"), version("b", "confirmed", "80.00", null, "b")]],
  ["a → b rejected → c confirmed: the page of a", "a", "c", "90,00 €", [version("a", "confirmed", "100.00", "b", "c"), version("b", "rejected", "80.00", "c", "c"), version("c", "confirmed", "90.00", null, "c")]],
  ["a → b confirmed → c confirmed: the page of a", "a", "c", "90,00 €", [version("a", "confirmed", "100.00", "b", "c"), version("b", "confirmed", "80.00", "c", "c"), version("c", "confirmed", "90.00", null, "c")]],
  ["a → b confirmed → c confirmed: the page of b", "b", "c", "90,00 €", [version("a", "confirmed", "100.00", "b", "c"), version("b", "confirmed", "80.00", "c", "c"), version("c", "confirmed", "90.00", null, "c")]],
  ["a → b rejected → c rejected → d confirmed: the page of a", "a", "d", "95,00 €", [version("a", "confirmed", "100.00", "b", "d"), version("b", "rejected", "80.00", "c", "d"), version("c", "rejected", "70.00", "d", "d"), version("d", "confirmed", "95.00", null, "d")]],
])("links a replaced confirmed item to the version that counts, %s (#991)", async (_shape, page, counts, amount, items) => {
  chain(...items);
  showAt(page);
  expect(await screen.findByText(new RegExp(`Diese Position wurde ersetzt\\. Gezählt wird die bestätigte Version über ${amount}`))).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Zur bestätigten Version" })).toHaveAttribute("href", `/kosten/${counts}`);
  expect(screen.queryByRole("link", { name: "Korrekturversion" })).not.toBeInTheDocument();
  expect(screen.queryByText(/wurde ersetzt durch/)).not.toBeInTheDocument();
  expect(screen.queryByText(/gilt weiterhin/)).not.toBeInTheDocument();
});
it("names the version that replaced a confirmed item without an amount when it cannot be read (#991)", async () => {
  vi.mocked(api.getCostEntry).mockImplementation(async id => {
    if (id === "c") throw new ApiError(404, "gone");
    return structuredClone(version("a", "confirmed", "100.00", "b", "c"));
  });
  showAt("a");
  expect(await screen.findByText(/Diese Position wurde ersetzt\. Gezählt wird die bestätigte Version:/)).toBeInTheDocument();
  expect(screen.queryByText(/über/)).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Zur bestätigten Version" })).toHaveAttribute("href", "/kosten/c");
});
it("says that an open correction does not count yet and what counts instead (#991)", async () => {
  const open: CostEntry = { ...rejected, status: "needs_review" };
  chain(confirmed, open);
  showAt("rejected");
  expect(await screen.findByText(/Diese Korrektur ist noch nicht bestätigt und wird nicht gezählt\./)).toBeInTheDocument();
  expect(await screen.findByText(/Gezählt wird die bestätigte Version über 100,00 €/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Bestätigen" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Neue Korrektur erstellen" })).not.toBeInTheDocument();
});
it("links the correction that followed a rejected one (#991)", async () => {
  chain({ ...confirmed, counted_entry_id: "newer" }, { ...rejected, superseded_by_id: "next", counted_entry_id: "newer" }, { ...entry, id: "newer", status: "confirmed", gross_amount: "130.00", counted_entry_id: "newer" });
  showAt("rejected");
  expect(await screen.findByText(/Gezählt wird die bestätigte Version über 130,00 €/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Korrektur" })).toHaveAttribute("href", "/kosten/next");
  expect(screen.queryByRole("button", { name: "Neue Korrektur erstellen" })).not.toBeInTheDocument();
});
it("says why a new cost needs the confirmation and offers it only while the cost is open (#637)", async () => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status: "needs_review", counted_entry_id: null });
  show();
  expect(await screen.findByRole("heading", { name: "Details" })).toBeInTheDocument();
  expect(screen.getByText(/Eine neue Kostenposition zählt erst, wenn Sie sie bestätigen: Abrechnungen, Berichte und der DATEV-Export berücksichtigen nur bestätigte Positionen/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Bestätigen" })).toBeVisible();
  cleanup();
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status: "confirmed", counted_entry_id: entry.id });
  show();
  expect(await screen.findByRole("heading", { name: "Details" })).toBeInTheDocument();
  expect(screen.queryByText(/zählt erst, wenn Sie sie bestätigen/)).not.toBeInTheDocument();
});
it("names no chain and offers no correction for an entry that was never confirmed (#991)", async () => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status: "rejected", counted_entry_id: null });
  show();
  expect(await screen.findByRole("heading", { name: "Details" })).toBeInTheDocument();
  expect(screen.queryByText(/gezählt/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Korrektur erstellen/ })).not.toBeInTheDocument();
});
it("names the counted version without an amount, and offers no correction from it, when it cannot be read (#991)", async () => {
  vi.mocked(api.getCostEntry).mockImplementation(async id => {
    if (id === "confirmed") throw new ApiError(404, "gone");
    return structuredClone(rejected);
  });
  showAt("rejected");
  expect(await screen.findByText(/Gezählt wird die bestätigte Version:/)).toBeInTheDocument();
  expect(screen.queryByText(/über/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Neue Korrektur erstellen" })).not.toBeInTheDocument();
});
it("shows what counts as soon as a correction is rejected on its page (#991)", async () => {
  const open: CostEntry = { ...rejected, status: "needs_review" };
  chain(confirmed, open);
  vi.mocked(api.rejectCostEntry).mockResolvedValue({ ...rejected });
  showAt("rejected");
  fireEvent.click(await screen.findByRole("button", { name: "Verwerfen" }));
  expect(await screen.findByText(/Diese Korrektur wurde verworfen und wird nicht gezählt\./)).toBeInTheDocument();
  expect(await screen.findByText(/Gezählt wird die bestätigte Version über 100,00 €/)).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Neue Korrektur erstellen" })).toBeInTheDocument();
});

it("keeps the way back and the title around a cost that cannot be loaded", async () => {
  vi.mocked(api.getCostEntry).mockRejectedValue(new ApiError(503, "Kostenposition derzeit nicht verfügbar."));
  show();
  expect(await screen.findByRole("button", { name: "Erneut laden" })).toBeVisible();
  expect(screen.getByRole("link", { name: "← Alle Kostenpositionen" })).toHaveAttribute("href", "/kosten");
  expect(screen.getByRole("heading", { level: 1, name: "Kostenposition" })).toBeVisible();
});
it("reports a refused confirmation as an alert directly under the buttons of the card", async () => {
  vi.mocked(api.confirmCostEntry).mockRejectedValue(new ApiError(409, "Bestätigung nicht möglich."));
  show();
  const confirm = await screen.findByRole("button", { name: "Bestätigen" });
  fireEvent.click(confirm);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Bestätigung nicht möglich.");
  expect(confirm.closest(".actions")!.nextElementSibling).toBe(alert);
});
it("offers a retry when the linked receipts cannot be loaded", async () => {
  vi.mocked(api.listInvoiceDocuments).mockRejectedValueOnce(new Error("Belege nicht verfügbar."));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("Belege nicht verfügbar.");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByText("Keine Belege vorhanden.")).toBeVisible();
});
it("keeps the loaded entry and shows the error as a notice when a later reload fails", async () => {
  vi.mocked(api.getCostEntry).mockImplementation(async id => {
    if (id === "c") throw new ApiError(503, "Kostenposition derzeit nicht verfügbar.");
    return structuredClone(version("a", "confirmed", "100.00", "b", "c"));
  });
  showAt("a");
  fireEvent.click(await screen.findByRole("link", { name: "Zur bestätigten Version" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Kostenposition derzeit nicht verfügbar.");
  expect(screen.getByRole("heading", { name: "Details" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeVisible();
});

/** The real endpoint over a lost request: what the browser says about it ("Failed to fetch") is no text for the user. */
async function lose(name: "getCostEntry" | "confirmCostEntry" | "updateCostEntry") {
  const actual = await vi.importActual<typeof api>("../api/endpoints");
  vi.mocked(api[name]).mockImplementation(actual[name] as never);
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
}
const UNREACHABLE = "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.";

it.each(["getCostEntry", "confirmCostEntry", "updateCostEntry"] as const)("says in German that the server could not be reached by %s", async name => {
  await lose(name);
  try {
    show();
    if (name === "confirmCostEntry") fireEvent.click(await screen.findByRole("button", { name: "Bestätigen" }));
    if (name === "updateCostEntry") {
      fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
      fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    }
    expect(await screen.findByText(UNREACHABLE, { exact: false })).toBeVisible();
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});

it.each([["needs_review", "Bearbeiten"], ["confirmed", "Korrektur erstellen"]] as const)("asks for the category without dashes and never names a property by its id (%s)", async (status, open) => {
  vi.mocked(api.getCostEntry).mockResolvedValue({ ...entry, status, property_id: "3c9a7f10-1111-4000-8000-000000000003" });
  show();
  expect(await screen.findByText("Objekt nicht verfügbar")).toBeVisible();
  expect(screen.queryByText("3c9a7f10")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: open }));
  expect(nativeSelect(screen.getByLabelText("Kategorie", { exact: false })).options[0].text).toBe("Kategorie wählen");
});
