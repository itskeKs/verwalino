import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { dateValue } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter, Routes, Route, useLocation, useNavigate } from "react-router-dom";
import { DunningNoticesPage } from "./DunningNoticesPage";
import { DunningNoticeDetailPage } from "./DunningNoticeDetailPage";
import * as endpoints from "../api/endpoints";
import type { OpenItemsContext } from "../lib/openItemsNavigation";
import { ApiError } from "../api/client";
import { OpenItemsPage } from "./OpenItemsPage";
import { AuthCtx, type AuthContextValue } from "../auth/useAuth";

vi.mock("../auth/useAuth", async importOriginal => ({ ...await importOriginal<typeof import("../auth/useAuth")>(), useAuth: () => ({ session: { role: "CLERK", organization_id: "org", user_id: "user" } }) }));
vi.mock("../api/endpoints", () => ({
  getDunningSettings: vi.fn(), allLeaseOpenItems: vi.fn(),
  listDunningNotices: vi.fn(), createDunningForTenant: vi.fn(), createDunningForOwner: vi.fn(),
  listTenantProfiles: vi.fn(), listOwnerProfiles: vi.fn(), listPersons: vi.fn(), listLeases: vi.fn(),
  listProperties: vi.fn(), listUnits: vi.fn(), listEconomicPlans: vi.fn(), getDunningNotice: vi.fn(), issueDunningNotice: vi.fn(),
  deleteDunningNotice: vi.fn(), dunningPdfUrl: vi.fn(),
}));
const scope = { id: "scope", property_id: "property", label: "Mietkreis", scope_type: "MIET", valid_from: "2025-01-01", valid_to: null };
const notice = { id: "notice", accounting_scope_id: "scope", tenant_profile_id: "tenant", status: "draft", level: 1, principal_amount: "7100.00", fee_amount: "0.00", total_amount: "7100.00", included_items: [] };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(endpoints.getDunningSettings).mockResolvedValue({ fee_level_1: "0.00", fee_level_2: "2.50", fee_level_3: "2.50", default_interest_enabled: false, base_rate_covered_until: "2026-12-31" });
  vi.mocked(endpoints.listProperties).mockResolvedValue([{ id: "property", name: "Sonnenhof", management_type: "WEG" }, { id: "other", name: "Lindenhof", management_type: "WEG" }] as never);
  const resolved = (name: "listLeases" | "listTenantProfiles" | "listOwnerProfiles" | "listPersons" | "listUnits" | "listEconomicPlans" | "listDunningNotices", value: unknown) => vi.mocked(endpoints[name]).mockResolvedValue(value as never);
  resolved("listLeases", [{ id: "lease", unit_id: "unit", tenant_profile_id: "tenant", valid_from: "2025-01-01" }, { id: "other", unit_id: "unit", tenant_profile_id: "tenant", valid_from: "2025-02-01" }]);
  resolved("listTenantProfiles", [{ id: "tenant", person_id: "person" }]);
  resolved("listOwnerProfiles", [{ id: "owner", person_id: "person" }]);
  resolved("listPersons", [{ id: "person", first_name: "Test", last_name: "Person" }]);
  resolved("listUnits", [{ id: "unit", property_id: "property", number: "1" }, { id: "unit-10", property_id: "property", number: "10", location: "2. OG links" }, { id: "unit-2", property_id: "property", number: "2" }, { id: "other-unit", property_id: "other", number: "7" }]);
  resolved("listEconomicPlans", [{ id: "plan", property_id: "property", plan_year: 2025, status: "finalized" }]);
  resolved("listDunningNotices", []);
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://test");
    if (url.pathname.endsWith("/scope")) { expect(["prepare", "approve"]).toContain(url.searchParams.get("capability")); return new Response(JSON.stringify(scope)); }
    expect(url.searchParams.get("capability")).toBe("prepare");
    if (url.searchParams.get("property_id") !== "property") return new Response(JSON.stringify({ items: [], next_cursor: null }));
    return new Response(JSON.stringify({ items: [{ ...scope, scope_type: url.searchParams.get("scope_type") }], next_cursor: null }));
  }));
});

it("preserves and displays the open-items scope, retains it after an error, and clears it on source changes", async () => {
  vi.mocked(endpoints.createDunningForTenant).mockRejectedValue(new ApiError(409, "Review history"));
  render(<MemoryRouter initialEntries={["/mahnungen?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease&period_start=2025-01-01&period_end=2025-12-31&accounting_scope_id=scope"]}><DunningNoticesPage /></MemoryRouter>);
  const selector = await screen.findByRole("combobox", { name: "Abrechnungskreis" });
  await waitFor(() => expect(nativeSelect(selector)).toHaveValue("scope"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Entwurf anlegen" })).toBeEnabled());
  for (const invalid of ["abc", "2.500"]) {
    fireEvent.change(screen.getByLabelText("Mahngebühr (abweichend)"), { target: { value: invalid } });
    fireEvent.click(screen.getByRole("button", { name: "Entwurf anlegen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Mahngebühr: Bitte einen Betrag wie 0,00 eingeben.");
    expect(screen.getByLabelText("Mahngebühr (abweichend)")).toHaveValue(invalid);
    expect(endpoints.createDunningForTenant).not.toHaveBeenCalled();
  }
  fireEvent.change(screen.getByLabelText("Mahngebühr (abweichend)"), { target: { value: "0,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Entwurf anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Review history");
  expect(endpoints.createDunningForTenant).toHaveBeenCalledWith(expect.objectContaining({ accounting_scope_id: "scope", lease_agreement_id: "lease", period_start: "2025-01-01", override_fee: "0.00" }));
  expect(nativeSelect(selector)).toHaveValue("scope");
  chooseOption(screen.getByLabelText("Mietvertrag *"), "other");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("");
});

it("keeps a tenant creation refusal clear of the viewport edge", async () => {
  vi.mocked(endpoints.createDunningForTenant).mockRejectedValue(new ApiError(422, "Abrechnungskreis fehlt"));
  render(<MemoryRouter initialEntries={["/mahnungen?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease"]}><DunningNoticesPage /></MemoryRouter>);
  const submit = await screen.findByRole("button", { name: "Entwurf anlegen" });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Abrechnungskreis fehlt");
  expect(alert.parentElement).toHaveClass("scroll-mt-2");
});

it("returns focus to Neue Mahnung when a standalone form is cancelled", async () => {
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  await screen.findByText("Keine Mahnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Mahnung" }));
  expect(screen.getByRole("heading", { name: "Neue Mahnung anlegen" })).toHaveFocus();
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(screen.getByRole("button", { name: "+ Neue Mahnung" })).toHaveFocus();
});

it("shows the complete selected tenant option below the selector without changing its accessible name", async () => {
  render(<MemoryRouter initialEntries={["/mahnungen?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease"]}><DunningNoticesPage /></MemoryRouter>);
  const tenantSelect = await screen.findByRole("combobox", { name: "Mieter *" });
  await waitFor(() => expect(nativeSelect(tenantSelect)).toHaveValue("tenant"));
  const option = within(nativeSelect(tenantSelect)).getByRole("option", { hidden: true, name: /Test Person · Sonnenhof · Einheit 1 · Vertrag ab/ });
  expect(option).toHaveTextContent("01.01.2025 / Sonnenhof · Einheit 1 · Vertrag ab 01.02.2025");
  expect(within(tenantSelect.closest("label")!.parentElement!).getByText(option.textContent!, { selector: "p" })).toBeVisible();
});

const openItems: OpenItemsContext = { sessionKey: "org:user:CLERK", leaseId: "lease", tenantId: "tenant", periodStart: "2026-04-01", periodEnd: "2026-04-30", scopeId: "scope", periodBalance: "Offen 100,00 €", focus: "draft" };

async function renderOpenItemsDraft(source: OpenItemsContext = openItems, tenantId = "tenant", scopeId: string | null = "scope") {
  const created = { ...notice, accounting_scope_id: scopeId, organization_id: "org", tenant_profile_id: tenantId, issue_date: "2026-04-15", due_date: "2026-04-30" };
  vi.mocked(endpoints.createDunningForTenant).mockResolvedValue(created as never);
  vi.mocked(endpoints.getDunningNotice).mockResolvedValue(created as never);
  render(<MemoryRouter initialEntries={[{
    pathname: "/mahnungen", search: "?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease&period_start=2026-04-01&period_end=2026-04-30&accounting_scope_id=scope",
    state: { openItems: source },
  }]}><Routes><Route path="/mahnungen" element={<DunningNoticesPage />} /><Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter>);
  await waitFor(() => expect(screen.getByRole("button", { name: "Entwurf anlegen" })).toBeEnabled());
  if (source === openItems) expect(screen.getByRole("region", { name: "Auswahl aus den offenen Posten" })).toBeVisible();
}

function expectNoContextCard() {
  expect(screen.queryByRole("region", { name: "Auswahl aus den offenen Posten" })).toBeNull();
}

async function createWithoutReturnLink(expected: Record<string, string | null>) {
  expectNoContextCard();
  const submit = screen.getByRole("button", { name: "Entwurf anlegen" });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  expect(await screen.findByText("Hauptforderung (Rückstand)")).toBeVisible();
  expect(endpoints.createDunningForTenant).toHaveBeenCalledWith(expect.objectContaining(expected));
  expect(screen.queryByRole("link", { name: /Zurück zu den offenen Posten/ })).toBeNull();
  expect(screen.getByText("Auswahl beim Anlegen")).toBeVisible();
}

it.each([
  ["Zeitraum bis *", "period_end", "2026-04-29"],
  ["Zeitraum von *", "period_start", "2026-04-02"],
])("drops the open-items context when only %s changes", async (label, field, value) => {
  await renderOpenItemsDraft();
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
  await createWithoutReturnLink({ [field]: value, accounting_scope_id: "scope" });
});

it("drops the open-items context when only the lease changes for the same tenant", async () => {
  await renderOpenItemsDraft();
  chooseOption(screen.getByLabelText("Mietvertrag *"), "other");
  await screen.findByRole("option", { hidden: true, name: /Mietkreis/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  await createWithoutReturnLink({ tenant_profile_id: "tenant", lease_agreement_id: "other", accounting_scope_id: "scope" });
});

it("drops the open-items context when only the saved tenant differs from the prefill", async () => {
  // Changing the tenant selector also clears the lease and scope.
  await renderOpenItemsDraft({ ...openItems, tenantId: "tenant-2" });
  await createWithoutReturnLink({ tenant_profile_id: "tenant", lease_agreement_id: "lease", accounting_scope_id: "scope" });
});

it("drops the open-items context when only the scope changes", async () => {
  await renderOpenItemsDraft(openItems, "tenant", null);
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "");
  await createWithoutReturnLink({ accounting_scope_id: null });
});

it("keeps the open-items card hidden after switching to owner and back", async () => {
  await renderOpenItemsDraft();
  const recipient = screen.getByLabelText("Empfängertyp *");
  chooseOption(recipient, "owner");
  expectNoContextCard();
  chooseOption(recipient, "tenant");
  expectNoContextCard();
});

it("hides the open-items card for an owner even if history matches the reset tenant form", async () => {
  // Switching recipient resets every tenant field. Only synthetic history can match that empty form.
  const year = new Date().getFullYear();
  await renderOpenItemsDraft({ ...openItems, tenantId: "", leaseId: "", scopeId: null, periodStart: `${year}-01-01`, periodEnd: `${year}-12-31` });
  chooseOption(screen.getByLabelText("Empfängertyp *"), "owner");
  expectNoContextCard();
});

it("drops the original open-items return link when a different tenant's draft is created", async () => {
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([{ id: "tenant", person_id: "person" }, { id: "tenant-2", person_id: "person-2" }] as never);
  vi.mocked(endpoints.listPersons).mockResolvedValue([{ id: "person", first_name: "Test", last_name: "Person" }, { id: "person-2", first_name: "Andere", last_name: "Person" }] as never);
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ id: "lease", tenant_profile_id: "tenant", unit_id: "unit", valid_from: "2025-01-01" }, { id: "other", tenant_profile_id: "tenant-2", unit_id: "unit-2", valid_from: "2025-01-01" }] as never);
  await renderOpenItemsDraft(openItems, "tenant-2");
  chooseOption(screen.getByLabelText("Mieter *"), "tenant-2");
  chooseOption(screen.getByLabelText("Mietvertrag *"), "other");
  await screen.findByRole("option", { hidden: true, name: /Mietkreis/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  await createWithoutReturnLink({ tenant_profile_id: "tenant-2", lease_agreement_id: "other" });
});

it.each([
  { approve: false, prepare: false },
  { approve: false, prepare: true },
  { approve: true, prepare: false },
  { approve: true, prepare: true },
])("shows scoped draft actions only for the corresponding live grants ($approve, $prepare)", async grant => {
  vi.mocked(endpoints.getDunningNotice).mockResolvedValue(notice as never);
  const request = vi.fn(async (input: string) => {
    const capability = new URL(input, "http://test").searchParams.get("capability");
    const allowed = capability === "approve" ? grant.approve : capability === "prepare" ? grant.prepare : false;
    return allowed ? new Response(JSON.stringify(scope)) : new Response(JSON.stringify({ detail: "Not accessible" }), { status: 404 });
  });
  vi.stubGlobal("fetch", request);
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter>);
  expect(await screen.findByText("Hauptforderung (Rückstand)")).toBeVisible();
  const issue = () => screen.queryByRole("button", { name: "Mahnung ausgeben" });
  const discard = () => screen.queryByRole("button", { name: "Entwurf verwerfen" });
  if (!grant.approve) expect(issue()).toBeNull();
  if (!grant.prepare) expect(discard()).toBeNull();
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  await waitFor(() => {
    expect(!!issue()).toBe(grant.approve);
    expect(!!discard()).toBe(grant.prepare);
  });
  expect(request.mock.calls.map(([url]) => new URL(url, "http://test").searchParams.get("capability")).sort()).toEqual(["approve", "prepare"]);
  expect(endpoints.issueDunningNotice).not.toHaveBeenCalled();
  expect(endpoints.deleteDunningNotice).not.toHaveBeenCalled();
});

it("passes the owner plan and WEG scope and announces a refused submission", async () => {
  vi.mocked(endpoints.createDunningForOwner).mockRejectedValue(new ApiError(422, "Plan not finalized"));
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  await screen.findByText("Keine Mahnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Mahnung" }));
  chooseOption(screen.getByLabelText("Empfängertyp *"), "owner");
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "property");
  chooseOption(screen.getByLabelText("Einheit *"), "unit");
  chooseOption(screen.getByLabelText("Wirtschaftsplan"), "plan");
  await screen.findByRole("option", { hidden: true, name: /Mietkreis · WEG/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.change(screen.getByLabelText("Mahngebühr (abweichend)"), { target: { value: "0,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Entwurf anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Plan not finalized");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  expect(endpoints.createDunningForOwner).toHaveBeenCalledWith(expect.objectContaining({ accounting_scope_id: "scope", economic_plan_id: "plan", unit_id: "unit", override_fee: "0.00" }));
  expect(endpoints.createDunningForOwner).toHaveBeenCalledWith(expect.not.objectContaining({ owner_profile_id: expect.anything() }));
});

it("offers only finalized economic plans for an owner reminder, as the Mietkonto does", async () => {
  // A draft plan demands nothing, so a reminder on it is always refused.
  vi.mocked(endpoints.listEconomicPlans).mockResolvedValue([
    { id: "draft", property_id: "property", plan_year: 2026, period_start: "2026-01-01", period_end: "2026-12-31", status: "draft" },
    { id: "plan", property_id: "property", plan_year: 2025, period_start: "2025-01-01", period_end: "2025-12-31", status: "finalized" },
  ] as never);
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  await screen.findByText("Keine Mahnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Mahnung" }));
  chooseOption(screen.getByLabelText("Empfängertyp *"), "owner");
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "property");
  const options = within(nativeSelect(screen.getByLabelText("Wirtschaftsplan"))).getAllByRole("option", { hidden: true });
  expect(options.map(option => (option as HTMLOptionElement).value)).toEqual(["", "plan"]);
});

it("labels stacked reminder values and keeps the details action unlabelled by a column", async () => {
  vi.mocked(endpoints.listDunningNotices).mockResolvedValueOnce([{ ...notice, issue_date: "2026-04-15" } as never]);
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  const details = await screen.findByRole("link", { name: "Details" });
  expect(details).toHaveAttribute("href", "/mahnungen/notice");
  const cells = screen.getAllByRole("cell");
  expect(cells.map(cell => cell.dataset.header)).toEqual([
    "Datum", "Empfänger", "Typ", "Stufe", "Hauptforderung", "Gebühr", "Gesamt", "Status", undefined,
  ]);
  for (const cell of cells.slice(4, 7)) expect(cell).toHaveClass("numeric");
  expect(cells[8]).toContainElement(details);
});

it("does not present unavailable notices as an empty result and offers retry", async () => {
  vi.mocked(endpoints.listDunningNotices).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce([]);
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  expect(await screen.findByRole("alert")).toHaveTextContent("Unavailable");
  expect(screen.queryByText("Keine Mahnungen vorhanden.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await screen.findByText("Keine Mahnungen vorhanden.");
});

it("hides the loaded snapshot after a denied issue and presents the scoped cancellation action", async () => {
  vi.mocked(endpoints.getDunningNotice).mockResolvedValue(notice as never);
  vi.mocked(endpoints.issueDunningNotice).mockRejectedValue(new ApiError(404, "Mahnung nicht gefunden oder nicht zugänglich."));
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter>);
  await screen.findByRole("button", { name: "Entwurf verwerfen" });
  fireEvent.click(screen.getByRole("button", { name: /ausgeben/i }));
  await confirmInApp("Mahnung ausgeben");
  await screen.findByRole("alert");
  expect(screen.queryByText("7.100,00 €")).toBeNull();
  expect(screen.queryByRole("button", { name: "Entwurf verwerfen" })).toBeNull();
});


it("blocks delayed mismatched prefill and failed scope hydration without silently switching to legacy", async () => {
  let finishUnits!: (rows: Awaited<ReturnType<typeof endpoints.listUnits>>) => void;
  vi.mocked(endpoints.listUnits).mockReturnValue(new Promise(resolve => { finishUnits = resolve; }));
  render(<MemoryRouter initialEntries={["/mahnungen?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease&accounting_scope_id=scope"]}><DunningNoticesPage /></MemoryRouter>);
  const submit = await screen.findByRole("button", { name: "Entwurf anlegen" });
  expect(submit).toBeDisabled();
  await act(async () => finishUnits([{ id: "unit", property_id: "different-property", number: "1" }] as never));
  expect(await screen.findByRole("alert")).toHaveTextContent("passt nicht zur Auswahl");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  expect(screen.getByRole("option", { hidden: true, name: /Übernommener Kreis nicht verfügbar/ })).toBeInTheDocument();
  expect(submit).toBeDisabled();
  fireEvent.submit(submit.closest("form")!);
  expect(endpoints.createDunningForTenant).not.toHaveBeenCalled();
});

it("blocks a read-only inherited scope lacking preparation access and keeps its failed selection visible", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: string) => new URL(input, "http://test").pathname.endsWith("/scope")
    ? new Response(JSON.stringify({ detail: "Not accessible" }), { status: 404 })
    : new Response(JSON.stringify({ items: [], next_cursor: null }))));
  render(<MemoryRouter initialEntries={["/mahnungen?create=tenant&tenant_profile_id=tenant&lease_agreement_id=lease&accounting_scope_id=scope"]}><DunningNoticesPage /></MemoryRouter>);
  expect(await screen.findByRole("alert")).toHaveTextContent("Abrechnungskreis nicht verfügbar");
  const submit = screen.getByRole("button", { name: "Entwurf anlegen" });
  expect(submit).toBeDisabled();
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  fireEvent.submit(submit.closest("form")!);
  expect(endpoints.createDunningForTenant).not.toHaveBeenCalled();
});


it("creates owner dunning for frozen special levies without an economic plan", async () => {
  vi.mocked(endpoints.listEconomicPlans).mockResolvedValue([]);
  vi.mocked(endpoints.createDunningForOwner).mockRejectedValue(new ApiError(409, "Prüfung behalten"));
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  await screen.findByText("Keine Mahnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Mahnung" }));
  chooseOption(screen.getByRole("combobox", { name: "Empfängertyp *" }), "owner");
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "property");
  chooseOption(screen.getByRole("combobox", { name: "Einheit *" }), "unit");
  await screen.findByRole("option", { hidden: true, name: /Mietkreis · WEG/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Entwurf anlegen" }));
  await screen.findByText("Prüfung behalten");
  expect(endpoints.createDunningForOwner).toHaveBeenCalledWith(expect.objectContaining({ unit_id: "unit", accounting_scope_id: "scope", economic_plan_id: null }));
  expect(endpoints.createDunningForOwner).toHaveBeenCalledWith(expect.not.objectContaining({ property_id: expect.anything() }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "");
  expect(screen.queryByRole("combobox", { name: "Abrechnungskreis" })).toBeNull();
});

it("offers the units of the chosen WEG-Objekt in natural order, disabled until one is chosen, and no single owner", async () => {
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  await screen.findByText("Keine Mahnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Mahnung" }));
  chooseOption(screen.getByRole("combobox", { name: "Empfängertyp *" }), "owner");
  const unit = screen.getByRole("combobox", { name: "Einheit *" });
  expect(unit).toBeDisabled();
  expect(screen.queryByRole("combobox", { name: "Eigentümer *" })).toBeNull();
  const options = () => Array.from(nativeSelect(unit).querySelectorAll("option")).map(option => option.textContent);
  expect(options()).toEqual(["Einheit wählen"]);
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "property");
  expect(unit).toBeEnabled();
  expect(options()).toEqual(["Einheit wählen", "Einheit 1", "Einheit 2", "Einheit 10 · 2. OG links"]);
  chooseOption(unit, "unit-2");
  expect(nativeSelect(unit)).toHaveValue("unit-2");
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "other");
  expect(nativeSelect(unit)).toHaveValue("");
  expect(options()).toEqual(["Einheit wählen", "Einheit 7"]);
});

it("lists and shows a unit notice under the owners' addressee, a notice made per owner under its owner", async () => {
  const unitNotice = { ...notice, id: "unit-notice", tenant_profile_id: null, owner_profile_id: null, unit_id: "unit-2", addressee: "Bernd Brandt und Carla Brandt", issue_date: "2026-04-15", due_date: "2026-04-29" };
  const legacyNotice = { ...notice, id: "legacy-notice", tenant_profile_id: null, owner_profile_id: "owner", unit_id: null, addressee: null, issue_date: "2026-04-15", due_date: "2026-04-29" };
  vi.mocked(endpoints.listDunningNotices).mockResolvedValue([unitNotice, legacyNotice] as never);
  vi.mocked(endpoints.getDunningNotice).mockResolvedValue(unitNotice as never);
  const { unmount } = render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  const rows = await screen.findAllByRole("row");
  expect(rows[1]).toHaveTextContent("Bernd Brandt und Carla Brandt");
  expect(rows[1]).toHaveTextContent("Eigentümer");
  expect(rows[2]).toHaveTextContent("Test Person");
  expect(rows[2]).toHaveTextContent("Eigentümer");
  unmount();
  render(<MemoryRouter initialEntries={["/mahnungen/unit-notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter>);
  expect(await screen.findByText("Eigentümer: Bernd Brandt und Carla Brandt")).toBeVisible();
});

it("shows the sentence of a refused unit notice at creation and at issue verbatim", async () => {
  const changed = "Im gewählten Zeitraum wechselten die Eigentümer der Einheit 2 am 01.04.2026. Bitte wählen Sie einen Zeitraum davor oder danach.";
  vi.mocked(endpoints.createDunningForOwner).mockRejectedValue(new ApiError(422, changed, "dunning_unit_owners_changed"));
  render(<MemoryRouter><DunningNoticesPage /></MemoryRouter>);
  await screen.findByText("Keine Mahnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Mahnung" }));
  chooseOption(screen.getByRole("combobox", { name: "Empfängertyp *" }), "owner");
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "property");
  chooseOption(screen.getByRole("combobox", { name: "Einheit *" }), "unit-2");
  await screen.findByRole("option", { hidden: true, name: /Mietkreis · WEG/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Entwurf anlegen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(changed);
  expect(nativeSelect(screen.getByRole("combobox", { name: "Einheit *" }))).toHaveValue("unit-2");
  cleanup();
  const sentence = "Dieser Entwurf mahnt einen Eigentümer statt der Einheit. Bitte verwerfen Sie ihn und legen Sie die Mahnung für die Einheit neu an.";
  vi.mocked(endpoints.getDunningNotice).mockResolvedValue({ ...notice, tenant_profile_id: null, unit_id: "unit-2", addressee: "Bernd Brandt und Carla Brandt" } as never);
  vi.mocked(endpoints.issueDunningNotice).mockRejectedValue(new ApiError(409, sentence, "dunning_owner_draft_per_owner"));
  render(<MemoryRouter initialEntries={["/mahnungen/notice"]}><Routes><Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /ausgeben/i }));
  await confirmInApp("Mahnung ausgeben");
  expect(await screen.findByText(sentence)).toBeVisible();
  cleanup();
});


it("traces the selected same-name debtor from a filtered list to the draft, and restores the list on cancel and Back", async () => {
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([{ id: "tenant", person_id: "person" }, { id: "tenant-2", person_id: "person-2" }] as never);
  vi.mocked(endpoints.listPersons).mockResolvedValue([{ id: "person", first_name: "Test", last_name: "Person" }, { id: "person-2", first_name: "Test", last_name: "Person" }] as never);
  vi.mocked(endpoints.listLeases).mockResolvedValue([{ id: "lease", tenant_profile_id: "tenant", unit_id: "unit", valid_from: "2025-01-01" }, { id: "other", tenant_profile_id: "tenant-2", unit_id: "unit-2", valid_from: "2025-01-01" }] as never);
  const item = { period_year: 2026, period_month: 4, payment_type: "KALTMIETE", soll: "900.00", ist: "800.00", open_amount: "100.00" };
  vi.mocked(endpoints.allLeaseOpenItems).mockResolvedValue([{ lease_agreement_id: "lease", items: [item] }, { lease_agreement_id: "other", items: [{ ...item, open_amount: "150.00" }] }] as never);
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://test");
    return new Response(JSON.stringify(url.pathname.endsWith("/scope") ? scope : { items: [scope], next_cursor: null }));
  }));
  const created = { ...notice, organization_id: "org", principal_amount: "100.00", interest_amount: "0.00", total_amount: "100.00", issue_date: "2026-11-01", due_date: "2026-11-15", included_items: [item], interest_snapshot: null };
  vi.mocked(endpoints.createDunningForTenant).mockResolvedValue(created as never);
  vi.mocked(endpoints.getDunningNotice).mockResolvedValue(created as never);
  function HistoryControl() { const navigate = useNavigate(); return <button onClick={() => navigate(-1)}>Browser Back</button>; }
  // The router publishes a replaced location state in a later transition render than the page that caused it.
  function RememberedPeriod() {
    const remembered = (useLocation().state as { openItems?: { periodStart?: string; periodEnd?: string } } | null)?.openItems;
    return <output aria-label="Remembered period">{remembered ? `${remembered.periodStart} ${remembered.periodEnd}` : ""}</output>;
  }
  const auth = { loading: false, session: { role: "CLERK", organization_id: "org", user_id: "user" } } as AuthContextValue;
  function Journey() {
    const [page, setPage] = useState(0);
    return <><HistoryControl /><RememberedPeriod /><button onClick={() => setPage(current => current + 1)}>Reload page</button><Routes key={page}>
      <Route path="/offene-posten" element={<OpenItemsPage />} />
      <Route path="/mahnungen" element={<DunningNoticesPage />} />
      <Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} />
    </Routes></>;
  }
  render(<AuthCtx.Provider value={auth}><MemoryRouter initialEntries={["/offene-posten"]}><Journey /></MemoryRouter></AuthCtx.Provider>);
  fireEvent.change(await screen.findByLabelText("Zeitraum von *"), { target: { value: "2026-04-01" } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2026-04-30" } });
  await screen.findByRole("option", { hidden: true, name: /Mietkreis/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  const row = (await screen.findByText("Zeitraumsaldo: Offen 100,00 €")).closest(".card")! as HTMLElement;
  expect(row).toHaveTextContent("Einheit 1");
  const prepare = within(row).getByRole("link", { name: "Mahnentwurf vorbereiten" });
  fireEvent.click(prepare);
  const submit = await screen.findByRole("button", { name: "Entwurf anlegen" });
  await waitFor(() => expect(submit).toBeEnabled());
  expect(nativeSelect(screen.getByLabelText("Mieter *"))).toHaveValue("tenant");
  expect(within(nativeSelect(screen.getByLabelText("Mieter *"))).getByRole("option", { hidden: true, name: /Test Person · Sonnenhof · Einheit 1 · Vertrag ab/ })).toHaveValue("tenant");
  expect(within(nativeSelect(screen.getByLabelText("Mieter *"))).getByRole("option", { hidden: true, name: /Test Person · Sonnenhof · Einheit 2 · Vertrag ab/ })).toHaveValue("tenant-2");
  expect(nativeSelect(screen.getByLabelText("Mietvertrag *"))).toHaveValue("lease");
  expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-04-01");
  expect(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2026-04-30");
  expect(screen.getByText(/Zeitraumsaldo: Offen 100,00 €/)).toBeVisible();
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  const restored = async () => within((await screen.findByText("Zeitraumsaldo: Offen 100,00 €")).closest(".card")! as HTMLElement).getByRole("link", { name: "Mahnentwurf vorbereiten" });
  const returnLink = await restored();
  await waitFor(() => expect(returnLink).toHaveFocus());
  expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-04-01");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  expect(endpoints.createDunningForTenant).not.toHaveBeenCalled();
  fireEvent.click(returnLink);
  await screen.findByRole("button", { name: "Entwurf anlegen" });
  fireEvent.click(screen.getByRole("button", { name: "Browser Back" }));
  fireEvent.click(await restored());
  await waitFor(() => expect(screen.getByRole("button", { name: "Entwurf anlegen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Reload page" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Entwurf anlegen" })).toBeEnabled());
  expect(nativeSelect(screen.getByLabelText("Mietvertrag *"))).toHaveValue("lease");
  fireEvent.change(screen.getByLabelText("Stichtag"), { target: { value: "2026-11-01" } });
  fireEvent.click(screen.getByRole("button", { name: "Entwurf anlegen" }));
  expect(await screen.findByText("Hauptforderung (Rückstand)")).toBeVisible();
  expect(screen.getByText("Auswahl beim Anlegen")).toBeVisible();
  expect(endpoints.createDunningForTenant).toHaveBeenCalledWith(expect.objectContaining({ tenant_profile_id: "tenant", lease_agreement_id: "lease", accounting_scope_id: "scope", period_start: "2026-04-01", period_end: "2026-04-30", reference_date: "2026-11-01" }));
  expect(endpoints.issueDunningNotice).not.toHaveBeenCalled();
  expect(screen.queryByRole("heading", { name: "E-Mail-Versand" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Reload page" }));
  expect(await screen.findByText("Auswahl beim Anlegen")).toBeVisible();
  expect(await screen.findByText("Sonnenhof · Einheit 1 · Vertrag ab 01.01.2025")).toBeVisible();
  expect(screen.getByText("Mietkreis")).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: /Zurück zu den offenen Posten/ }));
  await waitFor(async () => expect(await restored()).toHaveFocus());
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-05-01" } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2026-05-31" } });
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  await restored();
  await waitFor(() => expect(screen.getByLabelText("Remembered period")).toHaveTextContent("2026-05-01 2026-05-31"));
  expect(endpoints.allLeaseOpenItems).toHaveBeenLastCalledWith("2026-05-01", "2026-05-31", "scope");
  fireEvent.click(screen.getByRole("button", { name: "Reload page" }));
  const mayLink = await restored();
  expect.soft(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-05-01");
  expect.soft(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2026-05-31");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  expect.soft(endpoints.allLeaseOpenItems).toHaveBeenLastCalledWith("2026-05-01", "2026-05-31", "scope");
  expect.soft(mayLink).not.toHaveFocus();
  expect.soft(screen.getByText(/Der Zeitraumsaldo umfasst auch noch nicht fällige Beträge/)).toBeVisible();
  const table = within(mayLink.closest(".card")! as HTMLElement).getByRole("table");
  expect.soft(within(table).getAllByRole("columnheader")[0]).toHaveTextContent("Offen");
  for (const cell of within(table).getAllByRole("cell").slice(0, 3)) expect.soft(cell).toHaveClass("numeric");
});
