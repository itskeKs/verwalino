import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { ApiError } from "../api/client";
import * as api from "../api/endpoints";
import { SettlementDetailPage } from "./SettlementDetailPage";

vi.mock("../api/endpoints", async importOriginal => ({
  ...await importOriginal<typeof import("../api/endpoints")>(),
  getSettlement: vi.fn(), deleteSettlement: vi.fn(),
  listProperties: vi.fn(), listLeases: vi.fn(), listUnits: vi.fn(), listTenantProfiles: vi.fn(), listPersons: vi.fn(),
  listCostCategories: vi.fn(), listCostEntries: vi.fn(), getConsumptionSuggestions: vi.fn(),
}));
vi.mock("../components/FinancialCoverageReview", () => ({ FinancialCoverageReview: () => null }));
vi.mock("../api/mail", () => ({ getMailDispatch: vi.fn().mockResolvedValue({ recipients: [], attempts: [] }), sendMailDispatch: vi.fn() }));

const payment = { code: "SETTLEMENT_DELETE_HAS_PAYMENT", message: "Auf diesen Entwurf verweist eine Zahlung. Solange sie auf ihn verweist, kann der Entwurf nicht gelöscht werden; eine gebuchte Zahlung bleibt unverändert erhalten." };
const correction = { code: "SETTLEMENT_DELETE_CORRECTION", message: "Dieser Entwurf ersetzt eine finalisierte Abrechnung (Korrekturabrechnung) und kann nicht gelöscht werden." };
const allocation = { code: "SETTLEMENT_DELETE_ALLOCATION_CORRECTION", message: "Eine Korrektur der Kostenzuordnung hat diesen Entwurf als betroffen vermerkt. Dieser aufbewahrungspflichtige Vermerk verhindert das Löschen." };
const draft = { id: "run-1", property_id: "property", unit_id: "unit-1", lease_agreement_id: "lease-1", tenant_profile_id: "tenant-1",
  status: "draft", run_type: "BK_MIETER", period_start: "2026-01-01", period_end: "2026-12-31", lines: [], extra_inputs: null,
  advance_payments_total: "0.00", advance_payments_source: "MANUAL", heating_advance_payments_total: "0.00", heating_advance_payments_source: "MANUAL" };
const line = { id: "line-1", line_type: "COST", label: "Grundsteuer", amount: "120.00", sort_order: 1 };
const calculated = { ...draft, total_cost: "120.00", balance: "-30.00", lines: [line], snapshot_payload: { inputs: {} } };
const question = "Entwurf der Betriebskostenabrechnung für Ada Mieter, Wohnung 1 EG, 01.01.2026 bis 31.12.2026 endgültig löschen? "
  + "Der Entwurf wird mit seinen Eingaben entfernt, das lässt sich nicht rückgängig machen. "
  + "Für diesen Zeitraum kann danach eine neue Abrechnung angelegt werden.";

function Where() {
  const { state } = useLocation();
  return <p>Abrechnungsliste: {(state as { notice?: string } | null)?.notice ?? "ohne Meldung"}</p>;
}
function show(role = "OWNER_ADMIN") {
  return render(<ConfirmProvider><AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() } as never}>
    <MemoryRouter initialEntries={["/abrechnungen/run-1"]}><Routes>
      <Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} />
      <Route path="/abrechnungen" element={<Where />} />
    </Routes></MemoryRouter>
  </AuthCtx.Provider></ConfirmProvider>);
}
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getSettlement).mockResolvedValue(draft as never);
  vi.mocked(api.listProperties).mockResolvedValue([{ id: "property", name: "Sonnenhof" }] as never);
  vi.mocked(api.listLeases).mockResolvedValue([{ id: "lease-1", unit_id: "unit-1", tenant_profile_id: "tenant-1", valid_from: "2026-01-01", valid_to: null }] as never);
  vi.mocked(api.listUnits).mockResolvedValue([{ id: "unit-1", property_id: "property", number: "Wohnung 1", location: "EG" }] as never);
  vi.mocked(api.listTenantProfiles).mockResolvedValue([{ id: "tenant-1", person_id: "person-1" }] as never);
  vi.mocked(api.listPersons).mockResolvedValue([{ id: "person-1", first_name: "Ada", last_name: "Mieter" }] as never);
  vi.mocked(api.listCostCategories).mockResolvedValue([]);
  vi.mocked(api.listCostEntries).mockResolvedValue([]);
  vi.mocked(api.getConsumptionSuggestions).mockResolvedValue([]);
  vi.mocked(api.deleteSettlement).mockResolvedValue();
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("deletes a draft after a confirmation that names it, then reports the deletion on the list", async () => {

  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  const dialog = screen.getByRole("dialog");
  expect(dialog).toHaveAccessibleName(question.split("?")[0] + "?");
  expect(dialog).toHaveAccessibleDescription(question.split("? ")[1]);
  await confirmInApp("Entwurf löschen");
  await screen.findByText(/^Abrechnungsliste:/);
  expect(api.deleteSettlement).toHaveBeenCalledTimes(1);
  expect(api.deleteSettlement).toHaveBeenCalledWith("run-1");
  expect(screen.getByText(/^Abrechnungsliste:/)).toHaveTextContent("Abrechnungsliste: Der Entwurf für Ada Mieter, Wohnung 1 EG, 01.01.2026 bis 31.12.2026 wurde gelöscht.");
});

it("deletes nothing when the confirmation is declined", async () => {

  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  await confirmInApp("Abbrechen");
  expect(api.deleteSettlement).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Entwurf löschen" })).toBeEnabled();
});

it("sends one request for two quick clicks", async () => {

  let finish!: () => void;
  vi.mocked(api.deleteSettlement).mockReturnValue(new Promise<void>(done => { finish = done; }));
  show();
  const button = await screen.findByRole("button", { name: "Entwurf löschen" });
  fireEvent.click(button); fireEvent.click(button);
  await confirmInApp("Entwurf löschen");
  expect(await screen.findByRole("button", { name: "Wird gelöscht…" })).toBeDisabled();
  finish();
  await screen.findByText(/^Abrechnungsliste:/);
  expect(api.deleteSettlement).toHaveBeenCalledTimes(1);
});

it("offers the deletion on a draft that was calculated, whose data basis was confirmed or that sits in an Abrechnungskreis", async () => {
  // The server states a reason when something stays the draft; a calculated draft carries none, so the button is there.

  vi.mocked(api.getSettlement).mockResolvedValue({ ...calculated, delete_restriction: null, accounting_scope_id: "scope-1" } as never);
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  await confirmInApp("Entwurf löschen");
  await screen.findByText(/^Abrechnungsliste:/);
  expect(api.deleteSettlement).toHaveBeenCalledWith("run-1");
});

it.each([
  ["a payment that names the draft", payment],
  ["the draft of a correction run", correction],
  ["an allocation correction that affects the draft", allocation],
])("gives the reason the server states instead of the button for %s", async (_, restriction) => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...calculated, delete_restriction: restriction } as never);
  show();
  expect(await screen.findByText(restriction.message)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Entwurf löschen" })).toBeNull();
  expect(screen.getByRole("button", { name: "Berechnen" })).toBeEnabled();
  // The old sentence about a confirmed data basis is gone: nothing says that confirming or calculating keeps a draft.
  expect(screen.queryByText(/Datengrundlage bestätigt oder er wurde berechnet/)).toBeNull();
});

it.each([
  ["a finalized statement", { status: "finalized", snapshot_sha256: "a".repeat(64), finalized_at: "2026-02-01", delete_restriction: { code: "SETTLEMENT_DELETE_NOT_DRAFT", message: "Nur Entwürfe können gelöscht werden." } }],
  ["a replaced statement", { status: "finalized", superseded_by_id: "run-2", snapshot_sha256: "a".repeat(64), finalized_at: "2026-02-01" }],
])("offers nothing to delete on %s", async (_, change) => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...draft, ...change } as never);
  show();
  await screen.findByRole("heading", { level: 1 });
  await waitFor(() => expect(screen.queryByRole("button", { name: "Berechnen" })).toBeNull());
  expect(screen.queryByRole("button", { name: "Entwurf löschen" })).toBeNull();
  expect(screen.queryByText("Nur Entwürfe können gelöscht werden.")).toBeNull();
});

it.each([
  ["a WEG statement", "WEG_JAHRESABRECHNUNG"],
  ["an asset report", "VERMOEGENSBERICHT"],
])("offers no deletion on the draft of %s, which is not a tenant statement", async (_, run_type) => {
  vi.mocked(api.getSettlement).mockResolvedValue({ ...draft, run_type, unit_id: null, lease_agreement_id: null, tenant_profile_id: null } as never);
  show();
  await screen.findByRole("button", { name: "Berechnen" });
  expect(screen.queryByRole("button", { name: "Entwurf löschen" })).toBeNull();
  expect(api.deleteSettlement).not.toHaveBeenCalled();
});

it("offers no deletion to a read-only member", async () => {
  show("READ_ONLY");
  await screen.findByRole("region", { name: "Abrechnungskontext" });
  for (const name of ["Berechnen", "Vorschau", "Finalisieren", "Entwurf löschen"]) {
    expect(screen.queryByRole("button", { name })).toBeNull();
  }
});

it("shows a refusal of the server where the click was made and takes the button away", async () => {

  vi.mocked(api.deleteSettlement).mockRejectedValue(new ApiError(409, payment.message, payment.code));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  await confirmInApp("Entwurf löschen");
  expect(await screen.findByRole("alert")).toHaveTextContent(payment.message);
  expect(screen.queryByRole("button", { name: "Entwurf löschen" })).toBeNull();
  expect(screen.queryByText(/^Abrechnungsliste:/)).toBeNull();
});

it("says so on the list when another tab deleted the draft first", async () => {

  vi.mocked(api.deleteSettlement).mockRejectedValue(new ApiError(404, "Abrechnung nicht gefunden."));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  await confirmInApp("Entwurf löschen");
  await screen.findByText(/^Abrechnungsliste:/);
  expect(screen.getByText(/^Abrechnungsliste:/)).toHaveTextContent("Abrechnungsliste: Der Entwurf für Ada Mieter, Wohnung 1 EG, 01.01.2026 bis 31.12.2026 war bereits gelöscht.");
});

it("keeps the page and its button when the request fails for another reason", async () => {

  vi.mocked(api.deleteSettlement).mockRejectedValue(new ApiError(500, "Interner Fehler"));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Entwurf löschen" }));
  await confirmInApp("Entwurf löschen");
  expect(await screen.findByRole("alert")).toHaveTextContent("Interner Fehler");
  expect(screen.getByRole("button", { name: "Entwurf löschen" })).toBeEnabled();
});
