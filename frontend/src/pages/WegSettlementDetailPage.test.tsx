import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption, nativeSelect } from "../test/select";
import { WegActionStep } from "../components/WegSettlementContext";
import { api, ApiError } from "../api/client";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import * as endpoints from "../api/endpoints";
import { wegReviewStorageKey, wegSelectionKey } from "../lib/wegSettlementContext";
import type { LoginResponse, AgendaItem, EconomicPlan, Meeting, OwnerProfile, Person, Property, RegisterEntry, Resolution, WegLine, WegOwnerBalance, WegOwnerLateBooking, WegOwnerRefundTakeBack, WegOwnerTakeBack, WegRun } from "../api/types";
import { WegSettlementDetailPage } from "./WegSettlementDetailPage";

const auth = vi.hoisted(() => ({ session: { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" } }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => auth }));

const seller = "00000000-0000-0000-0000-000000000001";
const buyer = "00000000-0000-0000-0000-000000000002";
const outsider = "00000000-0000-0000-0000-000000000003";
const runId = "10000000-0000-0000-0000-000000000001";
const nextRunId = "10000000-0000-0000-0000-000000000002";
const property: Property = { id: "property-weg", name: "WEG Haus", street: "Weg 1", zip_code: "10115", city: "Berlin", management_type: "WEG", fiscal_year_start_month: 1, mea_denominator: 1000, mea_scale_status: "CONFIRMED" };
const profiles: OwnerProfile[] = [seller, buyer, outsider].map(id => ({ id, person_id: `person-${id}`, notes: "" }));
const people: Person[] = [[seller, "Anna", "Alt"], [buyer, "Berta", "Neu"], [outsider, "Clara", "Fremd"]].map(([id, first_name, last_name]) => ({
  id: `person-${id}`, first_name, last_name, can_prepare: false, can_export: false,
  company_name: null, email: null, phone: null, street: "", zip_code: "", city: "", iban: null, bic: null, bank_name: null,
}));
const plan: EconomicPlan = {
  id: "plan-seller-only", organization_id: "org", property_id: property.id, management_mandate_id: null,
  plan_year: 2026, period_start: "2026-01-01", period_end: "2026-12-31", monthly_due_day: 1,
  reserve_contribution_total: "0.00", status: "finalized", snapshot_sha256: "a".repeat(64), engine_version: "1",
  finalized_at: "2026-01-01T10:00:00Z", finalized_by: "admin", superseded_by_id: null,
  lines: [{ id: "plan-line-seller", line_type: "ADVANCE", cost_category_code: null, owner_profile_id: seller, unit_id: "unit",
    label: "Nur Verkäufer im Nullplan", distribution_key: "MEA", distribution_base_total: "1000", distribution_base_share: "1000",
    planned_amount: "0.00", monthly_amount: "0.00", cost_group: null, sort_order: 1, note: null }],
};
function draft(id = runId): WegRun {
  return { id, organization_id: "org", property_id: property.id, run_type: "WEG_JAHRESABRECHNUNG", period_start: "2026-01-01", period_end: "2026-12-31",
    economic_plan_id: plan.id, total_cost: null, balance: null, status: "draft", snapshot_sha256: null,
    engine_version: "1", finalized_at: null, superseded_by_id: null, lines: [], delete_restriction: null };
}
function frozenLine(id: string, owner: string, amount: string): WegLine {
  return { id, line_type: "COST", addressee_owner_profile_id: owner, cost_category_code: "WASSER", label: `Festgeschriebener Anteil ${id}`,
    distribution_key: "MEA", total_amount: "365.00", distribution_base_total: "1000", distribution_base_share: "1000",
    time_share_days: owner === seller ? 181 : 184, time_share_total_days: 365, amount, sort_order: 1, note: "Unveränderter Snapshot" };
}
const noMeetings = (): { meetings: Meeting[]; entries: RegisterEntry[]; agenda: AgendaItem[]; resolutions: Resolution[] } =>
  ({ meetings: [], entries: [], agenda: [], resolutions: [] });
let meetingRecords = noMeetings();
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
function install(runs: WegRun[] = [draft()], ownersReply: (id: string) => Response | Promise<Response> = () => json([seller, buyer])) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/reserve-ledger')) return json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [], frozen: false, overdrawn: false, booking_basis: 'CASH' });
    if (url === "/api/properties") return json([property]);
    if (url === "/api/owner-profiles") return json(profiles);
    if (url === "/api/persons") return json(people);
    if (url === `/api/economic-plans/${plan.id}`) return json(plan);
    if (url.startsWith("/api/financial-input-coverage/source-options?")) return json({ items: [], next_cursor: null });
    if (url === "/api/financial-input-coverage" && init?.method === "POST") return json({ id: "coverage" }, 201);
    // A finalized statement without a resolution offers the property's accepted resolutions (#900).
    if (url === `/api/meetings?property_id=${property.id}`) return json(meetingRecords.meetings);
    if (url === `/api/meetings/register/${property.id}`) return json(meetingRecords.entries);
    for (const meeting of meetingRecords.meetings) {
      if (url === `/api/meetings/${meeting.id}/agenda`) return json(meetingRecords.agenda.filter(item => item.meeting_id === meeting.id));
      if (url === `/api/meetings/${meeting.id}/resolutions`) return json(meetingRecords.resolutions.filter(item => item.meeting_id === meeting.id));
    }
    for (const run of runs) {
      if (url === `/api/weg-settlements/${run.id}`) return json(run);
      if (url === `/api/weg-settlements/${run.id}/input-owners`) return ownersReply(run.id);
      if (url === `/api/weg-settlements/${run.id}/compute` && init?.method === "POST") return json({ ...run, total_cost: "365.00" });
    }
    throw new Error(`Unexpected request ${init?.method ?? "GET"} ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
function show() {
  return render(<ConfirmProvider><MemoryRouter initialEntries={[`/weg-abrechnungen/${runId}`]}><Link to={`/weg-abrechnungen/${nextRunId}`}>Nächster Vorgang</Link><Routes>
    <Route path="/weg-abrechnungen/:runId" element={<WegSettlementDetailPage />} />
  </Routes></MemoryRouter></ConfirmProvider>);
}

it.each(['draft', 'finalized'] as const)('stacks every %s owner statement in its own wide table', async status => {
  const hash = '0123456789abcdef'.repeat(4);
  const ownerName = 'Anna-Katharina Freifrau von Hohenzollern-Sigmaringen';
  const fetchMock = install([{ ...draft(), status, snapshot_sha256: status === 'finalized' ? hash : null,
    lines: [frozenLine('seller', seller, '7200.00'), frozenLine('buyer', buyer, '4800.00')] }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url === '/api/persons'
    ? Promise.resolve(json(people.map(person => person.id === profiles[0].person_id
      ? { ...person, first_name: 'Anna-Katharina', last_name: 'Freifrau von Hohenzollern-Sigmaringen' } : person)))
    : original(url, init));
  show();
  const owner = await screen.findByRole('heading', { name: ownerName });
  expect(owner.closest('.weg-settlement-journey')).not.toBeNull();
  for (const name of [ownerName, 'Berta Neu']) {
    const heading = screen.getByRole('heading', { name });
    const table = within(heading.parentElement!).getByRole('table');
    expect(table.parentElement).toHaveClass('table-wrap--wide');
  }
  expect(within(owner.parentElement!).getByRole('cell', { name: '7.200,00 €' })).toBeVisible();
  if (status === 'finalized') expect(screen.getByText(hash)).toBeVisible();
});

it("shows the German spelling of a stored owner-cost note and keeps the payment detail", async () => {
  const note = "nicht umlagefaehig (Eigentuemerkosten) · Zahlung 100,00 € von 200,00 €";
  install([{ ...draft(), lines: [{ ...frozenLine("seller", seller, "100.00"), note }] }]);
  show();
  expect(await screen.findByText("nicht umlagefähig (Eigentümerkosten) · Zahlung 100,00 € von 200,00 €")).toBeVisible();
});

it.each([["600.00", "Nachzahlung 600,00 €", "weg-amount--owed"], ["-600.00", "Guthaben 600,00 €", "weg-amount--credit"], ["0.00", "0,00 €", null]])(
  "gives the Abrechnungsspitze of %s the cue of its sign in the statement table, with its word and no minus", async (amount, shown, tone) => {
    install([{ ...draft(), lines: [frozenLine("seller", seller, "100.00"), { ...frozenLine("spitze", seller, amount), line_type: "ABRECHNUNGSSPITZE", label: "Abrechnungsspitze", note: null }] }]);
    show();
    const row = (await screen.findByRole("cell", { name: "Abrechnungsspitze" })).closest("tr")!;
    const figure = row.querySelector('td[data-label="Betrag"] > span')!;
    expect(figure).toHaveTextContent(new RegExp(`^${shown}$`));
    if (tone) expect(figure).toHaveClass(tone);
    else expect(figure).not.toHaveAttribute("class");
    // A cost line carries no sign cue, and the cue is a class of the design tokens, not a colour of the page.
    expect(screen.getByText("100,00 €")).not.toHaveAttribute("class");
    expect(figure).not.toHaveAttribute("style");
  });

it("shows the frozen Hausgeld balance separately from the Spitze, which is provisional without a linked resolution", async () => {
  const run = { ...draft(), status: "finalized" as const,
    lines: [frozenLine("seller", seller, "6400.00")],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: "6400.00", plan_soll: "7200.00",
      paid: "6600.00", abrechnungsspitze: "-800.00", account_balance: "600.00", payment_amount: "-200.00",
      ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-06-30" }] }] };
  install([run]); show();
  // Every engine: no „beschlossen“ without a link (#900).
  expect(await screen.findByText("Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)")).toBeVisible();
  for (const text of ["Hausgeld-Soll laut Wirtschaftsplan", "Hausgeld gezahlt", "Rückstand / Guthaben aus Hausgeld", "Zahlbetrag",
    "Guthaben 800,00 €", "7.200,00 €", "6.600,00 €", "Rückstand 600,00 €", "Guthaben 200,00 €", "Guthaben zugunsten des Eigentümers"]) {
    expect(screen.getByText(text)).toBeVisible();
  }
  expect(screen.getByText(/Einheit 1: 01.01.2026 bis 30.06.2026/)).toBeVisible();
  expect(screen.getByText(/Die Abrechnungsspitze ist vorläufig, solange kein Beschluss verknüpft ist; Rückstände/)).toBeVisible();
  expect(screen.queryByText(/beschlossen/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Einheit 1 · Anna Alt" }));
  expect(screen.getByText("Kostenanteil (Ist) · Anna Alt · alle Einheiten: 6.400,00 €")).toBeVisible();
  expect(screen.getByText(/Der Kostenanteil, die Abrechnungsspitze/)).toBeVisible();
});

it("keeps the sign of the sum of the Spitze over the owners: one owner owes 1.000,00 €, another is owed 1.300,00 € (#1401)", async () => {
  const owner = (id: string, spitze: string) => ({ owner_profile_id: id, owner_cost_total: "0.00", plan_soll: "0.00", paid: "0.00",
    abrechnungsspitze: spitze, account_balance: "0.00", payment_amount: spitze, ownership_periods: [] });
  install([{ ...draft(), status: "finalized" as const, balance: "-300.00", lines: [frozenLine("seller", seller, "0.00")],
    owner_results: [owner(seller, "1000.00"), owner(buyer, "-1300.00")] }]); show();
  const total = (await screen.findByText("Σ Abrechnungsspitze")).nextElementSibling!;
  // The sum runs in both directions, so it is a neutral balance: no word, the sign of the sum, one line.
  expect(total).toHaveTextContent(/^-300,00 €$/);
  expect(total).toHaveClass("whitespace-nowrap");
  expect(screen.queryByText("Guthaben 300,00 €")).toBeNull();
  // Each owner's own figure keeps its direction as a word.
  expect(screen.getAllByText("Nachzahlung 1.000,00 €").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Guthaben 1.300,00 €").length).toBeGreaterThan(0);
});

const unitSpitze = (over: Partial<NonNullable<WegOwnerBalance["units"]>[number]> = {}) => ({
  unit_number: "1", key_date: "2026-12-31", cost_total: "13500.00", plan_reserve_soll: "0.00", plan_advance: "12000.00",
  levy_soll: "0.00", abrechnungsspitze: "1500.00", amount: "1500.00", ...over });

it("shows the Spitze of a unit apart from the Hausgeld block, to the owner on the key date only (#899)", async () => {
  const run = { ...draft(), status: "finalized" as const, engine_version: "m4.14.0",
    // The seller bears no cost: the engine writes only her zero totals, no cost line.
    lines: [{ ...frozenLine("seller", seller, "0.00"), line_type: "OWNER_COST_TOTAL", label: "Summe anteilige Kosten (Ist)", note: null },
      frozenLine("buyer", buyer, "13500.00")],
    owner_results: [
      { owner_profile_id: seller, owner_cost_total: "0.00", plan_soll: "6000.00", paid: "6000.00", abrechnungsspitze: "0.00",
        account_balance: "0.00", payment_amount: "0.00", units: [],
        ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-06-30" }] },
      { owner_profile_id: buyer, owner_cost_total: "13500.00", plan_soll: "6000.00", paid: "6000.00", abrechnungsspitze: "1500.00",
        account_balance: "0.00", payment_amount: "1500.00", units: [unitSpitze()],
        ownership_periods: [{ unit_number: "1", valid_from: "2026-07-01", valid_to: "2026-12-31" }] }] };
  install([run]); show();
  await screen.findByLabelText("Hausgeld-Abgleich · Berta Neu");
  const buyerBlock = screen.getByLabelText("Hausgeld-Abgleich · Berta Neu");
  for (const [label, value] of [["Abrechnungsspitze erhalten (vorläufig)", "1.500,00 €"], ["Hausgeld-Soll laut Wirtschaftsplan", "6.000,00 €"],
      ["Hausgeld gezahlt", "6.000,00 €"], ["Zahlbetrag", "1.500,00 €"]]) {
    expect(within(buyerBlock).getByText(label).parentElement).toHaveTextContent(value);
  }
  expect(buyerBlock).not.toHaveTextContent("beschlossen, § 28 Abs. 2 WEG");
  expect(buyerBlock).toHaveTextContent("Zahlung an die Gemeinschaft");
  // The seller has no Spitze: no unit block, no Spitze row, and the page says why.
  const sellerBlock = screen.getByLabelText("Hausgeld-Abgleich · Anna Alt");
  expect(within(sellerBlock).queryByText(/Abrechnungsspitze erhalten/)).toBeNull();
  for (const [label, value] of [["Hausgeld-Soll laut Wirtschaftsplan", "6.000,00 €"], ["Hausgeld gezahlt", "6.000,00 €"], ["Zahlbetrag", "0,00 €"]]) {
    expect(within(sellerBlock).getByText(label).parentElement).toHaveTextContent(value);
  }
  expect(sellerBlock).toHaveTextContent("Einheit 1: Am 31.12.2026 ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.");
  expect(sellerBlock).toHaveTextContent("Einheit 1: 01.01.2026 bis 30.06.2026");
  expect(sellerBlock).not.toHaveTextContent("Kostenanteil (Ist)");
  // The seller bears no cost: no table of zeros in her card, the buyer's table stays.
  expect(within(screen.getByRole("heading", { name: "Anna Alt" }).parentElement!).queryByRole("table")).toBeNull();
  expect(within(screen.getByRole("heading", { name: "Berta Neu" }).parentElement!).getByRole("table")).toBeVisible();
  expect(screen.queryAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Einheit 1 · Anna Alt" }));
  expect(screen.queryAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Einheit 1 · Berta Neu" }));
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 1");
  expect(unit).toHaveTextContent("Einheit 1: Eigentümer am 31.12.2026");
  for (const [label, value] of [["Kosten der Einheit (Ist)", "13.500,00 €"],
      ["abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan", "12.000,00 €"], ["Abrechnungsspitze der Einheit (vorläufig)", "1.500,00 €"]]) {
    expect(within(unit).getByText(label).parentElement).toHaveTextContent(value);
  }
  // A sole owner's share is the whole Spitze, so there is no second row for it; no reserve and no levy, no row.
  expect(within(unit).queryByText(/Ihr Anteil/)).toBeNull();
  expect(within(unit).queryByText(/Rücklagenzuführung/)).toBeNull();
  expect(within(unit).queryByText(/Sonderumlage/)).toBeNull();
  expect(screen.getAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(1);
});

it("shows a co-owner's share, the planned reserve and the levy of the unit only when they are not zero (#899)", async () => {
  install([{ ...draft(), status: "finalized" as const, engine_version: "m4.14.0", lines: [frozenLine("seller", seller, "750.01")],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: "750.01", plan_soll: "0.00", paid: "0.00", abrechnungsspitze: "750.01",
      account_balance: "0.00", payment_amount: "750.01", ownership_periods: [],
      units: [unitSpitze({ cost_total: "13500.00", plan_reserve_soll: "2400.00", levy_soll: "3000.00", plan_advance: "12000.00",
        abrechnungsspitze: "900.00", amount: "450.00" })] }] }]);
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 1");
  for (const [label, value] of [["zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)", "2.400,00 €"],
      ["abzüglich Sonderumlage-Soll der Einheit", "3.000,00 €"], ["Abrechnungsspitze der Einheit (vorläufig)", "900,00 €"],
      ["Ihr Anteil an der Abrechnungsspitze (vorläufig)", "450,00 €"]]) {
    expect(within(unit).getByText(label).parentElement).toHaveTextContent(value);
  }
});

it.each(['m4.3.2', 'm4.4.0'])('explains the capped reserve payment source for %s', async engine_version => {
  install([{ ...draft(), engine_version, lines: [frozenLine('seller', seller, '4200.00')],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: '4200.00', plan_soll: '7800.00',
      paid: '7800.00', abrechnungsspitze: '0.00', account_balance: '0.00', payment_amount: '0.00',
      ownership_periods: [] }] }]);
  show();
  const inputNote = engine_version === 'm4.4.0'
    ? 'Für den Zahlbetrag zählen ausschließlich gebuchte, nicht stornierte Hausgeldzahlungen und gesondert gebuchte Rücklagenzahlungen, soweit das Hausgeld-Soll nicht bereits durch Hausgeldzahlungen gedeckt ist. Manuelle Angaben ersetzen keine Buchung.'
    : 'Für den Zahlbetrag zählen ausschließlich gebuchte, nicht stornierte Hausgeldzahlungen. Manuelle Angaben ersetzen keine Buchung.';
  expect(await screen.findByText(inputNote)).toBeVisible();
  const source = screen.getByText(/Quelle: Soll aus dem verknüpften Wirtschaftsplan/);
  const sentence = 'Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht bereits durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage.';
  if (engine_version === 'm4.4.0') expect(source).toHaveTextContent(sentence);
  else expect(source).not.toHaveTextContent(sentence);
});

it.each([
  [undefined, '(Periodenzuordnung, einschließlich Erstattungen)', 'Objekts im Abrechnungszeitraum. Der Zahlbetrag'],
  ['m4.10.0', '(Periodenzuordnung, einschließlich Erstattungen)', 'Objekts im Abrechnungszeitraum. Der Zahlbetrag'],
  ['m4.11.0', '(Periodenzuordnung, einschließlich Erstattungen)', 'Objekts im Abrechnungszeitraum. Der Zahlbetrag'],
  ['m4.12.0', '(nach Wertstellung, einschließlich Erstattungen)', 'Objekts mit Wertstellung im Abrechnungszeitraum. Der Zahlbetrag'],
  ['m4.13.0', '(nach Wertstellung, einschließlich Erstattungen)', 'Objekts mit Wertstellung im Abrechnungszeitraum. Der Zahlbetrag'],
  ['m4.14.0', '(nach Wertstellung, einschließlich Erstattungen)', 'Objekts mit Wertstellung im Abrechnungszeitraum. Der Zahlbetrag'],
])('names the basis of the paid amounts of a statement of engine %s', async (engine_version, hausgeld, levy) => {
  install([{ ...draft(), status: 'finalized' as const, ...(engine_version ? { engine_version } : {}),
    lines: [frozenLine('seller', seller, '7200.00')],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: '7200.00', plan_soll: '4200.00', paid: '4200.00',
      abrechnungsspitze: '0.00', account_balance: '0.00', payment_amount: '2000.00',
      levy_soll: '3000.00', levy_paid: '1000.00', levy_balance: '2000.00', ownership_periods: [] }] }]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent(hausgeld);
  expect(section).toHaveTextContent(levy);
  expect(section.textContent?.includes('Periodenzuordnung')).toBe(hausgeld.includes('Periodenzuordnung'));
});

it.each([
  ['m4.18.0', 'gezahlt aus gebuchten, nicht stornierten Hausgeldzahlungen dieses Eigentümers und Objekts im Abrechnungszeitraum (nach Wertstellung, einschließlich Erstattungen). Offene oder ungebuchte Zahlungen zählen nicht.', 'Eine Zahlung, die erst nach dem Abschluss ihres Jahres gebucht wurde'],
  ['m4.19.0', 'gezahlt aus gebuchten Hausgeldzahlungen dieses Eigentümers und Objekts mit Wertstellung im Abrechnungszeitraum, einschließlich Erstattungen. '
    + 'Eine Zahlung, die erst nach dem Abschluss ihres Jahres gebucht wurde, zählt einmal in der ersten noch nicht finalisierten Abrechnung; '
    + 'der Storno einer bereits abgerechneten Zahlung zählt in der Abrechnung des Jahres, in dem er gebucht wurde. Offene oder ungebuchte Zahlungen zählen nicht.', 'nicht stornierten Hausgeldzahlungen'],
])('says what the paid Hausgeld counts in a statement of engine %s', async (engine_version, sentence, absent) => {
  install([{ ...draft(), status: 'finalized' as const, engine_version, lines: [frozenLine('seller', seller, '7200.00')],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: '7200.00', plan_soll: '4200.00', paid: '4200.00',
      abrechnungsspitze: '0.00', account_balance: '0.00', payment_amount: '0.00', ownership_periods: [] }] }]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent('Quelle: Soll aus dem verknüpften Wirtschaftsplan; ' + sentence + ' Bei Eigentümerwechsel bleiben Zahlungen beim zugeordneten Eigentümer.');
  expect(section.textContent).not.toContain(absent);
});

it.each([[{ previous_period_start: '2025-01-01', previous_period_end: '2025-12-31' }, true], [undefined, false]])(
  'names the year before in one sentence only when the statement froze that it counted by the assigned month: %j (#907)',
  async (payment_transition, shown) => {
    install([{ ...draft(), status: 'finalized' as const, engine_version: 'm4.16.0', ...(payment_transition ? { payment_transition } : {}),
      lines: [frozenLine('seller', seller, '7200.00')],
      owner_results: [{ owner_profile_id: seller, owner_cost_total: '7200.00', plan_soll: '4200.00', paid: '4200.00',
        abrechnungsspitze: '0.00', account_balance: '0.00', payment_amount: '0.00', ownership_periods: [] }] }]);
    show();
    const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
    const sentence = 'Die Abrechnung für den vorherigen Zeitraum 01.01.2025 bis 31.12.2025 zählte Zahlungen nach dem zugeordneten Monat: '
      + 'Was sie bereits berücksichtigt hat, zählt hier nicht erneut; in ihrem Zeitraum eingegangene Zahlungen für spätere Monate werden hier einmalig nachgeholt, soweit sie nicht schon berücksichtigt wurden.';
    if (shown) expect(section).toHaveTextContent(sentence); else expect(section.textContent).not.toContain('zugeordneten Monat');
  });

const TAKEBACK_SENTENCE = 'Zurückgenommene Gutschriften: Eine Zahlung, die eine abgeschlossene Abrechnung gutgeschrieben hat und die danach storniert wurde, '
  + 'mindert die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.';
const takeBackStatement = (takebacks?: WegOwnerTakeBack[]): WegRun => ({ ...draft(), status: 'finalized' as const, engine_version: 'm4.19.0',
  lines: [frozenLine('seller', seller, '7200.00')],
  owner_results: [{ owner_profile_id: seller, owner_cost_total: '7200.00', plan_soll: '7200.00', paid: '600.00',
    abrechnungsspitze: '0.00', account_balance: '6600.00', payment_amount: '6600.00', ownership_periods: [], ...(takebacks ? { takebacks } : {}) }] });

it.each([
  [[{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-12-01', reversed_on: '2026-02-10', credited: [{ start: '2025-01-01', end: '2025-12-31' }], amount: '600.00' }],
    ['Hausgeld, Zahlung vom 01.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am 10.02.2026, zurückgenommen 600,00 €']],
  [[{ payment_type: 'RUECKLAGENANTEIL', value_date: '2025-07-05', reversed_on: '2027-02-10', credited: [{ start: '2025-01-01', end: '2025-12-31' }, { start: '2026-01-01', end: '2026-12-31' }], amount: '500.00' },
    { payment_type: 'SONDERZAHLUNG', value_date: '2025-03-15', reversed_on: '2027-03-01', credited: [{ start: '2024-01-01', end: '2024-12-31' }, { start: '2025-01-01', end: '2025-12-31' }, { start: '2026-01-01', end: '2026-12-31' }], amount: '1000.00' },
    { payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-04-05', reversed_on: '2027-03-02', credited: [], amount: '1200.00' }],
    ['Rücklagenanteil, Zahlung vom 05.07.2025: gutgeschrieben in den Abrechnungen 01.01.2025 bis 31.12.2025 und 01.01.2026 bis 31.12.2026, storniert am 10.02.2027, zurückgenommen 500,00 €',
      'Sonderumlage, Zahlung vom 15.03.2025: gutgeschrieben in den Abrechnungen 01.01.2024 bis 31.12.2024, 01.01.2025 bis 31.12.2025 und 01.01.2026 bis 31.12.2026, storniert am 01.03.2027, zurückgenommen 1.000,00 €',
      'Hausgeld, Zahlung vom 05.04.2025, storniert am 02.03.2027, zurückgenommen 1.200,00 €']],
])('names every credit a Storno took back, the statements that credited it, the Storno day and the amount: %#  (#1121)', async (takebacks, lines) => {
  install([takeBackStatement(takebacks as WegOwnerTakeBack[])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent(TAKEBACK_SENTENCE);
  const items = within(section).getAllByRole('listitem').map(item => item.textContent);
  expect(items).toEqual(lines);
  expect(section.textContent).not.toMatch(/zurückgenommen -/);
});

it.each([[undefined], [[]]])('names no credit taken back where the statement has none: %j (#1121)', async (takebacks) => {
  install([takeBackStatement(takebacks as WegOwnerTakeBack[] | undefined)]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section.textContent).not.toContain('Zurückgenommene Gutschriften');
  expect(within(section).queryByRole('list')).toBeNull();
});

// One sentence that is true for every line: it states only that what the closed statement does not contain counts once in this one. It says
// nothing of when the payment was booked (a prepayment that an older statement left to a later year was booked before that statement was
// finalized, rows L12 and T1 of #1122) and nothing of how much of it the closed statement holds (row H1: half of it).
const LATE_SENTENCE = 'Nachträglich gebuchte Zahlungen: Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, '
  + 'zählt sie einmal in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.';
const lateBookingStatement = (lateBookings?: WegOwnerLateBooking[], takebacks?: WegOwnerTakeBack[]): WegRun => ({ ...takeBackStatement(takebacks),
  owner_results: [{ ...takeBackStatement(takebacks).owner_results![0], ...(lateBookings ? { late_bookings: lateBookings } : {}) }] });

it.each([
  [[{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-11-20', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '600.00' }],
    ['Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 €']],
  [[{ payment_type: 'RUECKLAGENANTEIL', value_date: '2025-11-20', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '1000.00' },
    { payment_type: 'SONDERZAHLUNG', value_date: '2025-11-15', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '1000.00' },
    { payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-12-20', closed: null, amount: '1200.00' }],
    ['Rücklagenanteil, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 1.000,00 €',
      'Sonderumlage, Zahlung vom 15.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 1.000,00 €',
      'Hausgeld, Zahlung vom 20.12.2025: 1.200,00 €']],
])('names every payment credited for a year that was already closed, with its value date, the closed year and the amount: %#  (#1122)', async (lateBookings, lines) => {
  install([lateBookingStatement(lateBookings as WegOwnerLateBooking[])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent(LATE_SENTENCE);
  expect(within(section).getAllByRole('listitem').map(item => item.textContent)).toEqual(lines);
  expect(section.textContent).not.toContain('Zurückgenommene Gutschriften');
});

it('names a payment that the closed statement holds in part with the part this statement counts, and says nothing else of its amount (row H1, #1122)', async () => {
  // a payment of 1.200,00 assigned to the whole short year 2025 (01.01. to 30.06.2025) is held by that statement for 600,00; this statement
  // carries the other 600,00, which is the only amount the line shows, under the sentence that says "soweit"
  install([lateBookingStatement([{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-06-15', closed: { start: '2025-01-01', end: '2025-06-30' }, amount: '600.00' }])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent(LATE_SENTENCE);
  expect(within(section).getAllByRole('listitem').map(item => item.textContent))
    .toEqual(['Hausgeld, Zahlung vom 15.06.2025 (Abrechnung 01.01.2025 bis 30.06.2025 bereits abgeschlossen): 600,00 €']);
  expect(section.textContent).not.toContain('1.200,00');
  expect(section.textContent).not.toContain('Eine Zahlung, die in der abgeschlossenen Abrechnung');
});

it('names the credits taken back first and the late payments after them, each in its own list (#1121, #1122)', async () => {
  install([lateBookingStatement(
    [{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-11-20', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '600.00' }],
    [{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-12-01', reversed_on: '2026-02-10', credited: [{ start: '2025-01-01', end: '2025-12-31' }], amount: '600.00' }])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(within(section).getAllByRole('list')).toHaveLength(2);
  expect(section.textContent!.indexOf('Zurückgenommene Gutschriften')).toBeLessThan(section.textContent!.indexOf('Nachträglich gebuchte Zahlungen'));
});

it.each([[undefined], [[]]])('names no late payment where the statement has none: %j (#1122)', async (lateBookings) => {
  install([lateBookingStatement(lateBookings as WegOwnerLateBooking[] | undefined)]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section.textContent).not.toContain('Nachträglich gebuchte Zahlungen');
  expect(within(section).queryByRole('list')).toBeNull();
});

// The late refund of #1260: a negative amount is a refund, in the same paragraph and the same list as the late credits; the minus sign is U+2212.
it.each([
  [[{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2026-12-20', closed: { start: '2026-01-01', end: '2026-12-31' }, amount: '-100.00' }],
    ['Hausgeld, Rückzahlung vom 20.12.2026 (Abrechnung 01.01.2026 bis 31.12.2026 bereits abgeschlossen): 100,00 €']],
  [[{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-11-20', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '600.00' },
    { payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-12-20', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '-50.00' },
    { payment_type: 'RUECKLAGENANTEIL', value_date: '2025-12-05', closed: { start: '2025-01-01', end: '2025-12-31' }, amount: '-1000.00' },
    { payment_type: 'SONDERZAHLUNG', value_date: '2025-11-15', closed: null, amount: '-1250.50' }],
    ['Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 600,00 €',
      'Hausgeld, Rückzahlung vom 20.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 50,00 €',
      'Rücklagenanteil, Rückzahlung vom 05.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen): 1.000,00 €',
      'Sonderumlage, Rückzahlung vom 15.11.2025: 1.250,50 €']],
])('names a refund booked after its year was finalized beside the late credits, with its word and an unsigned amount: %#  (#1260)', async (lateBookings, lines) => {
  install([lateBookingStatement(lateBookings as WegOwnerLateBooking[])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent(LATE_SENTENCE);
  expect(within(section).getAllByRole('listitem').map(item => item.textContent)).toEqual(lines);
  expect(within(section).getAllByRole('list')).toHaveLength(1);
  expect(section.textContent).not.toMatch(/: [-\u2212]\d/);     // an amount with a direction carries its word, never a minus (#1401)
  expect(section.textContent).not.toContain('Zurückgenommene Rückzahlungen');
});

const REFUND_SENTENCE = 'Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach storniert wurde, '
  + 'erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.';
const refundStatement = (refunds?: WegOwnerRefundTakeBack[], lateBookings?: WegOwnerLateBooking[], takebacks?: WegOwnerTakeBack[]): WegRun => {
  const base = lateBookingStatement(lateBookings, takebacks);
  return { ...base, owner_results: [{ ...base.owner_results![0], ...(refunds ? { refund_takebacks: refunds } : {}) }] };
};

it.each([
  [[{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2026-11-10', reversed_on: '2027-02-14', amount: '100.00' }],
    ['Hausgeld, Rückzahlung vom 10.11.2026, storniert am 14.02.2027, wieder gutgeschrieben 100,00 €']],
  [[{ payment_type: 'RUECKLAGENANTEIL', value_date: '2026-07-05', reversed_on: '2027-02-10', amount: '1000.00' },
    { payment_type: 'SONDERZAHLUNG', value_date: '2026-03-15', reversed_on: '2027-03-01', amount: '250.50' }],
    ['Rücklagenanteil, Rückzahlung vom 05.07.2026, storniert am 10.02.2027, wieder gutgeschrieben 1.000,00 €',
      'Sonderumlage, Rückzahlung vom 15.03.2026, storniert am 01.03.2027, wieder gutgeschrieben 250,50 €']],
])('names every refund a Storno gave back, the Storno day and the amount, in a paragraph of its own: %#  (#1260)', async (refunds, lines) => {
  install([refundStatement(refunds as WegOwnerRefundTakeBack[])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section).toHaveTextContent(REFUND_SENTENCE);
  expect(within(section).getAllByRole('listitem').map(item => item.textContent)).toEqual(lines);
  expect(section.textContent).not.toContain('Zurückgenommene Gutschriften');
  expect(section.textContent).not.toContain('Nachträglich gebuchte Zahlungen');
});

it('names the credits taken back, then the refunds given back, then the late payments, each in its own list (#1121, #1260, #1122)', async () => {
  install([refundStatement(
    [{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2026-11-10', reversed_on: '2027-02-14', amount: '100.00' }],
    [{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2026-12-20', closed: { start: '2026-01-01', end: '2026-12-31' }, amount: '-100.00' }],
    [{ payment_type: 'HAUSGELD_VORSCHUSS', value_date: '2025-12-01', reversed_on: '2026-02-10', credited: [{ start: '2025-01-01', end: '2025-12-31' }], amount: '600.00' }])]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  const text = section.textContent!;
  expect(within(section).getAllByRole('list')).toHaveLength(3);
  expect(text.indexOf('Zurückgenommene Gutschriften')).toBeLessThan(text.indexOf('Zurückgenommene Rückzahlungen'));
  expect(text.indexOf('Zurückgenommene Rückzahlungen')).toBeLessThan(text.indexOf('Nachträglich gebuchte Zahlungen'));
});

it.each([[undefined], [[]]])('names no refund given back where the statement has none, and no empty paragraph: %j (#1260)', async (refunds) => {
  install([refundStatement(refunds as WegOwnerRefundTakeBack[] | undefined)]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  expect(section.textContent).not.toContain('Zurückgenommene Rückzahlungen');
  expect(within(section).queryByRole('list')).toBeNull();
});

it('shows the current opening beside the corrected balance input and reason', async () => {
  install(); show();
  expect(await screen.findByText(/Aktueller Anfangsbestand: 0,00/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Rücklagen-Anfangsbestand'), { target: { value: '5500.00' } });
  expect(screen.getByLabelText('Rücklagen-Anfangsbestand')).toHaveValue('5500.00');
  expect(screen.getByLabelText('Begründung der Rücklagenwerte')).toBeInTheDocument();
});
it('puts the lone button that takes the paid advances over in an actions row, so it fills the row on a phone like its neighbours', async () => {
  install(); show();
  expect((await screen.findByRole('button', { name: 'Aus Zahlenstand übernehmen' })).parentElement).toHaveClass('actions');
});

it('names the pending opening balance with the shared loading text and no second full stop', async () => {
  const fetchMock = install();
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url: string, init?: RequestInit) => url.endsWith('/reserve-ledger') ? new Promise<Response>(() => {}) : original(url, init));
  show();
  const sentence = await screen.findByText(/Aktueller Anfangsbestand:/);
  expect(sentence).toHaveTextContent('Aktueller Anfangsbestand: Wird geladen … Geben Sie bei einer Berichtigung');
  expect(sentence.textContent).not.toMatch(/\.\./);
});

const paymentLabel = (name: string) => `Tatsächlich gezahltes Hausgeld · ${name}`;
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); meetingRecords = noMeetings(); sessionStorage.clear(); auth.session = { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" }; });

it('keeps delete and ledger identities distinct without React console errors', async () => {
  const errors = vi.spyOn(console, 'error');
  install(); show();
  await screen.findByRole('button', { name: 'Entwurf löschen' });
  expect(errors).not.toHaveBeenCalled();
});

it('refreshes deletion eligibility after saving a reserve opening declaration', async () => {
  let protectedOpening = false;
  const fetchMock = install();
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === '/api/financial-input-coverage' && init?.method === 'POST') protectedOpening = true;
    const response = await original(url, init);
    if (url === `/api/weg-settlements/${runId}`) return json({ ...draft(), delete_restriction: protectedOpening
      ? { code: 'SETTLEMENT_DELETE_HAS_LEDGER', message: 'Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.' } : null });
    if (url.endsWith('/reserve-ledger')) return json({ ...await response.json(), opening_balance: protectedOpening ? '12500.00' : '0.00' });
    return response;
  });
  show();
  expect(await screen.findByRole('button', { name: 'Entwurf löschen' })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Rücklagen-Anfangsbestand'), { target: { value: '12500.00' } });
  fireEvent.change(screen.getByLabelText('Begründung der Rücklagenwerte'), { target: { value: 'Bankbestätigter Anfangsbestand' } });
  fireEvent.change(screen.getByLabelText('Grundlage der Prüfung'), { target: { value: 'Kontostände vollständig geprüft' } });
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: 'Datengrundlage speichern' }));
  await screen.findByText('Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.');
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByText(/Aktueller Anfangsbestand:/)).toHaveTextContent('12.500,00'));
});

it('deletes an empty annual draft after confirmation', async () => {
  install();
  const remove = vi.spyOn(endpoints, 'deleteWegDraft').mockResolvedValue();
  render(<ConfirmProvider><MemoryRouter initialEntries={[`/weg-abrechnungen/${runId}`]}><Routes>
    <Route path="/weg-abrechnungen/:runId" element={<WegSettlementDetailPage />} />
    <Route path="/weg-abrechnungen" element={<p>Abrechnungsliste</p>} />
  </Routes></MemoryRouter></ConfirmProvider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Entwurf löschen' }));
  await confirmInApp("Löschen bestätigen");
  await screen.findByText('Abrechnungsliste');
  expect(remove).toHaveBeenCalledWith(runId, false);
});

it('deletes a correction draft after a question that names the period and opens the corrected statement with a notice', async () => {
  const original: WegRun = { ...draft("10000000-0000-0000-0000-0000000000a1"), status: "finalized", snapshot_sha256: "a".repeat(64),
    finalized_at: "2027-01-10T10:00:00Z", engine_version: "m4.18.0",
    delete_restriction: { code: "SETTLEMENT_DELETE_NOT_DRAFT", message: "Nur nicht ersetzte Entwürfe können gelöscht werden." } };
  install([{ ...draft(), corrected_run_id: original.id }, original]);
  const remove = vi.spyOn(endpoints, "deleteWegDraft").mockResolvedValue();
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Den Korrekturentwurf der Abrechnung 01.01.2026 bis 31.12.2026 löschen? Die finalisierte Abrechnung 01.01.2026 bis 31.12.2026 bleibt unverändert.");
  await confirmInApp("Abbrechen");

  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Entwurf löschen" }));
  await confirmInApp("Löschen bestätigen");
  expect(await screen.findByText("Der Korrekturentwurf wurde gelöscht.")).toBeVisible();
  expect(remove).toHaveBeenCalledWith(runId, false);
  expect(screen.queryByRole("button", { name: "Entwurf löschen" })).toBeNull();
  expect(await screen.findByRole("button", { name: "Korrekturentwurf anlegen" })).toBeVisible();
});

it('keeps the question of an ordinary draft when nothing is corrected', async () => {
  install();
  vi.spyOn(endpoints, "deleteWegDraft").mockResolvedValue();
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Diesen leeren Entwurf endgültig löschen?");
  await confirmInApp("Abbrechen");

});

it('shows the sentence the server gives for a correction draft with reserve-ledger entries, without a way to delete it', async () => {
  const sentence = 'Dieser Korrekturentwurf hat eigene Einträge im Rücklagenbuch und kann nicht gelöscht werden. '
    + 'Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit „Korrektur zurücknehmen“ auf '
    + 'und finalisieren Sie danach den Korrekturentwurf.';
  install([{ ...draft(), corrected_run_id: '10000000-0000-0000-0000-0000000000a1',
    delete_restriction: { code: 'SETTLEMENT_DELETE_HAS_LEDGER', message: sentence } }]);
  show();
  expect(await screen.findByText(sentence)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).not.toBeInTheDocument();
  expect(screen.queryByText('Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.')).not.toBeInTheDocument();
});

it('shows a concurrent booking refusal and removes the unavailable delete action', async () => {
  const { ApiError } = await import('../api/client');
  install();
  vi.spyOn(endpoints, 'deleteWegDraft').mockRejectedValue(new ApiError(409,
    'Entwürfe mit Buchungen können nicht gelöscht werden.', 'SETTLEMENT_DELETE_HAS_BOOKINGS'));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Entwurf löschen' }));
  await confirmInApp("Löschen bestätigen");
  expect(await screen.findByRole('alert')).toHaveTextContent('Entwürfe mit Buchungen können nicht gelöscht werden.');
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).not.toBeInTheDocument();
});

it("reads the subject-bound input-owner IDs through the typed endpoint", async () => {
  const fetchMock = install();
  expect(endpoints.getWegInputOwners).toBeTypeOf("function");
  expect(await endpoints.getWegInputOwners(runId)).toEqual([seller, buyer]);
  expect(fetchMock).toHaveBeenCalledWith(`/api/weg-settlements/${runId}/input-owners`, expect.objectContaining({ credentials: "include" }));
});

it("uses both coverage owners despite seller-only plan lines and sends two explicit zero payments", async () => {
  const fetchMock = install(); show();
  const sellerInput = await screen.findByRole("textbox", { name: paymentLabel("Anna Alt") });
  const buyerInput = await screen.findByRole("textbox", { name: paymentLabel("Berta Neu") });
  expect(screen.getByLabelText('Begründung der Rücklagenwerte').closest('.form-grid')).not.toBeNull();
  expect(plan.lines.map(line => line.owner_profile_id)).toEqual([seller]);
  expect(sellerInput).toHaveValue(""); expect(buyerInput).toHaveValue("");
  expect(screen.queryByRole("textbox", { name: paymentLabel("Clara Fremd") })).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
  fireEvent.change(sellerInput, { target: { value: "0" } });
  expect(buyerInput).toHaveValue("");
  fireEvent.change(buyerInput, { target: { value: "0,00" } });
  fireEvent.change(screen.getByRole("textbox", { name: "Rücklagen-Anfangsbestand" }), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText('Begründung der Rücklagenwerte'), { target: { value: 'Geprüfter Import' } });
  fireEvent.change(screen.getByRole("textbox", { name: "Grundlage der Prüfung" }), { target: { value: "Beide Eigentümer und Kontoauszüge vollständig geprüft" } });
  fireEvent.click(screen.getByRole("checkbox", { name: "Alle angezeigten Beträge und Listen sind vollständig geprüft, einschließlich bestätigter Nullbeträge." }));
  fireEvent.click(screen.getByRole("button", { name: "Datengrundlage speichern" }));
  await screen.findByRole("status");
  const coverage = fetchMock.mock.calls.find(([url]) => url === "/api/financial-input-coverage")!;
  const values = { reserve_opening_balance: "0.00", reserve_override_reason: 'Geprüfter Import', paid_advances: [
    { owner_profile_id: seller, paid_total: "0.00" }, { owner_profile_id: buyer, paid_total: "0.00" },
  ] };
  expect(JSON.parse(coverage[1]!.body as string)).toMatchObject({ subject_kind: "settlement", subject_id: runId, values });
  expect(JSON.parse(coverage[1]!.body as string).values).toEqual(values);
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/compute"))).toBe(true));
  const compute = fetchMock.mock.calls.find(([url]) => url.endsWith("/compute"))!;
  expect(JSON.parse(compute[1]!.body as string)).toEqual(values);
});

it.each([403, 404, "network"] as const)("fails closed with a visible input-owner error %s, without coverage or zero fallbacks", async failure => {
  const fetchMock = install([draft()], () => {
    if (failure === "network") throw new TypeError("Owner-Liste nicht erreichbar");
    return json({ detail: "Owner-Liste nicht zugänglich" }, failure);
  }); show();
  expect(await screen.findByRole("alert")).toHaveTextContent(failure === "network" ? "WEG-Abrechnung konnte nicht geladen werden." : failure === 403 ? "Kein Zugriff. Bitte wenden Sie sich an die Verwaltung." : "WEG-Abrechnung nicht gefunden.");
  expect(screen.queryByRole("textbox", { name: paymentLabel("Anna Alt") })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Berechnen" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Datengrundlage speichern" })).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
});

it("renders finalized frozen lines without requesting current input owners or the old plan", async () => {
  const finalRun: WegRun = { ...draft(), status: "finalized", snapshot_sha256: "b".repeat(64), finalized_at: "2027-02-01T10:00:00Z",
    total_cost: "365.00", balance: "365.00", lines: [frozenLine("seller", seller, "181.00"), frozenLine("buyer", buyer, "184.00")] };
  const original = JSON.stringify(finalRun);
  const fetchMock = install([finalRun], () => { throw new Error("Finalized runs must not read live inputs"); }); show();
  expect(await screen.findByRole("heading", { name: "Anna Alt" })).toBeVisible();
  expect(screen.getByRole("heading", { name: "Berta Neu" })).toBeVisible();
  expect(screen.getByText("Festgeschriebener Anteil seller")).toBeVisible();
  expect(screen.getByText("181,00 €")).toBeVisible(); expect(screen.getByText("184,00 €")).toBeVisible();
  expect(screen.getByText("b".repeat(64))).toBeVisible();
  expect(screen.queryByRole("textbox", { name: paymentLabel("Anna Alt") })).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/input-owners") || url.startsWith("/api/economic-plans/"))).toBe(false);
  expect(JSON.stringify(finalRun)).toBe(original);
});

it("ignores late owner IDs from a previous run after route navigation", async () => {
  let finish!: (response: Response) => void;
  const fetchMock = install([draft(), draft(nextRunId)], id => id === runId
    ? new Promise<Response>(resolve => { finish = resolve; }) : json([buyer]));
  show();
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === `/api/weg-settlements/${runId}/input-owners`)).toBe(true));
  fireEvent.click(screen.getByRole("link", { name: "Nächster Vorgang" }));
  expect(await screen.findByRole("textbox", { name: paymentLabel("Berta Neu") })).toHaveValue("");
  await act(async () => { finish(json([seller, outsider])); });
  expect(screen.queryByRole("textbox", { name: paymentLabel("Anna Alt") })).not.toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: paymentLabel("Clara Fremd") })).not.toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: paymentLabel("Berta Neu") })).toHaveValue("");
});

it.each([
  ["object", { id: runId, lines: [] }],
  ["null", null],
  ["string", seller],
  ["non-string owner", [seller, 42]],
])("rejects malformed input-owner roster %s without financial fallbacks and retries explicitly", async (_label, body) => {
  let malformed = true;
  const fetchMock = install([draft()], () => json(malformed ? body : [seller, buyer]));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("Eigentümerliste hat ein ungültiges Format. Bitte erneut laden.");
  expect(screen.queryByRole("button", { name: "Berechnen" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Datengrundlage speichern" })).not.toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: paymentLabel("Anna Alt") })).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
  malformed = false;
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("textbox", { name: paymentLabel("Anna Alt") })).toHaveValue("");
  expect(screen.getByRole("textbox", { name: paymentLabel("Berta Neu") })).toHaveValue("");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/input-owners"))).toHaveLength(2);
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
});

it('does not offer editable derived reserve totals', async () => {
  install(); show();
  await screen.findByLabelText('Rücklagen-Anfangsbestand');
  expect(screen.queryByLabelText('Rücklagen-Entnahmen (Jahr)')).not.toBeInTheDocument();
});

it('refetches the computation table after a reserve correction', async () => {
  const run = { ...draft(), lines: [frozenLine('old', seller, '181.00')] };
  const fetchMock = install([run]); show();
  await screen.findByText('Festgeschriebener Anteil old');
  run.lines = [];
  vi.spyOn(endpoints, 'addReserveOverride').mockResolvedValue({ id: 'correction' });
  // The panel renders after the ledger loads; wait instead of reading it synchronously.
  fireEvent.click(await screen.findByRole('button', { name: 'Korrektur erfassen' }));
  chooseOption(screen.getByLabelText('Art'), 'OPENING');
  fireEvent.change(screen.getByLabelText(/^(Betrag|Korrigierter Anfangsbestand)/), { target: { value: '500,00' } });
  fireEvent.change(screen.getByLabelText('Begründung *'), { target: { value: 'Bankunterlagen geprüft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
  await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url === `/api/weg-settlements/${runId}`)).toHaveLength(2));
  expect(screen.queryByText('Festgeschriebener Anteil old')).not.toBeInTheDocument();
});

it.each([
  [new ApiError(404, "WEG-Abrechnung nicht gefunden."), "WEG-Abrechnung nicht gefunden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert. Bitte melden Sie sich erneut an."],
  [new Error("Synthetic network failure"), "WEG-Abrechnung konnte nicht geladen werden."],
  [new ApiError(500, "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber."), "WEG-Abrechnung konnte nicht geladen werden."],
  [new ApiError(502, "Bad Gateway"), "WEG-Abrechnung konnte nicht geladen werden."],
])("renders load errors without the API class prefix and preserves auth and fallback: %s", async (error, expected) => {
  const get = vi.spyOn(api, "get").mockRejectedValue(error);
  try {
    show();
    const rendered = await screen.findByText(expected, { exact: true });
    expect(rendered.firstChild?.textContent?.trim()).toBe(expected);
    expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  } finally { get.mockRestore(); }
});

it("renders a missing input-owner companion read as the same German missing run", async () => {
  install([draft()], () => json({ detail: "WEG-Abrechnung nicht gefunden." }, 404));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("WEG-Abrechnung nicht gefunden.");
});

it('prefills every input owner including the buyer absent from the frozen plan', async () => {
  const fetchMock = install();
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url.endsWith('/paid-advances-derived')
    ? Promise.resolve(json([{ owner_profile_id: seller, paid_total: '2400.00' },
                           { owner_profile_id: buyer, paid_total: '2400.00' }]))
    : original(url, init));
  show();
  const sellerInput = await screen.findByRole('textbox', { name: paymentLabel('Anna Alt') });
  const buyerInput = await screen.findByRole('textbox', { name: paymentLabel('Berta Neu') });
  expect(plan.lines.map(line => line.owner_profile_id)).toEqual([seller]);
  fireEvent.click(screen.getByRole('button', { name: 'Aus Zahlenstand übernehmen' }));
  await waitFor(() => expect(buyerInput).toHaveValue('2.400,00'));
  expect(sellerInput).toHaveValue('2.400,00');
});

it("sends the German amounts of the reserve and the paid Hausgeld as decimals, a typed zero as 0.00 and nothing typed as unknown", async () => {
  const fetchMock = install(); show();
  fireEvent.change(await screen.findByRole("textbox", { name: paymentLabel("Anna Alt") }), { target: { value: "2.400,00" } });
  fireEvent.change(screen.getByRole("textbox", { name: "Rücklagen-Anfangsbestand" }), { target: { value: "700,00" } });
  expect(screen.getByRole("textbox", { name: "Rücklagen-Anfangsbestand" })).toHaveAttribute("placeholder", "700,00");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/compute"))).toBe(true));
  const compute = fetchMock.mock.calls.find(([url]) => url.endsWith("/compute"))!;
  expect(JSON.parse(compute[1]!.body as string)).toMatchObject({ reserve_opening_balance: "700.00", paid_advances: [
    { owner_profile_id: seller, paid_total: "2400.00" }, { owner_profile_id: buyer, paid_total: "" },
  ] });
});

it.each([["0,00x"], ["2.400"], ["abc"]])("keeps the paid Hausgeld %j, names the owner in German and sends nothing", async typed => {
  const fetchMock = install(); show();
  const input = await screen.findByRole("textbox", { name: paymentLabel("Anna Alt") });
  fireEvent.change(input, { target: { value: typed } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByText(/Tatsächlich gezahltes Hausgeld · Anna Alt: Bitte eine Zahl wie 1\.234,56/)).toBeVisible();
  expect(input).toHaveValue(typed);
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/compute"))).toBe(false);
});

it('renders the planned reserve as a separate owner Soll line', async () => {
  install([{ ...draft(), lines: [{ ...frozenLine('reserve', seller, '3600.00'),
    line_type: 'RESERVE_SOLL', label: 'Ruecklagenzufuehrung laut Wirtschaftsplan (Soll)' }] }]);
  show();
  const heading = await screen.findByRole('heading', { name: 'Anna Alt' });
  const row = within(heading.parentElement!).getByText('Rücklagenzuführung laut Wirtschaftsplan (Soll)').closest('tr')!;
  expect(within(row).getByText('3.600,00 €')).toBeVisible();
});

it('shows the special levy as its own Soll and gezahlt rows and keeps the Zahlbetrag last', async () => {
  const levyOwner = { owner_profile_id: seller, owner_cost_total: '7200.00', plan_soll: '4200.00', paid: '4200.00',
    abrechnungsspitze: '0.00', account_balance: '0.00', payment_amount: '2000.00',
    levy_soll: '3000.00', levy_paid: '1000.00', levy_balance: '2000.00', ownership_periods: [] };
  install([{ ...draft(), status: 'finalized' as const, engine_version: 'm4.10.0',
    lines: [frozenLine('seller', seller, '7200.00')], owner_results: [levyOwner] }]);
  show();
  const section = await screen.findByLabelText('Hausgeld-Abgleich · Anna Alt');
  const rows = Array.from(section.querySelectorAll('dl > div')).map(row => row.textContent);
  expect(rows).toEqual([
    'Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)0,00 €', 'Hausgeld-Soll laut Wirtschaftsplan4.200,00 €',
    'Hausgeld gezahlt4.200,00 €', 'Rückstand / Guthaben aus Hausgeld0,00 €',
    'Sonderumlage-Soll3.000,00 €', 'Sonderumlage gezahlt1.000,00 €',
    'Rückstand / Guthaben aus SonderumlageRückstand 2.000,00 €', 'ZahlbetragZahlung 2.000,00 €']);
  expect(within(section).getByText(/Sonderumlage: Soll aus den beschlossenen Sonderumlagen/)).toBeVisible();
});

it('shows no special levy rows for a statement without levy figures', async () => {
  install([{ ...draft(), status: 'finalized' as const, engine_version: 'm4.9.0',
    lines: [frozenLine('seller', seller, '6400.00')],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: '6400.00', plan_soll: '7200.00', paid: '6600.00',
      abrechnungsspitze: '-800.00', account_balance: '600.00', payment_amount: '-200.00', ownership_periods: [] }] }]);
  show();
  expect(await screen.findByText('Rückstand / Guthaben aus Hausgeld')).toBeVisible();
  expect(screen.queryByText(/Sonderumlage/)).toBeNull();
});

// #900: the statement is finalized first, then the accepted resolution of the owners' meeting is linked once.
const meeting: Meeting = { id: "meeting-2027", organization_id: "org", property_id: property.id, meeting_date: "2027-04-20",
  location: "Gemeinschaftsraum", meeting_type: "ORDENTLICH", status: "HELD", invitation_text: null, protocol_text: null };
const resolution = (id: string, result: string, wording: string, agenda_item_id: string | null = null): Resolution => ({
  id, organization_id: "org", meeting_id: meeting.id, agenda_item_id, wording, votes_yes: 2, votes_no: 0, votes_abstain: 0,
  votes_yes_mea: null, votes_no_mea: null, votes_abstain_mea: null, result, majority_type: null });
function unitStatement(over: Partial<WegRun> = {}): WegRun {
  return { ...draft(), status: "finalized", engine_version: "m4.14.0", lines: [frozenLine("buyer", buyer, "13500.00")],
    owner_results: [{ owner_profile_id: buyer, owner_cost_total: "13500.00", plan_soll: "12000.00", paid: "12000.00",
      abrechnungsspitze: "1500.00", account_balance: "0.00", payment_amount: "1500.00", units: [unitSpitze()],
      ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-12-31" }] }], ...over };
}

it("links an accepted resolution of the property once and then shows the Spitze beschlossen on its day (#900)", async () => {
  meetingRecords = { ...noMeetings(), meetings: [meeting],
    agenda: [{ id: "top-3", organization_id: "org", meeting_id: meeting.id, item_number: 3, title: "Jahresabrechnung 2026", description: null }],
    resolutions: [resolution("accepted", "ANGENOMMEN", "Die Jahresabrechnung 2026 wird beschlossen.", "top-3"),
      resolution("rejected", "ABGELEHNT", "Das Hausgeld wird erhöht.")] };
  const run = unitStatement();
  const fetchMock = install([run]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url === `/api/weg-settlements/${runId}/resolution` && init?.method === "PUT"
    ? Promise.resolve(json({ ...run, resolution_id: "accepted", resolution_date: "2027-04-20" }))
    : original(url, init));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Berta Neu" }));
  const section = await screen.findByRole("region", { name: "Beschluss der Eigentümerversammlung" });
  expect(section).toHaveTextContent("Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.");
  expect(screen.getByText("Abrechnungsspitze der Einheit (vorläufig)")).toBeVisible();
  const choice = within(section).getByLabelText("Beschluss einmalig zuordnen");
  await waitFor(() => expect(within(nativeSelect(choice)).getAllByRole("option", { hidden: true })).toHaveLength(2));
  // Only the accepted resolution is offered, with the day of its meeting and its TOP.
  expect(within(nativeSelect(choice)).getAllByRole("option", { hidden: true })[1]).toHaveTextContent("20.04.2027 · TOP 3 · Die Jahresabrechnung 2026 wird beschlossen.");
  const button = within(section).getByRole("button", { name: "Beschluss zuordnen" });
  expect(button).toBeDisabled();
  chooseOption(choice, "accepted");
  fireEvent.click(button);
  expect(await within(section).findByText("Die Abrechnungsspitze ist am 20.04.2027 beschlossen.")).toBeVisible();
  const put = fetchMock.mock.calls.filter(([url, init]) => url === `/api/weg-settlements/${runId}/resolution` && init?.method === "PUT");
  expect(put.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([{ resolution_id: "accepted" }]);
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 1");
  expect(within(unit).getByText("Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)").parentElement).toHaveTextContent("1.500,00 €");
  const owner = screen.getByLabelText("Hausgeld-Abgleich · Berta Neu");
  expect(within(owner).getByText("Abrechnungsspitze erhalten (beschlossen am 20.04.2027) · Berta Neu · alle Einheiten").parentElement).toHaveTextContent("1.500,00 €");
  expect(owner).toHaveTextContent("und ist am 20.04.2027 beschlossen (§ 28 Abs. 2 WEG).");
  expect(owner).not.toHaveTextContent("vorläufig");
  expect(within(section).queryByRole("button", { name: "Beschluss zuordnen" })).toBeNull();
});

it("offers only a resolution that is entered in the Beschluss-Sammlung or belongs to a held meeting (#900)", async () => {
  // A planned meeting can still move, so the day of its resolution is not settled until it is entered or the meeting is held.
  const planned: Meeting = { ...meeting, id: "meeting-planned", meeting_date: "2027-06-01", status: "PLANNED" };
  const inPlanned = (id: string, result: string, wording: string): Resolution => ({ ...resolution(id, result, wording), meeting_id: planned.id });
  meetingRecords = { ...noMeetings(), meetings: [meeting, planned],
    entries: [{ id: "entry", organization_id: "org", property_id: property.id, sequence_number: 1, resolution_date: "2027-06-01",
      entry_date: "2027-05-20", location: "Gemeinschaftsraum", wording: "Eingetragen.", resolution_id: "planned-entered", result: "ANGENOMMEN",
      challenge_annotation: null, special_levies: [] }],
    resolutions: [resolution("held-accepted", "ANGENOMMEN", "Gehalten."), inPlanned("planned-open", "ANGENOMMEN", "Noch offen."),
      inPlanned("planned-entered", "ANGENOMMEN", "Eingetragen.")] };
  install([unitStatement()]); show();
  const section = await screen.findByRole("region", { name: "Beschluss der Eigentümerversammlung" });
  const choice = within(section).getByLabelText("Beschluss einmalig zuordnen");
  await waitFor(() => expect(within(nativeSelect(choice)).getAllByRole("option", { hidden: true }).length).toBeGreaterThan(1));
  expect(within(nativeSelect(choice)).getAllByRole("option", { hidden: true }).slice(1).map(option => option.textContent)).toEqual([
    "20.04.2027 · ohne TOP · Gehalten.", "01.06.2027 · ohne TOP · Eingetragen."]);
});

it("names the Beschluss-Sammlung date of a resolution in the choice and shows a refused link in German (#900)", async () => {
  meetingRecords = { ...noMeetings(), meetings: [meeting],
    entries: [{ id: "entry", organization_id: "org", property_id: property.id, sequence_number: 1, resolution_date: "2027-05-04",
      entry_date: "2027-05-04", location: "Umlaufverfahren", wording: "Beschlossen.", resolution_id: "accepted", result: "ANGENOMMEN",
      challenge_annotation: null, special_levies: [] }],
    resolutions: [resolution("accepted", "ANGENOMMEN", "Beschlossen.")] };
  const fetchMock = install([unitStatement()]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url === `/api/weg-settlements/${runId}/resolution` && init?.method === "PUT"
    ? Promise.resolve(json({ detail: "Der Beschlussbezug ist bereits festgeschrieben." }, 409))
    : original(url, init));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Berta Neu" }));
  const section = await screen.findByRole("region", { name: "Beschluss der Eigentümerversammlung" });
  const choice = within(section).getByLabelText("Beschluss einmalig zuordnen");
  await waitFor(() => expect(within(nativeSelect(choice)).getAllByRole("option", { hidden: true })[1]).toHaveTextContent("04.05.2027 · ohne TOP · Beschlossen."));
  chooseOption(choice, "accepted");
  fireEvent.click(within(section).getByRole("button", { name: "Beschluss zuordnen" }));
  expect(await screen.findByText(/Der Beschlussbezug ist bereits festgeschrieben\./)).toBeVisible();
  expect(screen.getByRole("alert").parentElement).toHaveFocus();
  expect(screen.getByText("Abrechnungsspitze der Einheit (vorläufig)")).toBeVisible();
});

it("names the day of the linked resolution in the label of a statement of an earlier engine (#900)", async () => {
  install([{ ...draft(), status: "finalized", lines: [frozenLine("seller", seller, "6400.00")], resolution_id: "accepted",
    resolution_date: "2027-04-20", owner_results: [{ owner_profile_id: seller, owner_cost_total: "6400.00", plan_soll: "7200.00",
      paid: "6600.00", abrechnungsspitze: "-800.00", account_balance: "600.00", payment_amount: "-200.00",
      ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-12-31" }] }] }]);
  show();
  expect(await screen.findByText("Abrechnungsspitze (beschlossen am 20.04.2027, § 28 Abs. 2 WEG)")).toBeVisible();
  expect(screen.getByText(/Nur die Abrechnungsspitze ist am 20\.04\.2027 beschlossen;/)).toBeVisible();
  expect(screen.getByRole("region", { name: "Beschluss der Eigentümerversammlung" })).toHaveTextContent("Die Abrechnungsspitze ist am 20.04.2027 beschlossen.");
});

// #901: the Abrechnungsspitze goes to the owners of the unit on the day of the resolution.
it("shows the unit's Spitze to the owner on the day of the resolution, who has no line in the statement (#901)", async () => {
  const day = "2027-04-20";
  install([unitStatement({ resolution_id: "accepted", resolution_date: day,
    lines: [{ ...frozenLine("seller", seller, "0.00"), line_type: "OWNER_COST_TOTAL", label: "Summe anteilige Kosten (Ist)", note: null },
      frozenLine("buyer", buyer, "13500.00")],
    owner_results: [
      { owner_profile_id: seller, owner_cost_total: "0.00", plan_soll: "6000.00", paid: "6000.00", abrechnungsspitze: "0.00",
        account_balance: "0.00", payment_amount: "0.00", units: [],
        ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-06-30" }] },
      { owner_profile_id: buyer, owner_cost_total: "13500.00", plan_soll: "6000.00", paid: "6000.00", abrechnungsspitze: "0.00",
        account_balance: "0.00", payment_amount: "0.00", units: [],
        ownership_periods: [{ unit_number: "1", valid_from: "2026-07-01", valid_to: "2026-12-31" }] },
      // Clara owns the unit on the day of the resolution but on no day of the statement period: no line, no Hausgeld figure.
      { owner_profile_id: outsider, owner_cost_total: "0.00", plan_soll: null, paid: null, abrechnungsspitze: "1500.00",
        account_balance: null, payment_amount: "1500.00", units: [unitSpitze({ key_date: day })], ownership_periods: [] }] })]);
  show();
  await screen.findByLabelText("Hausgeld-Abgleich · Clara Fremd");
  const clara = screen.getByLabelText("Hausgeld-Abgleich · Clara Fremd");
  for (const [label, value] of [["Abrechnungsspitze erhalten (beschlossen am 20.04.2027)", "1.500,00 €"], ["Zahlbetrag", "1.500,00 €"]]) {
    expect(within(clara).getByText(label).parentElement).toHaveTextContent(value);
  }
  expect(clara).toHaveTextContent("Zahlung an die Gemeinschaft");
  expect(clara).toHaveTextContent("Für Sie weist diese Abrechnung keine eigenen Hausgeld-Beträge des Abrechnungszeitraums aus, nur die Abrechnungsspitze.");
  // Nothing of her own Hausgeld is invented: no Soll, no payment, no arrears, no ownership of the period, no table.
  for (const absent of [/Hausgeld-Soll laut Wirtschaftsplan/, /Hausgeld gezahlt/, /Rückstand \/ Guthaben/, /Eigentümerzuordnung/, /vorläufig/]) {
    expect(clara).not.toHaveTextContent(absent);
  }
  expect(within(screen.getByRole("heading", { name: "Clara Fremd" }).parentElement!).queryByRole("table")).toBeNull();
  // Berta, the owner of the key date, and Anna keep their own blocks and receive nothing of the Spitze.
  for (const name of ["Berta Neu", "Anna Alt"]) {
    const owner = screen.getByLabelText(`Hausgeld-Abgleich · ${name}`);
    expect(within(owner).queryByText(/Abrechnungsspitze erhalten/)).toBeNull();
    for (const [label, value] of [["Hausgeld-Soll laut Wirtschaftsplan", "6.000,00 €"], ["Hausgeld gezahlt", "6.000,00 €"], ["Zahlbetrag", "0,00 €"]]) {
      expect(within(owner).getByText(label).parentElement).toHaveTextContent(value);
    }
    expect(owner).toHaveTextContent("Einheit 1: Am 20.04.2027 ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.");
    expect(owner).toHaveTextContent("am Tag des Beschlusses zugerechnet, Miteigentümern nach ihren Anteilen, und ist am 20.04.2027 beschlossen (§ 28 Abs. 2 WEG).");
    expect(owner).not.toHaveTextContent("am Stichtag");
  }
  // Berta's own cost lines are part of the frozen statement and stay.
  expect(within(screen.getByRole("heading", { name: "Berta Neu" }).parentElement!).getByRole("table")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Einheit 1 · Clara Fremd" }));
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 1");
  expect(screen.getAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(1);
  expect(unit).toHaveTextContent("Einheit 1: Eigentümer am 20.04.2027");
  for (const [label, value] of [["Kosten der Einheit (Ist)", "13.500,00 €"],
      ["Abrechnungsspitze der Einheit (beschlossen am 20.04.2027)", "1.500,00 €"]]) {
    expect(within(unit).getByText(label).parentElement).toHaveTextContent(value);
  }

});

it("still names the key date of the statement when the link froze no recipients (#901)", async () => {
  // A statement linked before the recipients were frozen, or of an earlier engine: the layout of #899 and #900 as it was.
  install([unitStatement({ resolution_id: "accepted", resolution_date: "2027-04-20" })]); show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Berta Neu" }));
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 1");
  expect(unit).toHaveTextContent("Einheit 1: Eigentümer am 31.12.2026");
  expect(screen.getByLabelText("Hausgeld-Abgleich · Berta Neu")).toHaveTextContent("am Stichtag 31.12.2026 zugerechnet");
});

const unpaidGarden = { code: "cost_payment_missing", component: "cost_payments", cost_entry_id: "cost-1", label: "Gartenpflege", document_number: "RE-1",
  invoice_date: "2024-12-28", gross_amount: "480.00", remainder: "480.00" };
function refuseFirstCompute() {
  const fetchMock = install(); const original = fetchMock.getMockImplementation()!;
  let computes = 0;
  fetchMock.mockImplementation(async (url, init) => {
    if (url.endsWith("/compute") && init?.method === "POST") {
      computes += 1;
      if (computes === 1) return json({ detail: { code: "financial_inputs_incomplete", blockers: [unpaidGarden],
        message: "Für „Gartenpflege“ (Rechnung RE-1 vom 28.12.2024 über 480,00 €) liegt keine Zahlung vor." } }, 422);
    }
    if (url.startsWith("/api/bank-accounts")) return json([{ id: "giro", label: "Girokonto", account_type: "LAUFEND" }, { id: "kaution", label: "Kaution", account_type: "KAUTION" }]);
    return original(url, init);
  });
  return { fetchMock, computes: () => computes };
}
const computeBodies = (fetchMock: ReturnType<typeof install>) =>
  fetchMock.mock.calls.filter(([url]) => url.endsWith("/compute")).map(([, init]) => JSON.parse(init!.body as string));

it("opens the declaration of a cost without a payment and sends the declared date and account with the next calculation (#903)", async () => {
  const { fetchMock, computes } = refuseFirstCompute(); show();
  fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  expect(await screen.findByText(/liegt keine Zahlung vor/)).toBeVisible();
  expect(computeBodies(fetchMock)[0].cost_payments).toBeUndefined();
  chooseOption(await screen.findByRole("combobox", { name: /^Zahlung · Gartenpflege · Rechnung RE-1/ }), "paid");
  fireEvent.change(screen.getByLabelText(/Zahlungsdatum · Gartenpflege/), { target: { value: "2024-12-30" } });
  expect(await screen.findByRole("option", { hidden: true, name: "Girokonto" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { hidden: true, name: "Kaution" })).toBeNull();
  chooseOption(screen.getByRole("combobox", { name: /^Gemeinschaftskonto · Gartenpflege/ }), "giro");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(computes()).toBe(2));
  expect(computeBodies(fetchMock)[1].cost_payments).toEqual([{ cost_entry_id: "cost-1", paid_on: "2024-12-30", bank_account_id: "giro" }]);
});

it("declares a cost as not paid in the year without a date and an account, and refuses a date without an account (#903)", async () => {
  const { fetchMock, computes } = refuseFirstCompute(); show();
  fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  const choose = await screen.findByRole("combobox", { name: /^Zahlung · Gartenpflege/ });
  chooseOption(choose, "paid");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByText(/Gartenpflege: Bitte geben Sie das Zahlungsdatum und das Gemeinschaftskonto/)).toBeVisible();
  expect(computes()).toBe(1);
  chooseOption(choose, "unpaid");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(computes()).toBe(2));
  expect(computeBodies(fetchMock)[1].cost_payments).toEqual([{ cost_entry_id: "cost-1", paid_on: null, bank_account_id: null }]);
});

it.each([["m4.15.0", true], ["m4.14.0", false]])("explains the payment-year rule only for a statement of engine %s: %s (#903)", async (engine, shown) => {
  install([{ ...draft(), status: "finalized", engine_version: engine, lines: [frozenLine("seller", seller, "7200.00")] }]); show();
  await screen.findByRole("heading", { name: "Anna Alt" });
  const rule = /Kosten werden im Jahr der Zahlung berücksichtigt/;
  if (shown) expect(screen.getByText(rule)).toBeVisible(); else expect(screen.queryByText(rule)).toBeNull();
});

const REFUSAL_TEXT = 'Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf der Abrechnung 01.01.2025 bis 31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.';
const earlierDraftId = '10000000-0000-0000-0000-000000000099';

function refuseFinalization(earlier: Partial<WegRun>) {
  const fetchMock = install([draft(), { ...draft(earlierDraftId), period_start: '2025-01-01', period_end: '2025-12-31', ...earlier }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === `/api/weg-settlements/${runId}/finalize` && init?.method === 'POST'
    ? json({ detail: { code: 'weg_previous_year_correction_draft', message: REFUSAL_TEXT, previous_period_start: '2025-01-01',
      previous_period_end: '2025-12-31', correction_draft_id: earlierDraftId } }, 409)
    : original(url, init));
  show();
  return fetchMock;
}

it.each([
  ['a Jahresabrechnung', 'WEG_JAHRESABRECHNUNG' as const, `/weg-abrechnungen/${earlierDraftId}`],
  ['a Vermögensbericht', 'VERMOEGENSBERICHT' as const, `/vermoegensberichte/${earlierDraftId}`],
])('shows the refusal of a finalization and opens the correction draft of the year before, %s (#1117)', async (_name, run_type, path) => {
  refuseFinalization({ run_type });
  fireEvent.click(await screen.findByRole('button', { name: 'Finalisieren' }));
  await confirmInApp("Finalisieren");
  const failure = (await screen.findByText(REFUSAL_TEXT)).closest('div')!;
  expect(failure).toHaveTextContent('Fehler:');
  expect(await within(failure).findByRole('link', { name: 'Korrekturentwurf öffnen' })).toHaveAttribute('href', path);
});

// The placement refuses a statement that cannot be built on an older one (#1118): the roster (`input-owners`) and the calculation
// both read it, so the page is told by the structured `code`, never by the text.
const OLDER_TEXT = 'Die Abrechnung 01.01.2025 bis 31.12.2025 wurde mit einer älteren Programmversion finalisiert. Diese Abrechnung lässt sich darauf nicht sicher aufbauen, weil sie eine nachträglich gebuchte Sonderzahlung ohne Sonderumlage ausweist. Für die Abrechnung 01.01.2025 bis 31.12.2025 gibt es bereits einen Korrekturentwurf. Bitte finalisieren Sie diesen Korrekturentwurf oder löschen Sie ihn und legen Sie einen neuen an; berechnen Sie diese Abrechnung danach erneut.';
const MISMATCH_TEXT = 'Die Abrechnung 01.01.2025 bis 31.12.2025 lässt sich aus den gebuchten Zahlungen nicht nachvollziehen: das gezahlte Hausgeld eines Eigentümers weicht von dem ab, was die Zahlungen zum Zeitpunkt ihrer Fertigstellung ergeben. Welche Zahlungen sie bereits berücksichtigt hat, lässt sich deshalb nicht bestimmen. Bitte korrigieren Sie diese Abrechnung und berechnen Sie die Abrechnung dieses Zeitraums danach erneut.';
const UNKNOWN_TEXT = 'Die Abrechnung 01.01.2025 bis 31.12.2025 wurde mit einer älteren Version erstellt, deren Zahlungsstand sich nicht aus den gebuchten Zahlungen herleiten lässt. Bitte korrigieren Sie diese Abrechnung und berechnen Sie die Abrechnung dieses Zeitraums danach erneut.';
const PLACEMENT_REFUSALS = [
  ['weg_older_statement_correction_required', OLDER_TEXT, { correction_draft_id: earlierDraftId }],
  ['weg_previous_year_payments_mismatch', MISMATCH_TEXT, {}],
  ['weg_previous_year_payments_unknown', UNKNOWN_TEXT, {}],
] as const;
const placementRefusal = (code: string, message: string, extra: object) => json({ detail: {
  code, message, previous_period_start: '2025-01-01', previous_period_end: '2025-12-31', ...extra } }, 422);

it.each(PLACEMENT_REFUSALS)('opens the draft whose roster is refused (%s) and shows the refusal where the calculation shows it (#1118)', async (code, message, extra) => {
  install([draft(), { ...draft(earlierDraftId), period_start: '2025-01-01', period_end: '2025-12-31' }],
    id => id === runId ? placementRefusal(code, message, extra) : json([seller, buyer]));
  show();
  expect(await screen.findByRole('heading', { name: /WEG-Jahresabrechnung/ })).toBeVisible();
  // The heading is there before the roster request has answered with its refusal.
  const failure = (await screen.findByText(message)).closest('div')!;
  expect(failure).toHaveTextContent('Fehler:');
  // The user can still delete the draft, calculate again and give the Datengrundlage; the page is not the error page.
  expect(screen.getByRole('button', { name: 'Entwurf löschen' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Berechnen' })).toBeEnabled();
  expect(screen.getByRole('heading', { name: 'Datengrundlage bestätigen' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Erneut laden' })).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/Tatsächlich gezahltes Hausgeld/)).not.toBeInTheDocument();
  const link = within(failure).queryByRole('link', { name: 'Korrekturentwurf öffnen' });
  if ('correction_draft_id' in extra) expect(await within(failure).findByRole('link', { name: 'Korrekturentwurf öffnen' })).toHaveAttribute('href', `/weg-abrechnungen/${earlierDraftId}`);
  else expect(link).toBeNull();
});

it('links the correction draft that the refusal of a calculation names, for a late Sonderzahlung of an older year (#1118)', async () => {
  const fetchMock = install([draft(), { ...draft(earlierDraftId), period_start: '2025-01-01', period_end: '2025-12-31' }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === `/api/weg-settlements/${runId}/compute` && init?.method === 'POST'
    ? placementRefusal('weg_older_statement_correction_required', OLDER_TEXT, { correction_draft_id: earlierDraftId }) : original(url, init));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Berechnen' }));
  const failure = (await screen.findByText(OLDER_TEXT)).closest('div')!;
  expect(await within(failure).findByRole('link', { name: 'Korrekturentwurf öffnen' })).toHaveAttribute('href', `/weg-abrechnungen/${earlierDraftId}`);
});

it('keeps the error page for a roster that fails for another reason (#1118)', async () => {
  install([draft()], () => json({ detail: { code: 'RESERVE_NOT_FOUND', message: 'Rücklagenabrechnung nicht gefunden.' } }, 404));
  show();
  expect(await screen.findByText('Rücklagenabrechnung nicht gefunden.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Erneut laden' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Entwurf löschen' })).not.toBeInTheDocument();
});

it('drops the link of a refusal when another message replaces it (#1117)', async () => {
  const fetchMock = refuseFinalization({});
  fireEvent.click(await screen.findByRole('button', { name: 'Finalisieren' }));
  await confirmInApp("Finalisieren");
  await screen.findByRole('link', { name: 'Korrekturentwurf öffnen' });
  const refusing = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === `/api/weg-settlements/${runId}/compute` && init?.method === 'POST'
    ? json({ detail: 'Berechnung abgelehnt.' }, 422) : refusing(url, init));
  fireEvent.click(screen.getByRole('button', { name: 'Berechnen' }));
  await screen.findByText('Berechnung abgelehnt.');
  expect(screen.queryByText(REFUSAL_TEXT)).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Korrekturentwurf öffnen' })).not.toBeInTheDocument();
});


function reviewRun(id = runId): WegRun {
  return { ...draft(id), status: "finalized", engine_version: "m4.14.0", lines: [frozenLine("anna", seller, "6400.00"), frozenLine("berta", buyer, "4266.67")],
    owner_results: [
      { owner_profile_id: seller, owner_cost_total: "6400.00", plan_soll: "7200.00", paid: "6600.00", abrechnungsspitze: "-800.00", account_balance: "600.00", payment_amount: "-200.00",
        units: [unitSpitze({ cost_total: "6400.00", plan_advance: "7200.00", abrechnungsspitze: "-800.00", amount: "-800.00" })],
        ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-12-31" }] },
      { owner_profile_id: buyer, owner_cost_total: "4266.67", plan_soll: "4800.00", paid: "4800.00", abrechnungsspitze: "-533.33", account_balance: "0.00", payment_amount: "-533.33",
        units: [unitSpitze({ unit_number: "2", cost_total: "4266.67", plan_advance: "4800.00", abrechnungsspitze: "-533.33", amount: "-533.33" })],
        ownership_periods: [{ unit_number: "2", valid_from: "2026-01-01", valid_to: "2026-12-31" }] },
    ] };
}

it("selects Anna's unit, shows the six saved amounts and returns focus from evidence and the unit", async () => {
  const fetchMock = install([reviewRun()]);
  show();
  const opener = await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" });
  expect(screen.queryAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(0);
  fireEvent.click(opener);
  expect(screen.getByRole("heading", { name: "Anna Alt" })).toHaveFocus();
  const context = screen.getByRole("region", { name: "Abrechnungskontext" });
  for (const label of ["WEG Haus", "01.01.2026 bis 31.12.2026", "Einheit 1", "Anna Alt", "Finalisiert"]) expect(context).toHaveTextContent(label);
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 1");
  const balance = screen.getByLabelText("Hausgeld-Abgleich · Anna Alt");
  for (const [region, label, amount] of [
    [unit, "Kosten der Einheit (Ist)", "6.400,00 €"], [unit, "abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan", "7.200,00 €"],
    [unit, "Abrechnungsspitze der Einheit (vorläufig)", "Guthaben 800,00 €"], [balance, "Hausgeld des Eigentümers gezahlt · Anna Alt · alle Einheiten", "6.600,00 €"],
    [balance, "Saldo aus Hausgeld des Eigentümers · Anna Alt · alle Einheiten", "Rückstand 600,00 €"], [balance, "Zahlbetrag des Eigentümers · Anna Alt · alle Einheiten", "Guthaben 200,00 €"],
  ] as const) expect(within(region).getByText(label).parentElement).toHaveTextContent(amount);
  const evidence = screen.getByRole("button", { name: "Kostenaufstellung ansehen" });
  fireEvent.click(evidence);
  expect(screen.getByRole("heading", { name: "Kostenaufstellung · Anna Alt · alle Einheiten" })).toHaveFocus();
  fireEvent.click(screen.getByRole("button", { name: "Zurück zur Einzelabrechnung" }));
  expect(evidence).toHaveFocus();
  const storageKey = wegReviewStorageKey(runId, auth.session as LoginResponse);
  expect(sessionStorage.getItem(storageKey)).toBe(wegSelectionKey({ ownerId: seller, unit: "1" }));
  fireEvent.click(screen.getByRole("button", { name: "Zurück zur Auswahl" }));
  expect(opener).toHaveFocus();
  expect(sessionStorage.getItem(storageKey)).toBeNull();
  expect(screen.queryAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Einheit 2 · Berta Neu" }));
  expect(screen.getByRole("heading", { name: "Berta Neu" })).toHaveFocus();
  expect(screen.queryByLabelText("Hausgeld-Abgleich · Anna Alt")).toBeNull();
  expect(fetchMock.mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
});

it.each(["user_id", "organization_id", "role", "run"] as const)("keeps a selection bound to its %s", async field => {
  install([reviewRun(), reviewRun(nextRunId)]);
  const view = show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 2 · Berta Neu" }));
  view.unmount();
  const reopened = show();
  expect(await screen.findByRole("button", { name: "Einheit 2 · Berta Neu" })).toHaveAttribute("aria-pressed", "true");
  if (field === "run") fireEvent.click(screen.getByRole("link", { name: "Nächster Vorgang" }));
  else {
    reopened.unmount();
    auth.session = { ...auth.session, [field]: field === "role" ? "CLERK" : "other" };
    show();
  }
  await waitFor(() => expect(screen.getByRole("button", { name: "Einheit 2 · Berta Neu" })).toHaveAttribute("aria-pressed", "false"));
});

it("discards a saved selection when access is refused", async () => {
  const fetchMock = install([reviewRun()]);
  const view = show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 2 · Berta Neu" }));
  view.unmount();
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url === `/api/weg-settlements/${runId}` ? Promise.resolve(json({ detail: "WEG-Abrechnung nicht gefunden." }, 404)) : original(url, init));
  show();
  await screen.findByRole("alert");
  expect(screen.queryByText("Berta Neu")).toBeNull();
  fetchMock.mockImplementation(original);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("button", { name: "Einheit 2 · Berta Neu" })).toHaveAttribute("aria-pressed", "false");
});

it.each(["OWNER_ADMIN", "READ_ONLY"])("explains a missing prerequisite and offers the plan step only to the writer %s", async role => {
  auth.session.role = role;
  install([{ ...draft(), economic_plan_id: null }]); show();
  await screen.findByText("Für diese Abrechnung fehlt der Wirtschaftsplan. Bitte zuerst einen finalisierten Wirtschaftsplan anlegen.");
  expect(!!screen.queryByRole("link", { name: "Zu den Wirtschaftsplänen" })).toBe(role === "OWNER_ADMIN");
  expect(!!screen.queryByRole("button", { name: "Finalisieren" })).toBe(role === "OWNER_ADMIN");
});

it("cancelling finalization keeps the selected draft intact and sends nothing", async () => {
  const fetchMock = install([{ ...reviewRun(), status: "draft" }]);
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  fireEvent.click(screen.getByRole("button", { name: "Finalisieren" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Gebuchte Zahlungen bleiben unverändert.");
  await confirmInApp("Abbrechen");

  expect(screen.getByRole("region", { name: "Abrechnungskontext" })).toHaveTextContent("Anna Alt");
  expect(fetchMock.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
});

it("shows the actual resolution state in the context and labels each table cell", async () => {
  const fetchMock = install([{ ...reviewRun(), resolution_date: "2027-04-20", resolution_id: "resolution",
    lines: [...reviewRun().lines, { ...frozenLine("opening", seller, "100.00"), addressee_owner_profile_id: null,
      line_type: "RESERVE_OPENING", distribution_key: null, total_amount: null }] }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url.endsWith('/reserve-ledger') ? Promise.resolve(json({ opening_balance: '0.00', contributions_total: '0.00', withdrawals_total: '0.00', overrides_total: '0.00', closing_balance: '0.00', planned_contributions_total: '0.00', entries: [{ kind: 'CONTRIBUTION', date: '2026-03-01', amount: '10.00' }], frozen: true, overdrawn: false, booking_basis: 'CASH' })) : original(url, init));
  show();
  await waitFor(() => expect(screen.getByRole("region", { name: "Abrechnungskontext" })).toHaveTextContent("Beschlossen am 20.04.2027"));
  expect(screen.queryByRole("region", { name: "Beschlussstatus" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Zum Beschluss" })).not.toBeInTheDocument();
  await screen.findByRole("cell", { name: "10,00 €" });
  for (const cell of screen.getAllByRole("cell")) {
    expect(cell.getAttribute("data-label") ?? cell.getAttribute("data-header")).toMatch(/.+/);
    expect(cell.textContent?.trim()).toBeTruthy();
  }
});

it.each(["OWNER_ADMIN", "CLERK"])("offers the actual unclassified-account next step only to the administrator %s", async role => {
  auth.session.role = role;
  const fetchMock = install([draft()]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url.endsWith("/compute") ? Promise.resolve(json({ detail: { code: "SCOPE_ACCOUNT_UNCLASSIFIED", message: "Das Bankkonto hat keinen Abrechnungskreis. Bitte ordnen Sie es zu." } }, 409)) : original(url, init));
  show(); fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  await screen.findByText(/Das Bankkonto hat keinen Abrechnungskreis/);
  expect(!!screen.queryByRole("link", { name: "Zu den Bankkonten" })).toBe(role === "OWNER_ADMIN");
});

it("labels every owner row as owner-wide when switching among three units", async () => {
  const run = reviewRun();
  const owner = run.owner_results![0];
  owner.units = ["1", "3", "4"].map(unit_number => ({ ...owner.units![0], unit_number }));
  owner.plan_soll = "21600.00";
  owner.owner_cost_total = "19200.00";
  owner.paid = "19800.00";
  owner.account_balance = "1800.00";
  owner.payment_amount = "-600.00";
  owner.abrechnungsspitze = "-2400.00";
  owner.levy_soll = "100.00"; owner.levy_paid = "100.00"; owner.levy_balance = "0.00";
  install([run]); show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 3 · Anna Alt" }));
  expect(screen.getByRole("region", { name: "Abrechnungskontext" })).toHaveTextContent("Einheit 3");
  expect(screen.getByLabelText("Abrechnungsspitze Einheit 3")).toBeVisible();
  expect(screen.queryByLabelText("Abrechnungsspitze Einheit 1")).toBeNull();
  const balance = screen.getByLabelText("Hausgeld-Abgleich · Anna Alt");
  const unit = screen.getByLabelText("Abrechnungsspitze Einheit 3");
  const rows = (region: HTMLElement) => Array.from(region.querySelectorAll("dt"), dt =>
    [dt.textContent, dt.nextElementSibling!.textContent!.replace(/\s/g, " ")]);
  expect(rows(unit)).toEqual([
    ["Kosten der Einheit (Ist)", "6.400,00 €"],
    ["abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan", "7.200,00 €"],
    ["Abrechnungsspitze der Einheit (vorläufig)", "Guthaben 800,00 €"],
  ]);
  expect(rows(balance)).toEqual([
    ["Abrechnungsspitze erhalten (vorläufig)", "Guthaben 2.400,00 €"],
    ["Hausgeld-Soll des Eigentümers laut Wirtschaftsplan", "21.600,00 €"],
    ["Hausgeld des Eigentümers gezahlt", "19.800,00 €"],
    ["Saldo aus Hausgeld des Eigentümers", "Rückstand 1.800,00 €"],
    ["Sonderumlage-Soll", "100,00 €"], ["Sonderumlage gezahlt", "100,00 €"],
    ["Rückstand / Guthaben aus Sonderumlage", "0,00 €"],
    ["Zahlbetrag des Eigentümers", "Guthaben 600,00 €"],
  ].map(([label, amount]) => [label + " · Anna Alt · alle Einheiten", amount]));
  const labels = [...rows(unit), ...rows(balance)].map(([label]) => label);
  expect(new Set(labels).size).toBe(labels.length);
  expect(screen.getByText(/Die erhaltene Abrechnungsspitze, die Hausgeld- und Sonderumlage-Beträge sowie der Zahlbetrag gelten für Anna Alt und alle Einheiten/)).toBeVisible();
});

it.each([
  [403, "Forbidden", "Kein Zugriff. Bitte wenden Sie sich an die Verwaltung."],
  [403, "Dafür fehlt Ihnen die Berechtigung. Bitte wenden Sie sich an Ihre Administration.", "Dafür fehlt Ihnen die Berechtigung. Bitte wenden Sie sich an Ihre Administration."],
  [403, "Sie dürfen keine Daten ändern. Bitte wenden Sie sich an Ihre Administration.", "Sie dürfen keine Daten ändern. Bitte wenden Sie sich an Ihre Administration."],
  [404, "Wirtschaftsplan nicht gefunden.", "Wirtschaftsplan nicht gefunden."],
  [404, "WEG-Abrechnung nicht gefunden.", "WEG-Abrechnung nicht gefunden."],
] as const)("retains the selected unit and localizes a refused prefill (%s %s)", async (status, detail, expected) => {
  const fetchMock = install([{ ...reviewRun(), status: "draft" }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url.endsWith("/paid-advances-derived") ? Promise.resolve(json({ detail }, status)) : original(url, init));
  show(); fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  fireEvent.click(screen.getByRole("button", { name: "Aus Zahlenstand übernehmen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  expect(screen.getByRole("heading", { name: "Anna Alt" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "true");
});

it.each([
  [403, "Beschluss darf nicht zugeordnet werden."], [404, "Beschluss in diesem Objekt nicht gefunden."],
  [409, "Die Abrechnung wurde bereits finalisiert."], [422, "Hausgeld fehlt."], [502, "Bad Gateway"],
] as const)("keeps the selection and focuses the action refusal %s", async (status, message) => {
  const fetchMock = install([{ ...reviewRun(), status: "draft" }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url.endsWith("/finalize") ? Promise.resolve(json({ detail: message }, status)) : original(url, init));
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
  try {
    show(); fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
    const input = screen.getByRole("textbox", { name: paymentLabel("Anna Alt") });
    fireEvent.change(input, { target: { value: "6.600,00" } });
    fireEvent.click(screen.getByRole("button", { name: "Finalisieren" }));
    await confirmInApp("Finalisieren");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(status === 502 ? "Aktion fehlgeschlagen. Bitte erneut versuchen." : message);
    expect(alert.parentElement).toHaveFocus();
    expect(scroll.mock.contexts).toContain(alert.parentElement);
    expect(input).toHaveValue("6.600,00");
    expect(screen.getByLabelText("Abrechnungskontext")).toHaveTextContent("Anna Alt");
    expect(sessionStorage.getItem(wegReviewStorageKey(runId, auth.session as LoginResponse))).toBe(wegSelectionKey({ ownerId: seller, unit: "1" }));
    expect(screen.getByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "true");
  } finally { Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView"); }
});

it.each(["OWNER_ADMIN", "READ_ONLY"])("shows the missing-resolution hint at the top for %s and offers the jump only to writers", async role => {
  auth.session.role = role;
  install([reviewRun()]); show();
  const hint = await screen.findByRole("region", { name: "Beschlussstatus" });
  expect(hint).toHaveTextContent("Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.");
  const picker = screen.getByRole("region", { name: "Einzelabrechnungen" });
  expect(hint.compareDocumentPosition(picker) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const jump = within(hint).queryByRole("link", { name: "Zum Beschluss" });
  if (role === "OWNER_ADMIN") {
    expect(jump).toHaveAttribute("href", "#weg-resolution");
    expect(screen.getByRole("region", { name: "Beschluss der Eigentümerversammlung" })).toHaveAttribute("id", "weg-resolution");
  } else expect(jump).toBeNull();
});

it("identifies frozen cost evidence as covering all of the owner's units", async () => {
  const run = reviewRun();
  run.owner_results![0].units!.push(unitSpitze({ unit_number: "3" }));
  run.lines[0].amount = "19900.00";
  run.owner_results![0].owner_cost_total = "19900.00";
  install([run]); show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  fireEvent.click(screen.getByRole("button", { name: "Kostenaufstellung ansehen" }));
  expect(screen.getByRole("heading", { name: "Kostenaufstellung · Anna Alt · alle Einheiten" })).toBeVisible();
  expect(screen.getByText("Gespeicherte Kostenpositionen für Anna Alt, alle Einheiten.")).toBeVisible();
  expect(screen.getByRole("cell", { name: "19.900,00 €" })).toBeVisible();
  expect(screen.getByLabelText("Abrechnungsspitze Einheit 1")).toHaveTextContent("6.400,00 €");
});

it("uses a neutral introduction for legacy owner lines without results", async () => {
  install([{ ...draft(), lines: [frozenLine("legacy", seller, "100.00")] }]);
  show();
  fireEvent.click(await screen.findByRole("button", { name: /Anna Alt$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Kostenaufstellung ansehen" }));
  expect(screen.getByText("Gespeicherte Positionen")).toBeVisible();
});

it("does not assign owner-wide figures to an object-wide line with no owner or unit", async () => {
  install([{ ...draft(), lines: [{ ...frozenLine("object", seller, "100.00"), addressee_owner_profile_id: null }] }]); show();
  fireEvent.click(await screen.findByRole("button", { name: "Rücklage des Objekts" }));
  expect(screen.getByRole("heading", { name: "Rücklage des Objekts" })).toHaveFocus();
  const context = within(screen.getByRole("region", { name: "Abrechnungskontext" }));
  for (const label of ["Einheit", "Eigentümer"]) expect(context.getByText(label).nextElementSibling?.textContent).toBe("—");
  expect(screen.queryByText(/alle Einheiten des Eigentümers/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Kostenaufstellung ansehen" }));
  expect(screen.getByText("Gespeicherte Positionen der Rücklage.")).toBeVisible();
  expect(screen.queryByText(/Die Hausgeld-Beträge und der Zahlbetrag/)).toBeNull();
  expect(screen.queryAllByLabelText(/^Abrechnungsspitze Einheit/)).toHaveLength(0);
});

it("clears the selection when a write discovers authentication is lost", async () => {
  const fetchMock = install([{ ...reviewRun(), status: "draft" }]);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) => url.endsWith("/compute") ? Promise.resolve(json({ detail: "Unauthorized" }, 401)) : original(url, init));
  show(); fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Nicht authentifiziert. Bitte melden Sie sich erneut an.");
  expect(screen.queryByRole("heading", { name: "Anna Alt" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "false");
});

it("clears the selection when the paid-advances read discovers authentication is lost", async () => {
  const requests = install([{ ...reviewRun(), status: "draft" }]);
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => url.endsWith("/paid-advances-derived")
    ? json({ detail: "Unauthorized" }, 401) : original(url, init));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  const storageKey = wegReviewStorageKey(runId, auth.session as LoginResponse);
  expect(sessionStorage.getItem(storageKey)).not.toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Aus Zahlenstand übernehmen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Nicht authentifiziert. Bitte melden Sie sich erneut an.");
  expect(screen.queryByText("Anna Alt")).not.toBeInTheDocument();
  expect(sessionStorage.getItem(storageKey)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "false");
});

it.each(["/api/properties", "/api/owner-profiles", "/api/persons", `/api/weg-settlements/${runId}/input-owners`])(
  "forgets a saved selection when authentication is lost during the companion read %s", async path => {
    const requests = install([{ ...reviewRun(), status: "draft" }]);
    const view = show();
    fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
    const storageKey = wegReviewStorageKey(runId, auth.session as LoginResponse);
    expect(sessionStorage.getItem(storageKey)).not.toBeNull();
    view.unmount();
    const original = requests.getMockImplementation()!;
    requests.mockImplementation(async (url, init) => url === path ? json({ detail: "Unauthorized" }, 401) : original(url, init));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Nicht authentifiziert. Bitte melden Sie sich erneut an.");
    expect(screen.queryByText("Anna Alt")).not.toBeInTheDocument();
    expect(sessionStorage.getItem(storageKey)).toBeNull();
    requests.mockImplementation(original);
    fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
    expect(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "false");
  });

it.each([true, false])("restores focus after a successful calculation with a selection: %s", async hasSelection => {
  install([{ ...reviewRun(), status: "draft" }]);
  show();
  const opener = await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" });
  if (hasSelection) fireEvent.click(opener);
  const compute = screen.getByRole("button", { name: "Berechnen" });
  compute.focus();
  fireEvent.click(compute);
  const expectedHeading = screen.getByRole("heading", { name: hasSelection ? "Anna Alt" : /WEG-Jahresabrechnung/ });
  await waitFor(() => expect(expectedHeading).toHaveFocus());
  expect(opener).toHaveAttribute("aria-pressed", String(hasSelection));
});

it("focuses and scrolls to the repeated local calculation refusal", async () => {
  const requests = install();
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
  try {
    show();
    fireEvent.change(await screen.findByRole("textbox", { name: paymentLabel("Anna Alt") }), { target: { value: "abc" } });
    const compute = screen.getByRole("button", { name: "Berechnen" });
    fireEvent.click(compute);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Tatsächlich gezahltes Hausgeld · Anna Alt: Bitte eine Zahl/);
    expect(alert.parentElement).toHaveFocus();
    compute.focus();
    scroll.mockClear();
    fireEvent.click(compute);
    expect(alert.parentElement).toHaveFocus();
    expect(scroll.mock.contexts).toContain(alert.parentElement);
    expect(requests.mock.calls.some(([url]) => url.endsWith("/compute"))).toBe(false);
  } finally { Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView"); }
});

const reviewRoles = ["READ_ONLY", "CLERK", "OWNER_ADMIN"];

it.each(reviewRoles)("guards draft and reserve controls for %s", async role => {
  auth.session.role = role;
  const requests = install();
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => {
    const response = await original(url, init);
    if (!url.endsWith("/reserve-ledger")) return response;
    return json({ ...await response.json(), entries: [
      { id: "entry", kind: "OVERRIDE", date: "2026-03-01", amount: "10.00", reason: "Nachtrag", can_take_back: true },
    ] });
  });
  show();
  await screen.findByText("Nachtrag");
  const writer = role !== "READ_ONLY";
  for (const name of ["Nachfolger des Wirtschaftsplans prüfen", "Entwurf löschen", "Korrektur erfassen",
    "Korrektur zurücknehmen", "Berechnen", "Finalisieren", "Datengrundlage speichern", "Aus Zahlenstand übernehmen"]) {
    expect(!!screen.queryByRole("button", { name }), name).toBe(writer);
  }
  expect(requests.mock.calls.some(([url]) => url.endsWith("/input-owners"))).toBe(writer);
  expect(screen.getByText("Eine Berechnung steht noch aus.")).toBeVisible();
  expect(screen.getByText("Die Prüfung der Einzelabrechnung ändert keine gebuchten Zahlungen.")).toBeVisible();
  expect(screen.getByText(writer ? "Noch nicht berechnet. Klicken Sie „Berechnen“." :
    "Noch nicht berechnet. Bitte lassen Sie die Abrechnung berechnen.")).toBeVisible();
  if (writer) expect(screen.getByRole("heading", { name: "Berechnung & begründete Rücklagenwerte" })).toBeVisible();
  if (writer) expect(screen.getByText("Berechnen speichert die Berechnung im Entwurf. Finalisieren speichert sie unveränderbar (GoBD). Gebuchte Zahlungen bleiben unverändert.")).toBeVisible();
});

it.each(reviewRoles)("guards corrections, resolution controls and resolution requests for %s", async role => {
  auth.session.role = role;
  const requests = install([reviewRun()]);
  show();
  const section = within(await screen.findByRole("region", { name: "Beschluss der Eigentümerversammlung" }));
  const writer = role !== "READ_ONLY";
  if (writer) {
    expect(await section.findByText("Es gibt noch keinen angenommenen Beschluss. Bitte erfassen Sie zuerst einen Beschluss der Eigentümerversammlung.")).toBeVisible();
    expect(section.getByText(/Die Abrechnungsspitze der Einheit bleibt unverändert und wird den Eigentümern am Tag des Beschlusses zugeordnet\./)).toBeVisible();
  }
  expect(!!section.queryByRole("link", { name: "Zu den Versammlungen" })).toBe(writer);
  expect(!!section.queryByRole("combobox", { name: "Beschluss einmalig zuordnen" })).toBe(writer);
  expect(!!section.queryByRole("button", { name: "Beschluss zuordnen" })).toBe(writer);
  expect(!!screen.queryByRole("button", { name: "Korrekturentwurf anlegen" })).toBe(writer);
  for (const path of ["/api/meetings?", "/api/meetings/register/"]) {
    expect(requests.mock.calls.some(([url]) => url.startsWith(path))).toBe(writer);
  }
});

it.each(["CLERK", "OWNER_ADMIN"])("focuses the coverage review after incomplete inputs for %s", async role => {
  auth.session.role = role;
  const requests = install();
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => url.endsWith("/compute")
    ? json({ detail: { code: "financial_inputs_incomplete", message: "Datengrundlage fehlt." } }, 422)
    : original(url, init));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  fireEvent.click(await screen.findByRole("button", { name: "Zur Datengrundlage" }));
  expect(screen.getByLabelText("Grundlage der Prüfung")).toHaveFocus();
});

it("formats coverage save errors in German", async () => {
  install();
  show();
  fireEvent.change(await screen.findByLabelText("Grundlage der Prüfung"), { target: { value: "Geprüft" } });
  fireEvent.click(screen.getByLabelText(/Alle angezeigten Beträge/));
  vi.spyOn(api, "post").mockRejectedValueOnce(new Error("Network failure"));
  fireEvent.click(screen.getByRole("button", { name: "Datengrundlage speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Datengrundlage konnte nicht gespeichert werden. Bitte erneut versuchen.");
});

it("forgets a removed unit after recalculation even if it returns later", async () => {
  const run = { ...reviewRun(), status: "draft" as const };
  const requests = install([run]);
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => url.endsWith("/compute")
    ? json({ ...run, lines: run.lines.slice(1), owner_results: run.owner_results!.slice(1) })
    : original(url, init));
  const view = show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  expect(screen.getByText("Die gespeicherte Berechnung steht zur Prüfung bereit.")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Einheit 1 · Anna Alt" })).toBeNull());
  view.unmount();
  show();
  expect(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "false");
});

it.each(reviewRoles)("guards the incomplete-input step for %s", role => {
  render(<WegActionStep code="financial_inputs_incomplete" role={role} />);
  expect(!!screen.queryByRole("button", { name: "Zur Datengrundlage" })).toBe(role !== "READ_ONLY");
});

it.each(["CLERK", "OWNER_ADMIN"])("offers portfolio classification only to administrators for %s", async role => {
  auth.session.role = role;
  const requests = install();
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => url.endsWith("/compute")
    ? json({ detail: { code: "SCOPE_INPUTS_UNCLASSIFIED", message: "Abrechnungskreis fehlt." } }, 409)
    : original(url, init));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  expect((await screen.findByRole("alert")).parentElement).toHaveFocus();
  expect(!!screen.queryByRole("link", { name: "Bestand prüfen" })).toBe(role === "OWNER_ADMIN");
});

it.each([
  [403, "Forbidden", "Kein Zugriff. Bitte wenden Sie sich an die Verwaltung."],
  [404, "Not Found", "WEG-Abrechnung nicht gefunden."],
] as const)("clears a denied run reload (%s) after saving the coverage review", async (status, detail, expected) => {
  const requests = install([{ ...reviewRun(), status: "draft" }]);
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" }));
  const storageKey = wegReviewStorageKey(runId, auth.session as LoginResponse);
  expect(sessionStorage.getItem(storageKey)).not.toBeNull();
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => url === `/api/weg-settlements/${runId}`
    ? json({ detail }, status) : original(url, init));
  fireEvent.change(screen.getByLabelText("Grundlage der Prüfung"), { target: { value: "Geprüft" } });
  fireEvent.click(screen.getByLabelText(/Alle angezeigten Beträge/));
  fireEvent.click(screen.getByRole("button", { name: "Datengrundlage speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  expect(screen.queryByText("Anna Alt")).toBeNull();
  expect(sessionStorage.getItem(storageKey)).toBeNull();
  requests.mockImplementation(original);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByRole("button", { name: "Einheit 1 · Anna Alt" })).toHaveAttribute("aria-pressed", "false");
});

it("explains how to retry a failed resolution load", async () => {
  const requests = install([reviewRun()]);
  const original = requests.getMockImplementation()!;
  requests.mockImplementation(async (url, init) => url.startsWith("/api/meetings?")
    ? json({ detail: "Bad Gateway" }, 502) : original(url, init));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("Beschlüsse konnten nicht geladen werden. Bitte erneut laden. Bitte laden Sie die Abrechnung erneut.");
});

it("breaks an owner's or property's name of 70 characters in the unit list, headings, balance rows and overview", async () => {
  const long = "N".repeat(70);
  const run = { ...draft(), status: "finalized" as const, lines: [frozenLine("seller", seller, "100.00")],
    owner_results: [{ owner_profile_id: seller, owner_cost_total: "100.00", plan_soll: "0.00", paid: "0.00", abrechnungsspitze: "100.00",
      account_balance: "0.00", payment_amount: "100.00", ownership_periods: [{ unit_number: "1", valid_from: "2026-01-01", valid_to: "2026-12-31" }] }] };
  const fetchMock = install([run]);
  const answer = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === "/api/persons" ? json(people.map(person => ({ ...person, first_name: long, last_name: "" })))
    : url === "/api/properties" ? json([{ ...property, name: long }]) : answer(url, init));
  const view = show();
  const unit = await screen.findByRole("button", { name: `Einheit 1 · ${long}` });
  const list = screen.getByRole("region", { name: "Einzelabrechnungen" });
  expect(list.querySelector(".breakable-token")).toHaveTextContent(long);
  expect(view.container.querySelector(".btn--data, .break-words")).toBeNull();
  expect(screen.getByRole("heading", { level: 3 }).querySelector(".breakable-token")).toHaveTextContent(long);
  expect(view.container.querySelector(".weg-overview .breakable-token")).toHaveTextContent(long);
  fireEvent.click(unit);
  const terms = Array.from(view.container.querySelectorAll(".weg-owner-balance dt"));
  expect(terms.length).toBeGreaterThan(0);
  for (const term of terms) expect(term.querySelector(".breakable-token")).toHaveTextContent(long);
});

it("asks for the accepted resolution without dashes", async () => {
  install([{ ...draft(), status: "finalized" as const, lines: [frozenLine("seller", seller, "100.00")] }]);
  show();
  expect(nativeSelect(await screen.findByRole("combobox", { name: /Beschluss einmalig zuordnen/ })).options[0].text).toBe("Angenommenen Beschluss wählen");
});

it("breaks a long invoice number of an unpaid cost in the question and in the captions of its fields", async () => {
  const number = "R".repeat(60);
  const fetchMock = install(); const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url, init) => url.endsWith("/compute") && init?.method === "POST"
    ? json({ detail: { code: "financial_inputs_incomplete", blockers: [{ ...unpaidGarden, document_number: number }], message: "Keine Zahlung." } }, 422)
    : url.startsWith("/api/bank-accounts") ? json([]) : original(url, init));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  const card = await screen.findByRole("region", { name: "Zahlung der Kosten klären" });
  chooseOption(within(card).getByRole("combobox", { name: new RegExp(`^Zahlung · Gartenpflege · Rechnung ${number}`) }), "paid");
  for (const holder of [card.querySelector("legend")!, ...card.querySelectorAll("label")])
    expect(holder.querySelector(".breakable-token")).toHaveTextContent(number);
});
