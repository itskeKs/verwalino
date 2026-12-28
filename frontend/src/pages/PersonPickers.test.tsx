import type { ReactNode } from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import cases from "../../../backend/tests/person_names.json";
import { AuthCtx } from "../auth/useAuth";
import { nativeSelect } from "../test/select";
import { BankTransactionsPage } from "./BankTransactionsPage";
import { CostEntriesPage } from "./CostEntriesPage";
import { DunningNoticesPage } from "./DunningNoticesPage";
import { MietkontoPage } from "./MietkontoPage";
import { PaymentsPage } from "./PaymentsPage";
import { PersonDataDomainsPage } from "./PersonDataDomainsPage";
import { PersonsPage } from "./PersonsPage";
import { SettlementsPage } from "./SettlementsPage";
import { TasksPage } from "./TasksPage";
import { UnitDetailPage } from "./UnitDetailPage";

vi.mock("../components/AttachmentsPanel", () => ({ AttachmentsPanel: () => null }));
vi.mock("../components/MeterPanel", () => ({ MeterPanel: () => null }));
vi.mock("../components/HouseholdPanel", () => ({ HouseholdPanel: () => null }));

// The people of the shared cases in the order the server lists them (backend/tests/test_person_names.py), with the ids
// against it: a page keeps the order it gets and shows the name that explains it.
const labels = cases.map(person => person.label);
const each = <T,>(row: (id: number, index: number) => T) => cases.map((_, index) => row(cases.length - index, index));
const persons = each((id, index) => ({ id: `p${id}`, ...cases[index], email: null, phone: null, street: "", zip_code: "", city: "", can_prepare: true }));
const unit = { property_id: "haus", location: "", building_part: "", area: null, heated_area: null, mea: null, usage_type: "WOHNUNG" };
const lists: Record<string, unknown> = {
  "/api/persons": persons,
  "/api/persons/page": { items: persons, next_cursor: null },
  "/api/tenant-profiles": each(id => ({ id: `t${id}`, person_id: `p${id}`, notes: "" })),
  "/api/owner-profiles": each(id => ({ id: `o${id}`, person_id: `p${id}`, notes: "" })),
  "/api/vendors": each(id => ({ id: `v${id}`, person_id: `p${id}`, is_active: true })),
  "/api/leases": each(id => ({ id: `l${id}`, unit_id: `u${id}`, tenant_profile_id: `t${id}`, valid_from: "2026-01-01", valid_to: null, base_rent: "700.00", advance_payment: "150.00" })),
  "/api/units": each(id => ({ ...unit, id: `u${id}`, number: String(id) })),
  "/api/units/u1": { ...unit, id: "u1", number: "1" },
  "/api/properties": [{ id: "haus", name: "Haus", management_type: "WEG" }],
  "/api/properties/haus": { id: "haus", name: "Haus", management_type: "WEG" },
  "/api/ownership": each(id => ({ id: `h${id}`, unit_id: `u${id}`, owner_profile_id: `o${id}`, valid_from: "2020-01-01", valid_to: null, corrected_at: null })),
  "/api/bank-accounts/konto": { id: "konto", property_id: "haus", label: "Hauskonto", iban: "DE123", account_type: "LAUFEND" },
  "/api/bank-transactions": { items: [{ id: "tx", bank_account_id: "konto", booking_date: "2026-01-02", value_date: "2026-01-03", amount: "850.00", counterparty_name: "Niemand", counterparty_iban: null, purpose: "Miete", status: "NEU", suggestions: [] }], next_offset: null },
  "/api/person-data-domains/page": { items: [], next_cursor: null },
  "/api/tasks": { items: [], next_offset: null },
  "/api/users/page": { items: [{ id: "user", email: "anna@example.test", display_name: "Anna", is_active: true }], next_cursor: null },
};

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const path = new URL(url, "http://test").pathname;
    if (!(path in lists) && path.split("/").length > 3) return new Response(JSON.stringify({ detail: "Nicht gefunden" }), { status: 404 });
    // One unit's ownership and leases are not read here; an empty list opens its forms.
    return new Response(JSON.stringify(url.includes("unit_id=") ? [] : lists[path] ?? []), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function show(page: ReactNode, entry = "/", path = "/") {
  const session = { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" };
  render(<AuthCtx.Provider value={{ loading: false, session, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={[entry]}><Routes><Route path={path} element={page} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
}
const click = async (name: string) => fireEvent.click((await screen.findAllByRole("button", { name }))[0]);
const pick = (field: HTMLElement, value: string) => fireEvent.change(nativeSelect(field), { target: { value } });
/** The names a picker offers, without the empty choice and what stands beside the name. */
async function offered(label: string, scope: { findByLabelText: typeof screen.findByLabelText } = screen) {
  const field = await scope.findByLabelText(label);
  await vi.waitFor(() => expect(nativeSelect(field).options.length).toBeGreaterThan(1));
  return Array.from(nativeSelect(field).options).slice(1).map(option => labels.find(name => option.label === name || option.label.startsWith(`${name} `)) ?? option.label);
}
const unitPage = () => show(<UnitDetailPage />, "/objekte/haus/einheiten/u1", "/objekte/:propertyId/einheiten/:unitId");

const pickers: [string, () => Promise<string[]>][] = [
  ["„Eigentümer *“ in „+ Eigentum“", async () => { unitPage(); await click("+ Eigentum"); return offered("Eigentümer *"); }],
  ["„Mieter *“ in „+ Mietvertrag“", async () => { unitPage(); await click("+ Mietvertrag"); return offered("Mieter *"); }],
  ["„Mieter *“ in „+ Neue Mahnung“", async () => { show(<DunningNoticesPage />); await click("+ Neue Mahnung"); return offered("Mieter *"); }],
  ["„Mieter *“ in „+ Neue Zahlung“", async () => { show(<PaymentsPage />); await click("+ Neue Zahlung"); return offered("Mieter *"); }],
  ["„Mietvertrag“ in „+ Neue Zahlung“", async () => { show(<PaymentsPage />); await click("+ Neue Zahlung"); return offered("Mietvertrag"); }],
  ["„Eigentümer *“ in „+ Neue Zahlung“", async () => {
    show(<PaymentsPage />); await click("+ Neue Zahlung"); pick(await screen.findByLabelText("Zahlungstyp *"), "HAUSGELD_VORSCHUSS");
    return offered("Eigentümer *");
  }],
  ["„Mietvertrag“ in „Umsatz aufteilen“", async () => {
    show(<BankTransactionsPage />, "/bankkonten/konto/umsaetze?transaction=tx", "/bankkonten/:id/umsaetze"); await click("Aufteilen");
    return offered("Mietvertrag", within(await screen.findByRole("dialog")));
  }],
  ["„Eigentümer“ in „Umsatz aufteilen“", async () => {
    show(<BankTransactionsPage />, "/bankkonten/konto/umsaetze?transaction=tx", "/bankkonten/:id/umsaetze"); await click("Aufteilen");
    const dialog = within(await screen.findByRole("dialog"));
    pick(await dialog.findByLabelText("Zahlungstyp"), "HAUSGELD_VORSCHUSS");
    return offered("Eigentümer", dialog);
  }],
  ["„Kontakt“ in „Datenbereich vorbereiten“", async () => { show(<PersonDataDomainsPage />); return offered("Kontakt"); }],
  ["„Dienstleister“ in „+ Neue Kostenposition“", async () => { show(<CostEntriesPage />); await click("+ Neue Kostenposition"); return offered("Dienstleister"); }],
  ["„Mietvertrag *“ im Mietkonto", async () => { show(<MietkontoPage />); return offered("Mietvertrag *"); }],
  ["„Mietvertrag *“ in „+ Neue Abrechnung“", async () => {
    show(<SettlementsPage />); await click("+ Neue Abrechnung"); pick(await screen.findByLabelText("Objekt *"), "haus");
    return offered("Mietvertrag *");
  }],
];

it.each(pickers)("%s names each person by what orders the list", async (_, names) => {
  expect(await names()).toEqual(labels);
});

it("lists the people under the name that orders them, a company with its contact", async () => {
  show(<PersonsPage />);
  const table = await screen.findByRole("table");
  expect(within(table).getAllByRole("link").map(link => link.textContent)).toEqual(labels);
  expect(within(table).queryByRole("columnheader", { name: "Firma" })).toBeNull();
});

it("offers a unit's leases in the order of the start they show, not of the tenants' names", async () => {
  const leases = ["2026-01-01", "2024-01-01", "2025-01-01"].map((valid_from, index) => ({ id: `lease-${index}`, unit_id: "u1", tenant_profile_id: `t${index + 1}`, valid_from, valid_to: null }));
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(url === "/api/leases" ? leases : lists[new URL(url, "http://test").pathname] ?? []))));
  show(<TasksPage />, "/?property_id=haus&unit_id=u1");
  await click("Aufgabe anlegen");
  const field = await within(await screen.findByRole("dialog")).findByLabelText("Mietvertrag");
  expect(Array.from(nativeSelect(field).options).slice(1).map(option => option.value)).toEqual(["lease-1", "lease-2", "lease-0"]);
});
