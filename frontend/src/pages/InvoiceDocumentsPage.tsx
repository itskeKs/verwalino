import { documentLabels } from "../lib/domainLabels";
import { clearFileInput } from "../components/ui/form-control";
import { FileField } from "../components/ui/file-field";
import { InvoiceProcessingStatus } from "../components/InvoiceProcessingStatus";
/**
 * Invoice documents list page -- upload, list, link to detail/review.
 *
 * M2 GoBD: no delete button (documents are immutable once released).
 * PDF upload via multipart form-data.
 */

import { useEffect, useState, useCallback, useRef } from "react";
import { Link } from "react-router-dom";
import {
  listInvoiceDocuments,
  uploadInvoiceDocument,
} from "../api/endpoints";
import type { InvoiceDocument } from "../api/types";
import { ApiError } from "../api/client";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function InvoiceDocumentsPage() {
  const [documents, setDocuments] = useState<InvoiceDocument[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    listInvoiceDocuments()
      .then(setDocuments)
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert. Bitte erneut anmelden.");
        } else {
          setError(String(err));
        }
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  async function handleUpload() {
    const file = fileRef.current?.files?.[0];
    if (!file) return;
    setUploading(true);
    setUploadError(null);
    try {
      await uploadInvoiceDocument(file);
      clearFileInput(fileRef.current);
      reload();
    } catch (err) {
      setUploadError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setUploading(false);
    }
  }

  return (
    <div>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: "1rem",
          flexWrap: "wrap",
          gap: "0.5rem",
        }}
      >
        <h1 style={{ margin: 0 }}>Belege</h1>
        <Link className="btn" to="/seitenauszuege">Freigegebene Seitenauszüge</Link>
      </div>

      {/* Upload area */}
      <div className="card" style={{ marginBottom: "1rem" }}>
        <h2>Beleg hochladen</h2>
        <p
          style={{
            fontSize: "14px",
            color: "var(--text-muted)",
            marginBottom: "0.75rem",
          }}
        >
          Laden Sie eine Rechnung als PDF oder XML hoch. Das System extrahiert erkannte
          Felder für einen Entwurf. Sie prüfen und speichern die Kostenposition anschließend.
        </p>
        <div className="actions">
          <label htmlFor="invoice-document-file">Belegdatei</label>
          <FileField
            id="invoice-document-file"
            ref={fileRef}
            accept="application/pdf,application/xml,text/xml"
          />
          <button
            className="btn btn--primary"
            onClick={handleUpload}
            disabled={uploading}
          >
            {uploading ? "Hochladen…" : "Hochladen"}
          </button>
        </div>
        {uploadError && (
          <p className="error-text" style={{ marginTop: "0.5rem" }}>
            {uploadError}
          </p>
        )}
      </div>

      {error && <p className="error-text">{error}</p>}

      {loading ? (
        <p>Lade…</p>
      ) : documents.length === 0 ? (
        <p className="empty-hint">Keine Belege vorhanden.</p>
      ) : (
        <div className="card">
          <table className="data-table action-table">
            <thead>
              <tr>
                <th>Dateiname</th>
                <th>Version</th>
                <th>Größe</th>
                <th>Typ</th>
                <th>Status</th>
                <th>SHA-256</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td data-label="Dateiname">{doc.original_filename ?? "—"}</td>
                  <td data-label="Version">v{doc.version}</td>
                  <td data-label="Größe">{formatBytes(doc.content_byte_size)}</td>
                  <td data-label="Typ">{doc.mime_type}</td>
                  <td data-label="Status">
                    <span
                      className={`badge ${
                        doc.status === "active"
                          ? "badge--confirmed"
                          : "badge--superseded"
                      }`}
                    >
                      {documentLabels[doc.status] ?? "Unbekannt"}<br /><InvoiceProcessingStatus document={doc} />
                    </span>
                    {doc.released_at && (
                      <span
                        className="badge badge--weg"
                        style={{ marginLeft: "0.25rem" }}
                      >
                        freigegeben
                      </span>
                    )}
                  </td>
                  <td data-label="SHA-256">
                    <code title={doc.content_sha256}>
                      {doc.content_sha256.slice(0, 12)}…
                    </code>
                  </td>
                  <td>
                    <Link
                      to={`/belege/${doc.id}`}
                      className="btn btn--small"
                    >
                      Details
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
