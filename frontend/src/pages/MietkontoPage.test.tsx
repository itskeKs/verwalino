import { dateValue } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as api from "../api/endpoints";
import { MemoryRouter } from "react-router-dom";
import { MietkontoPage } from "./MietkontoPage";

vi.mock("../api/endpoints", () => ({
  listLeases: vi.fn().mockResolvedValue([{
    id: "lease-t12", unit_id: "unit-t12", tenant_profile_id: "tenant-t12",
    valid_from: "2025-01-01", valid_to: "2025-12-31",
    base_rent: "500.00", advance_payment: "100.00", deposit: null, notes: "",
  }]),
  listTenantProfiles: vi.fn().mockResolvedValue([]),
  listOwnerProfiles: vi.fn().mockResolvedValue([]),
  listPersons: vi.fn().mockResolvedValue([]),
  listUnits: vi.fn().mockResolvedValue([]),
  listProperties: vi.fn().mockResolvedValue([]),
  listEconomicPlans: vi.fn().mockResolvedValue([]),
  leaseStatement: vi.fn(),
  unitStatement: vi.fn(),
}));
vi.mock("../components/AccountingScopeSelector", () => ({
  AccountingScopeSelector: ({ kind, capability, value, onChange }: { kind: string; capability: string; value: string | null; onChange: (value: string) => void }) => kind === "WEG"
    ? <select aria-label={`Abrechnungskreis ${capability}`} value={value || ""} onChange={e => onChange(e.target.value)}><option value="">Kreis wählen</option><option value="weg-scope">Sonnenhof WEG</option></select> : null,
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.mocked(api.unitStatement).mockReset();
});

const SONNENHOF = [{ id: "prop-1", name: "Sonnenhof", management_type: "WEG" }] as never;
const UNIT_2 = [{ id: "unit-2", property_id: "prop-1", number: "2" }] as never;

it("refuses a missing lease, unit or date at its field and loads nothing", async () => {
  const user = userEvent.setup(); render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  const lease = await screen.findByRole("combobox", { name: "Mietvertrag *" });
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte wählen Sie einen Eintrag aus.");
  expect(lease).toHaveFocus();
  expect(lease).toHaveAttribute("aria-invalid", "true");
  chooseOption(lease, "lease-t12");
  const due = screen.getByLabelText("Fällig am *");
  fireEvent.change(due, { target: { value: "" } });
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte geben Sie ein Datum ein.");
  expect(due).toHaveFocus();
  chooseOption(screen.getByRole("combobox", { name: "Ansicht" }), "unit");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(screen.getByRole("combobox", { name: "Einheit *" })).toHaveFocus();
  expect(api.leaseStatement).not.toHaveBeenCalled();
  expect(api.unitStatement).not.toHaveBeenCalled();
});

it("classifies unit balances at the selected cutoff and displays the resolved due date", async () => {
  vi.mocked(api.listUnits).mockResolvedValueOnce(UNIT_2);
  vi.mocked(api.listProperties).mockResolvedValueOnce(SONNENHOF);
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "600.00", ist_total: "0.00", balance: "600.00", owners: [],
    due_balance: "0.00", not_yet_due_balance: "600.00", open_items: [{
      period_year: 2026, period_month: 7, payment_type: "HAUSGELD_VORSCHUSS",
      soll: "600.00", ist: "0.00", open_amount: "600.00", due_date: "2026-07-03", is_due: false,
    }],
  });
  const user = userEvent.setup(); render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Ansicht" }), "unit");
  chooseOption(screen.getByRole("combobox", { name: "Einheit *" }), "unit-2");
  fireEvent.change(screen.getByLabelText("Fällig am *"), { target: { value: "2026-07-02" } });
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  const saldo = (await screen.findByText("Saldo", { exact: true })).closest("tr")!;
  expect(saldo).not.toHaveTextContent(/R[uü]e?ckstand/);
  const july = screen.getByText("Juli 2026").closest("tr")!;
  expect(july).toHaveTextContent("noch nicht fällig");
  expect(july).toHaveTextContent("03.07.2026");
  expect(api.unitStatement).toHaveBeenLastCalledWith("unit-2", expect.any(String), expect.any(String), undefined, undefined, "2026-07-02");
  fireEvent.change(screen.getByLabelText("Fällig am *"), { target: { value: "2026-07-04" } });
  expect(screen.queryByText("Saldo", { exact: true })).not.toBeInTheDocument();
});

it("keeps the full-year balance and labels only the selected cutoff's due part as arrears", async () => {
  vi.mocked(api.leaseStatement).mockResolvedValue({
    soll_total: "10800.00", ist_total: "8900.00", balance: "1900.00",
    dunning_notices: [], other_scope_ist: null, due_balance: "100.00", not_yet_due_balance: "1800.00", open_items: [
      { period_year: 2026, period_month: 4, payment_type: "KALTMIETE", soll: "750.00", ist: "650.00", open_amount: "100.00", is_due: true },
      { period_year: 2026, period_month: 11, payment_type: "KALTMIETE", soll: "750.00", ist: "0.00", open_amount: "750.00", is_due: false },
      { period_year: 2026, period_month: 12, payment_type: "KALTMIETE", soll: "750.00", ist: "800.00", open_amount: "-50.00", is_due: false },
      { period_year: 2026, period_month: 10, payment_type: "KALTMIETE", soll: "750.00", ist: "750.00", open_amount: "0.00", is_due: true },
    ],
  });
  const user = userEvent.setup();
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Mietvertrag *" }), "lease-t12");
  const today = new Date();
  const localDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  expect(dateValue(screen.getByLabelText("Fällig am *"))).toBe(localDate);
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-01-01" } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2026-12-31" } });
  fireEvent.change(screen.getByLabelText("Fällig am *"), { target: { value: "2026-11-01" } });
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  const saldo = (await screen.findByText("Saldo", { exact: true })).closest("tr")!;
  expect(saldo).toHaveTextContent("Offen 1.900,00 €");
  expect(saldo).not.toHaveTextContent(/R[uü]e?ckstand/);
  expect(screen.getByText("davon fällig").closest("tr")).toHaveTextContent("Rückstand 100,00 €");
  expect(screen.getAllByText("noch nicht fällig")[0].closest("tr")!.querySelector(".amount")).toHaveTextContent(/^1\.800,00 €$/);
  for (const [period, status, amount] of [["April 2026", "fällig", "100,00 €"], ["November 2026", "noch nicht fällig", "750,00 €"], ["Dezember 2026", "noch nicht fällig", "Guthaben 50,00 €"], ["Oktober 2026", "ausgeglichen", "0,00 €"]]) {
    const row = screen.getByText(period).closest("tr")!;
    expect(within(row).getByText(status)).toBeVisible();
    expect(row).toHaveTextContent(amount);
    expect(row).not.toHaveTextContent("Rückstand");
  }
  expect(api.leaseStatement).toHaveBeenCalledWith("lease-t12", "2026-01-01", "2026-12-31", undefined, "2026-11-01");
  fireEvent.change(screen.getByLabelText("Fällig am *"), { target: { value: "2026-11-04" } });
  expect(screen.queryByText("Saldo", { exact: true })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(api.leaseStatement).toHaveBeenLastCalledWith("lease-t12", "2026-01-01", "2026-12-31", undefined, "2026-11-04");
});

it.each([
  { other: "900.00", shown: "900,00 €" },
  { other: "-50.00", shown: "-50,00 €" },
])("shows what other accounting scopes were paid as one amount below Ist gesamt ($other)", async ({ other, shown }) => {
  vi.mocked(api.leaseStatement).mockResolvedValue({
    soll_total: "7200.00", ist_total: "1000.00", balance: "6200.00", other_scope_ist: other,
    dunning_notices: [], due_balance: "6200.00", not_yet_due_balance: "0.00", open_items: [],
  });
  const user = userEvent.setup();
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Mietvertrag *" }), "lease-t12");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  const paid = (await screen.findByText("Ist gesamt", { exact: true })).closest("tr")!;
  expect(paid).toHaveTextContent("1.000,00 €");
  const elsewhere = paid.nextElementSibling as HTMLElement;
  expect(elsewhere).toHaveTextContent("davon Zahlungen aus anderen Abrechnungskreisen");
  expect(elsewhere).toHaveTextContent(shown);
});

it("shows no row for other accounting scopes when none of their payments counts", async () => {
  vi.mocked(api.leaseStatement).mockResolvedValue({
    soll_total: "7200.00", ist_total: "100.00", balance: "7100.00", other_scope_ist: null,
    dunning_notices: [], due_balance: "7100.00", not_yet_due_balance: "0.00", open_items: [],
  });
  const user = userEvent.setup();
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Mietvertrag *" }), "lease-t12");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  await screen.findByText("Ist gesamt", { exact: true });
  expect(screen.queryByText(/anderen Abrechnungskreisen/)).not.toBeInTheDocument();
  const start = screen.getByLabelText("Zeitraum von *");
  fireEvent.keyDown(start, { key: "ArrowDown", altKey: true });
  chooseOption(screen.getByRole("combobox", { name: "Monat" }), "Juni");
  await user.keyboard("{Escape}");
  expect(screen.getByText("Ist gesamt", { exact: true })).toBeVisible();
});

describe("Mietkonto saldo (Soll minus Ist)", () => {
  it.each([
    { ist: "6600.00", balance: "600.00", shown: "Offen 600,00 €", due: "Rückstand 600,00 €" },
    { ist: "7800.00", balance: "-600.00", shown: "Guthaben 600,00 €", due: "Guthaben 600,00 €" },
    { ist: "7200.00", balance: "0.00", shown: "0,00 €", due: "0,00 €" },
  ])("shows $balance correctly for 7200.00 Soll and $ist Ist", async ({ ist, balance, shown, due: dueShown }) => {
    vi.mocked(api.leaseStatement).mockResolvedValue({
      soll_total: "7200.00", ist_total: ist, balance,
      dunning_notices: [], other_scope_ist: null, due_balance: balance, not_yet_due_balance: "0.00",
      open_items: [{
        period_year: 2025, period_month: 12, payment_type: "KALTMIETE",
        soll: "500.00", ist: "0.00", open_amount: "500.00", is_due: true,
      }, {
        period_year: 2025, period_month: 12, payment_type: "NK_VORAUSZAHLUNG",
        soll: "100.00", ist: "0.00", open_amount: "100.00", is_due: true,
      }],
    });
    const user = userEvent.setup();
    render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
    const lease = await screen.findByRole("combobox", { name: /^Mietvertrag \*$/ });
    expect(lease).toHaveAccessibleName("Mietvertrag *");
    chooseOption(lease, "lease-t12");
    await user.clear(screen.getByLabelText("Zeitraum von *"));
    await user.type(screen.getByLabelText("Zeitraum von *"), "2025-01-01");
    await user.clear(screen.getByLabelText("Zeitraum bis *"));
    await user.type(screen.getByLabelText("Zeitraum bis *"), "2025-12-31");
    await user.click(screen.getByRole("button", { name: "Abrufen" }));
    const saldo = (await screen.findByText("Saldo", { exact: true })).closest("tr")!;
    const amount = within(saldo).getByRole("cell");
    expect(amount.textContent).toBe(shown);
    expect(amount.querySelector(".amount")).toHaveTextContent(shown);
    const due = screen.getByText("davon fällig").closest("tr")!;
    expect(due.querySelector(".amount")).toHaveTextContent(new RegExp(`^${dueShown}$`));
    expect(saldo).not.toHaveTextContent("-");
    expect(api.leaseStatement).toHaveBeenCalledWith("lease-t12", "2025-01-01", "2025-12-31", undefined, expect.any(String));
  });
});


it("gives unit account selectors exact accessible names and lists the units of WEG objects", async () => {
  vi.mocked(api.listUnits).mockResolvedValueOnce([
    { id: "unit-10", property_id: "prop-1", number: "10" }, { id: "unit-2", property_id: "prop-1", number: "2" },
    { id: "unit-rent", property_id: "prop-rent", number: "1" }] as never);
  vi.mocked(api.listProperties).mockResolvedValueOnce([...SONNENHOF as never[], { id: "prop-rent", name: "Mietshaus", management_type: "MIET" }] as never);
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  const view = await screen.findByRole("combobox", { name: "Ansicht" });
  chooseOption(view, "unit");
  fireEvent.keyDown(view, { key: "Enter" });
  expect(screen.getByRole("option", { name: "Einheit (Hausgeld)" })).toBeVisible();
  fireEvent.keyDown(view, { key: "Escape" });
  const unit = screen.getByRole("combobox", { name: "Einheit *" });
  expect(unit).toBeVisible();
  // The units of WEG objects only, by number in natural order: 2 before 10, never the rented house.
  expect(within(nativeSelect(unit)).getAllByRole("option", { hidden: true }).map(option => option.textContent)).toEqual([
    "Einheit wählen", "Sonnenhof · Einheit 2", "Sonnenhof · Einheit 10"]);
  const picker = screen.getByLabelText(/Wirtschaftsplan \(für Soll\)/);
  fireEvent.keyDown(picker, { key: "Enter" });
  expect(screen.getByRole("option", { name: "Ohne Wirtschaftsplan (nur Sonderumlagen und Ist)" })).toBeVisible();
  fireEvent.keyDown(picker, { key: "Escape" });
  expect(screen.queryByRole("option", { hidden: true, name: /kein --/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("combobox", { name: "Eigentümer *" })).not.toBeInTheDocument();
});


it("loads frozen levy dues for a unit without an economic plan using an explicit READ scope", async () => {
  vi.mocked(api.listUnits).mockResolvedValueOnce(UNIT_2);
  vi.mocked(api.listProperties).mockResolvedValueOnce(SONNENHOF);
  vi.mocked(api.unitStatement).mockResolvedValueOnce({ soll_total: "3000.00", ist_total: "0.00", balance: "3000.00", due_balance: "3000.00", not_yet_due_balance: "0.00", open_items: [], owners: [] });
  const user = userEvent.setup(); render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Ansicht" }), "unit");
  await screen.findByRole("option", { hidden: true, name: "Sonnenhof · Einheit 2" });
  chooseOption(screen.getByRole("combobox", { name: "Einheit *" }), "unit-2");
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis read" }), "weg-scope");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  await waitFor(() => expect(api.unitStatement).toHaveBeenCalledWith("unit-2", expect.any(String), expect.any(String), undefined, "weg-scope", expect.any(String)));
  expect(await screen.findByText("Rückstand 3.000,00 €")).toBeVisible();
});


const RULE = "Fällt der Termin auf einen Samstag, Sonntag oder Feiertag, gilt der nächste Werktag. "
  + "Liegt er vor dem Beginn des Plans, gilt der erste Werktag des Plans; liegt er nach dem Ende des Plans, gilt der letzte Tag des Plans.";
const NO_SOLL = "Ohne Wirtschaftsplan wird kein Hausgeld-Soll gezeigt, nur Sonderumlagen. „Hausgeld buchen“ bucht Zahlungen, nicht das Soll.";
const PAYMENTS = `${NO_SOLL} Als Ist zählen die Zahlungen der Eigentümer des Objekts, soweit sie dieser Einheit zugerechnet werden.`;

async function openUnitView() {
  vi.mocked(api.listOwnerProfiles).mockResolvedValueOnce([
    { id: "owner-1", person_id: "bernd", notes: "" }, { id: "owner-2", person_id: "carla", notes: "" }] as never);
  vi.mocked(api.listPersons).mockResolvedValueOnce([
    { id: "bernd", first_name: "Bernd", last_name: "Brandt" }, { id: "carla", first_name: "Carla", last_name: "Brandt" }] as never);
  vi.mocked(api.listUnits).mockResolvedValueOnce(UNIT_2);
  vi.mocked(api.listProperties).mockResolvedValueOnce(SONNENHOF);
  vi.mocked(api.listEconomicPlans).mockResolvedValueOnce([
    { id: "plan-26", property_id: "prop-1", plan_year: 2026, status: "finalized", monthly_due_day: 1,
      period_start: "2026-01-01", period_end: "2026-12-31" },
    { id: "plan-other", property_id: "prop-other", plan_year: 2026, status: "finalized", monthly_due_day: 1,
      period_start: "2026-01-01", period_end: "2026-12-31" }] as never);
  const user = userEvent.setup(); render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Ansicht" }), "unit");
  await screen.findByRole("option", { hidden: true, name: "Sonnenhof · Einheit 2" });
  chooseOption(screen.getByRole("combobox", { name: "Einheit *" }), "unit-2");
  return user;
}

it("says what a unit account without a plan shows and which payments count", async () => {
  await openUnitView();
  expect(screen.getByText(PAYMENTS)).toBeVisible();
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis read" }), "weg-scope");
  expect(screen.getByText(PAYMENTS)).toBeVisible();
  chooseOption(screen.getByLabelText(/Wirtschaftsplan \(für Soll\)/), "plan-26");
  expect(screen.queryByText(/Ohne Wirtschaftsplan wird kein Hausgeld-Soll gezeigt/)).not.toBeInTheDocument();
});

it("offers only the plans of the unit's WEG object", async () => {
  await openUnitView();
  const plans = screen.getByLabelText(/Wirtschaftsplan \(für Soll\)/);
  expect(within(nativeSelect(plans)).getAllByRole("option", { hidden: true }).map(option => (option as HTMLOptionElement).value)).toEqual(["", "plan-26"]);
});

it("repeats the note above the loaded account and keeps one copy of it", async () => {
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "0.00", ist_total: "400.00", balance: "-400.00", due_balance: "-400.00", not_yet_due_balance: "0.00", owners: [],
    open_items: [{ period_year: 2026, period_month: 3, payment_type: "HAUSGELD_VORSCHUSS", soll: "0.00", ist: "400.00",
      open_amount: "-400.00", due_date: null, is_due: true }],
  });
  const user = await openUnitView();
  chooseOption(screen.getByRole("combobox", { name: "Abrechnungskreis read" }), "weg-scope");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  const account = (await screen.findByRole("heading", { name: "Kontoauszug" })).closest(".card") as HTMLElement;
  expect(within(account).getByText(PAYMENTS)).toBeVisible();
  expect(screen.getAllByText(PAYMENTS)).toHaveLength(1);
  expect(api.unitStatement).toHaveBeenLastCalledWith("unit-2", expect.any(String), expect.any(String), undefined, "weg-scope", expect.any(String));
});

const OWNERS = [
  { owner_profile_id: "owner-1", valid_from: "2020-01-01", valid_to: null },
  { owner_profile_id: "owner-2", valid_from: "2020-01-01", valid_to: null },
];

it("names the owners of the period in the header of the account, by start date and then by name", async () => {
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "120.00", ist_total: "0.00", balance: "120.00", due_balance: "120.00", not_yet_due_balance: "0.00", owners: [...OWNERS].reverse(),
    open_items: [{ period_year: 2026, period_month: 1, payment_type: "HAUSGELD_VORSCHUSS", soll: "120.00", ist: "0.00",
      open_amount: "120.00", due_date: "2026-01-02", is_due: true }],
  });
  const user = await openUnitView();
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-01-01" } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2026-03-31" } });
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByText("Eigentümer im Zeitraum: Bernd Brandt, Carla Brandt")).toBeVisible();
  expect(screen.queryByText("Eigentümer unbekannt")).not.toBeInTheDocument();
});

it("names owners of one start in the order of the owner list: by last name or company", async () => {
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "0.00", ist_total: "0.00", balance: "0.00", due_balance: "0.00", not_yet_due_balance: "0.00", owners: OWNERS, open_items: [] });
  vi.mocked(api.listOwnerProfiles).mockReset().mockResolvedValue([]).mockResolvedValueOnce([
    { id: "owner-2", person_id: "carla", notes: "" }, { id: "owner-1", person_id: "bernd", notes: "" }] as never);
  const user = await openUnitView();
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByText("Eigentümer im Zeitraum: Carla Brandt, Bernd Brandt")).toBeVisible();
});

it("shows the dates of owners who change inside the period and marks a claim in a gap of the ownership history", async () => {
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "80.00", ist_total: "0.00", balance: "80.00", due_balance: "80.00", not_yet_due_balance: "0.00",
    owners: [{ owner_profile_id: "owner-1", valid_from: "2020-01-01", valid_to: "2026-02-28" },
             { owner_profile_id: "owner-2", valid_from: "2026-04-01", valid_to: null }],
    open_items: [
      { period_year: 2026, period_month: 2, payment_type: "HAUSGELD_VORSCHUSS", soll: "40.00", ist: "0.00", open_amount: "40.00", due_date: "2026-02-02", is_due: true },
      { period_year: 2026, period_month: 3, payment_type: "HAUSGELD_VORSCHUSS", soll: "40.00", ist: "0.00", open_amount: "40.00", due_date: "2026-03-02", is_due: true },
    ],
  });
  const user = await openUnitView();
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-01-01" } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: "2026-12-31" } });
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByText("Eigentümer im Zeitraum: Bernd Brandt (bis 28.02.2026), Carla Brandt (ab 01.04.2026)")).toBeVisible();
  expect(screen.getByText("März 2026").closest("tr")).toHaveTextContent("Eigentümer unbekannt");
  expect(screen.getByText("Februar 2026").closest("tr")).not.toHaveTextContent("Eigentümer unbekannt");
});

it("says so when no owner holds the unit in the period", async () => {
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "0.00", ist_total: "0.00", balance: "0.00", due_balance: "0.00", not_yet_due_balance: "0.00", owners: [], open_items: [] });
  const user = await openUnitView();
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByText("Eigentümer im Zeitraum: keiner eingetragen")).toBeVisible();
});

it("names the plan's due day and the rule and explains each Hausgeld row whose due date moved", async () => {
  const row = (month: number, due: string, type = "HAUSGELD_VORSCHUSS") => ({
    period_year: 2026, period_month: month, payment_type: type, soll: "400.00", ist: "0.00", open_amount: "400.00", due_date: due, is_due: true,
  });
  vi.mocked(api.unitStatement).mockResolvedValueOnce({
    soll_total: "1600.00", ist_total: "0.00", balance: "1600.00", due_balance: "1600.00", not_yet_due_balance: "0.00", owners: OWNERS,
    open_items: [row(1, "2026-01-02"), row(2, "2026-02-02"), row(4, "2026-04-01"), row(5, "2026-05-15", "SONDERZAHLUNG")],
  });
  const user = await openUnitView();
  chooseOption(screen.getByLabelText(/Wirtschaftsplan \(für Soll\)/), "plan-26");
  expect(screen.getByText(`Fälligkeit: jeweils zum 1. des Monats. ${RULE}`)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  const rowOf = async (period: string) => (await screen.findByText(period)).closest("tr")!;
  expect(await rowOf("Januar 2026")).toHaveTextContent("Fällig am 02.01.2026");
  expect(await rowOf("Januar 2026")).toHaveTextContent("Verschoben vom 01.01.2026");
  expect(await rowOf("Februar 2026")).toHaveTextContent("Fällig am 02.02.2026");
  expect(await rowOf("Februar 2026")).toHaveTextContent("Verschoben vom 01.02.2026");
  expect(await rowOf("April 2026")).toHaveTextContent("Fällig am 01.04.2026");
  expect(await rowOf("April 2026")).not.toHaveTextContent("Verschoben");
  // A levy has its own due date; the plan's due day says nothing about it.
  expect(await rowOf("Mai 2026")).toHaveTextContent("Fällig am 15.05.2026");
  expect(await rowOf("Mai 2026")).not.toHaveTextContent("Verschoben");
});

it("keeps a refused statement next to the accounting scope until the next edit", async () => {
  vi.mocked(api.leaseStatement).mockRejectedValueOnce(new Error("Abrechnungskreis fehlt."));
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Mietvertrag *" }), "lease-t12");
  fireEvent.click(screen.getByRole("button", { name: "Abrufen" }));
  expect((await screen.findByRole("alert")).closest("fieldset")).not.toBeNull();
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-02-01" } });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("names what is empty when a period has no ledger line", async () => {
  vi.mocked(api.leaseStatement).mockResolvedValue({
    soll_total: "0.00", ist_total: "0.00", balance: "0.00", dunning_notices: [], other_scope_ist: null,
    due_balance: "0.00", not_yet_due_balance: "0.00", open_items: [],
  });
  const user = userEvent.setup();
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: /^Mietvertrag \*$/ }), "lease-t12");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  // The ledger lists every item of the period, settled or not: it is not „Keine offenen Posten“.
  expect(await screen.findByText("Keine Posten in diesem Zeitraum vorhanden.")).toBeVisible();
  expect(screen.queryByText(/Keine offenen Posten/)).not.toBeInTheDocument();
});

it("names an unreachable server in German and marks the link to the older notices as a link", async () => {
  const { api: client } = await vi.importActual<typeof import("../api/client")>("../api/client");
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  vi.mocked(api.leaseStatement).mockImplementationOnce(() => client.get("/api/payments/mietkonto")).mockResolvedValue({
    soll_total: "0.00", ist_total: "0.00", balance: "0.00", dunning_notices: [], other_scope_ist: null,
    due_balance: "0.00", not_yet_due_balance: "0.00", open_items: [],
  });
  const user = userEvent.setup();
  render(<MemoryRouter><MietkontoPage /></MemoryRouter>);
  chooseOption(await screen.findByRole("combobox", { name: "Mietvertrag *" }), "lease-t12");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  await user.click(screen.getByRole("button", { name: "Abrufen" }));
  expect(await screen.findByRole("link", { name: "Mahnungen" })).toHaveClass("link", "underline");
  vi.unstubAllGlobals();
});
