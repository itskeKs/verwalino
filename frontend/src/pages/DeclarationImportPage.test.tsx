import userEvent from "@testing-library/user-event";
import { chooseOption } from "../test/select";
import { api } from "../api/client";
import { formatUploadLimit, MAX_UPLOAD_BYTES } from "../lib/uploads";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type { ReactNode } from "react";
import * as declarationApi from "../api/endpoints";
import type { DeclarationDocument, DeclarationImport, DeclarationImportStep, Property, Unit } from "../api/types";
import { DeclarationImportPage } from "./DeclarationImportPage";
import { PropertiesPage } from "./PropertiesPage";
import { PropertyDetailPage } from "./PropertyDetailPage";
import { AuthProvider } from "../auth/AuthContext";
import { MeldungenCtx } from "../components/meldungen/useMeldungen";

import {
  createDeclarationImport,
  declarationImportDocumentContentUrl,
  pollDeclarationImport,
  propertyDocumentContentUrl,
  reviewDeclarationCandidate,
  uploadDeclarationDocument,
} from "../api/endpoints";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function declarationImport(status: DeclarationImport["status"]): DeclarationImport {
  return {
    id: "import-1",
    mode: "NEW_PROPERTY",
    target_property_id: null,
    applied_property_id: null,
    status,
    draft_revision: 1,
    status_label: "Dokumente vorbereiten",
    started_at: null,
    steps: [],
    error_code: null,
    error_message: null,
    input_tokens: 0,
    output_tokens: 0,
    estimated_cost_usd: "0.000000",
    attempt_count: 1,
    max_cost_usd: "2.000000",
  };
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("declaration import API contract", () => {
  it("creates an import with its mode and an optional target property", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(jsonResponse(declarationImport("DRAFT"))),
    );
    vi.stubGlobal("fetch", fetchMock);

    await createDeclarationImport({ mode: "EXISTING_PROPERTY", target_property_id: "property-1" });
    await createDeclarationImport({ mode: "NEW_PROPERTY" });

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "/api/declaration-imports",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mode: "EXISTING_PROPERTY", target_property_id: "property-1" }),
      }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "/api/declaration-imports",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mode: "NEW_PROPERTY" }),
      }),
    );
  });

  it("uploads declaration PDFs as multipart without an explicit Content-Type", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: "document-1" }));
    vi.stubGlobal("fetch", fetchMock);
    const formData = new FormData();
    formData.append("file", new File(["%PDF"], "declaration.pdf", { type: "application/pdf" }));
    formData.append("document_role", "DECLARATION");
    formData.append("sequence_no", "1");

    await uploadDeclarationDocument("import-1", formData);

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.body).toBe(formData);
    expect(new Headers(init.headers).has("Content-Type")).toBe(false);
  });

  it("sends scalar corrections accepted by the field-review API", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ draft_revision: 2, candidate: null, candidates: [] }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await reviewDeclarationCandidate("import-1", "candidate-1", {
      draft_revision: 1,
      decision: "CORRECTED",
      corrected_value: "Talstraße 112",
    }, "review-key");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/declaration-imports/import-1/candidates/candidate-1",
      expect.objectContaining({
        method: "PATCH",
        headers: expect.objectContaining({ "Idempotency-Key": "review-key" }),
        body: JSON.stringify({
          draft_revision: 1,
          decision: "CORRECTED",
          corrected_value: "Talstraße 112",
        }),
      }),
    );
  });

  it("keeps property-document PDF pages in a client-side fragment", () => {
    expect(propertyDocumentContentUrl("property-1", "document-1", 7)).toBe(
      "/api/properties/property-1/documents/document-1/content#page=7",
    );
  });

  it("keeps draft-document PDF pages in a client-side fragment", () => {
    expect(declarationImportDocumentContentUrl("import-1", "document-1", 4)).toBe(
      "/api/declaration-imports/import-1/documents/document-1/content#page=4",
    );
  });

  it.each(["NEEDS_REVIEW", "FAILED", "CANCELLED", "APPLIED"])(
    "stops polling when the import reaches %s",
    async (terminalStatus) => {
      vi.useFakeTimers();
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse(declarationImport(terminalStatus as DeclarationImport["status"])));
      vi.stubGlobal("fetch", fetchMock);
      const onUpdate = vi.fn();
      const onError = vi.fn();

      const stop = pollDeclarationImport("import-1", {
        intervalMs: 10,
        onUpdate,
        onError,
      });
      await vi.runAllTimersAsync();

      expect(onUpdate).toHaveBeenCalledWith(expect.objectContaining({ status: terminalStatus }));
      expect(onError).not.toHaveBeenCalled();
      expect(fetchMock).toHaveBeenCalledTimes(1);

      stop();
      await vi.runAllTimersAsync();
      expect(fetchMock).toHaveBeenCalledTimes(1);
    },
  );

  it("reports a polling error once without scheduling a retry", async () => {
    vi.useFakeTimers();
    const error = new Error("network unavailable");
    const fetchMock = vi.fn().mockRejectedValue(error);
    vi.stubGlobal("fetch", fetchMock);
    const onUpdate = vi.fn();
    const onError = vi.fn();

    pollDeclarationImport("import-1", { intervalMs: 10, onUpdate, onError });
    await vi.runAllTimersAsync();

    expect(onUpdate).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(error);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does not schedule another poll when cancelled by a non-terminal update callback", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(jsonResponse(declarationImport("QUEUED"))),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onError = vi.fn();
    let stop: () => void = () => undefined;
    const onUpdate = vi.fn(() => stop());

    stop = pollDeclarationImport("import-1", { intervalMs: 10, onUpdate, onError });
    await vi.runAllTimersAsync();

    expect(onUpdate).toHaveBeenCalledTimes(1);
    expect(onError).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("routes update callback errors through onError without scheduling another poll", async () => {
    vi.useFakeTimers();
    const error = new Error("consumer update failed");
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(jsonResponse(declarationImport("QUEUED"))),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onUpdate = vi.fn(() => {
      throw error;
    });
    const onError = vi.fn();

    pollDeclarationImport("import-1", { intervalMs: 10, onUpdate, onError });
    await vi.runAllTimersAsync();

    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(error);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

function renderImportRoute(route = "/teilungserklaerung/import") {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route path="/teilungserklaerung/import" element={<DeclarationImportPage />} />
        <Route path="/objekte/:propertyId/teilungserklaerung/import" element={<DeclarationImportPage />} />
        <Route path="/teilungserklaerung/import/:importId" element={<DeclarationImportPage />} />
        <Route path="/teilungserklaerung/import/:importId/review" element={<DeclarationImportPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

function pendingImport(overrides: Partial<ReturnType<typeof declarationImport>> = {}) {
  return { ...declarationImport("DRAFT"), ...overrides };
}

const NOT_SET_UP = /Der Import von Teilungserklärungen ist für Ihre Organisation nicht eingerichtet\. Bitte wenden Sie sich an Ihre Administration\./;
const MISSING_READING_MODEL = /Für den Import fehlt das Modell zum Einlesen von Dokumenten\. Bitte wenden Sie sich an Ihre Administration: In den Einstellungen muss unter „Dokumente einlesen“ ein Modell ausgewählt werden\. Hochgeladene Dokumente bleiben erhalten\./;

// What the API says next to each code.
const SERVER_REFUSALS: Record<string, string> = {
  DECLARATION_IMPORT_DISABLED: "Der Import von Teilungserklärungen ist für Ihre Organisation nicht eingerichtet. Bitte wenden Sie sich an Ihre Administration.",
  DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING: "Für den Import fehlt das Modell zum Einlesen von Dokumenten. Bitte wenden Sie sich an Ihre Administration: In den Einstellungen muss unter „Dokumente einlesen“ ein Modell ausgewählt werden.",
  DOCUMENT_LIMIT_REACHED: "Die Höchstzahl an Dokumenten für diesen Import ist erreicht.",
};

describe("Teilungserklärung upload wizard", () => {
  it.each([
    // no page text of its own: the server's sentence is shown
    ["DOCUMENT_LIMIT_REACHED", "upload", "/api/declaration-imports/import-1/documents",
      /Die Höchstzahl an Dokumenten für diesen Import ist erreicht\./],
    ["DECLARATION_IMPORT_DISABLED", "draft creation", "/api/declaration-imports",
      NOT_SET_UP],
    ["DECLARATION_IMPORT_DISABLED", "upload", "/api/declaration-imports/import-1/documents",
      NOT_SET_UP],
    ["DECLARATION_IMPORT_DISABLED", "start", "/api/declaration-imports/import-1/start",
      NOT_SET_UP],
    ["DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING", "draft creation", "/api/declaration-imports",
      MISSING_READING_MODEL],
    ["DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING", "upload", "/api/declaration-imports/import-1/documents",
      MISSING_READING_MODEL],
    ["DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING", "start", "/api/declaration-imports/import-1/start",
      MISSING_READING_MODEL],
  ])("explains the %s refusal after %s (%s) without exposing the code or request ID", async (code, action, endpoint, message) => {
    const requestId = "disabled-import-1234";
    const refusal = jsonResponse({ detail: { code, message: SERVER_REFUSALS[code] } }, code === "DOCUMENT_LIMIT_REACHED" ? 422 : 503);
    refusal.headers.set("X-Request-ID", requestId);
    const fetchMock = vi.fn((url: string) =>
      Promise.resolve(url === endpoint ? refusal : jsonResponse({}, 404)),
    );
    vi.stubGlobal("fetch", fetchMock);
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue(action === "start" ? [{
      id: "document-1", property_id: null, doc_type: "DECLARATION", title: "Erklärung.pdf",
      original_filename: "Erklärung.pdf", mime_type: "application/pdf", content_byte_size: 5,
      content_sha256: "a", sequence_no: 1, document_role: "DECLARATION",
    }] : []);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute(action === "draft creation" ? undefined : "/teilungserklaerung/import/import-1");

    if (action === "upload") {
      const input = await screen.findByLabelText("PDF-Dateien auswählen");
      await waitFor(() => expect(input).toBeEnabled());
      fireEvent.change(input, {
        target: { files: [new File(["%PDF"], "Erklärung.pdf", { type: "application/pdf" })] },
      });
      expect(screen.getByRole("button", { name: "Ausgewählte PDFs hochladen" }).parentElement).toHaveClass("actions");
      fireEvent.click(screen.getByRole("button", { name: "Ausgewählte PDFs hochladen" }));
    } else if (action === "start") {
      const start = await screen.findByRole("button", { name: "Import starten" });
      await waitFor(() => expect(start).toBeEnabled());
      fireEvent.click(start);
    }

    expect(await screen.findByText(message)).toBeVisible();
    expect(screen.queryByText("Importentwurf wird vorbereitet.")).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(endpoint, expect.objectContaining({ method: "POST" }));
    expect(screen.queryByText(new RegExp(`${code}|Request-ID|${requestId}`))).not.toBeInTheDocument();
  });

  it("defaults to a new-property import and discloses configured provider processing", async () => {
    vi.spyOn(declarationApi, "createDeclarationImport").mockResolvedValue(pendingImport());
    renderImportRoute();

    expect(await screen.findByText("Neues Objekt aus einer Teilungserklärung anlegen")).toBeVisible();
    expect(screen.getByText(/vom KI-Anbieter Ihrer Organisation verarbeitet/i)).toBeVisible();
    expect(declarationApi.createDeclarationImport).toHaveBeenCalledWith({ mode: "NEW_PROPERTY" });
  });

  it("locks the target property for an amendment import", async () => {
    vi.spyOn(declarationApi, "createDeclarationImport").mockResolvedValue(
      pendingImport({ mode: "EXISTING_PROPERTY", target_property_id: "property-42" }),
    );
    renderImportRoute("/objekte/property-42/teilungserklaerung/import");

    expect(await screen.findByText("Nachtrag für das aktuelle Objekt einlesen")).toBeVisible();
    expect(screen.getByRole("link", { name: "Zum Objekt" })).toHaveAttribute("href", "/objekte/property-42");
    expect(declarationApi.createDeclarationImport).toHaveBeenCalledWith({
      mode: "EXISTING_PROPERTY",
      target_property_id: "property-42",
    });
  });

  it("labels the PDF chooser once and clears the status after rejecting or staging files", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    renderImportRoute("/teilungserklaerung/import/import-1");
    const input = await screen.findByLabelText<HTMLInputElement>("PDF-Dateien auswählen");
    await waitFor(() => expect(input).toBeEnabled());
    expect(screen.getAllByText("Dateien auswählen")).toHaveLength(1);
    const user = userEvent.setup({ applyAccept: false });
    await user.upload(input, new File(["text"], "notiz.txt", { type: "text/plain" }));
    expect(await screen.findByText(/nur PDF-Dateien/i)).toBeVisible();
    expect(screen.getByText("Keine Datei ausgewählt")).toBeVisible();
    await user.upload(input, new File(["%PDF"], "Beleg.pdf", { type: "application/pdf" }));
    expect(screen.getByDisplayValue("Beleg.pdf")).toBeVisible();
    expect(input.files).toHaveLength(0);
    // The chooser is emptied for the next pick, but its status names the staged file instead of saying none is chosen.
    expect(screen.getByText("Beleg.pdf")).toBeVisible();
    expect(screen.queryByText("Keine Datei ausgewählt")).toBeNull();
    await user.upload(input, new File(["%PDF"], "Anlage.pdf", { type: "application/pdf" }));
    expect(screen.getByText("2 Dateien ausgewählt")).toBeVisible();
  });

  it("rejects non-PDFs and too-large files before upload", async () => {
    vi.spyOn(declarationApi, "createDeclarationImport").mockResolvedValue(pendingImport());
    const uploadSpy = vi.spyOn(declarationApi, "uploadDeclarationDocument");
    renderImportRoute();
    await screen.findByLabelText("PDF-Dateien auswählen");

    const input = screen.getByLabelText("PDF-Dateien auswählen");
    const tooLarge = new File([new Uint8Array(MAX_UPLOAD_BYTES + 1)], "gross.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(input, {
      target: { files: [
        new File(["not a pdf"], "notiz.txt", { type: "text/plain" }),
        new File(["wrong mime"], "umbenannt.pdf", { type: "text/plain" }),
        tooLarge,
      ] },
    });

    expect(await screen.findByText(/nur PDF-Dateien/i)).toBeVisible();
    expect(screen.getByText(/„umbenannt\.pdf“ ist keine PDF-Datei/i)).toBeVisible();
    expect(screen.getByText((text) => text.includes(`„gross.pdf“ ist größer als maximal ${formatUploadLimit(MAX_UPLOAD_BYTES)}`))).toBeVisible();
    expect(uploadSpy).not.toHaveBeenCalled();
  });

  it("uses the backend metadata cap for file selection boundaries", async () => {
    const metadata = { max_upload_bytes: 1_294_537 };
    const formattedLimit = formatUploadLimit(metadata.max_upload_bytes);
    const get = api.get;
    vi.spyOn(api, "get").mockImplementation((url, options) => url === "/api/meta"
      ? Promise.resolve(metadata) : get(url, options));
    vi.spyOn(declarationApi, "createDeclarationImport").mockResolvedValue(pendingImport());
    renderImportRoute();
    const input = await screen.findByLabelText("PDF-Dateien auswählen");
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/api/meta", { cache: "no-store" }));
    expect(await screen.findByText(`Erlaubt sind PDFs bis maximal ${formattedLimit} pro Datei. Die serverseitige Prüfung bleibt maßgeblich.`)).toBeVisible();
    fireEvent.change(input, { target: { files: [
      Object.defineProperty(new File(["%PDF"], "exakt.pdf", { type: "application/pdf" }), "size", { value: metadata.max_upload_bytes }),
      Object.defineProperty(new File(["%PDF-"], "darueber.pdf", { type: "application/pdf" }), "size", { value: metadata.max_upload_bytes + 1 }),
    ] } });
    expect(screen.getByDisplayValue("exakt.pdf")).toBeVisible();
    expect(screen.getByText(`„darueber.pdf“ ist größer als maximal ${formattedLimit}.`)).toBeVisible();
    expect(screen.queryByDisplayValue("darueber.pdf")).not.toBeInTheDocument();
  });

  it("uploads multiple PDFs, lets their metadata be changed, and gates start", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    vi.spyOn(declarationApi, "createDeclarationImport").mockResolvedValue(pendingImport());
    const uploadSpy = vi.spyOn(declarationApi, "uploadDeclarationDocument")
      .mockResolvedValueOnce({
        id: "document-1", property_id: null, doc_type: "DECLARATION", title: "eins.pdf",
        original_filename: "eins.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "a", sequence_no: 1, document_role: "DECLARATION",
      })
      .mockResolvedValueOnce({
        id: "document-2", property_id: null, doc_type: "DECLARATION", title: "zwei.pdf",
        original_filename: "zwei.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "b", sequence_no: 2, document_role: "DECLARATION",
      });
    vi.spyOn(declarationApi, "updateDeclarationDocument").mockImplementation(async (_importId, _documentId, body) => ({
      id: _documentId, property_id: null, doc_type: body.document_role ?? "DECLARATION",
      title: body.title ?? "Dokument", original_filename: "Dokument.pdf", mime_type: "application/pdf",
      content_byte_size: 5, content_sha256: "a", sequence_no: body.sequence_no ?? 1,
      document_role: body.document_role ?? "DECLARATION",
    }));
    renderImportRoute();
    const input = await screen.findByLabelText("PDF-Dateien auswählen");

    expect(screen.getByRole("button", { name: "Import starten" })).toBeDisabled();
    await waitFor(() => expect(input).toBeEnabled());
    fireEvent.change(input, {
      target: { files: [
        new File(["%PDF"], "eins.pdf", { type: "application/pdf" }),
        new File(["%PDF"], "zwei.pdf", { type: "application/pdf" }),
      ] },
    });

    expect(await screen.findByDisplayValue("eins.pdf")).toBeVisible();
    expect(await screen.findByDisplayValue("zwei.pdf")).toBeVisible();
    expect(screen.getByRole("button", { name: "Import starten" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Ausgewählte PDFs hochladen" }));
    await waitFor(() => expect(uploadSpy).toHaveBeenCalledTimes(2));
    const firstUpload = uploadSpy.mock.calls[0][1];
    const secondUpload = uploadSpy.mock.calls[1][1];
    expect(firstUpload.get("document_role")).toBe("DECLARATION");
    expect(firstUpload.get("sequence_no")).toBe("1");
    expect(secondUpload.get("sequence_no")).toBe("2");
    expect(screen.getByRole("button", { name: "Import starten" })).toBeEnabled();
    chooseOption(screen.getAllByLabelText("Dokumenttyp")[0], "AMENDMENT");
    fireEvent.click(screen.getByRole("button", { name: "eins.pdf nach unten verschieben" }));

    await waitFor(() => expect(declarationApi.updateDeclarationDocument).toHaveBeenCalled());
  });

  it("loads a durable import, polls every five seconds, and enters the readiness state", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ mode: "EXISTING_PROPERTY", target_property_id: "property-42", status: "QUEUED" }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    const pollSpy = vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation((_id, options) => {
      expect(options.intervalMs).toBe(5_000);
      options.onUpdate(pendingImport({ mode: "EXISTING_PROPERTY", target_property_id: "property-42", status: "NEEDS_REVIEW" }));
      return () => undefined;
    });
    renderImportRoute("/teilungserklaerung/import/import-1");

    expect(await screen.findByText("Bereit für die fachliche Prüfung")).toBeVisible();
    expect(screen.getByRole("link", { name: "Zum Objekt" })).toHaveAttribute("href", "/objekte/property-42");
    expect(pollSpy).toHaveBeenCalledWith("import-1", expect.objectContaining({ intervalMs: 5_000 }));
  });

  it("shows Retry only for retryable failure codes", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ status: "FAILED", error_code: "PROVIDER_TIMEOUT", error_message: "timeout" }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    const pollSpy = vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    vi.spyOn(declarationApi, "retryDeclarationImport").mockResolvedValue(pendingImport({ status: "QUEUED" }));
    renderImportRoute("/teilungserklaerung/import/import-1");

    expect(await screen.findByText(/Zeitüberschreitung beim Dienstleister/i)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Erneut versuchen" }));
    await waitFor(() => expect(declarationApi.retryDeclarationImport).toHaveBeenCalledWith("import-1", expect.any(String)));
    await waitFor(() => expect(pollSpy).toHaveBeenCalledTimes(2));
  });

  it("explains the hosted monthly budget refusal in German", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ status: "FAILED", error_code: "ORGANIZATION_AI_BUDGET_EXCEEDED", error_message: "ORGANIZATION_AI_BUDGET_EXCEEDED" }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");
    expect(await screen.findByText(/Das monatliche KI-Budget ist ausgeschöpft/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Erneut versuchen" })).toBeNull();
  });

  const KEPT = /Das hochgeladene Dokument bleibt erhalten; es wurde nichts übernommen\./;
  it.each([
    ["DOCUMENT_MODEL_NOT_CONFIGURED", /Für den Import fehlt das Modell zum Einlesen von Dokumenten\..*unter „Dokumente einlesen“ ein Modell ausgewählt werden, das Bilder lesen kann/],
    ["PROVIDER_IMAGE_INPUT_UNSUPPORTED", /Das Modell unter „Dokumente einlesen“ kann keine Bilder lesen.*ein Modell ausgewählt werden, das Bilder lesen kann/],
    ["OPENAI_REQUEST_FAILED", /Die Anfrage an den Anbieter ist fehlgeschlagen\..*Die Administration kann in den Einstellungen die gewählten Modelle unter „Dokumente einlesen“ und „Informationen extrahieren“ prüfen\./],
    ["PROVIDER_REFUSAL", /Das Modell hat sich geweigert.*anderes Modell/],
    ["PROVIDER_SCHEMA_FAILURE", /Das Modell hat keine auswertbare Antwort geliefert.*anderes Modell/],
    ["PROVIDER_INCOMPLETE", /Die Antwort des Modells war länger als erlaubt und wurde abgeschnitten\..*Bitte wenden Sie sich an Ihre Administration: In den Einstellungen kann unter „Dokumente einlesen“ und „Informationen extrahieren“ ein anderes Modell ausgewählt werden\./],
    ["PROVIDER_RESERVATION_ESTIMATE_INVALID", /Der Umfang einer Anfrage an das Modell konnte nicht berechnet werden\..*Bitte wenden Sie sich an Ihre Administration: In den Einstellungen kann unter „Dokumente einlesen“ und „Informationen extrahieren“ ein anderes Modell ausgewählt werden\./],
    ["IMPORT_TOKEN_BUDGET_EXCEEDED", /Das Tokenlimit für diesen Import ist erreicht\. Das Einlesen der Seiten und das Extrahieren der Informationen zählen zusammen/],
    ["IMPORT_COST_BUDGET_EXCEEDED", /Das Kostenlimit für diesen Import ist erreicht\. Das Einlesen der Seiten und das Extrahieren der Informationen zählen zusammen/],
    ["ORGANIZATION_AI_BUDGET_EXCEEDED", /Das monatliche KI-Budget ist ausgeschöpft\. Bitte wenden Sie sich an den Betreiber\./],
    ["PAGE_RENDER_TIMEOUT", /Das Aufbereiten einer Seite hat zu lange gedauert/],
    ["PAGE_RENDER_UNAVAILABLE", /Eine Seite des Dokuments konnte nicht zum Einlesen aufbereitet werden/],
    ["UNKNOWN_INVENTORY_DOCUMENT", /Die Antwort des Modells nennt ein Dokument, das nicht zu diesem Import gehört.*Bitte starten Sie einen neuen Import\. Besteht das Problem weiter, wenden Sie sich an den Betreiber\./],
    ["MISSING_INVENTORY_DOCUMENT", /Die Antwort des Modells enthält nicht alle Dokumente dieses Imports.*Bitte starten Sie einen neuen Import\. Besteht das Problem weiter, wenden Sie sich an den Betreiber\./],
  ])("explains the failure %s in German, keeps the original and says nothing was applied", async (code, explanation) => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ status: "FAILED", error_code: code, error_message: code }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/Verarbeitung fehlgeschlagen\./);
    expect(alert).toHaveTextContent(explanation);
    expect(alert).toHaveTextContent(KEPT);
    expect(alert).not.toHaveTextContent(code);
    const retry = screen.queryByRole("button", { name: "Erneut versuchen" });
    if (code === "PROVIDER_INCOMPLETE") {
      expect(retry).toBeVisible();
    } else {
      expect(retry).toBeNull();
    }
  });

  it("never shows a raw code for a failure it has no text for", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ status: "FAILED", error_code: "SOME_FUTURE_CODE", error_message: "SOME_FUTURE_CODE" }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Der Import kann nicht fortgesetzt werden.");
    expect(alert).not.toHaveTextContent("SOME_FUTURE_CODE");
  });

  it("restores uploaded documents from a draft URL and continues at the highest sequence", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([
      {
        id: "document-2", property_id: null, doc_type: "AMENDMENT", title: "Nachtrag.pdf",
        original_filename: "Nachtrag.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "b", sequence_no: 2, document_role: "AMENDMENT",
      },
    ]);
    const uploadSpy = vi.spyOn(declarationApi, "uploadDeclarationDocument").mockResolvedValue({
      id: "document-3", property_id: null, doc_type: "DECLARATION", title: "neu.pdf",
      original_filename: "neu.pdf", mime_type: "application/pdf", content_byte_size: 5,
      content_sha256: "c", sequence_no: 3, document_role: "DECLARATION",
    });
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    expect(await screen.findByDisplayValue("Nachtrag.pdf")).toBeVisible();
    expect(screen.getByRole("button", { name: "Import starten" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("PDF-Dateien auswählen"), {
      target: { files: [new File(["%PDF"], "neu.pdf", { type: "application/pdf" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ausgewählte PDFs hochladen" }));
    await waitFor(() => expect(uploadSpy).toHaveBeenCalledTimes(1));
    expect(uploadSpy.mock.calls[0][1].get("sequence_no")).toBe("3");
  });

  it("accepts an empty PDF MIME type but prevents duplicate upload batches", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    const uploadSpy = vi.spyOn(declarationApi, "uploadDeclarationDocument").mockResolvedValue({
      id: "document-1", property_id: null, doc_type: "DECLARATION", title: "leer.pdf",
      original_filename: "leer.pdf", mime_type: "application/pdf", content_byte_size: 5,
      content_sha256: "a", sequence_no: 1, document_role: "DECLARATION",
    });
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");
    await screen.findByLabelText("PDF-Dateien auswählen");

    fireEvent.change(screen.getByLabelText("PDF-Dateien auswählen"), {
      target: { files: [new File(["%PDF"], "leer.pdf", { type: "" })] },
    });
    const upload = screen.getByRole("button", { name: "Ausgewählte PDFs hochladen" });
    fireEvent.click(upload);
    fireEvent.click(upload);
    await waitFor(() => expect(uploadSpy).toHaveBeenCalledTimes(1));
    const uploadedFile = uploadSpy.mock.calls[0][1].get("file");
    expect(uploadedFile).toBeInstanceOf(File);
    expect((uploadedFile as File).type).toBe("application/pdf");
  });

  it("serializes document reordering while the collision-safe update is running", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([
      {
        id: "document-1", property_id: null, doc_type: "DECLARATION", title: "eins.pdf",
        original_filename: "eins.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "a", sequence_no: 1, document_role: "DECLARATION",
      },
      {
        id: "document-2", property_id: null, doc_type: "AMENDMENT", title: "zwei.pdf",
        original_filename: "zwei.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "b", sequence_no: 2, document_role: "AMENDMENT",
      },
    ]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    let resolveUpdate: ((value: Awaited<ReturnType<typeof declarationApi.updateDeclarationDocument>>) => void) | undefined;
    const updateSpy = vi.spyOn(declarationApi, "updateDeclarationDocument").mockImplementation(() => new Promise((resolve) => {
      resolveUpdate = resolve;
    }));
    renderImportRoute("/teilungserklaerung/import/import-1");
    const down = await screen.findByRole("button", { name: "eins.pdf nach unten verschieben" });

    fireEvent.click(down);
    expect(down).toBeDisabled();
    fireEvent.click(down);
    expect(updateSpy).toHaveBeenCalledTimes(1);
    resolveUpdate?.({
      id: "document-2", property_id: null, doc_type: "AMENDMENT", title: "zwei.pdf",
      original_filename: "zwei.pdf", mime_type: "application/pdf", content_byte_size: 5,
      content_sha256: "b", sequence_no: 4, document_role: "AMENDMENT",
    });
  });

  it("reloads the persisted order after a reorder request fails", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    const persistedDocuments = [
      {
        id: "document-1", property_id: null, doc_type: "DECLARATION" as const, title: "eins.pdf",
        original_filename: "eins.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "a", sequence_no: 1, document_role: "DECLARATION" as const,
      },
      {
        id: "document-2", property_id: null, doc_type: "AMENDMENT" as const, title: "zwei.pdf",
        original_filename: "zwei.pdf", mime_type: "application/pdf", content_byte_size: 5,
        content_sha256: "b", sequence_no: 2, document_role: "AMENDMENT" as const,
      },
    ];
    const listSpy = vi.spyOn(declarationApi, "listDeclarationDocuments")
      .mockResolvedValueOnce(persistedDocuments)
      .mockResolvedValueOnce(persistedDocuments);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    vi.spyOn(declarationApi, "updateDeclarationDocument").mockRejectedValue(new Error("network"));
    renderImportRoute("/teilungserklaerung/import/import-1");
    const down = await screen.findByRole("button", { name: "eins.pdf nach unten verschieben" });

    fireEvent.click(down);

    expect(await screen.findByRole("alert")).toHaveTextContent(/gespeicherte Reihenfolge wurde neu geladen/i);
    expect(listSpy).toHaveBeenCalledTimes(2);
    expect(screen.getAllByLabelText("Dokumenttitel").map((input) => (input as HTMLInputElement).value)).toEqual([
      "eins.pdf",
      "zwei.pdf",
    ]);
  });

  it("does not offer Retry for a non-retryable import failure", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ status: "FAILED", error_code: "COST_LIMIT", error_message: "Kostenlimit" }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    expect(await screen.findByRole("alert")).toHaveTextContent(/Verarbeitung fehlgeschlagen/i);
    expect(screen.queryByRole("button", { name: "Erneut versuchen" })).not.toBeInTheDocument();
  });
});

const exampleProperty: Property = {
  id: "property-1", name: "Talstraße 112", street: "Talstraße 112", zip_code: "40217", city: "Düsseldorf",
  management_type: "WEG", fiscal_year_start_month: 1, mea_denominator: 1_000_000, mea_scale_status: "CONFIRMED",
};

const exampleUnit: Unit = {
  id: "unit-1", property_id: "property-1", number: "1", location: "EG links", area: null, heated_area: null,
  usage_type: "WOHNUNG", mea: "95.464", building_part: "Haus A",
};

describe("Teilungserklärung entry points and legal shares", () => {
  function renderWithRole(children: ReactNode, role = "CLERK", path = "/") {
    vi.spyOn(declarationApi, "getCurrentSession").mockResolvedValue({
      user_id: "user-1",
      organization_id: "org-1",
      role,
    });
    vi.spyOn(declarationApi, "getMyOrganization").mockResolvedValue({ id: "org-1", name: "Test" });
    return render(<MemoryRouter initialEntries={[path]}><AuthProvider>{children}</AuthProvider></MemoryRouter>);
  }

  it("offers a new-property import from the property list", async () => {
    vi.spyOn(declarationApi, "listProperties").mockResolvedValue([]);
    renderWithRole(
      <PropertiesPage />,
    );

    expect(await screen.findByRole("link", { name: "Teilungserklärung importieren" })).toHaveAttribute(
      "href", "/teilungserklaerung/import",
    );
  });

  it("shows the property import entry, building part, and exact legal MEA", async () => {
    vi.spyOn(declarationApi, "getProperty").mockResolvedValue(exampleProperty);
    vi.spyOn(declarationApi, "listUnits").mockResolvedValue([exampleUnit]);
    vi.spyOn(declarationApi, "getPropertyKnowledge").mockResolvedValue({ property_id: "property-1", documents: [{ id: "doc-1", doc_type: "DECLARATION", title: "TE", document_date: null, deed_reference: null, page_count: 1, archived_at: null }], document_relations: [], rules_by_topic: { HEATING: [] }, open_rule_topics: [] });
    const updateUnitSpy = vi.spyOn(declarationApi, "updateUnit").mockResolvedValue(exampleUnit);
    renderWithRole(
      <Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes>,
      "CLERK", "/objekte/property-1",
    );

    expect(await screen.findByText("95,464 / 1.000.000")).toBeVisible();
    expect(screen.getByText("Haus A")).toBeVisible();
    expect(screen.getByRole("link", { name: "Nachtrag oder Teilungserklärung einlesen" })).toHaveAttribute(
      "href", "/objekte/property-1/teilungserklaerung/import",
    );
    expect(screen.getByText("1 Quelldokument · 0 Regeln")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Bearbeiten" }));
    expect(screen.getByLabelText("Gebäudeteil")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Gebäudeteil"), { target: { value: "" } });
    fireEvent.submit(screen.getByRole("button", { name: "Speichern" }).closest("form")!);
    await waitFor(() => expect(updateUnitSpy).toHaveBeenCalledWith("unit-1", expect.objectContaining({ building_part: "" })));
  });

  it("does not expose property write actions to read-only users", async () => {
    vi.spyOn(api, "get").mockResolvedValue({ items: [exampleProperty], next_cursor: null });
    renderWithRole(<PropertiesPage />, "READ_ONLY");
    expect((await screen.findAllByRole("link", { name: "Talstraße 112" }))[0]).toBeVisible();
    expect(screen.queryByRole("link", { name: "Teilungserklärung importieren" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Bearbeiten" })).toBeNull();
  });

  it("keeps the detail knowledge link but hides import and unit editing for read-only users", async () => {
    vi.spyOn(declarationApi, "getProperty").mockResolvedValue(exampleProperty);
    vi.spyOn(declarationApi, "listUnits").mockResolvedValue([exampleUnit]);
    vi.spyOn(declarationApi, "getPropertyKnowledge").mockResolvedValue({ property_id: "property-1", documents: [], document_relations: [], rules_by_topic: {}, open_rule_topics: [] });
    renderWithRole(<Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes>, "READ_ONLY", "/objekte/property-1");

    expect(await screen.findByRole("link", { name: "Dokumente & Wissen öffnen" })).toHaveAttribute("href", "/objekte/property-1/wissen");
    expect(screen.queryByRole("link", { name: "Nachtrag oder Teilungserklärung einlesen" })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Neue Einheit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Bearbeiten" })).toBeNull();
  });
});


describe("durable declaration queue commands", () => {
  it("retains the retry key after a lost response and explains permission cancellation", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(
      pendingImport({ status: "CANCELLED", error_code: "JOB_PERMISSION_CHANGED" }),
    );
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    const retry = vi.spyOn(declarationApi, "retryDeclarationImport")
      .mockRejectedValueOnce(new Error("lost response"))
      .mockResolvedValueOnce(pendingImport({ status: "QUEUED" }));
    renderImportRoute("/teilungserklaerung/import/import-1");
    expect(await screen.findByText(/Berechtigung des auslösenden Benutzers/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Erneut versuchen" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Erneut versuchen" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Erneut versuchen" }));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(2));
    expect(retry.mock.calls[0][1]).toMatch(/^[0-9a-f-]{36}$/);
    expect(retry.mock.calls[1]).toEqual(retry.mock.calls[0]);
  });
});

it("waits for the persisted draft documents before accepting upload selections", async () => {
  vi.spyOn(declarationApi, "createDeclarationImport").mockResolvedValue(pendingImport());
  vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
  let finish!: (documents: DeclarationDocument[]) => void;
  vi.spyOn(declarationApi, "listDeclarationDocuments").mockReturnValue(new Promise(resolve => { finish = resolve; }));
  vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
  renderImportRoute();
  await waitFor(() => expect(declarationApi.listDeclarationDocuments).toHaveBeenCalledWith("import-1"));
  expect(screen.getByLabelText("PDF-Dateien auswählen", { exact: true })).toBeDisabled();
  finish([]);
  await waitFor(() => expect(screen.getByLabelText("PDF-Dateien auswählen", { exact: true })).toBeEnabled());
});


// ---- the status page of a started import (issue #870) -------------------------------------------------------------

const step = (label: string, state: DeclarationImportStep["state"], detail: string | null = null, elapsed: number | null = null): DeclarationImportStep =>
  ({ label, state, detail, elapsed_seconds: elapsed });

const WAITING_STEPS = [
  step("Dateien prüfen", "WAITING"), step("Angaben auslesen", "WAITING"),
  step("Angaben abgleichen", "WAITING"), step("Zur Prüfung bereit", "WAITING"),
];
const RUNNING_STEPS = [
  step("Dateien prüfen", "DONE"), step("Seiten lesen", "DONE", "12 Seiten gelesen"),
  step("Angaben auslesen", "RUNNING", "2 Modellanfragen abgeschlossen", 95),
  step("Angaben abgleichen", "WAITING"), step("Zur Prüfung bereit", "WAITING"),
];
const DONE_STEPS = RUNNING_STEPS.map((each) => ({ ...each, state: "DONE" as const, elapsed_seconds: null }));

const queuedImport = () => pendingImport({
  status: "QUEUED", status_label: "Wartet auf Verarbeitung", started_at: "2026-11-23T13:05:00Z", steps: WAITING_STEPS,
});
const runningImport = () => pendingImport({
  status: "EXTRACTING", status_label: "Angaben auslesen", started_at: "2026-11-23T13:05:00Z", steps: RUNNING_STEPS,
});

function lindenallee(title = "Teilungserklärung Lindenallee.pdf"): DeclarationDocument {
  return {
    id: "document-1", property_id: null, doc_type: "DECLARATION", title, original_filename: title,
    mime_type: "application/pdf", content_byte_size: 5, content_sha256: "a", sequence_no: 1, document_role: "DECLARATION",
  };
}

function loadImport(item: DeclarationImport) {
  vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(item);
  vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([lindenallee()]);
}

// The page starts polling, and the running step starts its clock, in effects. React hands those to its scheduler,
// which yields after a slow render, so on a busy machine they run after the steps are on screen and a test that has
// just found the steps would act before they exist. Rendering inside `act` runs the load, the render and all of its
// effects to the end before the test goes on, however long the machine takes.
async function renderImportRouteSettled(route: string) {
  let rendered!: ReturnType<typeof renderImportRoute>;
  await act(async () => { rendered = renderImportRoute(route); });
  return rendered;
}

// The one place that says the import's status: the badge of the heading, a status region.
const statusBadge = () => document.querySelector(".declaration-import-heading [role=status]");

describe("status page of a started Teilungserklärung import", () => {
  it("replaces the upload form by a status page that names the import, says it waits and lists the steps", async () => {
    loadImport(queuedImport());
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    const steps = await screen.findByRole("list", { name: "Verarbeitungsschritte" });
    expect(within(steps).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Dateien prüfenWartet", "Angaben auslesenWartet", "Angaben abgleichenWartet", "Zur Prüfung bereitWartet",
    ]);
    expect(statusBadge()).toHaveTextContent(/^Wartet auf Verarbeitung$/);
    expect(screen.queryByText(/Importstatus:/)).toBeNull();
    expect(screen.getByText("Teilungserklärung Lindenallee.pdf")).toBeVisible();
    expect(screen.getByText("Gestartet: 23.11.2026, 14:05 Uhr")).toBeVisible();
    expect(screen.queryByLabelText("PDF-Dateien auswählen")).toBeNull();
    expect(screen.queryByRole("button", { name: "Import starten" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Ausgewählte PDFs hochladen" })).toBeNull();
  });

  it("shows every step as done, running or waiting from the recorded data, and nothing the server did not report", async () => {
    loadImport(runningImport());
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    const items = within(await screen.findByRole("list", { name: "Verarbeitungsschritte" })).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "Dateien prüfen · Erledigt",
      "Seiten lesen · Erledigt · 12 Seiten gelesen",
      "Angaben auslesenLäuft seit 1 Min. 35 s · 2 Modellanfragen abgeschlossen",
      "Angaben abgleichenWartet",
      "Zur Prüfung bereitWartet",
    ]);
    expect(items.map((item) => item.getAttribute("aria-current"))).toEqual([null, null, "step", null, null]);
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(document.querySelector("progress")).toBeNull();
    expect(screen.queryByText(/\d\s?%/)).toBeNull();
    expect(screen.getByText(/Sie können diese Seite schließen; der serverseitige Importstatus bleibt erhalten\./)).toBeVisible();
    expect(screen.getByRole("link", { name: "Meldungen" })).toHaveAttribute("href", "/meldungen");
    // The status badge carries the server's label, never a raw stage name, and the label is not said a second time.
    expect(statusBadge()).toHaveTextContent(/^Angaben auslesen$/);
    expect(screen.queryByText(/Importstatus:/)).toBeNull();
    expect(screen.queryByText(/extracting|preflight|reconciling|retry_wait|queued/i)).toBeNull();
  });

  it("says that a new attempt is scheduled for an import that waits for a retry", async () => {
    loadImport(pendingImport({ status: "RETRY_WAIT", status_label: "Neuer Versuch ist eingeplant", steps: WAITING_STEPS }));
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    await waitFor(() => expect(statusBadge()).toHaveTextContent(/^Neuer Versuch ist eingeplant$/));
    expect(screen.getByRole("list", { name: "Verarbeitungsschritte" })).toBeVisible();
    expect(screen.queryByText(/retry_wait/)).toBeNull();
  });

  it("leads from \"Import starten\" to the status page without leaving the import's address", async () => {
    vi.spyOn(declarationApi, "getDeclarationImport").mockResolvedValue(pendingImport());
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue([lindenallee()]);
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    const start = vi.spyOn(declarationApi, "startDeclarationImport").mockResolvedValue(queuedImport());
    renderImportRoute("/teilungserklaerung/import/import-1");

    const button = await screen.findByRole("button", { name: "Import starten" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);

    expect(await screen.findByRole("list", { name: "Verarbeitungsschritte" })).toBeVisible();
    expect(start).toHaveBeenCalledWith("import-1", expect.any(String));
    expect(statusBadge()).toHaveTextContent(/^Wartet auf Verarbeitung$/);
    expect(screen.queryByText(/Importstatus:/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Import starten" })).toBeNull();
    expect(screen.queryByLabelText("PDF-Dateien auswählen")).toBeNull();
  });

  it("keeps showing the wizard, without a progress bar, for a draft", async () => {
    loadImport(pendingImport());
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    expect(await screen.findByLabelText("PDF-Dateien auswählen")).toBeVisible();
    expect(statusBadge()).toHaveTextContent(/^Dokumente vorbereiten$/);
    expect(screen.queryByRole("list", { name: "Verarbeitungsschritte" })).toBeNull();
    expect(document.querySelector("progress")).toBeNull();
    expect(screen.queryByText(/\d\s?%/)).toBeNull();
  });

  it("shows a started import's page again after a reload from what the server says", async () => {
    loadImport(runningImport());
    const poll = vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    const first = await renderImportRouteSettled("/teilungserklaerung/import/import-1");
    screen.getByRole("list", { name: "Verarbeitungsschritte" });
    first.unmount();
    await renderImportRouteSettled("/teilungserklaerung/import/import-1");

    const items = within(screen.getByRole("list", { name: "Verarbeitungsschritte" })).getAllByRole("listitem");
    expect(items[2]).toHaveTextContent("Angaben auslesenLäuft seit 1 Min. 35 s");
    expect(poll).toHaveBeenCalledTimes(2);
  });

  it("counts the running step's time on from the server's figure", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    loadImport(runningImport());
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    await renderImportRouteSettled("/teilungserklaerung/import/import-1");
    const list = screen.getByRole("list", { name: "Verarbeitungsschritte" });
    expect(within(list).getAllByRole("listitem")[2]).toHaveTextContent("Läuft seit 1 Min. 35 s");

    await act(async () => { vi.advanceTimersByTime(5_000); });

    expect(within(list).getAllByRole("listitem")[2]).toHaveTextContent("Läuft seit 1 Min. 40 s");
  });

  it("shows the finished steps and a way to the review when the import finishes while the page is open, then goes there", async () => {
    loadImport(runningImport());
    let update: (item: DeclarationImport) => void = () => undefined;
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation((_id, options) => {
      update = options.onUpdate;
      return () => undefined;
    });
    await act(async () => {
      render(
        <MemoryRouter initialEntries={["/teilungserklaerung/import/import-1"]}>
          <Routes>
            <Route path="/teilungserklaerung/import/:importId" element={<DeclarationImportPage />} />
            <Route path="/teilungserklaerung/import/:importId/review" element={<h1>Teilungserklärung prüfen</h1>} />
          </Routes>
        </MemoryRouter>,
      );
    });
    screen.getByRole("list", { name: "Verarbeitungsschritte" });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });

    act(() => update(pendingImport({ status: "NEEDS_REVIEW", status_label: "Fachliche Prüfung", steps: DONE_STEPS })));

    const items = within(screen.getByRole("list", { name: "Verarbeitungsschritte" })).getAllByRole("listitem");
    expect(items).toHaveLength(5);
    items.forEach((item) => {
      expect(item).toHaveTextContent("Erledigt");
      expect(item).not.toHaveTextContent(/Läuft|Wartet/);
    });
    expect(screen.getByRole("link", { name: "Zur fachlichen Prüfung" })).toHaveAttribute("href", "/teilungserklaerung/import/import-1/review");
    expect(screen.queryByText(/Sie können diese Seite schließen/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Teilungserklärung prüfen" })).toBeNull();

    await act(async () => { vi.advanceTimersByTime(2_000); });

    expect(screen.getByRole("heading", { name: "Teilungserklärung prüfen" })).toBeVisible();
  });

  it("goes straight to the review for an import that was already finished when the page opened", async () => {
    loadImport(pendingImport({ status: "NEEDS_REVIEW", status_label: "Fachliche Prüfung", steps: DONE_STEPS }));
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    render(
      <MemoryRouter initialEntries={["/teilungserklaerung/import/import-1"]}>
        <Routes>
          <Route path="/teilungserklaerung/import/:importId" element={<DeclarationImportPage />} />
          <Route path="/teilungserklaerung/import/:importId/review" element={<h1>Teilungserklärung prüfen</h1>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("heading", { name: "Teilungserklärung prüfen" })).toBeVisible();
  });

  it("asks the frame to read the Meldungen again when the status of the import changes, and not before", async () => {
    loadImport(queuedImport());
    let update: (item: DeclarationImport) => void = () => undefined;
    const poll = vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation((_id, options) => {
      update = options.onUpdate;
      return () => undefined;
    });
    const reload = vi.fn();
    render(
      <MeldungenCtx.Provider value={{ items: [], failed: false, reload }}>
        <MemoryRouter initialEntries={["/teilungserklaerung/import/import-1"]}>
          <Routes><Route path="/teilungserklaerung/import/:importId" element={<DeclarationImportPage />} /></Routes>
        </MemoryRouter>
      </MeldungenCtx.Provider>,
    );
    await screen.findByRole("list", { name: "Verarbeitungsschritte" });
    // The page starts listening for status changes in an effect that can run after the steps are on screen;
    // an update handed over before that goes nowhere.
    await waitFor(() => expect(poll).toHaveBeenCalled());
    expect(reload).not.toHaveBeenCalled();

    act(() => update(queuedImport()));
    expect(reload).not.toHaveBeenCalled();

    act(() => update(runningImport()));
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("keeps the failure text and the retry of a failed import and lists no steps", async () => {
    loadImport(pendingImport({ status: "FAILED", status_label: "Verarbeitung fehlgeschlagen", error_code: "PROVIDER_TIMEOUT" }));
    vi.spyOn(declarationApi, "pollDeclarationImport").mockImplementation(() => () => undefined);
    renderImportRoute("/teilungserklaerung/import/import-1");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Verarbeitung fehlgeschlagen.");
    expect(alert).toHaveTextContent("Zeitüberschreitung beim Dienstleister. Bitte versuchen Sie den Import erneut.");
    expect(screen.getByRole("button", { name: "Erneut versuchen" })).toBeVisible();
    expect(screen.queryByRole("list", { name: "Verarbeitungsschritte" })).toBeNull();
  });
});
