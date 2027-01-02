import { confirmInApp } from "../test/confirm";
import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { MandateDetailPage } from "./MandateDetailPage";
import { api, ApiError } from "../api/client";

vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { role: "CLERK" } }) }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const mandate = { id: "mandate", label: "Source mandate", mandate_type: "WEG", start_date: "2025-01-01", end_date: null };
// The API writes the upload time with Python's `str(datetime)`: a space instead of the `T`, microseconds.
const doc = { id: "doc", management_mandate_id: "mandate", accounting_scope_id: "scope", scope_reason: "Reviewed", archived_at: null, archive_reason: null,
  doc_type: "VERWALTERVERTRAG", title: "Source contract", original_filename: "contract.pdf", content_byte_size: 100,
  uploaded_at: "2026-12-24 18:15:40.073756+00:00", uploaded_by: "actor" };
const renderPage = () => render(<MemoryRouter initialEntries={["/mandate/mandate"]}><Routes><Route path="/mandate/:mandateId" element={<MandateDetailPage />} /></Routes></MemoryRouter>);

it("describes visible documents as partial and preserves original evidence through explicit reasoned archive", async () => {
  let archived = false;
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url.includes("/documents")) return archived && !url.includes("true") ? [] : [{ ...doc, archived_at: archived ? "2026-10-02" : null, archive_reason: archived ? "Replaced" : null }];
    if (url.includes("/accounting-scopes")) return { items: [], next_cursor: null };
    return mandate;
  });
  const post = vi.spyOn(api, "post").mockImplementation(async () => { archived = true; return { ...doc, archived_at: "2026-10-02" }; });
  renderPage();
  await screen.findByText("Source contract");
  expect(screen.getByText(/keine vollständige Mandatsakte/)).toHaveTextContent("bleiben in Quarantäne und sind hier nicht zugänglich");
  expect(screen.queryByText(/bisherige Zugriff innerhalb der Organisation/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Löschen" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Archivieren" }));
  expect(screen.getByRole("button", { name: "Archivierung speichern" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Begründung der Archivierung"), { target: { value: "Replaced" } });
  fireEvent.click(screen.getByRole("button", { name: "Archivierung speichern" }));
  await screen.findByText("Keine zugänglichen Unterlagen für diese Auswahl.");
  expect(post).toHaveBeenCalledWith("/api/mandates/mandate/documents/doc/archive", { reason: "Replaced" });
  fireEvent.click(screen.getByLabelText("Archivierte Unterlagen anzeigen"));
  await screen.findByText("Source contract");
  expect(screen.queryByRole("button", { name: "Archivieren" })).toBeNull();
  expect(screen.getByRole("link", { name: "Öffnen" })).toHaveAttribute("href", "/api/mandates/mandate/documents/doc/download");
});

it("hides stale documents after a failed reload instead of claiming an empty mandate", async () => {
  let failing = false;
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url.includes("/documents")) { if (failing) throw new Error("Access changed"); return [doc]; }
    if (url.includes("/accounting-scopes")) return { items: [], next_cursor: null };
    return mandate;
  });
  renderPage();
  await screen.findByText("Source contract");
  failing = true;
  fireEvent.click(screen.getByRole("button", { name: "Unterlagen neu laden" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Unterlagen derzeit nicht verfügbar");
  expect(screen.queryByText("Source contract")).toBeNull();
  expect(screen.queryByText("Keine zugänglichen Unterlagen für diese Auswahl.")).toBeNull();
});

it("requires an explicit scope and review reason before uploading an independently held original", async () => {
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url.includes("/documents")) return [];
    if (url.includes("/accounting-scopes")) return { items: [], next_cursor: null };
    return mandate;
  });
  renderPage();
  const file = await screen.findByLabelText("Datei *");
  fireEvent.change(file, { target: { files: [new File(["synthetic original"], "original.pdf", { type: "application/pdf" })] } });
  expect(screen.getByRole("button", { name: "Hochladen" })).toBeDisabled();
  expect(screen.getByText(/eigenständig vorliegendes Original/)).toBeVisible();
});

it("tells a user without any scope to upload into what is missing and where it is set up", async () => {
  let scopes: unknown[] = [];
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url.includes("/documents")) return [];
    if (url.includes("/accounting-scopes")) return { items: scopes, next_cursor: null };
    return mandate;
  });
  const view = renderPage();
  const hint = await screen.findByText(/steht kein Bereich zur Auswahl/);
  expect(within(hint.closest("[role=note]") as HTMLElement).getByRole("link", { name: "Teamrechte" })).toHaveAttribute("href", "/berechtigungen/teamrechte");
  expect(hint).toHaveTextContent("„Bereich anlegen“");
  expect(screen.getByRole("button", { name: "Hochladen" })).toBeDisabled();
  view.unmount();
  scopes = [{ id: "scope", label: "WEG Haus", scope_type: "WEG", valid_from: "2026-01-01", valid_to: null }];
  renderPage();
  await screen.findByText(/WEG Haus/, { selector: "option" });
  expect(screen.queryByText(/steht kein Bereich zur Auswahl/)).toBeNull();
});

it("formats a file size and ignores a deletion confirmed after leaving the mandate", async () => {
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url.includes("/documents")) return [{ ...doc, content_byte_size: 1572864, accounting_scope_id: null }];
    if (url.includes("/accounting-scopes")) return { items: [], next_cursor: null };
    return mandate;
  });
  const remove = vi.spyOn(api, "delete");
  const view = render(<ConfirmProvider><MemoryRouter initialEntries={["/mandate/mandate"]}>
    <Routes><Route path="/mandate/:mandateId" element={<MandateDetailPage />} /></Routes>
  </MemoryRouter></ConfirmProvider>);
  const size = await screen.findByText(/1,5 MB/);
  expect(size.textContent).toContain("1,5\u00a0MB");
  expect(screen.getByText("24.12.2026, 19:15 Uhr")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Löschen" }));
  expect(screen.getByRole("dialog", { name: "Dokument wirklich löschen?" })).toBeVisible();
  view.rerender(<ConfirmProvider><p>Andere Seite</p></ConfirmProvider>);
  await confirmInApp("Löschen");
  expect(remove).not.toHaveBeenCalled();
});

const scopes = [{ id: "scope", label: "Haus", scope_type: "MIET", valid_from: "2026-01-01", valid_to: null }];
function answers() {
  return vi.spyOn(api, "get").mockImplementation(async url => {
    if (url.includes("/documents")) return [doc];
    if (url.includes("/accounting-scopes")) return { items: scopes, next_cursor: null };
    return mandate;
  });
}

it("names the type of a scope in words", async () => {
  answers(); renderPage();
  expect(await screen.findByText(/Haus · Mietobjekt · 01\.01\.2026 – offen/, { selector: "option" })).toBeInTheDocument();
  expect(screen.queryByText(/· MIET ·/)).not.toBeInTheDocument();
});

it("keeps the way back and the title when the mandate cannot be loaded, and links back like every detail page", async () => {
  const get = vi.spyOn(api, "get").mockRejectedValue(new ApiError(500, "Interner Fehler"));
  const view = renderPage();
  expect(await screen.findByRole("heading", { level: 1, name: "Mandat" })).toBeVisible();
  expect(screen.getByRole("link", { name: /Alle Mandate/ })).toHaveClass("list-back-link", "link");
  expect(screen.getByRole("alert")).toHaveTextContent("Interner Fehler");
  const before = get.mock.calls.length;
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(get.mock.calls.length).toBeGreaterThan(before);
  view.unmount(); vi.restoreAllMocks();
  answers(); renderPage();
  await screen.findByRole("heading", { name: "Source mandate" });
  expect(screen.getByRole("link", { name: /Alle Mandate/ })).toHaveClass("list-back-link", "link");
});

it("hangs the archive choice into the card and keeps „Unterlagen neu laden“ at its own width", async () => {
  answers(); renderPage();
  const reload = await screen.findByRole("button", { name: "Unterlagen neu laden" });
  expect(reload.parentElement).toHaveClass("actions");
  expect(screen.getByRole("checkbox", { name: "Archivierte Unterlagen anzeigen" }).closest("label")).toHaveClass("choice-hang");
});

it("keeps the typed reason when „Archivieren“ is pressed again", async () => {
  answers(); renderPage();
  const archive = await screen.findByRole("button", { name: "Archivieren" });
  fireEvent.click(archive);
  const reason = screen.getByLabelText("Begründung der Archivierung");
  fireEvent.change(reason, { target: { value: "Ersetzt" } });
  fireEvent.click(archive);
  expect(reason).toHaveValue("Ersetzt");
  expect(reason).toHaveFocus();
});

it("says that the server cannot be reached when the mandate cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  renderPage();
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});
