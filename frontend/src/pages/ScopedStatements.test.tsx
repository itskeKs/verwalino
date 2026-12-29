import { dateValue } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { MietkontoPage } from "./MietkontoPage";
import { OpenItemsPage } from "./OpenItemsPage";
import * as endpoints from "../api/endpoints";
import { AuthCtx, type AuthContextValue } from "../auth/useAuth";

vi.mock("../api/endpoints", () => ({
  listLeases: vi.fn(), listTenantProfiles: vi.fn(), listOwnerProfiles: vi.fn(), listPersons: vi.fn(),
  listUnits: vi.fn(), listProperties: vi.fn(), listEconomicPlans: vi.fn(),
  leaseStatement: vi.fn(), unitStatement: vi.fn(), allLeaseOpenItems: vi.fn(),
}));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
beforeEach(() => {
  vi.resetAllMocks();
  const resolved = (name: "listLeases" | "listTenantProfiles" | "listOwnerProfiles" | "listPersons" | "listUnits" | "listProperties" | "listEconomicPlans", value: unknown) => vi.mocked(endpoints[name]).mockResolvedValue(value as never);
  resolved("listLeases", [{ id: "lease", unit_id: "unit", tenant_profile_id: "tenant", valid_from: "2025-01-01" }, { id: "other", unit_id: "other-unit", tenant_profile_id: "tenant", valid_from: "2025-01-01" }]);
  resolved("listTenantProfiles", [{ id: "tenant", person_id: "person" }]);
  resolved("listOwnerProfiles", [{ id: "owner", person_id: "person" }]);
  resolved("listPersons", [{ id: "person", first_name: "Test", last_name: "Person" }]);
  resolved("listUnits", [{ id: "unit", property_id: "property", number: "1" }, { id: "other-unit", property_id: "other-property", number: "2" }]);
  resolved("listProperties", [{ id: "property", name: "Testhaus", management_type: "WEG" }, { id: "other-property", name: "Anderes Haus", management_type: "WEG" }]);
  resolved("listEconomicPlans", [{ id: "plan", property_id: "property", plan_year: 2025, status: "finalized" }]);
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const params = new URL(input, "http://test").searchParams;
    expect(params.get("capability")).toBe("read");
    return new Response(JSON.stringify({ items: [{ id: "scope", property_id: params.get("property_id") || "property", label: "Lesebereich", scope_type: params.get("scope_type"), valid_from: "2025-01-01", valid_to: null }], next_cursor: null }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
});
const statement = { soll_total: "7200.00", ist_total: "100.00", balance: "-7100.00", due_balance: "-7100.00", not_yet_due_balance: "0.00", open_items: [], owners: [] };

it("passes the selected read scope and clears stale results and scope when changing lease", async () => {
  vi.mocked(endpoints.leaseStatement).mockResolvedValue({ ...statement, dunning_notices: [], other_scope_ist: null, due_balance: "-7100.00", not_yet_due_balance: "0.00" });
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByLabelText("Mietvertrag *"), "lease");
  await screen.findByRole("option", { hidden: true, name: /Lesebereich/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Abrufen" }));
  await screen.findByText("100,00 €");
  expect(endpoints.leaseStatement).toHaveBeenCalledWith("lease", expect.any(String), expect.any(String), "scope", expect.any(String));
  chooseOption(screen.getByLabelText("Mietvertrag *"), "other");
  expect(screen.queryByText("100,00 €")).toBeNull();
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("");
});

it("passes unit scope and plan and freezes query controls until the response arrives", async () => {
  let finish!: (value: typeof statement) => void;
  vi.mocked(endpoints.unitStatement).mockReturnValue(new Promise(resolve => { finish = resolve; }));
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByLabelText("Ansicht"), "unit");
  chooseOption(screen.getByLabelText("Einheit *"), "unit");
  chooseOption(screen.getByLabelText("Wirtschaftsplan (für Soll)"), "plan");
  await screen.findByRole("option", { hidden: true, name: /Lesebereich/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(screen.getByLabelText("Ansicht")).toBeDisabled();
  expect(screen.getByLabelText("Zeitraum von *")).toBeDisabled();
  expect(endpoints.unitStatement).toHaveBeenCalledWith("unit", expect.any(String), expect.any(String), "plan", "scope", expect.any(String));
  await act(async () => finish(statement));
  await screen.findByText("100,00 €");
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2025-01-01" } });
  expect(screen.queryByText("100,00 €")).toBeNull();
});

it("refuses open items without a period at the empty date", async () => {
  render(<MemoryRouter><OpenItemsPage /></MemoryRouter>);
  const end = await screen.findByLabelText("Zeitraum bis *");
  fireEvent.change(end, { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte geben Sie ein Datum ein.");
  expect(end).toHaveFocus();
  expect(endpoints.allLeaseOpenItems).not.toHaveBeenCalled();
});

it("never turns a blocked open-items query into an empty success and can retry the same scope", async () => {
  vi.mocked(endpoints.allLeaseOpenItems).mockRejectedValueOnce(new Error("Scope incomplete")).mockResolvedValueOnce([]);
  render(<MemoryRouter><OpenItemsPage /></MemoryRouter>);
  await screen.findByRole("option", { hidden: true, name: /Lesebereich/ });
  expect(screen.queryByText(/Keine offenen Posten/)).toBeNull();
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Scope incomplete");
  expect(screen.queryByText(/Keine offenen Posten/)).toBeNull();
  expect(endpoints.allLeaseOpenItems).toHaveBeenLastCalledWith(expect.any(String), expect.any(String), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  await screen.findByText("Keine offenen Posten vorhanden.");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2025-12-31" } });
  await waitFor(() => expect(screen.queryByText(/Keine offenen Posten/)).toBeNull());
});


it.each(["READ_ONLY", "CLERK"])("offers %s with only read access the selected rent account and no reminder preparation", async role => {
  vi.mocked(endpoints.allLeaseOpenItems).mockResolvedValue([{ lease_agreement_id: "lease", items: [{ period_year: 2026, period_month: 4, payment_type: "KALTMIETE", soll: "900.00", ist: "800.00", open_amount: "100.00" }] }] as never);
  vi.mocked(endpoints.leaseStatement).mockResolvedValue({ ...statement, dunning_notices: [], other_scope_ist: null });
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://test");
    if (url.searchParams.get("capability") === "prepare") return new Response(JSON.stringify({ detail: "Not accessible" }), { status: 404 });
    const scope = { id: "scope", property_id: "property", label: "Lesebereich", scope_type: "MIET", valid_from: "2025-01-01", valid_to: null };
    return new Response(JSON.stringify(url.pathname.endsWith("/scope") ? scope : { items: [scope], next_cursor: null }));
  }));
  const auth = { loading: false, session: { role, organization_id: "org", user_id: "reader" } } as AuthContextValue;
  render(<AuthCtx.Provider value={auth}><MemoryRouter initialEntries={["/offene-posten"]}><Routes>
    <Route path="/offene-posten" element={<OpenItemsPage />} />
    <Route path="/mietkonto" element={<MietkontoPage />} />
  </Routes></MemoryRouter></AuthCtx.Provider>);
  fireEvent.change(await screen.findByLabelText("Zeitraum von *"), { target: { value: "2026-04-01" } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2026-04-30" } });
  await screen.findByRole("option", { hidden: true, name: /Lesebereich/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  fireEvent.click(await screen.findByRole("link", { name: "Zum Mietkonto" }));
  expect(nativeSelect(await screen.findByLabelText("Mietvertrag *"))).toHaveValue("lease");
  expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-04-01");
  expect(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2026-04-30");
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("scope");
  fireEvent.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(endpoints.leaseStatement).toHaveBeenCalledWith("lease", "2026-04-01", "2026-04-30", "scope", expect.any(String));
  fireEvent.click(screen.getByRole("link", { name: /Zurück zu den offenen Posten/ }));
  const link = await screen.findByRole("link", { name: "Zum Mietkonto" });
  await waitFor(() => expect(link).toHaveFocus());
  expect(screen.queryByRole("link", { name: "Mahnentwurf vorbereiten" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Mahnung erstellen" })).toBeNull();
});

it("names a credit of the open items by the word and the unsigned amount, in the period balance and in the list", async () => {
  vi.mocked(endpoints.allLeaseOpenItems).mockResolvedValue([{ lease_agreement_id: "lease", items: [
    { period_year: 2026, period_month: 4, payment_type: "KALTMIETE", soll: "900.00", ist: "1044.60", open_amount: "-144.60", is_due: true },
    { period_year: 2026, period_month: 5, payment_type: "KALTMIETE", soll: "900.00", ist: "0.00", open_amount: "900.00", is_due: true },
  ] }] as never);
  render(<MemoryRouter><OpenItemsPage /></MemoryRouter>);
  await screen.findByRole("option", { hidden: true, name: /Lesebereich/ });
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis" }), "scope");
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  const card = (await screen.findByText("Zeitraumsaldo: Offen 755,40 €")).closest(".card") as HTMLElement;
  expect(card).toHaveTextContent("Guthaben 144,60 €");
  expect(card).not.toHaveTextContent("-144,60");
  vi.mocked(endpoints.allLeaseOpenItems).mockResolvedValue([{ lease_agreement_id: "lease", items: [
    { period_year: 2026, period_month: 4, payment_type: "KALTMIETE", soll: "900.00", ist: "1044.60", open_amount: "-144.60", is_due: true },
  ] }] as never);
  fireEvent.click(screen.getByRole("button", { name: "Offene Posten laden" }));
  expect(await screen.findByText("Zeitraumsaldo: Guthaben 144,60 €")).toBeVisible();
});

it("says on „Offene Posten“ that only rent items are listed and where the Hausgeld account is", async () => {
  render(<MemoryRouter><OpenItemsPage /></MemoryRouter>);
  const link = await screen.findByRole("link", { name: "Mietkonto" });
  expect(link).toHaveAttribute("href", "/mietkonto");
  expect(link.closest("p")).toHaveTextContent("Diese Liste zeigt nur Posten aus Mietverhältnissen, kein Hausgeld der Eigentümer. Hausgeld-Rückstände sehen Sie im Mietkonto unter der Ansicht „Einheit (Hausgeld)“.");
});
