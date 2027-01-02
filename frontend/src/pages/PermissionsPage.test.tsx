import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api } from "../api/client";
import { AuthCtx } from "../auth/useAuth";
import { PermissionsOverview } from "./PermissionsPage";

const inventory = {
  generated_at: "2026-11-01T10:00:00Z",
  mode: "PREPARATION",
  activation_available: false,
  counts: {
    properties_total: 3, properties_without_domain: 1, properties_without_current_reader: 0,
    contacts_total: 12, contacts_without_domain: 2, contacts_unknown_creator: 0, contacts_without_current_reader: 4,
    originals_total: 7, bound_originals_without_review_record: 1, originals_quarantined: 2, unbound_originals_unknown_uploader: 0,
    bank_accounts_without_scope: 0, payments_without_scope: 0, cost_entries_without_scope: 0,
    settlements_without_scope: 0, economic_plans_without_scope: 0, dunning_without_context: 3,
    mandate_originals_without_scope: 0,
  },
};

function renderPage(role: string) {
  return render(
    <AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() } as never}>
      <MemoryRouter>
        <PermissionsOverview />
      </MemoryRouter>
    </AuthCtx.Provider>,
  );
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("shows the source security status and the inventory counts to an owner admin", async () => {
  const get = vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/access-preparation/source-security") return { mode: "PREPARATION", changed_at: null } as never;
    if (path === "/api/access-preparation") return inventory as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  renderPage("OWNER_ADMIN");

  expect(await screen.findByText("Vorbereitung")).toBeVisible();
  expect(screen.getByText(/Der objektbezogene Quellschutz ist noch aus/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Zum nächsten Schritt" })).toHaveAttribute("href", "/berechtigungen/bestand");
  expect(screen.getByText("Objekte ohne Datenbereich")).toBeVisible();
  expect(screen.getByText("Mahnungen ohne geprüften Ursprung")).toBeVisible();
  expect(screen.getByText("4")).toBeVisible();
  expect(get).toHaveBeenCalledWith("/api/access-preparation/source-security");
  expect(get).toHaveBeenCalledWith("/api/access-preparation");
});

it("reports an unavailable status and denies access to a clerk", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/access-preparation") return inventory as never;
    throw new Error("offline");
  });
  renderPage("OWNER_ADMIN");
  expect(await screen.findByRole("alert")).toHaveTextContent("Der aktuelle Quellschutz ist nicht verfügbar. Bitte erneut laden.");
  expect(screen.getByText("Objekte ohne Datenbereich")).toBeVisible();

  cleanup();
  renderPage("CLERK");
  expect(await screen.findByText("Zugriff nur für Inhaber/Admin.")).toBeVisible();
});

it("links the open account count to the accounts without an Abrechnungskreis", async () => {
  const counts = { ...inventory.counts, bank_accounts_without_scope: 2 };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/access-preparation/source-security") return { mode: "PREPARATION", changed_at: null } as never;
    return { ...inventory, counts } as never;
  });
  renderPage("OWNER_ADMIN");
  expect(await screen.findByRole("link", { name: "Konten ohne Abrechnungskreis" })).toHaveAttribute("href", "/bankkonten?ohne_abrechnungskreis=1");
});

it("offers no link when every account has an Abrechnungskreis", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/access-preparation/source-security") return { mode: "PREPARATION", changed_at: null } as never;
    return inventory as never;
  });
  renderPage("OWNER_ADMIN");
  expect(await screen.findByText("Konten ohne Abrechnungskreis")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Konten ohne Abrechnungskreis" })).toBeNull();
});

it.each([
  ["/api/access-preparation/source-security", "Der aktuelle Quellschutz ist nicht verfügbar. Bitte erneut laden."],
  ["/api/access-preparation", "Die Bestandszahlen sind nicht verfügbar. Bitte erneut laden."],
])("brings a failed reload of %s into view, not the failed first load", async (failing, message) => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(async path => {
      if (path === failing) throw new Error("lost");
      return (path === "/api/access-preparation" ? inventory : { mode: "PREPARATION", changed_at: null }) as never;
    });
    renderPage("OWNER_ADMIN");
    await screen.findByText(message);
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Status und Bestand neu laden" }));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});
