import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api, ApiError, uploadFormData } from "../api/client";
import { OrganizationDataCard } from "./OrganizationDataCard";

vi.mock("../api/client", async original => ({ ...await original<typeof import("../api/client")>(),
  api: { getDownload: vi.fn(), get: vi.fn(), post: vi.fn() }, uploadFormData: vi.fn() }));

// What the export endpoint answers: the archive and the statement headers (X-Export-Importable, X-Export-Exceeded).
const archive = (headers: Record<string, string> = { "X-Export-Importable": "true" }) => ({ blob: new Blob(["archive"]), headers: new Headers(headers) });
const TOO_LARGE = { "X-Export-Importable": "false", "X-Export-Exceeded": JSON.stringify([{ name: "archive_bytes", figure: 37_748_736, limit: 26_214_400 }]) };
const STATEMENT = "Dieses Archiv kann auf dieser Installation nicht wieder importiert werden: Es überschreitet die Importgrenze (Archiv 36 MiB, Grenze 25 MiB). Es bleibt gültig für eine Installation mit höherer Kapazität.";
const HANDOFF = "Das Archiv wurde zum Download an Ihren Browser übergeben.";
const AVAILABLE = { id: "org", name: "Verwaltung", import_available: true, deletion: null };
const PREVIEW = { status: "requested", organization_name: "Verwaltung", notice: "Hinweis.", retention: { retained: {}, erased: { person: 0 }, erased_fields: [] } };

beforeEach(() => {
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:organization"), revokeObjectURL: vi.fn() }));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  vi.mocked(api.getDownload).mockReset();
  vi.mocked(api.get).mockReset().mockResolvedValue({ id: "org", name: "Verwaltung", import_available: false, deletion: null });
  vi.mocked(api.post).mockReset();
  vi.mocked(uploadFormData).mockReset();
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("downloads the real archive only on explicit request", async () => {
  vi.mocked(api.getDownload).mockResolvedValue(archive());
  render(<OrganizationDataCard />);
  expect(api.getDownload).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Daten exportieren" }));
  await waitFor(() => expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledTimes(1));
  expect((await screen.findByText(HANDOFF)).closest("[role=status]")).not.toBeNull();
  expect(api.getDownload).toHaveBeenCalledWith("/api/organizations/export", { method: "POST", signal: expect.any(AbortSignal) });
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:organization");
});

it("preserves the server refusal and allows retry without a false download", async () => {
  vi.mocked(api.getDownload).mockRejectedValueOnce(new ApiError(429, "Bitte warten Sie eine Minute.")).mockResolvedValueOnce(archive());
  render(<OrganizationDataCard />);
  fireEvent.click(screen.getByRole("button", { name: "Daten exportieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte warten Sie eine Minute.");
  expect(HTMLAnchorElement.prototype.click).not.toHaveBeenCalled();
  expect(screen.queryByText(HANDOFF)).not.toBeInTheDocument();
  const retry = screen.getByRole("button", { name: "Daten exportieren" });
  expect(retry).toBeEnabled();
  fireEvent.click(retry);
  expect(await screen.findByText(HANDOFF)).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("blocks repeated requests and ignores a result after unmount", async () => {
  let complete!: (download: ReturnType<typeof archive>) => void;
  vi.mocked(api.getDownload).mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  const view = render(<OrganizationDataCard />);
  const button = screen.getByRole("button", { name: "Daten exportieren" });
  fireEvent.click(button); fireEvent.click(button);
  expect(api.getDownload).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "Export wird vorbereitet …" })).toBeDisabled();
  expect(screen.getByText("Export wird vorbereitet …", { selector: "[role=status]" })).toBeVisible();
  expect(screen.queryByText(HANDOFF)).not.toBeInTheDocument();
  view.unmount();
  await act(async () => { complete(archive()); });
  expect(HTMLAnchorElement.prototype.click).not.toHaveBeenCalled();
});

it("keeps the selected file and allows retry when an available import is refused", async () => {
  vi.mocked(api.get).mockResolvedValue(AVAILABLE);
  vi.mocked(uploadFormData).mockRejectedValue(new ApiError(422, "Fehlende Abhängigkeiten: person (2)."));
  render(<OrganizationDataCard />);
  const input = await screen.findByLabelText("Exportarchiv");
  const file = new File(["archive"], "organisation.tar.gz", { type: "application/gzip" });
  fireEvent.change(input, { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: "Daten importieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Fehlende Abhängigkeiten");
  expect((input as HTMLInputElement).files?.[0]).toBe(file);
  expect(screen.getByRole("button", { name: "Daten importieren" })).toBeEnabled();
});

it("clears the file and disables more imports after success even when the lifecycle still offers the action", async () => {
  vi.mocked(api.get).mockResolvedValue(AVAILABLE);
  vi.mocked(uploadFormData).mockResolvedValue({ row_counts: { property: 2, person: 3 } });
  render(<OrganizationDataCard />);
  const input = await screen.findByLabelText<HTMLInputElement>("Exportarchiv");
  const submit = screen.getByRole("button", { name: "Daten importieren" });
  await userEvent.upload(input, new File(["archive"], "organisation.tar.gz"));
  expect(input.files?.[0].name).toBe("organisation.tar.gz");
  fireEvent.click(submit);
  const outcome = await screen.findByText("Import abgeschlossen: 5 Datensätze aus dem Archiv verarbeitet.");
  expect(outcome.closest("[role=status]")).not.toBeNull();
  expect(submit.compareDocumentPosition(outcome) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(input).toHaveValue("");
  expect(input.files).toHaveLength(0);
  expect(input).toBeDisabled();
  expect(submit).toBeDisabled();
  fireEvent.click(submit);
  expect(uploadFormData).toHaveBeenCalledTimes(1);
});

// A request that the real client lost: the browser's rejection, marked as a lost connection.
async function lostRequest() {
  const { api: real } = await vi.importActual<typeof import("../api/client")>("../api/client");
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  return real.get("/api/lost").catch((reason: unknown) => reason);
}
const UNREACHABLE = "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.";

it("says that the server cannot be reached, not the browser's own text, when the import is lost", async () => {
  vi.mocked(api.get).mockResolvedValue(AVAILABLE);
  vi.mocked(uploadFormData).mockRejectedValue(await lostRequest());
  render(<OrganizationDataCard />);
  fireEvent.change(await screen.findByLabelText("Exportarchiv"), { target: { files: [new File(["archive"], "organisation.tar.gz")] } });
  fireEvent.click(screen.getByRole("button", { name: "Daten importieren" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(UNREACHABLE);
  expect(alert).not.toHaveTextContent("Failed to fetch");
});

it("says that the server cannot be reached, not the browser's own text, when the export is lost", async () => {
  vi.mocked(api.getDownload).mockRejectedValue(await lostRequest());
  render(<OrganizationDataCard />);
  fireEvent.click(screen.getByRole("button", { name: "Daten exportieren" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(UNREACHABLE);
  expect(alert).not.toHaveTextContent("Failed to fetch");
});

it.each(["IMPORT_INTEGRITY_REFUSAL", "IMPORT_USER_ADDRESS_HELD"])("gives conditional transfer guidance only for an integrity refusal (%s)", async code => {
  vi.mocked(api.get).mockResolvedValue(AVAILABLE);
  vi.mocked(uploadFormData).mockRejectedValue(new ApiError(422,
    "Die Daten können unter den aktuellen Integritäts- und Freigaberegeln nicht importiert werden.", code, "Entität: accounting_scope"));
  render(<OrganizationDataCard />);
  await userEvent.upload(await screen.findByLabelText("Exportarchiv"), new File(["archive"], "organisation.tar.gz"));
  fireEvent.click(screen.getByRole("button", { name: "Daten importieren" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Die Daten können unter den aktuellen Integritäts- und Freigaberegeln nicht importiert werden.");
  if (code === "IMPORT_INTEGRITY_REFUSAL") {
    expect(alert).toHaveTextContent(/Falls Sie Bereiche.*bereits gelöscht.*dieselbe Anmeldeadresse/);
    expect(alert).toHaveTextContent(/selbst gehosteten.*keine Selbstregistrierung.*Betreiber/);
  } else {
    expect(alert).not.toHaveTextContent("Selbstregistrierung");
  }
  expect(screen.getByText(new RegExp(`Fehlercode: ${code}`)).closest("details")).not.toHaveAttribute("open");
});

it("puts import entity names and source IDs in a technical disclosure", async () => {
  vi.mocked(api.get).mockResolvedValue({ id: "org", name: "Verwaltung", import_available: true, deletion: null });
  vi.mocked(uploadFormData).mockRejectedValue(Object.assign(new ApiError(422, "Im Archiv fehlen benötigte Abhängigkeiten."), {
    technicalDetails: "person_data_domain: 1 (synthetic-source-id)",
  }));
  render(<OrganizationDataCard />);
  fireEvent.change(await screen.findByLabelText("Exportarchiv"), { target: { files: [new File(["archive"], "organisation.tar.gz")] } });
  fireEvent.click(screen.getByRole("button", { name: "Daten importieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Im Archiv fehlen benötigte Abhängigkeiten.");
  const technical = screen.getByText(/person_data_domain/).closest("details");
  expect(technical).not.toHaveAttribute("open");
  expect(screen.getByText("Technische Details")).toBeVisible();
});

it.each(["QUOTA_STORAGE_EXCEEDED", "UPLOAD_TOO_LARGE"])("shows the structured import refusal code %s in technical details", async code => {
  const message = "Datei zu groß. Bitte wählen Sie eine kleinere Datei.";
  vi.mocked(api.get).mockResolvedValue({ id: "org", name: "Verwaltung", import_available: true, deletion: null });
  vi.mocked(uploadFormData).mockRejectedValue(new ApiError(413, message, code, "Entität: person"));
  render(<OrganizationDataCard />);
  const input = await screen.findByLabelText("Exportarchiv");
  const file = new File(["archive"], "organisation.tar.gz");
  fireEvent.change(input, { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: "Daten importieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getByRole("alert")).not.toHaveTextContent(code);
  const details = screen.getByText(new RegExp(`Fehlercode: ${code}`));
  expect(details).toHaveTextContent("Entität: person");
  expect(details.closest("details")).not.toHaveAttribute("open");
  expect((input as HTMLInputElement).files?.[0]).toBe(file);
});

it("shows retention, strongly suggests a fresh export and requires the exact organization name", async () => {
  vi.mocked(api.get).mockResolvedValue({ id: "org", name: "Lange Verwaltung GmbH", import_available: false, deletion: null });
  vi.mocked(api.post).mockResolvedValue({ status: "requested", organization_name: "Lange Verwaltung GmbH", notice: "Nach der Löschung ist keine Anmeldung mehr möglich; aufbewahrungspflichtige Unterlagen bleiben für acht Jahre beim Betreiber.", retention: { retained: { audit_event: { count: 4, until: "2034-12-31" } }, erased: { person: 2 }, erased_fields: ["Ungebundene Personendaten"] } });
  render(<OrganizationDataCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Organisation löschen" }));
  const confirm = await screen.findByRole("button", { name: "Löschung bestätigen" });
  expect(confirm).toBeDisabled();
  expect(screen.getByText(/Nach der Löschung ist keine Anmeldung/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Organisationsname zur Bestätigung"), { target: { value: "Lange Verwaltung GmbH" } });
  expect(confirm).toBeEnabled();
  expect(screen.getByRole("button", { name: "Jetzt frischen Export erstellen" })).toBeVisible();
});

it("keeps export and import together and puts the destructive action in a section of its own", async () => {
  vi.mocked(api.get).mockResolvedValue({ id: "org", name: "Verwaltung", import_available: true, deletion: null });
  render(<OrganizationDataCard />);
  const section = await screen.findByRole("region", { name: "Organisation löschen" });
  const remove = within(section).getByRole("button", { name: "Organisation löschen" });
  expect(within(section).queryByRole("button", { name: "Daten exportieren" })).not.toBeInTheDocument();
  expect(within(section).queryByRole("button", { name: "Daten importieren" })).not.toBeInTheDocument();
  const exportButton = screen.getByRole("button", { name: "Daten exportieren" });
  const importButton = await screen.findByRole("button", { name: "Daten importieren" });
  expect(exportButton.compareDocumentPosition(importButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(importButton.compareDocumentPosition(remove) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(exportButton.parentElement).not.toContainElement(remove);
});

it("keeps the deletion section after an export error", async () => {
  vi.mocked(api.getDownload).mockRejectedValue(new ApiError(500, "Export fehlgeschlagen."));
  render(<OrganizationDataCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Daten exportieren" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Export fehlgeschlagen.");
  const section = screen.getByRole("region", { name: "Organisation löschen" });
  expect(within(section).getByRole("button", { name: "Organisation löschen" })).toBeEnabled();
});

it("states under the button that an export above the import capacity cannot be imported here, and still downloads it", async () => {
  vi.mocked(api.getDownload).mockResolvedValue(archive(TOO_LARGE));
  render(<OrganizationDataCard />);
  expect(screen.queryByText(STATEMENT)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Daten exportieren" }));
  expect((await screen.findByText(STATEMENT)).closest("[role=note]")).not.toBeNull();
  expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "Daten exportieren" }).compareDocumentPosition(screen.getByText(STATEMENT)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

it("shows nothing about the import when the export can be imported", async () => {
  vi.mocked(api.getDownload).mockResolvedValue(archive());
  render(<OrganizationDataCard />);
  fireEvent.click(screen.getByRole("button", { name: "Daten exportieren" }));
  expect(await screen.findByText(HANDOFF)).toBeVisible();
  expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(STATEMENT)).not.toBeInTheDocument();
});

it("replaces the statement when the next export fits, and drops it when the next export fails", async () => {
  vi.mocked(api.getDownload).mockResolvedValueOnce(archive(TOO_LARGE)).mockResolvedValueOnce(archive()).mockResolvedValueOnce(archive(TOO_LARGE))
    .mockRejectedValueOnce(new ApiError(500, "Export fehlgeschlagen."));
  render(<OrganizationDataCard />);
  const button = () => screen.getByRole("button", { name: "Daten exportieren" });
  fireEvent.click(button());
  expect(await screen.findByText(STATEMENT)).toBeVisible();
  fireEvent.click(button());
  // The earlier statement goes as the export starts; the handoff sentence comes when it has ended.
  expect(await screen.findByText(HANDOFF)).toBeVisible();
  expect(screen.queryByText(STATEMENT)).not.toBeInTheDocument();
  fireEvent.click(button());
  expect(await screen.findByText(STATEMENT)).toBeVisible();
  fireEvent.click(button());
  expect(await screen.findByRole("alert")).toHaveTextContent("Export fehlgeschlagen.");
  expect(screen.queryByText(STATEMENT)).not.toBeInTheDocument();
  expect(screen.queryByText(HANDOFF)).not.toBeInTheDocument();
});

it("states in the deletion section, after „Jetzt frischen Export erstellen“, that the fresh export cannot be imported here", async () => {
  vi.mocked(api.post).mockResolvedValue(PREVIEW);
  vi.mocked(api.getDownload).mockResolvedValue(archive(TOO_LARGE));
  render(<OrganizationDataCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Organisation löschen" }));
  const dialog = await screen.findByRole("dialog", { name: "Organisation löschen" });
  expect(within(dialog).queryByText(STATEMENT)).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Jetzt frischen Export erstellen" }));
  expect(await within(dialog).findByText(STATEMENT)).toHaveAttribute("role", "status");
  const button = within(dialog).getByRole("button", { name: "Jetzt frischen Export erstellen" });
  expect(button.compareDocumentPosition(within(dialog).getByText(STATEMENT)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(dialog).getByRole("button", { name: "Löschung bestätigen" })).toBeDisabled();
});

it("announces the download handoff in the deletion preview without a capacity notice when the archive fits", async () => {
  vi.mocked(api.post).mockResolvedValue(PREVIEW);
  vi.mocked(api.getDownload).mockResolvedValue(archive());
  render(<OrganizationDataCard />);
  fireEvent.click(await screen.findByRole("button", { name: "Organisation löschen" }));
  const dialog = await screen.findByRole("dialog", { name: "Organisation löschen" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Jetzt frischen Export erstellen" }));
  expect((await within(dialog).findByText(HANDOFF)).closest("[role=status]")).not.toBeNull();
  expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledTimes(1);
  expect(within(dialog).queryByText(STATEMENT)).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: "Organisation löschen" }));
  const reopened = await screen.findByRole("dialog", { name: "Organisation löschen" });
  expect(within(reopened).queryByText(HANDOFF)).not.toBeInTheDocument();
});
