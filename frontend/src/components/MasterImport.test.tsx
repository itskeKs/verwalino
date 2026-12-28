import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within, act } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { MasterImport } from "./MasterImport";
import { PropertiesPage } from "../pages/PropertiesPage";
import * as imports from "../api/masterImport";
import { api, ApiError } from "../api/client";

const auth = vi.hoisted(() => ({ role: "OWNER_ADMIN", user_id: "actor" }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: auth }) }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); auth.role = "OWNER_ADMIN"; });
const csv = "kind;key;property_key\nproperty;house;\nunit;flat;house\nperson;contact;";
const preview: imports.MasterImportPreview = {
  rows: [
    { line: 2, kind: "property", key: "house", values: { name: "Testhaus" } },
    { line: 3, kind: "unit", key: "flat", values: { property_key: "house", number: "1", area: "75,25" } },
    { line: 4, kind: "person", key: "contact", values: { first_name: "Ada", last_name: "Test", email: "ada@example.test" } },
  ], errors: [], counts: { properties: 1, units: 1, persons: 1 }, source_digest: "digest-1",
};
const result: imports.MasterImportResult = { rows: [
  { line: 2, kind: "property", key: "house", id: "property-id" },
  { line: 3, kind: "unit", key: "flat", id: "unit-id" },
  { line: 4, kind: "person", key: "contact", id: "person-id" },
], counts: preview.counts };
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(r => { resolve = r; }); return { promise, resolve }; }
function show(onImported = vi.fn()) { render(<MemoryRouter><MasterImport onImported={onImported} /></MemoryRouter>); return onImported; }
async function selectFile(text = csv, name = "stammdaten.csv") {
  fireEvent.change(screen.getByLabelText("CSV-Datei"), { target: { files: [new File([text], name, { type: "text/csv" })] } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Vorschau prüfen" })).toBeEnabled());
}
async function cleanPreview() {
  await selectFile(); fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" }));
  await screen.findByRole("table", { name: "CSV-Vorschau" });
}
function confirm() { fireEvent.click(screen.getByRole("checkbox", { name: /geprüften CSV-Zeilen/ })); }
// The page also reads the organization's lifecycle status; these tests count the requests of the list and the import.
function listGets(get: { mock: { calls: unknown[][] } }) { return get.mock.calls.filter(([url]) => url !== "/api/organizations/me"); }
it("keeps the entry closed without import requests and opens a real template link", async () => {
  const get = vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  const post = vi.spyOn(api, "post");
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  await screen.findByText("Keine Objekte vorhanden.");
  expect(screen.queryByLabelText("CSV-Datei")).not.toBeInTheDocument();
  expect(listGets(get)).toHaveLength(1); expect(post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "CSV-Stammdaten importieren" }));
  expect(screen.getByRole("link", { name: "CSV-Vorlage herunterladen" })).toHaveAttribute("href", "/api/properties/import/template.csv");
  expect(screen.getByRole("link", { name: "CSV-Vorlage herunterladen" })).toHaveAttribute("download");
  expect(screen.getByLabelText("CSV-Datei")).toBeVisible(); expect(listGets(get)).toHaveLength(1);
});
it.each(["READ_ONLY", "UNKNOWN"])("hides all import controls for %s", async role => {
  auth.role = role; vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  render(<MemoryRouter><PropertiesPage /><MasterImport onImported={vi.fn()} /></MemoryRouter>);
  await screen.findByText("Keine Objekte vorhanden.");
  expect(screen.queryByRole("button", { name: "CSV-Stammdaten importieren" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("CSV-Datei")).not.toBeInTheDocument();
});
it("previews all three kinds, preserves decimal text and requires explicit confirmation", async () => {
  const post = vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  const apply = vi.spyOn(imports, "applyMasterImport").mockResolvedValue(result);
  const reload = show(); await cleanPreview();
  expect(post).toHaveBeenCalledWith({ csv_text: csv, data_audience: null }, expect.any(AbortSignal));
  const table = screen.getByRole("table", { name: "CSV-Vorschau" });
  for (const text of ["Objekt", "Einheit", "Person", "Vorname", "Fläche", "75,25", "ada@example.test"]) expect(within(table).getByText(text)).toBeVisible();
  expect(screen.getByText("1 Objekt · 1 Einheit · 1 Kontakt")).toBeVisible();
  expect(screen.getByRole("button", { name: "Stammdaten importieren" })).toBeDisabled();
  confirm(); fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" }));
  await screen.findByRole("region", { name: "Importergebnis" });
  expect(apply).toHaveBeenCalledTimes(1); expect(reload).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("link", { name: "Objekt house · Testhaus" })).toHaveAttribute("href", "/objekte/property-id");
  expect(screen.getByRole("link", { name: "Einheit flat · Nummer 1" })).toHaveAttribute("href", "/objekte/property-id/einheiten/unit-id");
  expect(screen.getByRole("link", { name: "Person contact · Ada Test" })).toHaveAttribute("href", "/personen/person-id");
  expect(screen.queryByRole("button", { name: "Stammdaten importieren" })).not.toBeInTheDocument();
  // The result shows what the file said for each row, never the stored ids.
  expect(within(screen.getByRole("region", { name: "Importergebnis" })).queryByText(/property-id|unit-id|person-id/)).toBeNull();
});
it("explains every column of the file in German, with its values, beside the template download", () => {
  show();
  const download = screen.getByRole("link", { name: "CSV-Vorlage herunterladen" });
  expect(download).toHaveClass("btn--primary");
  const table = screen.getByRole("table", { name: "CSV-Spalten" });
  const names = within(table).getAllByRole("rowheader").map(cell => cell.textContent);
  expect(names).toEqual(["kind", "key", "property_key", "name", "street", "zip_code", "city", "management_type", "number", "area",
    "heated_area", "usage_type", "first_name", "last_name", "email", "phone", "company_name"]);
  expect(screen.getByText(names.join(";"))).toBeInTheDocument();
  for (const code of ["MIET", "WEG", "SEV", "MISCH", "WOHNUNG", "GEWERBE", "STELLPLATZ", "SONSTIGE", "property", "unit", "person"]) {
    expect(within(table).getByText(code, { selector: "code" })).toBeVisible();
  }
  expect(within(table).getByText(/Postleitzahl mit fünf Ziffern/)).toBeVisible();
  for (const cell of within(table).getAllByRole("rowheader")) expect(cell.querySelector("code")).not.toBeNull();
});
it("shows a preview row with the words of the screen: the kind in German, only the filled columns and no stored key", async () => {
  const filled = (values: Record<string, string>) => Object.fromEntries(["kind", "key", "property_key", "name", "street", "zip_code", "city",
    "management_type", "number", "area", "heated_area", "usage_type", "first_name", "last_name", "email", "phone", "company_name"]
    .map(field => [field, values[field] ?? ""]));
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue({ ...preview, rows: [
    { line: 2, kind: "property", key: "P1", values: filled({ kind: "property", key: "P1", name: "Haus", management_type: "WEG" }) },
    { line: 3, kind: "contact" as never, key: "C1", values: filled({ kind: "contact", key: "C1", last_name: "Test" }) },
  ], errors: [{ line: 3, field: "kind", message: "Die Art des Datensatzes ist ungültig. Erlaubt sind property, unit und person." }, { line: 1, field: "header", message: "Die Kopfzeile stimmt nicht mit der Vorlage überein. Bitte übernehmen Sie die Kopfzeile der Vorlage unverändert." }] });
  show(); await cleanPreview();
  const table = screen.getByRole("table", { name: "CSV-Vorschau" });
  const [first, second] = within(table).getAllByRole("row").slice(1);
  expect(within(first).getAllByRole("cell").map(cell => cell.textContent)).toEqual(["2", "Objekt", "P1", "NameHausVerwaltungsartWEG"]);
  expect(within(second).getAllByRole("cell").map(cell => cell.textContent)).toEqual(["3", "„contact“", "C1", "Nachname" + "Test"]);
  expect(within(table).queryByText("property")).not.toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Zeilenfehler" })).toHaveTextContent("Zeile 3 · Art: Die Art des Datensatzes ist ungültig. Erlaubt sind property, unit und person.");
  expect(screen.getByRole("region", { name: "Zeilenfehler" })).toHaveTextContent("Zeile 1 · Kopfzeile:");
  expect(screen.queryByText(/Weitere Angabe/)).not.toBeInTheDocument();
});
it("shows successful preview row errors and blocks apply", async () => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue({ ...preview, errors: [{ line: 3, field: "area", message: "Ungültige Fläche" }] });
  const apply = vi.spyOn(imports, "applyMasterImport"); show(); await cleanPreview();
  const errors = screen.getByRole("region", { name: "Zeilenfehler" });
  expect(errors).toHaveTextContent("Zeile 3 · Fläche: Ungültige Fläche");
  expect(screen.queryByRole("checkbox", { name: /geprüften CSV-Zeilen/ })).not.toBeInTheDocument();
  expect(apply).not.toHaveBeenCalled();
});
it.each([401, 403])("shows a %s API error and permits explicit preview retry", async status => {
  const post = vi.spyOn(imports, "previewMasterImport").mockRejectedValueOnce(new ApiError(status, "Keine Berechtigung")).mockResolvedValue(preview);
  show(); await selectFile(); fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Keine Berechtigung");
  fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" }));
  await screen.findByRole("table", { name: "CSV-Vorschau" }); expect(post).toHaveBeenCalledTimes(2);
});
it.each([
  ["a lost reply", new TypeError("Antwort verloren")], ["a 503", new ApiError(503, "Unbekannter Ausgang")],
  ["an accepted answer that cannot be read", new Response("<html>Wartung</html>", { status: 200 })],
])("retains the exact apply body/UUID for an uncertain retry after %s", async (_, failure) => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  const apply = vi.spyOn(imports, "applyMasterImport");
  if (failure instanceof ApiError) apply.mockRejectedValueOnce(failure).mockResolvedValue(result);
  else if (failure instanceof Response) vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(failure).mockResolvedValue(Response.json(result));
  else vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(failure).mockResolvedValue(Response.json(result));
  const reload = show(); await cleanPreview(); confirm();
  fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" }));
  await screen.findByRole("alert"); expect(reload).not.toHaveBeenCalled();
  expect(screen.getByText(/Der Importausgang ist unklar/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Import erneut versuchen" }));
  await screen.findByRole("region", { name: "Importergebnis" });
  expect(apply).toHaveBeenCalledTimes(2); expect(apply.mock.calls[0][0]).toEqual(apply.mock.calls[1][0]);
  expect(apply.mock.calls[0][0]).toMatchObject({ csv_text: csv, data_audience: null, expected_digest: "digest-1", request_id: expect.stringMatching(/^[0-9a-f-]{36}$/) });
  expect(reload).toHaveBeenCalledTimes(1);
});
it("aborts and ignores a late preview after a file change", async () => {
  const old = deferred<imports.MasterImportPreview>();
  const post = vi.spyOn(imports, "previewMasterImport").mockReturnValueOnce(old.promise).mockResolvedValue({ ...preview, source_digest: "digest-2" });
  show(); await selectFile(); fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" }));
  await selectFile("kind;key\nproperty;new", "new.csv");
  expect(post.mock.calls[0][1]?.aborted).toBe(true);
  await act(async () => old.resolve(preview));
  expect(screen.queryByRole("table", { name: "CSV-Vorschau" })).not.toBeInTheDocument();
  expect(screen.queryByRole("checkbox", { name: /geprüften CSV-Zeilen/ })).not.toBeInTheDocument();
});
it("invalidates a pending apply and ignores its late success after input changes", async () => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  const old = deferred<imports.MasterImportResult>();
  const apply = vi.spyOn(imports, "applyMasterImport").mockReturnValue(old.promise);
  const reload = show(); await cleanPreview(); confirm(); fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" }));
  await selectFile("kind;key\nproperty;new", "new.csv");
  expect(apply.mock.calls[0][1]?.aborted).toBe(true);
  await act(async () => old.resolve(result));
  expect(screen.queryByRole("region", { name: "Importergebnis" })).not.toBeInTheDocument(); expect(reload).not.toHaveBeenCalled();
});
it("requires explicit admin consent and reason, sends only actor read/prepare/export and invalidates preview", async () => {
  const post = vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  show(); await cleanPreview();
  const consent = screen.getByRole("checkbox", { name: /Datenbereich anlegen/ }); expect(consent).not.toBeChecked();
  fireEvent.click(consent); expect(screen.queryByRole("table", { name: "CSV-Vorschau" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Vorschau prüfen" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Begründung der Freigabe *"), { target: { value: "Mein Verwaltungsauftrag" } });
  fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" })); await screen.findByRole("table", { name: "CSV-Vorschau" });
  expect(post.mock.calls[1][0].data_audience).toEqual({ label: "CSV-Stammdatenimport", reason: "Mein Verwaltungsauftrag", grants: [{ user_id: "actor", capabilities: ["read", "prepare", "export"], reason: "Mein Verwaltungsauftrag" }] });
  fireEvent.change(screen.getByLabelText("Begründung der Freigabe *"), { target: { value: "Anderer Auftrag" } });
  expect(screen.queryByRole("table", { name: "CSV-Vorschau" })).not.toBeInTheDocument();
});
it("does not allow clerks to self-grant and sends no silent audience", async () => {
  auth.role = "CLERK"; const post = vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  show(); await cleanPreview(); expect(screen.queryByRole("checkbox", { name: /Datenbereich anlegen/ })).not.toBeInTheDocument();
  expect(post.mock.calls[0][0].data_audience).toBeNull();
});
it("rejects invalid UTF-8 and oversized files visibly without making requests", async () => {
  const post = vi.spyOn(imports, "previewMasterImport"); show();
  fireEvent.change(screen.getByLabelText("CSV-Datei"), { target: { files: [new File([new Uint8Array([255])], "bad.csv")] } });
  expect(await screen.findByRole("alert")).toHaveTextContent("UTF-8");
  expect(screen.getByRole("button", { name: "Vorschau prüfen" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("CSV-Datei"), { target: { files: [new File([new Uint8Array(262145)], "large.csv")] } });
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("256")); expect(post).not.toHaveBeenCalled();
});
it("prevents duplicate apply submissions while a request is pending", async () => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview); const pending = deferred<imports.MasterImportResult>();
  const apply = vi.spyOn(imports, "applyMasterImport").mockReturnValue(pending.promise);
  show(); await cleanPreview(); confirm(); const button = screen.getByRole("button", { name: "Stammdaten importieren" });
  fireEvent.click(button); fireEvent.click(button); expect(apply).toHaveBeenCalledTimes(1);
  await act(async () => pending.resolve(result));
});
it.each([401, 403])("shows apply authorization error %s without pretending success", async status => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  const apply = vi.spyOn(imports, "applyMasterImport").mockRejectedValueOnce(new ApiError(status, "Freigabe fehlt")).mockResolvedValue(result);
  const reload = show(); await cleanPreview(); confirm();
  fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Freigabe fehlt");
  expect(screen.queryByRole("region", { name: "Importergebnis" })).not.toBeInTheDocument(); expect(reload).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Import erneut versuchen" }));
  await screen.findByRole("region", { name: "Importergebnis" }); expect(apply.mock.calls[0][0]).toEqual(apply.mock.calls[1][0]);
});
it("retains an uncertain retry across closing and reopening the panel", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  const apply = vi.spyOn(imports, "applyMasterImport").mockRejectedValueOnce(new Error("Antwort verloren")).mockResolvedValue(result);
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>); await screen.findByText("Keine Objekte vorhanden.");
  const toggle = screen.getByRole("button", { name: "CSV-Stammdaten importieren" });
  fireEvent.click(toggle); await cleanPreview(); confirm();
  fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" })); await screen.findByRole("alert");
  fireEvent.click(toggle); expect(screen.queryByRole("button", { name: "Import erneut versuchen" })).not.toBeInTheDocument();
  fireEvent.click(toggle); fireEvent.click(screen.getByRole("button", { name: "Import erneut versuchen" }));
  await screen.findByRole("region", { name: "Importergebnis" }); expect(apply.mock.calls[0][0]).toEqual(apply.mock.calls[1][0]);
});
it("requires a new preview and confirmation and creates a new key after file changes", async () => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  const apply = vi.spyOn(imports, "applyMasterImport").mockRejectedValueOnce(new Error("Antwort verloren")).mockResolvedValue(result);
  show(); await cleanPreview(); confirm(); fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" })); await screen.findByRole("alert");
  await selectFile(csv + "\n", "revised.csv");
  expect(screen.queryByRole("button", { name: "Import erneut versuchen" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" })); await screen.findByRole("table", { name: "CSV-Vorschau" });
  expect(screen.getByRole("checkbox", { name: /geprüften CSV-Zeilen/ })).not.toBeChecked();
  confirm(); fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" })); await screen.findByRole("region", { name: "Importergebnis" });
  expect(apply.mock.calls[1][0].request_id).not.toBe(apply.mock.calls[0][0].request_id);
  expect(apply.mock.calls[1][0].csv_text).toBe(csv + "\n");
});
it("ignores a late preview after audience consent changes", async () => {
  const pending = deferred<imports.MasterImportPreview>(); const post = vi.spyOn(imports, "previewMasterImport").mockReturnValue(pending.promise);
  show(); await selectFile(); fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /Datenbereich anlegen/ }));
  expect(post.mock.calls[0][1]?.aborted).toBe(true); await act(async () => pending.resolve(preview));
  expect(screen.queryByRole("table", { name: "CSV-Vorschau" })).not.toBeInTheDocument();
});
it("renders CSV values and row errors as plain text", async () => {
  const text = '<img src=x onerror="alert(1)">';
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue({ ...preview, rows: [{ ...preview.rows[0], values: { name: text } }], errors: [{ line: 2, field: "name", message: text }] });
  const { container } = render(<MemoryRouter><MasterImport onImported={vi.fn()} /></MemoryRouter>);
  await cleanPreview(); expect(screen.getAllByText(text, { exact: false })).toHaveLength(2); expect(container.querySelector("img")).toBeNull();
});
it("reloads the paginated property list once after a successful import", async () => {
  const get = vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview); vi.spyOn(imports, "applyMasterImport").mockResolvedValue(result);
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>); await screen.findByText("Keine Objekte vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "CSV-Stammdaten importieren" })); await cleanPreview(); confirm();
  fireEvent.click(screen.getByRole("button", { name: "Stammdaten importieren" })); await screen.findByRole("region", { name: "Importergebnis" });
  await waitFor(() => expect(listGets(get)).toHaveLength(2));
  expect(listGets(get).every(([url]) => String(url).startsWith("/api/properties/page"))).toBe(true);
});

it("writes the values of a preview row at the regular weight and marks the reason as required", async () => {
  vi.spyOn(imports, "previewMasterImport").mockResolvedValue(preview);
  show(); await cleanPreview();
  const values = screen.getByRole("table", { name: "CSV-Vorschau" }).querySelectorAll("dd");
  expect(values.length).toBeGreaterThan(0);
  for (const value of values) expect(value.className).not.toMatch(/font-semibold/);
  for (const box of screen.getAllByRole("checkbox")) expect(box.closest("label")).toHaveClass("choice-hang");
  fireEvent.click(screen.getByRole("checkbox", { name: /Datenbereich anlegen/ }));
  expect(screen.getByLabelText("Begründung der Freigabe *")).toBeRequired();
});

it("says that the server cannot be reached when the preview cannot be sent", async () => {
  show(); await selectFile();
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  fireEvent.click(screen.getByRole("button", { name: "Vorschau prüfen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});
