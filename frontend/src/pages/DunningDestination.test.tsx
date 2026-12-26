import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { DunningNoticeDetailPage } from "./DunningNoticeDetailPage";

const auth = vi.hoisted(() => ({ role: "OWNER_ADMIN", organization_id: "org" }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: auth }) }));

const draft = {
  id: "notice", status: "draft", level: 1, issue_date: "2026-03-02", due_date: "2026-03-16",
  principal_amount: "700.00", fee_amount: "0.00", interest_amount: "0.00", total_amount: "700.00",
  included_items: [], interest_snapshot: null,
};

beforeEach(() => {
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url === "/api/dunning/notice") return draft;
    if (url.startsWith("/api/dunning")) return [];
    if (url === "/api/tenant-profiles") return [{ id: "tenant", person_id: "person" }];
    if (url === "/api/owner-profiles") return [{ id: "owner", person_id: "person" }];
    if (url === "/api/persons") return [{ id: "person", first_name: "Ada", last_name: "Test" }];
    if (url.startsWith("/api/leases")) return [{ id: "lease", tenant_profile_id: "tenant", unit_id: "unit", valid_from: "2026-01-01" }];
    if (url.startsWith("/api/units")) return [{ id: "unit", property_id: "property" }];
    if (url.startsWith("/api/properties")) return [{ id: "property", name: "Haus", management_type: "MIET" }];
    if (url.startsWith("/api/economic-plans")) return [];
    throw new Error(`Unexpected GET ${url}`);
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function show() {
  return render(
    <MemoryRouter initialEntries={["/mahnungen/notice"]}>
      <Routes>
        <Route path="/mahnungen/:dunningId" element={<ConfirmProvider><DunningNoticeDetailPage /></ConfirmProvider>} />
      </Routes>
    </MemoryRouter>,
  );
}

it("requires an explicit account selection when several accounts are eligible", async () => {
  let attempts = 0;
  vi.spyOn(api, "post").mockImplementation(async (url: string) => {
    if (url !== "/api/dunning/notice/issue") throw new Error(`Unexpected POST ${url}`);
    attempts += 1;
    if (attempts === 1) {
      throw new ApiError(409,
        "Für das Objekt sind mehrere laufende Konten mit IBAN hinterlegt. Wählen Sie das Zielkonto aus.",
        "dunning_bank_selection_required", undefined, {
          code: "dunning_bank_selection_required",
          message: "Für das Objekt sind mehrere laufende Konten mit IBAN hinterlegt. Wählen Sie das Zielkonto aus.",
          bank_accounts: [
            { id: "a", label: "Mietkonto", iban: "IBAN-DE-A" },
            { id: "b", label: "Zweitkonto", iban: "IBAN-DE-B" },
          ],
        });
    }
    return { ...draft, status: "issued" };
  });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Mahnung ausgeben" }));
  await confirmInApp("Mahnung ausgeben");
  const select = await screen.findByLabelText("Zielkonto für die Zahlung");
  expect(screen.getByRole("option", { hidden: true, name: /Mietkonto/ })).toBeTruthy();
  expect(screen.getByRole("option", { hidden: true, name: /Zweitkonto/ })).toBeTruthy();
  chooseOption(select, "b");
  fireEvent.click(screen.getByRole("button", { name: "Mahnung ausgeben" }));
  await confirmInApp("Mahnung ausgeben");
  await waitFor(() =>
    expect(api.post).toHaveBeenLastCalledWith("/api/dunning/notice/issue", { bank_account_id: "b" }),
  );
  expect((await screen.findAllByText("Ausgestellt")).length).toBeGreaterThan(0);
});

it("shows only the guidance when the selection refusal carries no accounts", async () => {
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409,
    "Für das Objekt sind mehrere laufende Konten mit IBAN hinterlegt. Wählen Sie das Zielkonto aus.",
    "dunning_bank_selection_required", undefined, {
      code: "dunning_bank_selection_required",
      message: "Für das Objekt sind mehrere laufende Konten mit IBAN hinterlegt. Wählen Sie das Zielkonto aus.",
      bank_accounts: [],
    }));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Mahnung ausgeben" }));
  await confirmInApp("Mahnung ausgeben");
  expect(await screen.findByText(/mehrere laufende Konten/)).toBeVisible();
  expect(screen.queryByLabelText("Zielkonto für die Zahlung")).toBeNull();
});

it("shows the actionable guidance when no eligible account exists", async () => {
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409,
    "Für das Objekt ist kein aktives laufendes Konto (LAUFEND) mit IBAN hinterlegt.",
    "dunning_bank_account_missing", undefined, {
      code: "dunning_bank_account_missing",
      message: "Für das Objekt ist kein aktives laufendes Konto (LAUFEND) mit IBAN hinterlegt.",
    }));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Mahnung ausgeben" }));
  await confirmInApp("Mahnung ausgeben");
  expect(await screen.findByText(/kein aktives laufendes Konto/)).toBeVisible();
  expect(screen.queryByLabelText("Zielkonto für die Zahlung")).toBeNull();
  expect(screen.getByRole("button", { name: "Mahnung ausgeben" })).toBeEnabled();
});

it("shows the sentence of a draft that is refused because its level moved, not the generic status text", async () => {
  const code = "dunning_level_changed";
  const message =
    "Seit dem Anlegen dieses Entwurfs hat sich geändert, wie oft dieselben Positionen schon angemahnt wurden: " +
    "Der Entwurf ist als Mahnstufe 1 angelegt, wäre jetzt aber Mahnstufe 2. " +
    "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.";
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, message, code, undefined, { code, message }));
  try {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Mahnung ausgeben" }));
    await confirmInApp("Mahnung ausgeben");
    expect(await screen.findByText(message)).toBeVisible();
    expect(screen.queryByText(/in diesem Status nicht ausgegeben/)).toBeNull();
    expect(screen.getByRole("button", { name: "Mahnung ausgeben" })).toBeEnabled();
    // The buttons end a long page and the sentence stands above them: it is brought into view.
    // The scroll is issued by an effect that flushes after the sentence is on screen.
    await waitFor(() => expect(scroll).toHaveBeenCalledWith({ block: "nearest" }));
  } finally {
    Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  }
});

// Every refusal the issue of a tenant draft can answer since #973 and of an owner draft since #1065, with the sentence
// the API sends: the page shows that sentence, not the generic one about the notice's status, and the draft stays usable.
it.each([
  [
    "dunning_principal_changed",
    "Die Mahnung stimmt nicht mit dem Mietkonto überein: " +
      "Sie fordert für Kaltmiete Januar 2026 700,00 €, im Mietkonto sind dafür 400,00 € offen. " +
      "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.",
  ],
  [
    "dunning_principal_changed",
    "Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: " +
      "Sie fordert für Hausgeldvorschuss März 2026 400,00 €, im Eigentümerkonto sind dafür 300,00 € offen. " +
      "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.",
  ],
  [
    "dunning_principal_changed",
    "Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: " +
      "Sie fordert für Sonderzahlung Juni 2026 (fällig am 05.06.2026) 3.000,00 €, im Eigentümerkonto sind dafür 0,00 € offen. " +
      "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.",
  ],
  [
    "dunning_item_missing",
    "Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: " +
      "Sie fordert für Ruecklagenanteil April 2025 50,00 €, dafür gibt es im Eigentümerkonto keine eindeutige Position. " +
      "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.",
  ],
  [
    "dunning_item_missing",
    "Die Mahnung stimmt nicht mit dem Mietkonto überein: " +
      "Sie fordert für Kaltmiete Februar 2026 700,00 €, dafür gibt es im Mietkonto keine eindeutige Position. " +
      "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu. Wählen Sie dabei als Zeitraum ganze Monate.",
  ],
  [
    "dunning_scope_required",
    "Dieser Entwurf wurde ohne Abrechnungskreis angelegt, seine Zahlungen lassen sich jetzt aber nicht mehr sicher " +
      "lesen. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.",
  ],
  [
    "dunning_payments_unknown",
    "Die Mahnung kann nicht ausgegeben werden, weil sich die Zahlungen seit dem Anlegen des Entwurfs nicht sicher lesen " +
      "lassen. Erledigen Sie zuerst die offenen Zuordnungen unter „Berechtigungen“ → „Bestand prüfen“ und geben Sie " +
      "die Mahnung danach erneut aus.",
  ],
  [
    "SCOPE_ACCOUNT_UNCLASSIFIED",
    "Das Bankkonto „Ungebunden“ hat noch keinen Abrechnungskreis. Ordnen Sie ihm unter „Bankkonten“ einen " +
      "Abrechnungskreis zu (nur Inhaber/Admin); danach kann dieser Abrechnungskreis berechnet werden.",
  ],
  [
    "SCOPE_INPUTS_UNCLASSIFIED",
    "Für dieses Objekt gibt es noch Zahlungen, Kosten, Abrechnungen oder Wirtschaftspläne ohne Abrechnungskreis. " +
      "Prüfen Sie diese unter „Berechtigungen“ → „Bestand prüfen“, bevor dieser Abrechnungskreis berechnet wird.",
  ],
])("shows the sentence of the refusal %s, not the generic status text, and keeps the draft usable", async (code, message) => {
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, message, code, undefined, { code, message }));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Mahnung ausgeben" }));
  await confirmInApp("Mahnung ausgeben");
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByText(/in diesem Status nicht ausgegeben/)).toBeNull();
  expect(screen.getByRole("button", { name: "Mahnung ausgeben" })).toBeEnabled();
});
