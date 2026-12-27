import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import * as api from "../api/endpoints";
import { ANY_DECIMALS, quantityMessage } from "../lib/germanAmount";
import { SettlementDetailPage } from "./SettlementDetailPage";

vi.mock("../api/endpoints", async importOriginal => ({
  ...await importOriginal<typeof import("../api/endpoints")>(),
  getSettlement: vi.fn(), listProperties: vi.fn().mockResolvedValue([]), listLeases: vi.fn().mockResolvedValue([]),
  listUnits: vi.fn().mockResolvedValue([]), listTenantProfiles: vi.fn().mockResolvedValue([]), listPersons: vi.fn().mockResolvedValue([]),
  listCostCategories: vi.fn(), listCostEntries: vi.fn(), getConsumptionSuggestions: vi.fn(), getHeatingConsumption: vi.fn(),
  computeSettlement: vi.fn(), previewSettlement: vi.fn(), finalizeSettlement: vi.fn(),
}));
vi.mock("../components/FinancialCoverageReview", () => ({ FinancialCoverageReview: () => null }));
const run = { id: "run-1", property_id: "property", unit_id: "unit-1", status: "draft", run_type: "BK_MIETER",
  period_start: "2025-01-01", period_end: "2025-12-31", lines: [], extra_inputs: null };
const rows = [
  { unit_id: "unit-1", unit_label: "1", period_from: "2025-01-01", period_to: "2025-06-30", base_quantity: "50.00", consumption: "10.00", meter_id: "meter", reason: null },
  { unit_id: "unit-1", unit_label: "1", period_from: "2025-07-01", period_to: "2025-12-31", base_quantity: "50.00", consumption: "20.00", meter_id: "meter", reason: "Leerstand" },
];
const config = { cost_entry_id: "heat", kind: "HEATING", consumption_fraction: "0.65", base_key: "AREA", consumption_recorded: true,
  mandatory_seventy_percent: false, meter_type: "HEIZUNG", slices: [] };
function show(role = "OWNER_ADMIN") {
  return render(<ConfirmProvider><AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/abrechnungen/run-1"]}><Routes><Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider></ConfirmProvider>);
}
function change(label: string, value: string) {
  const field = screen.getByLabelText(label);
  if (field.matches('button[role="combobox"]')) chooseOption(field, value);
  else fireEvent.change(field, { target: { value } });
}
async function activate() {
  fireEvent.click(await screen.findByLabelText("Intern nach HeizkostenV abrechnen: Heizung"));
  change("Verbrauchsanteil (0,50–0,70)", "0,65"); change("Zählertyp", "HEIZUNG");
  await screen.findByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025");
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
}
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getSettlement).mockResolvedValue(run as never);
  vi.mocked(api.listCostCategories).mockResolvedValue([{ id: "cat", code: "HEIZUNG_ZENTRAL", label: "Heizung" }] as never);
  vi.mocked(api.listCostEntries).mockResolvedValue([{ id: "heat", cost_category_id: "cat", tenant_distribution_key: "EXTERNE_ABRECHNUNG" },
    { id: "water", cost_category_id: "water", tenant_distribution_key: "VERBRAUCH" }] as never);
  vi.mocked(api.getConsumptionSuggestions).mockResolvedValue([{ unit_id: "unit-1", unit_label: "1", consumption: "99", reason: null }] as never);
  vi.mocked(api.getHeatingConsumption).mockReset().mockResolvedValue(rows);
  vi.mocked(api.computeSettlement).mockResolvedValue(run as never);
  vi.mocked(api.previewSettlement).mockResolvedValue(run as never);
  vi.mocked(api.finalizeSettlement).mockResolvedValue({ ...run, status: "finalized" } as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
it("loads only after activation, preserves tenant/vacancy slices and sends only exact manual overrides independently of generic consumption", async () => {
  show(); await screen.findByRole("button", { name: "Berechnen" }); expect(api.getHeatingConsumption).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
  change("Heizung", "123.45");
  await activate();
  expect(api.getHeatingConsumption).toHaveBeenLastCalledWith("run-1", "heat", "HEIZUNG", "AREA");
  expect(screen.getByText("Leerstand")).toBeVisible();
  change("Heizverbrauch 1 01.01.2025–30.06.2025", "0");
  change("Grundmenge 1 01.07.2025–31.12.2025", "9007199254740993,01");
  expect(screen.queryByLabelText("Heizung")).toBeNull();
  change("Verbrauch (1)", "7,25");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", {
    external_amounts: [], manual_amounts: [], unit_metrics: [{ unit_id: "unit-1", consumption: "7.25", person_count: null }],
    heating_inputs: [{ ...config, slices: [
      { unit_id: "unit-1", period_from: rows[0].period_from, period_to: rows[0].period_to, consumption: "0" },
      { unit_id: "unit-1", period_from: rows[1].period_from, period_to: rows[1].period_to, base_quantity: "9007199254740993.01" },
    ] }],
  }));
});
it("blocks all actions while candidates load or fail, then retries", async () => {
  let reject!: (reason: Error) => void;
  vi.mocked(api.getHeatingConsumption).mockReturnValueOnce(new Promise((_, no) => { reject = no; }));
  show(); fireEvent.click(await screen.findByLabelText("Intern nach HeizkostenV abrechnen: Heizung"));
  change("Verbrauchsanteil (0,50–0,70)", "0.65"); change("Zählertyp", "HEIZUNG");
  for (const name of ["Berechnen", "Vorschau", "Finalisieren"]) expect(screen.getByRole("button", { name })).toBeDisabled();
  await act(async () => reject(new Error("Zähler nicht erreichbar")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Zähler nicht erreichbar");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
});
it("restores saved config and overrides on reload, and explicitly clears internal intent when disabled", async () => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...run, extra_inputs: { external_amounts: [], manual_amounts: [], unit_metrics: [],
    heating_inputs: [{ ...config, slices: [{ unit_id: "unit-1", period_from: rows[0].period_from, period_to: rows[0].period_to, consumption: "0" }] }] } } as never);
  const view = show(); expect(await screen.findByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025")).toHaveValue("0");
  view.unmount(); show(); expect(await screen.findByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025")).toHaveValue("0");
  fireEvent.click(screen.getByLabelText("Intern nach HeizkostenV abrechnen: Heizung"));
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [] })));
});
it("requires manual VOLUME bases for every slice and warns of 15% deduction without consumption fields", async () => {
  show(); await activate(); change("Grundkostenschlüssel", "VOLUME");
  // Each choice of the card hangs its padding, so its box starts where the text and the fields start.
  for (const name of ["Intern nach HeizkostenV abrechnen: Heizung", "Verbrauch erfasst", "§ 7 Sonderfall: zwingend 70 % Verbrauchsanteil"]) {
    expect(screen.getByLabelText(name).closest("label")).toHaveClass("choice-hang");
  }
  await waitFor(() => expect(api.getHeatingConsumption).toHaveBeenLastCalledWith("run-1", "heat", "HEIZUNG", "VOLUME"));
  expect(screen.getByRole("button", { name: "Berechnen" })).toBeDisabled();
  change("Grundmenge 1 01.01.2025–30.06.2025", "100,5"); change("Grundmenge 1 01.07.2025–31.12.2025", "101");
  fireEvent.click(screen.getByLabelText("Verbrauch erfasst"));
  expect(screen.getByText(/15 %.*Kürzung/)).toBeVisible(); expect(screen.queryByLabelText(/^Heizverbrauch/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau" }));
  await waitFor(() => expect(api.previewSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [expect.objectContaining({ consumption_recorded: false, base_key: "VOLUME", slices: [expect.objectContaining({ base_quantity: "100.5" }), expect.objectContaining({ base_quantity: "101" })] })] })));
});
it("ignores obsolete candidate responses after changing the meter selector", async () => {
  show(); await activate();
  let resolveOld!: (value: typeof rows) => void;
  vi.mocked(api.getHeatingConsumption).mockReturnValueOnce(new Promise(yes => { resolveOld = yes; })).mockResolvedValueOnce(rows.map(row => ({ ...row, consumption: "42" })));
  change("Zählertyp", "OLD");
  await waitFor(() => expect(api.getHeatingConsumption).toHaveBeenLastCalledWith("run-1", "heat", "OLD", "AREA"));
  change("Zählertyp", "NEW");
  await waitFor(() => expect(screen.getByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025")).toHaveValue("42"));
  await act(async () => resolveOld(rows.map(row => ({ ...row, consumption: "999" }))));
  expect(screen.getByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025")).toHaveValue("42");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [expect.objectContaining({ meter_type: "NEW", slices: [] })] })));
});
it("validates the fraction and special70 explicitly and sends current intent to finalization", async () => {
  show(); await activate();
  for (const fraction of ["0.49", "0.701", "NaN", "0.6e0", ""]) {
    change("Verbrauchsanteil (0,50–0,70)", fraction);
    expect(screen.getByRole("button", { name: "Berechnen" })).toBeDisabled();
  }
  change("Verbrauchsanteil (0,50–0,70)", "0,65");
  fireEvent.click(screen.getByLabelText("§ 7 Sonderfall: zwingend 70 % Verbrauchsanteil"));
  expect(screen.getByRole("button", { name: "Finalisieren" })).toBeDisabled();
  change("Verbrauchsanteil (0,50–0,70)", "0,70");

  fireEvent.click(screen.getByRole("button", { name: "Finalisieren" }));
  await confirmInApp("Finalisieren");
  await waitFor(() => expect(api.finalizeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [{ ...config, consumption_fraction: "0.70", mandatory_seventy_percent: true }] })));
});
it("keeps heating overrides and intent after failed compute and offers retry", async () => {
  show(); await activate(); change("Heizverbrauch 1 01.01.2025–30.06.2025", "0");
  vi.mocked(api.computeSettlement).mockRejectedValueOnce(new Error("Heizprüfung fehlgeschlagen"));
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Heizprüfung fehlgeschlagen");
  expect(screen.getByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025")).toHaveValue("0");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledTimes(2));
  expect(vi.mocked(api.computeSettlement).mock.calls[0][1]).toEqual(vi.mocked(api.computeSettlement).mock.calls[1][1]);
});
it("keeps heating and hot-water configuration independent per cost entry", async () => {
  vi.mocked(api.listCostCategories).mockResolvedValue([{ id: "cat", code: "HEIZUNG_ZENTRAL", label: "Heizung" }, { id: "warm", code: "WARMWASSER_ZENTRAL", label: "Warmwasser" }] as never);
  vi.mocked(api.listCostEntries).mockResolvedValue([{ id: "heat", cost_category_id: "cat", tenant_distribution_key: "EXTERNE_ABRECHNUNG" }, { id: "hot", cost_category_id: "warm", tenant_distribution_key: "EXTERNE_ABRECHNUNG" }] as never);
  show(); await activate();
  fireEvent.click(screen.getByLabelText("Intern nach HeizkostenV abrechnen: Warmwasser"));
  const warm = screen.getByRole("group", { name: "Warmwasser" });
  fireEvent.change(warm.querySelector('input[inputmode="decimal"]')!, { target: { value: "0,50" } });
  fireEvent.change(warm.querySelector('input[role="combobox"]')!, { target: { value: "WARMWASSER" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ unit_metrics: [], external_amounts: [], heating_inputs: [config, { ...config, cost_entry_id: "hot", kind: "HOT_WATER", consumption_fraction: "0.50", meter_type: "WARMWASSER" }] })));
});
it("restores saved external, manual and generic overrides as well as internal intent", async () => {
  const saved = { external_amounts: [{ cost_entry_id: "external", unit_id: "unit-1", tenant_amount: "12.34" }], manual_amounts: [{ cost_entry_id: "manual", unit_id: "unit-1", amount: "5.67" }], unit_metrics: [{ unit_id: "unit-1", consumption: "0", person_count: 2 }], heating_inputs: [config] };
  vi.mocked(api.getSettlement).mockResolvedValue({ ...run, extra_inputs: saved } as never);
  vi.mocked(api.listCostEntries).mockResolvedValue([{ id: "heat", cost_category_id: "cat", tenant_distribution_key: "EXTERNE_ABRECHNUNG" }, { id: "external", document_number: "Externer Beleg", tenant_distribution_key: "EXTERNE_ABRECHNUNG" }, { id: "manual", document_number: "Manueller Beleg", tenant_distribution_key: "MANUELLER_BETRAG" }, { id: "water", tenant_distribution_key: "VERBRAUCH" }, { id: "persons", tenant_distribution_key: "PERSONENZAHL" }] as never);
  show(); fireEvent.click(await screen.findByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
  expect(await screen.findByLabelText("Externer Beleg")).toHaveValue("12,34"); expect(screen.getByLabelText("Manueller Beleg")).toHaveValue("5,67");
  expect(screen.getByLabelText("Verbrauch (1)")).toHaveValue("0"); expect(screen.queryByLabelText("Personenzahl (1)")).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", { ...saved, unit_metrics: [{ ...saved.unit_metrics[0], person_count: null }] }));
});
it.each(["READ_ONLY", "UNKNOWN"])("does not offer internal heating controls to %s", async role => {
  show(role); await screen.findByRole("heading", { level: 1 });
  expect(screen.queryByLabelText("Intern nach HeizkostenV abrechnen: Heizung")).toBeNull(); expect(api.getHeatingConsumption).not.toHaveBeenCalled();
});


it("labels every heating cell for stacked tables and shows no internal meter identifier", async () => {
  show(); await activate();
  const table = within(screen.getByRole("region", { name: "Interne Heizkostenverordnung" })).getByRole("table");
  for (const cell of document.querySelectorAll(".settlement-journey .data-table:has(thead) td")) expect(cell).toHaveAttribute("data-label", expect.stringMatching(/\S/));
  expect(table).not.toHaveTextContent("Zähler: meter");
  expect(table).toHaveTextContent("Leerstand");
  fireEvent.click(screen.getByLabelText("Verbrauch erfasst"));
  for (const cell of document.querySelectorAll(".settlement-journey .data-table:has(thead) td")) expect(cell).toHaveAttribute("data-label", expect.stringMatching(/\S/));
});

// A quantity field shows what the user typed and sends the exact decimal; it never rewrites a dot or a comma while typing.
const baseLabel = "Grundmenge 1 01.01.2025–30.06.2025";
const useLabel = "Heizverbrauch 1 01.01.2025–30.06.2025";
const laterBase = "Grundmenge 1 01.07.2025–31.12.2025";
const buttons = ["Berechnen", "Vorschau", "Finalisieren"];
it("keeps a pasted German quantity as typed and sends it as the exact decimal", async () => {
  show(); await activate(); change("Grundkostenschlüssel", "VOLUME");
  await waitFor(() => expect(api.getHeatingConsumption).toHaveBeenLastCalledWith("run-1", "heat", "HEIZUNG", "VOLUME"));
  change(baseLabel, "1.234,5"); change(laterBase, "1234,5"); change(useLabel, "1.234,5");
  expect(screen.getByLabelText(baseLabel)).toHaveValue("1.234,5");
  expect(screen.getByLabelText(laterBase)).toHaveValue("1234,5");
  expect(screen.getByLabelText(useLabel)).toHaveValue("1.234,5");
  for (const name of buttons) expect(screen.getByRole("button", { name })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [expect.objectContaining({
    slices: expect.arrayContaining([expect.objectContaining({ period_from: rows[0].period_from, base_quantity: "1234.5", consumption: "1234.5" }),
      expect.objectContaining({ period_from: rows[1].period_from, base_quantity: "1234.5" })]) })] })));
});
it.each(["1.234", "1,234.50", "-1", "1,2345678", "1,5,5", "abc"])("refuses the quantity %j at its field, keeps the text and explains the blocked buttons", async typed => {
  show(); await activate();
  change(baseLabel, typed); change(useLabel, typed);
  for (const label of [baseLabel, useLabel]) {
    expect(screen.getByLabelText(label)).toHaveValue(typed);
    expect(screen.getByLabelText(label)).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(quantityMessage(label))).toBeVisible();
  }
  for (const name of buttons) expect(screen.getByRole("button", { name })).toBeDisabled();
  expect(screen.getByText(/Interne Heizkosten: gültige Angaben/)).toBeVisible();
  change(baseLabel, "1234,5"); change(useLabel, "1234,5");
  for (const label of [baseLabel, useLabel]) expect(screen.queryByText(quantityMessage(label))).toBeNull();
  for (const name of buttons) expect(screen.getByRole("button", { name })).toBeEnabled();
});
it("shows stored quantities in German and sends them back unchanged", async () => {
  const saved = { ...config, consumption_fraction: "0.65", slices: [{ unit_id: "unit-1", period_from: rows[0].period_from, period_to: rows[0].period_to,
    consumption: "1234.5000", base_quantity: "1000" }] };
  vi.mocked(api.getSettlement).mockResolvedValue({ ...run, extra_inputs: { external_amounts: [], manual_amounts: [], unit_metrics: [], heating_inputs: [saved] } } as never);
  show();
  expect(await screen.findByLabelText(useLabel)).toHaveValue("1.234,5000");
  expect(screen.getByLabelText(baseLabel)).toHaveValue("1000");
  expect(screen.getByLabelText(laterBase)).toHaveValue("50,00");
  expect(screen.getByLabelText("Heizverbrauch 1 01.07.2025–31.12.2025")).toHaveValue("20,00");
  expect(screen.getByLabelText("Verbrauchsanteil (0,50–0,70)")).toHaveValue("0,65");
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [saved] })));
});
it.each(["0,65", "0.65"])("keeps a typed share of %s as typed and sends 0.65", async typed => {
  show(); await activate();
  change("Verbrauchsanteil (0,50–0,70)", typed);
  expect(screen.getByLabelText("Verbrauchsanteil (0,50–0,70)")).toHaveValue(typed);
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ heating_inputs: [expect.objectContaining({ consumption_fraction: "0.65" })] })));
});
async function openConsumption() {
  fireEvent.click(await screen.findByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
  return screen.findByLabelText("Verbrauch (1)");
}
it("reads the consumption of a unit with the German number parser", async () => {
  show(); await openConsumption();
  change("Verbrauch (1)", "1.234,5");
  expect(screen.getByLabelText("Verbrauch (1)")).toHaveValue("1.234,5");
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ unit_metrics: [{ unit_id: "unit-1", consumption: "1234.5", person_count: null }] })));
});
it.each(["1.234", "1,234.50", "-1", "abc"])("refuses the consumption %j at its field and on every action, and sends nothing", async typed => {
  show(); await openConsumption();
  change("Verbrauch (1)", typed);
  expect(screen.getByLabelText("Verbrauch (1)")).toHaveValue(typed);
  expect(screen.getByLabelText("Verbrauch (1)")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText(quantityMessage("Verbrauch (1)", ANY_DECIMALS))).toBeVisible();
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  for (const name of ["Berechnen", "Vorschau"]) {
    fireEvent.click(screen.getByRole("button", { name }));
    await waitFor(() => expect(screen.getAllByText(quantityMessage("Verbrauch (1)", ANY_DECIMALS))).toHaveLength(2));
  }
  fireEvent.click(screen.getByRole("button", { name: "Finalisieren" }));
  expect(screen.getAllByText(quantityMessage("Verbrauch (1)", ANY_DECIMALS))).toHaveLength(2);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(api.computeSettlement).not.toHaveBeenCalled(); expect(api.previewSettlement).not.toHaveBeenCalled(); expect(api.finalizeSettlement).not.toHaveBeenCalled();
});
it("shows a stored consumption in German and sends it back unchanged", async () => {
  const unit_metrics = [{ unit_id: "unit-1", consumption: "1234.5000", person_count: null }];
  vi.mocked(api.getSettlement).mockResolvedValue({ ...run, extra_inputs: { external_amounts: [], manual_amounts: [], unit_metrics, heating_inputs: [] } } as never);
  show(); expect(await openConsumption()).toHaveValue("1.234,5000");
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ unit_metrics })));
});

// A text of only spaces is nothing entered, as an empty field is: the field and the actions read it the same way.
it("reads a consumption of only spaces as not entered, at the field and on every action", async () => {
  show(); await openConsumption();
  change("Verbrauch (1)", "   ");
  expect(screen.getByLabelText("Verbrauch (1)")).not.toHaveAttribute("aria-invalid", "true");
  expect(screen.queryByText(quantityMessage("Verbrauch (1)", ANY_DECIMALS))).toBeNull();
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ unit_metrics: [] })));
  await waitFor(() => expect(screen.getByRole("button", { name: "Vorschau" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Vorschau" }));
  await waitFor(() => expect(api.previewSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ unit_metrics: [] })));
  expect(screen.queryByText(quantityMessage("Verbrauch (1)", ANY_DECIMALS))).toBeNull();
});
// The server accepts any decimal between 0.50 and 0.70 as a share and any decimal as the consumption of a unit; a value it
// returns is never refused by a limit of decimals that only the form has.
it("loads a stored share and a stored consumption with more than six decimals and sends them back unchanged", async () => {
  const saved = { ...config, consumption_fraction: "0.6666666666" };
  const unit_metrics = [{ unit_id: "unit-1", consumption: "12.1234567", person_count: null }];
  vi.mocked(api.getSettlement).mockResolvedValue({ ...run, extra_inputs: { external_amounts: [], manual_amounts: [], unit_metrics, heating_inputs: [saved] } } as never);
  show();
  expect(await openConsumption()).toHaveValue("12,1234567");
  expect(screen.getByLabelText("Verbrauchsanteil (0,50–0,70)")).toHaveValue("0,6666666666");
  for (const label of ["Verbrauch (1)", "Verbrauchsanteil (0,50–0,70)"]) expect(screen.getByLabelText(label)).not.toHaveAttribute("aria-invalid", "true");
  expect(screen.queryByText(/Verbrauchsanteil zwischen 0,50 und 0,70 eingeben/)).toBeNull();
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({ unit_metrics, heating_inputs: [saved] })));
});
it("accepts a typed share and a typed consumption of any length", async () => {
  show(); await openConsumption();
  change("Verbrauch (1)", "12,1234567");
  expect(screen.getByLabelText("Verbrauch (1)")).not.toHaveAttribute("aria-invalid", "true");
  fireEvent.click(await screen.findByLabelText("Intern nach HeizkostenV abrechnen: Heizung"));
  change("Verbrauchsanteil (0,50–0,70)", "0,55555555"); change("Zählertyp", "HEIZUNG");
  expect(screen.getByLabelText("Verbrauchsanteil (0,50–0,70)")).not.toHaveAttribute("aria-invalid", "true");
  await screen.findByLabelText("Heizverbrauch 1 01.01.2025–30.06.2025");
  await waitFor(() => expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({
    unit_metrics: [{ unit_id: "unit-1", consumption: "12.1234567", person_count: null }],
    heating_inputs: [expect.objectContaining({ consumption_fraction: "0.55555555" })] })));
});
