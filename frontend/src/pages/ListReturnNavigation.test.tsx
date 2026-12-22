import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { PropertiesPage } from "./PropertiesPage";
import { PropertyDetailPage } from "./PropertyDetailPage";
import { UnitDetailPage } from "./UnitDetailPage";
import { PersonsPage } from "./PersonsPage";
import { PersonDetailPage } from "./PersonDetailPage";
import { AccountingScopesPage } from "./AccountingScopesPage";
import { PropertyDataDomainsPage } from "./PropertyDataDomainsPage";
import { PersonDataDomainsPage } from "./PersonDataDomainsPage";
import { PaymentsPage } from "./PaymentsPage";
import { PaymentDetailPage } from "./PaymentDetailPage";
import { CostEntriesPage } from "./CostEntriesPage";
import { CostEntryDetailPage } from "./CostEntryDetailPage";
import { MeetingsPage } from "./MeetingsPage";
import { MeetingDetailPage } from "./MeetingDetailPage";
import { DunningNoticesPage } from "./DunningNoticesPage";
import { DunningNoticeDetailPage } from "./DunningNoticeDetailPage";
import { SettlementsPage } from "./SettlementsPage";
import { SettlementDetailPage } from "./SettlementDetailPage";
import { BankAccountsPage } from "./BankAccountsPage";
import { BankTransactionsPage } from "./BankTransactionsPage";

vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { role: "OWNER_ADMIN", user_id: "user", organization_id: "org" } }) }));
vi.mock("../components/AttachmentsPanel", () => ({ AttachmentsPanel: () => null }));
vi.mock("../components/DsgvoPanel", () => ({ DsgvoPanel: () => null }));
vi.mock("../components/MeterPanel", () => ({ MeterPanel: () => null }));
vi.mock("../components/MailDispatch", () => ({ MailDispatch: () => null }));

const property = { id: "match", name: "Sonnenhof", management_type: "MIET", fiscal_year_start_month: 1, mea_scale_status: "CONFIRMED", mea_denominator: 1000 };
const person = { id: "match", first_name: "Anna", last_name: "Sonnenhof", can_prepare: true };
const scope = { id: "match", label: "Sonnenhof", property_id: "match", scope_type: "MIET", valid_from: "2026-01-01", valid_to: null };
const domain = { id: "match", label: "Sonnenhof", property_id: "match", person_id: "match", reason: "Synthetic evidence", reason_code: "INITIAL_SETUP", enforcement_status: "PREPARATION" };
const payment = { id: "match", bank_account_id: "match", property_id: "match", payment_type: "KALTMIETE", amount: "12.00", direction: "IN", value_date: "2026-01-03", status: "draft" };
const cost = { id: "match", cost_category_id: "water", property_id: "match", invoice_date: "2026-01-03", service_period_from: "2026-01-01", service_period_to: "2026-12-31", gross_amount: "12.00", vat_amount: "0.00", vat_rate: "0", document_number: "Sonnenhof", owner_distribution_key: "WOHNFLAECHE", tenant_distribution_key: "WOHNFLAECHE", tenant_apportionable: "UMLAGEFAEHIG", status: "needs_review", source: "MANUAL" };
const meeting = { id: "match", property_id: "match", meeting_date: "2026-01-03", meeting_type: "ORDENTLICH", status: "PLANNED", location: "Sonnenhof" };
const notice = { id: "match", status: "draft", level: 1, issue_date: "2026-01-03", due_date: "2026-01-16", principal_amount: "12.00", fee_amount: "0.00", interest_amount: "0.00", total_amount: "12.00", included_items: [], interest_snapshot: null };
const run = { id: "match", property_id: "match", run_type: "BK_MIETER", period_start: "2026-01-01", period_end: "2026-12-31", status: "finalized", advance_payments_total: "12.00", advance_payments_source: "MANUAL", heating_advance_payments_total: "0.00", heating_advance_payments_source: "MANUAL", total_cost: "12.00", balance: "0.00", lines: [] };
const account = { id: "match", property_id: "match", label: "Sonnenhof", account_type: "LAUFEND", accounting_scope_label: null };
const unit = { id: "unit", property_id: "match", number: "1", usage_type: "WOHNUNG", mea: null };

const paged = { "/api/properties": property, "/api/persons": person, "/api/accounting-scopes": scope, "/api/property-data-domains": domain, "/api/person-data-domains": domain };
const filtered = { "/api/payments": [payment, { ...payment, id: "other", status: "booked" }], "/api/cost-entries": [cost, { ...cost, id: "other", status: "confirmed" }], "/api/meetings": [meeting, { ...meeting, id: "other", status: "HELD" }], "/api/dunning": [notice, { ...notice, id: "other", status: "issued" }], "/api/settlements": [run, { ...run, id: "other", status: "draft" }], "/api/bank-accounts": [account, { ...account, id: "other", label: "Lindenhof", accounting_scope_label: "Other scope" }] };

beforeEach(() => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    const { pathname, searchParams } = new URL(path, "http://test");
    for (const [base, row] of Object.entries(paged)) {
      if (pathname === base + "/match") return row;
      if (pathname === base + "/page") {
        const other = { ...row, id: "other", name: "Lindenhof", label: "Lindenhof", last_name: "Lindenhof" };
        const items = searchParams.get("q") === "Sonnenhof" ? [row] : [row, other];
        return { items, next_cursor: null };
      }
    }
    for (const [base, rows] of Object.entries(filtered)) {
      if (pathname === base + "/match") return rows[0];
      if (pathname === base) {
        const status = searchParams.get("status");
        return status ? rows.filter(row => "status" in row && row.status === status) : rows;
      }
    }
    if (pathname === "/api/properties") return [property];
    if (pathname === "/api/persons") return [person];
    if (pathname === "/api/units/unit") return unit;
    if (pathname === "/api/units") return [unit];
    if (pathname === "/api/dunning/settings") return { fee_level_1: "0.00", fee_level_2: "0.00", fee_level_3: "0.00", default_interest_enabled: false, base_rate_covered_until: "2027-12-31" };
    if (pathname === "/api/bank-transactions") return { items: [], next_offset: null };
    if (pathname === "/api/organizations/me") return { id: "org", name: "Test", deletion: null };
    if (pathname.endsWith("/control")) return { mode: "compatibility", event: null };
    if (pathname.endsWith("/knowledge")) return null;
    if (pathname.endsWith("/page")) return { items: [], next_cursor: null };
    return [];
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const routes = [
  { path: "/objekte", list: PropertiesPage, detail: PropertyDetailPage, param: "propertyId", back: /Alle Objekte/, search: "Objekte suchen" },
  { path: "/personen", list: PersonsPage, detail: PersonDetailPage, param: "personId", back: /Alle Personen/, search: "Personen suchen" },
  { path: "/berechtigungen/teamrechte", list: AccountingScopesPage, detail: AccountingScopesPage, param: "scopeId", back: /Alle Teamrechte/, search: "Bereiche suchen" },
  { path: "/gebaeudedaten-rechte", list: PropertyDataDomainsPage, detail: PropertyDataDomainsPage, param: "domainId", back: /Zurück zu den Datenbereichen/, search: "Datenbereiche suchen" },
  { path: "/kontaktdaten-rechte", list: PersonDataDomainsPage, detail: PersonDataDomainsPage, param: "domainId", back: /Zurück zu den Datenbereichen/, search: "Datenbereiche suchen" },
  { path: "/zahlungen", list: PaymentsPage, detail: PaymentDetailPage, param: "paymentId", back: /Alle Zahlungen/, filter: "status=draft" },
  { path: "/kosten", list: CostEntriesPage, detail: CostEntryDetailPage, param: "entryId", back: /Alle Kostenpositionen/, filter: "status=needs_review" },
  { path: "/versammlungen", list: MeetingsPage, detail: MeetingDetailPage, param: "meetingId", back: /Alle Versammlungen/, filter: "status=PLANNED" },
  { path: "/mahnungen", list: DunningNoticesPage, detail: DunningNoticeDetailPage, param: "dunningId", back: /Alle Mahnungen/, filter: "status=draft" },
  { path: "/abrechnungen", list: SettlementsPage, detail: SettlementDetailPage, param: "runId", back: /Alle Abrechnungen/, filter: "status=finalized" },
  { path: "/bankkonten", list: BankAccountsPage, detail: BankTransactionsPage, param: "id", suffix: "/umsaetze", back: /Bankkonten/, filter: "ohne_abrechnungskreis=1" },
];

function Navigation({ path }: { path: string }) {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output data-testid="location">{location.pathname}{location.search}</output><Link to={path}>List navigation</Link><button onClick={() => navigate(-1)}>Browser back</button><button onClick={() => navigate(1)}>Browser forward</button></>;
}

function show(route: typeof routes[number], initial: string | { pathname: string; state: unknown }) {
  const List = route.list;
  const Detail = route.detail;
  render(<MemoryRouter initialEntries={[initial]}><Navigation path={route.path} /><Routes>
    <Route path={route.path} element={<List />} />
    <Route path={route.path + "/:" + route.param + (route.suffix ?? "")} element={<Detail />} />
    <Route path="/objekte/:propertyId/einheiten/:unitId" element={<UnitDetailPage />} />
  </Routes></MemoryRouter>);
}

function row(path: string) {
  return screen.queryAllByRole("link").find(link => link.getAttribute("href") === path);
}
async function openRow(path: string) {
  await waitFor(() => expect(row(path)).toBeInTheDocument());
  fireEvent.click(row(path)!);
}

it.each(routes)("returns to the searched or filtered $path list", async route => {
  const query = route.filter ?? "q=Sonnenhof";
  const listAddress = route.path + "?" + query;
  const selected = route.path + "/match" + (route.suffix ?? "");
  const excluded = route.path + "/other" + (route.suffix ?? "");
  show(route, listAddress);
  await waitFor(() => expect(row(selected)).toBeInTheDocument());
  expect(row(excluded)).toBeUndefined();
  if (route.search) expect(screen.getByRole("searchbox", { name: route.search })).toHaveValue("Sonnenhof");
  await openRow(selected);
  fireEvent.click(await screen.findByRole("link", { name: route.back }));
  await waitFor(() => expect(row(selected)).toBeInTheDocument());
  expect(screen.getByTestId("location")).toHaveTextContent(listAddress);
  expect(row(excluded)).toBeUndefined();
  if (route.search) expect(screen.getByRole("searchbox", { name: route.search })).toHaveValue("Sonnenhof");
});

it("submits and clears the property query, keeps other URL parameters and restores on browser navigation", async () => {
  show(routes[0], "/objekte?tab=example");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  const search = screen.getByRole("searchbox", { name: "Objekte suchen" });
  fireEvent.change(search, { target: { value: " Sonnenhof " } });
  fireEvent.click(screen.getByRole("button", { name: "Suchen" }));
  await waitFor(() => expect(row("/objekte/other")).toBeUndefined());
  expect(screen.getByTestId("location")).toHaveTextContent("/objekte?tab=example&q=Sonnenhof");
  await openRow("/objekte/match");
  fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("Sonnenhof");
  fireEvent.click(screen.getByRole("button", { name: "Browser forward" }));
  fireEvent.click(await screen.findByRole("link", { name: /Alle Objekte/ }));
  fireEvent.change(screen.getByRole("searchbox", { name: "Objekte suchen" }), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Suchen" }));
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  expect(screen.getByTestId("location")).toHaveTextContent(/^\/objekte\?tab=example$/);
});

it("forwards the list address through a unit hop and resets it via list navigation", async () => {
  show(routes[0], "/objekte?q=Sonnenhof");
  await openRow("/objekte/match");
  await openRow("/objekte/match/einheiten/unit");
  fireEvent.click(await screen.findByRole("link", { name: /← Sonnenhof/ }));
  fireEvent.click(await screen.findByRole("link", { name: /Alle Objekte/ }));
  expect(screen.getByTestId("location")).toHaveTextContent("/objekte?q=Sonnenhof");
  fireEvent.click(screen.getByRole("link", { name: "List navigation" }));
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
});

it.each([
  { pathname: "/objekte/match", state: null },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/personen", search: "?q=Sonnenhof" } } },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "//invalid" } } },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "?q=broken#hash" } } },
])("returns a deep or unrelated property entry to the bare list (%j)", async entry => {
  show(routes[0], entry);
  fireEvent.click(await screen.findByRole("link", { name: /Alle Objekte/ }));
  expect(screen.getByTestId("location")).toHaveTextContent(/^\/objekte$/);
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
});

it("retains the filtered bank list when opening imports from either row action", async () => {
  const route = routes[10];
  show(route, "/bankkonten?ohne_abrechnungskreis=1");
  await openRow("/bankkonten/match/umsaetze?import=1");
  expect(screen.getByRole("region", { name: "Kontoauszug importieren" })).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: /Bankkonten/ }));
  expect(screen.getByTestId("location")).toHaveTextContent("/bankkonten?ohne_abrechnungskreis=1");
  await openRow("/bankkonten/match/umsaetze");
  fireEvent.click(screen.getByRole("button", { name: "Kontoauszug importieren" }));
  expect(screen.getByRole("region", { name: "Kontoauszug importieren" })).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: /Bankkonten/ }));
  expect(screen.getByTestId("location")).toHaveTextContent("/bankkonten?ohne_abrechnungskreis=1");
  await waitFor(() => expect(row("/bankkonten/match/umsaetze")).toBeInTheDocument());
  expect(row("/bankkonten/other/umsaetze")).toBeUndefined();
});

it("removes an explicitly empty query from the list address on submission", async () => {
  show(routes[0], "/objekte?q=&tab=example");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Suchen" }));
  expect(screen.getByTestId("location")).toHaveTextContent(/^\/objekte\?tab=example$/);
});
