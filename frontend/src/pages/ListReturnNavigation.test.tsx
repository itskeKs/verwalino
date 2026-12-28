import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BrowserRouter, Link, MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import * as endpoints from "../api/endpoints";
import { AuthProvider } from "../auth/AuthContext";
import { AuthCtx, useAuth, type AuthContextValue } from "../auth/useAuth";
import { listRoutePaths } from "../lib/listNavigation.test-support";
import { openItemsSessionKey } from "../lib/openItemsNavigation";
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

const session = { role: "OWNER_ADMIN", user_id: "user", organization_id: "org" };
const auth: AuthContextValue = { loading: false, session, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() };
const sessionKey = openItemsSessionKey(session);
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
afterEach(() => { paged["/api/properties"] = property; cleanup(); vi.restoreAllMocks(); });

const routes = [
  { path: listRoutePaths.PropertiesPage, list: PropertiesPage, detail: PropertyDetailPage, param: "propertyId", back: /Alle Objekte/, search: "Objekte suchen" },
  { path: listRoutePaths.PersonsPage, list: PersonsPage, detail: PersonDetailPage, param: "personId", back: /Alle Personen/, search: "Personen suchen" },
  { path: listRoutePaths.AccountingScopesPage, list: AccountingScopesPage, detail: AccountingScopesPage, param: "scopeId", back: /Alle Teamrechte/, search: "Bereiche suchen" },
  { path: listRoutePaths.PropertyDataDomainsPage, list: PropertyDataDomainsPage, detail: PropertyDataDomainsPage, param: "domainId", back: /Zurück zu den Datenbereichen/, search: "Datenbereiche suchen" },
  { path: listRoutePaths.PersonDataDomainsPage, list: PersonDataDomainsPage, detail: PersonDataDomainsPage, param: "domainId", back: /Zurück zu den Datenbereichen/, search: "Datenbereiche suchen" },
  { path: listRoutePaths.PaymentsPage, list: PaymentsPage, detail: PaymentDetailPage, param: "paymentId", back: /Alle Zahlungen/, filter: "status=draft" },
  { path: listRoutePaths.CostEntriesPage, list: CostEntriesPage, detail: CostEntryDetailPage, param: "entryId", back: /Alle Kostenpositionen/, filter: "status=needs_review" },
  { path: listRoutePaths.MeetingsPage, list: MeetingsPage, detail: MeetingDetailPage, param: "meetingId", back: /Alle Versammlungen/, filter: "status=PLANNED" },
  { path: listRoutePaths.DunningNoticesPage, list: DunningNoticesPage, detail: DunningNoticeDetailPage, param: "dunningId", back: /Alle Mahnungen/, filter: "status=draft" },
  { path: listRoutePaths.SettlementsPage, list: SettlementsPage, detail: SettlementDetailPage, param: "runId", back: /Alle Abrechnungen/, filter: "status=finalized" },
  { path: listRoutePaths.BankAccountsPage, list: BankAccountsPage, detail: BankTransactionsPage, param: "id", suffix: "/umsaetze", back: /Bankkonten/, filter: "ohne_abrechnungskreis=1" },
];

function Navigation({ path }: { path: string }) {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output data-testid="location">{location.pathname}{location.search}</output><output data-testid="location-state">{JSON.stringify(location.state ?? null)}</output><Link to={path}>List navigation</Link><Link to="/">Start navigation</Link><button onClick={() => navigate(-1)}>Browser back</button><button onClick={() => navigate(1)}>Browser forward</button></>;
}

function show(route: typeof routes[number], initial: string | { pathname: string; search?: string; state: unknown }) {
  const List = route.list;
  const Detail = route.detail;
  render(<MemoryRouter initialEntries={[initial]}><AuthCtx.Provider value={auth}><Navigation path={route.path} /><Routes>
    <Route path={route.path} element={<List />} />
    <Route path={route.path + "/:" + route.param + (route.suffix ?? "")} element={<Detail />} />
    <Route path="/objekte/:propertyId/einheiten/:unitId" element={<UnitDetailPage />} />
  </Routes></AuthCtx.Provider></MemoryRouter>);
}

function row(path: string) {
  return screen.queryAllByRole("link").find(link => link.getAttribute("href") === path);
}
async function openRow(path: string) {
  await waitFor(() => expect(row(path)).toBeInTheDocument());
  fireEvent.click(row(path)!);
}

it.each(routes)("returns to the searched or filtered $path list", async route => {
  const listAddress = route.path + (route.filter ? "?" + route.filter : "");
  const selected = route.path + "/match" + (route.suffix ?? "");
  const excluded = route.path + "/other" + (route.suffix ?? "");
  show(route, listAddress);
  await waitFor(() => expect(row(selected)).toBeInTheDocument());
  if (route.search) {
    await submitSearch(route.search, "Sonnenhof", excluded);
    expect(screen.getByTestId("location").textContent).toBe(listAddress);
  }
  expect(row(excluded)).toBeUndefined();
  await openRow(selected);
  expect(screen.getByTestId("location-state")).not.toHaveTextContent("q=");
  const back = await screen.findByRole("link", { name: route.back });
  expect(back).toHaveAttribute("href", listAddress);
  fireEvent.click(back);
  await waitFor(() => expect(row(selected)).toBeInTheDocument());
  expect(screen.getByTestId("location")).toHaveTextContent(listAddress);
  expect(row(excluded)).toBeUndefined();
  if (route.search) expect(screen.getByRole("searchbox", { name: route.search })).toHaveValue("Sonnenhof");
});

async function submitSearch(label: string, value: string, excluded: string) {
  fireEvent.change(screen.getByRole("searchbox", { name: label }), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Suchen" }));
  await waitFor(() => expect(row(excluded)).toBeUndefined());
}

it("submits and clears the property query, keeps other URL parameters and restores on browser navigation", async () => {
  show(routes[0], "/objekte?tab=example");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  const search = screen.getByRole("searchbox", { name: "Objekte suchen" });
  fireEvent.change(search, { target: { value: " Sonnenhof " } });
  fireEvent.click(screen.getByRole("button", { name: "Suchen" }));
  await waitFor(() => expect(row("/objekte/other")).toBeUndefined());
  expect(screen.getByTestId("location").textContent).toBe("/objekte?tab=example");
  await openRow("/objekte/match");
  fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("Sonnenhof");
  fireEvent.click(screen.getByRole("button", { name: "Browser forward" }));
  fireEvent.click(await screen.findByRole("link", { name: /Alle Objekte/ }));
  // Native search input clear dispatches a change with an empty value.
  fireEvent.change(screen.getByRole("searchbox", { name: "Objekte suchen" }), { target: { value: "" } });
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  expect(screen.getByTestId("location")).toHaveTextContent(/^\/objekte\?tab=example$/);
});

it("returns from WEG ownership assignment to the single searched property", async () => {
  paged["/api/properties"] = { ...property, management_type: "WEG" };
  show(routes[0], "/objekte");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  await submitSearch("Objekte suchen", "Sonnenhof", "/objekte/other");
  await openRow("/objekte/match");
  fireEvent.click(await screen.findByRole("link", { name: /Eigentümer zuweisen/ }));
  await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/objekte/match/einheiten/unit"));
  fireEvent.click(await screen.findByRole("link", { name: /← Sonnenhof/ }));
  fireEvent.click(await screen.findByRole("link", { name: /Alle Objekte/ }));
  await waitFor(() => expect(row("/objekte/match")).toBeInTheDocument());
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("Sonnenhof");
  expect(row("/objekte/other")).toBeUndefined();
});

it("keeps history state when consuming the unit ownership query", async () => {
  const pathname = "/objekte/match/einheiten/unit";
  const state = { listReturn: { pathname: "/objekte", search: "", sessionKey }, extra: "kept" };
  show(routes[0], { pathname, search: "?eigentum=neu", state });
  await waitFor(() => expect(screen.getByTestId("location").textContent).toBe(pathname));
  expect(JSON.parse(screen.getByTestId("location-state").textContent!)).toEqual(state);
});

it("forwards the list address through a unit hop and resets it via list navigation", async () => {
  show(routes[0], "/objekte");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  await submitSearch("Objekte suchen", "Sonnenhof", "/objekte/other");
  await openRow("/objekte/match");
  await openRow("/objekte/match/einheiten/unit");
  fireEvent.click(await screen.findByRole("link", { name: /← Sonnenhof/ }));
  fireEvent.click(await screen.findByRole("link", { name: /Alle Objekte/ }));
  expect(screen.getByTestId("location").textContent).toBe("/objekte");
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("Sonnenhof");
  fireEvent.click(screen.getByRole("link", { name: "List navigation" }));
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
});

it.each([
  { pathname: "/objekte/match", state: null },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "?tab=example", sessionKey: "foreign:user:OWNER_ADMIN" }, listSearch: { pathname: "/objekte", sessionKey, query: "Sonnenhof" } } },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "?tab=example" } } },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/personen", search: "?q=Sonnenhof", sessionKey } } },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "//invalid", sessionKey } } },
  { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "?q=broken#hash", sessionKey } } },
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
  expect(await screen.findByRole("region", { name: "Kontoauszug importieren" })).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: /Bankkonten/ }));
  expect(screen.getByTestId("location")).toHaveTextContent("/bankkonten?ohne_abrechnungskreis=1");
  await openRow("/bankkonten/match/umsaetze");
  fireEvent.click(await screen.findByRole("button", { name: "Kontoauszug importieren" }));
  expect(await screen.findByRole("region", { name: "Kontoauszug importieren" })).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: /Bankkonten/ }));
  expect(screen.getByTestId("location")).toHaveTextContent("/bankkonten?ohne_abrechnungskreis=1");
  await waitFor(() => expect(row("/bankkonten/match/umsaetze")).toBeInTheDocument());
  expect(row("/bankkonten/other/umsaetze")).toBeUndefined();
});


it("removes an incoming free-text parameter without searching for it", async () => {
  show(routes[0], "/objekte?q=Sonnenhof&tab=example");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  expect(screen.getByTestId("location").textContent).toBe("/objekte?tab=example");
  expect(api.get).not.toHaveBeenCalledWith("/api/properties/page?q=Sonnenhof", expect.anything());
});

it("preserves filters but discards a legacy free-text parameter on a filter-only list", async () => {
  const route = routes[6];
  show(route, "/kosten?q=Sonnenhof&status=needs_review");
  await waitFor(() => expect(row("/kosten/match")).toBeInTheDocument());
  expect(row("/kosten/other")).toBeUndefined();
  expect(screen.getByTestId("location").textContent).toBe("/kosten?status=needs_review");
  await openRow("/kosten/match");
  const back = await screen.findByRole("link", { name: route.back });
  expect(back).toHaveAttribute("href", "/kosten?status=needs_review");
  fireEvent.click(back);
  expect(screen.getByTestId("location").textContent).toBe("/kosten?status=needs_review");
});

it("discards another session's filter-only return address", async () => {
  const route = routes[6];
  show(route, { pathname: "/kosten/match", state: { listReturn: {
    pathname: "/kosten", search: "?status=needs_review", sessionKey: "org:foreign:OWNER_ADMIN",
  } } });
  const back = await screen.findByRole("link", { name: route.back });
  expect(back).toHaveAttribute("href", "/kosten");
  fireEvent.click(back);
  await waitFor(() => expect(row("/kosten/other")).toBeInTheDocument());
});

it("replaces the list entry after each submitted search", async () => {
  const { history, location } = window;
  const previous = { state: history.state, url: location.href };
  const mount = () => render(<BrowserRouter><AuthCtx.Provider value={auth}><PropertiesPage /></AuthCtx.Provider></BrowserRouter>);
  try {
    history.replaceState(null, "", "/objekte");
    const length = history.length;
    const view = mount();
    for (let i = 0; i < 3; i++) {
      await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
      await submitSearch("Objekte suchen", "Sonnenhof", "/objekte/other");
      if (i < 2) fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
    }
    expect(history.length).toBe(length);
    expect(location.search).toBe("");
    view.unmount();
    mount();
    await waitFor(() => expect(row("/objekte/match")).toBeInTheDocument());
    expect(screen.getByRole("searchbox")).toHaveValue("Sonnenhof");
    expect(row("/objekte/other")).toBeUndefined();
  } finally {
    history.replaceState(previous.state, "", previous.url);
  }
});

it.each([
  { sessionKey: "foreign:user:OWNER_ADMIN", query: "Sonnenhof" },
  { sessionKey: "org:foreign:OWNER_ADMIN", query: "Sonnenhof" },
  { sessionKey, query: 42 },
  { sessionKey, query: "x".repeat(101) },
])("ignores invalid search state on a list and on its detail (%j)", async invalid => {
  const listSearch = { pathname: "/objekte", ...invalid };
  show(routes[0], { pathname: "/objekte", state: { listSearch } });
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  cleanup();
  show(routes[0], { pathname: "/objekte/match", state: { listReturn: { pathname: "/objekte", search: "?q=Sonnenhof&tab=example", sessionKey }, listSearch } });
  const back = await screen.findByRole("link", { name: /Alle Objekte/ });
  expect(back).toHaveAttribute("href", "/objekte?tab=example");
  fireEvent.click(back);
  expect(screen.getByRole("searchbox", { name: "Objekte suchen" })).toHaveValue("");
  await waitFor(() => expect(row("/objekte/other")).toBeInTheDocument());
});

function SignedInPersons() {
  const { session, loading, login, logout } = useAuth();
  if (loading) return null;
  if (!session) return <button onClick={() => void login("second@example.test", "secret")}>Sign in B</button>;
  return <><button onClick={() => void logout()}>Sign out</button><Routes>
    <Route path="/personen" element={<PersonsPage />} />
    <Route path="/" element={<p>Start</p>} />
  </Routes></>;
}

it("clears the signed-out address and ignores A's older submitted search when B signs in on the same tab", async () => {
  vi.spyOn(endpoints, "getCurrentSession").mockResolvedValue(session);
  vi.spyOn(endpoints, "logout").mockResolvedValue(undefined);
  vi.spyOn(endpoints, "login").mockResolvedValue({ ...session, user_id: "second" });
  render(<MemoryRouter initialEntries={["/personen"]}><AuthProvider><Navigation path="/personen" /><SignedInPersons /></AuthProvider></MemoryRouter>);
  await waitFor(() => expect(row("/personen/other")).toBeInTheDocument());
  await submitSearch("Personen suchen", "Sonnenhof", "/personen/other");
  fireEvent.click(screen.getByRole("link", { name: "Start navigation" }));
  await screen.findByText("Start");
  fireEvent.click(screen.getByRole("link", { name: "List navigation" }));
  await waitFor(() => expect(row("/personen/other")).toBeInTheDocument());
  await submitSearch("Personen suchen", "Sonnenhof", "/personen/other");
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  const signIn = await screen.findByRole("button", { name: "Sign in B" });
  expect(screen.getByTestId("location").textContent).toBe("/");
  expect(screen.getByTestId("location-state").textContent).toBe("null");
  fireEvent.click(signIn);
  await screen.findByText("Start");
  fireEvent.click(screen.getByRole("link", { name: "List navigation" }));
  await waitFor(() => expect(row("/personen/other")).toBeInTheDocument());
  expect(screen.getByRole("searchbox", { name: "Personen suchen" })).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
  await screen.findByText("Start");
  fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
  fireEvent.click(screen.getByRole("button", { name: "Browser back" }));
  await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/personen"));
  expect(screen.getByTestId("location-state")).toHaveTextContent("Sonnenhof");
  expect(screen.getByRole("searchbox", { name: "Personen suchen" })).toHaveValue("");
  await waitFor(() => expect(row("/personen/other")).toBeInTheDocument());
});
