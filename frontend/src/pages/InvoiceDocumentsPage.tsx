import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import "./IntakeJourney.css";
import { ShortHash } from "../components/ShortHash";
import { fileTypeLabel } from "../lib/invoiceDocumentFormat";
import { formatFileSize } from "../lib/format";
import { ListState } from "../components/ui/list-state";
import { FileName } from "../components/ui/file-name";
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
          setError(err instanceof Error ? err.message : String(err));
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
    <div className="p3-page grid gap-6">
      <div className={headerRow}>
        <h1>Belege</h1>
        <Link className="btn" to="/seitenauszuege">Freigegebene Seitenauszüge</Link>
      </div>

      {/* Upload area */}
      <div className="card grid gap-4">
        <h2>Beleg hochladen</h2>
        <p className="muted">
          Laden Sie eine Rechnung als PDF oder XML hoch. Das System extrahiert erkannte
          Felder für einen Entwurf. Sie prüfen und speichern die Kostenposition anschließend.
        </p>
        <div className="actions items-end">
          <FileField
            caption="Belegdatei"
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
          <p className="error-text">
            {uploadError}
          </p>
        )}
      </div>

      <ListState flush loading={loading} error={error} retry={reload} empty={null} />
      {!loading && !error && documents.length === 0 && (
        <div className="card grid gap-4">
          <ListState flush loading={false} error={null} empty="Keine Belege vorhanden." />
        </div>
      )}
      {!loading && !error && documents.length > 0 && (
        <div className="card grid gap-4">
          <DataTable wide>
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
                  <td data-label="Dateiname"><span className="cell-name"><FileName name={doc.original_filename ?? "—"} /></span></td>
                  <td data-label="Version">v{doc.version}</td>
                  <td data-label="Größe">{formatFileSize(doc.content_byte_size)}</td>
                  <td data-label="Typ">{fileTypeLabel(doc.mime_type)}</td>
                  <td data-label="Status">
                    <div className="flex flex-wrap gap-2">
                      <span
                        className={`badge ${
                          doc.status === "active"
                            ? "badge--confirmed"
                            : "badge--superseded"
                        }`}
                      >
                        {documentLabels[doc.status] ?? "Unbekannt"}
                      </span>
                      {doc.released_at && <span className="badge badge--weg">freigegeben</span>}
                      <InvoiceProcessingStatus document={doc} />
                    </div>
                  </td>
                  <td data-label="SHA-256">
                    <ShortHash value={doc.content_sha256} />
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
          </DataTable>
        </div>
      )}
    </div>
  );
}
