import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { dateValue, typeDate } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
/**
 * Tests for SettlementDetailPage.tsx — validates that BK-Zusatzeingaben
 * (needsConsumption, needsPersonCount, needsExternalInput, needsManualInput)
 * are correctly detected from cost entries with DB values.
 *
 * T03: "Wasser nach Verbrauch, Heizung extern eingeben, berechnen, finalisieren, PDF öffnen".
 */

import { afterEach, beforeEach, describe, it, expect, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AuthCtx } from "../auth/useAuth";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import * as api from "../api/endpoints";
import { getMailDispatch } from "../api/mail";
import type { CommercialPreallocationIn, ConsumptionSuggestion, CostEntry, SettlementLine, SettlementRun } from "../api/types";
import { ApiError } from "../api/client";

vi.mock("../api/endpoints", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api/endpoints")>(),
  getSettlement: vi.fn(),
  listSettlements: vi.fn().mockResolvedValue([]),
  previewSettlementCorrectionGroup: vi.fn(), finalizeSettlementCorrectionGroup: vi.fn(),
  getConsumptionSuggestions: vi.fn().mockResolvedValue([{ unit_id: "unit-1", unit_label: "1", consumption: null, meter_id: null, start_reading: null, end_reading: null, reason: "Handeingabe erforderlich." }]),
  listProperties: vi.fn().mockResolvedValue([]),
  listLeases: vi.fn().mockResolvedValue([]),
  listUnits: vi.fn().mockResolvedValue([]),
  listTenantProfiles: vi.fn().mockResolvedValue([]),
  listPersons: vi.fn().mockResolvedValue([]),
  listCostCategories: vi.fn().mockResolvedValue([]),
  listCostEntries: vi.fn(),
  computeSettlement: vi.fn(),
  previewSettlement: vi.fn(),
  finalizeSettlement: vi.fn(),
  setAdvancePaymentsDerived: vi.fn(),
}));
vi.mock("../api/mail", () => ({ getMailDispatch: vi.fn().mockResolvedValue({ recipients: [], attempts: [] }), sendMailDispatch: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
import { SettlementDetailPage } from "./SettlementDetailPage";
import {
  needsConsumption,
  needsPersonCount,
  needsExternalInput,
  needsManualInput,
} from "../lib/settlementInputNeeds";

// Helper to create a minimal CostEntry for testing
function createCostEntry(overrides: Partial<CostEntry> = {}): CostEntry {
  return {
    id: "00000000-0000-0000-0000-000000000001",
    organization_id: "org-1", property_id: "property-1", management_mandate_id: null,
    cost_category_id: "category-1", cost_category_plan_version: 1, vendor_id: null,
    invoice_date: "2025-12-31", service_period_from: "2025-01-01", service_period_to: "2025-12-31",
    gross_amount: "600.00", vat_amount: null, vat_rate: null, document_number: null,
    owner_distribution_key: null, tenant_apportionable: "UMLAGEFAEHIG",
    apportionable_tenant_amount: null, status: "confirmed", source: "MANUAL",
    confirmed_at: "2026-01-01", confirmed_by: "user-1", superseded_by_id: null,
    tenant_distribution_key: "",
    ...overrides,
  };
}

describe("SettlementDetailPage with database distribution keys", () => {
  it.each([
    ["VERBRAUCH", true, false, false, false],
    ["PERSONENZAHL", false, true, false, false],
    ["EXTERNE_ABRECHNUNG", false, false, true, false],
    ["MANUELLER_BETRAG", false, false, false, true],
    ["WOHNFLAECHE", false, false, false, false],
  ])("recognizes %s", (key, consumption, persons, external, manual) => {
    const entry = createCostEntry({ tenant_distribution_key: key });
    expect(needsConsumption([entry])).toBe(consumption);
    expect(needsPersonCount([entry])).toBe(persons);
    expect(needsExternalInput(entry)).toBe(external);
    expect(needsManualInput(entry)).toBe(manual);
  });

  it("sends structured database-key inputs when computing and finalizing", async () => {
    const run: SettlementRun = {
      id: "run-1", organization_id: "org-1", property_id: "property-1", unit_id: "unit-1",
      management_mandate_id: null, lease_agreement_id: "lease-1", tenant_profile_id: "tenant-1",
      run_type: "BK_MIETER", period_start: "2025-01-01", period_end: "2025-12-31",
      status: "draft", advance_payments_total: "0.00", advance_payments_source: "MANUAL", heating_advance_payments_total: "0.00", heating_advance_payments_source: "MANUAL",
      total_cost: null, balance: null, snapshot_sha256: null, engine_version: "m3.1.0",
      finalized_at: null, finalized_by: null, superseded_by_id: null, lines: [],
    };
    vi.mocked(api.getSettlement).mockResolvedValue(run);
    vi.mocked(api.listCostEntries).mockResolvedValue([
      createCostEntry({ tenant_distribution_key: "VERBRAUCH", id: "water" }),
      createCostEntry({ tenant_distribution_key: "EXTERNE_ABRECHNUNG", id: "heating", document_number: "Heizkostenbeleg" }),
      createCostEntry({ tenant_distribution_key: "MANUELLER_BETRAG", id: "manual", document_number: "Manueller Beleg" }),
      createCostEntry({ tenant_distribution_key: "PERSONENZAHL", id: "persons" }),
    ]);
    vi.mocked(api.computeSettlement).mockResolvedValue(run);
    vi.mocked(api.finalizeSettlement).mockResolvedValue({ ...run, status: "finalized" });

    const openPdf = vi.spyOn(window, "open").mockReturnValue(null);
    const user = userEvent.setup();
    render(<ConfirmProvider><AuthCtx.Provider value={auth("OWNER_ADMIN")}><MemoryRouter initialEntries={["/abrechnungen/run-1"]}>
      <Routes><Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} /></Routes>
    </MemoryRouter></AuthCtx.Provider></ConfirmProvider>);

    await user.click(await screen.findByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
    await user.type(await screen.findByLabelText(/^Verbrauch \(/), "30");
    expect(screen.queryByLabelText(/^Personenzahl \(/)).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Heizkostenbeleg"), "210.00");
    await user.type(screen.getByLabelText("Manueller Beleg"), "12.34");
    const expected = {
      heating_inputs: [],
      external_amounts: [{ cost_entry_id: "heating", unit_id: "unit-1", tenant_amount: "210.00" }],
      manual_amounts: [{ cost_entry_id: "manual", unit_id: "unit-1", amount: "12.34" }],
      unit_metrics: [{ unit_id: "unit-1", consumption: "30", person_count: null }],
    };
    expect(screen.queryByRole("button", { name: "PDF herunterladen" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Berechnen" }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expected));
    // The running calculation keeps the action buttons disabled, and a disabled button loses the click.
    await waitFor(() => expect(screen.getByRole("button", { name: "Finalisieren" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Finalisieren" }));
    await confirmInApp("Finalisieren");
    await waitFor(() => expect(api.finalizeSettlement).toHaveBeenCalledWith("run-1", expected));
    await user.click(await screen.findByRole("button", { name: "PDF herunterladen" }));
    expect(openPdf).toHaveBeenCalledWith("/api/settlements/run-1/pdf", "_blank");
  });
});

describe("SettlementDetailPage typed external and manual amounts", () => {
  beforeEach(() => { vi.clearAllMocks(); });
  const run: SettlementRun = {
    id: "run-1", organization_id: "org-1", property_id: "property-1", unit_id: "unit-1",
    management_mandate_id: null, lease_agreement_id: "lease-1", tenant_profile_id: "tenant-1",
    run_type: "BK_MIETER", period_start: "2025-01-01", period_end: "2025-12-31",
    status: "draft", advance_payments_total: "0.00", advance_payments_source: "MANUAL", heating_advance_payments_total: "0.00", heating_advance_payments_source: "MANUAL",
    total_cost: null, balance: null, snapshot_sha256: null, engine_version: "m3.1.0",
    finalized_at: null, finalized_by: null, superseded_by_id: null, lines: [],
  };
  async function showAmounts() {
    vi.mocked(api.getSettlement).mockResolvedValue(run);
    vi.mocked(api.listCostEntries).mockResolvedValue([
      createCostEntry({ tenant_distribution_key: "EXTERNE_ABRECHNUNG", id: "heating", document_number: "Heizkostenbeleg" }),
      createCostEntry({ tenant_distribution_key: "MANUELLER_BETRAG", id: "manual", document_number: "Manueller Beleg" }),
    ]);
    vi.mocked(api.computeSettlement).mockResolvedValue(run);
    vi.mocked(api.previewSettlement).mockResolvedValue(run);
    vi.mocked(api.finalizeSettlement).mockResolvedValue({ ...run, status: "finalized" });

    render(<ConfirmProvider><AuthCtx.Provider value={auth("OWNER_ADMIN")}><MemoryRouter initialEntries={["/abrechnungen/run-1"]}>
      <Routes><Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} /></Routes>
    </MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
    return { external: await screen.findByLabelText("Heizkostenbeleg"), manual: screen.getByLabelText("Manueller Beleg") };
  }

  it("offers no button for structured inputs when the draft has none", async () => {
    vi.mocked(api.getSettlement).mockResolvedValue(run);
    vi.mocked(api.listCostEntries).mockResolvedValue([createCostEntry({ tenant_distribution_key: "WOHNFLAECHE", id: "area" })]);
    render(<ConfirmProvider><AuthCtx.Provider value={auth("OWNER_ADMIN")}><MemoryRouter initialEntries={["/abrechnungen/run-1"]}>
      <Routes><Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} /></Routes>
    </MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
    await screen.findByRole("button", { name: "Berechnen" });
    expect(screen.queryByRole("button", { name: "Strukturierte Eingaben anzeigen" })).toBeNull();
  });

  it.each([["1.234,56", "1234.56"], ["700,00", "700.00"], ["1234.56", "1234.56"], ["0,00", "0.00"], ["-5,5", "-5.50"]])(
    "sends the typed amount %s of both inputs as %s", async (typed, sent) => {
      const { external, manual } = await showAmounts();
      expect(external).toHaveAttribute("placeholder", "700,00");
      expect(manual).toHaveAttribute("placeholder", "700,00");
      fireEvent.change(external, { target: { value: typed } });
      fireEvent.change(manual, { target: { value: typed } });
      fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
      await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({
        external_amounts: [{ cost_entry_id: "heating", unit_id: "unit-1", tenant_amount: sent }],
        manual_amounts: [{ cost_entry_id: "manual", unit_id: "unit-1", amount: sent }],
      })));
    });

  it.each([["Berechnen"], ["Vorschau"], ["Finalisieren"]])("keeps an amount that is no amount, names its field in German and sends nothing on %s", async button => {
    const { external, manual } = await showAmounts();
    fireEvent.change(external, { target: { value: "700,00" } });
    fireEvent.change(manual, { target: { value: "7x" } });
    fireEvent.click(screen.getByRole("button", { name: new RegExp(button) }));
    expect(await screen.findByText(/Manueller Beleg: Bitte eine Zahl wie 1\.234,56 mit höchstens zwei Nachkommastellen eingeben\./)).toBeVisible();
    expect(manual).toHaveValue("7x");
    expect(api.computeSettlement).not.toHaveBeenCalled();
    expect(api.previewSettlement).not.toHaveBeenCalled();
    expect(api.finalizeSettlement).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("leaves an empty amount out of the request and keeps a typed zero", async () => {
    const { manual } = await showAmounts();
    fireEvent.change(manual, { target: { value: "0,00" } });
    fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", expect.objectContaining({
      external_amounts: [], manual_amounts: [{ cost_entry_id: "manual", unit_id: "unit-1", amount: "0.00" }],
    })));
  });
});

describe("SettlementDetailPage needs* functions", () => {
  describe("needsConsumption", () => {
    it("returns true when entries contain CONSUMPTION", () => {
      const entries = [createCostEntry({ tenant_distribution_key: "CONSUMPTION" })];
      expect(needsConsumption(entries)).toBe(true);
    });

    it("returns false when no entries have CONSUMPTION", () => {
      const entries = [createCostEntry({ tenant_distribution_key: "MEA" })];
      expect(needsConsumption(entries)).toBe(false);
    });

    it("returns true if any entry has CONSUMPTION among many", () => {
      const entries = [
        createCostEntry({ tenant_distribution_key: "MEA" }),
        createCostEntry({ tenant_distribution_key: "CONSUMPTION" }),
        createCostEntry({ tenant_distribution_key: "PERSON_COUNT" }),
      ];
      expect(needsConsumption(entries)).toBe(true);
    });
  });

  describe("needsPersonCount", () => {
    it("returns true when entries contain PERSON_COUNT", () => {
      const entries = [createCostEntry({ tenant_distribution_key: "PERSON_COUNT" })];
      expect(needsPersonCount(entries)).toBe(true);
    });

    it("returns false when no entries have PERSON_COUNT", () => {
      const entries = [createCostEntry({ tenant_distribution_key: "MEA" })];
      expect(needsPersonCount(entries)).toBe(false);
    });
  });

  describe("needsExternalInput", () => {
    it("returns true when entry has EXTERNAL distribution key", () => {
      const entry = createCostEntry({ tenant_distribution_key: "EXTERNAL" });
      expect(needsExternalInput(entry)).toBe(true);
    });

    it("returns false when entry does not have EXTERNAL distribution key", () => {
      const entry = createCostEntry({ tenant_distribution_key: "MEA" });
      expect(needsExternalInput(entry)).toBe(false);
    });
  });

  describe("needsManualInput", () => {
    it("returns true when entry has MANUAL distribution key", () => {
      const entry = createCostEntry({ tenant_distribution_key: "MANUAL" });
      expect(needsManualInput(entry)).toBe(true);
    });

    it("returns false when entry does not have MANUAL distribution key", () => {
      const entry = createCostEntry({ tenant_distribution_key: "MEA" });
      expect(needsManualInput(entry)).toBe(false);
    });
  });
});

const finalized: SettlementRun = {
  id: "run-1", organization_id: "org", property_id: "property-1", unit_id: "unit-1",
  management_mandate_id: null, lease_agreement_id: "lease-1", tenant_profile_id: "tenant-1",
  run_type: "BK_MIETER", period_start: "2026-01-01", period_end: "2026-12-31",
  status: "finalized", advance_payments_total: "1800.00", advance_payments_source: "MANUAL", heating_advance_payments_total: "0.00", heating_advance_payments_source: "MANUAL",
  total_cost: "1200.00", balance: "-600.00", snapshot_sha256: "original-snapshot",
  engine_version: "m3.1.0", finalized_at: "2027-01-01", finalized_by: "user",
  superseded_by_id: null, lines: [],
};
const proposal = {
  accept_from: "2027-01-01",
  lease_agreement_id: "lease-1", tenant_cost: "1200.00", months: "12",
  current_monthly_amount: "150.00", current_heating_monthly_amount: "0.00",
  monthly_amount: "100.00", heating_monthly_amount: "0.00", heating_tenant_cost: "0.00", period_start: "2026-01-01", period_end: "2026-12-31",
};
const originalLease = {
  id: "lease-1", unit_id: "unit-1", tenant_profile_id: "tenant-1", valid_from: "2025-01-01",
  valid_to: null, base_rent: "700.00", advance_payment: "150.00", heating_advance_payment: "0.00", deposit: null, notes: "Original",
};
const applied = {
  id: "change-1", lease_agreement_id: "lease-1", valid_from: "2027-01-01",
  base_rent: "725.00", advance_payment: "100.00", heating_advance_payment: "0.00", created_at: "2026-10-20T12:00:00Z",
};
function auth(role: string) {
  return { loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };
}
function showProposal(role = "OWNER_ADMIN") {
  return render(<ConfirmProvider><AuthCtx.Provider value={auth(role)}><MemoryRouter initialEntries={["/abrechnungen/run-1"]}>
    <Link to="/abrechnungen/run-2">Andere Abrechnung</Link>
    <Routes><Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} /></Routes>
  </MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

it("labels the advance total neutrally when the breakdown has unallocated and heating credits", async () => {
  const lines: SettlementLine[] = [
    ["Vorauszahlungen ohne Aufteilung", "193.55"],
    ["Heizkosten-Vorauszahlungen", "46.45"],
  ].map(([label, amount], sort_order) => ({
    id: String(sort_order), line_type: "ADVANCE_PAYMENT", label, amount, sort_order,
    cost_entry_id: null, cost_category_code: null, distribution_key: null, total_amount: null,
    distribution_base_total: null, distribution_base_share: null, time_share_days: null,
    time_share_total_days: null, note: null,
  }));
  vi.mocked(api.getSettlement).mockResolvedValue({
    ...finalized, advance_payments_total: "193.55", heating_advance_payments_total: "46.45", lines,
  });
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();

  expect(await screen.findByRole("row", { name: /^(Vorauszahlungen) 193,55 €/ })).toBeVisible();
  expect(screen.getByRole("row", { name: "Vorauszahlungen ohne Aufteilung 193,55 €" })).toBeVisible();
  expect(screen.queryByText("Betriebskosten-Vorauszahlungen", { exact: true })).not.toBeInTheDocument();
});

it("keeps a derived draft total neutral while the response has no breakdown", async () => {
  const draft: SettlementRun = {
    ...finalized, status: "draft", advance_payments_total: null, heating_advance_payments_total: null,
    finalized_at: null, snapshot_sha256: null,
  };
  vi.mocked(api.getSettlement).mockResolvedValue(draft);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.mocked(api.setAdvancePaymentsDerived).mockResolvedValue({
    ...draft, advance_payments_total: "2340.00", advance_payments_source: "DERIVED",
    heating_advance_payments_total: "0.00", heating_advance_payments_source: "DERIVED",
  });

  showProposal();

  await userEvent.click(await screen.findByRole("button", { name: "Aus Zahlungen ableiten" }));
  await confirmInApp("Aus Zahlungen ableiten");
  expect(api.setAdvancePaymentsDerived).toHaveBeenCalledWith("run-1", 2026);
  expect(await screen.findByRole("row", { name: /^Vorauszahlungen 2\.340,00 €/ })).toBeVisible();
  expect(screen.queryByRole("row", { name: /^Betriebskosten-Vorauszahlungen 2\.340,00 €/ })).not.toBeInTheDocument();
});

describe('commercial preallocation inputs', () => {
  const reason = 'Gastronomie, Restmüll 2 × 1.100 l <Sonderlast> & Begründung';
  const rule: CommercialPreallocationIn = {
    cost_entry_id: '00000000-0000-0000-0000-000000000001',
    commercial_share_percent: '50.00', commercial_amount: null, commercial_reason: reason,
  };
  function withRules(rules: CommercialPreallocationIn[]): SettlementRun {
    return { ...finalized, status: 'draft', lines: [], extra_inputs: {
      commercial_preallocations: rules, external_amounts: [], manual_amounts: [], unit_metrics: [],
    } };
  }
  function draft(commercial = true, rules: CommercialPreallocationIn[] = []) {
    vi.mocked(api.computeSettlement).mockReset();
    vi.mocked(api.previewSettlement).mockReset();
    vi.mocked(api.finalizeSettlement).mockReset();
    vi.mocked(api.getSettlement).mockResolvedValue(withRules(rules));
    vi.mocked(api.listCostEntries).mockResolvedValue((rules.length ? rules : [rule]).map(item => createCostEntry({
      id: item.cost_entry_id, tenant_distribution_key: 'WOHNFLAECHE',
      service_period_from: '2026-01-01', service_period_to: '2026-12-31',
    })));
    vi.mocked(api.listUnits).mockResolvedValue(commercial ? [{ id: 'shop', property_id: 'property-1', usage_type: 'GEWERBE', number: 'Laden' }] as never : []);
    vi.mocked(api.computeSettlement).mockResolvedValue({ ...finalized, status: 'draft' });
    showProposal();
  }

  it.each(['Berechnen', 'Finalisieren'])('does not replay a loaded rule on untouched %s', async action => {
    draft(true, [rule]);
    const current = { ...rule, commercial_share_percent: '40.00' };
    vi.mocked(api.computeSettlement).mockResolvedValue(withRules([current]));
    vi.mocked(api.finalizeSettlement).mockResolvedValue({ ...withRules([current]), status: 'finalized' });

    expect(await screen.findByLabelText('Gewerbeanteil (%)', { exact: true })).toHaveValue('50,00');
    fireEvent.click(screen.getByRole('button', { name: action }));
    if (action === "Finalisieren") await confirmInApp(action);
    const endpoint = action === 'Berechnen' ? api.computeSettlement : api.finalizeSettlement;
    await waitFor(() => expect(endpoint).toHaveBeenCalledOnce());
    expect(vi.mocked(endpoint).mock.calls[0][1]).not.toHaveProperty('commercial_preallocations');
    if (action === 'Berechnen') {
      await waitFor(() => expect(screen.getByLabelText('Gewerbeanteil (%)', { exact: true })).toHaveValue('40,00'));
    }
  });

  it.each(['percentage', 'removal'])('does not replay a saved %s after a sibling changes the rule', async edit => {
    draft(true, [rule]);
    const mode = await screen.findByLabelText('Vorwegabzug', { exact: true });
    const saved = { ...rule, commercial_share_percent: '45.00' };
    if (edit === 'removal') chooseOption(mode, 'none');
    else fireEvent.change(screen.getByLabelText('Gewerbeanteil (%)', { exact: true }), { target: { value: '45,00' } });
    vi.mocked(api.computeSettlement).mockResolvedValueOnce(withRules(edit === 'removal' ? [] : [saved]));
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Berechnen' })).toBeEnabled());
    expect(api.computeSettlement).toHaveBeenLastCalledWith('run-1', expect.objectContaining({
      commercial_preallocations: [edit === 'removal'
        ? { ...rule, commercial_share_percent: null, commercial_reason: null } : saved],
    }));
    expect(nativeSelect(mode)).toHaveValue(edit === 'removal' ? 'none' : 'percent');
    const sibling = { ...rule, commercial_share_percent: '40.00' };
    vi.mocked(api.computeSettlement).mockResolvedValueOnce(withRules([sibling]));
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api.computeSettlement).mock.calls[1][1]).not.toHaveProperty('commercial_preallocations');
    await waitFor(() => expect(screen.getByLabelText('Gewerbeanteil (%)', { exact: true })).toHaveValue('40,00'));

    vi.mocked(api.finalizeSettlement).mockResolvedValue({ ...withRules([sibling]), status: 'finalized' });
    fireEvent.click(screen.getByRole('button', { name: 'Finalisieren' }));
    await confirmInApp("Finalisieren");
    await waitFor(() => expect(api.finalizeSettlement).toHaveBeenCalledOnce());
    expect(vi.mocked(api.finalizeSettlement).mock.calls[0][1]).not.toHaveProperty('commercial_preallocations');
  });

  it('sends only the edited position and retains its removal through preview and failed saves', async () => {
    const untouched = { ...rule, cost_entry_id: '00000000-0000-0000-0000-000000000002' };
    draft(true, [rule, untouched]);
    const modes = await screen.findAllByLabelText('Vorwegabzug', { exact: true });
    expect(modes).toHaveLength(2);
    chooseOption(modes[0], 'none');
    const removal = { ...rule, commercial_share_percent: null, commercial_reason: null };
    vi.mocked(api.previewSettlement).mockResolvedValue(withRules([untouched]));
    fireEvent.click(screen.getByRole('button', { name: 'Vorschau' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Berechnen' })).toBeEnabled());
    expect(api.previewSettlement).toHaveBeenLastCalledWith('run-1', expect.objectContaining({ commercial_preallocations: [removal] }));
    expect(nativeSelect(modes[0])).toHaveValue('none');

    vi.mocked(api.computeSettlement).mockRejectedValueOnce(new ApiError(409, 'Regel bereits finalisiert'));
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await screen.findByText('Regel bereits finalisiert');

    vi.mocked(api.finalizeSettlement).mockRejectedValueOnce(new ApiError(409, 'Finalisierung abgelehnt'));
    fireEvent.click(screen.getByRole('button', { name: 'Finalisieren' }));
    await confirmInApp("Finalisieren");
    await screen.findByText('Finalisierung abgelehnt');
    for (const endpoint of [api.computeSettlement, api.finalizeSettlement]) {
      expect(endpoint).toHaveBeenLastCalledWith('run-1', expect.objectContaining({ commercial_preallocations: [removal] }));
    }
    vi.mocked(api.computeSettlement).mockResolvedValueOnce(withRules([untouched]));
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Berechnen' })).toBeEnabled());
    expect(api.computeSettlement).toHaveBeenLastCalledWith('run-1', expect.objectContaining({ commercial_preallocations: [removal] }));
    expect(nativeSelect(modes[0])).toHaveValue('none');
    expect(nativeSelect(modes[1])).toHaveValue('percent');
  });

  it('refuses a blank reason, retains inputs on server refusal and sends exact percentage intent', async () => {
    draft();
    const mode = await screen.findByLabelText('Vorwegabzug', { exact: true });
    chooseOption(mode, 'percent');
    fireEvent.change(screen.getByLabelText('Gewerbeanteil (%)', { exact: true }), { target: { value: '50,00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    const field = screen.getByLabelText('Begründung', { exact: true });
    await waitFor(() => expect(field).toHaveAccessibleDescription('Vorwegabzug Gewerbe: Bitte geben Sie eine Begründung an.'));
    // One refusal is one alert: the page's notice. The text at the field is its description and no second announcement.
    expect(screen.getByRole('alert')).toHaveTextContent('Vorwegabzug Gewerbe: Bitte geben Sie eine Begründung an.');
    expect(api.computeSettlement).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: reason } });
    vi.mocked(api.computeSettlement).mockRejectedValueOnce(new ApiError(409, 'Regel bereits finalisiert'));
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await screen.findByText('Regel bereits finalisiert');
    expect(screen.getByLabelText('Begründung', { exact: true })).toHaveValue(reason);
    expect(api.computeSettlement).toHaveBeenLastCalledWith('run-1', expect.objectContaining({ commercial_preallocations: [{
      cost_entry_id: '00000000-0000-0000-0000-000000000001', commercial_share_percent: '50.00', commercial_amount: null, commercial_reason: reason,
    }] }));
  });

  it('supports a German fixed amount and explicit removal', async () => {
    draft();
    const mode = await screen.findByLabelText('Vorwegabzug', { exact: true });
    vi.mocked(api.computeSettlement).mockResolvedValueOnce(withRules([{ ...rule, commercial_share_percent: null, commercial_amount: '1234.56' }]));
    chooseOption(mode, 'fixed');
    const amount = screen.getByLabelText('Festbetrag (EUR)', { exact: true });
    fireEvent.change(amount, { target: { value: '1.234,5' } });
    expect(amount).toHaveValue('1.234,5');
    await userEvent.type(amount, '6');
    fireEvent.change(screen.getByLabelText('Begründung', { exact: true }), { target: { value: reason } });
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith('run-1', expect.objectContaining({ commercial_preallocations: [expect.objectContaining({ commercial_share_percent: null, commercial_amount: '1234.56' })] })));
    await waitFor(() => expect(mode).toBeEnabled());
    expect(nativeSelect(mode)).toHaveValue('fixed');
    chooseOption(mode, 'none');
    fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenLastCalledWith('run-1', expect.objectContaining({ commercial_preallocations: [expect.objectContaining({ commercial_share_percent: null, commercial_amount: null, commercial_reason: null })] })));
  });

  it('offers no commercial fields for a property without a commercial unit', async () => {
    draft(false);
    await screen.findByRole('button', { name: 'Berechnen' });
    expect(screen.queryByLabelText('Vorwegabzug', { exact: true })).not.toBeInTheDocument();
  });
});
let fetchProposal: ReturnType<typeof vi.fn>;
function posts() { return fetchProposal.mock.calls.filter(([, options]) => options?.method === "POST"); }
function date(value: string) { typeDate(screen.getByLabelText("Übernehmen ab", { exact: true }), value); }
function accept() { fireEvent.click(screen.getByRole("button", { name: "Vorauszahlungen übernehmen" })); }

describe("T28 monthly advance proposal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSettlement).mockReset().mockResolvedValue(structuredClone(finalized));
    vi.mocked(api.listCostEntries).mockResolvedValue([]);
    vi.mocked(api.listLeases).mockResolvedValue([originalLease]);
    fetchProposal = vi.fn(async (url: string, options?: RequestInit) => new Response(
      JSON.stringify(options?.method === "POST" ? applied : { ...proposal,
        accept_from: new URL(url, "http://test").searchParams.get("accept_from") ?? proposal.accept_from }),
      { status: options?.method === "POST" ? 201 : 200 },
    ));
    vi.stubGlobal("fetch", fetchProposal);
  });

  it("provides helpers with exact URL and date-only payload", async () => {
    expect(await api.getAdvanceProposal("run-1")).toEqual(proposal);
    expect(await api.getAdvanceProposal("run-1", "2027-02-01")).toEqual({ ...proposal, accept_from: "2027-02-01" });
    const dateOnly = { valid_from: "2027-01-01", base_rent: "1.00", advance_payment: "999.00", heating_advance_payment: "0.00" };
    expect(await api.applyAdvanceProposal("run-1", dateOnly)).toEqual(applied);
    expect(fetchProposal.mock.calls.map(([url]) => url)).toEqual([
      "/api/settlements/run-1/advance-proposal", "/api/settlements/run-1/advance-proposal?accept_from=2027-02-01",
      "/api/settlements/run-1/advance-proposal",
    ]);
    expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2027-01-01" });
  });

  it.each([
    ["legacy heating costs", "Geleistete Vorauszahlungen", "0.00", "83.33", "1000.00", true],
    ["nonzero heating basis rounded to zero", "Geleistete Vorauszahlungen", "0.00", "0.00", "0.01", false],
    ["nonzero heating advance", "Geleistete Vorauszahlungen", "0.00", "83.33", "0.00", true],
    ["Bernd without heating", "Geleistete Vorauszahlungen", "0.00", "0.00", "0.00", false],
    ["split statement with unchanged heating zero", "Betriebskosten-Vorauszahlungen", "0.00", "0.00", "0.00", false],
    ["split statement reducing heating to zero", "Betriebskosten-Vorauszahlungen", "90.00", "0.00", "0.00", true],
    ["unchanged nonzero heating", "Geleistete Vorauszahlungen", "90.00", "90.00", "1080.00", true],
  ])("shows the proposal payload and every accepted value for %s", async (_case, label, currentHeating, heatingAmount, heatingBasis, showHeating) => {
    vi.mocked(api.getSettlement).mockResolvedValue({ ...finalized, lines: [{
      id: "advance-1", cost_entry_id: null, line_type: "ADVANCE_PAYMENT", cost_category_code: null,
      label,
      distribution_key: null, total_amount: null, distribution_base_total: null, distribution_base_share: null,
      time_share_days: null, time_share_total_days: null, amount: "1800.00", sort_order: 1, note: null,
    }] });
    fetchProposal.mockImplementation(async (_url: string, options?: RequestInit) => new Response(JSON.stringify(
      options?.method === "POST" ? { ...applied, advance_payment: "158.33", heating_advance_payment: heatingAmount }
        : { ...proposal, monthly_amount: "158.33", tenant_cost: "1900.00",
          current_heating_monthly_amount: currentHeating,
          heating_monthly_amount: heatingAmount, heating_tenant_cost: heatingBasis },
    ), { status: options?.method === "POST" ? 201 : 200 }));
    showProposal();
    const region = await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    await within(region).findByText("158,33 €");
    expect(region).toHaveTextContent("Betriebskosten-Vorauszahlung: 158,33 € monatlich");
    expect(region).toHaveTextContent("Grundlage Betriebskosten: 1.900,00 € Mieteranteil / 12 Monate");
    if (!showHeating) {
      expect(region).not.toHaveTextContent("Heizkosten-Vorauszahlung");
      expect(region).not.toHaveTextContent("Grundlage Heizkosten");
      expect(region).toHaveTextContent("Nur die Betriebskosten-Vorauszahlung wird geändert.");
    } else {
      expect(region).toHaveTextContent(`Heizkosten-Vorauszahlung: ${heatingAmount.replace(".", ",")} € monatlich (bisher ${currentHeating.replace(".", ",")} €)`);
      const formattedBasis = heatingBasis === "1000.00" ? "1.000,00" : heatingBasis === "1080.00" ? "1.080,00" : heatingBasis.replace(".", ",");
      expect(region).toHaveTextContent(`Grundlage Heizkosten: ${formattedBasis} € Mieteranteil / 12 Monate`);
      expect(region).toHaveTextContent("Beide Vorauszahlungen werden geändert.");
    }
    expect(region).toHaveTextContent("Betriebskosten-Vorauszahlung: 158,33 € monatlich (bisher 150,00 €)");
    accept();
    const status = await within(region).findByRole("status");
    expect(status).toHaveTextContent("Miethistorie ergänzt");
    expect(status).toHaveTextContent("Kaltmiete 725,00 €");
    expect(status).toHaveTextContent("Betriebskosten-Vorauszahlung 158,33 €");
    expect(status).toHaveTextContent(`Heizkosten-Vorauszahlung ${heatingAmount.replace(".", ",")} €`);
    expect(posts()).toHaveLength(1);
    expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2027-01-01" });
  });

  it("refetches the chosen date and updates previous amounts and the single-line mode", async () => {
    const pending = deferred<Response>();
    showProposal();
    const region = await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    await within(region).findByText("100,00 €");
    expect(region).toHaveTextContent("Nur die Betriebskosten-Vorauszahlung wird geändert.");
    fetchProposal.mockReturnValueOnce(pending.promise);
    date("2027-02-01");
    const button = screen.getByRole("button", { name: "Vorauszahlungen übernehmen" });
    expect(button).toBeDisabled();
    fireEvent.submit(button.closest("form")!);
    expect(posts()).toHaveLength(0);
    await waitFor(() => expect(fetchProposal).toHaveBeenLastCalledWith(
      "/api/settlements/run-1/advance-proposal?accept_from=2027-02-01", expect.anything(),
    ));
    await act(async () => pending.resolve(new Response(JSON.stringify({ ...proposal, accept_from: "2027-02-01",
      current_monthly_amount: "180.00", current_heating_monthly_amount: "90.00" }))));
    expect(region).toHaveTextContent("Betriebskosten-Vorauszahlung: 100,00 € monatlich (bisher 180,00 €)");
    expect(region).toHaveTextContent("Heizkosten-Vorauszahlung: 0,00 € monatlich (bisher 90,00 €)");
    expect(region).toHaveTextContent("Beide Vorauszahlungen werden geändert.");
    expect(button).toBeEnabled();
    date("2027-03-01");
    await waitFor(() => expect(button).toBeEnabled());
    expect(region).toHaveTextContent("Nur die Betriebskosten-Vorauszahlung wird geändert.");
    expect(region).not.toHaveTextContent("Heizkosten-Vorauszahlung");
    accept();
    await within(region).findByText(/Miethistorie ergänzt/);
    expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2027-03-01" });
  });

  it("keeps acceptance disabled when the returned proposal belongs to another date", async () => {
    showProposal(); await screen.findByText("100,00 €");
    fetchProposal.mockResolvedValueOnce(new Response(JSON.stringify(proposal)));
    date("2027-02-01");
    expect(await screen.findByRole("alert")).toHaveTextContent(/gewählten Datum/);
    const button = screen.getByRole("button", { name: "Vorauszahlungen übernehmen" });
    expect(button).toBeDisabled();
    fireEvent.submit(button.closest("form")!);
    expect(posts()).toHaveLength(0);
  });

  it("ignores a late proposal for an earlier acceptance date", async () => {
    const pending = deferred<Response>();
    showProposal(); await screen.findByText("100,00 €");
    fetchProposal.mockReturnValueOnce(pending.promise);
    date("2027-02-01");
    await waitFor(() => expect(fetchProposal).toHaveBeenCalledWith(
      "/api/settlements/run-1/advance-proposal?accept_from=2027-02-01", expect.anything(),
    ));
    date("2027-03-01");
    const button = screen.getByRole("button", { name: "Vorauszahlungen übernehmen" });
    await waitFor(() => expect(button).toBeEnabled());
    await act(async () => pending.resolve(new Response(JSON.stringify({ ...proposal, accept_from: "2027-02-01",
      current_heating_monthly_amount: "90.00" }))));
    expect(dateValue(screen.getByLabelText("Übernehmen ab", { exact: true }))).toBe("2027-03-01");
    expect(screen.getByText(/Nur die Betriebskosten-Vorauszahlung wird geändert/)).toBeVisible();
    expect(button).toBeEnabled();
  });

  it.each(["OWNER_ADMIN", "CLERK"])("offers basis, date and acceptance to %s without changing lease or snapshot", async (role) => {
    const leaseBefore = structuredClone(originalLease);
    showProposal(role);
    const region = await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    expect(await within(region).findByText("100,00 €")).toBeVisible();
    expect(region).toHaveTextContent("Betriebskosten-Vorauszahlung");
    expect(region).toHaveTextContent("1.200,00 €");
    expect(region).toHaveTextContent("12 Monate");
    expect(region).toHaveTextContent(/Kaltmiete.*gewählten Tag/);
    expect(dateValue(screen.getByLabelText("Übernehmen ab", { exact: true }))).toBe("2027-01-01");
    accept();
    expect(await screen.findByText(/Miethistorie ergänzt/)).toBeVisible();
    expect(region).toHaveTextContent("725,00 €");
    expect(region).toHaveTextContent("01.01.2027");
    expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2027-01-01" });
    expect(screen.getByRole("button", { name: "PDF herunterladen" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Korrekturabrechnung erstellen" })).toBeEnabled();
    expect(screen.getByText("original-snapshot")).toBeVisible();
    expect(screen.getByText("1.800,00 €")).toBeVisible();
    expect(api.getSettlement).toHaveBeenCalledTimes(1);
    expect(api.computeSettlement).not.toHaveBeenCalled();
    expect(api.finalizeSettlement).not.toHaveBeenCalled();
    expect(originalLease).toEqual(leaseBefore);
  });

  it.each(["READ_ONLY", "UNKNOWN"])("shows proposal without acceptance controls for %s", async (role) => {
    showProposal(role); expect(await screen.findByText("100,00 €")).toBeVisible();
    expect(screen.queryByLabelText("Übernehmen ab", { exact: true })).toBeNull();
    expect(screen.queryByRole("button", { name: "Vorauszahlungen übernehmen" })).toBeNull();
    expect(posts()).toHaveLength(0);
  });

  it.each([{ status: "draft" as const }, { superseded_by_id: "correction" }, { run_type: "OTHER" }])("never fetches/offers an ineligible run: %j", async (overrides) => {
    vi.mocked(api.getSettlement).mockResolvedValue({ ...finalized, ...overrides });
    showProposal(); await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: "Vorauszahlungsvorschlag" })).toBeNull();
    expect(fetchProposal).not.toHaveBeenCalled();
  });

  it("shows GET loading, visible failure and retry, not a zero proposal", async () => {
    const pending = deferred<Response>(); fetchProposal.mockReturnValueOnce(pending.promise);
    showProposal(); const region = await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    expect(within(region).getByRole("status")).toHaveTextContent("Wird geladen …");
    await act(async () => pending.resolve(new Response(JSON.stringify({ detail: "Vorschlag nicht verfügbar" }), { status: 409 })));
    expect(await within(region).findByRole("alert")).toHaveTextContent("Vorschlag nicht verfügbar");
    expect(region).not.toHaveTextContent("0,00 €");
    fireEvent.click(within(region).getByRole("button", { name: "Erneut laden" }));
    expect(await within(region).findByText("100,00 €")).toBeVisible();
  });

  it.each([403, 404, 409, 422, "network"])("retains proposal/date after POST %s and allows retry", async (failure) => {
    showProposal(); await screen.findByText("100,00 €"); date("2026-03-15");
    await waitFor(() => expect(screen.getByRole("button", { name: "Vorauszahlungen übernehmen" })).toBeEnabled());
    if (failure === "network") fetchProposal.mockRejectedValueOnce(new TypeError("Netzwerk nicht erreichbar"));
    else fetchProposal.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Serverprüfung fehlgeschlagen" }), { status: Number(failure) }));
    accept();
    expect(await screen.findByRole("alert")).toHaveTextContent(failure === "network" ? "Der Server ist nicht erreichbar." : "Serverprüfung fehlgeschlagen");
    expect(dateValue(screen.getByLabelText("Übernehmen ab", { exact: true }))).toBe("2026-03-15");
    expect(screen.getByText("100,00 €")).toBeVisible();
    await waitFor(() => expect(screen.getByRole("button", { name: "Vorauszahlungen übernehmen" })).toBeEnabled());
    accept(); await screen.findByText(/Miethistorie ergänzt/);
    expect(JSON.parse(posts()[1][1].body)).toEqual({ valid_from: "2026-03-15" });
  });

  it("rejects empty dates locally but permits historical dates", async () => {
    showProposal(); await screen.findByText("100,00 €"); date(""); accept();
    expect(await screen.findByRole("alert")).toHaveTextContent(/gültiges Datum/);
    expect(posts()).toHaveLength(0);
    date("2025-02-28");
    await waitFor(() => expect(screen.getByRole("button", { name: "Vorauszahlungen übernehmen" })).toBeEnabled());
    accept(); await screen.findByText(/Miethistorie ergänzt/);
    expect(JSON.parse(posts()[0][1].body)).toEqual({ valid_from: "2025-02-28" });
  });

  it.each(["2026-02-30", "0000-01-01", "10000-01-01"])("rejects an invalid or unrepresentable acceptance date %s", async (value) => {
    showProposal(); await screen.findByText("100,00 €"); date(value); accept();
    expect(await screen.findByRole("alert")).toHaveTextContent(/gültiges Datum/);
    expect(posts()).toHaveLength(0);
  });

  it("shows network GET errors and retries without inventing amounts", async () => {
    fetchProposal.mockRejectedValueOnce(new TypeError("Verbindung unterbrochen"));
    showProposal();
    const region = await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    expect(await within(region).findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
    expect(region).not.toHaveTextContent("0,00 €");
    expect(screen.queryByLabelText("Übernehmen ab")).toBeNull();
    fireEvent.click(within(region).getByRole("button", { name: "Erneut laden" }));
    expect(await within(region).findByText("100,00 €")).toBeVisible();
  });

  it("does not turn an unknown financial amount into zero", async () => {
    fetchProposal.mockResolvedValueOnce(new Response(JSON.stringify({ ...proposal, monthly_amount: "", tenant_cost: "", heating_monthly_amount: "", heating_tenant_cost: "" })));
    showProposal();
    const region = await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    expect(await within(region).findAllByText("Nicht verfügbar")).toHaveLength(2);
    expect(region).not.toHaveTextContent(/(?:Vorauszahlung:|Grundlage Betriebskosten:|Grundlage Heizkosten:) 0,00 €/);
  });

  it("disables date/submit and synchronously prevents double submissions", async () => {
    const pending = deferred<Response>();
    showProposal(); await screen.findByText("100,00 €"); fetchProposal.mockReturnValueOnce(pending.promise);
    const button = screen.getByRole("button", { name: "Vorauszahlungen übernehmen" });
    const form = button.closest("form")!;
    act(() => { fireEvent.submit(form); fireEvent.submit(form); });
    expect(posts()).toHaveLength(1); expect(button).toBeDisabled();
    expect(screen.getByLabelText("Übernehmen ab", { exact: true })).toBeDisabled();
    await act(async () => pending.resolve(new Response(JSON.stringify(applied), { status: 201 })));
    expect(await screen.findByText(/Miethistorie ergänzt/)).toBeVisible();
  });

  it("formats large decimal strings without losing cents", async () => {
    fetchProposal.mockResolvedValueOnce(new Response(JSON.stringify({ ...proposal, monthly_amount: "9007199254740993.01" })));
    showProposal(); expect(await screen.findByText("9.007.199.254.740.993,01 €")).toBeVisible();
  });

  it.each([["2026-02-28", "2026-03-01"], ["2024-02-28", "2024-02-29"], ["9999-12-31", ""]])("defaults next day after %s when representable", async (end, expected) => {
    vi.mocked(api.getSettlement).mockResolvedValue({ ...finalized, period_end: end });
    showProposal();
    expect(dateValue(await screen.findByLabelText("Übernehmen ab", { exact: true }))).toBe(expected);
    if (expected) {
      await screen.findByText("100,00 €");
      expect(fetchProposal).toHaveBeenCalledWith(`/api/settlements/run-1/advance-proposal?accept_from=${expected}`, expect.anything());
    } else {
      expect(fetchProposal).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Vorauszahlungen übernehmen" })).toBeDisabled();
    }
  });

  it("ignores late GET after navigation to a draft", async () => {
    const pending = deferred<Response>(); fetchProposal.mockReturnValueOnce(pending.promise);
    vi.mocked(api.getSettlement).mockResolvedValueOnce(finalized).mockResolvedValueOnce({ ...finalized, id: "run-2", status: "draft" });
    showProposal(); await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" });
    fireEvent.click(screen.getByRole("link", { name: "Andere Abrechnung" }));
    await screen.findByRole("button", { name: "Finalisieren" });
    await act(async () => pending.resolve(new Response(JSON.stringify(proposal))));
    expect(screen.queryByRole("region", { name: "Vorauszahlungsvorschlag" })).toBeNull();
  });

  it("ignores late POST on another finalized run", async () => {
    const pending = deferred<Response>();
    vi.mocked(api.getSettlement).mockResolvedValueOnce(finalized).mockResolvedValueOnce({ ...finalized, id: "run-2" });
    showProposal(); await screen.findByText("100,00 €"); fetchProposal.mockReturnValueOnce(pending.promise); accept();
    fireEvent.click(screen.getByRole("link", { name: "Andere Abrechnung" }));
    await waitFor(() => expect(fetchProposal).toHaveBeenCalledWith("/api/settlements/run-2/advance-proposal?accept_from=2027-01-01", expect.anything()));
    await screen.findByText("100,00 €");
    await act(async () => pending.resolve(new Response(JSON.stringify(applied), { status: 201 })));
    expect(screen.queryByText(/Miethistorie ergänzt/)).toBeNull();
    expect(screen.getByLabelText("Übernehmen ab", { exact: true })).toBeEnabled();
  });

  it("ignores an obsolete initial settlement response before fetching proposals", async () => {
    const pending = deferred<SettlementRun>();
    vi.mocked(api.getSettlement).mockReturnValueOnce(pending.promise).mockResolvedValueOnce({ ...finalized, id: "run-2", status: "draft" });
    showProposal();
    fireEvent.click(screen.getByRole("link", { name: "Andere Abrechnung" }));
    await screen.findByRole("button", { name: "Finalisieren" });
    await act(async () => pending.resolve(finalized));
    expect(screen.queryByRole("region", { name: "Vorauszahlungsvorschlag" })).toBeNull();
    expect(fetchProposal).not.toHaveBeenCalled();
  });

  it("ignores GET completion after unmount", async () => {
    const pending = deferred<Response>(); fetchProposal.mockReturnValueOnce(pending.promise);
    showProposal(); await screen.findByRole("region", { name: "Vorauszahlungsvorschlag" }); cleanup();
    await act(async () => pending.reject(new TypeError("Late GET failure")));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ignores completion after unmount", async () => {
    const pending = deferred<Response>(); showProposal(); await screen.findByText("100,00 €");
    fetchProposal.mockReturnValueOnce(pending.promise); accept(); cleanup();
    await act(async () => pending.reject(new TypeError("Late network failure")));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

const consumptionRows: ConsumptionSuggestion[] = [
  ["unit-1", "1", "30.0000", "130.0000"], ["unit-2", "2", "70.0000", "170.0000"],
].map(([unit_id, unit_label, consumption, end]) => ({
  unit_id, unit_label, consumption, meter_id: `meter-${unit_id}`, reason: null,
  start_reading: { id: `start-${unit_id}`, reading_date: "2025-01-01", value: "100.0000" },
  end_reading: { id: `end-${unit_id}`, reading_date: "2025-12-31", value: end },
}));
const consumptionDraft: SettlementRun = { ...finalized, status: "draft", snapshot_sha256: null,
  total_cost: null, balance: null, advance_payments_total: "0.00", finalized_at: null, finalized_by: null,
  period_start: "2025-01-01", period_end: "2025-12-31" };
async function showConsumption() {
  showProposal();
  fireEvent.click(await screen.findByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
  return screen.findByLabelText(/^Verbrauch \(1/);
}
describe("T31 meter consumption prefill", () => {
  it('normalizes both German advance amounts when saving the statement', async () => {
    const save = vi.spyOn(api, 'setAdvancePayments').mockResolvedValue({ ...consumptionDraft,
      advance_payments_total: '1080.00', heating_advance_payments_total: '1080.00' });
    showProposal();
    fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }));
    for (const field of ['Betriebskosten', 'Heizkosten']) {
      fireEvent.change(screen.getByLabelText(`${field}-Vorauszahlung (EUR)`), { target: { value: '1.080,00' } });
    }
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith('run-1', {
      advance_payments_total: '1080.00', heating_advance_payments_total: '1080.00',
    }));
  });

  it('opens the stored advance totals in German notation and sends only the total the user changed', async () => {
    const save = vi.spyOn(api, 'setAdvancePayments').mockResolvedValue({ ...consumptionDraft,
      advance_payments_total: '1250.50', heating_advance_payments_total: '1080.00' });
    vi.mocked(api.getSettlement).mockResolvedValueOnce({ ...consumptionDraft, advance_payments_total: '1250.50', heating_advance_payments_total: '80.00' });
    showProposal();
    fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }));
    expect(screen.getByLabelText('Betriebskosten-Vorauszahlung (EUR)')).toHaveValue('1.250,50');
    expect(screen.getByLabelText('Heizkosten-Vorauszahlung (EUR)')).toHaveValue('80,00');
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    expect(save).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Betriebskosten-Vorauszahlung (EUR)')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ändern' }));
    fireEvent.change(screen.getByLabelText('Heizkosten-Vorauszahlung (EUR)'), { target: { value: '1.080,00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith('run-1', { heating_advance_payments_total: '1080.00' }));
  });

  it.each([
    ['Betriebskosten', '1,080.00'], ['Betriebskosten', 'abc'],
    ['Heizkosten', '1,080.00'], ['Heizkosten', 'abc'],
  ])('rejects invalid %s advance %s locally with a German field error', async (field, value) => {
    const save = vi.spyOn(api, 'setAdvancePayments').mockResolvedValue(consumptionDraft);
    showProposal();
    fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }));
    const input = screen.getByLabelText(`${field}-Vorauszahlung (EUR)`);
    fireEvent.change(input, { target: { value } });
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      `Bitte geben Sie die ${field}-Vorauszahlung als gültigen EUR-Betrag ein.`,
    );
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveValue(value);
    expect(save).not.toHaveBeenCalled();
  });

  it('renders both component results and the overall balance in the existing € format', async () => {
    const labels = ['Betriebskosten abzüglich Vorauszahlungen', 'Heizkosten abzüglich Vorauszahlungen'];
    vi.mocked(api.getSettlement).mockResolvedValueOnce({ ...consumptionDraft, total_cost: '2900.00', balance: '20.00',
      advance_payments_total: '1800.00', heating_advance_payments_total: '1080.00',
      lines: labels.map((label, index) => ({ id: `partial-${index}`, cost_entry_id: null, line_type: 'SUBTOTAL',
        label, amount: index ? '-80.00' : '100.00', sort_order: index, cost_category_code: null,
        distribution_key: null, total_amount: null, distribution_base_total: null, distribution_base_share: null,
        time_share_days: null, time_share_total_days: null, note: 'Quelle: DERIVED' })) });
    showProposal();
    // A subtotal is a part of the result: it names its direction and has no sign (#1401, 2026-12-25).
    expect((await screen.findByText(labels[0])).closest('tr')).toHaveTextContent('Nachzahlung 100,00 €');
    expect(screen.getByText(labels[1]).closest('tr')).toHaveTextContent('Guthaben 80,00 €');
    expect(screen.getByText(labels[1]).closest('tr')).not.toHaveTextContent('-');
    expect(screen.getByText('1.080,00 €')).toBeVisible();
    expect(screen.getByText('20,00 €')).toBeVisible();
  });

  it('keeps Bernd on one advance block without heating costs or advances', async () => {
    vi.mocked(api.getSettlement).mockResolvedValueOnce({ ...consumptionDraft,
      advance_payments_total: '1440.00', heating_advance_payments_total: '0.00', total_cost: '970.00', balance: '-470.00',
      lines: [{ id: 'advance', cost_entry_id: null, line_type: 'ADVANCE_PAYMENT',
        label: 'Geleistete Vorauszahlungen', amount: '1440.00', sort_order: 0,
        cost_category_code: null, distribution_key: null, total_amount: null,
        distribution_base_total: null, distribution_base_share: null,
        time_share_days: null, time_share_total_days: null, note: 'Quelle: MANUAL' }] });
    vi.mocked(api.listCostEntries).mockResolvedValueOnce([]);
    showProposal();
    expect(await screen.findAllByText('Geleistete Vorauszahlungen')).toHaveLength(2);
    expect(screen.queryByText('Heizkosten-Vorauszahlungen')).toBeNull();
    expect(screen.queryByText('Betriebskosten abzüglich Vorauszahlungen')).toBeNull();
  });

  it('changes only the heating total and preserves the operating derived source', async () => {
    const run = { ...consumptionDraft, advance_payments_total: '1800.00', advance_payments_source: 'DERIVED',
      heating_advance_payments_total: '1080.00', heating_advance_payments_source: 'DERIVED' };
    vi.mocked(api.getSettlement).mockResolvedValueOnce(run);
    const save = vi.spyOn(api, 'setAdvancePayments').mockResolvedValue({ ...run,
      heating_advance_payments_total: '1000.00', heating_advance_payments_source: 'MANUAL' });
    showProposal();
    fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }));
    fireEvent.change(screen.getByLabelText('Heizkosten-Vorauszahlung (EUR)'), { target: { value: '1000,00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith('run-1', { heating_advance_payments_total: '1000.00' }));
    await waitFor(() => expect(screen.getByText('Heizkosten-Vorauszahlungen').closest('tr')).toHaveTextContent('(Manuell)'));
    expect(screen.getByText('Vorauszahlungen', { exact: true }).closest('tr')).toHaveTextContent('(Aus Zahlungen ermittelt)');
  });

  it('keeps an unchanged unknown operating total when entering heating advances', async () => {
    const run = { ...consumptionDraft, advance_payments_total: null };
    vi.mocked(api.getSettlement).mockResolvedValueOnce(run);
    const save = vi.spyOn(api, 'setAdvancePayments').mockResolvedValue({ ...run, heating_advance_payments_total: '90.00' });
    showProposal();
    fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }));
    fireEvent.change(screen.getByLabelText('Heizkosten-Vorauszahlung (EUR)'), { target: { value: '90.00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith('run-1', { heating_advance_payments_total: '90.00' }));
  });

  it("shows excluded payments as a notice without a second financial amount", async () => {
    const notice = "Nicht angerechnet: Zahlungen außerhalb des Mietverhältnisses: 1.234,56 €";
    vi.mocked(api.getSettlement).mockResolvedValueOnce({ ...consumptionDraft, lines: [{
      id: "notice", cost_entry_id: null, line_type: "SUBTOTAL", label: notice, amount: "0.00", sort_order: 0,
      cost_category_code: null, distribution_key: null, total_amount: null,
      distribution_base_total: null, distribution_base_share: null,
      time_share_days: null, time_share_total_days: null, note: null,
    }] });
    await showConsumption();
    const row = (await screen.findByText(notice)).closest("tr")!;
    expect(row).toHaveTextContent(notice);
    expect(row).not.toHaveTextContent("0,00 €");
  });
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSettlement).mockReset().mockResolvedValue(structuredClone(consumptionDraft));
    vi.mocked(api.listCostEntries).mockResolvedValue([createCostEntry({ tenant_distribution_key: "VERBRAUCH" })]);
    vi.mocked(api.listUnits).mockResolvedValue([
      { id: "unit-1", number: "1", location: "EG" }, { id: "unit-2", number: "2", location: "OG" },
    ] as never);
    vi.mocked(api.getConsumptionSuggestions).mockReset().mockResolvedValue(structuredClone(consumptionRows));
    vi.mocked(api.computeSettlement).mockResolvedValue(structuredClone(consumptionDraft));
  });
  it.each([["VERBRAUCH", "Verbrauch"], ["WOHNFLAECHE", "Fläche"], ["BEHEIZTE_FLAECHE", "Beheizte Fläche"], ["EINHEIT", "Einheiten"], ["PERSONENZAHL", "Personen"], ["EXTERNE_ABRECHNUNG", "Extern"], ["MANUELLER_BETRAG", "Manuell"]])("renders canonical key %s as %s", async (key, label) => {
    vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, total_cost: "30.00", balance: "30.00", lines: [{
      id: "line", cost_entry_id: "water", line_type: "COST", cost_category_code: "KALTWASSER", label: "Kaltwasser",
      distribution_key: key, total_amount: "100.00", distribution_base_total: "100.000000", distribution_base_share: "30.000000",
      time_share_days: 365, time_share_total_days: 365, amount: "30.00", sort_order: 0, note: "",
    }] });
    showProposal();
    expect(await screen.findByRole("cell", { name: label })).toBeVisible();
  });
  it("prefills every authorized unit and explains the actual reading basis", async () => {
    const first = await showConsumption();
    await waitFor(() => expect(first).toHaveValue("30,0000"));
    expect(screen.getByLabelText("Verbrauch (1 EG)")).toBe(first);
    expect(screen.getByLabelText("Verbrauch (2 OG)")).toHaveValue("70,0000");
    expect(screen.getAllByText(/Zählerbasis:/)).toHaveLength(2);
    expect(api.getConsumptionSuggestions).toHaveBeenCalledWith("run-1");
  });
  it("explains the property-year basis for manual consumption and persons in a clipped run", async () => {
    vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, period_end: "2025-09-30" });
    vi.mocked(api.listCostEntries).mockResolvedValue([
      createCostEntry({ tenant_distribution_key: "VERBRAUCH" }),
      createCostEntry({ id: "persons", tenant_distribution_key: "PERSONENZAHL" }),
    ]);
    await showConsumption();
    expect(screen.getByText("Verbrauch der Einheit im gesamten Objekt-Abrechnungsjahr eingeben, auch bei gekürztem Mietzeitraum." )).toBeVisible();
    expect(screen.getByText("Personenzahlen und Leerstand in der Haushaltshistorie jeder Einheit pflegen. Die Abrechnung verwendet die gespeicherten Personentage." )).toBeVisible();
  });
  it("shows a day fallback reason alongside the actual meter basis", async () => {
    vi.mocked(api.getConsumptionSuggestions).mockResolvedValue(consumptionRows.map(row => ({
      ...row, reason: "Zwischenablesung fehlt: Aufteilung des Einheitsverbrauchs nach Tagen.",
    })));
    await showConsumption();
    expect(await screen.findAllByText(/Zwischenablesung fehlt:/)).toHaveLength(2);
  });
  it("does not echo automatic prefill as manual input", async () => {
    const first = await showConsumption();
    await waitFor(() => expect(first).toHaveValue("30,0000"));
    fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", {
      heating_inputs: [], external_amounts: [], manual_amounts: [], unit_metrics: [],
    }));
  });
  it("sends an explicitly entered manual zero and no automatic peer value", async () => {
    const first = await showConsumption();
    await waitFor(() => expect(first).toHaveValue("30,0000"));
    fireEvent.change(first, { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledWith("run-1", {
      heating_inputs: [], external_amounts: [], manual_amounts: [], unit_metrics: [{ unit_id: "unit-1", consumption: "0", person_count: null }],
    }));
  });
  it("keeps a cleared consumption field visible", async () => {
    const first = await showConsumption();
    fireEvent.change(first, { target: { value: "9" } });
    fireEvent.change(first, { target: { value: "" } });
    expect(screen.getByLabelText(/^Verbrauch \(1/)).toBeVisible();
    expect(screen.getByLabelText(/^Verbrauch \(1/)).toHaveValue("");
  });
  it("shows source loading failures and retries without inventing zero", async () => {
    vi.mocked(api.getConsumptionSuggestions).mockRejectedValueOnce(new ApiError(403, "Zählerbasis gesperrt"));
    await showConsumption();
    expect(await screen.findByRole("alert")).toHaveTextContent("Zählerbasis gesperrt");
    expect(screen.getByRole("button", { name: "Berechnen" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Zählerbasis erneut laden" }));
    await waitFor(() => expect(screen.getByLabelText(/^Verbrauch \(1/)).toHaveValue("30,0000"));
    expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled();
  });
  it("ignores an obsolete meter response after switching settlement", async () => {
    const pending = deferred<ConsumptionSuggestion[]>();
    vi.mocked(api.getSettlement).mockResolvedValueOnce(structuredClone(consumptionDraft))
      .mockResolvedValueOnce({ ...consumptionDraft, id: "run-2" });
    vi.mocked(api.getConsumptionSuggestions).mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(consumptionRows.map(row => ({ ...row, consumption: "5.0000" })));
    showProposal();
    await waitFor(() => expect(api.getConsumptionSuggestions).toHaveBeenCalledWith("run-1"));
    fireEvent.click(screen.getByRole("link", { name: "Andere Abrechnung" }));
    fireEvent.click(await screen.findByRole("button", { name: "Strukturierte Eingaben anzeigen" }));
    await waitFor(() => expect(screen.getByLabelText(/^Verbrauch \(1/)).toHaveValue("5,0000"));
    await act(async () => pending.resolve(structuredClone(consumptionRows)));
    expect(screen.getByLabelText(/^Verbrauch \(1/)).toHaveValue("5,0000");
    expect(api.getConsumptionSuggestions).toHaveBeenLastCalledWith("run-2");
  });
  it("does not set meter source errors after unmount", async () => {
    const pending = deferred<ConsumptionSuggestion[]>();
    vi.mocked(api.getConsumptionSuggestions).mockReturnValueOnce(pending.promise);
    showProposal();
    await waitFor(() => expect(api.getConsumptionSuggestions).toHaveBeenCalledWith("run-1"));
    cleanup();
    await act(async () => pending.reject(new ApiError(403, "Late source failure")));
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("retains an explicit manual zero after a failed calculation and retries it", async () => {
    vi.mocked(api.computeSettlement).mockRejectedValueOnce(new ApiError(422, "Ablesungen prüfen"));
    const first = await showConsumption();
    fireEvent.change(first, { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ablesungen prüfen");
    expect(first).toHaveValue("0");
    fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
    await waitFor(() => expect(api.computeSettlement).toHaveBeenCalledTimes(2));
    expect(api.computeSettlement).toHaveBeenLastCalledWith("run-1", {
      heating_inputs: [], external_amounts: [], manual_amounts: [], unit_metrics: [{ unit_id: "unit-1", consumption: "0", person_count: null }],
    });
  });
  it.each(["OWNER_ADMIN", "CLERK", "READ_ONLY"])("offers bank-account correction only to the administrator (%s)", async role => {
    vi.mocked(api.getConsumptionSuggestions).mockRejectedValueOnce(new ApiError(409, "Konto nicht zugeordnet", "SCOPE_ACCOUNT_UNCLASSIFIED"));
    showProposal(role);
    const notice = await screen.findByRole("alert");
    const link = within(notice).queryByRole("link", { name: "Zu den Bankkonten" });
    if (role === "OWNER_ADMIN") expect(link).toHaveAttribute("href", "/bankkonten");
    else expect(link).toBeNull();
  });

  it.each(["OWNER_ADMIN", "CLERK"])("offers Bestand prüfen only to the administrator (%s)", async role => {
    vi.mocked(api.getConsumptionSuggestions).mockRejectedValueOnce(new ApiError(409, "Bestand unvollständig", "SCOPE_INPUTS_UNCLASSIFIED"));
    showProposal(role);
    const notice = await screen.findByRole("alert");
    expect(notice).toHaveTextContent("Bestand unvollständig");
    const link = within(notice).queryByRole("link", { name: "Bestand prüfen" });
    if (role === "OWNER_ADMIN") expect(link).toHaveAttribute("href", "/berechtigungen/bestand");
    else expect(link).toBeNull();
  });

  it("focuses the review basis field for incomplete financial inputs", async () => {
    vi.mocked(api.computeSettlement).mockRejectedValueOnce(new ApiError(409, "Daten unvollständig", "financial_inputs_incomplete"));
    showProposal();
    fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
    fireEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Zur Datengrundlage" }));
    expect(screen.getByLabelText("Grundlage der Prüfung")).toHaveFocus();
  });

  it("hides draft write actions and the finalisation note from read-only users", async () => {
    showProposal("READ_ONLY");
    await screen.findByRole("region", { name: "Abrechnungskontext" });
    for (const name of ["Ändern", "Aus Zahlungen ableiten", "Strukturierte Eingaben anzeigen", "Berechnen", "Vorschau", "Finalisieren", "Entwurf löschen"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.queryByRole("region", { name: "Datengrundlage bestätigen" })).toBeNull();
    expect(screen.queryByText(/Berechnen speichert die Berechnung/)).toBeNull();
  });

  describe("a draft that cannot be finalized (#553)", () => {
    const refusal = "Das Bankkonto „Girokonto“ hat noch keinen Abrechnungskreis. Ordnen Sie ihm unter „Bankkonten“ "
      + "einen Abrechnungskreis zu (nur Inhaber/Admin); danach kann dieser Abrechnungskreis berechnet werden.";
    const actions = () => screen.getByRole("group", { name: "Abrechnung bearbeiten" });
    it("names the blocker beside the disabled buttons without opening the structured inputs", async () => {
      vi.mocked(api.getConsumptionSuggestions).mockRejectedValueOnce(new ApiError(409, refusal, "SCOPE_ACCOUNT_UNCLASSIFIED"));
      showProposal();
      const notice = await screen.findByRole("alert");
      expect(notice).toHaveTextContent(refusal);
      expect(notice).toHaveTextContent("Berechnen, Vorschau und Finalisieren");
      expect(actions()).toContainElement(notice);
      for (const name of ["Berechnen", "Vorschau", "Finalisieren"]) {
        expect(within(actions()).getByRole("button", { name })).toBeDisabled();
      }
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      fireEvent.click(within(notice).getByRole("button", { name: "Zählerbasis erneut laden" }));
      await waitFor(() => expect(within(actions()).getByRole("button", { name: "Finalisieren" })).toBeEnabled());
      expect(screen.queryByRole("alert")).toBeNull();
    });
    it("names the blocker of a refused finalize beside the buttons and stays a draft", async () => {
      vi.mocked(api.finalizeSettlement).mockRejectedValueOnce(new ApiError(409, refusal, "SCOPE_ACCOUNT_UNCLASSIFIED"));

      showProposal();
      const finalize = await screen.findByRole("button", { name: "Finalisieren" });
      await waitFor(() => expect(finalize).toBeEnabled());
      fireEvent.click(finalize);
      await confirmInApp("Finalisieren");
      expect(await within(actions()).findByRole("alert")).toHaveTextContent(refusal);
      expect(within(actions()).getByRole("link", { name: "Zu den Bankkonten" })).toHaveAttribute("href", "/bankkonten");
      expect(screen.getAllByRole("alert")).toHaveLength(1);
      expect(screen.getByText("Entwurf")).toBeVisible();
      expect(screen.getByRole("button", { name: "Finalisieren" })).toBeEnabled();
    });
  });
});

it('shows the frozen owner vacancy result directly without deriving a remainder', async () => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...finalized, vacancy_attribution: [
    { unit_number: '2', cost_label: 'Gartenpflege', days: 59, person_days: 59, amount: '56.34' },
  ] } as SettlementRun);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  render(<ConfirmProvider><AuthCtx.Provider value={auth('OWNER_ADMIN')}><MemoryRouter initialEntries={['/abrechnungen/run-1']}>
    <Routes><Route path='/abrechnungen/:runId' element={<SettlementDetailPage />} /></Routes>
  </MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
  const section = await screen.findByRole('region', { name: 'Leerstand – Eigentümeranteile' });
  expect(section).toHaveTextContent('Einheit 2');
  expect(section).toHaveTextContent('59 Personentage');
  expect(section).toHaveTextContent('56,34');
  expect(section).toHaveTextContent('€');
});

it("keeps the departing tenant's saved share and evidence together and returns focus to the charge", async () => {
  const line: SettlementLine = { id: "insurance-line", cost_entry_id: "insurance", line_type: "COST", cost_category_code: null,
    label: "Versicherung", distribution_key: "WOHNFLAECHE", total_amount: "3650.00", distribution_base_total: "100", distribution_base_share: "100",
    time_share_days: 273, time_share_total_days: 365, amount: "2730.00", sort_order: 1, note: null };
  const draft: SettlementRun = { ...finalized, status: "draft", period_start: "2025-01-01", period_end: "2025-09-30", total_cost: "2730.00", balance: "2730.00", lines: [line] };
  const longName = "Wohnanlage mit sehr langem Namen an der südlichen Grundstücksgrenze";
  vi.mocked(api.getSettlement).mockResolvedValue(draft);
  vi.mocked(api.listProperties).mockResolvedValue([{ id: draft.property_id, name: longName }] as never);
  vi.mocked(api.listUnits).mockResolvedValue([{ id: "unit-1", number: "Wohnung 1", property_id: draft.property_id }] as never);
  vi.mocked(api.listLeases).mockResolvedValue([{ ...originalLease, valid_to: "2025-09-30" }, { ...originalLease, id: "lease-2", tenant_profile_id: "tenant-2", valid_from: "2025-10-01" }]);
  vi.mocked(api.listTenantProfiles).mockResolvedValue([{ id: "tenant-1", person_id: "person-1" }, { id: "tenant-2", person_id: "person-2" }] as never);
  vi.mocked(api.listPersons).mockResolvedValue([{ id: "person-1", first_name: "Anna", last_name: "Beispiel" }, { id: "person-2", first_name: "Anne", last_name: "Beispiel" }] as never);
  const cost = createCostEntry({ id: "insurance", gross_amount: "3650.00" });
  vi.mocked(api.listCostEntries).mockResolvedValue([cost]);
  vi.spyOn(api, "getCostEntry").mockResolvedValue(cost);
  vi.spyOn(api, "listInvoiceDocuments").mockResolvedValue([{ id: "document", cost_entry_id: cost.id, original_filename: "Versicherung-2025.pdf", version: 1, status: "active" }] as never);

  vi.mocked(api.finalizeSettlement).mockClear().mockResolvedValue({ ...draft, status: "finalized" });
  const view = showProposal();
  const context = await screen.findByRole("region", { name: "Abrechnungskontext" });
  expect(context).toHaveTextContent("Anna Beispiel"); expect(context).not.toHaveTextContent("Anne Beispiel");
  expect(context).toHaveTextContent(longName); expect(context).toHaveTextContent("Wohnung 1");
  expect(context).toHaveTextContent("01.01.2025 bis 30.09.2025");
  const saved = screen.getByRole("region", { name: "Gespeicherte Berechnung" });
  expect(saved).toHaveTextContent("3.650,00 €"); expect(saved).toHaveTextContent("273 / 365 Tage"); expect(saved).toHaveTextContent("2.730,00 €");
  const trigger = within(saved).getByRole("button", { name: "Kostenposition und Beleg ansehen" });
  fireEvent.click(trigger);
  const evidence = await screen.findByRole("region", { name: "Kostenposition und Beleg" });
  const receipt = await within(evidence).findByRole("link", { name: "Versicherung-2025.pdf" });
  expect(receipt).toBeVisible();
  // `FileName` splits the name into two elements, between which Chromium puts a space into the link's name.
  expect(receipt).toHaveAttribute("aria-label", "Versicherung-2025.pdf");
  expect(evidence).toHaveTextContent("3.650,00 €"); expect(evidence).toHaveTextContent("273 / 365 Tage");
  const back = within(evidence).getByRole("button", { name: "Zurück zur Kostenaufstellung" });
  fireEvent.click(back); expect(trigger).toHaveFocus();
  expect(screen.queryByRole("region", { name: "Kostenposition und Beleg" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Finalisieren" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Abrechnung für Anna Beispiel, Wohnung 1, 01.01.2025 bis 30.09.2025 finalisieren?");
  expect(screen.getByRole("dialog")).toHaveTextContent("unveränderbar");
  await confirmInApp("Abbrechen");
  expect(api.finalizeSettlement).not.toHaveBeenCalled(); expect(saved).toHaveTextContent("2.730,00 €");
  fireEvent.click(screen.getByRole("button", { name: "Finalisieren" }));
  await confirmInApp("Finalisieren");
  await screen.findByRole("region", { name: "Abrechnungsergebnis" });
  vi.mocked(api.getSettlement).mockResolvedValue({ ...draft, status: "finalized" });
  view.unmount(); showProposal();
  expect(await screen.findByRole("region", { name: "Abrechnungsergebnis" })).toHaveTextContent("2.730,00 €");
});

// The label of the result carries its direction (Nachzahlung, Guthaben), so its amount is shown without a sign.
it.each([
  ["-144.60", "Guthaben", "144,60 €"], ["144.60", "Nachzahlung", "144,60 €"], ["0.00", "Ergebnis", "0,00 €"], ["-0.01", "Guthaben", "0,01 €"],
])("shows the result %s as %s %s, in the statement and in its preview, without a sign", async (balance, label, shown) => {
  const result = { ...consumptionDraft, total_cost: "2015.40", balance } as SettlementRun;
  vi.mocked(api.getSettlement).mockResolvedValue(result);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.mocked(api.previewSettlement).mockResolvedValue(result);
  showProposal();
  const stored = (await screen.findByRole("rowheader", { name: label })).closest("tr")!;
  expect(stored).toHaveTextContent(`${label}${shown}`);
  expect(stored).not.toHaveTextContent("-");
  fireEvent.click(await screen.findByRole("button", { name: "Vorschau" }));
  const preview = within(await screen.findByRole("region", { name: "Vorschau (nicht gespeichert)" }));
  const previewed = preview.getByRole("rowheader", { name: label }).closest("tr")!;
  expect(previewed).toHaveTextContent(`${label}${shown}`);
  expect(previewed).not.toHaveTextContent("-");
});

// The „Zusammenfassung“ reads like the „Übersicht“: the result row is labelled by its direction and has no sign, a subtotal names its
// direction, the advance payments are plain amounts and keep theirs; zero has no direction.
it.each([
  ["-144.60", "-600.00", "Guthaben", "144,60 €", "Guthaben 600,00 €"],
  ["144.60", "120.00", "Nachzahlung", "144,60 €", "Nachzahlung 120,00 €"],
  ["0.00", "0.00", "Ergebnis", "0,00 €", "0,00 €"],
])("shows the summary of a statement with the result %s and the subtotal %s by their direction, without a sign", async (balance, subtotal, word, amount, part) => {
  const line = (id: string, line_type: string, label: string, value: string, note: string | null = null): SettlementLine => ({
    id, cost_entry_id: null, line_type, cost_category_code: null, label, distribution_key: null, total_amount: null, distribution_base_total: null,
    distribution_base_share: null, time_share_days: null, time_share_total_days: null, amount: value, sort_order: 1, note,
  });
  vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, total_cost: "2015.40", balance, lines: [
    line("advance", "ADVANCE_PAYMENT", "Geleistete Vorauszahlungen", "1800.00", "Quelle: manual"),
    line("part", "SUBTOTAL", "Betriebskosten abzüglich Vorauszahlungen", subtotal, "Quelle: manual"),
    line("balance", "BALANCE", balance.startsWith("-") ? "Guthaben" : "Nachzahlung", balance),
  ] });
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();
  const summary = within(await screen.findByRole("table", { name: "Zusammenfassung" }));
  expect(summary.getByRole("row", { name: `Geleistete Vorauszahlungen 1.800,00 €` })).toBeVisible();
  expect(summary.getByRole("row", { name: `Betriebskosten abzüglich Vorauszahlungen ${part}` })).toBeVisible();
  expect(summary.getByRole("row", { name: `${word} ${amount}` })).toBeVisible();
  // A value of a key/value table starts beside its label; only a column of numbers is aligned to the end.
  expect(summary.getByRole("row", { name: `${word} ${amount}` }).querySelector("td.numeric")).toBeNull();
});

it("clears preview and evidence when a different draft opens, including a refused lookup", async () => {
  const line: SettlementLine = { id: "", cost_entry_id: "old-cost", line_type: "COST", cost_category_code: null,
    label: "Nur alter Entwurf", distribution_key: "WOHNFLAECHE", total_amount: "25.00", distribution_base_total: "100", distribution_base_share: "100",
    time_share_days: 273, time_share_total_days: 365, amount: "25.00", sort_order: 1, note: null };
  const first: SettlementRun = { ...finalized, status: "draft", lines: [] };
  const next: SettlementRun = { ...first, id: "run-2", tenant_profile_id: "tenant-2", lines: [] };
  vi.mocked(api.getSettlement).mockResolvedValueOnce(first).mockResolvedValueOnce(next);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.mocked(api.previewSettlement).mockResolvedValue({ ...first, lines: [line] });
  const source = deferred<CostEntry>();
  vi.spyOn(api, "getCostEntry").mockReturnValue(source.promise);
  vi.spyOn(api, "listInvoiceDocuments").mockResolvedValue([]);
  showProposal();
  fireEvent.click(await screen.findByRole("button", { name: "Vorschau" }));
  const preview = await screen.findByRole("region", { name: "Vorschau (nicht gespeichert)" });
  fireEvent.click(within(preview).getByRole("button", { name: "Kostenposition und Beleg ansehen" }));
  expect(screen.getByRole("region", { name: "Kostenposition und Beleg" })).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: "Andere Abrechnung" }));
  await screen.findByRole("region", { name: "Gespeicherte Berechnung" });
  await act(async () => source.resolve(createCostEntry({ id: "old-cost", document_number: "Alter Beleg" })));
  expect(screen.queryByText("Nur alter Entwurf")).toBeNull();
  expect(screen.queryByText("Alter Beleg")).toBeNull();
  expect(screen.queryByRole("region", { name: "Kostenposition und Beleg" })).toBeNull();
  vi.mocked(api.previewSettlement).mockResolvedValue({ ...next, lines: [{ ...line, cost_entry_id: "new-cost", label: "Neuer Entwurf" }] });
  vi.mocked(api.getCostEntry).mockRejectedValueOnce(new ApiError(403, "Verweigert"));
  fireEvent.click(screen.getByRole("button", { name: "Vorschau" }));
  fireEvent.click(await screen.findByRole("button", { name: "Kostenposition und Beleg ansehen" }));
  const evidence = screen.getByRole("region", { name: "Kostenposition und Beleg" });
  expect(await within(evidence).findByRole("alert")).toHaveTextContent("konnten nicht geladen werden");
  expect(within(evidence).queryByRole("link")).toBeNull();
  expect(within(evidence).queryByText("Alter Beleg")).toBeNull();
  fireEvent.click(within(evidence).getByRole("button", { name: "Zurück zur Kostenaufstellung" }));
  expect(screen.getByRole("button", { name: "Kostenposition und Beleg ansehen" })).toHaveFocus();
});

it.each(["user_id", "organization_id", "role"] as const)("drops the preview when %s changes on the same route", async field => {
  const draft = { ...finalized, status: "draft" as const, lines: [] };
  vi.mocked(api.getSettlement).mockResolvedValue(draft);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.mocked(api.previewSettlement).mockResolvedValue(draft);
  const initial = auth("OWNER_ADMIN");
  const page = (identity: typeof initial) => (
    <AuthCtx.Provider value={identity}>
      <MemoryRouter initialEntries={["/abrechnungen/run-1"]}>
        <Routes><Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} /></Routes>
      </MemoryRouter>
    </AuthCtx.Provider>
  );
  const view = render(page(initial));
  fireEvent.click(await screen.findByRole("button", { name: "Vorschau" }));
  await screen.findByRole("region", { name: "Vorschau (nicht gespeichert)" });
  view.rerender(page({ ...initial, session: { ...initial.session, [field]: field === "role" ? "CLERK" : "another" } }));
  await screen.findByRole("region", { name: "Abrechnungskontext" });
  expect(screen.queryByRole("region", { name: "Vorschau (nicht gespeichert)" })).toBeNull();
});


it("keeps the PDF and hides correction for a read-only user", async () => {
  vi.mocked(api.getSettlement).mockResolvedValue(finalized);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.spyOn(api, "getAdvanceProposal").mockResolvedValue(proposal);
  vi.mocked(getMailDispatch).mockResolvedValueOnce({ recipients: [], blocker: null, attempts: [{ id: "email-1", person_id: "old-recipient", email: "example@example.test", status: "accepted", created_at: "2027-01-01T10:00:00Z", completed_at: "2027-01-01T10:00:00Z" }] });
  showProposal("READ_ONLY");
  expect(await screen.findByRole("button", { name: "PDF herunterladen" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Korrekturabrechnung erstellen" })).toBeNull();
  await screen.findByRole("link", { name: "Versand-PDF öffnen" });
  for (const cell of document.querySelectorAll(".settlement-journey .data-table:has(thead) td")) expect(cell).toHaveAttribute("data-label", expect.stringMatching(/\S/));
});

it("labels the cost and summary tables, closes open evidence on recalculation and focuses the costs", async () => {
  const line: SettlementLine = { id: "cost", cost_entry_id: "insurance", line_type: "COST", cost_category_code: null,
    label: "Versicherung", distribution_key: "WOHNFLAECHE", total_amount: "120.00", distribution_base_total: "100", distribution_base_share: "100",
    time_share_days: 365, time_share_total_days: 365, amount: "120.00", sort_order: 1, note: null };
  const draft: SettlementRun = { ...consumptionDraft, lines: [line, { ...line, id: "balance", cost_entry_id: null, line_type: "BALANCE", label: "Saldo" }] };
  vi.mocked(api.getSettlement).mockResolvedValue(draft);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.spyOn(api, "getCostEntry").mockResolvedValue(createCostEntry({ id: "insurance" }));
  vi.spyOn(api, "listInvoiceDocuments").mockResolvedValue([]);
  const pending = deferred<SettlementRun>();
  vi.mocked(api.computeSettlement).mockReturnValueOnce(pending.promise);
  vi.mocked(api.previewSettlement).mockResolvedValue(draft);
  showProposal();
  const saved = await screen.findByRole("region", { name: "Gespeicherte Berechnung" });
  const trigger = within(saved).getByRole("button", { name: "Kostenposition und Beleg ansehen" });
  fireEvent.click(trigger);
  const evidence = await screen.findByRole("region", { name: "Kostenposition und Beleg" });
  await within(evidence).findByText("Keine Belege verknüpft.");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(screen.queryByRole("region", { name: "Kostenposition und Beleg" })).toBeNull();
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  await act(async () => pending.resolve({ ...draft, lines: [{ ...line, label: "Versicherung neu" }, draft.lines[1]] }));
  expect(within(saved).getByText("Versicherung neu")).toBeVisible();
  expect(within(saved).getByRole("heading", { name: "Kostenaufstellung" })).toHaveFocus();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau" }));
  const preview = await screen.findByRole("region", { name: "Vorschau (nicht gespeichert)" });
  for (const cell of document.querySelectorAll(".settlement-journey .data-table:has(thead) td")) expect(cell).toHaveAttribute("data-label", expect.stringMatching(/\S/));
  fireEvent.click(within(preview).getByRole("button", { name: "Kostenposition und Beleg ansehen" }));
  await within(await screen.findByRole("region", { name: "Kostenposition und Beleg" })).findByText("Keine Belege verknüpft.");
  vi.mocked(api.previewSettlement).mockResolvedValueOnce({ ...draft, lines: [{ ...line, label: "Vorschau neu" }, draft.lines[1]] });
  fireEvent.click(screen.getByRole("button", { name: "Vorschau" }));
  expect(await within(preview).findByText("Vorschau neu")).toBeVisible();
  expect(screen.queryByRole("region", { name: "Kostenposition und Beleg" })).toBeNull();
  expect(within(preview).getByRole("heading", { name: "Kostenaufstellung" })).toHaveFocus();
});

it.each([
  ["correction", "CLERK", true],
  ["consumption-blocked", "CLERK", true],
  ["first", "CLERK", false],
  ["finalized", "CLERK", false],
  ["correction", "READER", false],
  ["alone", "OWNER_ADMIN", false],
  ["WEG", "OWNER_ADMIN", false],
] as const)("offers joint finalization on a %s statement for %s only when eligible", async (kind, role, visible) => {
  const run: SettlementRun = { ...finalized, status: kind === "finalized" ? "finalized" : "draft",
    run_type: kind === "WEG" ? "WEG" : "BK_MIETER" };
  vi.mocked(api.getSettlement).mockResolvedValue(run);
  const cost = createCostEntry({ tenant_distribution_key: "MANUELLER_BETRAG" });
  const extras = { manual_amounts: [{ cost_entry_id: cost.id, unit_id: run.unit_id!, amount: "80.00" }],
    external_amounts: [], unit_metrics: [] };
  const costs = [cost];
  if (kind === "consumption-blocked") {
    costs.push(createCostEntry({ id: "metered", tenant_distribution_key: "VERBRAUCH" }));
    vi.mocked(api.getConsumptionSuggestions).mockRejectedValueOnce(new ApiError(403, "Zählerbasis gesperrt"));
  }
  vi.mocked(api.listCostEntries).mockResolvedValue(costs);
  vi.mocked(api.listSettlements).mockResolvedValue([
    run, { ...finalized, id: "original", extra_inputs: extras, superseded_by_id: kind === "first" ? null : run.id },
    { ...run, id: "second", period_start: kind === "alone" ? "2027-01-01" : run.period_start },
    { ...finalized, id: "previous", extra_inputs: kind === "alone" ? undefined : extras, superseded_by_id: "second" },
  ]);
  showProposal(role);
  await screen.findByLabelText("Abrechnungskontext");
  const button = { name: "Korrekturen gemeinsam finalisieren" };
  if (visible) {
    const group = await screen.findByRole("button", button);
    expect(group).toBeVisible();
    if (kind === "consumption-blocked") {
      expect(group).toBeDisabled();
      expect(screen.getByRole("button", { name: "Finalisieren" })).toBeDisabled();
    }
  } else expect(screen.queryByRole("button", button)).toBeNull();
});

it("describes a pending correction without claiming replacement", async () => {
  vi.mocked(api.getSettlement).mockResolvedValueOnce({ ...finalized, superseded_by_id: "next" })
    .mockResolvedValueOnce({ ...finalized, id: "next", status: "draft" });
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();
  expect(await screen.findByText(/vorbereitet\./)).toBeVisible();
  expect(screen.queryByText(/wurde ersetzt/)).toBeNull();
});

it("distinguishes cost versions and clears a previous refusal after joint success", async () => {
  const old = createCostEntry({ id: "old", tenant_distribution_key: "MANUELLER_BETRAG", counted_entry_id: "new", superseded_by_id: "new" });
  const cost = { ...old, id: "new", superseded_by_id: null };
  const extra_inputs = { manual_amounts: [{ cost_entry_id: "new", unit_id: "unit-1", amount: "80.00" }], external_amounts: [], unit_metrics: [] };
  const run = { ...finalized, period_start: old.service_period_from, period_end: old.service_period_to, status: "draft" as const, extra_inputs };
  vi.mocked(api.getSettlement).mockResolvedValueOnce(run).mockResolvedValue(finalized);
  vi.mocked(api.listCostEntries).mockResolvedValue([old, cost]);
  vi.mocked(api.listCostCategories).mockResolvedValue([{ id: "category-1", code: "GARTENPFLEGE", label: "Gartenpflege" } as Awaited<ReturnType<typeof api.listCostCategories>>[number]]);
  vi.mocked(api.listSettlements).mockResolvedValue([run, { ...run, id: "second" },
    ...[run.id, "second"].map(id => ({ ...finalized, id: "old-" + id, superseded_by_id: id, extra_inputs }))]);
  vi.mocked(api.computeSettlement).mockRejectedValueOnce(new ApiError(422, "Früherer Fehler", "manual_amount_differs_across_statements"));
  const members = [run.id, "second"].map(run_id => ({ run_id, total_cost: "40.00", balance: "40.00" }));
  vi.mocked(api.previewSettlementCorrectionGroup).mockResolvedValue({ members, preview_digest: "digest" });
  vi.mocked(api.finalizeSettlementCorrectionGroup).mockResolvedValue({ members });
  showProposal();
  fireEvent.click(await screen.findByText("Strukturierte Eingaben anzeigen"));
  expect(await screen.findByLabelText("Gartenpflege (bisher)")).toBeVisible();
  expect(screen.getByLabelText("Gartenpflege (korrigiert)")).toBeVisible();
  fireEvent.click(screen.getByText("Berechnen"));
  await screen.findByText(/Früherer Fehler/);
  fireEvent.click(await screen.findByText("Korrekturen gemeinsam finalisieren"));
  expect(screen.getAllByLabelText("Manueller Betrag · Gartenpflege (korrigiert)")[0]).toHaveAttribute("placeholder", "0,00");
  fireEvent.click(screen.getByText("Gemeinsam prüfen"));
  await waitFor(() => expect(screen.getByText("Gemeinsam finalisieren")).toBeEnabled());
  fireEvent.click(screen.getByText("Gemeinsam finalisieren"));
  await screen.findByText("2 Korrekturen finalisiert.");
  expect(screen.queryByText(/Früherer Fehler/)).toBeNull();
});

const costLine = (id: string, label: string, code: string | null): SettlementLine => ({
  id, cost_entry_id: null, line_type: "COST", cost_category_code: code, label, distribution_key: "WOHNFLAECHE", total_amount: "100.00",
  distribution_base_total: "100", distribution_base_share: "50", time_share_days: 365, time_share_total_days: 365, amount: "50.00", sort_order: 1, note: null,
});
const statementRows = () => within(screen.getByRole("region", { name: "Gespeicherte Berechnung" })).getAllByRole("row");

it("names a cost category once per row and only where the line is called something else", async () => {
  vi.mocked(api.listCostCategories).mockResolvedValue([{ id: "category-1", code: "WASSER", label: "Wasser" }] as never);
  vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, lines: [costLine("a", "Wasser", "WASSER"), costLine("b", "Frischwasser Haus A", "WASSER")] });
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();
  await screen.findByRole("region", { name: "Gespeicherte Berechnung" });
  const [, same, other] = statementRows();
  expect(within(same).getAllByText("Wasser")).toHaveLength(1);
  expect(within(other).getByText("Frischwasser Haus A")).toBeVisible();
  expect(within(other).getByText("Wasser")).toBeVisible();
});

it("explains the derivation of the advance payments in a line under its button, not in a tooltip", async () => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, snapshot_sha256: null });
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();
  const button = await screen.findByRole("button", { name: "Aus Zahlungen ableiten" });
  expect(button).not.toHaveAttribute("title");
  expect(button).toHaveAccessibleDescription("Beide Vorauszahlungssummen aus erfassten NK- und HK-Zahlungen ableiten.");
});

it("shows the snapshot of a finalized statement as text without a second copy in a tooltip", async () => {
  vi.mocked(api.getSettlement).mockResolvedValue(finalized);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();
  expect((await screen.findByText("original-snapshot", { selector: "code" }))).not.toHaveAttribute("title");
});

it.each([
  ["a refused read", () => vi.mocked(api.getSettlement).mockRejectedValue(new ApiError(500, "Abrechnung nicht lesbar.")), "Abrechnung nicht lesbar."],
  ["another statement's answer", () => vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, id: "run-9" }), "Abrechnung nicht gefunden."],
])("keeps the title, the way back and a retry around %s", async (_, fail, message) => {
  fail();
  showProposal();
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Betriebskostenabrechnung");
  expect(screen.getByRole("link", { name: /Alle Abrechnungen/ })).toHaveAttribute("href", "/abrechnungen");
  vi.mocked(api.getSettlement).mockResolvedValue(consumptionDraft);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("heading", { level: 2, name: "Übersicht" })).toBeVisible();
});

it("says that the server cannot be reached, never the browser's own words, for a lost advance proposal", async () => {
  vi.mocked(api.getSettlement).mockResolvedValue(finalized);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  showProposal();
  const section = (await screen.findByRole("heading", { name: "Vorauszahlungsvorschlag" })).closest("section")!;
  expect(await within(section).findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});

it("counts one day and one person day of a vacancy in the singular", async () => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...consumptionDraft, vacancy_attribution: [{ unit_number: "1", cost_label: "Wasser", person_days: 1, days: 1, amount: "1.00" }] } as never);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  showProposal();
  expect(await screen.findByText("1 Personentag · 1 Tag")).toBeVisible();
});
