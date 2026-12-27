import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AccessPreparationPage } from "./AccessPreparationPage";
import { api } from "../api/client";
import * as auth from "../auth/useAuth";
import type { AccessPreparation } from "../api/types";

vi.mock("../components/SourceSecurityPanel", () => ({ SourceSecurityPanel: () => null }));
vi.mock("../components/RuntimeBudgetPanel", () => ({ RuntimeBudgetPanel: () => null }));
vi.mock("../components/AccessCoveragePanel", () => ({ AccessCoveragePanel: () => null }));

const snapshot: AccessPreparation = {
  generated_at: "2026-10-02T12:00:00Z", mode: "PREPARATION", activation_available: false,
  counts: { properties_total: 5, properties_without_domain: 2, properties_without_current_reader: 3,
    contacts_total: 10, contacts_without_domain: 4, contacts_unknown_creator: 1, contacts_without_current_reader: 3,
    originals_total: 20, bound_originals_without_review_record: 2, originals_quarantined: 1, unbound_originals_unknown_uploader: 1,
    bank_accounts_without_scope: 1, payments_without_scope: 100, cost_entries_without_scope: 4,
    settlements_without_scope: 2, economic_plans_without_scope: 1, dunning_without_context: 3, mandate_originals_without_scope: 2 },
};
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
function show(role: "OWNER_ADMIN" | "CLERK" = "OWNER_ADMIN") {
  vi.spyOn(auth, "useAuth").mockReturnValue({ loading: false, session: { user_id: "actor", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() });
  render(<MemoryRouter><AccessPreparationPage /></MemoryRouter>);
}

it("shows aggregate gaps and explicit setup links without an activation action", async () => {
  vi.spyOn(api, "get").mockResolvedValue(snapshot);
  show();
  expect(await screen.findByText("100")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Bestand vor der Umstellung prüfen" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Altquellen prüfen" })).toHaveAttribute("href", "/altquellen");
  expect(screen.getByRole("heading", { name: "Bestand prüfen" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Abrechnungskreise und Zuordnungen prüfen" })).toHaveAttribute("href", "/berechtigungen/teamrechte");
  expect(screen.getByRole("link", { name: "Mandatsquarantäne prüfen" })).toHaveAttribute("href", "/berechtigungen/pruefungen/mandate");
  expect(screen.queryByRole("button", { name: /aktivieren/i })).not.toBeInTheDocument();
});

it("links the open account count to the accounts without an Abrechnungskreis", async () => {
  vi.spyOn(api, "get").mockResolvedValue(snapshot);
  show();
  expect(await screen.findByRole("link", { name: "Konten ohne Abrechnungskreis" })).toHaveAttribute("href", "/bankkonten?ohne_abrechnungskreis=1");
});

it("hides stale counts after failed refresh and supports retry", async () => {
  const get = vi.spyOn(api, "get").mockResolvedValueOnce(snapshot).mockRejectedValueOnce(new Error("Bestand nicht verfügbar")).mockResolvedValueOnce(snapshot);
  show();
  await screen.findByText("100");
  fireEvent.click(screen.getByRole("button", { name: "Bestand aktualisieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bestand nicht verfügbar");
  expect(screen.queryByText("100")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Bestand aktualisieren" }));
  await screen.findByText("100");
  await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
});

it("says that the server cannot be reached, not the browser's own text, when the refresh is lost", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(snapshot), { status: 200 })).mockRejectedValueOnce(new TypeError("Failed to fetch")));
  show();
  await screen.findByText("100");
  fireEvent.click(screen.getByRole("button", { name: "Bestand aktualisieren" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(alert).not.toHaveTextContent("Failed to fetch");
});

it("does not request administrative counts for a clerk", () => {
  const get = vi.spyOn(api, "get");
  show("CLERK");
  expect(screen.getByText("Zugriff nur für Inhaber/Admin.")).toBeVisible();
  expect(get).not.toHaveBeenCalled();
});

it("brings a failed refresh into view, not the failed first load", async () => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockRejectedValue(new Error("Bestand nicht verfügbar"));
    show();
    await screen.findByRole("alert");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Bestand aktualisieren" }));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});

it("sets the groups beside each other only where their value columns stay readable", async () => {
  vi.spyOn(api, "get").mockResolvedValue(snapshot);
  show();
  const grid = (await screen.findByRole("link", { name: "Altquellen prüfen" })).closest("section")!.parentElement!;
  expect(grid).toHaveClass("grid-cols-1", "2xl:grid-cols-2");
  expect(grid).not.toHaveClass("lg:grid-cols-2");
});
