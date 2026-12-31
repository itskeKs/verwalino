import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { FileField } from "../components/ui/file-field";
import { Select } from "../components/ui/select";
import { DeclarationImportStatus, DeclarationImportTarget } from "../components/declarations/DeclarationImportStatus";
import { DeclarationRunBudget } from "../components/declarations/DeclarationRunBudget";
import { useMeldungen } from "../components/meldungen/useMeldungen";
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  createDeclarationImport,
  getDeclarationImport,
  listDeclarationDocuments,
  pollDeclarationImport,
  retryDeclarationImport,
  startDeclarationImport,
  updateDeclarationDocument,
  uploadDeclarationDocument,
} from "../api/endpoints";
import { ApiError } from "../api/client";
import { formatUploadLimit, useUploadLimit } from "../lib/uploads";
import type {
  DeclarationDocument,
  DeclarationDocumentRole,
  DeclarationImport,
  DeclarationImportMode,
  DeclarationImportStatus as ImportStatus,
} from "../api/types";
import { BreakableText } from "../components/ui/BreakableText";

// An import that finishes while its page shows the steps stays on that page this long, so that the user sees every
// step done, and then continues to the review.
const REVIEW_HANDOVER_MS = 2_000;
const PROCESSING_STATUSES: ReadonlySet<ImportStatus> = new Set(["QUEUED", "PREFLIGHT", "EXTRACTING", "RECONCILING", "RETRY_WAIT"]);

const RETRYABLE_FAILURE_CODES = new Set([
  "PROVIDER_TIMEOUT",
  "PROVIDER_INCOMPLETE",
  "PROVIDER_CONNECTION_ERROR",
  "JOB_PRINCIPAL_UNVERIFIED",
  "JOB_PERMISSION_CHANGED",
  "PROVIDER_RATE_LIMIT",
  "PROVIDER_SERVER_ERROR",
  "OCR_TIMEOUT",
  "WORKER_INTERRUPTED",
]);

// What every failure of the import says: the original stays and nothing was applied (the job ends before any
// candidate becomes a fact), and what the user can do.
const ORIGINAL_KEPT = "Das hochgeladene Dokument bleibt erhalten; es wurde nichts übernommen.";
const CHOOSE_READING_MODEL = "In den Einstellungen muss unter „Dokumente einlesen“ ein Modell ausgewählt werden";
const CHOOSE_OTHER_MODEL = "In den Einstellungen kann unter „Dokumente einlesen“ und „Informationen extrahieren“ ein anderes Modell ausgewählt werden.";
const SMALLER_IMPORT = "Importieren Sie weniger oder kürzere Dokumente in einem Import.";
const NEW_IMPORT_OR_OPERATOR = "Bitte starten Sie einen neuen Import. Besteht das Problem weiter, wenden Sie sich an den Betreiber.";

const FAILURE_MESSAGES: Record<string, string> = {
  DECLARATION_IMPORT_DISABLED: "Der Import von Teilungserklärungen ist für Ihre Organisation nicht eingerichtet. Bitte wenden Sie sich an Ihre Administration.",
  DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING: `Für den Import fehlt das Modell zum Einlesen von Dokumenten. Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_READING_MODEL}. Hochgeladene Dokumente bleiben erhalten.`,
  DOCUMENT_MODEL_NOT_CONFIGURED: `Für den Import fehlt das Modell zum Einlesen von Dokumenten. ${ORIGINAL_KEPT} Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_READING_MODEL}, das Bilder lesen kann.`,
  PROVIDER_IMAGE_INPUT_UNSUPPORTED: `Das Modell unter „Dokumente einlesen“ kann keine Bilder lesen, deshalb konnten die Seiten nicht eingelesen werden. ${ORIGINAL_KEPT} Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_READING_MODEL}, das Bilder lesen kann.`,
  OPENAI_REQUEST_FAILED: `Die Anfrage an den Anbieter ist fehlgeschlagen. ${ORIGINAL_KEPT} Die Administration kann in den Einstellungen die gewählten Modelle unter „Dokumente einlesen“ und „Informationen extrahieren“ prüfen.`,
  PROVIDER_REFUSAL: `Das Modell hat sich geweigert, das Dokument zu verarbeiten. ${ORIGINAL_KEPT} Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_OTHER_MODEL}`,
  PROVIDER_INCOMPLETE: `Die Antwort des Modells war länger als erlaubt und wurde abgeschnitten. ${ORIGINAL_KEPT} Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_OTHER_MODEL}`,
  PROVIDER_RESERVATION_ESTIMATE_INVALID: `Der Umfang einer Anfrage an das Modell konnte nicht berechnet werden. ${ORIGINAL_KEPT} Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_OTHER_MODEL}`,
  PROVIDER_SCHEMA_FAILURE: `Das Modell hat keine auswertbare Antwort geliefert. ${ORIGINAL_KEPT} Bitte wenden Sie sich an Ihre Administration: ${CHOOSE_OTHER_MODEL}`,
  IMPORT_TOKEN_BUDGET_EXCEEDED: `Das Tokenlimit für diesen Import ist erreicht. Das Einlesen der Seiten und das Extrahieren der Informationen zählen zusammen. ${ORIGINAL_KEPT} ${SMALLER_IMPORT}`,
  IMPORT_COST_BUDGET_EXCEEDED: `Das Kostenlimit für diesen Import ist erreicht. Das Einlesen der Seiten und das Extrahieren der Informationen zählen zusammen. ${ORIGINAL_KEPT} ${SMALLER_IMPORT}`,
  ORGANIZATION_AI_BUDGET_EXCEEDED: `Das monatliche KI-Budget ist ausgeschöpft. Bitte wenden Sie sich an den Betreiber. ${ORIGINAL_KEPT}`,
  PAGE_RENDER_TIMEOUT: `Das Aufbereiten einer Seite hat zu lange gedauert. ${ORIGINAL_KEPT} Bitte laden Sie eine kleinere oder einfachere Datei hoch und starten Sie einen neuen Import.`,
  PAGE_RENDER_UNAVAILABLE: `Eine Seite des Dokuments konnte nicht zum Einlesen aufbereitet werden. ${ORIGINAL_KEPT} Bitte prüfen Sie, ob sich die PDF-Datei öffnen lässt, und laden Sie sie gegebenenfalls erneut hoch. Besteht das Problem weiter, wenden Sie sich an den Betreiber.`,
  UNKNOWN_INVENTORY_DOCUMENT: `Die Antwort des Modells nennt ein Dokument, das nicht zu diesem Import gehört, und wurde deshalb nicht verwendet. ${ORIGINAL_KEPT} ${NEW_IMPORT_OR_OPERATOR}`,
  MISSING_INVENTORY_DOCUMENT: `Die Antwort des Modells enthält nicht alle Dokumente dieses Imports und wurde deshalb nicht verwendet. ${ORIGINAL_KEPT} ${NEW_IMPORT_OR_OPERATOR}`,
  JOB_PRINCIPAL_UNVERIFIED: "Für diesen älteren Auftrag ist kein bestätigter Auslöser gespeichert. Ein berechtigter Benutzer kann ihn erneut starten.",
  JOB_PERMISSION_CHANGED: "Die Berechtigung des auslösenden Benutzers gilt nicht mehr. Ein berechtigter Benutzer kann den Import erneut starten.",
  PROVIDER_TIMEOUT: "Zeitüberschreitung beim Dienstleister. Bitte versuchen Sie den Import erneut.",
  PROVIDER_RATE_LIMIT: "Der Dienst ist gerade ausgelastet. Bitte versuchen Sie den Import erneut.",
  PROVIDER_SERVER_ERROR: "Der Dienstleister hat einen Serverfehler gemeldet. Bitte versuchen Sie es später erneut.",
  OCR_TIMEOUT: "Die Dokumentaufbereitung hat zu lange gedauert. Bitte versuchen Sie den Import erneut.",
  WORKER_INTERRUPTED: "Die Verarbeitung wurde unterbrochen. Bitte starten Sie den Import erneut.",
};

type UploadStatus = "ready" | "uploading" | "uploaded" | "error";

interface UploadItem {
  localId: string;
  file?: File;
  document?: DeclarationDocument;
  title: string;
  role: DeclarationDocumentRole;
  status: UploadStatus;
  error?: string;
}

function safeErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Der Vorgang konnte nicht abgeschlossen werden.";
  if (error.code && Object.hasOwn(FAILURE_MESSAGES, error.code)) return FAILURE_MESSAGES[error.code];
  return error.message;
}

function uploadStatusLabel(status: UploadStatus): string {
  return {
    ready: "Bereit zum Hochladen",
    uploading: "Wird hochgeladen",
    uploaded: "Hochgeladen",
    error: "Upload fehlgeschlagen",
  }[status];
}

function uploadedItem(document: DeclarationDocument): UploadItem {
  return {
    localId: `server-${document.id}`,
    document,
    title: document.title,
    role: document.document_role ?? document.doc_type,
    status: "uploaded",
  };
}

export function DeclarationImportPage() {
  const maxUploadBytes = useUploadLimit();
  const { propertyId, importId } = useParams<{ propertyId: string; importId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const { reload: reloadMeldungen } = useMeldungen();
  const [item, setItem] = useState<DeclarationImport | null>(null);
  const [documents, setDocuments] = useState<UploadItem[]>([]);
  const [selectionError, setSelectionError] = useState<string | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [starting, setStarting] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [loadedImportId, setLoadedImportId] = useState<string | null>(null);
  const [pollGeneration, setPollGeneration] = useState(0);
  const [uploadingBatch, setUploadingBatch] = useState(false);
  const [reordering, setReordering] = useState(false);
  const queueKeys = useRef<Record<string, string>>({});
  const creationStarted = useRef(false);
  const reviewNavigated = useRef(false);
  const lastStatus = useRef<ImportStatus | null>(null);
  const handover = useRef<number | undefined>(undefined);
  const [receivedAt, setReceivedAt] = useState(0);
  const uploadInFlight = useRef(false);
  const reorderInFlight = useRef(false);

  const routeMode: DeclarationImportMode = propertyId ? "EXISTING_PROPERTY" : "NEW_PROPERTY";
  const isReviewRoute = location.pathname.endsWith("/review");
  const activeImportId = importId || item?.id;

  const applyImportUpdate = useCallback((updated: DeclarationImport) => {
    const previous = lastStatus.current;
    lastStatus.current = updated.status;
    // The frame lists the import under Meldungen from its start on, with the state it is in: ask again when it changed.
    if (previous !== null && previous !== updated.status) reloadMeldungen();
    setItem(updated);
    setReceivedAt(Date.now());
    if (updated.status === "NEEDS_REVIEW" && !isReviewRoute && !reviewNavigated.current) {
      reviewNavigated.current = true;
      const toReview = () => navigate(`/teilungserklaerung/import/${updated.id}/review`, { replace: true });
      if (previous !== null && PROCESSING_STATUSES.has(previous)) handover.current = window.setTimeout(toReview, REVIEW_HANDOVER_MS);
      else toReview();
    }
  }, [isReviewRoute, navigate, reloadMeldungen]);

  useEffect(() => () => window.clearTimeout(handover.current), []);

  useEffect(() => {
    if (importId) return;
    if (creationStarted.current) return;
    creationStarted.current = true;
    setCreating(true);
    createDeclarationImport(
      routeMode === "EXISTING_PROPERTY"
        ? { mode: "EXISTING_PROPERTY", target_property_id: propertyId! }
        : { mode: "NEW_PROPERTY" },
    )
      .then((created) => {
        applyImportUpdate(created);
        navigate(`/teilungserklaerung/import/${created.id}`, { replace: true });
      })
      .catch((error) => setStatusError(safeErrorMessage(error)))
      .finally(() => setCreating(false));
  }, [applyImportUpdate, importId, navigate, propertyId, routeMode]);

  useEffect(() => {
    if (!importId) return;
    let active = true;
    Promise.all([getDeclarationImport(importId), listDeclarationDocuments(importId)])
      .then(([loadedImport, loadedDocuments]) => {
        if (!active) return;
        applyImportUpdate(loadedImport);
        setDocuments(loadedDocuments.map(uploadedItem));
        setLoadedImportId(importId);
      })
      .catch((error) => {
        if (active) setStatusError(safeErrorMessage(error));
      });
    return () => { active = false; };
  }, [applyImportUpdate, importId]);

  useEffect(() => {
    if (!importId || loadedImportId !== importId) return;
    return pollDeclarationImport(importId, {
      intervalMs: 5_000,
      onUpdate: applyImportUpdate,
      onError: (error) => setStatusError(safeErrorMessage(error)),
    });
  }, [applyImportUpdate, importId, loadedImportId, pollGeneration]);

  const selectFiles = (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    const errors: string[] = [];
    const accepted: UploadItem[] = [];
    for (const file of files) {
      const hasKnownMimeType = file.type.length > 0;
      const isPdf = hasKnownMimeType
        ? file.type === "application/pdf"
        : file.name.toLowerCase().endsWith(".pdf");
      if (!isPdf) {
        errors.push(`Nur PDF-Dateien können hochgeladen werden: „${file.name}“ ist keine PDF-Datei.`);
      } else if (file.size > maxUploadBytes) {
        errors.push(`„${file.name}“ ist größer als maximal ${formatUploadLimit(maxUploadBytes)}.`);
      } else {
        accepted.push({
          localId: `${file.name}-${file.size}-${crypto.randomUUID()}`,
          file,
          title: file.name,
          role: "DECLARATION",
          status: "ready",
        });
      }
    }
    setSelectionError(errors.join(" ") || null);
    if (accepted.length) setDocuments((current) => [...current, ...accepted]);
    event.target.value = "";
  };

  const uploadReadyDocuments = async () => {
    if (!activeImportId || loadedImportId !== activeImportId || item?.status !== "DRAFT" || uploadInFlight.current) return;
    const ready = documents.filter((document) => document.status === "ready" && document.file);
    if (!ready.length) return;
    uploadInFlight.current = true;
    setUploadingBatch(true);
    let nextSequence = Math.max(0, ...documents.map((document) => document.document?.sequence_no ?? 0)) + 1;
    try {
      for (const current of ready) {
        setDocuments((items) => items.map((document) => (
          document.localId === current.localId ? { ...document, status: "uploading", error: undefined } : document
        )));
        const formData = new FormData();
        const file = current.file!;
        const uploadFile = file.type
          ? file
          : new File([file], file.name, { type: "application/pdf", lastModified: file.lastModified });
        formData.append("file", uploadFile);
        formData.append("document_role", current.role);
        formData.append("sequence_no", String(nextSequence));
        nextSequence += 1;
        try {
          const uploaded = await uploadDeclarationDocument(activeImportId, formData);
          setDocuments((items) => items.map((document) => (
            document.localId === current.localId
              ? { ...document, document: uploaded, title: uploaded.title, role: uploaded.document_role ?? current.role, status: "uploaded" }
              : document
          )));
        } catch (error) {
          setDocuments((items) => items.map((document) => (
            document.localId === current.localId ? { ...document, status: "error", error: safeErrorMessage(error) } : document
          )));
        }
      }
    } finally {
      uploadInFlight.current = false;
      setUploadingBatch(false);
    }
  };

  const persistDocument = async (localId: string, change: { title?: string; role?: DeclarationDocumentRole }) => {
    const current = documents.find((document) => document.localId === localId);
    if (!activeImportId || item?.status !== "DRAFT" || !current?.document) return;
    setDocuments((items) => items.map((document) => (
      document.localId === localId
        ? { ...document, title: change.title ?? document.title, role: change.role ?? document.role }
        : document
    )));
    try {
      const updated = await updateDeclarationDocument(activeImportId, current.document.id, {
        title: change.title,
        document_role: change.role,
      });
      setDocuments((items) => items.map((document) => (
        document.localId === localId ? { ...document, document: updated, title: updated.title, role: updated.document_role ?? document.role } : document
      )));
    } catch (error) {
      setStatusError(safeErrorMessage(error));
    }
  };

  const reorderDocuments = async (localId: string, direction: -1 | 1) => {
    const currentIndex = documents.findIndex((document) => document.localId === localId);
    const targetIndex = currentIndex + direction;
    if (
      currentIndex < 0 || targetIndex < 0 || targetIndex >= documents.length || !activeImportId
      || item?.status !== "DRAFT" || reorderInFlight.current
      || documents[currentIndex].status !== "uploaded" || documents[targetIndex].status !== "uploaded"
    ) return;
    reorderInFlight.current = true;
    setReordering(true);
    const reordered = [...documents];
    [reordered[currentIndex], reordered[targetIndex]] = [reordered[targetIndex], reordered[currentIndex]];
    setDocuments(reordered);
    const uploaded = reordered.filter((document) => document.status === "uploaded" && document.document);
    const maxSequence = Math.max(0, ...uploaded.map((document) => document.document!.sequence_no ?? 0));
    try {
      for (let index = 0; index < uploaded.length; index += 1) {
        await updateDeclarationDocument(activeImportId, uploaded[index].document!.id, { sequence_no: maxSequence + uploaded.length + index + 1 });
      }
      for (let index = 0; index < uploaded.length; index += 1) {
        await updateDeclarationDocument(activeImportId, uploaded[index].document!.id, { sequence_no: index + 1 });
      }
      setDocuments((items) => items.map((document) => {
        const position = uploaded.findIndex((candidate) => candidate.localId === document.localId);
        return position >= 0 && document.document
          ? { ...document, document: { ...document.document, sequence_no: position + 1 } }
          : document;
      }));
    } catch (error) {
      const reorderError = safeErrorMessage(error);
      try {
        const persistedDocuments = await listDeclarationDocuments(activeImportId);
        setDocuments((items) => [
          ...persistedDocuments.map(uploadedItem),
          ...items.filter((document) => document.status !== "uploaded"),
        ]);
        setStatusError(`${reorderError} Die gespeicherte Reihenfolge wurde neu geladen.`);
      } catch {
        setStatusError(`${reorderError} Bitte laden Sie die Seite neu, bevor Sie die Reihenfolge erneut ändern.`);
      }
    } finally {
      reorderInFlight.current = false;
      setReordering(false);
    }
  };

  const startImport = async () => {
    if (!activeImportId) return;
    setStarting(true);
    setStatusError(null);
    try {
      const command = `${activeImportId}:start`;
      const key = queueKeys.current[command] ??= crypto.randomUUID();
      applyImportUpdate(await startDeclarationImport(activeImportId, key));
      delete queueKeys.current[command];
    } catch (error) {
      setStatusError(safeErrorMessage(error));
    } finally {
      setStarting(false);
    }
  };

  const retryImport = async () => {
    if (!activeImportId) return;
    setRetrying(true);
    setStatusError(null);
    try {
      const command = `${activeImportId}:retry`;
      const key = queueKeys.current[command] ??= crypto.randomUUID();
      applyImportUpdate(await retryDeclarationImport(activeImportId, key));
      delete queueKeys.current[command];
      setPollGeneration((generation) => generation + 1);
    } catch (error) {
      setStatusError(safeErrorMessage(error));
    } finally {
      setRetrying(false);
    }
  };

  const hasPendingUpload = documents.some((document) => document.status === "ready" || document.status === "uploading");
  const hasUploadedDocument = documents.some((document) => document.status === "uploaded");
  const canStart = loadedImportId === activeImportId && hasUploadedDocument && !hasPendingUpload && item?.status === "DRAFT";
  const failureMessage = item?.error_code ? FAILURE_MESSAGES[item.error_code] : undefined;
  const isRetryable = !!item?.error_code && RETRYABLE_FAILURE_CODES.has(item.error_code);
  const draftEditable = loadedImportId === activeImportId && item?.status === "DRAFT";
  const targetMode = item?.mode ?? routeMode;
  const targetPropertyId = item?.target_property_id ?? propertyId;

  const documentTitles = documents.filter((document) => document.status === "uploaded").map((document) => document.title);
  // The chooser is emptied once the files are staged; its status names the files of the list below instead of saying none is chosen.
  const heldNames = documents.map((document) => document.file?.name ?? document.document?.original_filename ?? document.title);
  const heldStatus = heldNames.length > 1 ? `${heldNames.length} Dateien ausgewählt` : heldNames[0];
  const heading = (
    <div className="declaration-import-heading">
      <div className="[&>*]:!my-0">
        <h1>Teilungserklärung einlesen</h1>
        <p className="empty-hint">Der Import erstellt zunächst nur einen prüfbaren Entwurf. Daten werden erst nach fachlicher Freigabe übernommen.</p>
      </div>
      {/* The badge is the one place that says the status; as a status region it also announces a change. */}
      {item && <span className="badge badge--draft" role="status">{item.status_label}</span>}
    </div>
  );
  const errorLine = statusError && <Notice tone="error">{statusError}</Notice>;

  // An address of a started import that has not been read yet shows neither the form nor a step.
  if (importId && !item) {
    return (
      <div className="declaration-import-page grid gap-6 [&>*]:!my-0">
        {heading}
        <ListState loading={!statusError} error={statusError} retry={() => navigate(0)} empty={null} />
      </div>
    );
  }

  if (item && item.status !== "DRAFT") {
    return (
      <div className="declaration-import-page grid gap-6 [&>*]:!my-0">
        {heading}
        {errorLine}
        <DeclarationImportStatus
          item={item}
          documentTitles={documentTitles}
          receivedAt={receivedAt}
          failureMessage={failureMessage}
          retryable={isRetryable}
          retrying={retrying}
          onRetry={() => void retryImport()}
        />
        <DeclarationRunBudget runs={item.runs ?? []} />
      </div>
    );
  }

  return (
    <div className="declaration-import-page grid gap-6 [&>*]:!my-0">
      {heading}
      {errorLine || (creating || !item) && <p className="declaration-import-live" aria-live="polite">Importentwurf wird vorbereitet.</p>}

      <DeclarationRunBudget runs={item?.runs ?? []} />

      <ol className="declaration-import-steps !gap-2" aria-label="Importschritte">
        <li>Ziel</li><li>Dokumente</li><li>Verarbeitung</li><li>Ergebnis</li>
      </ol>

      <section className="card grid gap-4 [&>*]:!my-0 declaration-import-section" aria-labelledby="declaration-target-heading">
        <h2 id="declaration-target-heading">1. Ziel</h2>
        <DeclarationImportTarget mode={targetMode} propertyId={targetPropertyId} />
      </section>

      <section className="card grid gap-4 [&>*]:!my-0 declaration-import-section" aria-labelledby="declaration-documents-heading">
        <h2 id="declaration-documents-heading">2. Dokumente</h2>
        <fieldset disabled={!activeImportId || creating || !draftEditable}>
          <FileField aria-label="PDF-Dateien auswählen" id="declaration-files" accept="application/pdf,.pdf" multiple onChange={selectFiles} heldStatus={heldStatus} />
          <p className="empty-hint">Erlaubt sind PDFs bis maximal {formatUploadLimit(maxUploadBytes)} pro Datei. Die serverseitige Prüfung bleibt maßgeblich.</p>
        </fieldset>
        {selectionError && <Notice tone="error"><BreakableText>{selectionError}</BreakableText></Notice>}

        {documents.length > 0 && (
          <div className="declaration-document-list !gap-4" aria-label="Ausgewählte Dokumente">
            {documents.map((document, index) => (
              <article key={document.localId} className="declaration-document-item grid gap-4 [&>*]:!my-0">
                <div className="select-caption-grid grid gap-4 sm:grid-cols-2">
                  <label>
                    Dokumenttitel
                    <input
                      value={document.title}
                      disabled={document.status !== "uploaded" || !draftEditable}
                      onChange={(event) => setDocuments((items) => items.map((candidate) => candidate.localId === document.localId ? { ...candidate, title: event.target.value } : candidate))}
                      onBlur={() => void persistDocument(document.localId, { title: document.title })}
                    />
                  </label>
                  <label>
                    Dokumenttyp
                    <Select
                      aria-label="Dokumenttyp"
                      value={document.role}
                      disabled={document.status !== "uploaded" || !draftEditable}
                      onChange={(event) => void persistDocument(document.localId, { role: event.target.value as DeclarationDocumentRole })}
                    >
                      <option value="DECLARATION">Teilungserklärung</option>
                      <option value="AMENDMENT">Nachtrag</option>
                      <option value="ANNEX">Anlage</option>
                      <option value="OTHER">Sonstiges</option>
                    </Select>
                  </label>
                </div>
                <p className="empty-hint empty-hint--flush" aria-live="polite"><BreakableText>{`${uploadStatusLabel(document.status)}${document.error ? `: ${document.error}` : ""}`}</BreakableText></p>
                <div className="actions">
                  {document.status === "ready" && <button type="button" className="btn btn--small" disabled={!draftEditable || uploadingBatch} onClick={() => setDocuments((items) => items.filter((candidate) => candidate.localId !== document.localId))}>Vor Upload entfernen</button>}
                  {document.status === "error" && <button type="button" className="btn btn--small" disabled={!draftEditable || uploadingBatch} onClick={() => setDocuments((items) => items.map((candidate) => candidate.localId === document.localId ? { ...candidate, status: "ready", error: undefined } : candidate))}>Upload erneut vorbereiten</button>}
                  <button type="button" className="btn btn--small" disabled={!draftEditable || reordering || index === 0 || document.status !== "uploaded" || documents[index - 1]?.status !== "uploaded"} aria-label={`${document.title} nach oben verschieben`} onClick={() => void reorderDocuments(document.localId, -1)}>Nach oben</button>
                  <button type="button" className="btn btn--small" disabled={!draftEditable || reordering || index === documents.length - 1 || document.status !== "uploaded" || documents[index + 1]?.status !== "uploaded"} aria-label={`${document.title} nach unten verschieben`} onClick={() => void reorderDocuments(document.localId, 1)}>Nach unten</button>
                </div>
              </article>
            ))}
          </div>
        )}
        <div className="actions">
          <button type="button" className="btn" disabled={!draftEditable || uploadingBatch || !documents.some((document) => document.status === "ready") || !activeImportId} onClick={() => void uploadReadyDocuments()}>
            {uploadingBatch ? "PDFs werden hochgeladen…" : "Ausgewählte PDFs hochladen"}
          </button>
        </div>
      </section>

      <section className="card grid gap-4 [&>*]:!my-0 declaration-import-section" aria-labelledby="declaration-processing-heading">
        <h2 id="declaration-processing-heading">3. Verarbeitung</h2>
        <p>Für die Extraktion werden die benötigten Dokumentabschnitte vom KI-Anbieter Ihrer Organisation verarbeitet. Die Originaldateien bleiben dem Importentwurf zugeordnet und werden nicht automatisch als Stammdaten übernommen.</p>
        {!canStart && item?.status === "DRAFT" && <p className="empty-hint empty-hint--flush">Import starten ist noch nicht möglich: Mindestens eine PDF muss vollständig hochgeladen sein und es dürfen keine Uploads ausstehen.</p>}
        <div className="actions"><button type="button" className="btn btn--primary" disabled={!canStart || starting} onClick={() => void startImport()}>
          {starting ? "Import wird gestartet…" : "Import starten"}
        </button></div>
      </section>

      <section className="card grid gap-4 [&>*]:!my-0 declaration-import-section" aria-labelledby="declaration-result-heading">
        <h2 id="declaration-result-heading">4. Ergebnis</h2>
        <p className="empty-hint empty-hint--flush">Kein abschließendes Ergebnis vorhanden.</p>
      </section>
    </div>
  );
}
