import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SourceClassificationsPage } from "./SourceClassificationsPage";
import { api, ApiError } from "../api/client";

const source = { id: "original", document_id: "original", property_id: "property", property_name: "Haus am Park",
  content_sha256: "a".repeat(64), source_context_digest: "b".repeat(64), source_uploaded_by: "actor", linked_import_count: 1,
  can_admit: true, can_preview: true, quiescent: true };
let role = "OWNER_ADMIN";
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { role } }) }));
// A failed request answers in a later task than the press, as on a network.
const later = (reason: Error) => new Promise<never>((_, reject) => setTimeout(() => reject(reason), 5));
afterEach(() => { cleanup(); vi.restoreAllMocks(); role = "OWNER_ADMIN"; });
function show(path = "/altquellen") {
  render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/altquellen" element={<SourceClassificationsPage />} /><Route path="/altquellen/:reviewId" element={<SourceClassificationsPage />} /></Routes></MemoryRouter>);
}
function mockSources(items: (Omit<typeof source, "source_uploaded_by"> & { source_uploaded_by: string | null })[] = [source]) {
  return vi.spyOn(api, "get").mockImplementation(async (path) => path === "/api/access-preparation/source-security"
    ? { mode: "PREPARATION", changed_at: null } : { items, next_cursor: null });
}
function confirm() {
  fireEvent.change(screen.getByLabelText("Begründung der Einstufung"), { target: { value: "Original und Ziel geprüft" } });
  fireEvent.click(screen.getByRole("checkbox"));
}

it("retains exact classification, digest and key after an unconfirmed response", async () => {
  mockSources();
  const post = vi.spyOn(api, "post").mockRejectedValueOnce(new Error("Lost reply")).mockResolvedValue({ ...source, id: "receipt", decision: "ADMITTED", reason: "Original und Ziel geprüft", created_at: "2026-10-02T12:00:00Z" });
  show();
  expect(await screen.findByRole("button", { name: "Einstufung speichern" })).toBeDisabled();
  expect(screen.getByText(/objektbezogene Quellschutz ist noch aus/)).toBeVisible();
  confirm(); fireEvent.click(screen.getByRole("button", { name: "Einstufung speichern" }));
  await screen.findByText(/Keine bestätigte Antwort erhalten/);
  expect(screen.getByRole("combobox")).toBeDisabled();
  expect(screen.getByLabelText("Begründung der Einstufung")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Denselben Auftrag wiederholen" }));
  await screen.findByRole("link", { name: "Prüfnachweis öffnen" });
  expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
  expect(post.mock.calls[0][1]).toEqual({ document_id: "original", property_id: "property", content_sha256: source.content_sha256,
    source_context_digest: source.source_context_digest, decision: "ADMITTED", reason: "Original und Ziel geprüft" });
});

it("offers only quarantine and no original link for unknown custody", async () => {
  mockSources([{ ...source, can_admit: false, can_preview: false, source_uploaded_by: null }]);
  show(); await screen.findByRole("combobox");
  expect(nativeSelect(screen.getByRole("combobox"))).toHaveValue("QUARANTINED");
  expect(screen.getByRole("option", { hidden: true, name: "Quelle freigeben" })).toBeDisabled();
  expect(screen.queryByRole("link", { name: "Eigenes Original prüfen" })).not.toBeInTheDocument();
  expect(screen.getByText(/Herkunft umzuschreiben/)).toBeVisible();
});

it("requires renewed confirmation after changing the decision", async () => {
  mockSources();
  show(); await screen.findByRole("checkbox"); confirm();
  expect(screen.getByRole("button", { name: "Einstufung speichern" })).toBeEnabled();
  chooseOption(screen.getByRole("combobox"), "QUARANTINED");
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByRole("button", { name: "Einstufung speichern" })).toBeDisabled();
});

it("requires refreshed context and new confirmation after conflict", async () => {
  const get = mockSources();
  const post = vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, "Stale context"));
  show(); await screen.findByRole("checkbox"); confirm();
  fireEvent.click(screen.getByRole("button", { name: "Einstufung speichern" }));
  await screen.findByText(/Prüfstand hat sich geändert/);
  get.mockResolvedValue({ items: [{ ...source, source_context_digest: "c".repeat(64) }], next_cursor: null });
  fireEvent.click(screen.getByRole("button", { name: "Liste neu laden" }));
  await screen.findByRole("button", { name: "Einstufung speichern" });
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  confirm(); fireEvent.click(screen.getByRole("button", { name: "Einstufung speichern" }));
  await screen.findByText(/Prüfstand hat sich geändert/);
  expect(post.mock.calls[1][1]).toMatchObject({ source_context_digest: "c".repeat(64) });
  expect(post.mock.calls[0][2]).not.toEqual(post.mock.calls[1][2]);
});

it("does not request pending sources for a clerk", () => {
  role = "CLERK"; const get = vi.spyOn(api, "get"); show();
  expect(screen.getByText(/Einstufung erfordert Administratorrechte/)).toBeVisible();
  expect(get).not.toHaveBeenCalled();
});

it("does not expose a receipt after current access is denied", async () => {
  vi.spyOn(api, "get").mockRejectedValue(new ApiError(404, "Denied"));
  show("/altquellen/receipt"); await screen.findByText(/Prüfnachweis mit Ihren aktuellen Rechten nicht verfügbar/);
  expect(screen.queryByRole("region", { name: "Prüfnachweis" })).not.toBeInTheDocument();
});

it.each([
  ["PREPARATION", "Der objektbezogene Quellschutz ist noch aus."],
  ["ENFORCED", "Mitarbeitende sehen nur ausdrücklich freigegebene Objektdaten"],
  ["PAUSED", "Quellen- und Finanzaktionen sind angehalten."],
])("shows the live %s protection state on legacy source classification", async (mode, message) => {
  const get = vi.spyOn(api, "get").mockImplementation(async (path) => path === "/api/access-preparation/source-security"
    ? { mode, changed_at: null } : { items: [source], next_cursor: null });
  show();
  expect(await screen.findByText((text) => text.includes(message))).toBeVisible();
  expect(get).toHaveBeenCalledWith("/api/access-preparation/source-security", expect.anything());
  expect(screen.queryByText(/Sie ist noch nicht aktiviert/)).not.toBeInTheDocument();
});

it("reports unavailable protection instead of claiming preparation when status fails", async () => {
  vi.spyOn(api, "get").mockImplementation(async (path) => {
    if (path === "/api/access-preparation/source-security") throw new Error("Unavailable");
    return { items: [source], next_cursor: null };
  });
  show();
  expect(await screen.findByText(/Der aktuelle Quellschutz ist nicht verfügbar/)).toBeVisible();
  expect(screen.queryByText(/noch nicht aktiviert|Quellschutz ist noch aus/)).not.toBeInTheDocument();
});

it("brings a failed reload of the list into view, not the failed first load", async () => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(async path => {
      if (path === "/api/access-preparation/source-security") return { mode: "PREPARATION", changed_at: null };
      return later(new ApiError(503, "Abruf fehlgeschlagen."));
    });
    show();
    await screen.findByText("Abruf fehlgeschlagen.");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Liste neu laden" }));
      // The press itself does not move the page to the message it is about to replace.
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});
