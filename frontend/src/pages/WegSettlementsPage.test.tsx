import { dateValue } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { EconomicPlan, Property, WegRun } from "../api/types";
import { wegReviewStorageKey, wegSelectionKey } from "../lib/wegSettlementContext";
import { WegSettlementsPage } from "./WegSettlementsPage";

const auth = vi.hoisted(() => ({ session: { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" } }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => auth }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); sessionStorage.clear(); auth.session.role = "OWNER_ADMIN"; });

it.each(["READ_ONLY", "CLERK", "OWNER_ADMIN"])("guards list creation for %s", async role => {
  auth.session.role = role;
  vi.spyOn(api, "get").mockResolvedValue([]);
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  expect(!!screen.queryByRole("button", { name: "+ Neue WEG-Abrechnung" })).toBe(role !== "READ_ONLY");
});

it.each(["WEG-Objekt *", "Wirtschaftsplan (Soll) *"])("explicitly labels %s without including its options", async name => {
  const property: Property = { id: "property-weg", name: "WEG Haus", street: "Weg 1", zip_code: "10115", city: "Berlin", management_type: "WEG", fiscal_year_start_month: 1, mea_denominator: 1000, mea_scale_status: "CONFIRMED" };
  const plan: EconomicPlan = { id: "plan-2026", organization_id: "org", property_id: property.id, management_mandate_id: null, plan_year: 2026, period_start: "2026-01-01", period_end: "2026-12-31", monthly_due_day: 1, reserve_contribution_total: "0.00", status: "finalized", snapshot_sha256: "a".repeat(64), engine_version: "1", finalized_at: "2026-01-01T10:00:00Z", finalized_by: "admin", superseded_by_id: null, lines: [] };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/weg-settlements?run_type=WEG_JAHRESABRECHNUNG") return [] as never;
    if (path === "/api/economic-plans") return [plan] as never;
    if (path === "/api/properties") return [property] as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue WEG-Abrechnung" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), property.id);
  const select = screen.getByRole("combobox", { name });
  expect(select).toHaveAttribute("aria-label", name);
  expect(select).toHaveAccessibleName(name);
  if (name === "Wirtschaftsplan (Soll) *") {
    expect(nativeSelect(select)).toHaveTextContent("Wirtschaftsplan 2026 (finalisiert)");
    chooseOption(select, plan.id);
    expect(nativeSelect(select)).toHaveValue(plan.id);
  } else {
    expect(nativeSelect(select)).toHaveTextContent("WEG Haus (WEG)");
    expect(nativeSelect(select)).toHaveValue(property.id);
  }
});

it("keeps the hint above the fields of the creation form and shows no context before a WEG-Objekt is chosen", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/properties") return [{ id: "p", name: "Haus Aue", management_type: "WEG" }] as never;
    return [] as never;
  });
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue WEG-Abrechnung" }));
  // The hint is no cell of the two-column grid: it would take the first one and push every field one cell on.
  expect(screen.getByText("Der Abrechnungskreis wird aus dem gewählten Wirtschaftsplan übernommen.")).toHaveClass("form-full-width");
  // Nothing is chosen: a card of „—“ would only repeat that.
  expect(screen.queryByRole("region", { name: "Abrechnungskontext" })).not.toBeInTheDocument();
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p");
  expect(within(screen.getByRole("region", { name: "Abrechnungskontext" })).getByText("Haus Aue")).toBeVisible();
});

it("shows only the values that are chosen in the context of the creation form, never a „—“", async () => {
  const name = `Wohnanlage ${"Langername".repeat(5)}`;
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/properties") return [{ id: "p", name, management_type: "WEG" }] as never;
    if (path === "/api/economic-plans") return [{ id: "plan", property_id: "p", plan_year: 2025, period_start: "2025-01-01", period_end: "2025-12-31", status: "finalized" }] as never;
    return [] as never;
  });
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue WEG-Abrechnung" }));
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p");
  const context = screen.getByRole("region", { name: "Abrechnungskontext" });
  expect(context).not.toHaveTextContent("—");
  expect(within(context).getAllByRole("term").map(term => term.textContent)).toEqual(["WEG-Objekt", "Status"]);
  // A name of one long word breaks inside itself, not inside the words around it.
  expect(context.querySelector(".breakable-token")).toHaveTextContent("Langername".repeat(5));
  chooseOption(screen.getByLabelText("Wirtschaftsplan (Soll) *"), "plan");
  expect(within(context).getAllByRole("term").map(term => term.textContent)).toEqual(["WEG-Objekt", "Abrechnungszeitraum", "Status"]);
  expect(context).toHaveTextContent("01.01.2025 bis 31.12.2025");
});

it("adopts the selected plan's April period", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/properties") return [{ id: "april", name: "Aprilhaus", management_type: "WEG" }] as never;
    if (path === "/api/economic-plans") return [{ id: "plan", property_id: "april", plan_year: 2025, period_start: "2025-04-01", period_end: "2026-03-31", status: "finalized" }] as never;
    return [] as never;
  });
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue WEG-Abrechnung" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april");
  chooseOption(screen.getByRole("combobox", { name: "Wirtschaftsplan (Soll) *" }), "plan");
  expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2025-04-01");
  expect(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2026-03-31");
});

it.each([
  [new ApiError(404, "WEG-Abrechnungen konnten nicht geladen werden."), "WEG-Abrechnungen konnten nicht geladen werden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert. Bitte melden Sie sich erneut an."],
  [new Error("Synthetic network failure"), "WEG-Abrechnungen konnten nicht geladen werden."],
  [new ApiError(500, "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber."), "WEG-Abrechnungen konnten nicht geladen werden."],
  [new ApiError(502, "Bad Gateway"), "WEG-Abrechnungen konnten nicht geladen werden."],
])("renders load errors without the API class prefix and preserves auth and fallback: %s", async (error, expected) => {
  const get = vi.spyOn(api, "get").mockRejectedValue(error);
  try {
    render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
    const rendered = await screen.findByText(expected, { exact: true });
    expect(rendered.firstChild?.textContent?.trim()).toBe(expected);
    expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  } finally { get.mockRestore(); }
});


it("shows the sum of the Spitze over the owners with its sign: 1.000,00 € owed and 1.300,00 € credited are -300,00 € (#1401)", async () => {
  const run = { id: "run", organization_id: "org", property_id: "property", period_start: "2026-01-01", period_end: "2026-12-31", status: "finalized", balance: "-300.00", resolution_date: "2027-04-20", lines: [],
    owner_results: [{ owner_profile_id: "a", abrechnungsspitze: "1000.00", ownership_periods: [] }, { owner_profile_id: "b", abrechnungsspitze: "-1300.00", ownership_periods: [] }] } as unknown as WegRun;
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/properties") return [{ id: "property", name: "WEG Gartenstraße" }] as never;
    if (path.startsWith("/api/weg-settlements")) return [run] as never;
    return [] as never;
  });
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  const cell = (await screen.findByRole("columnheader", { name: "Σ Abrechnungsspitze" })).closest("table")!.querySelector("td.numeric")!;
  expect(cell).toHaveTextContent(/^-300,00 €$/);
  expect(cell).not.toHaveTextContent("Guthaben");
});

it("keeps the work-list row object-wide despite a saved unit selection", async () => {
  const run = { id: "run", organization_id: "org", property_id: "property", period_start: "2026-01-01", period_end: "2026-12-31", status: "finalized", balance: "-2400.00", resolution_date: "2027-04-20", lines: [], owner_results: [{ owner_profile_id: "owner", ownership_periods: [{ unit_number: "1" }] }] } as unknown as WegRun;
  const session = { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" };
  sessionStorage.setItem(wegReviewStorageKey(run.id, session), wegSelectionKey({ ownerId: "owner", unit: "1" }));
  const get = vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/properties") return [{ id: "property", name: "WEG Gartenstraße" }] as never;
    if (path === "/api/owner-profiles") return [{ id: "owner", person_id: "person" }] as never;
    if (path === "/api/persons") return [{ id: "person", first_name: "Anna", last_name: "Berg" }] as never;
    if (path.startsWith("/api/weg-settlements")) return [run] as never;
    return [] as never;
  });
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  expect(await screen.findByRole("row", { name: /WEG Gartenstraße -2.400,00 € Beschlossen am 20.04.2027/ })).toBeVisible();
  expect(screen.queryByRole("columnheader", { name: "Einheit" })).toBeNull();
  expect(screen.queryByRole("columnheader", { name: "Eigentümer" })).toBeNull();
  expect(get.mock.calls.some(([path]) => path === "/api/owner-profiles" || path === "/api/persons")).toBe(false);
  expect(sessionStorage.getItem(wegReviewStorageKey(run.id, session))).toBe(wegSelectionKey({ ownerId: "owner", unit: "1" }));
  for (const cell of screen.getAllByRole("cell")) expect(cell).toHaveAttribute("data-label", expect.stringMatching(/.+/));
});


it.each([401, 403, 404])("only clears remembered runs on a list failure if signed out (%s)", async status => {
  const session = { user_id: "user", organization_id: "org", role: "OWNER_ADMIN" };
  const deniedKey = wegReviewStorageKey("run", session);
  const otherKey = wegReviewStorageKey("run", { ...session, user_id: "other" });
  sessionStorage.setItem(deniedKey, "selection"); sessionStorage.setItem(otherKey, "other selection");
  vi.spyOn(api, "get").mockRejectedValue(new ApiError(status, "Forbidden"));
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  expect(await screen.findByText(status === 401 ? "Nicht authentifiziert. Bitte melden Sie sich erneut an." : status === 403 ? "Kein Zugriff. Bitte wenden Sie sich an die Verwaltung." : "WEG-Abrechnungen konnten nicht geladen werden.")).toBeVisible();
  expect(sessionStorage.getItem(deniedKey)).toBe(status === 401 ? null : "selection");
  expect(sessionStorage.getItem(otherKey)).toBe("other selection");
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeVisible();
  expect(screen.queryByText("Keine WEG-Abrechnungen vorhanden.")).toBeNull();
});

it.each([
  [new ApiError(409, "Konflikt."), "Konflikt. Bitte prüfen Sie die Eingaben und versuchen Sie es erneut."],
  [new ApiError(422, "Zeitraum fehlt."), "Zeitraum fehlt. Bitte prüfen Sie die Eingaben und versuchen Sie es erneut."],
  [new ApiError(403, "Forbidden"), "Kein Zugriff. Bitte wenden Sie sich an die Verwaltung."],
  [new ApiError(500, "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber."), "WEG-Abrechnung konnte nicht angelegt werden."],
  [new Error("Network failure"), "WEG-Abrechnung konnte nicht angelegt werden."],
] as const)("explains the plan prerequisite and a failed creation (%s)", async (failure, message) => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/properties") return ["p", "q"].map(id => ({ id, name: "WEG " + id, management_type: "WEG" })) as never;
    if (path === "/api/economic-plans") return [{ id: "plan", property_id: "q", plan_year: 2026,
      period_start: "2026-01-01", period_end: "2026-12-31", status: "finalized" }] as never;
    return [] as never;
  });
  vi.spyOn(api, "post").mockRejectedValue(failure);
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue WEG-Abrechnung" }));
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "p");
  expect(screen.getByText("Für dieses Objekt gibt es noch keinen Wirtschaftsplan. Bitte zuerst einen Wirtschaftsplan anlegen (Soll-Quelle für die Abrechnungsspitze).")).toBeVisible();
  expect(screen.getByRole("link", { name: "Zu den Wirtschaftsplänen" })).toHaveAttribute("href", "/wirtschaftsplaene");
  chooseOption(screen.getByLabelText("WEG-Objekt *"), "q");
  chooseOption(screen.getByLabelText("Wirtschaftsplan (Soll) *"), "plan");
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  expect((await screen.findByRole("alert")).textContent).toBe(message);
});

it("asks for property and economic plan without dashes", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => (path === "/api/properties" ? [{ id: "p", name: "Haus Aue", management_type: "WEG" }] : []) as never);
  render(<MemoryRouter><WegSettlementsPage /></MemoryRouter>);
  await screen.findByText("Keine WEG-Abrechnungen vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue WEG-Abrechnung" }));
  for (const [name, placeholder] of [["WEG-Objekt *", "Objekt wählen"], ["Wirtschaftsplan (Soll) *", "Wirtschaftsplan wählen"]])
    expect(nativeSelect(screen.getByRole("combobox", { name })).options[0].text).toBe(placeholder);
});
