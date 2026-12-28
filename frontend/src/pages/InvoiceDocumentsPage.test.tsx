import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { InvoiceDocumentsPage } from "./InvoiceDocumentsPage";
import { listInvoiceDocuments, uploadInvoiceDocument } from "../api/endpoints";
import { ApiError } from "../api/client";

vi.mock("../api/endpoints", () => ({
  listInvoiceDocuments: vi.fn().mockResolvedValue([]),
  uploadInvoiceDocument: vi.fn().mockResolvedValue(undefined),
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listInvoiceDocuments).mockResolvedValue([]);
});

it("provides a named receipt file input and uploads the selected PDF", async () => {
  render(<MemoryRouter><InvoiceDocumentsPage /></MemoryRouter>);
  await screen.findByText("Keine Belege vorhanden.");
  const input = screen.getByLabelText("Belegdatei", { exact: true });
  expect(input).toHaveAttribute("type", "file");
  expect(input).toHaveAccessibleName("Belegdatei");
  expect(input).toHaveAttribute("accept", "application/pdf,application/xml,text/xml");
  const file = new File(["%PDF-1.4\n"], "synthetic-receipt.pdf", { type: "application/pdf" });
  fireEvent.change(input, { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: /^Hochladen$/ }));
  await waitFor(() => expect(uploadInvoiceDocument).toHaveBeenCalledWith(file));
  await waitFor(() => expect(listInvoiceDocuments).toHaveBeenCalledTimes(2));
});

it("preserves an upload error instead of reporting success", async () => {
  vi.mocked(uploadInvoiceDocument).mockRejectedValueOnce(new ApiError(413, "Datei zu groß"));
  render(<MemoryRouter><InvoiceDocumentsPage /></MemoryRouter>);
  await screen.findByText("Keine Belege vorhanden.");
  const file = new File(["%PDF-1.4\n"], "synthetic-receipt.pdf", { type: "application/pdf" });
  fireEvent.change(screen.getByLabelText("Belegdatei", { exact: true }), { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: /^Hochladen$/ }));
  expect(await screen.findByText("Datei zu groß")).toBeVisible();
  expect(listInvoiceDocuments).toHaveBeenCalledTimes(1);
});

it("shows a German file size and type and exposes the full hash on a focusable chip", async () => {
  const hash = "abcdef0123456789".repeat(4);
  vi.mocked(listInvoiceDocuments).mockResolvedValueOnce([{
    id: "receipt", original_filename: "Rechnung.pdf", version: 1, mime_type: "application/pdf",
    content_byte_size: 1572864, content_sha256: hash, status: "active", processing_status: "succeeded",
  } as Awaited<ReturnType<typeof listInvoiceDocuments>>[number]]);
  render(<MemoryRouter><InvoiceDocumentsPage /></MemoryRouter>);
  expect(await screen.findByText("1,5 MB")).toBeVisible();
  expect(screen.getByText("PDF")).toBeVisible();
  const chip = screen.getByRole("group", { name: hash });
  expect(chip).toHaveAttribute("title", hash);
  expect(chip).toHaveTextContent("abcdef012345…");
  chip.focus();
  expect(chip).toHaveFocus();
});

it("offers a retry with the server message when the list fails", async () => {
  vi.mocked(listInvoiceDocuments).mockRejectedValueOnce(new ApiError(503, "Belege nicht verfügbar."));
  render(<MemoryRouter><InvoiceDocumentsPage /></MemoryRouter>);
  expect(await screen.findByText("Belege nicht verfügbar.")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByText("Keine Belege vorhanden.")).toBeVisible();
});

it.each(["listInvoiceDocuments", "uploadInvoiceDocument"] as const)("says in German that the server could not be reached by %s", async name => {
  const actual = await vi.importActual<typeof import("../api/endpoints")>("../api/endpoints");
  const mocked = { listInvoiceDocuments, uploadInvoiceDocument }[name];
  vi.mocked(mocked).mockImplementationOnce(actual[name] as never);
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  try {
    render(<MemoryRouter><InvoiceDocumentsPage /></MemoryRouter>);
    if (name === "uploadInvoiceDocument") {
      await screen.findByText("Keine Belege vorhanden.");
      fireEvent.change(screen.getByLabelText("Belegdatei", { exact: true }), { target: { files: [new File(["%PDF-1.4\n"], "r.pdf", { type: "application/pdf" })] } });
      fireEvent.click(screen.getByRole("button", { name: /^Hochladen$/ }));
    }
    expect(await screen.findByText(/Der Server ist nicht erreichbar\./)).toBeVisible();
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});
